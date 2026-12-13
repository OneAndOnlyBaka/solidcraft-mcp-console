"""Linear static stress analysis of one solid part.

Gmsh reads the STEP file and meshes it with 10-node tetrahedra; the
stiffness matrix is assembled with NumPy and solved with SciPy. Small
displacements, one isotropic linear-elastic material, loads as total forces
on faces plus optional self weight. Units: mm, N, MPa.

This is a design aid, not a verification: see the notes the result carries.
"""

import contextlib
import math
import struct
import zlib

import gmsh
import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla


class FemError(Exception):
    pass


AXES = {"x": 0, "y": 1, "z": 2}
# midside node k of a Gmsh 10-node tetrahedron lies between these corners
EDGES = ((0, 1), (1, 2), (0, 2), (0, 3), (2, 3), (1, 3))
# barycentric coordinates of the 10 nodes
NODE_L = np.zeros((10, 4))
for _i in range(4):
    NODE_L[_i, _i] = 1.0
for _k, (_a, _b) in enumerate(EDGES):
    NODE_L[4 + _k, _a] = NODE_L[4 + _k, _b] = 0.5
# 4-point rule, exact for the quadratic integrand of a straight-sided element
_A, _B = 0.5854101966249685, 0.1381966011250105
GAUSS_L = np.full((4, 4), _B) + np.eye(4) * (_A - _B)
GAUSS_W = 1.0 / 24.0
# d(barycentric)/d(reference coordinates)
DL = np.array([[-1.0, -1.0, -1.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]])


def shape(L):
    """Shape functions (10,) and their reference derivatives (10, 3) at L."""
    N = np.empty(10)
    dNdL = np.zeros((10, 4))
    for i in range(4):
        N[i] = L[i] * (2 * L[i] - 1)
        dNdL[i, i] = 4 * L[i] - 1
    for k, (a, b) in enumerate(EDGES):
        N[4 + k] = 4 * L[a] * L[b]
        dNdL[4 + k, a] = 4 * L[b]
        dNdL[4 + k, b] = 4 * L[a]
    return N, dNdL @ DL


def elasticity(E, nu):
    lam = E * nu / ((1 + nu) * (1 - 2 * nu))
    mu = E / (2 * (1 + nu))
    D = np.zeros((6, 6))
    D[:3, :3] = lam
    D[np.arange(3), np.arange(3)] = lam + 2 * mu
    D[np.arange(3, 6), np.arange(3, 6)] = mu
    return D


def gradients(X, dN):
    """Physical shape-function gradients (E, 10, 3) and det J (E,)."""
    J = np.einsum("eni,nj->eij", X, dN)
    det = np.linalg.det(J)
    return np.einsum("nj,eji->eni", dN, np.linalg.inv(J)), det


def strain_matrix(G):
    """B (E, 6, 3 * nodes) for strains [xx, yy, zz, xy, yz, zx] (engineering shear)."""
    E = G.shape[0]
    B = np.zeros((E, 6, 3 * G.shape[1]))
    B[:, 0, 0::3] = G[:, :, 0]
    B[:, 1, 1::3] = G[:, :, 1]
    B[:, 2, 2::3] = G[:, :, 2]
    B[:, 3, 0::3] = G[:, :, 1]
    B[:, 3, 1::3] = G[:, :, 0]
    B[:, 4, 1::3] = G[:, :, 2]
    B[:, 4, 2::3] = G[:, :, 1]
    B[:, 5, 0::3] = G[:, :, 2]
    B[:, 5, 2::3] = G[:, :, 0]
    return B



