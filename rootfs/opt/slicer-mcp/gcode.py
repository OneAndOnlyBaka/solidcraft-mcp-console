"""Reading sliced G-code for the slicer MCP server (standard library only).

Understands the comment markers Creality Print (OrcaSlicer style) and Bambu
Studio write: layer changes, feature types, line widths and object labels.
On top of that it works out what a look at the slicer's preview would tell:
where the parts and the prime tower sit, what the first layer looks like,
where supports are, how long the layers take, and it can draw a layer.
"""

import math
import re
import struct
import zlib

COMMENT = re.compile(r"^; ([^=:]+?)\s*[=:]\s*(.*)$")
WORD = re.compile(r"([A-Za-z])\s*(-?\d*\.?\d+)")
OBJECT_START = re.compile(r"^; (?:printing object (.+?) id:\d+ copy \d+|start printing object, unique label id: (\d+))")

# Typical linear shrinkage in percent, the driver of warping. Rule-of-thumb
# values per material family; real filaments vary.
SHRINKAGE = {
    "PLA": 0.3, "PETG": 0.4, "PCTG": 0.4, "TPU": 0.2, "ABS": 0.7, "ASA": 0.6,
    "PC": 0.7, "PA": 1.2, "PA6": 1.2, "PA12": 0.9, "PPA": 0.9, "PP": 1.6,
    "PET": 0.5, "HIPS": 0.6, "PVA": 0.3, "PPS": 0.6,
}
NEEDS_ENCLOSURE = {"ABS", "ASA", "PC", "PA", "PA6", "PA12", "PPA", "PP", "PPS", "HIPS"}

COLOURS = {
    "outer wall": (230, 120, 20), "inner wall": (245, 200, 60), "sparse infill": (180, 50, 50),
    "internal solid infill": (190, 70, 190), "top surface": (220, 60, 60), "bottom surface": (90, 130, 230),
    "bridge": (60, 110, 200), "internal bridge": (60, 110, 200), "overhang wall": (40, 80, 220),
    "support": (40, 170, 90), "support interface": (20, 120, 60), "support transition": (40, 170, 90),
    "prime tower": (120, 120, 120), "wipe tower": (120, 120, 120), "skirt": (110, 170, 170),
    "brim": (110, 170, 170), "gap infill": (250, 250, 250), "ironing": (255, 140, 200),
}
OTHER_COLOUR = (150, 150, 200)


def metadata(path):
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
                match = COMMENT.match(line.rstrip())
                if match:
                    values[match.group(1).strip()] = match.group(2).strip().strip('"')
    return values


def seconds(text):
    """'1h 48m 20s' as seconds."""
    total = 0
    for amount, unit in re.findall(r"(\d+)\s*([dhms])", text or ""):
        total += int(amount) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
    return total or None


def estimated_time(meta):
    text = meta.get("estimated printing time (normal mode)")
    if not text:
        match = re.search(r"total estimated time:\s*([^;]+)", meta.get("model printing time", ""))
        text = match.group(1).strip() if match else None
    return text


def is_tower(feature):
    return "tower" in feature


def is_support(feature):
    return feature.startswith("support")


def is_part(feature):
    """Extrusion that belongs to a printed part itself."""
    return not (is_tower(feature) or is_support(feature) or feature in ("custom", "skirt", "brim", ""))


