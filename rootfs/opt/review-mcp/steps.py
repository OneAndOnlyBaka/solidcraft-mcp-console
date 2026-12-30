"""The steps of the SolidCraft panel: one line in steps.jsonl per tool call of
the CAD servers, written by tap.py whichever AI made the call, and one per
design saved with solidcraft-cli in the terminal, written by cli.py.
"""
import json
import os
import time

import common

CHECK_SERVERS = ("crealityprint", "bambustudio", "fem")
OPENING = ("doc.open", "file.save", "file.save_as")     # commands whose path is the design worked on
DESIGN_TYPES = (".sc", ".scprt", ".scasm")
MAX_TEXT = 4000
SESSION_DAYS = 30


def texts_of(response):
    """The text parts of a tool result, whatever shape it has.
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


def design_of(tool_input):
    """The file of the design a call works on, None if it does not name one."""
    if not isinstance(tool_input, dict):
        return None
    calls = [tool_input]
    for key in ("commands", "steps"):
        if isinstance(tool_input.get(key), list):
            calls.extend(call for call in tool_input[key] if isinstance(call, dict))
    named = [tool_input.get("document")]
    for call in calls:
        params = call.get("params")
        if (call.get("id") or call.get("command")) in OPENING and isinstance(params, dict):
            named.append(params.get("path"))
    named = [os.path.normpath(name) for name in named
             if isinstance(name, str) and name.lower().endswith(DESIGN_TYPES)
             and name.startswith(common.WORKSPACE + os.sep)]
    return named[-1] if named else None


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


def failed(response, text):
    if isinstance(response, dict) and (response.get("isError") or response.get("is_error")):
        return True
    try:
        data = json.loads(text)
    except ValueError:
        return False
    return isinstance(data, dict) and bool(data.get("error"))


def session_file(session):
    name = "".join(c for c in str(session or "") if c.isalnum() or c in "-_")
    return os.path.join(common.SESSIONS, name + ".json") if name else None


def project_for(session, cwd, paths):
    """The project a call belongs to: that of the files it names, else that of
    the folder the session works in, else the one the session worked on last.
    None if nothing tells (a design that was not saved yet): the panel then
    takes the session's next known project."""
    count = {}
    for path in paths:
        project = common.project_of(path)
        if project:
            count[project] = count.get(project, 0) + 1
    project = max(count, key=count.get) if count else common.project_of(cwd or "/")
    memory = session_file(session)
    last = ((common.read_json(memory) if memory else None) or {}).get("project")
    if not project:
        return last
    if memory and project != last:
        for old in common.json_files(common.SESSIONS):
            if os.path.getmtime(old) < time.time() - SESSION_DAYS * 86400:
                os.remove(old)
        common.write_json(memory, {"project": project})
    return project


def record(server, tool, tool_input, response, error, session, cwd, design=None, outside=False):
    """Write one call down; returns the project it belongs to. `error` is set
    if the call got a protocol error instead of a result. `design` is the design
    file it worked on, if the caller knows; `outside`: written without the app,
    whose window then still holds the older state."""
    text = "\n".join(texts_of(error if error is not None else response))
    strings = []
    strings_in(tool_input, strings)
    paths = sorted({s for s in strings if s.startswith(common.WORKSPACE + os.sep)})
    common.ensure_dirs()
    project = project_for(session, cwd, paths)
    step = {
        "id": "%d-%d" % (time.time() * 1000, os.getpid()),
        "time": time.time(),
        "session": session,
        "project": project,
        "server": server,
        "tool": tool,
        "kind": "check" if server in CHECK_SERVERS else "command",
        "title": title_of(tool, tool_input),
        "ok": error is None and not failed(response, text),
        "input": json.dumps(tool_input, ensure_ascii=False)[:MAX_TEXT],
        "result": text[:MAX_TEXT],
        "facts": facts_of(text) if server in CHECK_SERVERS else {},
        "paths": paths[:20],
        "design": design or (design_of(tool_input) if server == "solidcraft" else None),
        "outside": outside,
    }
    # one write, so that the lines of sessions running side by side do not mix
    line = (json.dumps(step, ensure_ascii=False) + "\n").encode("utf-8")
    handle = os.open(common.STEPS, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(handle, line)
    finally:
        os.close(handle)
    return project
