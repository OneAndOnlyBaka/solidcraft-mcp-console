# Guide: the SolidCraft panel and the `review` server

The web console has a **SolidCraft** entry in the activity bar (the speech bubble with a cube, on the left). It puts
the CAD app, what the AI does in it and your judgement of the result into one place. It works with every AI of
the web console: Claude Code, GitHub Copilot, models from Ollama.

- **SolidCraft desktop** as a tab next to your files. Open it with *Open SolidCraft* in the panel
  or the command *SolidCraft: Open Desktop*. Its window shows the design chosen in the panel and loads it
  again when its file changes, whoever wrote it.
- **Steps**: every command the AI runs in SolidCraft, every slicer run and every stress check,
  as it happens. Green dot = worked, red = failed. Click a step to see what was sent and what
  came back.
- **Review**: when the AI has finished a piece of work it asks for your review. You rate the
  steps, mark places on pictures of the design and accept the work or send it back.

The `review` MCP server is the other end of the panel: the AI calls it to ask for the review and
receives what you send.

## Reviewing when the AI asks

Its summary appears at the top of the panel, with the pictures the AI took.

1. **Mark the pictures.** Click a picture. Draw a circle around a spot, point at it with an arrow,
   or set a numbered label and type what is wrong ("2 mm higher", "this edge is too sharp"). There are
   eight colours; red is the default. Use the others to tell things apart, e.g. green for "keep
   this": the AI gets the colour of each mark by name. *Done* keeps the marks, and you can open the picture again to change them.
2. **Rate the steps** with 👍 or 👎. A rejected step gets a line for the reason. You do not have
   to rate every step.
3. Write a **comment** if something concerns the whole result.
4. If there are **motions**, press *Play*. See "Motions" below.
5. Choose **Accept** or **Rework** and press *Send to the AI*.

The AI receives the verdict, the rejected steps with your reasons, the labels as text and the
marked pictures, and continues: on *Rework* it fixes what you marked and asks again.

The AI waits 15 minutes for the review. If you answer later, or stopped it while it waited, the
review is not lost: it is handed over as described below.

## Motions

For parts that move, the AI can add motions to a review. *Play* opens the player in a tab:

- Play and stop (space), go frame by frame (arrow keys), slow down to 0.25×, loop.
- Red on the bar under the time line: parts collide there. Click it, or the line with the names, to go to the spot.
- *Mark this frame* opens the frame for drawing, like any picture. The AI is told the frame and the step.
- *Show in SolidCraft* opens the design in the app, to turn it and look closer.
- *Move in SolidCraft* makes the mechanism in the app follow the time line. The design is not
  changed; when you switch it off, the app loads the file again. It needs a motion study in the design, and
  no unsaved changes in the window.

Rate each motion with 👍 or 👎 in the panel, and write the reason for a 👎.

## Giving feedback on your own

You do not have to wait for the AI to ask.

1. Turn the model in the SolidCraft tab so that the spot is visible.
2. Press *Capture view* in the panel. The picture opens for marking.
3. Mark it, press *Done*, add a comment, press *Send feedback*.

The panel shows "feedback waiting" until the AI has it. Write it a message in the chat, even a
short "see my feedback". Claude Code is told with every message that feedback is waiting; the other
AIs with the result of their next command in SolidCraft, the slicer or the stress check.

## Several projects at once

Several chats can work on different projects side by side. The panel keeps them apart: as soon
as there is more than one, a **Project** list appears at the top. Steps, pictures, comment and
"reviewed earlier" are those of the project chosen there.

- A project that waits for your review is marked "review wanted" in the list, and the number on
  its symbol counts the open reviews. Several can be open at the same time; answer them in any order.
- Every project with a saved design is in the list. Choosing one also opens its design in the SolidCraft window.
- **Design** says which design that is: the main file named in the project's `AGENTS.md` or `CLAUDE.md`
  (``Main file: `Box.sc` ``), else the newest `.sc` in the project's folder. Choose another one there, e.g. a
  gauge in `hardware/`; the panel remembers it for the project. Files in `tmp/` and copies from before a change
  (`_before_`, `_vor_`) are not offered.
- *Also changed* names other designs of the project that were saved since you last looked at them. Click one to
  see it; the window does not switch by itself.
- During a review the window shows the design it is about: the one the AI names, else the main file. Afterwards it
  goes back to the one you had chosen.
- *Show* brings that design back to the front of the window at any time. After a restart of SolidCraft the panel
  opens it by itself.
- With *Follow the work* the panel and the window go to the project the AI is working on. Choosing a
  project by hand switches it off: then a review for another project only shows a message, and *Show* in it
  goes there. Following never moves you away from a review the AI waits for or from feedback you are
  writing. If the AI asks for a review in the same project meanwhile, *Show it* opens it;
  what you wrote is kept and comes back afterwards.
- *Capture view* files the picture under the project of the design it shows and switches there.
- *Clear Step List* clears the project shown.

A project is the nearest folder with a Git repository of its own, at any depth
(`customers/acme/bracket`). Without a repository it is the nearest folder with an `AGENTS.md` or
`CLAUDE.md`, and without that the first folder in the workspace. A design that is not saved yet belongs to no
project: its steps join the project the same session saves or opens next.

A design whose file changes is loaded again in its tab, without coming to the front. If another design is in
front, that happens as soon as you go to its tab. The view goes back to the default when a design is loaded again.

If the web console is open in several browser windows, the one used last leads the SolidCraft window.

There is only one SolidCraft app, and one design in it is the active one. See "For the AI" for how
sessions keep out of each other's designs.

## Where reviews are kept

