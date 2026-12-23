# AI assistants: Claude Code, GitHub Copilot, Ollama

The web console works with three kinds of AI. All of them get the same things: the MCP servers
(SolidCraft, slicer, stress check, review), the [SolidCraft panel](review-panel.md), and the skills,
agents and instructions of the workspace.

- [Which one](#which-one)
- [Claude Code](#claude-code)
- [GitHub Copilot](#github-copilot)
- [Ollama](#ollama)
- [Skills, agents and instructions](#skills-agents-and-instructions)
- [Settings the container makes](#settings-the-container-makes)
- [Problems](#problems)

## Which one

| | Claude Code | GitHub Copilot | Ollama |
|---|---|---|---|
| Account | Claude | GitHub, with Copilot | none |
| Where the model runs | Anthropic | GitHub | your own server |
| Open it | the spark in the activity bar, or `claude` in the terminal | Ctrl+Alt+I | Ctrl+Alt+I |
| Steps in the panel, review in the chat | yes | yes | yes |
| Told that your feedback waits | with your next message | with the result of its next CAD command | with the result of its next CAD command |

Several of them can be used side by side, also on different projects.

If the shortcut does nothing, the SolidCraft tab has the keyboard. Click the file list first.

## Claude Code

Click the spark and log in, or run `claude` in the terminal. On first use it asks whether you trust
the folder `/config/workspace` and its MCP servers; both come from this container.

## GitHub Copilot

The chat is part of the web console. Open it and sign in with GitHub.

**Not tested by this project.** code-server does not officially support signing in to Copilot; its
users report that it works for some and not for others
([issue 7494](https://github.com/coder/code-server/issues/7494)). What is tested is the chat itself
with Ollama models, in its *Local* mode.

If you have set `OLLAMA_URL`, new chats start in *Local* mode. The field below the input switches
between *Local* and *Copilot*.

## Ollama

Models from an [Ollama](https://ollama.com) server in the same chat, without a GitHub account.

### 1. Make the server reachable

The container has to reach Ollama, and `127.0.0.1` inside the container is the container itself.
Choose the row that fits:

| Ollama runs | What to do | `OLLAMA_URL` |
|---|---|---|
| on this machine, rootless Podman | Create `compose.override.yml` as shown below. Ollama stays as it is and listens to this machine only | `http://127.0.0.1:11434` |
| on this machine, Docker Desktop (Windows, macOS) | Nothing | `http://host.docker.internal:11434` |
| on this machine, Docker on Linux | Let Ollama listen on the Docker bridge (`OLLAMA_HOST=172.17.0.1`), and add `extra_hosts: ["host.docker.internal:host-gateway"]` in `compose.override.yml` | `http://host.docker.internal:11434` |
| on another machine | Let it listen on the network there (`OLLAMA_HOST=0.0.0.0`) | `http://<its address>:11434` |

`compose.override.yml` for Podman, next to `compose.yml`:

```yaml
services:
  solidcraft-mcp:
    network_mode: "pasta:-T,11434"
```

It passes this one port of the host into the container, for connections from the container only.

Ollama has no password. Whoever reaches its port can use, load and delete models, so do not open it
further than you need.

### 2. Set the address

```bash
OLLAMA_URL=http://127.0.0.1:11434     # in .env
```

Recreate the container. Its log says whether the server answered:
`[solidcraft-mcp-init] Ollama answers at …`. On that start Ollama's own VS Code extension is
installed. An empty `OLLAMA_URL` turns nothing off again: remove the extension in the web console.

### 3. Chat

1. Open the chat with Ctrl+Alt+I. The first model is chosen already; pick yours in the field below
   the input. The models are the ones `ollama list` shows.
2. In the field next to it, change *Agent* to **solidcraft**.
3. Ask for something. Every command waits for your permission; *Allow in this Session* saves
   clicking.

### Which model

- **It must be able to use tools.** `ollama show <model>` lists `tools` under *Capabilities*.
- **With `vision` it can see** the pictures you marked and its own screenshots. Without, it gets the
  notes and positions of your marks as text only.
- **The context must be large enough.** Ollama's default is often too small, and what does not fit
  ends in an error or is lost. Set it for the server (`OLLAMA_CONTEXT_LENGTH`) as far as your memory
  allows.

| Agent | Tools | Before your first word |
|---|---|---|
| **solidcraft** | the most important ones of SolidCraft, the review, reading files | about 11,000 tokens |
| *Agent* (default) | all | about 31,000 tokens |

So a context of 24,000 tokens is enough for a small job with the agent *solidcraft*. For longer work,
or the default agent, take 64,000 or more, which Ollama recommends for VS Code as well.

**What to expect from a small model.** Tested with `qwen3.5:4b` (3.4 GB, tools and vision) and a
context of 32,000 tokens, which fits completely into a graphics card with 6 GB, here a GTX 1660 Ti:
about 47 tokens per second, and a block with a hole, saved and with a screenshot, in 70 to 85 seconds
from the first message. Changing the hole after a *Rework* from the panel worked too.

- It sometimes takes a detour: a wrong command, then a second try.
- It built the part but forgot the review until the message named the tool. So write "use the tool
  request_review" when you want to rate the result.
- Ask for one step at a time.

A model that fits into the graphics card is much more pleasant than a larger one that partly runs on
the processor: in the same test a 27B model came to about 4 tokens per second. `ollama ps` shows
under *Processor* whether everything is on the GPU.

For the slicer and the stress check, use the default agent, or write an agent of your own with these
tools.

## Skills, agents and instructions

They are kept once, in `.agents/` of the workspace. `ai-sync` puts them where each AI looks:

| In `.agents/` | Claude Code | VS Code chat (Copilot, Ollama) |
|---|---|---|
| `skills/<name>/SKILL.md` | `.claude/skills` (a link) | read directly |
| `agents/<name>.md` | `.claude/agents/` | `.github/agents/` |
| `instructions/<name>.md` | `.claude/rules/` | `.github/instructions/` |

The rules of the workspace or of a project are in `AGENTS.md`; `CLAUDE.md` next to it only refers to
it. A `CLAUDE.md` you already had stays, and `AGENTS.md` becomes a link to it.

An agent has a name, a description and a text that hold for every AI. Tools and models are named
differently everywhere, so they go into a block of their own:

```markdown
---
name: print-checker
description: Checks a part for 3D printing.
claude:
  tools: Read, mcp__crealityprint__slice
copilot:
  tools: ['read/readFile', 'crealityprint/*']
---
Check the part for overhangs, thin walls and bed adhesion. …
```

`claude: false` or `copilot: false` leaves that AI out. Without a block the agent may use everything.

An instruction holds for the whole workspace, or with `applyTo` only for certain files:

```markdown
---
applyTo: "**/*.py"
---
All lengths are in millimetres.
```

How to share them with others is in the
[README](../README.md#share-skills-agents-and-instructions).

## Settings the container makes

At each start these are added to the web console's user settings if they are missing. What you set
yourself stays, except `ollama.endpoint`, which follows `OLLAMA_URL`. If your settings file contains
comments, the container leaves it alone; add them by hand:

```json
{
  "remote.extensionKind": { "tomoki1207.pdf": ["workspace"] },
  "chat.agentFilesLocations": { ".github/agents": true, ".claude/agents": false },
  "chat.instructionsFilesLocations": { ".github/instructions": true, ".claude/rules": false },
  "chat.useClaudeMdFile": false
}
```

With `OLLAMA_URL` also:

```json
{
  "ollama.endpoint": "http://127.0.0.1:11434",
  "chat.defaultToCopilotHarness": false,
  "chat.editor.preferCopilotHarness": false,
  "chat.byokUtilityModelDefault": "none"
}
```

The first group keeps the VS Code chat from reading agents and rules twice. The second starts chats
in *Local* mode, the only one in which Ollama models work in a web console, and leaves out extra
requests such as chat titles: a local model answers one request after the other, so they would hold up
the actual work. VS Code then suggests *Set BYOK utility models*; you can close that. With a second,
small model you can name it there.

## Problems

| What you see | What to do |
|---|---|
| "Sign in to use GitHub Copilot" although you want Ollama | No Ollama model is chosen. Check the field below the input. If it lists none, the server did not answer: look at the container's log, then run *Ollama: Refresh Models* from the command palette (F1) |
| "BYOK models aren't supported in remote Copilot sessions" | Switch the field below the input from *Copilot* to *Local* and start a new chat |
| "no answer from Ollama" in the log | See [Make the server reachable](#1-make-the-server-reachable). Test it in the web console's terminal: `curl $OLLAMA_URL/api/version` |
| An error about the context length, or the model forgets the task | Use the agent *solidcraft*, start a new chat, or give Ollama a larger context |
| "Ollama is using a 24K context window. Set it to at least 64K" | A hint of the Ollama extension. With the agent *solidcraft* small jobs work anyway |
| The model talks about commands but runs none | It cannot use tools, or the agent *Ask* is chosen |
| The chat knows no SolidCraft tools | *MCP: List Servers* in the command palette shows the servers and starts them |