# --------------------------------------------------------------------------
# Geometry (Gmsh session)
# --------------------------------------------------------------------------
def _load(path):
    """Start a fresh Gmsh session with the part in it."""
    if gmsh.isInitialized():
        gmsh.finalize()
    gmsh.initialize(readConfigFiles=False, interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("General.NumThreads", 4)
    # boxes from a triangulation: those from spline control points can be several times too large
    gmsh.option.setNumber("Geometry.OCCBoundsUseStl", 1)
    gmsh.model.add("part")
    try:
        gmsh.model.occ.importShapes(path)
        gmsh.model.occ.synchronize()
    except Exception as error:
        raise FemError(f"cannot read {path}: {error}")
    volumes = gmsh.model.getEntities(3)
    if not volumes:
        raise FemError("the file contains no solid body (surfaces only?); export a solid as STEP")
    if len(volumes) > 1:
        # one part: bodies that touch or overlap are joined
        try:
            gmsh.model.occ.fuse(volumes[:1], volumes[1:])
            gmsh.model.occ.synchronize()
        except Exception as error:
            raise FemError(f"the file has {len(volumes)} bodies that could not be joined: {error}")
        if len(gmsh.model.getEntities(3)) > 1:
            raise FemError(f"the file has {len(gmsh.model.getEntities(3))} separate bodies; "
                           "analyse one part at a time (export only that body)")


@contextlib.contextmanager
def geometry(path):
    """Open a STEP/IGES/BREP file; yields once the solid is loaded."""
    try:
        _load(path)
        yield
    finally:
        if gmsh.isInitialized():
            gmsh.finalize()


def model_box():
    x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(-1, -1)
    return np.array([x0, y0, z0]), np.array([x1, y1, z1])


def faces():
    """The faces of the solid: id, kind, area, centre, bounding box."""
    listed = []
    for _, tag in gmsh.model.getEntities(2):
        box = gmsh.model.getBoundingBox(2, tag)
        entry = {
            "face": tag,
            "kind": gmsh.model.getType(2, tag).lower(),
            "area_mm2": round(gmsh.model.occ.getMass(2, tag), 3),
            "centre": [round(v, 3) for v in gmsh.model.occ.getCenterOfMass(2, tag)],
            "min": [round(v, 3) for v in box[:3]],
            "max": [round(v, 3) for v in box[3:]],
        }
        if entry["kind"] == "plane":
            try:
                bounds = gmsh.model.getParametrizationBounds(2, tag)
                middle = [(bounds[0][0] + bounds[1][0]) / 2, (bounds[0][1] + bounds[1][1]) / 2]
                entry["normal"] = [round(v, 3) + 0.0 for v in gmsh.model.getNormal(tag, middle)]
            except Exception:
                pass
        listed.append(entry)
    return listed


def select(selector, what):
    """Face ids for a selector: id(s), a point on the face, or a side."""
    tags = [tag for _, tag in gmsh.model.getEntities(2)]
    if isinstance(selector, (int, float)) and not isinstance(selector, bool):
        selector = {"face": int(selector)}
    if isinstance(selector, list):
        found = []
        for item in selector:
            found += select(item, what)
        return sorted(set(found))
    if not isinstance(selector, dict):
        raise FemError(f"{what}: a face is given as an id, {{\"point\": [x, y, z]}} or {{\"side\": \"-z\"}}")
    if "face" in selector or "faces" in selector:
        wanted = selector.get("faces") or [selector["face"]]
        missing = [t for t in wanted if int(t) not in tags]
        if missing:
            raise FemError(f"{what}: no face {missing[0]}; the part has faces {min(tags)} to {max(tags)} (see list_faces)")
        return [int(t) for t in wanted]
    lo, hi = model_box()
    tolerance = 1e-3 * float(np.linalg.norm(hi - lo))
    if "point" in selector:
        point = [float(v) for v in selector["point"]]
        if len(point) != 3:
            raise FemError(f"{what}: point is [x, y, z]")
        best, distance = None, float("inf")
        for tag in tags:
            closest, _ = gmsh.model.getClosestPoint(2, tag, point)
            # the closest point may lie on the surface beyond the face's edge,
            # so the distance to the face's bounding box counts as well
            box = gmsh.model.getBoundingBox(2, tag)
            outside = math.dist(point, [min(max(point[i], box[i]), box[i + 3]) for i in range(3)])
            d = max(math.dist(closest, point), outside)
            if d < distance:
                best, distance = tag, d
        if distance > max(10 * tolerance, 0.05):
            raise FemError(f"{what}: the point {point} is {distance:.2f} mm away from the nearest face "
                           f"(face {best}); give a point on the face")
        return [best]
    if "side" in selector:
        side = str(selector["side"]).lower().strip()
        if len(side) != 2 or side[0] not in "+-" or side[1] not in AXES:
            raise FemError(f"{what}: side is one of -x, +x, -y, +y, -z, +z")
        axis = AXES[side[1]]
        level = lo[axis] if side[0] == "-" else hi[axis]
        found = []
        for tag in tags:
            box = gmsh.model.getBoundingBox(2, tag)
            if abs(box[axis] - level) < 10 * tolerance and abs(box[axis + 3] - level) < 10 * tolerance:
                found.append(tag)
        if not found:
            raise FemError(f"{what}: the part has no flat face on its {side} side")
        return found
    raise FemError(f"{what}: a face is given as an id, {{\"point\": [x, y, z]}} or {{\"side\": \"-z\"}}")


def _tetrahedra(path, size):
    """Mesh the open geometry with elements up to `size`; returns the size that worked.

    Where a rounding runs out almost flat into a face, coarse triangles of one
    cut through the other and the volume cannot be filled. Another surface
    mesher usually avoids that; if not, smaller elements do. After a failure
    a Gmsh session yields no volume mesh any more, so each new try starts a new
    one (the face numbers stay the same).
    """
    reason = None
    for shrink in (1.0, 0.7, 0.5):
        for algorithm in (6, 1):  # Frontal-Delaunay (Gmsh's default), MeshAdapt
            if reason:
                _load(path)
            gmsh.model.mesh.clear()
            gmsh.option.setNumber("Mesh.ElementOrder", 2)
            gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)  # straight edges: no inverted elements
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 10)
            gmsh.option.setNumber("Mesh.Algorithm3D", 1)
            gmsh.option.setNumber("Mesh.MeshSizeMax", size * shrink)
            gmsh.option.setNumber("Mesh.MeshSizeMin", size * shrink / 8.0)
            gmsh.option.setNumber("Mesh.Algorithm", algorithm)
            try:
                gmsh.model.mesh.generate(3)
            except Exception as error:
                reason = reason or error
                continue
            if len(gmsh.model.mesh.getElementsByType(11)[0]):
                return size * shrink
            reason = reason or "no volume elements; is the body a closed solid?"
    raise FemError(f"meshing failed, also with smaller elements: {reason}")


