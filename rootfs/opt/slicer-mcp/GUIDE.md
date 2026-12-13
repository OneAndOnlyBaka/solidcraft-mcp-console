# Guide: the `crealityprint` and `bambustudio` MCP servers

They slice a part with the real slicer, without opening its window, and tell you whether it prints:
does it fit, are the settings valid, how long does it take, how much filament does it need.

Both servers have the same tools. Use `crealityprint` for Creality printers and `bambustudio` for
Bambu Lab printers. Neither sends anything to a printer.

You do not call the tools yourself. Ask Claude in plain words; it picks the tool and explains the
result. This guide shows what to tell it and how to read the answer.

## Before you start

- The image must be built with `INSTALL_CREALITY_PRINT=true` and/or `INSTALL_BAMBU_STUDIO=true` in
  `.env`.
- In the web console, `claude mcp list` (in `/config/workspace`) must list the server. Approve it in
  Claude Code if it says "Pending approval".
- Models, preset files and results must lie in `/config/workspace`.

## Does the part print?

Tell Claude the printer, the nozzle and the filament.

> Export the part as STL and check that it prints on a K1C with a 0.4 nozzle in PETG.

Claude then:

1. exports the part as **STL or 3MF** (STEP does not work here), with the side that lies on the bed
   facing down,
2. finds the preset names with `list_printers` and `list_presets`,
3. runs `slice_model`, for example:

```json
{
  "model": "bracket.stl",
  "printer": "Creality K1C 0.4 nozzle",
  "overrides": {"wall_loops": 3, "enable_support": true}
}
```

Without `process` and `filament` the printer's default presets are used.

### Reading the result

| Value | Meaning |
|---|---|
| `ok` | `true`: the slicer accepted the part and the settings. |
| `problems` | What needs attention although slicing worked. **Read it even when `ok` is true.** |
| `reason`, `errors`, `hint` | Why it failed, when `ok` is `false`. |
| `plates[].print_time`, `filament_g`, `layers` | Time, filament and layer count. |
| `plates[].settings` | The settings that were really used. |
| `plates[].check` | Where the parts lie, first layer, supports, warping estimate. |

Files are written to `<name>.crealityprint/` or `<name>.bambustudio/` next to the model:

- `plate_1.gcode`: click it in the web console to see the toolpath.
- `<name>.3mf` (Bambu Studio only): the sliced project. Open it in Bambu Studio to print with exactly
  the settings that were checked.

## More things to ask for

| Ask for | What Claude uses |
|---|---|
| "Show me layer 1", "show the print from the front / in 3D" | `render_gcode` with `layer` and `view` (`top`, `front`, `side`, `iso`) |
| "Where are supports, and which layers are too quick to cool?" | `analyze_gcode` |
| "Only slice the first 2 mm as an adhesion test" | `slice_model` with `max_height_mm` |
| "Put both parts on one plate, the second in red" | `slice_model` with `models`, `filaments` and `colors` |
| "Move the prime tower to the back left" | `slice_model` with `wipe_tower` |
| "Use my preset file" | a path to your exported `.json` as `printer`, `process` or `filament` |
| "Would the slicer import this preset?" | `check_preset` |
| "What does the 0.20 mm preset set?" | `get_preset` |

Setting names in `overrides` are the slicer's own, such as `layer_height`, `wall_loops`,
`sparse_infill_density`, `enable_support` and `brim_width`. `get_preset` with `all` lists them.

## Checking a preset file

`check_preset` applies the rules of the slicer's import dialog to a `.json` preset and then slices a
small cube with it. `import.blockers` are reasons the import would refuse or skip the file;
`import.warnings` mean it is imported, but perhaps not as you intended; `load_test` is the cube.

## Tools

| Tool | Needs | Useful options |
|---|---|---|
| `list_printers` | | `query` ("K1C 0.4") |
| `list_presets` | `printer`, `kind` (`process` or `filament`) | `query` ("PETG") |
| `get_preset` | `kind`, `name` | `keys`, `all` |
| `slice_model` | `model` or `models`, `printer` | `process`, `filament`, `filaments`, `overrides`, `max_height_mm`, `wipe_tower`, `enclosed` |
| `check_preset` | `file` | `printer` |
| `analyze_gcode` | `gcode` | `enclosed` |
| `render_gcode` | `gcode` | `view`, `layer`, `fit`, `width_px` |

## When something goes wrong

| Message or symptom | What to do |
|---|---|
| "does not fit inside the printer's build volume" | Turn the part, split it, or choose a larger printer. |
| "rejected an option" | A name or value in `overrides` is wrong; compare with `get_preset`. |
| The filament does not suit the build plate (Bambu) | Set the plate, e.g. `{"curr_bed_type": "Textured PEI Plate"}` in `overrides`. |
| The prime tower overlaps a part | Give it a free corner with `wipe_tower`. |
| "was turned when the slicer arranged the plate" | Creality Print always arranges the parts itself. Fixed positions (`position`, `arrange: false`) work with Bambu Studio only. |
| "did not finish within … s" | Raise `timeout_s`. |

## What it cannot tell you

- The warping estimate is a rule of thumb. For a closer look use `simulate_warping` of the `fem`
  server.
- Presets you saved in your own slicer are not known here. Export them and put the `.json` file in
  the workspace.
- A clean result means the slicer accepts the job. Adhesion, a worn nozzle or damp filament only show
  in a real print.
