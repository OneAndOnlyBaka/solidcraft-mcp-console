"""Warping of a printed part: the print built up in bands that shrink.

The part is cut into height bands along the build direction. Band after band
is added on top of what is already there, stuck to the bed, and then shrinks
by the strain it picks up while cooling from the temperature at which the
plastic stops flowing to the temperature of its surroundings. After the last
band the whole part cools to room temperature and is taken off the bed.

Linear elastic throughout, same solid elements as the stress check. What it
leaves out is listed in the server's notes.
"""

import gmsh
import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

import fem
from fem import FemError


def stretch(build, factor):
    """Scale the open geometry along `build`, so the mesher makes flat elements."""
    d = np.asarray(build, dtype=float)
    A = np.eye(3) + (factor - 1.0) * np.outer(d, d)
    matrix = []
    for row in A:
        matrix += [float(v) for v in row] + [0.0]
    gmsh.model.occ.affineTransform(gmsh.model.getEntities(3), matrix)
    gmsh.model.occ.synchronize()
    return np.eye(3) + (1.0 / factor - 1.0) * np.outer(d, d)  # brings mesh nodes back


def layered_mesh(build, bands, size, max_nodes):
    """Mesh with elements flattened along the build direction where the part is low."""
    lo, hi = fem.model_box()
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    heights = corners @ np.asarray(build, dtype=float)
    height = float(heights.max() - heights.min())
    if height <= 0:
        raise FemError("the part has no height along the build direction")
    guess = float(size) if size else float(np.linalg.norm(hi - lo)) / 18.0
    factor = float(np.clip(guess * bands / height, 1.0, 12.0))
    back = stretch(build, factor) if factor > 1.01 else np.eye(3)
    nodes, tets, surface, used = fem.mesh(size, max_nodes)
    return nodes @ back.T, tets, surface, used, factor


def _solve(K, f, free):
    Kff = K[free][:, free].tocsc()
    if len(free) <= 30000:
        try:
            x = spla.splu(Kff).solve(f[free])
        except RuntimeError as error:
            raise FemError(f"the system is singular ({error})")
    else:
        diagonal = Kff.diagonal()
        x, info = spla.cg(Kff, f[free], rtol=1e-8, maxiter=40000,
                          M=spla.LinearOperator(Kff.shape, lambda v: v / diagonal))
        if info != 0:
            raise FemError("the solver did not converge; use a coarser mesh")
    if not np.isfinite(x).all():
        raise FemError("the solution is not finite")
    return x