def mesh(path, size, max_nodes):
    """Second-order tetrahedra; coarsened if the mesh would get too large."""
    lo, hi = model_box()
    diagonal = float(np.linalg.norm(hi - lo))
    chosen = size is not None
    size = float(size) if chosen else diagonal / 18.0
    for attempt in range(5):
        used = _tetrahedra(path, size)
        tags, coords, _ = gmsh.model.mesh.getNodes()
        if len(tags) <= max_nodes:
            break
        if chosen:
            raise FemError(f"mesh_size {used:g} mm gives {len(tags)} nodes, more than the limit of {max_nodes}; "
                           "use a larger mesh_size or raise max_nodes")
        size *= 1.35
    else:
        raise FemError(f"the part needs more than {max_nodes} nodes even with a coarse mesh; raise max_nodes")
    index = np.zeros(int(tags.max()) + 1, dtype=np.int64)
    index[tags.astype(np.int64)] = np.arange(len(tags))
    nodes = coords.reshape(-1, 3)
    _, tets = gmsh.model.mesh.getElementsByType(11)
    if len(tets) == 0:
        raise FemError("meshing produced no volume elements; is the body a closed solid?")
    tets = index[tets.astype(np.int64)].reshape(-1, 10)
    surface = {}
    for _, tag in gmsh.model.getEntities(2):
        _, tris = gmsh.model.mesh.getElementsByType(9, tag)
        surface[tag] = index[tris.astype(np.int64)].reshape(-1, 6)
    return nodes, tets, surface, used


