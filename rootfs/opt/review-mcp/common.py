"""Shared by the review MCP server and the Claude Code hook: where the files
exchanged with the SolidCraft panel (the code-server extension) live.

  steps.jsonl      one line per tool call of the CAD servers, written by hook.py
  request.json     a review Claude asked for, written by server.py
  outbox/<id>.json what the user sent from the panel: the answer to a request
                   (same id) or feedback given without one
  delivered/       outbox files Claude has received
"""
import json
import os
import tempfile

STATE_DIR = os.environ.get("SOLIDCRAFT_PANEL_DIR", "/config/.local/state/solidcraft-panel")
STEPS = os.path.join(STATE_DIR, "steps.jsonl")
REQUEST = os.path.join(STATE_DIR, "request.json")
OUTBOX = os.path.join(STATE_DIR, "outbox")
DELIVERED = os.path.join(STATE_DIR, "delivered")


def ensure_dirs():
    for folder in (STATE_DIR, OUTBOX, DELIVERED):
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


def outbox_files():
    try:
        names = sorted(name for name in os.listdir(OUTBOX) if name.endswith(".json"))
    except OSError:
        return []
    return [os.path.join(OUTBOX, name) for name in names]
