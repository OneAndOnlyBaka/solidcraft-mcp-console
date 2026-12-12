"""Triangle-mesh helpers for the slicer MCP server (standard library only).

Reads STL (binary and ASCII) and the meshes of a 3MF, and prepares them for
the slicer: rotate about Z, move to a place on the bed, cut off above a
height. A mesh is a list of triangles, each a tuple of three (x, y, z)
points.
"""

import math
import os
import re
import struct
import xml.etree.ElementTree as ET
import zipfile


class MeshError(Exception):
    pass


# --------------------------------------------------------------------------
# STL
# --------------------------------------------------------------------------
def read_stl(path):
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(84)
        count = struct.unpack("<I", head[80:84])[0] if len(head) == 84 else -1
        if count >= 0 and size == 84 + 50 * count:  # binary
            data = fh.read()
            triangles = []
            for values in struct.iter_unpack("<12fH", data):
                triangles.append((values[3:6], values[6:9], values[9:12]))
            return triangles
        fh.seek(0)
        points = []
        for line in fh:
            parts = line.split()
            if len(parts) == 4 and parts[0] == b"vertex":
                points.append((float(parts[1]), float(parts[2]), float(parts[3])))
    if not points or len(points) % 3:
        raise MeshError(f"{path} is not a readable STL file")
    return [tuple(points[i:i + 3]) for i in range(0, len(points), 3)]


def write_stl(path, triangles):
    """Write an ASCII STL.

    Not binary on purpose: the slicers guess the flavour from the bytes after
    the header, and a binary file of small round coordinates is taken for a
    broken ASCII one ("Loading of a model file failed").
    """
    with open(path, "w", encoding="ascii") as fh:
        fh.write("solid mesh\n")
        for a, b, c in triangles:
            ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            length = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            fh.write("facet normal %.6g %.6g %.6g\nouter loop\n" % (nx / length, ny / length, nz / length))
            for p in (a, b, c):
                fh.write("vertex %.9g %.9g %.9g\n" % p)
            fh.write("endloop\nendfacet\n")
        fh.write("endsolid mesh\n")


def bounds(triangles):
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    for triangle in triangles:
        for point in triangle:
            for axis in range(3):
                if point[axis] < lo[axis]:
                    lo[axis] = point[axis]
                if point[axis] > hi[axis]:
                    hi[axis] = point[axis]
    if hi[0] < lo[0]:
        raise MeshError("the mesh has no triangles")
    return lo, hi


def size(triangles):
    lo, hi = bounds(triangles)
    return {axis: round(hi[i] - lo[i], 3) for i, axis in enumerate("xyz")}


# --------------------------------------------------------------------------
# Placement
# --------------------------------------------------------------------------
def rotate_z(triangles, degrees):
    """Turn the mesh about the vertical axis through its centre."""
    lo, hi = bounds(triangles)
    cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    # exact for the quarter turns that matter most
    if degrees % 90 == 0:
        cos, sin = round(cos), round(sin)

    def turn(p):
        x, y = p[0] - cx, p[1] - cy
        return (cx + x * cos - y * sin, cy + x * sin + y * cos, p[2])

    return [(turn(a), turn(b), turn(c)) for a, b, c in triangles]


def move_to(triangles, x, y):
    """Put the centre of the mesh's footprint at (x, y), its bottom on z = 0."""
    lo, hi = bounds(triangles)
    dx = x - (lo[0] + hi[0]) / 2
    dy = y - (lo[1] + hi[1]) / 2
    dz = -lo[2]
    return [tuple((p[0] + dx, p[1] + dy, p[2] + dz) for p in t) for t in triangles]


