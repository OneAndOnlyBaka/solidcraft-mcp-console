---
name: new-project
description: How a CAD project in this workspace is set up, kept under Git and what Git ignores. Use it before creating a new project or design folder, before committing, tagging or saving a state of a design, before a larger change to a design, when a project has a remote repository or the user wants to push, when an older state has to be brought back, and when deciding whether a file belongs in the repository.
---

# Projects in this workspace

This skill comes with the container image and is refreshed on every start, so do not edit it.
Rules in the workspace's `AGENTS.md` (or `CLAUDE.md`) are the user's own and win over this skill (other folder
names, another language for commit messages, when to push).

## Set up a project

One folder per project, directly in the workspace, with a Git repository of its own. The workspace
itself is not a repository.

```bash
sh /config/workspace/.agents/skills/new-project/scripts/new_project.sh tablet-stand TabletStand
```

The script creates the folder with `.gitignore`, `.gitattributes`, an `AGENTS.md` and a
`CLAUDE.md` that only includes it (for Claude Code), and makes the first commit on `main`. It stops
if the folder exists.

- Folder name: lower case with hyphens (`tablet-stand`).
- Main design: `PascalCase.sc` in the project folder, one per assembly. Create and save it in
  SolidCraft after the script has run. The line ``Main file: `Name.sc` `` in the project's `AGENTS.md` tells the
  SolidCraft panel which design to show the user: keep it correct.
- `<project>/AGENTS.md` holds the state of the project: main file, parts, the parameters that
  matter, what the user decided, what is open. Update it with the design and commit both together.
  Add one line with the project's name and purpose to the workspace's `AGENTS.md`, nothing more.
  An older project has only a `CLAUDE.md`: read and update that one instead.

Several projects can be in work at once, each in a chat of its own. They share one
SolidCraft app, so pass `document` with the path of your design in every `call_command` and `batch`
instead of using `execute` (see `mcp-guides/review.md`, "For the AI").

Subfolders have fixed names. Create one when its first file arrives, not before:

| Folder | Holds |
|---|---|
| `tools/` | Scripts and batch files that build or export the design |
| `hardware/` | Bought parts: models, data sheets, `SOURCES.md` listing where each comes from |
| `reference/` | Models and pictures from others. Each file gets `<name>.source.md` next to it: URL, date, licence, what it is |
| `measurements/` | Measuring sheets, and the values the user measured (`.txt`, `.csv`). Git keeps the values only |
| `print/` | Parts as exported for printing (STL, 3MF, STEP), in print orientation |
| `slicer/` | Slicer profiles and plate projects |
| `preview/` | Pictures and animations (`.gif`) of the design. Working state |
| `checks/` | Reports of slicer, stress and collision checks. Working state |
| `analysis/` | Calculations and their charts. Git keeps the scripts only |
| `manual/` | Assembly instructions, with the pictures they need |
| `reviews/` | Written by the SolidCraft panel. Working state |
| `tmp/` | Scratch. Ignored by Git; nothing that is needed later lives here |

Do not add variants of these (`print_new/`, `preview2/`): replace the files. Git keeps the old ones of
everything but working states.

**Working states** are not kept under Git: they are made again when needed. Write what follows from them
into the project's `AGENTS.md`: what the user decided in a review, the result of a check with its key figures.
A picture that is needed for good, e.g. for the instructions, goes to `manual/`.

A mechanism is built from components with joints and gets a motion study for each movement, so that it can
be checked for collisions and the user can review it in motion (`mcp-guides/review.md`, "For the AI").

## Keep it under Git

Commit after every finished and checked step: a feature that rebuilds without errors, a change the
user accepted, an export that passed its check. Not in the middle of a change.

Before a commit:

1. Save the design in SolidCraft. Git sees only what is on disk.
2. Make sure no temporary features, helper bodies or changed visibility from a check or a picture
   are left in the saved design.
3. Read `git status`. Add the files you mean by name or folder; look at any file you do not know
   before adding it.

One commit holds what belongs together: the `.sc`, the files exported from it and the project's
`AGENTS.md`. Write the message in the language the user works in: a summary line of at most 72
characters, then what changed and why, with the parameters and their new values.

A tag marks a state worth returning to. It replaces copies of the design: do not create
`<Name>_before_<change>.sc` files.

