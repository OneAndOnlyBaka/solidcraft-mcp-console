#!/usr/bin/env python3
"""MCP server (stdio) for a stress check of one part.

Answers "does this part hold the load, and how far does it bend?" for a STEP
file exported from the CAD app: faces are held, forces act on faces, and the
result is the largest stress and displacement with a safety factor against
the material's strength, plus a picture of where the stress is.

Linear static analysis of a solid, isotropic part. 3D-printed parts are
neither: the result carries that caveat and a separate check of the tension
across the layers. Needs python3-gmsh, python3-numpy and python3-scipy.

A second tool, simulate_warping, builds the part up in shrinking height bands
to show where a print pulls on the bed and how it distorts (see warp.py).
"""

import argparse
import base64
import json
import os
import sys

SERVER_NAME = "fem"
SERVER_VERSION = "1.4.0"
# The guide for people that ships with this server; also readable as an MCP resource.
GUIDE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "GUIDE.md")
GUIDE_URI = "guide://usage"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MODEL_EXTENSIONS = (".step", ".stp", ".iges", ".igs", ".brep")

# Typical values for printed parts, loaded along the layers: Young's modulus
# and tensile strength in MPa, Poisson's ratio, density in g/cm3, and the
# share of the strength that is left across the layers. Filaments differ; use
# the data sheet of the one in use for anything that matters.
MATERIALS = {
    "PLA":     {"E": 3000, "nu": 0.35, "strength": 50, "density": 1.24, "across_layers": 0.60},
    "PETG":    {"E": 2000, "nu": 0.38, "strength": 45, "density": 1.27, "across_layers": 0.65},
    "ABS":     {"E": 2200, "nu": 0.35, "strength": 38, "density": 1.05, "across_layers": 0.50},
    "ASA":     {"E": 2300, "nu": 0.35, "strength": 40, "density": 1.07, "across_layers": 0.50},
    "PC":      {"E": 2300, "nu": 0.37, "strength": 58, "density": 1.20, "across_layers": 0.50},
    "PA12":    {"E": 1600, "nu": 0.40, "strength": 45, "density": 1.02, "across_layers": 0.60},
    "PA-CF":   {"E": 6000, "nu": 0.35, "strength": 85, "density": 1.15, "across_layers": 0.35},
    "PETG-CF": {"E": 4500, "nu": 0.35, "strength": 55, "density": 1.30, "across_layers": 0.40},
    "PLA-CF":  {"E": 5000, "nu": 0.35, "strength": 55, "density": 1.25, "across_layers": 0.40},
    "TPU-95A": {"E": 30,   "nu": 0.45, "strength": 30, "density": 1.21, "across_layers": 0.70},
}
# For the warping simulation: thermal expansion in 1e-6/K, the temperature
# below which the plastic no longer flows and shrinkage turns into stress
# (glass transition; for the nylons, where they crystallise), and a usual bed
# temperature. Typical values again; fibre-filled filaments shrink far less
# along the fibres than across, which one number cannot show.
THERMAL = {
    "PLA":     {"cte": 68,  "set_temp": 60,  "bed_temp": 60},
    "PETG":    {"cte": 60,  "set_temp": 80,  "bed_temp": 80},
    "ABS":     {"cte": 90,  "set_temp": 105, "bed_temp": 100},
    "ASA":     {"cte": 95,  "set_temp": 100, "bed_temp": 100},
    "PC":      {"cte": 68,  "set_temp": 145, "bed_temp": 110},
    "PA12":    {"cte": 100, "set_temp": 140, "bed_temp": 90},
    "PA-CF":   {"cte": 35,  "set_temp": 140, "bed_temp": 90},
    "PETG-CF": {"cte": 35,  "set_temp": 80,  "bed_temp": 80},
    "PLA-CF":  {"cte": 40,  "set_temp": 60,  "bed_temp": 60},
    "TPU-95A": {"cte": 150, "set_temp": 60,  "bed_temp": 45},
}
WARP_NOTES = [
    "a simplified simulation: the part is built in a few bands instead of real layers, solid instead of walls "
    "and infill, and purely elastic. Warm plastic creeps and gives way, which this leaves out, so every stress "
    "here is an upper bound that real prints stay well below. Do not read the stresses as absolute values",
    "use it to compare: two variants with the same settings (orientation, material, chamber temperature, "
    "rounded corners, a split part), or a new part against one you have printed (reference_held, "
    "reference_lifted). Stresses peak at edges and grow with smaller cells, so compare only results with the "
    "same cell_mm, bands and temperatures",
    "the part stays stuck to the bed until the end; lifting corners are not simulated. bed_pull_off_mpa says "
    "how hard the part tries. It rises with the height of solid material above an edge and with sharp "
    "corners, hardly with the span",
    "the temperature around the part is a guess: bed temperature at the bed, falling to the chamber "
    "temperature within a few millimetres (bed_reach_mm)",
    "supports are taken as rigid: undersides above open air are held in place until the part is taken off (supports "
    "false: they hang free). The truth lies between the two; what the part pulls on the supports is not reported. Brim, mouse ears, draughts and a part fan are not in the model",
]
NOTES = [
    "linear static analysis of a solid, uniform part: small displacements, no contact, no buckling, no fatigue or creep",
    "a printed part is weaker than this model where infill is sparse and across its layers; "
    "use stiffness_factor / strength_factor for sparse infill and read safety_factor_across_layers",
    "stress peaks at the edges of held faces and sharp inside corners grow with a finer mesh; "
    "max_stress_away_from_supports is the more telling number there",
]


