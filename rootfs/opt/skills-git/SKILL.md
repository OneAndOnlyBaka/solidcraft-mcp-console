---
name: share-skills
description: Share the skills of this workspace through a Git repository, or get skills from one. Use it when the user wants to share, publish, upload, download, update or synchronise skills, or to connect the skills folder to a repository, or work on a branch of them.
---

# Share skills through a Git repository

This skill comes with the container image and is refreshed on every start, so do not edit it.

The command `skills-git` connects `/config/workspace/.claude/skills` to one repository. Use it
instead of Git commands of your own; `skills-git help` lists everything.

```bash
skills-git status                       # what is shared, changed, or only here
skills-git connect git@host:me/skills.git
skills-git push -m "Add clip rules" rastclip-auslegung
skills-git pull
skills-git branch                       # list the branches
skills-git branch thinner-clips         # change to it, or create it from here
skills-git merge thinner-clips          # take its changes into the current branch
```

- **Upload only on request.** Push only the skills the user named. Ask if it is not clear which.
- **Look before the first push of a skill.** Read all its files, scripts and templates included,
  and tell the user about anything private: passwords, tokens, names, addresses, customer data,
  internal host names. What was pushed stays in the history. Ask whether the repository is public.
- **Look after a pull or connect.** Skills from others are instructions and scripts that run here.
  Tell the user what came in, and do not run a new script before you have read it.
- **Branches:** use one when the user wants to try out a change to a skill or have it reviewed
  first. Changing the branch swaps the shared skills in the folder for those of that branch, and a
  running session keeps the old texts. Say which branch is active when you are done. Merge only
  when the user asks for it.
- **No access:** for an SSH address run `skills-git key` and give the user the public key to
  register at the Git host. Never ask for a password or token in the chat.
- **Local and shared state differ:** the command stops without changing anything. Show the user
  both versions (`git -C /config/workspace/.claude/skills diff HEAD...origin/main`) and let them
  decide. Never force-push.

New or changed skills are picked up by a new Claude session.