# --------------------------------------------------------------------------
# Solver
# --------------------------------------------------------------------------
class Solver:
    """Conjugate gradients with a coarse grid of blocks that move as rigid bodies."""

    def __init__(self, K, points, free, block):
        self.free = free
        self.K = K[free][:, free]
        self.diagonal = self.K.diagonal()
        node, axis = free // 3, free % 3
        cells = np.floor((points[node] - points.min(axis=0)) / block + 1e-9).astype(np.int64)
        _, group = np.unique(cells, axis=0, return_inverse=True)
        group = group.ravel()
        members = np.bincount(group)
        centre = np.column_stack([np.bincount(group, points[node, k]) / members for k in range(3)])
        r = (points[node] - centre[group]) / block
        rows, cols, values = [np.arange(len(free))], [6 * group + axis], [np.ones(len(free))]
        for turn in range(3):  # displacement of a turn about each axis: e x r
            turned = np.cross(np.eye(3)[turn], r)
            rows.append(np.arange(len(free)))
            cols.append(6 * group + 3 + turn)
            values.append(turned[np.arange(len(free)), axis])
        Z = sp.csr_matrix((np.concatenate(values), (np.concatenate(rows), np.concatenate(cols))),
                          shape=(len(free), 6 * len(members)))
        coarse = (Z.T @ self.K @ Z).tocsc()
        # blocks with too few nodes to turn, and parts that float, leave zero rows: hold them softly
        coarse = coarse + sp.identity(coarse.shape[0], format="csc") * (1e-9 * coarse.diagonal().max())
        self.Z, self.Zt, self.coarse = Z, Z.T.tocsr(), spla.splu(coarse)

    def precondition(self, v):
        return v / self.diagonal + self.Z @ self.coarse.solve(self.Zt @ v)

    def solve(self, f, tolerance=1e-6, limit=6000):
        b = f[self.free]
        norm = np.linalg.norm(b)
        if norm == 0:
            return np.zeros_like(b)
        x, info = spla.cg(self.K, b, rtol=tolerance, maxiter=limit,
                          M=spla.LinearOperator(self.K.shape, self.precondition))
        if info != 0 or not np.isfinite(x).all():
            raise FemError("the solver did not converge; try another element size")
        return x


