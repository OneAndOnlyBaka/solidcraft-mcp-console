"""Warping of a printed part: the print built up in bands that shrink.

The part is cut into height bands along the build direction. Band after band
is added on top of what is already there, stuck to the bed, and then shrinks
by the strain it picks up while cooling from the temperature at which the
plastic stops flowing to the temperature of its surroundings. After the last
band the whole part cools to room temperature and is taken off the bed.

The part is modelled as equal box-shaped cells, taken from an STL or from the
surface of a STEP file: bosses, pockets and lettering cost nothing extra, and
every band is a clean layer of cells. A cell that the part fills only partly
counts with that share of stiffness and shrinkage, which keeps walls close to
their real thickness. All cells share one element matrix (8 nodes plus the
incompatible bending modes of Wilson/Taylor, so a wall one cell thick still
bends correctly). Linear elastic throughout; what the model leaves out is
listed in the server's notes.
"""

import struct

import gmsh
import numpy as np
import scipy.ndimage as ndi
import scipy.sparse as sp

import fem
from fem import FemError, Solver

SUB = 3            # sample columns per cell edge when measuring how full a cell is
KEEP = 0.15        # cells filled less than this are left out
CORNERS = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]])


# --------------------------------------------------------------------------
# STL to cells
# --------------------------------------------------------------------------
def read_stl(path):
    """Triangles (T, 3, 3) of a binary or ASCII STL."""
    with open(path, "rb") as fh:
        data = fh.read()
    count = struct.unpack("<I", data[80:84])[0] if len(data) >= 84 else -1
    if count > 0 and len(data) == 84 + 50 * count:
        record = np.dtype([("normal", "<f4", 3), ("v", "<f4", (3, 3)), ("extra", "<u2")])
        triangles = np.frombuffer(data, dtype=record, offset=84)["v"].astype(float)
    else:
        points = [line.split()[1:4] for line in data.splitlines() if line.split()[:1] == [b"vertex"]]
        try:
            triangles = np.array(points, dtype=float).reshape(-1, 3, 3)
        except ValueError:
            raise FemError(f"{path} is not a readable STL file")
    if not len(triangles) or not np.isfinite(triangles).all():
        raise FemError(f"{path} is not a readable STL file")
    return triangles


def read_solid(path):
    """Triangles of the surface of a STEP/IGES/BREP body."""
    with fem.geometry(path):
        lo, hi = fem.model_box()
        gmsh.option.setNumber("Mesh.ElementOrder", 1)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 24)
        gmsh.option.setNumber("Mesh.MeshSizeMax", float(np.linalg.norm(hi - lo)) / 20.0)
        try:
            gmsh.model.mesh.generate(2)
        except Exception as error:
            raise FemError(f"the surface could not be meshed ({error}); export the part as STL and use that")
        tags, coords, _ = gmsh.model.mesh.getNodes()
        index = np.zeros(int(tags.max()) + 1, dtype=np.int64)
        index[tags.astype(np.int64)] = np.arange(len(tags))
        _, corners = gmsh.model.mesh.getElementsByType(2)
        volume = sum(gmsh.model.occ.getMass(3, tag) for _, tag in gmsh.model.getEntities(3))
        return coords.reshape(-1, 3)[index[corners.astype(np.int64)]].reshape(-1, 3, 3), float(volume)


def frame(build):
    """Rotation whose third row is the build direction; keeps the axes if that is z."""
    d = np.asarray(build, dtype=float)
    if d[2] > 0.999999:
        return np.eye(3)
    helper = np.eye(3)[int(np.argmin(np.abs(d)))]
    a = np.cross(helper, d)
    a /= np.linalg.norm(a)
    return np.array([a, np.cross(d, a), d])