# --------------------------------------------------------------------------
# Cutting off above a height
# --------------------------------------------------------------------------
def cut_above(triangles, height):
    """Keep the part of the mesh up to `height` above its lowest point.

    The cut is closed with flat faces in the cut plane, so the slicer sees a
    solid. Those faces are fans around the centre of each cut outline: they
    overlap where an outline is not convex, which does not matter for
    slicing because they all lie in the one plane at the very top.
    """
    lo, hi = bounds(triangles)
    plane = lo[2] + height
    if height <= 0:
        raise MeshError("the cut height must be above 0")
    if plane >= hi[2] - 1e-6:
        return triangles, False

    def cross(a, b):
        t = (plane - a[2]) / (b[2] - a[2])
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, plane)

    kept, segments = [], []
    for triangle in triangles:
        below = [p for p in triangle if p[2] <= plane]
        if len(below) == 3:
            kept.append(triangle)
            continue
        if not below:
            continue
        # rotate so the vertex that is alone on its side comes first
        a, b, c = triangle
        for _ in range(3):
            lone_below = a[2] <= plane and b[2] > plane and c[2] > plane
            lone_above = a[2] > plane and b[2] <= plane and c[2] <= plane
            if lone_below or lone_above:
                break
            a, b, c = b, c, a
        ab, ac = cross(a, b), cross(a, c)
        if lone_below:
            kept.append((a, ab, ac))
            segments.append((ab, ac))
        else:
            kept.append((ab, b, c))
            kept.append((ab, c, ac))
            segments.append((ac, ab))

    # group the cut segments into outlines (connected sets) and close each
    def key(p):
        return (round(p[0], 4), round(p[1], 4))

    parent = {}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for p, q in segments:
        for k in (key(p), key(q)):
            parent.setdefault(k, k)
        parent[find(key(p))] = find(key(q))
    groups = {}
    for p, q in segments:
        groups.setdefault(find(key(p)), []).append((p, q))
    for group in groups.values():
        cx = sum(p[0] + q[0] for p, q in group) / (2 * len(group))
        cy = sum(p[1] + q[1] for p, q in group) / (2 * len(group))
        centre = (cx, cy, plane)
        for p, q in group:
            if key(p) != key(q):
                kept.append((centre, p, q))
    if not kept:
        raise MeshError("nothing is left below the cut height")
    return kept, True


# --------------------------------------------------------------------------
# 3MF
# --------------------------------------------------------------------------
def _matrix(text):
    """3MF transform (12 numbers, row vectors) as a function on points."""
    if not text:
        return lambda p: p
    m = [float(v) for v in text.split()]
    if len(m) != 12:
        return lambda p: p
    return lambda p: (
        p[0] * m[0] + p[1] * m[3] + p[2] * m[6] + m[9],
        p[0] * m[1] + p[1] * m[4] + p[2] * m[7] + m[10],
        p[0] * m[2] + p[1] * m[5] + p[2] * m[8] + m[11],
    )


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def is_slicer_project(path):
    """True for a 3MF saved by a slicer (it carries the print settings)."""
    try:
        with zipfile.ZipFile(path) as archive:
            return "Metadata/project_settings.config" in archive.namelist()
    except (OSError, zipfile.BadZipFile):
        return False


def read_3mf(path):
    """The build items of a 3MF as [(name, triangles)], in bed coordinates."""
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile):
        raise MeshError(f"{path} is not a readable 3MF file")
    with archive:
        names = archive.namelist()
        cache = {}

        def model(member):
            member = member.lstrip("/")
            if member not in cache:
                if member not in names:
                    raise MeshError(f"{path}: part {member} is missing")
                root = ET.fromstring(archive.read(member))
                objects = {}
                for element in root.iter():
                    if _local(element.tag) == "object":
                        objects[element.get("id")] = element
                cache[member] = (root, objects)
            return cache[member]

        def triangles_of(member, object_id, depth=0):
            if depth > 16:
                raise MeshError(f"{path}: components are nested too deeply")
            _, objects = model(member)
            element = objects.get(object_id)
            if element is None:
                raise MeshError(f"{path}: object {object_id} is missing")
            result = []
            for child in element:
                kind = _local(child.tag)
                if kind == "mesh":
                    vertices, faces = [], []
                    for part in child:
                        if _local(part.tag) == "vertices":
                            vertices = [(float(v.get("x")), float(v.get("y")), float(v.get("z"))) for v in part]
                        elif _local(part.tag) == "triangles":
                            faces = [(int(t.get("v1")), int(t.get("v2")), int(t.get("v3"))) for t in part]
                    result.extend((vertices[a], vertices[b], vertices[c]) for a, b, c in faces)
                elif kind == "components":
                    for component in child:
                        target = member
                        for attribute, value in component.attrib.items():
                            if _local(attribute) == "path":
                                target = value
                        place = _matrix(component.get("transform"))
                        inner = triangles_of(target, component.get("objectid"), depth + 1)
                        result.extend(tuple(place(p) for p in t) for t in inner)
            return result

        main = "3D/3dmodel.model"
        if main not in names:
            candidates = [n for n in names if n.lower().endswith(".model")]
            if not candidates:
                raise MeshError(f"{path} contains no 3D model")
            main = candidates[0]
        root, objects = model(main)
        items = []
        for element in root.iter():
            if _local(element.tag) != "item":
                continue
            object_id = element.get("objectid")
            place = _matrix(element.get("transform"))
            triangles = [tuple(place(p) for p in t) for t in triangles_of(main, object_id)]
            if triangles:
                name = (objects.get(object_id).get("name") if object_id in objects else None) or f"object{object_id}"
                items.append((re.sub(r"[^\w.-]+", "_", name).strip("_") or f"object{object_id}", triangles))
        if not items:
            raise MeshError(f"{path} contains no printable object")
        return items