def solve(nodes, tets, surface, material, fixed, loads, gravity):
    """Displacements (N, 3), nodal stresses (N, 6) and bookkeeping."""
    count = len(nodes)
    X = nodes[tets]
    D = elasticity(material["E"], material["nu"])
    dofs = (3 * tets[:, :, None] + np.arange(3)).reshape(len(tets), 30)

    Ke = np.zeros((len(tets), 30, 30))
    body = np.zeros((len(tets), 10))
    volume = 0.0
    for L in GAUSS_L:
        N, dN = shape(L)
        G, det = gradients(X, dN)
        if (det <= 0).any():
            raise FemError("the mesh has inverted elements; try a different mesh_size")
        B = strain_matrix(G)
        Ke += np.einsum("eai,ab,ebj,e->eij", B, D, B, det * GAUSS_W, optimize=True)
        body += np.outer(det * GAUSS_W, N)
        volume += float(det.sum() * GAUSS_W)
    rows = np.repeat(dofs, 30, axis=1).ravel()
    cols = np.tile(dofs, (1, 30)).ravel()
    K = sp.coo_matrix((Ke.ravel(), (rows, cols)), shape=(3 * count, 3 * count)).tocsr()
    del Ke, rows, cols

    f = np.zeros(3 * count)
    applied = np.zeros(3)
    for face_tags, force in loads:
        triangles = np.concatenate([surface[t] for t in face_tags])
        p = nodes[triangles[:, :3]]
        areas = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
        total = areas.sum()
        if total <= 0:
            raise FemError("a loaded face has no area")
        # uniform traction on a quadratic triangle: a third at each midside node
        share = np.repeat(areas / total / 3.0, 3)
        for axis in range(3):
            np.add.at(f, 3 * triangles[:, 3:].ravel() + axis, share * force[axis])
        applied += force
    weight = np.zeros(3)
    if gravity is not None:
        # density in t/mm3 times 9810 mm/s2 gives N/mm3
        pull = material["density"] * 1e-9 * 9810.0 * np.asarray(gravity, dtype=float)
        for axis in range(3):
            np.add.at(f, 3 * tets.ravel() + axis, body.ravel() * pull[axis])
        weight = volume * pull

    fixed_nodes = np.unique(np.concatenate([surface[t].ravel() for t in fixed]))
    held = (3 * fixed_nodes[:, None] + np.arange(3)).ravel()
    free = np.setdiff1d(np.arange(3 * count), held)
    Kff = K[free][:, free].tocsc()
    u = np.zeros(3 * count)
    if len(free) <= 25000:
        method = "direct"
        try:
            u[free] = spla.splu(Kff).solve(f[free])
        except RuntimeError as error:
            raise FemError(f"the system is singular ({error}); is the part held well enough?")
    else:
        method = "conjugate gradient"
        spacing = (volume / len(tets)) ** (1.0 / 3.0)  # rough element size
        u[free] = Solver(K, nodes, free, np.full(3, 6.0 * spacing)).solve(f, tolerance=1e-8, limit=20000)
    if not np.isfinite(u).all():
        raise FemError("the solution is not finite; is the part held well enough?")
    reaction = (K @ u - f)[held].reshape(-1, 3).sum(axis=0)

    # stresses at the nodes of each element, averaged where elements meet
    Ue = u[dofs]
    stress = np.zeros((count, 6))
    hits = np.zeros(count)
    for local in range(10):
        _, dN = shape(NODE_L[local])
        G, _ = gradients(X, dN)
        s = np.einsum("ab,ebj,ej->ea", D, strain_matrix(G), Ue, optimize=True)
        np.add.at(stress, tets[:, local], s)
        np.add.at(hits, tets[:, local], 1.0)
    stress /= np.maximum(hits, 1.0)[:, None]
    return {
        "u": u.reshape(-1, 3), "stress": stress, "volume": volume, "method": method,
        "dofs": int(len(free)), "applied": applied + weight, "reaction": reaction, "fixed_nodes": fixed_nodes,
    }


def von_mises(stress):
    sx, sy, sz, sxy, syz, szx = stress.T
    return np.sqrt(0.5 * ((sx - sy) ** 2 + (sy - sz) ** 2 + (sz - sx) ** 2) + 3 * (sxy ** 2 + syz ** 2 + szx ** 2))


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------
def write_vtk(path, nodes, tets, u, stress):
    """Legacy VTK file (quadratic tetrahedra) for ParaView."""
    order = [0, 1, 2, 3, 4, 5, 6, 7, 9, 8]  # Gmsh -> VTK midside order
    with open(path, "w", encoding="ascii") as fh:
        fh.write("# vtk DataFile Version 3.0\nstress analysis\nASCII\nDATASET UNSTRUCTURED_GRID\n")
        fh.write(f"POINTS {len(nodes)} double\n")
        np.savetxt(fh, nodes, fmt="%.6g")
        fh.write(f"CELLS {len(tets)} {len(tets) * 11}\n")
        np.savetxt(fh, np.hstack([np.full((len(tets), 1), 10), tets[:, order]]), fmt="%d")
        fh.write(f"CELL_TYPES {len(tets)}\n")
        np.savetxt(fh, np.full(len(tets), 24), fmt="%d")
        fh.write(f"POINT_DATA {len(nodes)}\nVECTORS displacement_mm double\n")
        np.savetxt(fh, u, fmt="%.6g")
        fh.write("SCALARS von_mises_MPa double 1\nLOOKUP_TABLE default\n")
        np.savetxt(fh, von_mises(stress), fmt="%.6g")