def crossings(triangles, xs, ys):
    """Heights at which the vertical line through each sample column meets the surface."""
    # a hair off the grid, so that lines do not run along edges and faces of the part
    nudge = 1e-4 * np.array([xs[1] - xs[0], ys[1] - ys[0]]) if len(xs) > 1 and len(ys) > 1 else np.zeros(2)
    xs, ys = xs + nudge[0] * 1.37, ys + nudge[1] * 0.71
    columns, heights = [], []
    for a, b, c in triangles:
        area = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
        if area == 0.0:
            continue
        i0, i1 = np.searchsorted(xs, (min(a[0], b[0], c[0]), max(a[0], b[0], c[0])))
        j0, j1 = np.searchsorted(ys, (min(a[1], b[1], c[1]), max(a[1], b[1], c[1])))
        if i0 == i1 or j0 == j1:
            continue
        x, y = xs[i0:i1, None], ys[None, j0:j1]
        w1 = ((x - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (y - a[1])) / area
        w2 = ((b[0] - a[0]) * (y - a[1]) - (x - a[0]) * (b[1] - a[1])) / area
        i, j = np.nonzero((w1 >= 0) & (w2 >= 0) & (w1 + w2 <= 1))
        if len(i):
            columns.append((i + i0) * len(ys) + j + j0)
            heights.append(a[2] + w1[i, j] * (b[2] - a[2]) + w2[i, j] * (c[2] - a[2]))
    if not columns:
        raise FemError("the STL encloses no volume")
    return np.concatenate(columns), np.concatenate(heights)


def fill(triangles, cell, layer):
    """How full each cell is (nx, ny, nz), the share of its floor on the bed, and how many columns were unclear."""
    lo, hi = triangles.min(axis=(0, 1)), triangles.max(axis=(0, 1))
    shape = np.maximum(np.ceil((hi - lo) / [cell, cell, layer] - 1e-6).astype(int), 1)
    xs = lo[0] + (np.arange(shape[0] * SUB) + 0.5) * cell / SUB
    ys = lo[1] + (np.arange(shape[1] * SUB) + 0.5) * cell / SUB
    column, z = crossings(triangles, xs, ys)
    order = np.lexsort((z, column))
    column, z = column[order], z[order]
    starts = np.flatnonzero(np.r_[True, column[1:] != column[:-1]])
    counts = np.diff(np.r_[starts, len(column)])
    odd = int((counts % 2).sum())
    good = np.repeat(counts % 2 == 0, counts)
    column, z = column[good], z[good]
    bottom, top, column = z[0::2] - lo[2], z[1::2] - lo[2], column[0::2]
    i, j = (column // len(ys)) // SUB, (column % len(ys)) // SUB
    full = np.zeros(shape)
    for k in range(shape[2]):
        part = np.clip(np.minimum(top, (k + 1) * layer) - np.maximum(bottom, k * layer), 0, None)
        hit = part > 0
        np.add.at(full[:, :, k], (i[hit], j[hit]), part[hit])
    full /= layer * SUB * SUB
    floor = np.zeros(shape[:2])
    touching = bottom < min(0.15, 0.25 * layer)  # the first printed layer evens out less than this
    np.add.at(floor, (i[touching], j[touching]), 1.0 / SUB ** 2)
    return np.minimum(full, 1.0), floor, lo, odd, len(starts)


# --------------------------------------------------------------------------
# One element for all cells
# --------------------------------------------------------------------------
def element(D, size):
    """Stiffness (24, 24), load of a unit expansion (24,) and centre strain matrix (6, 24)."""
    size = np.asarray(size, dtype=float)
    det = float(np.prod(size)) / 8.0
    sign = CORNERS * 2.0 - 1.0
    unit = D @ np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0])

    def strains(dN):
        return fem.strain_matrix((dN * 2.0 / size)[None])[0]

    def corner_modes(p):
        g = 1.0 + sign * p
        return np.column_stack([sign[:, 0] * g[:, 1] * g[:, 2], sign[:, 1] * g[:, 0] * g[:, 2],
                                sign[:, 2] * g[:, 0] * g[:, 1]]) / 8.0

    point = 1.0 / np.sqrt(3.0)
    Kuu, Kua, Kaa, F = np.zeros((24, 24)), np.zeros((24, 9)), np.zeros((9, 9)), np.zeros(24)
    for p in sign * point:
        B, G = strains(corner_modes(p)), strains(np.diag(-2.0 * p))
        Kuu += det * B.T @ D @ B
        Kua += det * B.T @ D @ G
        Kaa += det * G.T @ D @ G
        F += det * B.T @ unit
    return Kuu - Kua @ np.linalg.solve(Kaa, Kua.T), F, strains(corner_modes(np.zeros(3))), unit