def walk(path, on_move):
    """Call on_move(state, x0, y0, x1, y1, length, extruding) for each move.

    `state` carries layer (0 before the first layer), z, height, width,
    feature (lower case), object, tool and feed (mm/min). Arcs are passed on
    as short straight pieces.
    """
    state = {"layer": 0, "z": 0.0, "height": 0.0, "width": 0.0, "feature": "custom",
             "object": None, "tool": 0, "feed": 1800.0}
    x = y = z = e = 0.0
    absolute, absolute_e = True, True
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line[0] == ";":
                text = line.strip()
                if text in (";LAYER_CHANGE", "; CHANGE_LAYER"):
                    state["layer"] += 1
                elif text.startswith(";TYPE:"):
                    state["feature"] = text[6:].strip().lower()
                elif text.startswith("; FEATURE:"):
                    state["feature"] = text[10:].strip().lower()
                elif text.startswith(";Z:") or text.startswith("; Z_HEIGHT:"):
                    state["z"] = _number(text.split(":", 1)[1], state["z"])
                elif text.startswith(";HEIGHT:") or text.startswith("; LAYER_HEIGHT:"):
                    state["height"] = _number(text.split(":", 1)[1], state["height"])
                elif text.startswith(";WIDTH:") or text.startswith("; LINE_WIDTH:"):
                    state["width"] = _number(text.split(":", 1)[1], state["width"])
                elif text.startswith("; printing object") or text.startswith("; start printing object"):
                    match = OBJECT_START.match(text)
                    if match:
                        state["object"] = match.group(1) or f"object {match.group(2)}"
                elif text.startswith("; stop printing object"):
                    state["object"] = None
                continue
            code = line.split(";", 1)[0].strip()
            if not code:
                continue
            head = code.split(None, 1)[0].upper()
            if head in ("G0", "G1", "G2", "G3", "G00", "G01", "G02", "G03"):
                words = {k.upper(): float(v) for k, v in WORD.findall(code[len(head):])}
                if "F" in words:
                    state["feed"] = words["F"] or state["feed"]
                nx = (words["X"] if absolute else x + words["X"]) if "X" in words else x
                ny = (words["Y"] if absolute else y + words["Y"]) if "Y" in words else y
                if "Z" in words:
                    z = words["Z"] if absolute else z + words["Z"]
                extruding = False
                if "E" in words:
                    delta = words["E"] - e if absolute_e else words["E"]
                    if absolute_e:
                        e = words["E"]
                    extruding = delta > 0
                if nx != x or ny != y:
                    if head in ("G2", "G3", "G02", "G03") and ("I" in words or "J" in words):
                        _arc(state, on_move, x, y, nx, ny, words.get("I", 0.0), words.get("J", 0.0),
                             head in ("G2", "G02"), extruding)
                    else:
                        on_move(state, x, y, nx, ny, math.hypot(nx - x, ny - y), extruding)
                    x, y = nx, ny
            elif head == "G92":
                words = {k.upper(): float(v) for k, v in WORD.findall(code[3:])}
                if "E" in words:
                    e = words["E"]
            elif head == "G90":
                absolute = True
            elif head == "G91":
                absolute = False
            elif head == "M82":
                absolute_e = True
            elif head == "M83":
                absolute_e = False
            elif head[0] == "T" and head[1:].isdigit() and int(head[1:]) < 64:
                state["tool"] = int(head[1:])


def _number(text, default):
    try:
        return float(text.strip())
    except ValueError:
        return default


def _arc(state, on_move, x0, y0, x1, y1, i, j, clockwise, extruding):
    cx, cy = x0 + i, y0 + j
    radius = math.hypot(i, j)
    start = math.atan2(y0 - cy, x0 - cx)
    end = math.atan2(y1 - cy, x1 - cx)
    sweep = end - start
    if clockwise and sweep >= 0:
        sweep -= 2 * math.pi
    elif not clockwise and sweep <= 0:
        sweep += 2 * math.pi
    steps = max(1, int(abs(sweep) / math.radians(10)))
    px, py = x0, y0
    piece = abs(sweep) * radius / steps
    for step in range(1, steps + 1):
        if step == steps:
            qx, qy = x1, y1
        else:
            angle = start + sweep * step / steps
            qx, qy = cx + radius * math.cos(angle), cy + radius * math.sin(angle)
        on_move(state, px, py, qx, qy, piece, extruding)
        px, py = qx, qy


class Box:
    def __init__(self):
        self.lo = [float("inf"), float("inf")]
        self.hi = [float("-inf"), float("-inf")]

    def add(self, x0, y0, x1, y1):
        if x0 < self.lo[0] or x1 < self.lo[0]:
            self.lo[0] = min(x0, x1)
        if y0 < self.lo[1] or y1 < self.lo[1]:
            self.lo[1] = min(y0, y1)
        if x0 > self.hi[0] or x1 > self.hi[0]:
            self.hi[0] = max(x0, x1)
        if y0 > self.hi[1] or y1 > self.hi[1]:
            self.hi[1] = max(y0, y1)

    def __bool__(self):
        return self.hi[0] >= self.lo[0]

    def report(self):
        return {
            "min": [round(v, 2) for v in self.lo],
            "max": [round(v, 2) for v in self.hi],
            "size": [round(self.hi[0] - self.lo[0], 2), round(self.hi[1] - self.lo[1], 2)],
        }

    def gap(self, other):
        """Distance between two boxes in mm; negative means they overlap."""
        dx = max(self.lo[0] - other.hi[0], other.lo[0] - self.hi[0])
        dy = max(self.lo[1] - other.hi[1], other.lo[1] - self.hi[1])
        if dx < 0 and dy < 0:
            return max(dx, dy)
        return math.hypot(max(dx, 0), max(dy, 0))


