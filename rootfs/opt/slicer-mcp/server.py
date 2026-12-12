#!/usr/bin/env python3
"""MCP server (stdio) around the console mode of a desktop slicer.

Creality Print and Bambu Studio have no MCP server of their own, but both
binaries can slice headlessly (they share the BambuStudio/OrcaSlicer command
line). This server exposes that for one of them (`--slicer`), together with
the printer / process / filament presets the app ships, so an agent can
check that a model exported from the CAD app really prints on a given
printer: does it fit the build volume, do the settings pass the slicer's own
validation, how long does it take and how much filament does it use.

Python standard library only; nothing is fetched from the network.
"""

import argparse
import base64
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import gcode
import mesh

SERVER_VERSION = "1.2.0"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

# The slicers this server can drive. `vendor` is the preset folder used
# (each app also ships other makers' presets, which its own validation does
# not reliably accept). Creality Print needs `--cli` to enter console mode
# and a flag to keep the G-code; Bambu Studio can also write a 3MF project
# and can leave parts where they are instead of arranging them.
SLICERS = {
    "crealityprint": {
        "title": "Creality Print", "dir": "/opt/crealityprint", "vendor": "Creality",
        "args": ["--cli"], "slice_args": ["--need-gcode-file"], "project": False, "placement": False,
    },
    "bambustudio": {
        "title": "Bambu Studio", "dir": "/opt/bambustudio", "vendor": "BBL",
        "args": [], "slice_args": [], "project": True, "placement": True,
    },
}
SLICER = dict(SLICERS["crealityprint"], name="crealityprint")
APP_DIR = SLICER["dir"]
PROFILE_DIR = os.path.join(APP_DIR, "resources", "profiles", SLICER["vendor"])
KINDS = ("machine", "process", "filament")
# The console slicers read meshes only (no STEP). A plain 3MF is unpacked
# into its objects here; a 3MF saved by the slicer itself is passed as it is.
MODEL_EXTENSIONS = (".stl", ".3mf", ".obj")

# What the slicer's exit codes mean, where the text in its result.json is
# misleading (it always talks about "the 3mf", whatever the input was).
RETURN_CODES = {
    -2: "the slicer rejected an option (unknown setting name or bad value)",
    -17: "the process preset is not compatible with the printer preset",
    -24: "the project file was saved by a different slicer or a newer version",
    -50: "the model does not fit inside the printer's build volume",
    -51: "the settings failed the slicer's validation",
    -101: "printed parts collide: the paths of two objects (or an object and the prime tower) overlap",
}

# Settings worth showing by default; a preset has several hundred.
KEY_SETTINGS = {
    "machine": [
        "printer_model", "printable_area", "printable_height", "nozzle_diameter",
        "default_print_profile", "default_filament_profile",
    ],
    "process": [
        "layer_height", "initial_layer_print_height", "wall_loops",
        "top_shell_layers", "bottom_shell_layers", "sparse_infill_density",
        "sparse_infill_pattern", "enable_support", "support_type",
        "support_threshold_angle", "brim_type", "brim_width",
        "outer_wall_speed", "inner_wall_speed", "sparse_infill_speed",
        "travel_speed", "initial_layer_speed",
    ],
    "filament": [
        "filament_type", "nozzle_temperature", "nozzle_temperature_initial_layer",
        "hot_plate_temp", "hot_plate_temp_initial_layer",
        "filament_max_volumetric_speed", "filament_flow_ratio", "filament_density",
    ],
}
REPORT_SETTINGS = (
    ["printer_settings_id", "print_settings_id", "filament_settings_id", "curr_bed_type",
     "enable_prime_tower", "wipe_tower_x", "wipe_tower_y", "prime_tower_width"]
    + KEY_SETTINGS["machine"][1:4] + KEY_SETTINGS["process"] + KEY_SETTINGS["filament"][:5]
)


class ToolError(Exception):
    """A problem the caller can fix; reported as a tool error, not a crash."""


# --------------------------------------------------------------------------
# Presets
# --------------------------------------------------------------------------
_presets = {}