# --------------------------------------------------------------------------
# Solver
# --------------------------------------------------------------------------
class TooManyCells(FemError):
    pass


def tidy(cell):
    return round(float(np.ceil(round(cell / 0.05, 6))) * 0.05, 2)


def simulate(path, material, build, bands, shrink_of, cooldown_of, cell=None, max_cells=60000,
             supports=True):
    """Build the part band by band, cool it, release it.

    shrink_of(height above the bed) is the strain a band loses after it is
    laid down; cooldown_of(height) what is left to lose once the print is done.
    With `supports`, undersides above open air are held like the bed holds the
    part, until it is taken off.
    """
    if path.lower().endswith(".stl"):
        triangles = read_stl(path)
        corners = triangles - triangles.min(axis=(0, 1))
        volume = abs(float(np.einsum("ij,ij->i", corners[:, 0], np.cross(corners[:, 1], corners[:, 2])).sum()) / 6.0)
    else:
        triangles, volume = read_solid(path)
    Q = frame(build)
    triangles = triangles @ Q.T
    size = triangles.max(axis=(0, 1)) - triangles.min(axis=(0, 1))
    height = float(size[2])
    if height <= 0:
        raise FemError("the part has no height along the build direction")
    if volume <= 0:
        raise FemError("the file encloses no volume")
    chosen = cell is not None
    if chosen and not float(cell) > 0:
        raise FemError("cell_mm must be positive")
    # a size picked here is a multiple of 0.05 mm, so that another run can be given exactly the same one
    cell = float(cell) if chosen else tidy(max((volume / (0.6 * max_cells)) ** (1.0 / 3.0), min(size) / 200.0, 0.2))
    for _ in range(12):
        # whole cells per band, not much flatter than wide
        per_band = max(1, int(round(height / bands / cell)))
        layer = height / (bands * per_band)
        if np.prod(np.ceil(size / [cell, cell, layer])) > 6e7:
            raise FemError("cell_mm is far too small for a part of this size")
        full, floor, lo, odd, columns = fill(triangles, cell, layer)
        solid = full > KEEP
        if solid.sum() <= max_cells:
            break
        if chosen:
            raise TooManyCells(f"cell_mm {cell:g} gives {int(solid.sum())} cells, more than the limit of {max_cells}; "
                               "use larger cells or raise max_cells")
        cell = tidy(cell * max(1.04, (solid.sum() / max_cells) ** (1.0 / 3.0)))
    else:
        raise FemError(f"the part needs more than {max_cells} cells; raise max_cells")
    if odd > 0.02 * columns:
        raise FemError("the STL is not closed (its surface has holes), so inside and outside cannot be told apart; "
                       "repair it or export it again")
    label, pieces = ndi.label(solid)
    left_out = 0.0
    if pieces > 1:  # one part: crumbs smaller than a cell are dropped, a second body is an error
        weight = ndi.sum_labels(full, label, np.arange(1, pieces + 1))
        largest = int(weight.argmax()) + 1
        left_out = float(weight.sum() - weight[largest - 1]) / float(weight.sum())
        if left_out > 0.02:
            raise FemError(f"the STL holds {pieces} separate bodies at this cell size; simulate one part at a time, "
                           "or use a smaller cell_mm if thin bridges were lost")
        solid = label == largest

    index = np.argwhere(solid)
    share = full[solid]
    number = -np.ones(np.array(solid.shape) + 1, dtype=np.int64)
    grid = (index[:, None, :] + CORNERS[None]).reshape(-1, 3)
    number[tuple(grid.T)] = 0
    used = np.argwhere(number == 0)
    number[tuple(used.T)] = np.arange(len(used))
    cells = number[tuple(grid.T)].reshape(-1, 8)
    local = used * [cell, cell, layer]
    count = len(local)
    dofs = (3 * cells[:, :, None] + np.arange(3)).reshape(len(cells), 24)

    on_bed = (index[:, 2] == 0) & (floor[index[:, 0], index[:, 1]] > 0)
    if not on_bed.any():
        raise FemError("nothing flat lies at the bottom along the build direction; "
                       "orient the part as it is printed or give build_direction")
    bed_share = np.where(on_bed, floor[index[:, 0], index[:, 1]], 0.0)
    bed_nodes = np.unique(cells[on_bed][:, :4])
    held = (3 * bed_nodes[:, None] + np.arange(3)).ravel()

    if supports:
        carried = np.zeros(count, dtype=bool)
        carried[cells[:, 4:].ravel()] = True  # has the part below it
        hanging = np.flatnonzero(~carried & (used[:, 2] > 0))
        held = np.concatenate([held, (3 * hanging[:, None] + np.arange(3)).ravel()])

    D = fem.elasticity(material["E"], material["nu"])
    Ke, Fe, B0, unit = element(D, (cell, cell, layer))
    band = index[:, 2] // per_band
    band_height = (np.arange(bands) + 0.5) * height / bands
    moved, grown, u = np.zeros((len(cells), 24)), np.zeros(len(cells)), np.zeros(3 * count)
    block = np.full(3, 6.0 * cell)

    def matrix(active):
        rows = np.repeat(dofs[active], 24, axis=1).ravel()
        cols = np.tile(dofs[active], (1, 24)).ravel()
        values = (share[active, None] * Ke.ravel()).ravel()
        return sp.coo_matrix((values, (rows, cols)), shape=(3 * count, 3 * count)).tocsr()

    def forces():
        """Nodal forces of the stress that is in the cells."""
        out = np.zeros(3 * count)
        np.add.at(out, dofs.ravel(), (share[:, None] * (moved @ Ke - grown[:, None] * Fe)).ravel())
        return out

    def still(active, du):
        """Take the drift out of pieces that have no link to the bed yet (without supports)."""
        piece, pieces = ndi.label(occupied(active), structure=np.ones((3, 3, 3)))
        of_cell = piece[tuple(index[active].T)]
        grounded = np.unique(piece[tuple(index[active & on_bed].T)])
        for number in np.setdiff1d(np.arange(1, pieces + 1), grounded):
            own = np.unique(cells[active][of_cell == number])
            r = (local[own] - local[own].mean(axis=0)) / cell
            rigid = np.zeros((3 * len(own), 6))
            for axis in range(3):
                rigid[axis::3, axis] = 1.0
                rigid[:, 3 + axis] = np.cross(np.eye(3)[axis], r).ravel()
            at = (3 * own[:, None] + np.arange(3)).ravel()
            du[at] -= rigid @ np.linalg.lstsq(rigid, du[at], rcond=None)[0]

    def occupied(active):
        there = np.zeros(solid.shape, dtype=bool)
        there[tuple(index[active].T)] = True
        return there

    def step(active, strain):
        present = np.zeros(3 * count, dtype=bool)
        present[dofs[active].ravel()] = True
        present[held] = False
        free = np.flatnonzero(present)
        f = np.zeros(3 * count)
        np.add.at(f, dofs[active].ravel(), ((share * strain)[active, None] * Fe).ravel())
        du = np.zeros(3 * count)
        du[free] = Solver(matrix(active), local, free, block).solve(f)
        if not supports:
            still(active, du)
        moved[active] += du[dofs[active]]
        grown[active] += strain[active]
        return du

    area = np.bincount(cells[on_bed][:, :4].ravel(), np.repeat(bed_share[on_bed] * cell * cell / 4.0, 4), count)

    def bed_pull():
        """Tension on the bed at its nodes: what holds each node down, over the area it stands for."""
        force = -forces()[3 * bed_nodes + 2]
        return force / np.maximum(area[bed_nodes], 0.25 * cell * cell / 4.0)

    for k in range(bands):
        u += step(band <= k, np.where(band == k, -shrink_of(band_height[k]), 0.0))
    pull_printed = bed_pull()
    u += step(np.ones(len(cells), dtype=bool), -np.array([cooldown_of(h) for h in band_height])[band])
    pull_cooled = bed_pull()
    across = ((moved @ B0.T) @ D.T)[:, 2] - grown * unit[2]

    K = matrix(np.ones(len(cells), dtype=bool))
    everything = np.arange(3 * count)
    du = Solver(K, local, everything, block).solve(-forces())
    u += du

    # outer faces of the cells, as triangles for the picture
    padded = np.pad(solid, 1)
    inner = padded[1:-1, 1:-1, 1:-1]
    surface = {}
    for tag, (shift, quad) in enumerate((((-1, 0, 0), (0, 4, 7, 3)), ((1, 0, 0), (1, 2, 6, 5)), ((0, -1, 0), (0, 1, 5, 4)),
                                         ((0, 1, 0), (3, 7, 6, 2)), ((0, 0, -1), (0, 3, 2, 1)), ((0, 0, 1), (4, 5, 6, 7)))):
        neighbour = np.roll(padded, [-s for s in shift], axis=(0, 1, 2))[1:-1, 1:-1, 1:-1]
        open_faces = (inner & ~neighbour)[solid]
        if open_faces.any():
            quads = cells[open_faces][:, quad]
            surface[tag] = np.concatenate([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]])
    nodal = np.zeros(count)
    nodal[bed_nodes] = pull_printed
    return {
        "nodes": (local + lo) @ Q, "cells": cells, "surface": surface, "u": u.reshape(-1, 3) @ Q,
        "bed_nodes": bed_nodes, "bed_area": area[bed_nodes], "pull_printed": pull_printed, "pull_cooled": pull_cooled,
        "pull_nodal": nodal, "across": across, "across_at": ((index + 0.5) * [cell, cell, layer] + lo) @ Q,
        "across_height": (index[:, 2] + 0.5) * layer, "height": height, "band_height": band_height, "bands": bands,
        "cell": cell, "layer": layer, "count": len(cells), "volume": volume, "left_out": left_out,
        "cell_volume": float(share.sum() * cell * cell * layer),
        "size": np.abs(triangles.max(axis=(0, 1)) - lo),
    }


