#!/usr/bin/env python3
"""MCP server (stdio) for a stress check of one part.

Answers "does this part hold the load, and how far does it bend?" for a STEP
file exported from the CAD app: faces are held, forces act on faces, and the
result is the largest stress and displacement with a safety factor against
the material's strength, plus a picture of where the stress is.

Linear static analysis of a solid, isotropic part. 3D-printed parts are
neither: the result carries that caveat and a separate check of the tension
across the layers. Needs python3-gmsh, python3-numpy and python3-scipy.
"""

import argparse
import base64
import json
import os
import sys

SERVER_NAME = "fem"
SERVER_VERSION = "1.0.0"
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
             "density_g_cm3": m["density"], "strength_across_layers_mpa": round(m["strength"] * m["across_layers"], 1)}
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
                            "the verdict and notes in the result before relying on a number.",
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
