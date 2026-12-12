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
import difflib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

SERVER_VERSION = "1.1.0"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")

# The slicers this server can drive. `vendor` is the preset folder used
# (each app also ships other makers' presets, which its own validation does
# not reliably accept). Creality Print needs `--cli` to enter console mode
# and a flag to keep the G-code; Bambu Studio can also write a 3MF project.
SLICERS = {
    "crealityprint": {
        "title": "Creality Print", "dir": "/opt/crealityprint", "vendor": "Creality",
        "args": ["--cli"], "slice_args": ["--need-gcode-file"], "project": False,
    },
    "bambustudio": {
        "title": "Bambu Studio", "dir": "/opt/bambustudio", "vendor": "BBL",
        "args": [], "slice_args": [], "project": True,
    },
}
SLICER = dict(SLICERS["crealityprint"], name="crealityprint")
APP_DIR = SLICER["dir"]
PROFILE_DIR = os.path.join(APP_DIR, "resources", "profiles", SLICER["vendor"])
KINDS = ("machine", "process", "filament")
# The console slicer reads meshes only; it has no STEP importer, and a plain
# 3MF without Creality Print's project data fails its validation.
MODEL_EXTENSIONS = (".stl", ".obj")

# What the slicer's exit codes mean, where the text in its result.json is
# misleading (it always talks about "the 3mf", whatever the input was).
RETURN_CODES = {
    -2: "the slicer rejected an option (unknown setting name or bad value)",
    -17: "the process preset is not compatible with the printer preset",
    -50: "the model does not fit inside the printer's build volume",
    -51: "the settings failed the slicer's validation",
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
    ["printer_settings_id", "print_settings_id", "filament_settings_id", "curr_bed_type"]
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
# Model size (STL only; used to explain a "does not fit" result)
# --------------------------------------------------------------------------
def stl_size(path):
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as fh:
            head = fh.read(84)
            lo, hi = [float("inf")] * 3, [float("-inf")] * 3
            count = struct.unpack("<I", head[80:84])[0] if len(head) == 84 else -1
            if count >= 0 and size == 84 + 50 * count:  # binary STL
                for _ in range(count):
                    record = fh.read(50)
                    values = struct.unpack("<12f", record[:48])
                    for i in range(3, 12):
                        axis = i % 3
                        lo[axis] = min(lo[axis], values[i])
                        hi[axis] = max(hi[axis], values[i])
            else:  # ASCII STL
                fh.seek(0)
                for line in fh:
                    parts = line.split()
                    if len(parts) == 4 and parts[0] == b"vertex":
                        for axis in range(3):
                            value = float(parts[axis + 1])
                            lo[axis] = min(lo[axis], value)
                            hi[axis] = max(hi[axis], value)
        if hi[0] < lo[0]:
            return None
        return {axis: round(hi[i] - lo[i], 3) for i, axis in enumerate("xyz")}
    except (OSError, ValueError, struct.error):
        return None


# --------------------------------------------------------------------------
# Slicing
# --------------------------------------------------------------------------
LOG_LINE = re.compile(r"^\[[^\]]*\] \[[^\]]*\] \[(\w+)\]\s+(?:\[\w+\.cpp:\d+ [^\]]*\]\s+)?(.*)$")
LOG_NOISE = re.compile(
    r"^(main |CLI command failed|\[PERF|Model::|ModelObject|Initializing StaticPrintConfigs)"
)
GCODE_COMMENT = re.compile(r"^; ([^=:]+?)\s*[=:]\s*(.*)$")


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


def read_gcode(path):
    """Comment metadata of a G-code file: header, print statistics, settings."""
    values = {}
    in_moves = False
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("; EXECUTABLE_BLOCK_START"):
                in_moves = True
            elif line.startswith("; EXECUTABLE_BLOCK_END"):
                in_moves = False
            elif not in_moves and line.startswith("; "):
                match = GCODE_COMMENT.match(line.rstrip())
                if match:
                    values[match.group(1).strip()] = match.group(2).strip().strip('"')
    return values


def number(text):
    try:
        return float(str(text).split(",")[0])
    except (TypeError, ValueError):
        return None


def plate_report(path):
    meta = read_gcode(path)
    # Creality Print writes the statistics after the moves, Bambu Studio in
    # the header ("; model printing time: 9m 1s; total estimated time: 15m 2s").
    time = meta.get("estimated printing time (normal mode)")
    if not time:
        match = re.search(r"total estimated time:\s*([^;]+)", meta.get("model printing time", ""))
        time = match.group(1).strip() if match else None
    report = {
        "gcode": path,
        "print_time": time,
        "layers": int(number(meta.get("total layers count") or meta.get("total layer number")) or 0),
        "height_mm": number(meta.get("max_z_height")),
        "filament_g": number(meta.get("total filament used [g]") or meta.get("filament used [g]")
                             or meta.get("total filament weight [g]")),
        "filament_mm": number(meta.get("filament used [mm]") or meta.get("total filament length [mm]")),
    }
    bounds = [number(v) for v in meta.get("OBJECTS_BOUNDING", "").split(",") if v]
    if len(bounds) == 6 and None not in bounds:
        report["placed_at_mm"] = {"min": bounds[:3], "max": bounds[3:]}
        report["size_mm"] = {a: round(bounds[i + 3] - bounds[i], 3) for i, a in enumerate("xyz")}
    report["settings"] = {k: meta[k] for k in REPORT_SETTINGS if k in meta}
    return report


def write_preset(folder, kind, name):
    """A resolved preset as a file the slicer loads (it ignores `inherits`)."""
    data = resolve(kind, name)
    data["from"] = "system"
    path = os.path.join(folder, f"{kind}.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return path, data


def slice_model(args):
    model = checked_path(args.get("model"), "model")
    if not os.path.isfile(model):
        raise ToolError(f"model: {model} does not exist")
    if not model.lower().endswith(MODEL_EXTENSIONS):
        raise ToolError("model: the slicer takes .stl or .obj here; export the part as STL "
                        "from the CAD app (SolidCraft: file.export with an .stl path)")
    printer = args.get("printer")
    if not printer:
        raise ToolError("printer: a printer preset name is required (see list_printers)")

    machine = resolve("machine", printer)
    if printer not in selectable("machine"):
        raise ToolError(f"{printer!r} is a base preset, not a printer.{suggest(printer, list(selectable('machine')))}")
    process = args.get("process") or machine.get("default_print_profile")
    filament = args.get("filament") or first(machine.get("default_filament_profile"))
    if not process or not filament:
        raise ToolError("this printer has no default process/filament preset; pass process and filament")

    overrides = args.get("overrides") or {}
    if not isinstance(overrides, dict):
        raise ToolError("overrides must be an object of setting name to value")
    for key in overrides:
        if not re.fullmatch(r"[a-z0-9_]+", str(key)):
            raise ToolError(f"overrides: {key!r} is not a setting name (use names like layer_height)")

    stem = os.path.splitext(os.path.basename(model))[0]
    out_dir = checked_path(
        args.get("output_dir") or os.path.join(os.path.dirname(model), f"{stem}.{SLICER['name']}"), "output_dir"
    )
    timeout = int(args.get("timeout_s") or 900)

    work = tempfile.mkdtemp(prefix="slicer-mcp-")
    try:
        machine_file, _ = write_preset(work, "machine", printer)
        process_file, _ = write_preset(work, "process", process)
        filament_file, _ = write_preset(work, "filament", filament)
        raw = os.path.join(work, "out")
        os.mkdir(raw)

        command = [
            os.path.join(APP_DIR, "AppRun"), *SLICER["args"], "--slice", "0", "--debug", "1",
            "--outputdir", raw, *SLICER["slice_args"],
            "--load-settings", f"{machine_file};{process_file}",
            "--load-filaments", filament_file,
        ]
        if SLICER["project"]:
            command += ["--export-3mf", "project.3mf"]
        for key, value in overrides.items():
            if isinstance(value, bool):
                value = "1" if value else "0"
            elif isinstance(value, list):
                value = ",".join(str(v) for v in value)
            command.append(f"--{key.replace('_', '-')}={value}")
        command.append(model)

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

        volume = build_volume(machine)
        report = {
            "ok": ok,
            "printer": printer,
            "process": process,
            "filament": filament,
            "overrides": overrides,
            "build_volume_mm": volume,
            "warnings": warnings,
        }
        if ok:
            os.makedirs(out_dir, exist_ok=True)
            plates = []
            for name in gcodes:
                target = os.path.join(out_dir, name)
                shutil.copyfile(os.path.join(raw, name), target)
                plates.append(plate_report(target))
            report["plates"] = plates
            if model.lower().endswith(".stl"):
                report["model_size_mm"] = stl_size(model)
            project = os.path.join(raw, "project.3mf")
            if os.path.isfile(project):
                # the sliced project: open it in the slicer's window to
                # review, change or print with exactly these settings
                target = os.path.join(out_dir, f"{stem}.3mf")
                shutil.copyfile(project, target)
                report["project_3mf"] = target
        else:
            if done.returncode == 254 and code is None:
                code = -2
            report["return_code"] = code if code is not None else done.returncode
            report["reason"] = RETURN_CODES.get(code) or result.get("error_string") or "slicing failed"
            report["errors"] = errors
            if model.lower().endswith(".stl"):
                size = stl_size(model)
                if size:
                    report["model_size_mm"] = size
            if code == -2 and overrides:
                report["hint"] = "check the names and values in overrides against get_preset"
            if not errors and code != -2:
                tail = [l for l in output.splitlines() if l.strip() and not LOG_LINE.match(l.strip())]
                report["output_tail"] = tail[-15:]
        return report
    finally:
        shutil.rmtree(work, ignore_errors=True)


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
        "description": "Slice a model with {app} to check that it prints: runs the slicer's own "
                       "validation (fits the build volume, settings are consistent) and reports print time, "
                       "filament use, layer count, where the part was placed and the settings actually used. "
                       "On failure, `reason` and `errors` say why. The G-code{project} is written next to the "
                       "model in '<name>.{slicer}/' unless output_dir is given. The part is sliced in the orientation "
                       "it was exported in, so export it with the face that should lie on the bed facing down (-Z).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "model": {"type": "string", "description": "Path to an .stl (or .obj) file in the workspace."},
                "printer": {"type": "string", "description": "Printer preset name from list_printers."},
                "process": {"type": "string", "description": "Process preset (default: the printer's default)."},
                "filament": {"type": "string", "description": "Filament preset (default: the printer's default)."},
                "overrides": {
                    "type": "object",
                    "description": "Settings changed on top of the presets, by setting name, e.g. "
                                   "{\"layer_height\": 0.16, \"wall_loops\": 3, \"sparse_infill_density\": \"25%\", "
                                   "\"enable_support\": true}.",
                },
                "output_dir": {"type": "string", "description": "Folder for the G-code (inside the workspace)."},
                "timeout_s": {"type": "integer", "description": "Give up after this many seconds (default 900)."},
            },
            "required": ["model", "printer"],
        },
        "run": slice_model,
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
                            "slice_model on an STL file exported from the CAD app.",
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        project = " and, as '<name>.3mf', the sliced project to open in the slicer" if SLICER["project"] else ""
        listed = []
        for tool in TOOLS:
            entry = {k: v for k, v in tool.items() if k != "run"}
            entry["description"] = entry["description"].replace("{app}", SLICER["title"]).replace("{project}", project).replace("{slicer}", SLICER["name"])
            listed.append(entry)
        return {"tools": listed}
    if method == "tools/call":
        tool = next((t for t in TOOLS if t["name"] == params.get("name")), None)
        if tool is None:
            raise LookupError(f"unknown tool: {params.get('name')}")
        try:
            result = tool["run"](params.get("arguments") or {})
            failed = False
        except ToolError as error:
            result, failed = {"error": str(error)}, True
        except Exception as error:  # keep the server alive; report the cause
            result, failed = {"error": f"{type(error).__name__}: {error}"}, True
        return {
            "content": [{"type": "text", "text": json.dumps(result, indent=1, ensure_ascii=False)}],
            "isError": failed,
        }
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
