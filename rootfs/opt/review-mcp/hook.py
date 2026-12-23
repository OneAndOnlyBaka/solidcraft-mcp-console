#!/usr/bin/env python3
"""Claude Code hook of the SolidCraft panel.

PostToolUse / PostToolUseFailure (tools of the CAD servers): appends the call
as one line to steps.jsonl, which the panel shows as the list of steps.
UserPromptSubmit: if the user left feedback in the panel that Claude has not
received yet, says so, so that Claude fetches it with pending_feedback.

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
WORKSPACE = "/config/workspace/"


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
    paths = sorted({s for s in strings if s.startswith(WORKSPACE)})
    step = {
        "id": "%d-%d" % (time.time() * 1000, os.getpid()),
        "time": time.time(),
        "session": event.get("session_id", ""),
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
    common.ensure_dirs()
    with open(common.STEPS, "a", encoding="utf-8") as out:
        out.write(json.dumps(step, ensure_ascii=False) + "\n")


def announce_feedback():
    waiting = common.outbox_files()
    request = common.read_json(common.REQUEST)
    if request:
        # the answer to a review that is still being waited for is not "pending"
        own = os.path.join(common.OUTBOX, "%s.json" % request.get("id"))
        waiting = [path for path in waiting if path != own]
    if not waiting:
        return
    print("The user left feedback on the design in the SolidCraft panel (%d item%s) that you have "
          "not seen yet. Call the tool pending_feedback of the MCP server \"review\" before "
          "anything else: it returns their comments and the pictures they marked."
          % (len(waiting), "" if len(waiting) == 1 else "s"))


def main():
    try:
        event = json.load(sys.stdin)
        kind = event.get("hook_event_name")
        if kind in ("PostToolUse", "PostToolUseFailure"):
            record_step(event)
        elif kind == "UserPromptSubmit":
            announce_feedback()
    except Exception:  # a hook must never break the tool call it reports on
        pass


if __name__ == "__main__":
    main()
