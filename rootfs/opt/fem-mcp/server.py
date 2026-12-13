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
SERVER_VERSION = "1.1.0"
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
    "rounded corners, a split part), or a new part against one you have printed. A part that printed fine "
    "gives the level your printer and bed take; pass that as bed_adhesion_mpa and reference_layer_tension_mpa",
    "the part stays stuck to the bed until the end; lifting corners are not simulated. bed_pull_off_mpa says "
    "how hard the part tries. It rises with the height of solid material above an edge and with sharp "
    "corners, hardly with the span",
    "the temperature around the part is a guess: bed temperature at the bed, falling to the chamber "
    "temperature within a few millimetres (bed_reach_mm)",
    "brim, mouse ears, draughts and a part fan are not in the model",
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


def model_path(args):
    path = checked_path(args.get("model"), "model")
    if not os.path.isfile(path):
        raise ToolError(f"model: {path} does not exist")
    if not path.lower().endswith(MODEL_EXTENSIONS):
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
            nodes, tets, surface, size = fem.mesh(args.get("mesh_size_mm"), int(args.get("max_nodes") or 40000))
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
    path = model_path(args)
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

    try:
        with fem.geometry(path):
            lo, hi = fem.model_box()
            nodes, tets, surface, size, flattened = warp.layered_mesh(
                build, bands, args.get("mesh_size_mm"), int(args.get("max_nodes") or 8000))
        result = warp.simulate(nodes, tets, surface, material, build, bands, shrink_of, cooldown_of)
    except fem.FemError as error:
        raise ToolError(str(error))

    bed_tris, bed_nodes = result["bed_tris"], result["bed_nodes"]
    report = {
        "model": path,
        "material": {"name": material["name"], "youngs_modulus_mpa": round(material["E"], 1),
                     "expansion_1e6_per_k": cte, "set_temp_c": set_temp,
                     "strength_across_layers_mpa": round(material["strength_used"] * material["across_layers"], 1)},
        "temperatures_c": {"bed": bed, "chamber": chamber, "room": room, "bed_reach_mm": reach},
        "build_direction": build,
        "size_mm": [round(float(v), 2) for v in (hi - lo)],
        "height_mm": round(result["height"], 2),
        "shrink_strain_percent": {
            "lowest_band_while_printing": round(100 * shrink_of(float(result["band_height"][0])), 3),
            "highest_band_while_printing": round(100 * shrink_of(float(result["band_height"][-1])), 3),
            "total_down_to_room_temperature": round(100 * cte * 1e-6 * max(0.0, set_temp - room) * factor, 3),
        },
    }

    def at(point):
        return [round(float(v), 1) for v in point]

    states = {}
    for name in ("printed", "cooled"):
        pull = warp.normal_stress(result[name]["stress"], d)
        mean, where, contact = warp.pull_off(nodes, bed_tris, pull)
        states[name] = (pull, mean, where)
    contact_area = contact
    pull_printed, mean_printed, where_printed = states["printed"]
    report["on_the_bed"] = {
        "contact_area_mm2": round(contact_area, 1),
        "bed_pull_off_mpa": round(max(mean_printed, 0.0), 3),
        "bed_pull_off_at": at(where_printed),
        "bed_pull_off_after_cooling_mpa": round(max(states["cooled"][1], 0.0), 3),
        "what": "tension between part and bed, mean over the most loaded 5 % of the contact area, at the end of "
                "the print (bed still hot) and after everything cooled to room temperature",
    }
    above = result["h"] > max(0.15 * result["height"], 1e-6)
    across = np.where(above, warp.normal_stress(result["cooled"]["stress"], d), -1e30)
    worst = int(across.argmax())
    # the single highest node sits in a corner and climbs with a finer mesh; the level that 1 % of the
    # nodes exceed is steadier
    high = float(np.percentile(across[above], 99)) if above.any() else 0.0
    layer_strength = material["strength_used"] * material["across_layers"]
    report["between_layers"] = {
        "max_tension_mpa": round(max(high, 0.0), 2),
        "at": at(nodes[worst]),
        "times_strength_across_layers": round(max(high, 0.0) / layer_strength, 2),
        "what": "tension across the layers that the most loaded 1 % of the part exceeds (above the lowest 15 % of "
                "the height), and where the peak is, part cooled and still on the bed. An elastic upper bound: compare it between variants or with a part that printed "
                "without splitting, not with the strength as such",
    }

    u = result["released"]["u"]
    flat, _ = warp.flatness(nodes, d, bed_nodes, u)
    # distortion: what is left of the movement once a uniform shrink and a rigid move are taken out
    centre = nodes.mean(axis=0)
    r = nodes - centre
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
    deformed = nodes + u
    change = (deformed.max(axis=0) - deformed.min(axis=0)) - (nodes.max(axis=0) - nodes.min(axis=0))
    report["off_the_bed"] = {
        "underside_out_of_flat_mm": round(flat, 3),
        "max_distortion_mm": round(float(amount[far]), 3),
        "max_distortion_at": at(nodes[far]),
        "size_change_mm": [round(float(v), 3) for v in change],
        "mean_shrink_percent": round(-100 * float(fit[3]), 3),
        "what": "the part taken off the bed at room temperature. underside_out_of_flat: how far the face that lay "
                "on the bed is from a plane. max_distortion: largest deviation from a part that only shrank evenly",
    }

    span = float(np.linalg.norm(hi - lo))
    verdict = []
    adhesion = args.get("bed_adhesion_mpa")
    pull_value = report["on_the_bed"]["bed_pull_off_mpa"]
    if adhesion is not None:
        ratio = pull_value / float(adhesion) if float(adhesion) > 0 else float("inf")
        report["on_the_bed"]["bed_adhesion_mpa"] = float(adhesion)
        report["on_the_bed"]["share_of_adhesion_used"] = round(ratio, 2)
        if ratio >= 1:
            verdict.append(f"corners are likely to lift: the pull on the bed ({pull_value} MPa) exceeds the "
                           f"level given as held ({adhesion} MPa)")
        elif ratio >= 0.5:
            verdict.append(f"little reserve against lifting: the pull on the bed is {round(100 * ratio)} % of the level given as held")
        else:
            verdict.append(f"the pull on the bed is {round(100 * ratio)} % of the level given as held")
    else:
        verdict.append(f"pull on the bed at the worst spot (elastic upper bound): {pull_value} MPa near "
                       f"{at(where_printed)}; a number for comparing variants, or pass bed_adhesion_mpa (the "
                       "value this tool gives for a part your bed held) to have it compared")
    tension = report["between_layers"]["max_tension_mpa"]
    reference = args.get("reference_layer_tension_mpa")
    if reference is not None and float(reference) > 0:
        share = tension / float(reference)
        report["between_layers"]["times_reference"] = round(share, 2)
        verdict.append(f"tension between layers is {round(share, 2)} times that of the reference part "
                       f"near {report['between_layers']['at']}" + ("; more than the part known to hold" if share > 1 else ""))
    else:
        verdict.append(f"tension between layers (elastic upper bound): {tension} MPa near {report['between_layers']['at']}; "
                       "a number for comparing variants")
    if flat > 0.002 * span or flat > 0.5:
        verdict.append(f"even if it stays stuck, the underside ends up {round(flat, 2)} mm out of flat")
    else:
        verdict.append(f"if it stays stuck to the end, the underside stays flat within {round(flat, 2)} mm")
    report["verdict"] = verdict
    report["mesh"] = {"size_mm": round(size, 3), "nodes": int(len(nodes)), "elements": int(len(tets)),
                      "bands": int(result["bands"]), "band_height_mm": round(result["height"] / result["bands"], 2),
                      "flattened_x": round(flattened, 1)}
    if result["bands"] < bands:
        report["mesh"]["note"] = (f"only {result['bands']} of {bands} bands hold elements; use a smaller mesh_size_mm "
                                  "(and a higher max_nodes) to resolve the height")
    report["notes"] = WARP_NOTES

    os.makedirs(out_dir, exist_ok=True)
    view = args.get("view", "iso")
    width = int(args.get("width_px") or 900)
    try:
        top = float(amount[far]) or 1.0
        png, exaggeration = fem.render(nodes, surface, distortion, amount, top, view, width)
        top_pull = max(float(np.percentile(pull_printed[bed_nodes], 99)), 1e-6)
        bottom_view = {"z": "bottom", "x": "left", "y": "front"}.get("xyz"[int(np.argmax(np.abs(d)))], "bottom")
        png_bed, _ = fem.render(nodes, surface, np.zeros_like(u), np.maximum(pull_printed, 0.0), top_pull, bottom_view, width)
    except fem.FemError as error:
        raise ToolError(str(error))
    image = os.path.join(out_dir, f"warp_{view}.png")
    with open(image, "wb") as fh:
        fh.write(png)
    image_bed = os.path.join(out_dir, "bed_pull.png")
    with open(image_bed, "wb") as fh:
        fh.write(png_bed)
    vtk = os.path.join(out_dir, "result.vtk")
    fem.write_vtk(vtk, nodes, tets, u, result["released"]["stress"])
    report["pictures"] = {
        "warp": {"image": image, "view": view, "exaggerated_x": round(exaggeration, 1),
                 "colours": f"distortion off the bed, blue = 0 to red = {round(top, 3)} mm (bar on the left)"},
        "bed_pull": {"image": image_bed, "view": bottom_view,
                     "colours": f"tension across the layers at the end of the print, blue = 0 to red = "
                                f"{round(top_pull, 3)} MPa and above; the side facing you lay on the bed"},
    }
    report["result_file"] = vtk
    with open(os.path.join(out_dir, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1)
    return report, png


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
        "description": "Does this part warp when printed? Builds the part (STEP, oriented as printed) in height "
                       "bands that shrink as they cool, stuck to the bed, then cools it to room temperature and "
                       "takes it off. Reports how hard the part pulls on the bed at its worst spot (what makes "
                       "corners lift), the tension between layers (what makes them split), and how far the part "
                       "is from flat and from its shape once it is off the bed. A simplified elastic simulation: "
                       "its stresses are upper bounds, meant for comparing variants (orientation, material, "
                       "chamber temperature, geometry) or a new part with one that is known to print. "
                       "Returns a picture of the distorted part and saves one of the pull on the bed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Path to a .step file in the workspace; the face on the bed must be flat."},
                "material": {"description": "A name from list_materials (default PLA) or an object as in analyze_part, "
                             "then with cte_1e6_per_k and set_temp_c as well.",
                             "type": ["string", "object"]},
                "build_direction": {"type": ["string", "array"], "description": "Direction the layers are stacked in, "
                                    "pointing away from the bed, in the model's axes (default z)."},
                "bed_temp_c": {"type": "number", "description": "Bed temperature (default: usual for the material)."},
                "chamber_temp_c": {"type": "number", "description": "Air around the part while printing: about 30 for "
                                   "an open printer (default), 40 to 50 enclosed, 60 and more with a heated chamber."},
                "room_temp_c": {"type": "number", "description": "Temperature the finished part cools to (default 22)."},
                "bed_adhesion_mpa": {"type": "number", "description": "Level of bed_pull_off_mpa your bed holds: "
                                     "take it from this tool's result for a part that printed without lifting "
                                     "(same material and temperatures). The new part is compared with it."},
                "reference_layer_tension_mpa": {"type": "number", "description": "between_layers.max_tension_mpa of a "
                                                "part that printed without splitting, to compare with."},
                "cte_1e6_per_k": {"type": "number", "description": "Thermal expansion in 1e-6/K (default: typical for the material)."},
                "set_temp_c": {"type": "number", "description": "Temperature below which shrinkage turns into stress "
                               "(default: the material's glass transition)."},
                "strain_factor": {"type": "number", "description": "Multiplies the shrinkage, to calibrate against a test print (default 1)."},
                "bed_reach_mm": {"type": "number", "description": "Height over which the bed keeps the part warm (default 5)."},
                "bands": {"type": "integer", "description": "Number of height bands (default 8). The result should not "
                          "change much with more bands; check that for anything that matters."},
                "mesh_size_mm": {"type": "number", "description": "Largest element edge (default: about 1/18 of the part's diagonal)."},
                "max_nodes": {"type": "integer", "description": "Upper limit for the mesh (default 8000, about a minute; time grows fast with it)."},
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
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": "Stress check for one part: does it hold the load, how far does it bend. Export the "
                            "part as STEP from the CAD app, pick faces with list_faces, then analyze_part with "
                            "the held faces, the forces and the material. It models a solid, uniform part; read "
                            "the verdict and notes in the result before relying on a number. simulate_warping "
                            "estimates whether the part warps or lifts off the bed when printed.",
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [{k: v for k, v in tool.items() if k != "run"} for tool in TOOLS]}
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
