"""Shared by the review MCP server, tap.py and the Claude Code hook: where the
files exchanged with the SolidCraft panel (the code-server extension) live.

  steps.jsonl      one line per tool call of the CAD servers, written by tap.py,
                   and per design saved with solidcraft-cli, written by cli.py
  requests/<id>.json  the reviews the AI asked for, one file each, written by
                   server.py
  motions/<id>/    the frames of the motions shown with a request
  outbox/<id>.json what the user sent from the panel: the answer to a request
                   (same id) or feedback given without one
  delivered/       outbox files the AI has received
  sessions/<id>    the project an AI's session worked on last, written by tap.py
  shown.json       which version of each design the panel loaded in the app (panel only)
  seen.json        which version of each design the user saw last (panel only)
  lead.json        the browser window whose panel leads the app (panel only)
  reviewed.json    up to when the steps of each project are reviewed (panel only)

Steps, requests and outbox items carry their project: its folder relative to
the workspace, "" for the workspace itself (see project_of; the panel has the
same rule in extension.js).
"""
import json
import os
import tempfile
import time

STATE_DIR = os.environ.get("SOLIDCRAFT_PANEL_DIR", "/config/.local/state/solidcraft-panel")
STEPS = os.path.join(STATE_DIR, "steps.jsonl")
REQUESTS = os.path.join(STATE_DIR, "requests")
MOTIONS = os.path.join(STATE_DIR, "motions")
OUTBOX = os.path.join(STATE_DIR, "outbox")
DELIVERED = os.path.join(STATE_DIR, "delivered")
SESSIONS = os.path.join(STATE_DIR, "sessions")
WORKSPACE = os.path.normpath(os.environ.get("SOLIDCRAFT_WORKSPACE", "/config/workspace"))


def ensure_dirs():
    for folder in (STATE_DIR, REQUESTS, MOTIONS, OUTBOX, DELIVERED, SESSIONS):
        os.makedirs(folder, exist_ok=True)


def write_json(path, data):
    """Atomic: the panel watches the folder and must never read half a file."""
    handle, temp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=1)
    os.replace(temp, path)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as source:
            return json.load(source)
    except (OSError, ValueError):
        return None


def json_files(folder):
    try:
        names = sorted(name for name in os.listdir(folder) if name.endswith(".json"))
    except OSError:
        return []
    return [os.path.join(folder, name) for name in names]


def project_of(path):
    """The project a file or folder belongs to: the nearest folder above it that
    is a Git repository; without one the nearest with an AGENTS.md or CLAUDE.md;
    without that the first folder below the workspace. "" if it is in none of them, None if
    it lies outside the workspace."""
    path = os.path.normpath(path)
    if path != WORKSPACE and not path.startswith(WORKSPACE + os.sep):
        return None
    parts = os.path.relpath(path, WORKSPACE).split(os.sep)
    if not os.path.isdir(path):
        parts = parts[:-1]          # a file, or one that is still to be written
    if not parts or parts[0].startswith("."):
        return ""                   # ".", or a folder such as .agents
    for markers in ((".git",), ("AGENTS.md", "CLAUDE.md")):
        for end in range(len(parts), 0, -1):
            if any(os.path.exists(os.path.join(WORKSPACE, *parts[:end], marker)) for marker in markers):
                return "/".join(parts[:end])
    return parts[0]


def folder_of(project):
    return os.path.join(WORKSPACE, project) if project else WORKSPACE


def is_waited_for(request):
    """Does a request_review still wait for the answer to this request?"""
    return (request is not None and request.get("until", 0) > time.time()
            and os.path.exists("/proc/%s" % request.get("pid")))


def pending_items():
    """The outbox files nobody waits for, as (path, project)."""
    found = []
    for path in json_files(OUTBOX):
        if is_waited_for(read_json(os.path.join(REQUESTS, os.path.basename(path)))):
            continue
        item = read_json(path)
        if item is not None:
            found.append((path, item.get("project") or ""))
    return found