Each review is saved as a Markdown file with its pictures in the `reviews/` folder of its project,
whichever folder the web console has open, or in `reviews/` of the workspace if it belongs to no
project. They are a record for the work in progress and are not kept under Git: the project's `.gitignore`
leaves `reviews/` out, as it does preview pictures, measuring sheets and check results (skill
`new-project`). What was decided in a review goes into the project's `AGENTS.md`.

## For the AI

- Call `request_review` when a piece of work on a design is done and checked, before reporting it
  as finished. Not after every command.
- Give `design` if the review is about another design than the project's main file, e.g. a gauge: it is
  then opened in the user's window. Keep the line ``Main file: `Name.sc` `` in the project's `AGENTS.md`
  correct; the window follows it.
- Write what the user decided in a review into the project's `AGENTS.md`. Do not commit `reviews/`,
  preview pictures, measuring sheets or check results.
- Take the pictures first with SolidCraft's `screenshot` tool and its `path`, into the project's
  preview folder: the views that show what changed, each with a `title` naming the view. Up to 6.
- **If parts move, give `motions` as well** (up to 4): a still picture does not show whether a mechanism
  works. Build the moving parts as components with joints, then:
  1. `motion.study` with a key per driven joint, e.g. `{"name": "Open", "steps": 40, "keys": [{"joint":
     "Hinge", "points": [[0, 0], [40, 110]]}]}`. Save the design.
  2. `motion.interference` with that `study`. Fix collisions that are not meant, or say why they are.
  3. `motion.export_animation` with `study` and `path`, a `.gif` in the project's preview folder (the folder must
     exist). Choose a `camera` that shows the contact, and 30 to 100 `samples`.
  4. `request_review` with `"motions": [{"path": ".../open.gif", "title": "Lid opens, 0 to 110°", "design":
     ".../Box.sc", "study": "Open", "collisions": <the whole reply of motion.interference>}]`.

  With `design` and `study` the user can move the mechanism in the app. If the design comes from a script and
  has no joints, give a GIF with one frame per position, without `study`. At most 300 frames.
- Designs saved in the terminal with `solidcraft-cli run ... --save` or `exec ... --save` appear as steps too.
  The SolidCraft window loads a changed file however it was written, also by `cp`. Save intermediate files
  under `tmp/`: they are not shown.
- Give `project`, the folder of the project, with `request_review` and `pending_feedback`. It can be
  left out only if you were started in the project's repository.
- Write `summary` in the user's language: what was done, what to look at, what is still open.
- A mark's `color` is the user's own code; if its meaning matters and is not clear, ask.
- The reply holds `verdict` (`accept` or `rework`), `steps_rejected`, `motions_rejected`, `comment`, the `pictures`
  with their `marks` and, after the text, the marked pictures themselves. A mark's `x` and `y`
  are fractions of the picture's width and height from the top left; look at the picture to see
  which face or edge is meant, and ask if it is not clear.
  A marked frame of a motion also has `motion`: its title, the `frame` and the `step` of the study.
- On `rework`: fix what was rejected or marked, then call `request_review` again with new
  pictures of the changed places.
- A reply with `status: "pending"` means the user has not answered within the waiting time. Say
  that the work waits for their review in the SolidCraft panel, and stop.
- `pending_feedback` returns feedback the user gave on their own, and reviews that came late.
  You are told when something is waiting, and for which project: with the user's message or in a
  note at the end of a CAD tool's result. Fetch it as well when the user mentions their feedback. Each item is returned once, so
  fetch only that of the project you are working on: `other_projects` counts the rest, which may
  belong to another session.
- Another session may be using the same SolidCraft app for another project, and may change which
  design is active at any time. Therefore:
  - Open your design in a tab of its own (`doc.open` or `file.new` with `new_tab: true`) and save it
    into the project folder before you build on it.
  - Run commands with `call_command` or `batch`, and pass `document` with the path of your design
    every time. Do the same with `inspect_design`, `measure`, `body_topology` and `screenshot`.
  - Do not use `execute` to change a design. It takes no `document` and acts on whichever design
    is active.
  - Do not close or save designs of other projects.

## Errors

| Message | What to do |
|---|---|
| `image is outside the allowed folders` | Save the picture inside the workspace |
| `project is not a folder in ...` | Pass the path of an existing folder in the workspace |
| `image not found` | Take it first: `screenshot` with `path` |
| `motion is outside the allowed folders`, `motion not found` | Write the animation into the project folder first |
| `a motion has 2 to 300 frames` | Export it again with fewer `samples` |
| *... has unsaved changes in SolidCraft* | The file was changed in the workspace and in the window. Nothing is lost until you press *Load the file*; to keep the window's version, save it there under another name |
| `design is the absolute path of a saved .sc in the workspace` | Save the design first and pass its full path |
| The window shows another design than the panel | Press *Show* next to **Design** |
| `image must be a PNG or JPEG` | Pass a picture, not a model file |
| *Could not capture the view* | SolidCraft is not running or has no design open: start it from the desktop's right-click menu and open the design |
| The panel stays empty while the AI works | The steps are written down by `tap.py`, which `.mcp.json` puts in front of the CAD servers. Start a new chat after the container was updated; in the VS Code chat, restart the servers with *MCP: List Servers* |
| The SolidCraft tab stays black | Close the tab and open it again; if the app itself is closed, start it from the desktop's right-click menu |

## Limits

- Marks are positions in a picture, not on the model. The AI reads the place from the picture.
- The review covers the steps since your last review; older steps are listed below as reviewed.
- A new `request_review` replaces an unanswered one of the same project that no session waits for
  any more. Requests of other projects are not touched.
- The panel can only show which project a step belongs to, not prevent two sessions from working in
  the same design. Do not let two sessions work on one project at the same time.
- `REVIEW_TIMEOUT` (seconds, in the server's environment) changes how long the AI waits.