def presets(kind):
    """All presets of one kind, by name, as stored (inheritance unresolved)."""
    if kind not in KINDS:
        raise ToolError(f"kind must be one of {', '.join(KINDS)}")
    if kind not in _presets:
        found = {}
        folder = os.path.join(PROFILE_DIR, kind)
        if not os.path.isdir(folder):
            raise ToolError(f"{SLICER['title']} presets not found in {folder}")
        for entry in sorted(os.listdir(folder)):
            if not entry.endswith(".json"):
                continue
            try:
                with open(os.path.join(folder, entry), encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            # machine/ also holds "machine_model" files (one per printer
            # family); they are not presets.
            if isinstance(data, dict) and "name" in data and data.get("type") == kind:
                found[data["name"]] = data
        _presets[kind] = found
    return _presets[kind]


def suggest(name, names):
    close = difflib.get_close_matches(name, names, n=5, cutoff=0.4)
    if not close:
        lowered = name.lower()
        close = [n for n in names if lowered in n.lower()][:5]
    return f" Did you mean: {'; '.join(close)}?" if close else ""


def resolve(kind, name):
    """A preset with its `inherits` chain merged in (child keys win)."""
    table = presets(kind)
    if name not in table:
        selectable = [n for n, p in table.items() if p.get("instantiation") == "true"]
        raise ToolError(f"no {kind} preset named {name!r}.{suggest(name, selectable)}")
    chain, current = [], name
    while current:
        if current in chain or current not in table:
            break
        chain.append(current)
        current = table[current].get("inherits", "")
    merged = {}
    for item in reversed(chain):
        merged.update(table[item])
    merged.pop("inherits", None)
    merged["name"] = name
    return merged


def selectable(kind):
    return {n: p for n, p in presets(kind).items() if p.get("instantiation") == "true"}


def compatible(kind, printer):
    """Names of the process / filament presets made for this printer."""
    names = []
    for name in selectable(kind):
        if printer in (resolve(kind, name).get("compatible_printers") or []):
            names.append(name)
    return names


def first(value):
    return value[0] if isinstance(value, list) and value else value


def build_volume(machine):
    """Size of the build volume in mm from a resolved printer preset."""
    points = re.findall(r"(-?[\d.]+)x(-?[\d.]+)", str(machine.get("printable_area", "")))
    if not points:
        return None
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    try:
        height = float(machine.get("printable_height"))
    except (TypeError, ValueError):
        height = None
    return {"x": max(xs) - min(xs), "y": max(ys) - min(ys), "z": height}


# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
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


# --------------------------------------------------------------------------
# Presets for one slicing run
# --------------------------------------------------------------------------
def load_preset(folder, filename, kind, ref):
    """Write one preset as a file the slicer loads, inherited values resolved.

    `ref` is the name of a preset the slicer ships, or the path of a preset
    file in the workspace (as exported from the slicer's window). Such a file
    usually holds only the changed values and names its parent in `inherits`.
    """
    if not isinstance(ref, str) or not ref:
        raise ToolError(f"{kind}: a preset name or a path to a .json preset file is required")
    if ref.lower().endswith(".json"):
        path = checked_path(ref, kind)
        try:
            with open(path, encoding="utf-8") as fh:
                own = json.load(fh)
        except (OSError, ValueError) as error:
            raise ToolError(f"{kind}: cannot read {path}: {error}")
        if not isinstance(own, dict):
            raise ToolError(f"{kind}: {path} is not a preset file")
        if own.get("type") not in (None, kind):
            raise ToolError(f"{kind}: {path} is a {own.get('type')} preset")
        parent = own.get("inherits") or ""
        data = resolve(kind, parent) if parent else {}
        data.update(own)
        data["name"] = own.get("name") or os.path.splitext(os.path.basename(path))[0]
        data["from"] = "User"
        if parent:
            data["inherits"] = parent
        else:
            data.pop("inherits", None)
        data["type"] = kind
    else:
        data = resolve(kind, ref)
        data["from"] = "system"
    target = os.path.join(folder, filename)
    with open(target, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return target, data


# --------------------------------------------------------------------------
# Models for one slicing run
# --------------------------------------------------------------------------
def model_items(args):
    raw = args.get("models")
    if raw is None:
        raw = [args.get("model")] if args.get("model") else []
    if not isinstance(raw, list) or not raw:
        raise ToolError("model: give `model` (one path) or `models` (a list)")
    items = []
    for entry in raw:
        if isinstance(entry, str):
            entry = {"path": entry}
        if not isinstance(entry, dict) or not entry.get("path"):
            raise ToolError("models: each entry is a path or an object with `path`")
        path = checked_path(entry["path"], "model")
        if not os.path.isfile(path):
            raise ToolError(f"model: {path} does not exist")
        if not path.lower().endswith(MODEL_EXTENSIONS):
            raise ToolError(f"model: {os.path.basename(path)}: the slicer takes .stl, .3mf or .obj here; export "
                            "the part as STL or 3MF from the CAD app (SolidCraft: file.export)")
        position = entry.get("position")
        if position is not None and not (isinstance(position, list) and len(position) == 2):
            raise ToolError("models: position is [x, y] in mm on the bed")
        items.append({
            "path": path,
            "filament": int(entry.get("filament") or 1),
            "position": position,
            "rotation_z": float(entry.get("rotation_z") or 0),
        })
    return items


def prepare_models(items, folder, max_height):
    """Meshes as the files handed to the slicer, with what was done to them."""
    prepared, used = [], set()

    def unique(name):
        stem, n = name, 1
        while name.lower() in used:
            n += 1
            name = f"{stem}_{n}"
        used.add(name.lower())
        return name

    for item in items:
        path = item["path"]
        extension = os.path.splitext(path)[1].lower()
        stem = os.path.splitext(os.path.basename(path))[0]
        changes = item["rotation_z"] or item["position"] or max_height
        try:
            if extension == ".obj":
                if changes:
                    raise ToolError(f"model: {os.path.basename(path)}: rotation, position and max_height_mm "
                                    "need an STL or 3MF file")
                used.add(os.path.splitext(os.path.basename(path))[0].lower())
                prepared.append({"file": path, "source": path, "filament": item["filament"]})
                continue
            if extension == ".3mf":
                found = mesh.read_3mf(path)
                meshes = [(f"{stem}_{name}" if len(found) > 1 else stem, triangles) for name, triangles in found]
            else:
                meshes = [(stem, mesh.read_stl(path))]
            for name, triangles in meshes:
                entry = {"source": path, "filament": item["filament"]}
                if item["rotation_z"]:
                    triangles = mesh.rotate_z(triangles, item["rotation_z"])
                    entry["rotated_deg"] = item["rotation_z"]
                if max_height:
                    triangles, cut = mesh.cut_above(triangles, float(max_height))
                    if cut:
                        entry["cut_at_mm"] = float(max_height)
                if item["position"]:
                    triangles = mesh.move_to(triangles, float(item["position"][0]), float(item["position"][1]))
                    entry["position"] = item["position"]
                entry["size_mm"] = mesh.size(triangles)
                lo, hi = mesh.bounds(triangles)
                entry["at_mm"] = {"min": [round(v, 2) for v in lo[:2]], "max": [round(v, 2) for v in hi[:2]]}
                # the slicer labels objects by file name, so every part needs its own
                distinct = unique(name)
                if extension == ".stl" and not changes and distinct == name:
                    entry["file"] = path
                else:
                    entry["file"] = os.path.join(folder, distinct + ".stl")
                    mesh.write_stl(entry["file"], triangles)
                prepared.append(entry)
        except mesh.MeshError as error:
            raise ToolError(f"model: {error}")
    return prepared


# --------------------------------------------------------------------------
# Slicing
# --------------------------------------------------------------------------
LOG_LINE = re.compile(r"^\[[^\]]*\] \[[^\]]*\] \[(\w+)\]\s+(?:\[\w+\.cpp:\d+ [^\]]*\]\s+)?(.*)$")
LOG_NOISE = re.compile(
    r"^(main |CLI command failed|\[PERF|Model::|ModelObject|Initializing StaticPrintConfigs|glfw|error_code 65544"
    r"|could not found group_nozzle_info|found slicing or export error|Start processing gcode"
    r"|Finished processing gcode|rename_file |Exporting G-code|do_export|export_gcode|process_impl"
    r"|Generating |Filling layers|generate_support_material|make_perimeters|.* memory info)"
)
# distinct colours for filaments, which Bambu Studio needs to tell them apart
PALETTE = ["#F2754E", "#3F8E43", "#2850E0", "#F4EE2A", "#FFFFFF", "#161616", "#A03CF7", "#00B1B7"]


def slicer_messages(output):
    """The slicer's own error and warning lines, without the log noise."""
    errors, warnings = [], []
    for line in output.splitlines():
        match = LOG_LINE.match(line.strip())
        if not match:
            # printed bare, just before the usage text
            if line.startswith("Invalid option") or "Unknown file format" in line:
                errors.append(line.strip())
            continue
        level, text = match.group(1), match.group(2).strip()
        if not text or LOG_NOISE.match(text):
            continue
        target = errors if level in ("error", "fatal") else warnings if level == "warning" else None
        if target is not None and text not in target:
            target.append(text)
    return errors, warnings


def number(text):
    try:
        return float(str(text).split(",")[0])
    except (TypeError, ValueError):
        return None


def numbers(text):
    values = [number(v) for v in re.split(r"[;,]", str(text or "")) if v.strip()]
    return [v for v in values if v is not None]


def plate_report(path, models, enclosed=None):
    meta = gcode.metadata(path)
    grams = numbers(meta.get("total filament used [g]") or meta.get("filament used [g]")
                    or meta.get("total filament weight [g]"))
    lengths = numbers(meta.get("filament used [mm]") or meta.get("total filament length [mm]"))
    report = {
        "gcode": path,
        "print_time": gcode.estimated_time(meta),
        "layers": int(number(meta.get("total layers count") or meta.get("total layer number")) or 0),
        "height_mm": number(meta.get("max_z_height")),
        "filament_g": round(sum(grams), 2) if grams else None,
        "filament_mm": round(sum(lengths), 2) if lengths else None,
    }
    if len(grams) > 1:
        # with several filaments this includes what is flushed into the prime tower
        report["filament_g_each"] = grams
    report["settings"] = {k: meta[k] for k in REPORT_SETTINGS if k in meta}
    problems = []
    try:
        analysis = gcode.analyze(path, enclosed)
    except (OSError, ValueError) as error:
        report["check"] = {"error": str(error)}
        return report, problems
    check = {k: analysis[k] for k in ("objects", "inside_bed", "prime_tower", "filament_changes") if k in analysis}
    first = analysis["first_layer"]
    check["first_layer"] = {k: first[k] for k in ("footprint", "contact_area_mm2", "brim", "skirt")}
    check["supports"] = analysis["supports"]
    check["warping"] = {k: analysis["warping"].get(k) for k in ("risk", "material", "first_layer_span_mm")
                        if analysis["warping"].get(k) is not None}
    report["check"] = check

    if analysis.get("inside_bed") is False:
        problems.append("something is printed outside the bed")
    tower = analysis.get("prime_tower")
    if tower and tower["collides"]:
        problems.append(f"the prime tower overlaps {tower['nearest_object']}; move it with wipe_tower {{x, y}}")
    elif tower and tower["clearance_mm"] is not None and tower["clearance_mm"] < 2:
        problems.append(f"the prime tower is only {tower['clearance_mm']} mm from {tower['nearest_object']}")
    # did the slicer turn a part when arranging? (Creality Print labels objects by file name)
    by_name = {os.path.basename(m["file"]): m for m in models if m.get("size_mm")}
    for item in analysis["objects"]:
        model = by_name.get(item["name"])
        if not model:
            continue
        mx, my = model["size_mm"]["x"], model["size_mm"]["y"]
        ox, oy = item["size"]
        # the extruded outline is about one line width smaller than the model
        if abs(ox - mx) > 1.5 or abs(oy - my) > 1.5:
            item["turned_by_slicer"] = True
            problems.append(f"{item['name']} was turned when the slicer arranged the plate: it covers "
                            f"{ox} x {oy} mm on the bed, the model is {mx} x {my} mm")
    if analysis["warping"].get("risk") == "high":
        problems.append("high warping risk (rule of thumb); see analyze_gcode for the reasoning")
    return report, problems


def slice_model(args):
    items = model_items(args)
    native = None
    for item in items:
        if item["path"].lower().endswith(".3mf") and mesh.is_slicer_project(item["path"]):
            if len(items) > 1:
                raise ToolError("a slicer project (.3mf with settings) is sliced on its own, not with other models")
            native = item["path"]
    printer = args.get("printer")
    if not printer and not native:
        raise ToolError("printer: a printer preset name is required (see list_printers)")

    overrides = dict(args.get("overrides") or {})
    if not isinstance(args.get("overrides") or {}, dict):
        raise ToolError("overrides must be an object of setting name to value")
    tower = args.get("wipe_tower")
    if tower is not None:
        if not (isinstance(tower, dict) and "x" in tower and "y" in tower):
            raise ToolError("wipe_tower is {\"x\": mm, \"y\": mm}, the tower's lower left corner on the bed")
        overrides.setdefault("wipe_tower_x", tower["x"])
        overrides.setdefault("wipe_tower_y", tower["y"])
    for key in overrides:
        if not re.fullmatch(r"[a-z0-9_]+", str(key)):
            raise ToolError(f"overrides: {key!r} is not a setting name (use names like layer_height)")

    max_height = args.get("max_height_mm")
    arrange = args.get("arrange")
    if any(item["position"] for item in items):
        if arrange:
            raise ToolError("a model with `position` cannot be combined with arrange true")
        arrange = False
    if arrange is None:
        arrange = True
    if native and (max_height or any(i["position"] or i["rotation_z"] for i in items)):
        raise ToolError("position, rotation_z and max_height_mm are not available for a slicer project; "
                        "the project's own plate layout is used")
    if not arrange and not native and not SLICER["placement"]:
        raise ToolError(f"{SLICER['title']}'s console always arranges the parts itself; fixed positions "
                        "(arrange false, position) need the bambustudio server")

    first_path = items[0]["path"]
    stem = os.path.splitext(os.path.basename(first_path))[0]
    out_dir = checked_path(
        args.get("output_dir") or os.path.join(os.path.dirname(first_path), f"{stem}.{SLICER['name']}"), "output_dir"
    )
    timeout = int(args.get("timeout_s") or 900)

    work = tempfile.mkdtemp(prefix="slicer-mcp-")
    try:
        raw = os.path.join(work, "out")
        os.mkdir(raw)
        os.mkdir(os.path.join(work, "models"))
        command = [os.path.join(APP_DIR, "AppRun"), *SLICER["args"], "--slice", "0", "--debug", "1",
                   "--outputdir", raw, *SLICER["slice_args"]]
        report = {"ok": False}
        machine = None
        process = filaments = None
        if printer:
            machine_file, machine = load_preset(work, "machine.json", "machine", printer)
            if not printer.lower().endswith(".json") and printer not in selectable("machine"):
                raise ToolError(f"{printer!r} is a base preset, not a printer."
                                f"{suggest(printer, list(selectable('machine')))}")
            process = args.get("process") or machine.get("default_print_profile")
            filaments = args.get("filaments") or ([args["filament"]] if args.get("filament") else None) \
                or [first(machine.get("default_filament_profile"))]
            if not process or not all(filaments):
                raise ToolError("this printer has no default process/filament preset; pass process and filament")
            if not isinstance(filaments, list):
                raise ToolError("filaments is a list of filament presets")
            process_file, _ = load_preset(work, "process.json", "process", process)
            filament_files = [load_preset(work, f"filament{i + 1}.json", "filament", ref)[0]
                              for i, ref in enumerate(filaments)]
            command += ["--load-settings", f"{machine_file};{process_file}",
                        "--load-filaments", ";".join(filament_files)]
            colours = args.get("colors") or PALETTE
            if len(filaments) > 1:
                if len(colours) < len(filaments):
                    raise ToolError("colors: give one colour (#RRGGBB) per filament")
                command.append("--filament-colour=" + ";".join(colours[:len(filaments)]))
            report.update(printer=machine["name"], process=process, filaments=filaments)
        elif any(args.get(k) for k in ("process", "filament", "filaments")):
            raise ToolError("process and filament presets need `printer` as well")

        if native:
            models = []
            command.append(native)
            report["project"] = native
        else:
            models = prepare_models(items, os.path.join(work, "models"), max_height)
            for model in models:
                if not 1 <= model["filament"] <= len(filaments):
                    raise ToolError(f"model filament {model['filament']}: only {len(filaments)} filament(s) given; "
                                    "list them in `filaments`")
            if not arrange:
                command += ["--arrange", "0", "--orient", "0"]
            if len(models) > 1 or len(filaments) > 1:
                command += ["--load-filament-ids", ",".join(str(m["filament"]) for m in models)]
        if SLICER["project"]:
            command += ["--export-3mf", "project.3mf"]
        for key, value in overrides.items():
            if isinstance(value, bool):
                value = "1" if value else "0"
            elif isinstance(value, list):
                value = ",".join(str(v) for v in value)
            command.append(f"--{key.replace('_', '-')}={value}")
        command += [m["file"] for m in models]

        try:
            done = subprocess.run(
                command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, timeout=timeout, cwd=work,
            )
        except subprocess.TimeoutExpired:
            raise ToolError(f"slicing did not finish within {timeout} s (raise timeout_s)")
        except OSError as error:
            raise ToolError(f"could not start {SLICER['title']}: {error}")
        output = done.stdout.decode("utf-8", errors="replace")

        result = {}
        try:
            with open(os.path.join(raw, "result.json"), encoding="utf-8") as fh:
                result = json.load(fh)
        except (OSError, ValueError):
            pass
        code = result.get("return_code")
        gcodes = sorted(f for f in os.listdir(raw) if f.endswith(".gcode"))
        ok = done.returncode == 0 and code == 0 and bool(gcodes)
        errors, warnings = slicer_messages(output)
        for plate in result.get("sliced_plates") or []:
            text = (plate.get("warning_message") or "").strip()
            if text and text not in warnings:
                warnings.append(text)

        report["ok"] = ok
        report["overrides"] = overrides
        if machine:
            report["build_volume_mm"] = build_volume(machine)
        if models:
            report["models"] = [
                {"file": os.path.basename(m["file"]), **{k: m[k] for k in
                 ("filament", "size_mm", "rotated_deg", "cut_at_mm", "position") if k in m}}
                for m in models
            ]
            report["arranged_by_slicer"] = bool(arrange)
        report["warnings"] = warnings
        if ok:
            os.makedirs(out_dir, exist_ok=True)
            plates, problems = [], []
            for name in gcodes:
                target = os.path.join(out_dir, name)
                shutil.copyfile(os.path.join(raw, name), target)
                plate, found = plate_report(target, models, args.get("enclosed"))
                plates.append(plate)
                problems += [p for p in found if p not in problems]
            report["plates"] = plates
            report["problems"] = problems
            project = os.path.join(raw, "project.3mf")
            if os.path.isfile(project):
                # the sliced project: open it in the slicer's window to
                # review, change or print with exactly these settings
                target = os.path.join(out_dir, f"{stem}.sliced.3mf" if native else f"{stem}.3mf")
                shutil.copyfile(project, target)
                report["project_3mf"] = target
        else:
            if done.returncode == 254 and code is None:
                code = -2
            report["return_code"] = code if code is not None else done.returncode
            report["reason"] = RETURN_CODES.get(code) or result.get("error_string") or "slicing failed"
            report["errors"] = errors
            if code == -2 and overrides:
                report["hint"] = "check the names and values in overrides against get_preset"
            if any("prime tower" in e.lower() for e in errors):
                report["hint"] = "set the prime tower's position with wipe_tower {x, y} (lower left corner, in mm)"
            if not errors and code != -2:
                tail = [l for l in output.splitlines() if l.strip() and not LOG_LINE.match(l.strip())]
                report["output_tail"] = tail[-15:]
        return report
    finally:
        shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------
# G-code tools
# --------------------------------------------------------------------------
def gcode_path(args):
    path = checked_path(args.get("gcode"), "gcode")
    if not os.path.isfile(path):
        raise ToolError(f"gcode: {path} does not exist")
    return path


def analyze_gcode(args):
    try:
        return gcode.analyze(gcode_path(args), args.get("enclosed"))
    except ValueError as error:
        raise ToolError(str(error))


def render_gcode(args):
    path = gcode_path(args)
    layer = args.get("layer", 1)
    layer = 0 if layer in ("all", 0) else int(layer)
    try:
        fit = args.get("fit")
        png, info = gcode.render(path, layer, int(args.get("width_px") or 900), bool(layer) if fit is None else bool(fit))
    except ValueError as error:
        raise ToolError(str(error))
    target = f"{os.path.splitext(path)[0]}.{'all' if not layer else 'layer%d' % layer}.png"
    with open(checked_path(target, "image"), "wb") as fh:
        fh.write(png)
    info["image"] = target
    return info, png


# --------------------------------------------------------------------------
# Preset tools
# --------------------------------------------------------------------------
def matches(query, *texts):
    if not query:
        return True
    words = str(query).lower().split()
    haystack = " ".join(str(t) for t in texts).lower()
    return all(word in haystack for word in words)


def list_printers(args):
    printers = []
    for name in selectable("machine"):
        machine = resolve("machine", name)
        if not matches(args.get("query"), name, machine.get("printer_model", "")):
            continue
        printers.append({
            "printer": name,
            "model": machine.get("printer_model"),
            "nozzle_mm": number(first(machine.get("nozzle_diameter"))),
            "build_volume_mm": build_volume(machine),
            "default_process": machine.get("default_print_profile"),
            "default_filament": first(machine.get("default_filament_profile")),
        })
    return {"count": len(printers), "printers": printers}


def list_presets(args):
    kind = args.get("kind")
    if kind not in ("process", "filament"):
        raise ToolError("kind must be process or filament")
    printer = args.get("printer")
    if not printer:
        raise ToolError("printer: a printer preset name is required (see list_printers)")
    resolve("machine", printer)
    items = []
    for name in compatible(kind, printer):
        preset = resolve(kind, name)
        if kind == "process":
            item = {"name": name, "layer_height": number(preset.get("layer_height"))}
        else:
            item = {
                "name": name,
                "type": first(preset.get("filament_type")),
                "nozzle_temperature": number(first(preset.get("nozzle_temperature"))),
            }
        if matches(args.get("query"), name, item.get("type", "")):
            items.append(item)
    return {"printer": printer, "kind": kind, "count": len(items), "presets": items}


def get_preset(args):
    kind = args.get("kind")
    preset = resolve(kind, args.get("name") or "")
    keys = args.get("keys")
    if args.get("all"):
        settings = preset
    elif keys:
        settings = {k: preset[k] for k in keys if k in preset}
        missing = [k for k in keys if k not in preset]
        if missing:
            hints = {k: difflib.get_close_matches(k, list(preset), n=3, cutoff=0.5) for k in missing}
            return {"kind": kind, "name": preset["name"], "settings": settings, "not_in_preset": hints}
    else:
        settings = {k: preset[k] for k in KEY_SETTINGS[kind] if k in preset}
    return {"kind": kind, "name": preset["name"], "settings": settings}


TOOLS = [
    {
        "name": "list_printers",
        "description": "Printer presets {app} ships (one per printer and nozzle size), with "
                       "nozzle diameter, build volume in mm and the default process and filament preset. "
                       "Use the `printer` value in the other tools.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Words that must all appear in the name, e.g. 'K1C 0.4'."},
            },
        },
        "run": list_printers,
    },
    {
        "name": "list_presets",
        "description": "Process (print quality) or filament presets made for one printer preset.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "printer": {"type": "string", "description": "Printer preset name from list_printers."},
                "kind": {"type": "string", "enum": ["process", "filament"]},
                "query": {"type": "string", "description": "Words that must all appear, e.g. 'PETG' or '0.16mm'."},
            },
            "required": ["printer", "kind"],
        },
        "run": list_presets,
    },
    {
        "name": "get_preset",
        "description": "Settings of a preset with inherited values resolved. Returns the main settings "
                       "(layer height, walls, infill, supports, speeds, temperatures, build volume) unless "
                       "`keys` or `all` is given.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(KINDS)},
                "name": {"type": "string", "description": "Preset name."},
                "keys": {"type": "array", "items": {"type": "string"}, "description": "Only these settings."},
                "all": {"type": "boolean", "description": "Every setting of the preset (several hundred)."},
            },
            "required": ["kind", "name"],
        },
        "run": get_preset,
    },
    {
        "name": "slice_model",
        "description": "Slice one or several parts with {app} to check that they print: runs the slicer's own "
                       "validation (fits the build volume, settings are consistent) and reports print time, "
                       "filament use, layer count and the settings actually used. Each plate also gets a `check` "
                       "read from the G-code: where every object and the prime tower sit, first-layer footprint, "
                       "supports, a rule-of-thumb warping risk. `problems` lists what needs attention (prime "
                       "tower overlapping a part, a part turned by the slicer, something off the bed); read it "
                       "even when `ok` is true. On failure, `reason` and `errors` say why. The G-code{project} "
                       "is written next to the first model in '<name>.{slicer}/' unless output_dir is given. "
                       "Parts are sliced in the orientation they were exported in, so export them with the face "
                       "that should lie on the bed facing down (-Z). {placement}",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Path to one .stl or .3mf file in the workspace. A 3MF "
                          "with several objects becomes one part per object. A 3MF project saved by the slicer "
                          "itself is sliced with its own plates and settings; `printer` is then optional."},
                "models": {
                    "type": "array",
                    "description": "Several parts on one plate, instead of `model`. Each entry is a path or an object.",
                    "items": {
                        "type": ["string", "object"],
                        "properties": {
                            "path": {"type": "string"},
                            "filament": {"type": "integer", "description": "Which entry of `filaments` prints it (1 = first)."},
                            "rotation_z": {"type": "number", "description": "Turn the part about the vertical axis, in degrees, before slicing."},
                            "position": {"type": "array", "items": {"type": "number"},
                                         "description": "[x, y] of the part's centre on the bed in mm; turns automatic arranging off."},
                        },
                    },
                },
                "printer": {"type": "string", "description": "Printer preset name from list_printers, or the path of a printer preset .json file in the workspace."},
                "process": {"type": "string", "description": "Process preset name or path of a .json preset file (default: the printer's default)."},
                "filament": {"type": "string", "description": "Filament preset name or path of a .json preset file (default: the printer's default)."},
                "filaments": {"type": "array", "items": {"type": "string"},
                              "description": "Several filaments for a multi-colour or multi-material print, instead of `filament`. "
                                             "A prime tower and the flushing between colours are then part of the result."},
                "colors": {"type": "array", "items": {"type": "string"}, "description": "One #RRGGBB per filament (default: distinct colours)."},
                "overrides": {
                    "type": "object",
                    "description": "Settings changed on top of the presets, by setting name, e.g. "
                                   "{\"layer_height\": 0.16, \"wall_loops\": 3, \"sparse_infill_density\": \"25%\", "
                                   "\"enable_support\": true, \"curr_bed_type\": \"Textured PEI Plate\"}.",
                },
                "wipe_tower": {"type": "object", "description": "Lower left corner of the prime tower on the bed, {\"x\": mm, \"y\": mm}.",
                               "properties": {"x": {"type": "number"}, "y": {"type": "number"}}},
                "arrange": {"type": "boolean", "description": "true (default): the slicer arranges the parts. false: every part stays where "
                            "its file puts it (the plate layout of a 3MF is kept)."},
                "max_height_mm": {"type": "number", "description": "Slice only the lowest part of the models, up to this height: a quick "
                                  "first-layers or bed-adhesion test without a separate model."},
                "enclosed": {"type": "boolean", "description": "Whether the printer is enclosed; used by the warping estimate only."},
                "output_dir": {"type": "string", "description": "Folder for the G-code (inside the workspace)."},
                "timeout_s": {"type": "integer", "description": "Give up after this many seconds (default 900)."},
            },
        },
        "run": slice_model,
    },
    {
        "name": "analyze_gcode",
        "description": "What the slicer's preview would show, read from a sliced .gcode file: position and size of "
                       "every object and of the prime tower (with clearance and collision check), whether everything "
                       "is on the bed, the first layer (footprint, contact area, brim, what is extruded), where "
                       "supports are (layers, height range, share), extrusion by feature type, filament changes, "
                       "layer times (shortest, longest, layers below the cooling minimum) and a rule-of-thumb "
                       "warping estimate with its reasoning.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "gcode": {"type": "string", "description": "Path to a .gcode file in the workspace, e.g. from slice_model."},
                "enclosed": {"type": "boolean", "description": "Whether the printer is enclosed; used by the warping estimate."},
            },
            "required": ["gcode"],
        },
        "run": analyze_gcode,
    },
    {
        "name": "render_gcode",
        "description": "Picture of a sliced .gcode file from above: one layer drawn with its extrusion lines coloured "
                       "by feature type on the bed outline, or all layers at once (outer walls, supports, brim, "
                       "prime tower) to see the plate layout. Returns the PNG and saves it next to the G-code.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "gcode": {"type": "string", "description": "Path to a .gcode file in the workspace."},
                "layer": {"type": ["integer", "string"], "description": "Layer number, 1 = first layer (default), or \"all\"."},
                "fit": {"type": "boolean", "description": "true: zoom to what is printed (default for a single layer). "
                        "false: show the whole bed (default for \"all\")."},
                "width_px": {"type": "integer", "description": "Image width in pixels (default 900)."},
            },
            "required": ["gcode"],
        },
        "run": render_gcode,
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
            "serverInfo": {"name": SLICER["name"], "version": SERVER_VERSION},
            "instructions": f"Checks that a 3D model prints by slicing it with {SLICER['title']} and "
                            f"its {SLICER['vendor']} printer presets. Typical flow: list_printers to find the printer preset, "
                            "optionally list_presets / get_preset to choose process and filament, then "
                            "slice_model on an STL or 3MF file exported from the CAD app and read "
                            "`problems` in its result. analyze_gcode and render_gcode look closer at the "
                            "sliced G-code.",
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        project = " and, as '<name>.3mf', the sliced project to open in the slicer" if SLICER["project"] else ""
        placement = ("Parts can be given fixed positions (`position`, `arrange` false)." if SLICER["placement"] else
                     "This slicer always arranges the parts itself and may turn them; fixed positions are not possible.")
        listed = []
        for tool in TOOLS:
            entry = {k: v for k, v in tool.items() if k != "run"}
            entry["description"] = entry["description"].replace("{app}", SLICER["title"]).replace("{project}", project).replace("{slicer}", SLICER["name"]).replace("{placement}", placement)
            listed.append(entry)
        return {"tools": listed}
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
    parser.add_argument("--slicer", choices=sorted(SLICERS), default="crealityprint",
                        help="which installed slicer to drive (default: crealityprint)")
    parser.add_argument("--app-dir", help="where the slicer's AppImage is unpacked (default: /opt/<slicer>)")
    parser.add_argument("--allow-path", action="append", default=[],
                        help="folder models may be read from and G-code written to (repeatable)")
    options = parser.parse_args()
    global APP_DIR, PROFILE_DIR
    SLICER.update(SLICERS[options.slicer], name=options.slicer)
    APP_DIR = options.app_dir or SLICER["dir"]
    PROFILE_DIR = os.path.join(APP_DIR, "resources", "profiles", SLICER["vendor"])
    ALLOWED.extend(os.path.realpath(p) for p in (options.allow_path or [os.getcwd()]))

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
        sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
