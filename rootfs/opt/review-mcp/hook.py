#!/usr/bin/env python3
"""Claude Code hook of the SolidCraft panel.

PostToolUse / PostToolUseFailure (tools of the CAD servers): appends the call
as one line to steps.jsonl, which the panel shows as the list of steps.
UserPromptSubmit: if the user left feedback in the panel that Claude has not
received yet, says so, so that Claude fetches it with pending_feedback. A
session in a project hears of that project's feedback only.

Reads the hook's JSON from stdin. Never fails the tool call: any error here
ends with exit code 0 and no output.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

CHECK_SERVERS = ("crealityprint", "bambustudio", "fem")
MAX_TEXT = 4000
SESSION_DAYS = 30


def texts_of(response):
    """The text parts of a tool result, whatever shape the hook passes it in.
    Pictures (base64) are left out."""
    if response is None:
        return []
    if isinstance(response, str):
        return [response]
    if isinstance(response, list):
        found = []
        for item in response:
            found.extend(texts_of(item))
        return found
    if isinstance(response, dict):
        if response.get("type") == "image":
            return []
        if isinstance(response.get("text"), str):
            return [response["text"]]
        if "content" in response:
            return texts_of(response["content"])
        slim = {key: value for key, value in response.items() if key not in ("data", "image")}
        return [json.dumps(slim, ensure_ascii=False)]
    return [str(response)]


def strings_in(value, found):
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            strings_in(item, found)
    elif isinstance(value, list):
        for item in value:
            strings_in(item, found)


def title_of(tool, tool_input):
    """What the step did, in a few words: the SolidCraft command, or the tool."""
    if not isinstance(tool_input, dict):
        return tool
    if isinstance(tool_input.get("command"), str):
        return tool_input["command"]
    if tool == "call_command" and isinstance(tool_input.get("id"), str):
        return tool_input["id"]
    for key in ("commands", "steps"):
        steps = tool_input.get(key)
        if isinstance(steps, list) and steps:
            names = [step.get("command", "?") if isinstance(step, dict) else "?" for step in steps]
            shown = ", ".join(names[:4]) + (", ..." if len(names) > 4 else "")
            return "%s: %d commands (%s)" % (tool, len(names), shown)
    return tool


def facts_of(text):
    """Top-level numbers and short strings of a JSON result, for the summary
    line of a check (print time, supports, safety factor, ...)."""
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    facts = {}
    for key, value in data.items():
        if isinstance(value, bool) or isinstance(value, (int, float)):
            facts[key] = value
        elif isinstance(value, str) and len(value) <= 60:
            facts[key] = value
        if len(facts) == 8:
            break
    return facts


def failed(event, response, text):
    if event == "PostToolUseFailure":
        return True
    if isinstance(response, dict) and (response.get("isError") or response.get("is_error")):
        return True
    try:
        data = json.loads(text)
    except ValueError:
        return False
    return isinstance(data, dict) and bool(data.get("error"))


def session_file(event):
    name = "".join(c for c in str(event.get("session_id") or "") if c.isalnum() or c in "-_")
    return os.path.join(common.SESSIONS, name + ".json") if name else None


def project_for(event, paths):
    """The project a call belongs to: that of the files it names, else that of
    the folder the session works in, else the one the session worked on last.
    None if nothing tells (a design that was not saved yet): the panel then
    takes the session's next known project."""
    count = {}
    for path in paths:
        project = common.project_of(path)
        if project:
            count[project] = count.get(project, 0) + 1
    project = max(count, key=count.get) if count else common.project_of(event.get("cwd") or "/")
    memory = session_file(event)
    last = ((common.read_json(memory) if memory else None) or {}).get("project")
    if not project:
        return last
    if memory and project != last:
        for old in common.json_files(common.SESSIONS):
            if os.path.getmtime(old) < time.time() - SESSION_DAYS * 86400:
                os.remove(old)
        common.write_json(memory, {"project": project})
    return project


def record_step(event):
    name = event.get("tool_name", "")
    parts = name.split("__", 2)
    if len(parts) != 3 or parts[0] != "mcp":
        return
    server, tool = parts[1], parts[2]
    tool_input = event.get("tool_input")
    response = event.get("tool_response")
    if event.get("hook_event_name") == "PostToolUseFailure":
        response = event.get("error") or response
    text = "\n".join(texts_of(response))
    strings = []
    strings_in(tool_input, strings)
    paths = sorted({s for s in strings if s.startswith(common.WORKSPACE + os.sep)})
    common.ensure_dirs()
    step = {
        "id": "%d-%d" % (time.time() * 1000, os.getpid()),
        "time": time.time(),
        "session": event.get("session_id", ""),
        "project": project_for(event, paths),
        "server": server,
        "tool": tool,
        "kind": "check" if server in CHECK_SERVERS else "command",
        "title": title_of(tool, tool_input),
        "ok": not failed(event.get("hook_event_name"), response, text),
        "input": json.dumps(tool_input, ensure_ascii=False)[:MAX_TEXT],
        "result": text[:MAX_TEXT],
        "facts": facts_of(text) if server in CHECK_SERVERS else {},
        "paths": paths[:20],
    }
    # one write, so that the lines of sessions running side by side do not mix
    line = (json.dumps(step, ensure_ascii=False) + "\n").encode("utf-8")
    handle = os.open(common.STEPS, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(handle, line)
    finally:
        os.close(handle)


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
        kind = event.get("hook_event_name")
        if kind in ("PostToolUse", "PostToolUseFailure"):
            record_step(event)
        elif kind == "UserPromptSubmit":
            announce_feedback(event)
    except Exception:  # a hook must never break the tool call it reports on
        pass


if __name__ == "__main__":
    main()
