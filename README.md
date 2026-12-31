# solidcraft-mcp-console

[![M8ven Score](https://m8ven.ai/badge/mcp/oneandonlybaka-solidcraft-mcp-console-4jfc8z?v=f0dd37242d1836287ba65c83f6ab14a0)](https://m8ven.ai/mcp/oneandonlybaka-solidcraft-mcp-console-4jfc8z?s=readme)

SolidCraft, its MCP server and a web console with your AI assistant in a single container: describe
a part in plain language and watch the AI build it live in the CAD app, all in one browser tab. Use
Claude Code, GitHub Copilot or a model of your own from Ollama. A panel lists every step the AI
takes, and when it is done you review the result: rate the steps, circle
what is wrong on a picture of the part, play its motions like a video, and send it back. Optionally
the Creality Print and Bambu Studio slicers are built in too, so the AI can check that the part
prints on your printer, and a stress check that tells whether it holds a load.

[![Watch the demo video on YouTube (2:13)](doc/images/demo-video.jpg)](https://youtu.be/lsrgKrCl4-U)

**[Watch the demo on YouTube](https://youtu.be/lsrgKrCl4-U)** (2:13): a part is built, sliced,
reviewed and accepted, followed by eleven designs that show what else is possible.

<sub>The commands in the video come from a script and run through the same MCP servers the AI uses.
Waiting times are shortened.</sub>

## Don't describe the mistake. Circle it.

*"The slot on the right, no, the other one, a bit wider"* is a tedious way to correct a 3D part.
Here you draw on it:

[![Left: a picture of the part with a red circle and the label "1 mm wider", and a green circle around a screw hole that stays. Right: the part after the rework, with the wider channel and a smaller fillet](doc/images/review-rework.png)](doc/review-panel.md)

- **The AI asks before it calls the work done.** You get a summary and pictures of the part, right
  next to the model.
- **Mark, rate, comment.** Circle the spot in one of eight colours, pin a note to it, reject a single step and say why.
- **Send it, and the AI carries on by itself.** Your marks and notes arrive in the chat, the AI
  reworks the part and asks again, until you accept.
- **Speak up any time.** Turn the model, capture the view, mark it, and say "see my
  feedback" in the chat.
- **Works with the AI you use.** Claude Code, GitHub Copilot or an Ollama model on your own machine.
- **Nothing gets lost.** Every review is saved with its pictures in the project's folder, and what you decided
  goes into the project's notes.

### It moves? Watch it move.

A still picture does not tell whether a lid opens far enough or a slider jams. So for hinges, slides and gears the
AI adds the motion to its review, and you play it like a video:

[![The motion player: the lid of a box opens until it touches the wall behind it. The bar under the time line turns red where the parts collide](doc/images/motion-review.gif)](doc/review-panel.md#check-what-moves)

- **Play, slow down, go frame by frame.** From 0.25× to 2×, or drag the time line.
- **See where it collides.** The time line is red where parts touch, with their names and the volume they share.
- **Stop and circle it.** Mark the very frame that is wrong; the AI is told which position of the mechanism it is.
- **Move it yourself.** Drag the time line, and the mechanism follows in the SolidCraft window.
- **Rate every motion** with 👍 or 👎 and a reason.

It is part of the image, there is nothing extra to install. **[See how it works, with screenshots](doc/review-panel.md)**

<sub>Pictures from a scripted demo; the changes to the part are real.</sub>

## What is inside

The container wires five things together:

1. **[SolidCraft](https://github.com/tangency-labs/solidcraft) desktop**, a parametric CAD app,
   installed from the upstream `.deb` release on top of
   [`linuxserver/baseimage-selkies`](https://github.com/linuxserver/docker-baseimage-selkies) and
   streamed to the browser.
2. **SolidCraft's built-in MCP server** (`solidcraft-cli mcp`). It attaches to the running app, so
   every change the agent makes shows up in the desktop tab. With no app running it falls back to a
   headless session.
3. **A web console for your AI assistant**: [code-server](https://github.com/coder/code-server)
   (VS Code in the browser) with Claude Code, GitHub Copilot Chat and, if you want, the models of an
   Ollama server; plus Thingraph's CAD Viewer and GCode Viewer extensions to look at parts and
   toolpaths, and a PDF viewer. The workspace it opens already registers the MCP servers for all of
   them. See [Choose your AI](#choose-your-ai).
4. **Slicers with an MCP server (optional, off by default)**:
   [Creality Print](https://github.com/CrealityOfficial/CrealityPrint) (`crealityprint`) and
   [Bambu Studio](https://github.com/bambulab/BambuStudio) (`bambustudio`). Neither has an MCP
   server of its own, so this repository adds a small one around their console mode. The AI uses
   it to slice an exported part for a given printer and read back whether it fits, whether the
   settings are valid, and the print time and filament use.

5. **The SolidCraft panel**, an extension for the web console written for this repository: the
   SolidCraft desktop as a tab next to your files, the list of steps the AI takes in the CAD app,
   the slicer and the stress check, and the review. See
   [SolidCraft panel, steps and review](#solidcraft-panel-steps-and-review).

All five run in the same container as the same user, so the MCP server reaches the app over
`localhost` and no cross-container networking is needed.

> This is an unofficial community project. It is not affiliated with or endorsed by Anthropic,
> GitHub, Microsoft, Ollama, Tangency Labs, Creality, Bambu Lab, LinuxServer.io or Coder.

## Requirements

- A Linux x86_64 host (SolidCraft is installed from its `linux-x86_64` package). Windows with
  Docker Desktop (WSL 2 backend) runs the same Linux container, but is not tested; see
  [Troubleshooting](#troubleshooting) for line endings.
- Docker with the Compose plugin, or Podman with `podman-compose`.
- Internet access during the build and on first start (the console's extensions are downloaded
  then).
- One of: a Claude account (Claude Code), a GitHub account with Copilot, or an Ollama server with a
  model that can use tools.
- About 4.9 GB of disk space for the image (about 6.4 GB with both slicers, 0.3 GB more with the
  stress check).

## Quick start

```bash
git clone https://github.com/OneAndOnlyBaka/solidcraft-mcp-console.git
cd solidcraft-mcp-console
docker compose up -d --build      # or: podman-compose up -d --build
```

The first build takes a few minutes. Then open `http://localhost:8080/`: the web console (VS Code
Web) with the AI assistants, and the SolidCraft desktop as a tab in it. There is no second address.

### Choose your AI

The web console opens `/config/workspace`, which contains a `.mcp.json` registering the `solidcraft`
and `review` MCP servers (and `crealityprint` / `bambustudio` / `fem` if you built them in). All
assistants read it, so there is nothing to connect:

| AI | How to start |
|---|---|
| **Claude Code** | Click the spark in the activity bar and log in, or open a terminal (``Ctrl+` ``) and run `claude`. Approve the MCP servers when asked. |
| **GitHub Copilot** | Open the chat (`Ctrl+Alt+I`) and sign in with GitHub. |
| **Ollama** | Set `OLLAMA_URL` in `.env` and recreate the container. Then open the same chat, pick your model and the agent **solidcraft**. No account needed. |

Then ask for something, e.g. *"create a 40×20×10 mm block with a 6 mm hole through the middle"*, and
watch it happen in the SolidCraft tab. If you closed that tab, the speech bubble in the activity bar
brings it back (*Open SolidCraft*).

**[Setup and limits of each AI: doc/ai-assistants.md](doc/ai-assistants.md)**, including how the
container reaches an Ollama server on your machine.

### SolidCraft panel, steps and review

The speech bubble with the cube in the activity bar opens the SolidCraft panel:

- **Steps.** Every command the AI runs in SolidCraft, every slicer run and every stress check
  appears as it happens, green or red, with what was sent and what came back.
- **Review.** When the AI has finished a piece of work it asks for your review instead of just
  saying "done". You rate the steps with 👍 / 👎, give a reason for a rejected one, and choose
  *Accept* or *Rework*. The AI gets that back and continues.
- **Marks on pictures.** Click a picture of the part and draw on it, in eight colours: a circle around a
  spot, an arrow, a numbered label with a note ("2 mm higher"). The AI receives the marked picture and
  the notes.
- **Motions.** For a mechanism the AI adds animations: play them, go frame by frame, see where parts collide, mark a
  frame, or move the mechanism in the SolidCraft window with the time line.
- **Feedback at any time.** Turn the model to a spot, press *Capture view*, mark it and send it.
  Then say "see my feedback" in the chat.
- **Several projects at once.** Steps, reviews and feedback are kept apart by project (the nearest
  Git repository, also in subfolders). A list at the top of the panel switches between them and
  shows the chosen project's design in the SolidCraft window, always in its newest version; a second list picks
  another design of the project. With *Follow the work* both go where the AI works.
  Feedback reaches only chats working on that project. All chats share one SolidCraft app;
  the guide says how the AI addresses its own design in it.

Each review is saved with its pictures in the `reviews/` folder of the project. Git leaves that folder out.

**[Guide with screenshots: doc/review-panel.md](doc/review-panel.md)**, including how the chat picks
up your review. The reference for the server behind it is
[rootfs/opt/review-mcp/GUIDE.md](rootfs/opt/review-mcp/GUIDE.md).

How it is put together: a small pass-through in front of the CAD servers (`tap.py`) writes each tool
call to a file the panel watches, whichever AI made it; `cli.py`, in front of `solidcraft-cli`, does so for designs
saved from the terminal; the panel compares the designs open in the app with their files and loads changed ones; the `review` MCP server hands the AI's request to the panel and waits for your
answer; the desktop tab shows the Selkies stream through the web console's own proxy
(`/proxy/3000/`). Nothing of this leaves the container.

### Check that a part prints

This needs at least one slicer in the image. They are off by default: set
`INSTALL_CREALITY_PRINT=true` and/or `INSTALL_BAMBU_STUDIO=true` in `.env` and rebuild
(`docker compose up -d --build`). Each adds its MCP server and a desktop menu entry. A step-by-step
[guide](rootfs/opt/slicer-mcp/GUIDE.md) comes with it, see [Guides](#guides).

Once a part exists, ask for the check and name your printer, e.g. *"export the part as STL and
check that it prints on a K1C with a 0.4 nozzle in PETG"* or *"... on a Bambu Lab A1 in PLA"*.
The AI exports the part from SolidCraft and slices it with the slicer for that printer. Each
slicer has its own MCP server, `crealityprint` (Creality printers) and `bambustudio` (Bambu Lab
printers), with the same tools:

| Tool | What it does |
|---|---|
| `list_printers` | Printer presets the slicer ships, with nozzle size, build volume and default process and filament. |
| `list_presets` | Process (quality) or filament presets made for one printer. |
| `get_preset` | The settings of a preset: layer height, walls, infill, supports, speeds, temperatures. |
| `slice_model` | Slices one or several parts with a printer, process and filament preset and reports whether they print. |
| `check_preset` | Tells whether the slicer's import dialog would take a preset file, and lets the slicer load it. |
| `analyze_gcode` | Reads a sliced G-code file: where the parts and the prime tower sit, first layer, supports, layer times, warping estimate. |
| `render_gcode` | Draws the sliced G-code as a PNG: a layer or the whole plate from above, or the print from the front, the side or in 3D. |

`slice_model` takes:

- **Parts**: one `.stl` or `.3mf` file, or several parts for one plate. A 3MF with several objects
  becomes one part per object. Each part can be assigned a filament, turned about the vertical
  axis and, with Bambu Studio, given a fixed position on the bed.
- **Presets**: names of presets the slicer ships, or paths of your own preset files (`.json`, as
  exported from the slicer's window) in the workspace. A file that only holds the changed values
  and names its parent in `inherits` is completed from that parent.
- **Several filaments** for multi-colour prints. The prime tower and the flushing between colours
  are then part of the result, and `wipe_tower` sets the tower's position.
- **Overrides** for single settings, such as `{"layer_height": 0.16, "enable_support": true}`.
- **`max_height_mm`** to slice only the lowest part of the models, for a quick first-layer or
  bed-adhesion test without a separate model.

It reports print time, filament use, layer count and the settings that were actually used. If the
parts do not fit the build volume, collide, or the settings fail the slicer's validation, it
reports the slicer's reason instead, for example that a filament does not suit the selected build
plate. Each sliced plate also gets a check read from the G-code, and `problems` lists what needs
attention even though slicing succeeded: the prime tower overlapping or nearly touching a part, a
part the slicer turned while arranging, something printed off the bed, a high warping risk.

The output is written next to the first model, in `<name>.crealityprint/` or
`<name>.bambustudio/`:

- `plate_1.gcode`, the sliced G-code.
- With Bambu Studio also `<name>.3mf`, the sliced project. Open it in Bambu Studio to review,
  change or print the part with exactly the settings that were checked. Such a project can also be
  given to `slice_model` again; it is then sliced with its own plates and settings.

Limits:

- The slicers' console mode reads meshes only, so export parts as STL or 3MF, not STEP.
- Parts are sliced in the orientation they were exported in. Model them with the face that should
  lie on the bed facing down.
- Creality Print's console always arranges the parts itself and may turn them; the result says
  so when it did. Fixed positions (`position`, `arrange: false`) work with Bambu Studio only.
- Each server offers its own maker's printers.
- The warping estimate is a rule of thumb (material shrinkage times the longest span of the first
  layer, reduced for low parts and a brim), not a simulation; `simulate_warping` of the `fem`
  server (below) looks closer. Layer times are derived from the feed rates and scaled to the
  slicer's total.
- `check_preset` applies the rules of the import code (File > Import > Import Configs, read from
  the slicers' sources: a version number, the key that tells the kind of preset, a name that is
  not a shipped preset's, a known parent, known setting names) and then slices a small cube with
  the file. It does not click through the dialog, and it does not know the presets you saved in
  your own slicer.
- The front, side and 3D pictures draw the outlines of the layers, not solid surfaces.
- The servers validate and slice. They do not send anything to a printer.

To look at the results in the web console, click a file in the explorer: the
[CAD Viewer](https://open-vsx.org/extension/thingraph/cad-viewer) extension opens exported parts
(STL, STEP, OBJ) in 3D and the
[GCode Viewer](https://open-vsx.org/extension/thingraph/gcode-viewer) extension shows the sliced
toolpath of a `.gcode` file (it also opens 3MF). PDF files (drawings, data sheets) open with
the [vscode-pdf](https://open-vsx.org/extension/tomoki1207/pdf) extension. All three are
third-party extensions installed from Open VSX on first start.

The slicers' windows are also available on the desktop (right-click menu, "Creality Print" and
"Bambu Studio").

### Check that a part holds a load

This needs the stress check in the image. It is off by default: set `INSTALL_FEM=true` in `.env`
and rebuild. It adds the `fem` MCP server. A step-by-step [guide](rootfs/opt/fem-mcp/GUIDE.md) comes
with it, see [Guides](#guides).

Ask for it with the load case, e.g. *"export the bracket as STEP and check whether it holds 40 N
pulling sideways on the top edge when the base is screwed down, printed in PETG"*. The server has
four tools:

| Tool | What it does |
|---|---|
| `list_materials` | Materials it knows, with typical stiffness and strength of printed parts. |
| `list_faces` | The faces of a part: id, kind, area, centre, bounding box, normal. |
| `analyze_part` | Holds some faces, puts forces on others and computes stress and displacement. |
| `simulate_warping` | Builds the part in shrinking height bands on the bed and reports how hard it pulls on the bed, the tension between layers and how far it is from flat afterwards. |

`analyze_part` takes a STEP file with one solid body, the faces that are held, forces in newtons
on other faces and optionally the part's own weight. A face is picked by its id, by a point on it
or by a side of the part (`{"side": "-z"}`). It reports the largest displacement, the largest
von Mises stress, a safety factor against the material's strength and a second one for tension
across the print layers (set `build_direction` to how the part is printed). The results go next
to the model, in `<name>.fem/`: a picture of the stress on the deformed part, `result.json` and
`result.vtk` for ParaView.

Read the result as a design aid, not as a proof of strength:

- It is a linear static analysis of a solid, uniform part: small displacements, no contact
  between parts, no buckling, no fatigue or creep.
- A printed part is weaker than that model where the infill is sparse and across its layers.
  `stiffness_factor` and `strength_factor` scale the material for sparse infill; the layer check
  uses a typical share of the strength per material.
- The material values in the table are typical ones. For anything that matters, pass the values
  from the data sheet of your filament.
- Stress at sharp inside corners and at the edge of a held face grows with a finer mesh. Compare
  variants with the same mesh size, and round such corners in the design.

It is good at comparing two variants of a part and at showing where the weak spot is.

`simulate_warping` takes an STL or STEP file oriented as it is printed (flat face on the bed, or
`build_direction`), a material and the bed and chamber temperature. The print-ready STL of a detailed
housing is fine; no simplified body is needed, because the part is cut into box-shaped cells. It is
added in height bands (8 by default); each band shrinks while it cools from the temperature where
the plastic stops flowing to the temperature around it, with the part stuck to the bed. Then
everything cools to room temperature and the part is taken off. The result holds:

- `on_the_bed.bed_pull_off_mpa`: the tension between part and bed at the worst spot, which is
  what makes corners lift, and where that spot is.
- `between_layers.max_tension_mpa`: the tension across the layers, which is what splits them.
- `off_the_bed`: how far the underside is from flat, the largest distortion and the shrinkage.
- two pictures in `<name>.warp/`: the distorted part, and the pull on the bed seen from below.

It is an elastic model, checked against the textbook case of a two-layer strip (0.942 mm computed,
0.9375 mm by formula). Warm plastic creeps and gives way, which the model leaves out, so its
stresses are upper bounds far above what a real print sees. Use the numbers to compare, not as
absolute values, and only between runs with the same `cell_mm`, `bands` and temperatures:

- two variants: another orientation, material or chamber temperature, rounded corners, a part
  split in two;
- a new part against one you have printed. Simulate the printed part with the same settings and
  pass its `result.json` as `reference_held` (it neither lifted nor split) or `reference_lifted`
  (its corners came off the bed). The verdict then says whether the new part asks more of your bed
  than is proven. The cell size is matched automatically, if needed by simulating the printed part again;
  results made with another material or other temperatures are refused.

Overhangs rest on rigid supports until the part is taken off (`supports: false` lets them hang).
Lifting corners, brim, draughts and the part fan are not in the model, the part is solid instead of
walls and infill, and the temperature around the part is a simple assumption (bed
temperature at the bed, chamber temperature a few millimetres above). A test print stays the proof.

### Guides

Each MCP server written for this repository ships with a guide: what to ask for, examples, how to
read the results, what to do about errors.

| Server | Guide | In the web console |
|---|---|---|
| `crealityprint`, `bambustudio` | [rootfs/opt/slicer-mcp/GUIDE.md](rootfs/opt/slicer-mcp/GUIDE.md) | `mcp-guides/slicer.md` |
| `fem` | [rootfs/opt/fem-mcp/GUIDE.md](rootfs/opt/fem-mcp/GUIDE.md) | `mcp-guides/fem.md` |
| `review` (with the SolidCraft panel) | [rootfs/opt/review-mcp/GUIDE.md](rootfs/opt/review-mcp/GUIDE.md) | `mcp-guides/review.md` |
| (no server: tools for own calculations) | [rootfs/opt/python-tools/GUIDE.md](rootfs/opt/python-tools/GUIDE.md) | `mcp-guides/python-tools.md` |

The copies in the workspace are there for the servers that are built in and are refreshed on every
start, so do not edit them. The AI can read the guides too (MCP resource `guide://usage`): just ask
*"how do I use the fem server?"*.

### Tools for own calculations

The AI cannot install anything in the container (no root, no `pip`), so a set of tools for
checks that no MCP server covers is always in the image: `unzip`/`zip` (3MF files), `admesh` (STL
check and repair) and the Python libraries trimesh, shapely, NumPy, SciPy, SymPy, pint,
uncertainties, lmfit, meshio and matplotlib. Ask for things like *"how large is the cross-section
at the thinnest spot, and what stress do 40 N cause there?"* or *"plot the deflection over the
load"*.

So that the AI knows what is there, the first start puts an `AGENTS.md` into the workspace that
points to the guides. It is created once and yours to change; delete it to get a fresh one.

### Projects and version history

Git is in the image, and the AI keeps each project under version control: one folder per project in
the workspace, each with its own local repository. How a project is set up, when the AI commits and
what is ignored is written down in a skill, `new-project`
([rootfs/opt/project-skill/SKILL.md](rootfs/opt/project-skill/SKILL.md)), that every start puts
into `.agents/skills/new-project/` of the workspace. In short:

- A new project gets a `.gitignore`, a `.gitattributes`, an `AGENTS.md` with its state, and fixed
  names for its subfolders (`print/`, `reference/`, `preview/`, ...).
- The AI commits after each finished step and sets a tag before a larger change
  (`before-<change>`), for a printed state (`printed-YYYY-MM-DD`) and for an approved one (`v1`).
  Tags take the place of copies of the design file.
- Ignored are SolidCraft's lock files and `.sc.bak` backups, scratch folders, G-code, FEM results,
  archives and local settings, and working states: reviews, preview pictures, measuring sheets and check results.
  Designs, exported parts, scripts and measured values are committed.
- A project without a remote stays local. If a project has one (you cloned it or added a remote),
  the AI notices, asks once whether to push after every commit, only when told or never, and
  keeps to that. It never force-pushes. The container holds no Git credentials unless you put
  them there.

The skill is refreshed on every start, so do not edit it. Your own rules (other folder names,
commit messages in your language, a remote) go into the workspace's `AGENTS.md` (or `CLAUDE.md`); they win.
Projects that exist already are left alone until you ask the AI to put one under Git, or to take the working
states out of its repository (`scripts/untrack_scratch.sh` in the skill; the files stay on disk).

Commits are made as "SolidCraft Workspace" unless you set `GIT_USER_NAME` and `GIT_USER_EMAIL` in
`.env` before the first start, or run `git config --global user.name "..."` in the web console's
terminal. `git diff` shows the changes of a `.sc` file as text (`solidcraft-cli textconv`).

### Share skills, agents and instructions

Teach the AI once, use it everywhere. What you or the AI wrote for this workspace is kept in one
folder, `.agents/`, for all assistants:

| What | File |
|---|---|
| **Skills**: how a task is done, e.g. your rules for snap fits | `skills/<name>/SKILL.md` |
| **Agents**: a role with instructions of its own, e.g. a print checker | `agents/<name>.md` |
| **Instructions**: rules that always apply, or to certain files | `instructions/<name>.md` |

Each AI looks for these in a place and form of its own. The command `ai-sync` takes care of that, at
every start and after every `skills-git` command: it links the skills and writes the agents and
instructions to `.claude/` and `.github/`. So edit the files in `.agents/`, not those. It never
touches files of your own there. After an edit by hand, run `ai-sync` in the terminal.
[rootfs/opt/skills-git/SKILL.md](rootfs/opt/skills-git/SKILL.md) shows how such a file looks.

The folder can be shared through one Git repository, with other people or between your own machines.
Create an empty repository, private or public, and either set `SKILLS_REPO` in `.env` and recreate
the container, or run in the web console's terminal:

```bash
skills-git connect git@github.com:me/my-skills.git       # connect, get what is in it
skills-git push snap-fit enclosure                       # share these two skills
skills-git push agents/print-checker instructions/units  # an agent and an instruction
skills-git push                                          # upload changes of everything shared
skills-git pull                                          # get the changes of the others
skills-git status                                        # shared, changed, or only here
```

To try out a change without touching what the others get, use a branch:

```bash
skills-git branch                    # list the branches
skills-git branch thinner-clips      # create it (edits come along), or change to it
skills-git push                      # upload the changes to this branch
skills-git branch main               # back again
skills-git merge thinner-clips       # take the changes over, then skills-git push
```

The folder always holds the files of the active branch; start a new chat after changing it. The
branch stays active across restarts of the container. What is not shared is the same on every
branch. Instead of `merge` you can open a pull request at the Git host. Delete a branch there as
well.

Or ask the AI, e.g. *"share the skill snap-fit"*. Good to know:

- **Only what you name is uploaded.** The rest stays local. Look through it first, scripts included:
  what was pushed once stays in the history.
- **With `SKILLS_REPO`, the content of the repository is fetched on every start.** The AI follows
  these instructions and runs their scripts. Connect only to a repository you trust.
- **Private repositories, and every push, need access.** For an SSH address, `skills-git key`
  creates a key and shows its public half; register it at the Git host as a deploy key of that one
  repository, with write access if you want to push. The key lies in `solidcraft-config/.ssh`, and
  the AI can use it. The host's own key is accepted on first contact.
- **Nothing local is overwritten.** If the same file was changed here and in the repository in the
  same place, the command stops and says so.
- `skills-git disconnect` ends the connection; the files stay. Empty `SKILLS_REPO` as well.

**A repository from an earlier version** has its skills at the top level. It keeps working for
skills. `skills-git migrate`, then `skills-git push`, moves them into `skills/` in one commit and
makes room for agents and instructions. Everyone who uses the repository needs this version of the
container then. Earlier versions kept the skills in `.claude/skills`; the first start moves them,
with a copy in `solidcraft-config/backup/`.

What comes with the image (the skills `new-project` and `share-skills`, the agent `solidcraft`) is
left out.

## Configuration

Copy `.env.example` to `.env` to change any of these. All are optional.

| Variable | Default | Meaning |
|---|---|---|
| `BIND_ADDRESS` | `127.0.0.1` | Address the web console is published on. `0.0.0.0` exposes it to the network and then requires `PASSWORD`; read [Security](#security) first. |
| `PASSWORD` | *(empty)* | Password for the console, which the desktop is part of. Required unless `BIND_ADDRESS` is loopback. |
| `ALLOW_NO_PASSWORD` | `false` | Skip the password requirement, e.g. behind an authenticating reverse proxy. |
| `CONSOLE_PORT` | `8080` | Host port of the web console. |
| `GPU_DEVICE` | *(empty)* | Render node of a host GPU (AMD or Intel, Linux host), e.g. `/dev/dri/renderD128`. Empty = software rendering; see [Rendering](#rendering). No rebuild needed. |
| `PUID` / `PGID` | `1000` | User and group the apps run as inside the container. |
| `TZ` | `Etc/UTC` | Timezone. |
| `GIT_USER_NAME` / `GIT_USER_EMAIL` | `SolidCraft Workspace` / `workspace@localhost` | Author of the commits in the projects' repositories. Applied only while Git in the container has no name set. |
| `SKILLS_REPO` | *(empty)* | Git repository the workspace's skills, agents and instructions are shared through; see [Share skills, agents and instructions](#share-skills-agents-and-instructions). |
| `OLLAMA_URL` | *(empty)* | Ollama server whose models the VS Code chat offers, as seen from inside the container; see [doc/ai-assistants.md](doc/ai-assistants.md#ollama). No rebuild needed. |
| `SOLIDCRAFT_VERSION` | `0.62.0` | SolidCraft release installed at build time (`latest` = newest; newer releases are untested here). The package is checked against the release's `SHA256SUMS.txt`. Rebuild after changing it. |
| `INSTALL_CREALITY_PRINT` | `false` | Build Creality Print and its MCP server into the image (about 0.5 GB). Rebuild after changing it. |
| `INSTALL_FEM` | `false` | Build the stress check and warping simulation (Gmsh, NumPy, SciPy) and its MCP server into the image (about 0.3 GB). Rebuild after changing it. |
| `INSTALL_BAMBU_STUDIO` | `false` | Build Bambu Studio and its MCP server into the image (about 0.5 GB). Rebuild after changing it. |

### Your data

Everything persistent lives in `solidcraft-config/` next to the compose file, bind-mounted to
`/config`: the logins of the AI assistants, app settings, code-server data and your designs
(`solidcraft-config/workspace/`). It survives `compose down` and rebuilds, and it is excluded from
git and from the image build. Back it up like any other project folder.

With rootless Podman the files in it belong to a sub-UID of your user, not to you. So that you can
still put files into `solidcraft-config/workspace/` and change those in it, the container gives you
write access to that folder on every start (an ACL; the rest of `solidcraft-config/`, with the
logins, stays read-only or closed for you). Two things to know:

- Copy files into it (`cp`), do not move them (`mv`): a moved file keeps its old permissions and
  SELinux label, and the container may not be able to read it until the next start.
- A program that sets the permissions of a new file itself (`cp` does) can leave it read-only for
  the other side. The next start of the container corrects that.

To use Git on the host in a project there, tell it once that the folder is yours despite the
foreign owner: `git config --global --add safe.directory '*'` (or the project's path).

For anything outside the workspace use `podman unshare`, e.g.
`podman unshare ls solidcraft-config/.config`.

The volume is mounted with `:Z`, which SELinux hosts (Fedora, RHEL) need. If your container
runtime rejects the option, remove it in `compose.yml`.

### Rendering

By default no GPU is passed through, so SolidCraft renders with Mesa's software Vulkan driver
(lavapipe). That works everywhere, but large assemblies are slow.

On a Linux host with an AMD or Intel GPU you can switch to the GPU; its drivers are already in the
image:

1. Find the GPU's render node: `ls -l /dev/dri/by-path` lists them by PCI address (`lspci` shows
   which card has which address). With a single GPU it is usually `/dev/dri/renderD128`.
2. Set it in `.env`: `GPU_DEVICE=/dev/dri/renderD128`
3. Save your work in SolidCraft and recreate the container: `docker compose up -d`. No rebuild is
   needed.
4. Check it:
   `docker exec -u abc -e HOME=/config solidcraft-mcp-console solidcraft-cli gpu`. Under `chosen`
   it names your card and `"tier": "hardware"`; `llvmpipe` means software rendering.

The desktop and the video stream to your browser then use the GPU as well. While no browser shows
the SolidCraft tab, the desktop draws only rarely, so the AI's screenshots of the window take a
second or two.

To go back, empty `GPU_DEVICE` and run `docker compose up -d` again.

Where it does not help:

- **NVIDIA with NVIDIA's own driver.** That needs the NVIDIA Container Toolkit on the host and is
  not set up here. Leave `GPU_DEVICE` empty, or point it at a second AMD or Intel GPU.
- **Windows / WSL 2.** WSL offers the GPU through DirectX (`/dev/dxg`), which the Linux drivers in
  the image cannot use, even if a `/dev/dri` exists there. Leave `GPU_DEVICE` empty; rendering
  stays in software.

## Security

Whoever reaches the web console controls the desktop and the AI assistants logged in to your
accounts, so the defaults are conservative:

- **Loopback only.** The port is published on `127.0.0.1` unless you set `BIND_ADDRESS`.
- **One door.** Only the web console is published. The desktop's web server listens on loopback
  inside the container and is reached through the console's proxy, behind the console's login; it
  has no port and no login of its own. A `compose.yml` from an older version that still publishes
  port 3001 gets no answer there.
- **Password required on the network.** With any other `BIND_ADDRESS` the container refuses to
  start until `PASSWORD` is set in `.env`. If a reverse proxy in front already handles
  authentication, set `ALLOW_NO_PASSWORD=true` instead.
- **No root inside the container.** The base image gives user `abc` password-less `sudo`;
  `DISABLE_SUDO=true` turns that off and `no-new-privileges` stops `sudo`, `su` and other setuid
  programs from raising privileges, so neither the console nor the AI can become root.
- **Reduced capabilities.** `NET_RAW`, `MKNOD`, `AUDIT_WRITE`, `SYS_CHROOT` and `SETFCAP` are
  dropped, the default seccomp profile stays on and the process count is capped (`pids_limit`).
- **No GPU by default.** `GPU_DEVICE` gives the container, and so the AI, access to the host's
  GPU driver in the kernel. Only the one render node is passed through, not the display outputs
  (`/dev/dri/card*`).
- **Pinned, verified downloads.** SolidCraft (pinned to `0.62.0`, checked against the release's
  `SHA256SUMS.txt`) and code-server (pinned, checked against the release asset's SHA-256) are
  installed from `.deb` files; no install script is piped into a shell. Creality Print and
  Bambu Studio are each one pinned AppImage, and Ollama's extension a pinned package from its GitHub
  release, all checked against the release asset's SHA-256. Node.js comes from the signed apt
  repository already configured in the base image.

The password travels in plain HTTP. Off your own machine, keep the container on a
trusted network or behind a reverse proxy with TLS, and do not expose it to the internet directly.

SolidCraft's control channel listens on `127.0.0.1` inside the container only and requires a
per-launch token. The MCP server may only touch files in `/config/workspace`, plus the folders of
designs it opens or saves and SolidCraft's recovery folder; change the `--allow-path` argument in
`rootfs/custom-cont-init.d/10-solidcraft-mcp.sh` to widen that.

The panel's parts open no network connection either: the extension, the `review` server, the
pass-through in front of the CAD servers (`tap.py`) and a hook for Claude Code
(`/etc/claude-code/managed-settings.json`, system-wide, so none of your own settings files is
changed) exchange files in `/config/.local/state/solidcraft-panel`. The pass-through records the
calls of the CAD servers only, with pictures left out. `review` reads pictures from
`/config/workspace` only.

The slicer MCP server is three Python files using only the standard library. It reads models
from and writes its output to `/config/workspace` only (its own `--allow-path`), opens no network
connection and runs the slicer as the same unprivileged user. The stress-check server is three
Python files with the same restriction to `/config/workspace`; Gmsh, NumPy and SciPy come from
Debian's signed repository.

If the desktop misbehaves with some app, the Selkies base image suggests
`seccomp=unconfined`; a commented line for it is in `compose.yml`.

## How it works

```
solidcraft-mcp-console/
├── Dockerfile                    # Selkies base + SolidCraft .deb + Node.js + code-server .deb + Claude Code CLI + optional slicers
├── compose.yml                   # ports, volume, environment
├── .env.example                  # optional settings
├── doc/                          # guides: the SolidCraft panel (with screenshots), the AI assistants
└── rootfs/
    ├── opt/slicer-mcp/                          # MCP server around the slicers' console mode
    │   ├── server.py                            #   tools, presets, running the slicer
    │   ├── mesh.py                              #   STL / 3MF reading, turning, cutting
    │   ├── gcode.py                             #   G-code analysis and pictures
    │   └── GUIDE.md                             #   how to use it
    ├── opt/fem-mcp/                             # MCP server for the stress check and the warping simulation
    │   ├── server.py                            #   tools, materials, report
    │   ├── fem.py                               #   meshing (Gmsh), solver (NumPy/SciPy), picture
    │   ├── warp.py                              #   warping: the print built up in shrinking bands
    │   └── GUIDE.md                             #   how to use it
    ├── opt/python-tools/                        # no server: the tools for own calculations
    │   ├── GUIDE.md                             #   what is installed, examples
    │   └── AGENTS.md                            #   copied to the workspace once, points the AI to the guides
    ├── opt/review-mcp/                          # steps and review: the AI works and asks, the user answers in the panel
    │   ├── server.py                            #   MCP server: request_review, pending_feedback
    │   ├── tap.py, steps.py                     #   pass-through in front of the CAD servers: records the steps for any AI
    │   ├── cli.py                               #   in front of solidcraft-cli: records designs saved from the terminal
    │   ├── hook.py                              #   Claude Code hook: announces waiting feedback
    │   ├── managed-settings.json                #   registers the hook, copied to /etc/claude-code
    │   └── GUIDE.md                             #   how to use panel and server
    ├── opt/solidcraft-panel/                    # code-server extension: desktop tab, steps, review, marking pictures, playing motions
    │   ├── extension/                           #   plain JavaScript, no build step, no dependencies
    │   └── build_vsix.py                        #   packs it at image build
    ├── opt/project-skill/                       # skill "new-project": project layout, Git, ignore rules
    │   ├── SKILL.md                             #   the rules
    │   ├── template/                            #   .gitignore, .gitattributes and AGENTS.md of a new project
    │   ├── scripts/new_project.sh               #   creates the folder and the repository
    │   └── scripts/untrack_scratch.sh           #   takes working states out of an older project's repository
    ├── opt/ai-sync/                             # skills, agents and instructions for every AI
    │   ├── ai-sync                              #   the command: from .agents to the folders each AI reads
    │   └── agents/solidcraft.md                 #   agent with the CAD tools only, for small models
    ├── opt/skills-git/                          # sharing them through a Git repository
    │   ├── skills-git                           #   the command
    │   └── SKILL.md                             #   skill "share-skills", explains it to the AI
    ├── defaults/                              # autostart SolidCraft, right-click menu
    ├── custom-cont-init.d/10-solidcraft-mcp.sh  # on every start: password check, writes .mcp.json, installs the extensions and the panel, puts the guides, skills and agents into the workspace, Git defaults
    └── custom-services.d/code-server            # runs code-server as a supervised service
```

On start, SolidCraft launches in the Selkies desktop. The image sets `SOLIDCRAFT_CONTROL_PORT=27878`,
which makes the app open its control channel (off by default since SolidCraft 0.62) and write the
port and a token under `/config/.local/share/solidcraft/control`. The AI starts
`solidcraft-cli mcp` from the workspace's `.mcp.json`; the CLI reads those files and bridges to the
running app. If the app is closed, the CLI works on a session of its own without a window.

The slicer servers do not need the slicer's window. Both run the same file,
`/opt/slicer-mcp/server.py`, with `--slicer crealityprint` or `--slicer bambustudio`. For each
`slice_model` call it writes the chosen presets with their inherited values resolved to a
temporary folder, prepares the models there (3MF objects unpacked, parts turned, moved or cut),
runs the slicer's console mode on them (`--slice 0`) and then reads the result, the statistics
and the plate check from the G-code.

## Troubleshooting

- **Is the app up?** `docker exec solidcraft-mcp-console cat /config/.local/share/solidcraft/control/current.port`
  prints the control port (27878) once SolidCraft is running.
- **The AI's changes do not show up in the SolidCraft window.** The MCP server then runs without
  the app. Check the line above; if the file is missing, the app is closed or was started without
  `SOLIDCRAFT_CONTROL_PORT`. Start it again from the desktop's right-click menu.
- **The SolidCraft tab is empty or asks for a login.** Reload the web console. The tab loads
  `/proxy/3000/` of the console; if you put a reverse proxy in front, it has to pass WebSockets and
  that path through.
- **The panel shows no steps.** The steps are written down by `tap.py`, which the workspace's
  `.mcp.json` puts in front of the CAD servers. Start a new chat after updating the container, so
  that the servers are started anew.
- **Port 3001 no longer answers.** The desktop is a tab of the web console now (port 8080).
  Remove `DESKTOP_PORT` from your `.env` and the port line from an older `compose.yml`.
- **The container does not start after setting `GPU_DEVICE`.** The device does not exist on the host;
  check the path with `ls -l /dev/dri`. The numbers can change when a GPU is added or removed.
- **SolidCraft still renders in software with `GPU_DEVICE` set.** The app's user has no access to the
  render node; the container log then shows a warning about it. With rootless Podman the host's
  `render` group does not carry over, so the node has to be readable and writable for everyone
  (`crw-rw-rw-`, the default on Fedora). On an SELinux host also check that
  `getsebool container_use_dri_devices` says `on`.
- **`skills-git` reports a timeout on port 22 of github.com.** The network blocks SSH. GitHub also
  answers on port 443: put `Host github.com`, `HostName ssh.github.com`, `Port 443` and
  `HostKeyAlias github.com` (one per line) into `/config/.ssh/config` in the container.
- **The AI does not see the MCP server.** For Claude Code, run `claude mcp list` in `/config/workspace`. "Pending
  approval" means you still have to approve it there. In the VS Code
  chat, *MCP: List Servers* in the command palette shows the servers and starts them.
- **The PDF viewer is listed as "disabled ... defined to run only in code-server for the
  Desktop".** The start script adds `"remote.extensionKind": {"tomoki1207.pdf": ["workspace"]}` to
  the console's user settings, which makes it run. If your settings file has comments in it, the
  script leaves it alone: add that line yourself (*Preferences: Open User Settings (JSON)*) and
  reload the page.
- **An extension is missing (Claude Code, CAD Viewer, GCode Viewer, PDF viewer).** They are installed on first
  start and need network access; the container log (`docker logs solidcraft-mcp-console`) says so
  if one failed. It is retried on every start.
- **On Windows: the web console does not come up, the desktop stays empty, the log shows
  `$'\r': command not found`.** The image was built from files with Windows line endings (CRLF).
  The build removes them now: update your checkout (`git pull`) and rebuild with
  `docker compose up -d --build`. New clones get Unix line endings through `.gitattributes`. To
  convert an existing checkout as well, run `git rm --cached -r . && git reset --hard`; this
  discards local changes, your `.env` and `solidcraft-config/` are not touched.
- **The stress check says the system is singular or the result is huge.** The held faces do not
  stop the part from moving. Hold a whole face, not an edge, and check the ids with `list_faces`.
- **Slicing fails with an unknown setting.** Override names are the slicer's setting names
  (`layer_height`, `wall_loops`, `sparse_infill_density`, ...). `get_preset` with `all` lists them.
- **Update a slicer.** Change its tag, file name and SHA-256 (`CREALITY_PRINT_*` or
  `BAMBU_STUDIO_*`) at the top of the `Dockerfile` (the comment there shows how to look them up) and rebuild.
- **Update SolidCraft or Claude Code.** Rebuild without the cache:
  `docker compose build --no-cache && docker compose up -d`.

## License

The files in this repository are released under the [MIT License](LICENSE). SolidCraft,
Creality Print, Bambu Studio, Gmsh, NumPy, SciPy, the LinuxServer.io base image, code-server, Claude Code, GitHub Copilot Chat and the extensions are separate projects under
their own licenses and terms; building the image downloads them from their publishers.