class ToolError(Exception):
    """A problem the caller can fix; reported as a tool error, not a crash."""


ALLOWED = []


def checked_path(path, what):
    """Absolute path, refused unless it lies inside an allowed folder."""
    if not isinstance(path, str) or not path:
        raise ToolError(f"{what}: a path is required")
    if not os.path.isabs(path):
        path = os.path.join(ALLOWED[0], path)
    real = os.path.realpath(path)
    for root in ALLOWED:
        if real == root or real.startswith(root + os.sep):
            return real
    raise ToolError(f"{what}: {path} is outside the allowed folders ({', '.join(ALLOWED)})")


def model_path(args, extensions=MODEL_EXTENSIONS):
    path = checked_path(args.get("model"), "model")
    if not os.path.isfile(path):
        raise ToolError(f"model: {path} does not exist")
    if not path.lower().endswith(extensions):
        raise ToolError("model: a solid is needed, not a mesh; export the part as STEP from the CAD app "
                        "(SolidCraft: file.export with a .step path)")
    return path


def material_of(args):
    given = args.get("material", "PLA")
    if isinstance(given, str):
        key = next((k for k in MATERIALS if k.lower() == given.lower()), None)
        if key is None:
            raise ToolError(f"material: {given!r} is not in the table ({', '.join(MATERIALS)}); "
                            "or pass an object with youngs_modulus_mpa, strength_mpa, poisson, density_g_cm3")
        data = dict(MATERIALS[key], name=key)
    elif isinstance(given, dict):
        try:
            data = {
                "name": str(given.get("name", "custom")),
                "E": float(given["youngs_modulus_mpa"]),
                "strength": float(given["strength_mpa"]),
                "nu": float(given.get("poisson", 0.35)),
                "density": float(given.get("density_g_cm3", 1.2)),
                "across_layers": float(given.get("across_layers", 0.5)),
            }
        except (KeyError, TypeError, ValueError):
            raise ToolError("material: a custom material needs youngs_modulus_mpa and strength_mpa "
                            "(optional: poisson, density_g_cm3, across_layers)")
    else:
        raise ToolError("material: a name from list_materials or an object")
    if not (data["E"] > 0 and data["strength"] > 0 and 0 <= data["nu"] < 0.5 and 0 < data["across_layers"] <= 1):
        raise ToolError("material: modulus and strength must be positive, poisson below 0.5, across_layers in (0, 1]")
    data["E"] *= float(args.get("stiffness_factor") or 1.0)
    data["strength_used"] = data["strength"] * float(args.get("strength_factor") or 1.0)
    return data


def list_materials(args):
    return {
        "note": "typical values for printed parts loaded along the layers; filaments differ, "
                "so pass your own from the data sheet for anything that matters",
        "materials": [
            {"name": name, "youngs_modulus_mpa": m["E"], "strength_mpa": m["strength"], "poisson": m["nu"],
             "density_g_cm3": m["density"], "strength_across_layers_mpa": round(m["strength"] * m["across_layers"], 1),
             "cte_1e6_per_k": THERMAL[name]["cte"], "set_temp_c": THERMAL[name]["set_temp"],
             "bed_temp_c": THERMAL[name]["bed_temp"]}
            for name, m in MATERIALS.items()
        ],
    }


def list_faces(args):
    import fem
    path = model_path(args)
    try:
        with fem.geometry(path):
            lo, hi = fem.model_box()
            found = fem.faces()
    except fem.FemError as error:
        raise ToolError(str(error))
    return {
        "model": path,
        "size_mm": [round(float(v), 3) for v in hi - lo],
        "min": [round(float(v), 3) for v in lo],
        "max": [round(float(v), 3) for v in hi],
        "faces": found,
    }


def direction(value, what):
    if isinstance(value, str):
        text = value.lower().strip()
        sign = -1.0 if text.startswith("-") else 1.0
        axis = text.lstrip("+-")
        if axis not in ("x", "y", "z"):
            raise ToolError(f"{what}: one of x, y, z, -x, -y, -z, or a vector [x, y, z]")
        vector = [0.0, 0.0, 0.0]
        vector["xyz".index(axis)] = sign
        return vector
    if isinstance(value, list) and len(value) == 3:
        length = sum(float(v) ** 2 for v in value) ** 0.5
        if length == 0:
            raise ToolError(f"{what}: the vector has no length")
        return [float(v) / length for v in value]
    raise ToolError(f"{what}: one of x, y, z, -x, -y, -z, or a vector [x, y, z]")