| Tag | When |
|---|---|
| `before-<change>` | Before a larger change: commit first, then tag, then start |
| `printed-YYYY-MM-DD` | The state the user printed |
| `v1`, `v2`, ... | A state the user approved |

```bash
git commit -m "..." && git tag before-split-lid
```

While the user chooses between variants, keep them as files next to the main design
(`<Name>_variant_a.sc`) and commit them. After the choice, delete the ones not taken; they stay in
the history.

`git diff` and `git log -p` show the changes of a `.sc` as text (the design without its caches): use that to
see which parameters and features a commit changed.

## Remote repositories

Before the first commit in a session, check whether the project has a remote:

```bash
git remote -v && git status -sb
```

- **No remote:** the project is local. Do not add one and do not push; if the user asks for a
  remote, add the URL they give you.
- **A remote exists** (the project was cloned, or the user added one): the user may want the
  commits there. Look in `<project>/AGENTS.md` for what they decided. If nothing is written down,
  ask once: push after every commit, push only when told, or never. Write the answer into
  `<project>/AGENTS.md` under "Decisions" and follow it from then on.

When pushing:

- Before the first push of a project, say what goes out: a design can hold private measurements
  and models from others whose licence does not allow passing them on, and files that were
  committed once stay in the history.
- `git fetch` first. If the remote has commits you do not have, stop and tell the user: a `.sc`
  cannot be merged, so the user decides which side wins. Never push with `--force`.
- Push the branch and the tags that belong to it: `git push --follow-tags` covers annotated tags,
  a plain tag needs `git push origin <tag>`.
- If the push is refused (no login, no access), report the message. Do not look for credentials
  and do not change the remote's URL to get around it.
- After a push, say what was pushed and where.

## Bring back an older state

Write the old design to a new file. Do not overwrite the main design.

```bash
mkdir -p tmp && git show before-split-lid:Lid.sc > tmp/Lid_before-split-lid.sc
```

Open that file in SolidCraft to look at it or to export from it. If the user wants to go back to
it for good, copy the old file over the main design and commit. The SolidCraft panel loads it again in the
user's window, unless there are unsaved changes: then the user is asked. Before you go on in the app yourself,
make sure it has the new state (`file.revert_saved` while the design is active).

## Ask first

- `git reset --hard`, `git clean`, `git checkout` or `git restore` over work that is not
  committed, anything that rewrites history, deleting a tag or a repository.
- Adding a remote, and pushing where the user has not said they want it (see "Remote
  repositories").
- Committing a file larger than 50 MB.
- Putting an existing project without `.git` under Git. Offer it when work on such a project
  starts. If the user agrees: copy `template/gitignore` and `template/gitattributes` into it as
  `.gitignore` and `.gitattributes`, run `git init -b main`, check `git status` for large or
  private files, and commit the state as it is. Rename and delete nothing; older copies of the
  design stay on disk, ignored.

## What Git ignores

The `.gitignore` of a new project leaves out:

- `.~*.lock` and `*.sc.bak`: SolidCraft's lock files and automatic backups
- `*_before_*.sc`, `*_vor_*.sc`: manual copies of a design from before tags were used
- `tmp/`, `tmp_*/`: scratch
- `*.vtk`, `*.gcode`: results of the stress check and the slicer, computed again when needed
- `*.zip`, `*.tar.gz`: bundles and backups
- working states: `reviews/`, `preview/`, `checks/`, and of `measurements/` and `analysis/` all but measured values
  (`.txt`, `.csv`) and scripts; the same for the German names `vorschau*/`, `pruefung/`, `messblaetter/`,
  `analyse/`, and for `fem_check/`. Scripts (`.py`, `.sh`) in these folders stay under Git
- `__pycache__/`, `*.pyc`, `venv/`
- `.env`, `.claude/settings.local.json`, editor and system files, `*.log`

Everything else in the folders above is committed, exported parts included: a printed part must be
traceable to the file it was printed from. If a result that is ignored has to be kept (the G-code of a
print that went well), add it with `git add -f`.

A project from before this rule still has working states under Git. This takes them out in one commit; the
files stay on disk and the history stays as it is. Look at the dry run first, and ask the user:

```bash
S=/config/workspace/.agents/skills/new-project/scripts/untrack_scratch.sh
sh $S --dry-run /config/workspace/tablet-stand
sh $S /config/workspace/tablet-stand
```