def bed_area(meta):
    points = re.findall(r"(-?[\d.]+)x(-?[\d.]+)", meta.get("printable_area", ""))
    if not points:
        return None
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def analyze(path, enclosed=None):
    meta = metadata(path)
    layers = {}
    objects = {}
    tower = Box()
    parts = Box()
    features = {}
    totals = {"time": 0.0, "tools": set(), "changes": 0, "last_tool": None}

    def on_move(state, x0, y0, x1, y1, length, extruding):
        number = state["layer"]
        seconds_taken = length / (state["feed"] / 60.0) if state["feed"] > 0 else 0.0
        totals["time"] += seconds_taken
        if number == 0:
            return
        layer = layers.get(number)
        if layer is None:
            layer = layers[number] = {"z": state["z"], "height": state["height"], "time": 0.0,
                                      "features": {}, "box": Box(), "area": 0.0}
        layer["time"] += seconds_taken
        if not extruding:
            return
        feature = state["feature"]
        layer["features"][feature] = layer["features"].get(feature, 0.0) + length
        features[feature] = features.get(feature, 0.0) + length
        if totals["last_tool"] != state["tool"]:
            if totals["last_tool"] is not None:
                totals["changes"] += 1
            totals["last_tool"] = state["tool"]
            totals["tools"].add(state["tool"])
        if is_tower(feature):
            tower.add(x0, y0, x1, y1)
        elif is_part(feature):
            parts.add(x0, y0, x1, y1)
            layer["box"].add(x0, y0, x1, y1)
            layer["area"] += length * state["width"]
            name = state["object"] or "part"
            item = objects.get(name)
            if item is None:
                item = objects[name] = {"box": Box(), "first": Box(), "first_area": 0.0,
                                        "first_layer": number, "top": 0.0, "tools": set()}
            item["box"].add(x0, y0, x1, y1)
            item["top"] = max(item["top"], state["z"])
            item["tools"].add(state["tool"])
            if number == item["first_layer"]:
                item["first"].add(x0, y0, x1, y1)
                item["first_area"] += length * state["width"]

    walk(path, on_move)
    if not layers:
        raise ValueError("no layers found: this does not look like G-code from Creality Print or Bambu Studio")

    report = {"gcode": path, "layers": len(layers), "height_mm": round(max(l["z"] for l in layers.values()), 3)}
    bed = bed_area(meta)
    if bed:
        report["bed_mm"] = {"min": [bed[0], bed[1]], "max": [bed[2], bed[3]]}

    # objects and the prime tower
    listed = []
    for name, item in objects.items():
        entry = {"name": name, **item["box"].report(), "height_mm": round(item["top"], 2),
                 "filaments": sorted(t + 1 for t in item["tools"])}
        listed.append(entry)
    report["objects"] = listed
    everything = Box()
    for box in (parts, tower):
        if box:
            everything.add(box.lo[0], box.lo[1], box.hi[0], box.hi[1])
    if bed and everything:
        report["inside_bed"] = (everything.lo[0] >= bed[0] - 0.01 and everything.lo[1] >= bed[1] - 0.01
                                and everything.hi[0] <= bed[2] + 0.01 and everything.hi[1] <= bed[3] + 0.01)
    if tower:
        gaps = {name: tower.gap(item["box"]) for name, item in objects.items()}
        nearest = min(gaps, key=gaps.get) if gaps else None
        report["prime_tower"] = {
            **tower.report(),
            "nearest_object": nearest,
            "clearance_mm": round(gaps[nearest], 2) if nearest else None,
            "collides": bool(nearest) and gaps[nearest] < 0,
        }
        if report["prime_tower"]["collides"]:
            report["prime_tower"]["hint"] = ("the prime tower overlaps this object's footprint; move it with "
                                             "slice_model's wipe_tower {x, y}")

    # first layer
    first_number = min(layers)
    first = layers[first_number]
    report["first_layer"] = {
        "z_mm": round(first["z"], 3),
        "height_mm": round(first["height"], 3),
        "footprint": first["box"].report() if first["box"] else None,
        "contact_area_mm2": round(first["area"], 1),
        "extruded_mm": {k: round(v, 1) for k, v in sorted(first["features"].items(), key=lambda kv: -kv[1])},
        "brim": "brim" in first["features"],
        "skirt": "skirt" in first["features"],
    }

    # supports
    support_layers = [n for n, l in layers.items() if any(is_support(f) for f in l["features"])]
    support_length = sum(v for f, v in features.items() if is_support(f))
    total_length = sum(features.values()) or 1.0
    report["supports"] = {"present": bool(support_layers)}
    if support_layers:
        report["supports"].update({
            "layers": len(support_layers),
            "from_z_mm": round(layers[min(support_layers)]["z"], 2),
            "to_z_mm": round(layers[max(support_layers)]["z"], 2),
            "on_first_layer": first_number in support_layers,
            "extruded_mm": round(support_length, 1),
            "share_of_extrusion_pct": round(100 * support_length / total_length, 1),
        })
    report["extrusion_by_feature_pct"] = {
        k: round(100 * v / total_length, 1) for k, v in sorted(features.items(), key=lambda kv: -kv[1])
    }
    report["filaments_used"] = sorted(t + 1 for t in totals["tools"])
    report["filament_changes"] = totals["changes"]

    # layer times: from feed rates only, then scaled to the slicer's estimate
    slicer_total = seconds(estimated_time(meta))
    scale = slicer_total / totals["time"] if slicer_total and totals["time"] else 1.0
    times = sorted((l["time"] * scale, n) for n, l in layers.items())
    middle = times[len(times) // 2][0]

    def entry(pair):
        return {"layer": pair[1], "z_mm": round(layers[pair[1]]["z"], 2), "seconds": round(pair[0], 1)}

    report["layer_times"] = {
        "note": "from the feed rates in the G-code" + (", scaled to the slicer's total estimate"
                                                       if slicer_total else "; no acceleration, so too short"),
        "median_s": round(middle, 1),
        "shortest": [entry(p) for p in times[:3]],
        "longest": [entry(p) for p in times[-3:][::-1]],
        "first_layer_s": round(first["time"] * scale, 1),
    }
    minimum = _number(meta.get("slow_down_layer_time", "").split(",")[0], 0.0)
    if minimum:
        short = [n for seconds_taken, n in times if seconds_taken < minimum]
        report["layer_times"]["cooling_min_layer_time_s"] = minimum
        report["layer_times"]["layers_shorter_than_that"] = len(short)

    report["warping"] = warping(meta, objects, report["first_layer"], enclosed)
    return report


def warping(meta, objects, first_layer, enclosed=None):
    """Rule-of-thumb warping risk; not a simulation."""
    materials = [m.strip().strip('"').upper() for m in re.split(r"[;,]", meta.get("filament_type", "")) if m.strip()]
    if not materials:
        return {"risk": "unknown", "note": "the G-code does not name the filament type"}

    def family(material):
        base = re.split(r"[-+ ]", material)[0]
        return base if base in SHRINKAGE else ("PA" if base.startswith("PA") else base)

    material = max(materials, key=lambda m: SHRINKAGE.get(family(m), 0.5))
    shrink = SHRINKAGE.get(family(material), 0.5)
    brim = first_layer["brim"]
    worst = None
    for name, item in objects.items():
        if not item["first"]:
            continue
        dx = item["first"].hi[0] - item["first"].lo[0]
        dy = item["first"].hi[1] - item["first"].lo[1]
        span = math.hypot(dx, dy)
        height = max(item["top"], 0.0)
        pull = shrink / 100.0 * span
        score = pull * max(0.2, min(1.0, height / 20.0))
        if worst is None or score > worst["score"]:
            worst = {"object": name, "span": span, "height": height, "pull": pull, "score": score}
    if worst is None:
        return {"risk": "unknown", "note": "no part found on the first layer"}
    score = worst["score"]
    factors = []
    if brim:
        score *= 0.6
        factors.append("a brim holds the edges down")
    needs_enclosure = family(material) in NEEDS_ENCLOSURE
    if needs_enclosure:
        if enclosed:
            score *= 0.6
            factors.append("printed in an enclosure")
        elif enclosed is False:
            score *= 1.5
            factors.append(f"{material} without an enclosure cools unevenly")
        else:
            factors.append(f"{material} wants an enclosure; pass enclosed true/false to include that")
    risk = "low" if score < 0.3 else "medium" if score < 0.8 else "high"
    result = {
        "risk": risk,
        "method": "rule of thumb, not a simulation: material shrinkage x longest span of the first layer, "
                  "reduced for low parts and for a brim",
        "material": material,
        "shrinkage_pct": shrink,
        "object": worst["object"],
        "first_layer_span_mm": round(worst["span"], 1),
        "height_mm": round(worst["height"], 1),
        "contraction_over_span_mm": round(worst["pull"], 2),
        "factors": factors,
    }
    if risk != "low":
        advice = []
        if not brim:
            advice.append("add a brim (brim_type outer_only, brim_width 5 or more)")
        if needs_enclosure and not enclosed:
            advice.append("print enclosed and keep the chamber warm")
        advice.append("round sharp corners or turn the part so the long side is shorter on the bed")
        result["advice"] = advice
    result["method"] = ("rule of thumb from shrinkage and span; for a closer look export the part as STEP and "
                        "run simulate_warping of the fem server, if it is installed")
    return result


# --------------------------------------------------------------------------
# Drawing a layer as PNG
# --------------------------------------------------------------------------
def _png(width, height, pixels):
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    stride = width * 3
    rows = b"".join(b"\x00" + bytes(pixels[i:i + stride]) for i in range(0, stride * height, stride))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


OUTLINE = ("outer wall", "prime tower", "wipe tower", "support", "support interface", "brim", "skirt")
# picture coordinates (right, up) of a point on the bed, per view
PROJECTIONS = {
    "top": lambda x, y, z: (x, y),
    "front": lambda x, y, z: (x, z),
    "side": lambda x, y, z: (y, z),
    "iso": lambda x, y, z: ((x - y) * 0.7071, (x + y) * 0.4082 + z * 0.8165),
}


def render(path, layer=1, width=900, fit=False, view="top"):
    """Picture of sliced G-code as PNG bytes.

    view "top": one layer from above, or with layer=0 the outlines of all
    layers. Views "front", "side" and "iso" show the print as built up to
    `layer` (all of it with layer=0): outlines of every layer below, and
    every line of the topmost one, like the layer slider of a slicer preview.
    """
    if view not in PROJECTIONS:
        raise ValueError(f"view is one of {', '.join(PROJECTIONS)}")
    project = PROJECTIONS[view]
    flat = view == "top"
    meta = metadata(path)
    moves = []
    seen = set()

    def on_move(state, x0, y0, x1, y1, length, extruding):
        number = state["layer"]
        if number > 0:
            seen.add(number)
        if not extruding or number == 0:
            return
        feature = state["feature"]
        if flat:
            if layer and number != layer:
                return
            if not layer and feature not in OUTLINE:
                return
        else:
            if layer and number > layer:
                return
            if number != layer and feature not in OUTLINE:
                return
        z = state["z"]
        moves.append((*project(x0, y0, z), *project(x1, y1, z), feature, state["width"]))

    walk(path, on_move)
    if not seen:
        raise ValueError("no layers found: this does not look like G-code from Creality Print or Bambu Studio")
    if layer and layer not in seen:
        raise ValueError(f"layer {layer} does not exist; the file has layers 1 to {max(seen)}")
    if not moves:
        raise ValueError("nothing is printed on that layer")

    bed = bed_area(meta)
    box = Box()
    for x0, y0, x1, y1, _, _ in moves:
        box.add(x0, y0, x1, y1)
    if bed and not fit:  # the whole bed, and whatever lies off it
        for cx, cy in ((bed[0], bed[1]), (bed[2], bed[1]), (bed[2], bed[3]), (bed[0], bed[3])):
            px, py = project(cx, cy, 0.0)
            box.add(px, py, px, py)
    pad = 2.0 if (bed and not fit) else max(5.0, 0.05 * max(box.hi[0] - box.lo[0], box.hi[1] - box.lo[1]))
    x_lo, y_lo, x_hi, y_hi = box.lo[0] - pad, box.lo[1] - pad, box.hi[0] + pad, box.hi[1] + pad
    margin = 12
    width = max(200, min(int(width), 2400))
    scale = (width - 2 * margin) / max(x_hi - x_lo, 1e-6)
    height = int((y_hi - y_lo) * scale) + 2 * margin
    if height > 3000:  # a tall, narrow print seen from the side
        scale *= 3000.0 / height
        height = int((y_hi - y_lo) * scale) + 2 * margin
    pixels = bytearray(b"\x1c\x1e\x22" * (width * height))

    def put(px, py, colour):
        if 0 <= px < width and 0 <= py < height:
            at = (py * width + px) * 3
            pixels[at:at + 3] = bytes(colour)

    def line(x0, y0, x1, y1, colour, thick=1):
        ax = int(round((x0 - x_lo) * scale)) + margin
        ay = height - margin - int(round((y0 - y_lo) * scale))
        bx = int(round((x1 - x_lo) * scale)) + margin
        by = height - margin - int(round((y1 - y_lo) * scale))
        if max(abs(ax), abs(ay), abs(bx), abs(by)) > 20000:
            return
        dx, dy = abs(bx - ax), -abs(by - ay)
        sx, sy = (1 if ax < bx else -1), (1 if ay < by else -1)
        error = dx + dy
        reach = range(-(thick // 2), thick - thick // 2)
        while True:
            for o in reach:
                for p in reach:
                    put(ax + o, ay + p, colour)
            if ax == bx and ay == by:
                break
            twice = 2 * error
            if twice >= dy:
                error += dy
                ax += sx
            if twice <= dx:
                error += dx
                ay += sy

    def bed_line(xa, ya, xb, yb, colour):
        line(*project(xa, ya, 0.0), *project(xb, yb, 0.0), colour)

    step = None
    if bed:
        step = 50 if (bed[2] - bed[0]) > 120 else 10
        if view in ("top", "iso"):
            grid = (44, 47, 54)
            position = math.ceil(bed[0] / step) * step
            while position < bed[2]:
                bed_line(position, bed[1], position, bed[3], grid)
                position += step
            position = math.ceil(bed[1] / step) * step
            while position < bed[3]:
                bed_line(bed[0], position, bed[2], position, grid)
                position += step
        edge = (150, 155, 165)
        for a, b in (((bed[0], bed[1]), (bed[2], bed[1])), ((bed[2], bed[1]), (bed[2], bed[3])),
                     ((bed[2], bed[3]), (bed[0], bed[3])), ((bed[0], bed[3]), (bed[0], bed[1]))):
            bed_line(a[0], a[1], b[0], b[1], edge)

    used = {}
    for x0, y0, x1, y1, feature, line_width in moves:
        colour = COLOURS.get(feature, OTHER_COLOUR)
        used[feature] = "#%02x%02x%02x" % colour
        thick = max(1, min(6, int(line_width * scale * 0.8))) if (flat and layer) else 1
        line(x0, y0, x1, y1, colour, thick)

    notes = {
        "top": "from above, bed origin bottom left; the light outline is the bed",
        "front": "from the front: X to the right, Z up; the light line is the bed",
        "side": "from the right side: Y to the right, Z up; the light line is the bed",
        "iso": "3D view from the front left corner, above; X runs to the lower right, Y to the upper right, Z up",
    }
    shown = "that layer only" if (flat and layer) else "outlines of all layers" if flat else (
        "outlines (outer walls, supports, brim/skirt, prime tower)" + (
            f" up to layer {layer}, and every line of layer {layer}" if layer else " of all layers"))
    info = {
        "view": view,
        "layer": layer or "all",
        "layers_in_file": max(seen),
        "shown": shown,
        "grid_mm": step if view in ("top", "iso") else None,
        "colours": used,
        "note": notes[view],
    }
    if flat:
        info["view_mm"] = {"min": [round(x_lo, 1), round(y_lo, 1)], "max": [round(x_hi, 1), round(y_hi, 1)]}
    return _png(width, height, pixels), info
