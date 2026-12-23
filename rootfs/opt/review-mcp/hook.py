#!/usr/bin/env python3
"""Claude Code hook of the SolidCraft panel (UserPromptSubmit).

If the user left feedback in the panel that has not been fetched yet, says so,
so that Claude fetches it with pending_feedback. A session in a project hears
of that project's feedback only. Other AIs have no hook that can do this; they
are told by tap.py, with the result of their next call to a CAD server.

Reads the hook's JSON from stdin. Never gets in the way of the message: any
error here ends with exit code 0 and no output.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def announce_feedback(event):
    here = common.project_of(event.get("cwd") or "/")
    count = {}
    for _, project in common.pending_items():
        # a session in a project gets that project's feedback, and feedback
        # that belongs to none; one in the workspace folder hears of all
        if not here or project in (here, ""):
            count[project] = count.get(project, 0) + 1
    if not count:
        return
    lines = ["The user left feedback on the design in the SolidCraft panel that you have not seen yet:"]
    for project, number in sorted(count.items()):
        lines.append('- %s: %d item%s, pending_feedback with project "%s"' % (
            project or "no project", number, "" if number == 1 else "s", common.folder_of(project)))
    if here:
        lines.append('Call the tool pending_feedback of the MCP server "review" before anything else: it '
                     "returns their comments and the pictures they marked.")
    else:
        lines.append('Before anything else call the tool pending_feedback of the MCP server "review" for the '
                     "project this conversation is about: it returns their comments and the pictures they "
                     "marked. Each item is given once, and another session may be working on another "
                     "project: do not fetch that one's, only tell the user that it waits.")
    print("\n".join(lines))


def main():
    try:
        event = json.load(sys.stdin)
        if event.get("hook_event_name") == "UserPromptSubmit":
            announce_feedback(event)
    except Exception:  # a hook must never keep a message from being sent
        pass


if __name__ == "__main__":
    main()