def analyze_part(args):
    import numpy as np
    import fem
    path = model_path(args)
    material = material_of(args)
    fixed_given = args.get("fixed")
    loads_given = args.get("loads") or []
    if not fixed_given:
        raise ToolError("fixed: say which face(s) are held, e.g. [{\"side\": \"-z\"}] or [{\"point\": [x, y, z]}]")
    gravity = args.get("gravity")
    if gravity is True:
        gravity = "-z"
    gravity = direction(gravity, "gravity") if gravity else None
    if not loads_given and gravity is None:
        raise ToolError("loads: give at least one load, e.g. [{\"faces\": {\"side\": \"+x\"}, \"force\": [0, 0, -50]}], "
                        "or gravity")
    build = direction(args.get("build_direction", "z"), "build_direction")
    stem = os.path.splitext(os.path.basename(path))[0]
    out_dir = checked_path(args.get("output_dir") or os.path.join(os.path.dirname(path), f"{stem}.fem"), "output_dir")

    try:
        with fem.geometry(path):
            fixed = fem.select(fixed_given, "fixed")
            loads, loaded = [], []
            for position, load in enumerate(loads_given, 1):
                if not isinstance(load, dict) or "force" not in load or not ("faces" in load or "face" in load):
                    raise ToolError("loads: each load is {\"faces\": <face(s)>, \"force\": [fx, fy, fz]} in newtons")
                force = load["force"]
                if not (isinstance(force, list) and len(force) == 3):
                    raise ToolError("loads: force is [fx, fy, fz] in newtons, the total on those faces")
                tags = fem.select(load.get("faces", load.get("face")), f"load {position}")
                clash = sorted(set(tags) & set(fixed))
                if clash:
                    raise ToolError(f"load {position}: face {clash[0]} is held, a force on it does nothing")
                loads.append((tags, np.array([float(v) for v in force])))
                loaded += tags
            lo, hi = fem.model_box()
            nodes, tets, surface, size = fem.mesh(path, args.get("mesh_size_mm"), int(args.get("max_nodes") or 40000))
        solution = fem.solve(nodes, tets, surface, material, fixed, loads, gravity)
    except fem.FemError as error:
        raise ToolError(str(error))

    u, stress = solution["u"], solution["stress"]
    mises = fem.von_mises(stress)
    moved = np.linalg.norm(u, axis=1)
    b = np.array(build)
    # normal stress on planes parallel to the layers (tension pulls layers apart)
    full = np.zeros((len(stress), 3, 3))
    full[:, 0, 0], full[:, 1, 1], full[:, 2, 2] = stress[:, 0], stress[:, 1], stress[:, 2]
    full[:, 0, 1] = full[:, 1, 0] = stress[:, 3]
    full[:, 1, 2] = full[:, 2, 1] = stress[:, 4]
    full[:, 0, 2] = full[:, 2, 0] = stress[:, 5]
    across = np.einsum("i,nij,j->n", b, full, b)

    away = np.ones(len(nodes), dtype=bool)
    away[solution["fixed_nodes"]] = False

    def at(index):
        return [round(float(v), 2) for v in nodes[index]]

    peak, peak_away = int(mises.argmax()), int(np.where(away, mises, -1).argmax())
    far, pull = int(moved.argmax()), int(np.where(away, across, -1e30).argmax())
    strength = material["strength_used"]
    layer_strength = strength * material["across_layers"]
    span = float(np.linalg.norm(hi - lo))
    report = {
        "model": path,
        "material": {"name": material["name"], "youngs_modulus_mpa": round(material["E"], 1),
                     "strength_mpa": round(strength, 1), "strength_across_layers_mpa": round(layer_strength, 1)},
        "max_displacement_mm": round(float(moved[far]), 4),
        "max_displacement_at": at(far),
        "max_stress_mpa": round(float(mises[peak]), 2),
        "max_stress_at": at(peak),
        "max_stress_away_from_supports_mpa": round(float(mises[peak_away]), 2),
        "max_stress_away_from_supports_at": at(peak_away),
        "safety_factor": round(strength / float(mises[peak_away]), 2) if mises[peak_away] > 0 else None,
        "max_tension_across_layers_mpa": round(max(float(across[pull]), 0.0), 2),
        "max_tension_across_layers_at": at(pull),
        "safety_factor_across_layers": round(layer_strength / float(across[pull]), 2) if across[pull] > 1e-9 else None,
        "build_direction": build,
        "fixed_faces": fixed,
        "loaded_faces": sorted(set(loaded)),
        "total_load_n": [round(float(v), 3) for v in solution["applied"]],
        "reaction_n": [round(float(v), 3) for v in solution["reaction"]],
        "mass_g": round(solution["volume"] * material["density"] / 1000.0, 2),
        "mesh": {"size_mm": round(size, 3), "nodes": int(len(nodes)), "elements": int(len(tets)),
                 "solver": solution["method"]},
    }
    verdicts = []
    for label, factor in (("stress", report["safety_factor"]), ("layer adhesion", report["safety_factor_across_layers"])):
        if factor is not None and factor < 1:
            verdicts.append(f"{label}: predicted to fail (safety factor {factor})")
        elif factor is not None and factor < 2:
            verdicts.append(f"{label}: little reserve (safety factor {factor}); 2 or more is a common target for printed parts")
    if moved[far] > 0.05 * span:
        verdicts.append("the displacement is large against the part's size; a linear analysis is then only a rough guide")
    report["verdict"] = verdicts or ["holds with a safety factor of 2 or more in this model"]
    report["notes"] = NOTES

    os.makedirs(out_dir, exist_ok=True)
    top = float(mises[peak_away]) or float(mises[peak]) or 1.0
    view = args.get("view", "iso")
    try:
        png, exaggeration = fem.render(nodes, surface, u, mises, top, view, int(args.get("width_px") or 900))
    except fem.FemError as error:
        raise ToolError(str(error))
    image = os.path.join(out_dir, f"stress_{view}.png")
    with open(image, "wb") as fh:
        fh.write(png)
    vtk = os.path.join(out_dir, "result.vtk")
    fem.write_vtk(vtk, nodes, tets, u, stress)
    report["picture"] = {
        "image": image, "view": view,
        "colours": f"von Mises stress, blue = 0 to red = {round(top, 2)} MPa and above (bar on the left, low at the bottom)",
        "displacement_exaggerated_x": round(exaggeration, 1),
    }
    report["result_file"] = vtk
    with open(os.path.join(out_dir, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1)
    return report, png


def simulate_warping(args):
    import numpy as np
    import fem
    import warp
    path = model_path(args, MODEL_EXTENSIONS + (".stl",))
    material = material_of(args)
    table = THERMAL.get(material["name"], {})
    given = args.get("material") if isinstance(args.get("material"), dict) else {}

    cte = (float(args["cte_1e6_per_k"]) if args.get("cte_1e6_per_k") is not None else
           float(given["cte_1e6_per_k"]) if "cte_1e6_per_k" in given else table.get("cte"))
    if cte is None:
        raise ToolError("cte_1e6_per_k: thermal expansion is not known for a custom material; pass it (ABS is about 90)")
    set_temp = (float(args["set_temp_c"]) if args.get("set_temp_c") is not None else
                float(given["set_temp_c"]) if "set_temp_c" in given else table.get("set_temp"))
    if set_temp is None:
        raise ToolError("set_temp_c: pass the temperature below which the plastic no longer flows (its glass transition)")
    bed = float(args["bed_temp_c"]) if args.get("bed_temp_c") is not None else float(table.get("bed_temp", 60))
    room = float(args.get("room_temp_c", 22))
    chamber = float(args["chamber_temp_c"]) if args.get("chamber_temp_c") is not None else 30.0
    reach = float(args.get("bed_reach_mm") or 5.0)
    factor = float(args.get("strain_factor") or 1.0)
    bands = int(args.get("bands") or 8)
    if not 2 <= bands <= 40:
        raise ToolError("bands: between 2 and 40")
    if not (cte > 0 and reach > 0 and factor > 0):
        raise ToolError("cte_1e6_per_k, bed_reach_mm and strain_factor must be positive")
    supports = bool(args.get("supports", True))
    build = direction(args.get("build_direction", "z"), "build_direction")
    d = np.array(build)
    stem = os.path.splitext(os.path.basename(path))[0]
    out_dir = checked_path(args.get("output_dir") or os.path.join(os.path.dirname(path), f"{stem}.warp"), "output_dir")

    def around(h):  # temperature of the surroundings at a height above the bed
        return chamber + (bed - chamber) * float(np.exp(-h / reach))

    def shrink_of(h):
        return cte * 1e-6 * max(0.0, set_temp - around(h)) * factor

    def cooldown_of(h):
        return cte * 1e-6 * max(0.0, min(around(h), set_temp) - room) * factor

    # everything that must be equal for two results to be comparable; cell_mm is added below
    settings = {"material": material["name"], "youngs_modulus_mpa": round(material["E"], 1), "poisson": material["nu"],
                "cte_1e6_per_k": cte, "set_temp_c": set_temp, "bed_temp_c": bed, "chamber_temp_c": chamber,
                "room_temp_c": room, "bed_reach_mm": reach, "strain_factor": factor, "supports": supports, "bands": bands}
    references = load_references(args, settings)
    cell, follows = args.get("cell_mm"), False
    if cell is None and references:
        cell, follows = max(other["settings"]["cell_mm"] for _, other in references.values()), True

    def run(size):
        return warp.simulate(path, material, build, bands, shrink_of, cooldown_of, size,
                             int(args.get("max_cells") or 60000), supports)

    try:
        try:
            result = run(cell)
        except warp.TooManyCells:
            if not follows:
                raise
            result = run(None)  # the reference's cells are too fine for this part; it is redone with these
    except fem.FemError as error:
        raise ToolError(str(error))
    nodes, u, bed_nodes = result["nodes"], result["u"], result["bed_nodes"]

    def at(point):
        return [round(float(v), 1) + 0.0 for v in point]

    pull, pull_at, contact = warp.worst_pull(result, result["pull_printed"])
    pull_cold, _, _ = warp.worst_pull(result, result["pull_cooled"])
    layer_strength = material["strength_used"] * material["across_layers"]
    # above the lowest 15 %: the edge on the bed is reported on its own. The level the most loaded
    # 1 % exceed, because the single highest cell sits in a corner and climbs as the cells get smaller
    across = np.where(result["across_height"] > 0.15 * result["height"], result["across"], -np.inf)
    worst = int(across.argmax())
    tension = max(float(np.percentile(across[np.isfinite(across)], 99)), 0.0)
    flat, _ = warp.flatness(nodes, d, bed_nodes, u)
    # distortion: what is left of the movement once a uniform shrink and a rigid move are taken out
    r = nodes - nodes.mean(axis=0)
    design = np.zeros((3 * len(nodes), 7))
    for axis in range(3):
        design[axis::3, axis] = 1.0
        design[axis::3, 3] = r[:, axis]
    design[0::3, 5], design[0::3, 6] = r[:, 2], -r[:, 1]
    design[1::3, 4], design[1::3, 6] = -r[:, 2], r[:, 0]
    design[2::3, 4], design[2::3, 5] = r[:, 1], -r[:, 0]
    fit, *_ = np.linalg.lstsq(design, u.ravel(), rcond=None)
    distortion = (u.ravel() - design @ fit).reshape(-1, 3)
    amount = np.linalg.norm(distortion, axis=1)
    far = int(amount.argmax())
    change = np.ptp(nodes + u, axis=0) - np.ptp(nodes, axis=0)

    settings["cell_mm"] = round(result["cell"], 2)
    report = {
        "model": path,
        "settings": settings,
        "build_direction": build,
        "size_mm": [round(float(v), 2) for v in np.abs(result["size"])],
        "height_mm": round(result["height"], 2),
        "shrink_strain_percent": {
            "lowest_band_while_printing": round(100 * shrink_of(float(result["band_height"][0])), 3),
            "highest_band_while_printing": round(100 * shrink_of(float(result["band_height"][-1])), 3),
            "total_down_to_room_temperature": round(100 * cte * 1e-6 * max(0.0, set_temp - room) * factor, 3),
        },
        "on_the_bed": {
            "contact_area_mm2": round(contact, 1),
            "bed_pull_off_mpa": round(max(pull, 0.0), 3),
            "bed_pull_off_at": at(pull_at),
            "bed_pull_off_after_cooling_mpa": round(max(pull_cold, 0.0), 3),
            "what": "tension between part and bed, mean over the most loaded 5 % of the contact area, at the end of "
                    "the print (bed still hot) and after everything cooled to room temperature",
        },
        "between_layers": {
            "max_tension_mpa": round(tension, 2),
            "at": at(result["across_at"][worst]),
            "times_strength_across_layers": round(tension / layer_strength, 2),
            "what": "tension across the layers that the most loaded 1 % of the part exceeds (above the lowest 15 % of "
                    "the height), and where the peak is, part cooled and still on the bed",
        },
        "off_the_bed": {
            "underside_out_of_flat_mm": round(flat, 3),
            "max_distortion_mm": round(float(amount[far]), 3),
            "max_distortion_at": at(nodes[far]),
            "size_change_mm": [round(float(v), 3) for v in change],
            "mean_shrink_percent": round(-100 * float(fit[3]), 3),
            "what": "the part taken off the bed at room temperature. underside_out_of_flat: how far the face that lay "
                    "on the bed is from a plane. max_distortion: largest deviation from a part that only shrank evenly",
        },
    }

    verdict = warp_references(args, references, report, out_dir)
    if not verdict:
        verdict.append(f"numbers for comparing variants: pull on the bed {report['on_the_bed']['bed_pull_off_mpa']} MPa "
                       f"near {at(pull_at)}, tension between layers {round(tension, 2)} MPa (elastic upper bounds). "
                       "Pass reference_held (result.json of a part that printed well) to have them judged")
    verdict.append(f"if it stays stuck to the end, the underside is flat within {round(flat, 2)} mm afterwards")
    report["verdict"] = verdict
    report["grid"] = {"cell_mm": round(result["cell"], 2), "cell_height_mm": round(result["layer"], 2),
                      "cells": result["count"], "bands": bands, "band_height_mm": round(result["height"] / bands, 2),
                      "volume_cm3": round(result["volume"] / 1000.0, 2),
                      "volume_in_cells_cm3": round(result["cell_volume"] / 1000.0, 2)}
    if abs(result["cell_volume"] / result["volume"] - 1.0) > 0.05:
        report["grid"]["warning"] = ("the cells hold a different volume than the part: walls much thinner than a cell are "
                                     "lost, or bodies in the STL overlap; use a smaller cell_mm (and a higher max_cells)")
    report["notes"] = WARP_NOTES

    os.makedirs(out_dir, exist_ok=True)
    view = args.get("view", "iso")
    width = int(args.get("width_px") or 900)
    bed_view = {(0, 1): "left", (0, -1): "right", (1, 1): "front", (1, -1): "back", (2, 1): "bottom", (2, -1): "top"}[
        (int(np.argmax(np.abs(d))), 1 if d[int(np.argmax(np.abs(d)))] > 0 else -1)]
    try:
        top = float(amount[far]) or 1.0
        png, exaggeration = fem.render(nodes, result["surface"], distortion, amount, top, view, width)
        top_pull = max(float(np.percentile(result["pull_printed"], 99)), 1e-6)
        png_bed, _ = fem.render(nodes, result["surface"], np.zeros_like(u), np.maximum(result["pull_nodal"], 0.0),
                                top_pull, bed_view, width)
    except fem.FemError as error:
        raise ToolError(str(error))
    files = {"warp": os.path.join(out_dir, f"warp_{view}.png"), "bed": os.path.join(out_dir, "bed_pull.png"),
             "vtk": os.path.join(out_dir, "result.vtk")}
    for key, data in (("warp", png), ("bed", png_bed)):
        with open(files[key], "wb") as fh:
            fh.write(data)
    warp.write_vtk(files["vtk"], result, distortion)
    report["pictures"] = {
        "warp": {"image": files["warp"], "view": view, "exaggerated_x": round(exaggeration, 1),
                 "colours": f"distortion off the bed, blue = 0 to red = {round(top, 3)} mm (bar on the left)"},
        "bed_pull": {"image": files["bed"], "view": bed_view,
                     "colours": "pull on the bed at the end of the print, blue = 0 to red = "
                                f"{round(top_pull, 3)} MPa and above; the side facing you lay on the bed"},
    }
    report["result_file"] = files["vtk"]
    with open(os.path.join(out_dir, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1)
    return report, png


def load_references(args, settings):
    """The results given as references, refused before any computing if they cannot be compared."""
    found = {}
    for key in ("reference_held", "reference_lifted"):
        if not args.get(key):
            continue
        path = checked_path(args[key], key)
        try:
            with open(path, encoding="utf-8") as fh:
                other = json.load(fh)
            float(other["on_the_bed"]["bed_pull_off_mpa"])
            float(other["between_layers"]["max_tension_mpa"])
        except (OSError, ValueError, KeyError, TypeError):
            raise ToolError(f"{key}: {path} is not a result.json of simulate_warping")
        theirs = other.get("settings")
        if not isinstance(theirs, dict) or not isinstance(theirs.get("cell_mm"), (int, float)):
            raise ToolError(f"{key}: {path} comes from an older version of this tool whose numbers are not comparable; "
                            "simulate that part again")
        differ = [f"{k} {theirs.get(k)} there, {v} here" for k, v in settings.items() if theirs.get(k) != v]
        if differ:
            raise ToolError(f"{key}: that result was made with other settings ({', '.join(differ)}); "
                            "stresses are only comparable with the same ones. Simulate both parts alike")
        found[key] = (path, other)
    return found


def redo_reference(args, key, path, other, cell, out_dir):
    """Simulate a reference part again with the cell size of the new part."""
    why = f"{key}: that result has cells of {other['settings']['cell_mm']} mm, this part {cell} mm, and "
    model = checked_path(other.get("model"), key)
    if not os.path.isfile(model):
        raise ToolError(why + f"{model} is gone, so it cannot be simulated again. Put the file back, or pass a "
                              f"result made with cell_mm {cell}")
    if os.path.getmtime(model) > os.path.getmtime(path):
        raise ToolError(why + f"{model} was changed after that result. Simulate the part as it was printed with "
                              f"cell_mm {cell} and pass that result")
    again = {k: v for k, v in args.items() if k not in ("reference_held", "reference_lifted")}
    again.update(model=model, build_direction=other["build_direction"], cell_mm=cell,
                 output_dir=os.path.join(out_dir, key))
    try:
        return simulate_warping(again)[0]
    except ToolError as error:
        raise ToolError(why + f"simulating it again failed: {error}")


def warp_references(args, references, report, out_dir):
    """Compare with results of printed parts: one that held is a level that is proven, one that lifted a limit."""
    verdict, used = [], {}
    pull, tension = report["on_the_bed"]["bed_pull_off_mpa"], report["between_layers"]["max_tension_mpa"]
    for key, (path, other) in references.items():
        held = key == "reference_held"
        cell, theirs = report["settings"]["cell_mm"], other["settings"]["cell_mm"]
        if theirs != cell:
            other = redo_reference(args, key, path, other, cell, out_dir)
        other_pull = float(other["on_the_bed"]["bed_pull_off_mpa"])
        other_tension = float(other["between_layers"]["max_tension_mpa"])
        used[key] = {"model": other.get("model"), "bed_pull_off_mpa": other_pull, "max_layer_tension_mpa": other_tension,
                     "pull_ratio": round(pull / other_pull, 2) if other_pull > 0 else None,
                     "layer_tension_ratio": round(tension / other_tension, 2) if other_tension > 0 else None}
        if theirs != cell:
            used[key]["simulated_again"] = (f"with cells of {cell} mm instead of {theirs} mm, the size used for this part; "
                                            f"result in {os.path.join(out_dir, key)}")
        name = os.path.basename(str(other.get("model")))
        # the ratio itself moves by up to a quarter with the cell size: no verdict on a narrow margin
        close = "; about the same within the accuracy of this model"
        pull_ratio, tension_ratio = used[key]["pull_ratio"] or 0.0, used[key]["layer_tension_ratio"] or 0.0
        if held:
            for what, ratio, proven in (("pull on the bed", pull_ratio, "within what your bed is known to take"),
                                        ("tension between layers", tension_ratio, "within what is known to hold")):
                verdict.append(f"{what}: {ratio} times that of {name}, which held" +
                               (f"; {proven}" if ratio <= 0.8 else close + ", so likely fine but without reserve" if ratio < 1.25
                                else "; more than proven so far, so it may fail or may hold"))
        else:
            verdict.append(f"pull on the bed: {pull_ratio} times that of {name}, which lifted" +
                           ("; expect this part to lift as well" if pull_ratio >= 1.25 else
                            close + ", so expect this part to lift as well" if pull_ratio > 0.8 else
                            "; less than where lifting is known"))
    if used:
        report["references"] = used
    return verdict


FACE = ("A face is an id from list_faces, {\"point\": [x, y, z]} (a point on the face), {\"side\": \"-z\"} "
        "(the flat faces on that side of the part: -x, +x, -y, +y, -z, +z), or a list of those.")
TOOLS = [
    {
        "name": "list_materials",
        "description": "Materials the stress check knows, with typical stiffness and strength of printed parts.",
        "inputSchema": {"type": "object", "properties": {}},
        "run": list_materials,
    },
    {
        "name": "list_faces",
        "description": "The faces of a part in a STEP file: id, kind (plane, cylinder, ...), area, centre, bounding "
                       "box and, for planes, the normal. Use it to pick the faces to hold and to load in analyze_part.",
        "inputSchema": {
            "type": "object",
            "properties": {"model": {"type": "string", "description": "Path to a .step file in the workspace."}},
            "required": ["model"],
        },
        "run": list_faces,
    },
    {
        "name": "analyze_part",
        "description": "Stress check of one solid part: hold some faces, put forces on others, and get the largest "
                       "displacement, the largest von Mises stress, a safety factor against the material's strength "
                       "and a separate one for tension across the print layers, with a picture of the stress on the "
                       "deformed part. Results (picture, result.json, result.vtk for ParaView) go next to the model "
                       "in '<name>.fem/'. Linear static analysis of a solid, uniform part: good for comparing design "
                       "variants and finding the weak spot, not a proof of strength; read `verdict` and `notes`. "
                       "Units: mm, N, MPa. " + FACE,
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Path to a .step file in the workspace (one solid body)."},
                "material": {"type": ["string", "object"], "description": "Name from list_materials (default PLA), or "
                             "{\"youngs_modulus_mpa\": ..., \"strength_mpa\": ..., \"poisson\": ..., "
                             "\"density_g_cm3\": ..., \"across_layers\": share of strength across the layers}."},
                "fixed": {"description": "Face(s) that are held rigidly (screwed, glued or clamped down)."},
                "loads": {
                    "type": "array",
                    "description": "Forces, each spread evenly over its face(s).",
                    "items": {"type": "object", "properties": {
                        "faces": {"description": "Face(s) the force acts on."},
                        "force": {"type": "array", "items": {"type": "number"},
                                  "description": "[fx, fy, fz] in newtons, the total force (10 N is about 1 kg)."},
                    }, "required": ["faces", "force"]},
                },
                "gravity": {"type": ["boolean", "string", "array"], "description": "Add the part's own weight: true or "
                            "\"-z\" for downwards, or another direction."},
                "build_direction": {"type": ["string", "array"], "description": "Direction the layers are stacked in "
                                    "when printing, in the model's axes (default z)."},
                "stiffness_factor": {"type": "number", "description": "Multiplies the modulus, e.g. 0.6 for a part with sparse infill (default 1)."},
                "strength_factor": {"type": "number", "description": "Multiplies the strength, e.g. 0.7 for sparse infill or a cautious estimate (default 1)."},
                "mesh_size_mm": {"type": "number", "description": "Largest element edge (default: about 1/18 of the part's diagonal). "
                                 "Halve it to check that the result settles."},
                "max_nodes": {"type": "integer", "description": "Upper limit for the mesh (default 40000; more takes minutes)."},
                "view": {"type": "string", "enum": ["iso", "front", "back", "left", "right", "top", "bottom"],
                         "description": "Direction of the picture (default iso)."},
                "width_px": {"type": "integer", "description": "Picture width in pixels (default 900)."},
                "output_dir": {"type": "string", "description": "Folder for the results (inside the workspace)."},
            },
            "required": ["model", "fixed"],
        },
        "run": analyze_part,
    },
    {
        "name": "simulate_warping",
        "description": "Does this part warp when printed? Builds the part (STL or STEP, oriented as printed) in height "
                       "bands that shrink as they cool, stuck to the bed, then cools it to room temperature and "
                       "takes it off. Reports how hard the part pulls on the bed at its worst spot (what makes "
                       "corners lift), the tension between layers (what makes them split), and how far the part "
                       "is from flat and from its shape once it is off the bed. A simplified elastic simulation: "
                       "its stresses are upper bounds, meant for comparing variants (orientation, material, "
                       "chamber temperature, geometry) or judging a new part by one you have printed (reference_held). "
                       "Returns a picture of the distorted part and saves one of the pull on the bed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Path to an .stl or .step file in the workspace, in print orientation; the face on the bed must be flat. A detailed print-ready STL is fine, no simplified body is needed."},
                "material": {"description": "A name from list_materials (default PLA) or an object as in analyze_part, "
                             "then with cte_1e6_per_k and set_temp_c as well.",
                             "type": ["string", "object"]},
                "build_direction": {"type": ["string", "array"], "description": "Direction the layers are stacked in, "
                                    "pointing away from the bed, in the model's axes (default z)."},
                "bed_temp_c": {"type": "number", "description": "Bed temperature (default: usual for the material)."},
                "chamber_temp_c": {"type": "number", "description": "Air around the part while printing: about 30 for "
                                   "an open printer (default), 40 to 50 enclosed, 60 and more with a heated chamber."},
                "room_temp_c": {"type": "number", "description": "Temperature the finished part cools to (default 22)."},
                "reference_held": {"type": "string", "description": "result.json of this tool for a part that you printed "
                                   "and that neither lifted nor split. The new part is judged against it. Both need the "
                                   "same material, temperatures and bands; leave cell_mm out and the cell size is "
                                   "matched for you (if needed the reference is simulated again)."},
                "reference_lifted": {"type": "string", "description": "result.json of this tool for a part that came off the "
                                     "bed at its corners. Same conditions as reference_held."},
                "cte_1e6_per_k": {"type": "number", "description": "Thermal expansion in 1e-6/K (default: typical for the material)."},
                "set_temp_c": {"type": "number", "description": "Temperature below which shrinkage turns into stress "
                               "(default: the material's glass transition)."},
                "strain_factor": {"type": "number", "description": "Multiplies the shrinkage, to calibrate against a test print (default 1)."},
                "bed_reach_mm": {"type": "number", "description": "Height over which the bed keeps the part warm (default 5)."},
                "bands": {"type": "integer", "description": "Number of height bands (default 8). The result should not "
                          "change much with more bands; check that for anything that matters."},
                "supports": {"type": "boolean", "description": "Whether overhangs are printed on supports (default true)."},
                "cell_mm": {"type": "number", "description": "Width of a cell (default: that of the reference, else as small as max_cells "
                            "allows). Without a reference, set the same value for all parts you want to compare; "
                            "below the wall thickness is best."},
                "max_cells": {"type": "integer", "description": "Upper limit for the grid (default 60000, up to a few minutes)."},
                "view": {"type": "string", "enum": ["iso", "front", "back", "left", "right", "top", "bottom"],
                         "description": "Direction of the picture (default iso)."},
                "width_px": {"type": "integer", "description": "Picture width in pixels (default 900)."},
                "output_dir": {"type": "string", "description": "Folder for the results (inside the workspace)."},
            },
            "required": ["model"],
        },
        "run": simulate_warping,
    },
]


