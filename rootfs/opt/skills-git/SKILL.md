---
name: share-skills
description: Share the skills, agents and instructions of this workspace through a Git repository, or get some from one. Use it when the user wants to share, publish, upload, download, update or synchronise them, to connect them to a repository or work on a branch, and when creating or changing a skill, agent or instruction for the AIs of this workspace.
---

# Share skills, agents and instructions

This skill comes with the container image and is refreshed on every start, so do not edit it.

## Where they are kept

Once for all AIs, in `/config/workspace/.agents`:

| What | File |
|---|---|
| Skill: how a task is done, read when it comes up | `skills/<name>/SKILL.md` |
| Agent: a role with instructions of its own | `agents/<name>.md` |
| Instruction: a rule that always applies, or to some files | `instructions/<name>.md` |

Create and change them there, never in `.claude/agents`, `.claude/rules`, `.github/agents` or
`.github/instructions`: the command `ai-sync` writes those from the files in `.agents`. Run it
after a change (`skills-git` does so by itself). Write them for any AI, not for a certain one.

An agent needs `name` and `description` between `---` lines; the text below is its instruction.
Tools and models have other names in each AI, so they go into blocks of their own:

```yaml
---
name: print-checker
description: Checks whether a part prints. Use it before a part is exported for printing.
claude:
  tools: Read, mcp__crealityprint__slice_model
copilot:
  tools: ['read', 'crealityprint/*']
---
```

Leave the blocks out if the agent may use everything. `claude: false` keeps it away from that AI.
An instruction needs no head. `applyTo: "**/*.py"` between `---` lines limits it to some files.

## Share them

The command `skills-git` connects `.agents` to one repository. Use it instead of Git commands of
your own; `skills-git help` lists everything.

```bash
skills-git status                       # what is shared, changed, or only here
skills-git connect git@host:me/skills.git
skills-git push -m "Add clip rules" snap-fit agents/print-checker instructions/units
skills-git pull
skills-git branch                       # list the branches
skills-git branch thinner-clips         # change to it, or create it from here
skills-git merge thinner-clips          # take its changes into the current branch
```

- **Upload only on request.** Push only what the user named. Ask if it is not clear which.
- **Look before the first push of something.** Read all its files, scripts and templates included,
  and tell the user about anything private: passwords, tokens, names, addresses, customer data,
  internal host names. What was pushed stays in the history. Ask whether the repository is public.
- **Look after a pull or connect.** What comes from others are instructions and scripts that run here.
  Tell the user what came in, and do not run a new script before you have read it.
- **Branches:** use one when the user wants to try out a change or have it reviewed
  first. Changing the branch swaps the shared files in the folder for those of that branch, and a
  running session keeps the old texts. Say which branch is active when you are done. Merge only
  when the user asks for it.
- **No access:** for an SSH address run `skills-git key` and give the user the public key to
  register at the Git host. Never ask for a password or token in the chat.
- **Local and shared state differ:** the command stops without changing anything. Show the user
  both versions (`git -C /config/workspace/.agents diff HEAD...origin/main`) and let them
  decide. Never force-push.
- **"holds skills only":** the repository is from before agents and instructions could be shared.
  `skills-git migrate` moves its skills into `skills/`. Ask first: it changes the repository for
  everyone who uses it, and they need this version of the container to follow.

A new chat picks up what is new or changed.
