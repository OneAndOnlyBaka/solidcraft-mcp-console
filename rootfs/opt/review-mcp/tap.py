#!/usr/bin/env python3
"""Runs an MCP server and passes its messages through, for the SolidCraft panel:

    tap.py --server solidcraft -- solidcraft-cli mcp --allow-path /config/workspace

Every tool call is written down as a step (steps.py), so the panel shows the
work of any AI that speaks MCP, without a hook of that AI. If the user left
feedback on the project a call belongs to, the call's result gets a note that
it is waiting. Everything else goes through byte for byte.

MCP over stdio: one JSON message per line. Nothing in here may break a call:
if a step cannot be written, the reply still goes through.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import steps  # noqa: E402

NOTE_AGAIN = 300            # seconds until feedback still waiting is mentioned again

CALLS = {}                  # the tool calls without a reply yet: {id: (tool, arguments)}
NOTED = {}                  # when a feedback item was mentioned last: {path: time}


def session_name():
    """The same for all servers one AI session has started: its process, with
    the start time, because process ids are used again."""
    parent = os.getppid()
    try:
        with open("/proc/%d/stat" % parent, encoding="utf-8") as stat:
            started = stat.read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        started = "0"
    return "p%d-%s" % (parent, started)


def watch_requests(source, target):
    """Runs in a thread of its own: from the AI to the server."""
    for line in iter(source.readline, b""):
        try:
            message = json.loads(line)
            if isinstance(message, dict) and message.get("method") == "tools/call" and "id" in message:
                params = message.get("params") or {}
                CALLS[json.dumps(message["id"])] = (params.get("name", ""), params.get("arguments") or {})
        except Exception:
            pass
        try:
            target.write(line)
            target.flush()
        except (BrokenPipeError, ValueError):
            return          # the server has ended
    try:
        target.close()      # the AI is gone: let the server end, too
    except OSError:
        pass


def note_for(project):
    """A line about feedback waiting for this project, "" if there is none."""
    now = time.time()
    fresh = [path for path, owner in common.pending_items()
             if owner in (project or "", "") and now - NOTED.get(path, 0) > NOTE_AGAIN]
    if not fresh:
        return ""
    for path in fresh:
        NOTED[path] = now
    return ("[SolidCraft panel] The user has sent feedback on this design that has not been fetched yet (%d). "
            "The tool pending_feedback of the MCP server \"review\" returns it; project: %s"
            % (len(fresh), common.folder_of(project or "")))


def watch_reply(line, server, session):
    """Record the call a reply belongs to; returns the line to pass on."""
    message = json.loads(line)
    if not isinstance(message, dict) or "method" in message or "id" not in message:
        return line
    call = CALLS.pop(json.dumps(message["id"]), None)
    if call is None:
        return line
    result = message.get("result")
    project = steps.record(server, call[0], call[1], result, message.get("error"), session, os.getcwd())
    if isinstance(result, dict) and isinstance(result.get("content"), list):
        note = note_for(project)
        if note:
            result["content"].append({"type": "text", "text": note})
            return (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
    return line


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--server", required=True, help="name of the server in the list of steps")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- and the command that starts the server")
    options = parser.parse_args()
    command = options.command[1:] if options.command[:1] == ["--"] else options.command
    if not command:
        parser.error("no command given")

    session = session_name()
    child = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, lambda got, frame: child.send_signal(got))
    threading.Thread(target=watch_requests, args=(sys.stdin.buffer, child.stdin), daemon=True).start()
    for line in iter(child.stdout.readline, b""):
        try:
            line = watch_reply(line, options.server, session)
        except Exception:   # not JSON, a full disk, ...: the reply matters more
            pass
        try:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
        except BrokenPipeError:
            child.terminate()
            break
    code = child.wait()
    sys.stdout.flush()
    # not sys.exit(): the thread may still be reading stdin
    os._exit(code if code >= 0 else 128 - code)


if __name__ == "__main__":
    main()