def worst_pull(result, pull, portion=0.05):
    """Mean tension over the most loaded `portion` of the contact area, and where it peaks."""
    area = result["bed_area"]
    order = np.argsort(-pull)
    running = np.cumsum(area[order])
    chosen = order[: int(np.searchsorted(running, portion * area.sum())) + 1]
    return (float((pull[chosen] * area[chosen]).sum() / area[chosen].sum()),
            result["nodes"][result["bed_nodes"][chosen[0]]], float(area.sum()))


def flatness(nodes, d, index, u):
    """How far the points `index` leave a plane after moving by u: (range, residual per point)."""
    axis = np.eye(3)[int(np.argmin(np.abs(d)))]
    a = np.cross(d, axis)
    a /= np.linalg.norm(a)
    b = np.cross(d, a)
    points = nodes[index] + u[index]
    design = np.column_stack([np.ones(len(index)), points @ a, points @ b])
    lift = points @ d
    fit, *_ = np.linalg.lstsq(design, lift, rcond=None)
    residual = lift - design @ fit
    return float(residual.max() - residual.min()), residual


def write_vtk(path, result, distortion):
    nodes, cells = result["nodes"], result["cells"]
    with open(path, "w", encoding="ascii") as fh:
        fh.write("# vtk DataFile Version 3.0\nwarping\nASCII\nDATASET UNSTRUCTURED_GRID\n")
        fh.write(f"POINTS {len(nodes)} double\n")
        np.savetxt(fh, nodes, fmt="%.6g")
        fh.write(f"CELLS {len(cells)} {len(cells) * 9}\n")
        np.savetxt(fh, np.hstack([np.full((len(cells), 1), 8), cells]), fmt="%d")
        fh.write(f"CELL_TYPES {len(cells)}\n")
        np.savetxt(fh, np.full(len(cells), 12), fmt="%d")
        fh.write(f"POINT_DATA {len(nodes)}\nVECTORS displacement_mm double\n")
        np.savetxt(fh, result["u"], fmt="%.6g")
        fh.write("VECTORS distortion_mm double\n")
        np.savetxt(fh, distortion, fmt="%.6g")
        fh.write("SCALARS bed_pull_MPa double 1\nLOOKUP_TABLE default\n")
        np.savetxt(fh, result["pull_nodal"], fmt="%.6g")
        fh.write(f"CELL_DATA {len(cells)}\nSCALARS tension_across_layers_MPa double 1\nLOOKUP_TABLE default\n")
        np.savetxt(fh, result["across"], fmt="%.6g")