# --------------------------------------------------------------------------
# MCP over stdio (JSON-RPC 2.0, one message per line)
# --------------------------------------------------------------------------
def handle(message):
    method = message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        wanted = params.get("protocolVersion")
        return {
            "protocolVersion": wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": "Stress check for one part: does it hold the load, how far does it bend. Export the "
                            "part as STEP from the CAD app, pick faces with list_faces, then analyze_part with "
                            "the held faces, the forces and the material. It models a solid, uniform part; read "
                            "the verdict and notes in the result before relying on a number. simulate_warping "
                            "estimates whether the part warps or lifts off the bed when printed. When the user asks "
                            f"how to use this server, read the resource {GUIDE_URI}.",
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [{k: v for k, v in tool.items() if k != "run"} for tool in TOOLS]}
    if method == "resources/list":
        return {"resources": [{"uri": GUIDE_URI, "name": "guide", "title": f"Guide: {SERVER_NAME}", "mimeType": "text/markdown",
                               "description": "How to use this server: what to ask for, examples, reading the "
                                              "results, what to do about errors, limits."}]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        if params.get("uri") != GUIDE_URI:
            raise LookupError(f"unknown resource: {params.get('uri')}")
        with open(GUIDE, encoding="utf-8") as fh:
            return {"contents": [{"uri": GUIDE_URI, "mimeType": "text/markdown", "text": fh.read()}]}
    if method == "tools/call":
        tool = next((t for t in TOOLS if t["name"] == params.get("name")), None)
        if tool is None:
            raise LookupError(f"unknown tool: {params.get('name')}")
        image = None
        try:
            result = tool["run"](params.get("arguments") or {})
            if isinstance(result, tuple):
                result, image = result
            failed = False
        except ToolError as error:
            result, failed = {"error": str(error)}, True
        except Exception as error:  # keep the server alive; report the cause
            result, failed = {"error": f"{type(error).__name__}: {error}"}, True
        content = [{"type": "text", "text": json.dumps(result, indent=1, ensure_ascii=False)}]
        if image:
            content.append({"type": "image", "data": base64.b64encode(image).decode("ascii"), "mimeType": "image/png"})
        return {"content": content, "isError": failed}
    raise LookupError(f"method not found: {method}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--allow-path", action="append", default=[],
                        help="folder models may be read from and results written to (repeatable)")
    options = parser.parse_args()
    ALLOWED.extend(os.path.realpath(p) for p in (options.allow_path or [os.getcwd()]))

    # Gmsh prints to stdout, which belongs to the protocol: keep a private
    # copy of it for the replies and point file descriptor 1 at stderr.
    replies = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            if not isinstance(message, dict) or "id" not in message:
                continue  # notification: nothing to answer
            try:
                reply = {"jsonrpc": "2.0", "id": message["id"], "result": handle(message)}
            except LookupError as error:
                reply = {"jsonrpc": "2.0", "id": message["id"],
                         "error": {"code": -32601, "message": str(error.args[0])}}
        replies.write(json.dumps(reply, ensure_ascii=False) + "\n")
        replies.flush()


if __name__ == "__main__":
    main()