RAMP = np.array([[40, 70, 200], [40, 170, 220], [60, 190, 90], [235, 215, 50], [225, 60, 45]], dtype=float)
VIEWS = {
    # right, up vectors of the picture in model coordinates
    "iso": ((0.7071, -0.7071, 0.0), (0.4082, 0.4082, 0.8165)),
    "front": ((1, 0, 0), (0, 0, 1)),
    "back": ((-1, 0, 0), (0, 0, 1)),
    "right": ((0, 1, 0), (0, 0, 1)),
    "left": ((0, -1, 0), (0, 0, 1)),
    "top": ((1, 0, 0), (0, 1, 0)),
    "bottom": ((1, 0, 0), (0, -1, 0)),
}


def colour(values, top):
    t = np.clip(values / top if top > 0 else values * 0, 0, 1) * (len(RAMP) - 1)
    low = np.minimum(t.astype(int), len(RAMP) - 2)
    part = (t - low)[:, None]
    return RAMP[low] * (1 - part) + RAMP[low + 1] * part


def render(nodes, surface, u, values, top, view="iso", width=900, exaggerate=None):
    """PNG of the deformed part, coloured by `values` (0..top)."""
    if view not in VIEWS:
        raise FemError(f"view is one of {', '.join(VIEWS)}")
    triangles = np.concatenate([t[:, :3] for t in surface.values()])
    span = float(np.linalg.norm(nodes.max(axis=0) - nodes.min(axis=0)))
    largest = float(np.linalg.norm(u, axis=1).max())
    if exaggerate is None:
        exaggerate = 0.05 * span / largest if largest > 0 else 1.0
    points = nodes + u * exaggerate
    right, up = (np.array(v, dtype=float) for v in VIEWS[view])
    right /= np.linalg.norm(right)
    up /= np.linalg.norm(up)
    toward = np.cross(right, up)  # points at the viewer
    px, py, depth = points @ right, points @ up, points @ toward
    margin = 20
    width = max(300, min(int(width), 2000))
    scale = (width - 2 * margin) / max(px.max() - px.min(), py.max() - py.min(), 1e-9)
    height = int((py.max() - py.min()) * scale) + 2 * margin
    sx = (px - px.min()) * scale + margin
    sy = height - margin - (py - py.min()) * scale
    image = np.full((height, width, 3), (28, 30, 34), dtype=np.uint8)
    zbuffer = np.full((height, width), -np.inf)

    corners = points[triangles]
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    lengths[lengths == 0] = 1.0
    light = np.abs((normals / lengths[:, None]) @ (toward * 0.8 + up * 0.5 + right * 0.3)) / 1.0
    shade = 0.45 + 0.55 * np.clip(light, 0, 1)
    colours = colour(values[triangles].mean(axis=1), top) * shade[:, None]
    for index in np.argsort(depth[triangles].mean(axis=1)):
        a, b, c = triangles[index]
        xs = (sx[a], sx[b], sx[c])
        ys = (sy[a], sy[b], sy[c])
        x0, x1 = max(int(min(xs)), 0), min(int(max(xs)) + 1, width - 1)
        y0, y1 = max(int(min(ys)), 0), min(int(max(ys)) + 1, height - 1)
        if x1 < x0 or y1 < y0:
            continue
        area = (xs[1] - xs[0]) * (ys[2] - ys[0]) - (xs[2] - xs[0]) * (ys[1] - ys[0])
        if abs(area) < 1e-9:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        w0 = ((xs[1] - gx) * (ys[2] - gy) - (xs[2] - gx) * (ys[1] - gy)) / area
        w1 = ((xs[2] - gx) * (ys[0] - gy) - (xs[0] - gx) * (ys[2] - gy)) / area
        w2 = 1.0 - w0 - w1
        z = w0 * depth[a] + w1 * depth[b] + w2 * depth[c]
        window = zbuffer[y0:y1 + 1, x0:x1 + 1]
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6) & (z > window)
        window[inside] = z[inside]
        image[y0:y1 + 1, x0:x1 + 1][inside] = colours[index]

    # colour bar along the left edge, low at the bottom
    bar = colour(np.linspace(top, 0, height - 2 * margin), top).astype(np.uint8)
    image[margin:height - margin, 4:12] = bar[:, None, :]

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + image[y].tobytes() for y in range(height))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))
    return png, exaggerate
