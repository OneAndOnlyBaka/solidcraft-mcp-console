# Guide: the `fem` MCP server

Answers two questions about a part before you print it:

- **Does it hold the load, and how far does it bend?** (`analyze_part`)
- **Will it warp, lift off the bed or split between layers?** (`simulate_warping`)

You do not call the tools yourself. Ask the AI in plain words; it exports the part, picks the tool
and explains the result. This guide shows what to tell it and how to read the answer.

## Before you start

- The image must be built with `INSTALL_FEM=true` in `.env`.
- In the web console, `claude mcp list` (in `/config/workspace`) must list `fem`. Approve it in
  Claude Code if it says "Pending approval".
- Models and results must lie in `/config/workspace`.

## Does the part hold?

Tell the AI four things: what holds the part, where which force acts, the material, and how the
part is printed.

> Export the bracket as STEP and check whether it holds 40 N pulling down on the front edge. The
> back is screwed to the wall. PETG, printed standing on its base.

10 N is the weight of about 1 kg. The AI then:

1. exports the part as **STEP** (one solid body; an STL does not work here),
2. looks up the faces with `list_faces`,
3. runs `analyze_part`, for example:

```json
{
  "model": "bracket.step",
  "fixed": {"side": "-x"},
  "loads": [{"faces": {"side": "+x"}, "force": [0, 0, -40]}],
  "material": "PETG",
  "build_direction": "z"
}
```

A face is given as an id from `list_faces`, as a point on it (`{"point": [x, y, z]}`), or as a side
of the part (`{"side": "-z"}`).

### Reading the result

| Value | Meaning |
|---|---|
| `verdict` | The summary. Read this first. |
| `safety_factor` | Strength divided by the highest stress away from the held faces. Below 1 it breaks in this model; aim for 2 or more. |
| `safety_factor_across_layers` | The same for layers being pulled apart. Often the lower one; printing the part in another orientation helps. |
| `max_displacement_mm` | How far it bends at the worst spot. |
| `max_stress_away_from_supports_at` | Where the weak spot is: add material or a rounding there. |
| `reaction_n` | Must be the opposite of `total_load_n` (plus the part's weight with `gravity`). |

Files are written to `<name>.fem/` next to the model: the picture `stress_iso.png` (blue = low, red =
high; the bending is exaggerated), `result.json`, and `result.vtk` for ParaView.

## Will it warp?

Tell the AI the material and the bed and chamber temperature.

> Check the housing STL for warping: ABS, bed 100 °C, chamber 60 °C.

Use the STL you print, **oriented as it is printed**, flat side down. STEP works too.

```json
{"model": "housing.stl", "material": "ABS", "bed_temp_c": 100, "chamber_temp_c": 60, "cell_mm": 3}
```

For the chamber use about 30 for an open printer, 40 to 50 for an enclosed one, and the set
temperature for a heated chamber.

### Reading the result

| Value | Meaning |
|---|---|
| `on_the_bed.bed_pull_off_mpa` | How hard the part pulls on the bed at its worst spot; this lifts corners. |
| `between_layers.max_tension_mpa` | Tension between layers; this splits them. |
| `off_the_bed.underside_out_of_flat_mm` | How far the underside is from flat afterwards, if it stayed stuck. |

**The stresses are upper bounds far above what a real print sees. Use them only to compare.**
Pictures are in `<name>.warp/`: the distorted part, and the pull on the bed seen from below.

### Calibrating with a part you have printed

This is what turns the numbers into a judgement:

1. Simulate a part you have already printed, with your temperatures.
2. Simulate the new part with **the same material and temperatures** and pass the first result:
   - `"reference_held": "old_part.warp/result.json"` if the old part neither lifted nor split,
   - `"reference_lifted": "..."` if its corners came off the bed.
3. The verdict then says whether the new part asks more of your bed than is proven.
   Ratios between 0.8 and 1.25 count as "about the same": the model is not more accurate than that.

Leave `cell_mm` out here: smaller cells give higher peaks, so the server uses the same cell size for
both parts. If the old result does not fit, it simulates the old part again (its model file must
still be there) and puts that result in `<name>.warp/reference_held/`. Results made with another
material or other temperatures are refused, because they are not comparable.

Comparing two new variants without a reference? Then give both the same `cell_mm`.

## Tools

| Tool | Needs | Useful options |
|---|---|---|
| `list_materials` | | |
| `list_faces` | `model` (STEP) | |
| `analyze_part` | `model` (STEP), `fixed`, and `loads` or `gravity` | `material`, `build_direction`, `mesh_size_mm`, `stiffness_factor`, `strength_factor`, `view` |
| `simulate_warping` | `model` (STL or STEP) | `material`, `bed_temp_c`, `chamber_temp_c`, `cell_mm`, `bands`, `supports`, `reference_held`, `reference_lifted` |

Units are mm, N, MPa and °C. Built-in materials: PLA, PETG, ABS, ASA, PC, PA12, PA-CF, PETG-CF,
PLA-CF, TPU-95A, with typical values. For anything that matters, give the AI the values from your
filament's data sheet.

## When something goes wrong

| Message or symptom | What to do |
|---|---|
| "a solid is needed, not a mesh" | `analyze_part` needs STEP. Export the part again as STEP. |
| "separate bodies" | Join the bodies in the CAD app, or export only one. |
| "is the part held well enough?", or a huge displacement | Hold a whole face, so the part cannot move or turn. |
| "more than the limit of … nodes" or "… cells" | Use a larger `mesh_size_mm` or `cell_mm`, or raise `max_nodes` or `max_cells` (takes longer). |
| "nothing flat lies at the bottom" | Turn the part as it is printed, or give `build_direction`. |
| "the STL is not closed" | Export it again or repair it. |
| "that result was made with other settings" | Simulate both parts with the same material, temperatures and `bands`. |
| The highest stress rises with a finer mesh | Normal at sharp inside corners. Round the corner, and compare variants with the same `mesh_size_mm`. |

## What it cannot tell you

- The part is treated as solid and uniform. For sparse infill, lower `stiffness_factor` and
  `strength_factor`.
- No buckling, fatigue, creep, screws, or parts touching each other. Large bending is only roughly
  right.
- Brim, the part fan, draughts and corners that lift during the print are not simulated.

It shows weak spots and which of two variants is better. It does not prove that a part is safe; test
anything that matters with a real print.
