# Workspace of the SolidCraft MCP console

This file was created once by the container and is yours: change it as you like, it is not
overwritten. Every AI assistant of the web console reads it (Claude Code through `CLAUDE.md`, which
includes it).

- The folder `mcp-guides/` holds a guide for each MCP server of this container (slicers, stress
  check) and for the tools installed for your own calculations. Read the one that fits before
  using a server or library for the first time.
- Tools and Python libraries available in the terminal (nothing can be installed later):
  @mcp-guides/python-tools.md
- Each project is a folder of its own in this workspace with its own Git repository. The skill
  `new-project` says how to set one up, when to commit and tag, and what Git ignores. Rules you
  write into this file win over the skill. Before working on a project, read its `AGENTS.md`, or
  `CLAUDE.md` in an older one.
- When a piece of work on a design is done and checked, ask the user for a review with the tool
  `request_review` of the MCP server `review` before reporting it as finished: they rate the steps
  and mark places on pictures in the SolidCraft panel. How: @mcp-guides/review.md