def simulate(nodes, tets, surface, material, build, bands, shrink_of, cooldown_of):
    """Build the part band by band, cool it, release it.

    shrink_of(height above the bed) is the strain a band loses after it is
    laid down; cooldown_of(height) what is left to lose once the print is
    done. Returns displacements and stresses for the three states.
    """
    d = np.asarray(build, dtype=float)
    count = len(nodes)
    h = nodes @ d
    h -= h.min()
    height = float(h.max())
    tolerance = 1e-6 * max(height, 1.0) + 1e-7
    bed_faces = [tag for tag, tris in surface.items() if len(tris) and (h[tris] <= tolerance).all()]
    if not bed_faces:
        raise FemError("no flat face lies at the bottom along the build direction; "
                       "orient the part as it is printed or give build_direction")
    bed_tris = np.concatenate([surface[t] for t in bed_faces])
    bed_nodes = np.unique(bed_tris)

    X = nodes[tets]
    D = fem.elasticity(material["E"], material["nu"])
    dofs = (3 * tets[:, :, None] + np.arange(3)).reshape(len(tets), 30)
    unit = D @ np.array([1.0, 1.0, 1.0, 0.0, 0.0, 0.0])  # stress of a unit volume strain
    Ke = np.zeros((len(tets), 30, 30))
    Fe = np.zeros((len(tets), 30))  # nodal forces of a unit expansion
    volume = 0.0
    for L in fem.GAUSS_L:
        _, dN = fem.shape(L)
        G, det = fem.gradients(X, dN)
        if (det <= 0).any():
            raise FemError("the mesh has inverted elements; try a different mesh_size")
        B = fem.strain_matrix(G)
        Ke += np.einsum("eai,ab,ebj,e->eij", B, D, B, det * fem.GAUSS_W, optimize=True)
        Fe += np.einsum("eai,a,e->ei", B, unit, det * fem.GAUSS_W, optimize=True)
        volume += float(det.sum() * fem.GAUSS_W)

    centre = h[tets[:, :4]].mean(axis=1)
    band = np.minimum((centre / height * bands).astype(int), bands - 1)
    used = np.unique(band)
    band = np.searchsorted(used, band)  # bands without an element are dropped
    bands = len(used)
    band_height = np.array([centre[band == k].mean() for k in range(bands)])

    held = (3 * bed_nodes[:, None] + np.arange(3)).ravel()
    moved = np.zeros((len(tets), 30))   # displacement each element has seen since it exists
    grown = np.zeros(len(tets))         # its own strain (negative: shrunk)
    u = np.zeros(3 * count)

    def assemble(active):
        rows = np.repeat(dofs[active], 30, axis=1).ravel()
        cols = np.tile(dofs[active], (1, 30)).ravel()
        return sp.coo_matrix((Ke[active].ravel(), (rows, cols)), shape=(3 * count, 3 * count)).tocsr()

    def step(active, strain):
        """Elements `active` exist; `strain` (per element) is added to them."""
        K = assemble(active)
        f = np.zeros(3 * count)
        np.add.at(f, dofs[active].ravel(), (Fe[active] * strain[active, None]).ravel())
        present = np.zeros(3 * count, dtype=bool)
        present[dofs[active].ravel()] = True
        present[held] = False
        free = np.flatnonzero(present)
        du = np.zeros(3 * count)
        du[free] = _solve(K, f, free)
        moved[active] += du[dofs[active]]
        grown[active] += strain[active]
        return du

    def stresses():
        stress = np.zeros((count, 6))
        hits = np.zeros(count)
        for local in range(10):
            _, dN = fem.shape(fem.NODE_L[local])
            G, _ = fem.gradients(X, dN)
            s = np.einsum("ab,ebj,ej->ea", D, fem.strain_matrix(G), moved, optimize=True) - grown[:, None] * unit
            np.add.at(stress, tets[:, local], s)
            np.add.at(hits, tets[:, local], 1.0)
        return stress / np.maximum(hits, 1.0)[:, None]

    for k in range(bands):
        strain = np.where(band == k, -shrink_of(band_height[k]), 0.0)
        u += step(band <= k, strain)
    printed = {"u": u.reshape(-1, 3).copy(), "stress": stresses()}

    everything = np.ones(len(tets), dtype=bool)
    u += step(everything, -np.array([cooldown_of(band_height[k]) for k in range(bands)])[band])
    cooled = {"u": u.reshape(-1, 3).copy(), "stress": stresses()}

    # off the bed: what the bed held back is let go. The load balances itself,
    # so a very soft spring at every node is enough to keep the part in place.
    K = assemble(everything)
    inner = K @ np.zeros(3 * count)
    np.add.at(inner, dofs.ravel(), (np.einsum("eij,ej->ei", Ke, moved) - Fe * grown[:, None]).ravel())
    K = K + sp.identity(3 * count, format="csr") * (1e-9 * K.diagonal().max())
    du = np.zeros(3 * count)
    du[:] = _solve(K, -inner, np.arange(3 * count))
    moved += du[dofs]
    u += du
    released = {"u": u.reshape(-1, 3).copy(), "stress": stresses()}

    return {
        "printed": printed, "cooled": cooled, "released": released, "bands": bands, "band_height": band_height,
        "bed_faces": bed_faces, "bed_tris": bed_tris, "bed_nodes": bed_nodes, "height": height,
        "volume": volume, "h": h, "dofs": 3 * count,
    }


def normal_stress(stress, d):
    """Stress component across planes normal to d (tension positive)."""
    full = np.zeros((len(stress), 3, 3))
    full[:, 0, 0], full[:, 1, 1], full[:, 2, 2] = stress[:, 0], stress[:, 1], stress[:, 2]
    full[:, 0, 1] = full[:, 1, 0] = stress[:, 3]
    full[:, 1, 2] = full[:, 2, 1] = stress[:, 4]
    full[:, 0, 2] = full[:, 2, 0] = stress[:, 5]
    return np.einsum("i,nij,j->n", d, full, d)


def pull_off(nodes, bed_tris, pull, share=0.05):
    """Tension between part and bed: mean over the most loaded `share` of the contact area."""
    p = nodes[bed_tris[:, :3]]
    areas = 0.5 * np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1)
    values = pull[bed_tris].mean(axis=1)
    order = np.argsort(-values)
    running = np.cumsum(areas[order])
    chosen = order[: max(1, int(np.searchsorted(running, share * areas.sum())) + 1)]
    mean = float((values[chosen] * areas[chosen]).sum() / areas[chosen].sum())
    worst = order[0]
    return mean, nodes[bed_tris[worst, :3]].mean(axis=0), float(areas.sum())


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
