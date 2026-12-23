#!/usr/bin/env python3
"""MCP server "review": lets the user judge the work on a design in the SolidCraft panel.

The panel is the code-server extension of this image. This server and the panel
exchange files in a state folder (see common.py):

  request_review    shows the user a summary and pictures of the design in the
                    panel and waits for their verdict: each step rated, places
                    marked on the pictures, accept or rework
  pending_feedback  fetches feedback the user gave in the panel on their own,
                    or a review that arrived after request_review stopped waiting

MCP over stdio, JSON-RPC 2.0, one message per line. No network, no dependencies.
"""
import argparse
import base64
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

SERVER_NAME = "review"
SERVER_VERSION = "1.0.0"
GUIDE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "GUIDE.md")
GUIDE_URI = "guide://usage"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_TIMEOUT = 900       # seconds request_review waits for the user
MAX_IMAGES = 6              # pictures per request, and per reply
MAX_IMAGE_BYTES = 4 * 1024 * 1024
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}

ALLOWED = []


class ToolError(Exception):
    """A problem the caller can fix; its text goes back as the tool's error."""


def checked_image(path):
    if not isinstance(path, str) or not path:
        raise ToolError("each image needs a path")
    real = os.path.realpath(path)
    if not any(real == root or real.startswith(root + os.sep) for root in ALLOWED):
        raise ToolError(f"image is outside the allowed folders: {path}")
    if os.path.splitext(real)[1].lower() not in IMAGE_TYPES:
        raise ToolError(f"image must be a PNG or JPEG: {path}")
    if not os.path.isfile(real):
        raise ToolError(f"image not found: {path} (take it with the CAD server's screenshot tool and its `path`)")
    return real


def timeout_seconds():
    try:
        return max(0.0, float(os.environ.get("REVIEW_TIMEOUT", DEFAULT_TIMEOUT)))
    except ValueError:
        return float(DEFAULT_TIMEOUT)


def reply_of(item):
    """An outbox item as (data for the text part, the marked pictures)."""
    data = {
        "kind": item.get("kind", "feedback"),
        "verdict": item.get("verdict"),
        "comment": item.get("comment", ""),
        "steps_rejected": [step for step in item.get("steps", []) if step.get("rating") == "bad"],
        "steps_approved": len([step for step in item.get("steps", []) if step.get("rating") == "good"]),
        "pictures": [],
        "record": item.get("record"),
    }
    pictures = []
    for number, image in enumerate(item.get("images", [])[:MAX_IMAGES], start=1):
        entry = {"picture": number, "title": image.get("title", ""), "file": image.get("path"),
                 "marks": image.get("marks", [])}
        path = image.get("path")
        try:
            if path and os.path.getsize(path) <= MAX_IMAGE_BYTES:
                with open(path, "rb") as source:
                    pictures.append((source.read(), IMAGE_TYPES.get(os.path.splitext(path)[1].lower(), "image/png")))
                entry["attached"] = True
            else:
                entry["attached"] = False
        except OSError:
            entry["attached"] = False
        data["pictures"].append(entry)
    return data, pictures


def deliver(path):
    """Read one outbox file and move it to delivered/, so it is given once."""
    item = common.read_json(path)
    try:
        os.replace(path, os.path.join(common.DELIVERED, os.path.basename(path)))
    except OSError:
        pass
    return item


def request_review(args):
    summary = args.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ToolError("summary is required: what was done and what the user should look at")
    images = args.get("images") or []
    if not isinstance(images, list) or len(images) > MAX_IMAGES:
        raise ToolError(f"images is a list of at most {MAX_IMAGES} pictures")
    shown = []
    for image in images:
        if isinstance(image, str):
            image = {"path": image}
        if not isinstance(image, dict):
            raise ToolError("each image is {path, title}")
        shown.append({"path": checked_image(image.get("path")),
                      "title": str(image.get("title") or os.path.basename(image["path"]))})

    common.ensure_dirs()
    request_id = "%d" % (time.time() * 1000)
    answer = os.path.join(common.OUTBOX, f"{request_id}.json")
    common.write_json(common.REQUEST, {
        "id": request_id, "time": time.time(), "summary": summary.strip(),
        "project": args.get("project") or "", "images": shown,
    })

    deadline = time.time() + timeout_seconds()
    while time.time() < deadline:
        if os.path.exists(answer):
            item = deliver(answer)
            try:
                os.remove(common.REQUEST)
            except OSError:
                pass
            if item is None:
                raise ToolError("the review could not be read; ask the user to send it again")
            data, pictures = reply_of(item)
            data["next"] = ("The user accepted the work." if item.get("verdict") == "accept" else
                            "Rework what the user rejected or marked, then call request_review again with "
                            "new pictures of the changed places.")
            return data, pictures
        time.sleep(0.5)

    # The request stays in the panel: the user can still answer it. Their
    # answer then waits in the outbox and comes with pending_feedback.
    return {"status": "pending",
            "note": "The user has not answered yet. The request stays open in the SolidCraft panel. Tell the "
                    "user that the work waits for their review there, and stop. When they have sent it, "
                    "pending_feedback returns it; you are told so with their next message."}, []


def pending_feedback(args):
    common.ensure_dirs()
    items, pictures = [], []
    request = common.read_json(common.REQUEST) or {}
    request_answered = False
    for path in common.outbox_files():
        item = deliver(path)
        if item is None:
            continue
        request_answered = request_answered or item.get("id") == request.get("id")
        data, images = reply_of(item)
        items.append(data)
        pictures.extend(images[:max(0, MAX_IMAGES - len(pictures))])
    if request_answered:
        # an answered review is no longer open in the panel
        try:
            os.remove(common.REQUEST)
        except OSError:
            pass
    if not items:
        return {"feedback": [], "note": "Nothing is waiting."}, []
    return {"feedback": items,
            "note": "Pictures follow in the order listed. A mark's x and y are fractions of the picture's "
                    "width and height from the top left."}, pictures


TOOLS = [
    {
        "name": "request_review",
        "description": "Show the user the finished work on a design in the SolidCraft panel and wait for their "
                       "review. Call it when a piece of work on a design is done and checked, before telling "
                       "the user it is finished. The panel lists the steps taken since the last review; the "
                       "user rates them, can mark places on the pictures (red circles, arrows, numbered "
                       "labels) and accepts the work or asks for rework. The reply holds the verdict, the "
                       "rejected steps with comments, the marks as text and the marked pictures. Take the "
                       "pictures first with the CAD server's screenshot tool (`path`), from the views that "
                       "show what changed. Waits up to 15 minutes; a reply with status \"pending\" means the "
                       "user has not answered yet.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "summary": {"type": "string",
                            "description": "What was done and what to look at, in the user's language, a few lines"},
                "images": {"type": "array", "maxItems": MAX_IMAGES,
                           "description": "Pictures of the design to show and mark, PNG or JPEG in the workspace",
                           "items": {"type": "object",
                                     "properties": {"path": {"type": "string"},
                                                    "title": {"type": "string",
                                                              "description": "The view, e.g. \"front, lid open\""}},
                                     "required": ["path"]}},
                "project": {"type": "string",
                            "description": "Project folder in the workspace; the record of the review is "
                                           "saved in its reviews/ folder"},
            },
            "required": ["summary"],
        },
        "run": request_review,
    },
    {
        "name": "pending_feedback",
        "description": "Fetch what the user sent from the SolidCraft panel and you have not received: feedback "
                       "they gave on their own (a view of the model they captured and marked, with a comment), "
                       "or a review that arrived after request_review stopped waiting. Call it when you are "
                       "told that feedback is waiting. Each item is given once.",
        "inputSchema": {"type": "object", "properties": {}},
        "run": pending_feedback,
    },
]


def handle(message):
    method = message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        wanted = params.get("protocolVersion")
        return {
            "protocolVersion": wanted if wanted in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {}, "resources": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            "instructions": "The user reviews work on a design in the SolidCraft panel of the web console. When "
                            "a piece of work on a design is done and checked, call request_review with a short "
                            "summary and pictures of what changed, before reporting it as finished. On "
                            "\"rework\", fix what was rejected or marked and ask again. pending_feedback "
                            "fetches feedback the user gave on their own. When the user asks how to use this "
                            f"server, read the resource {GUIDE_URI}.",
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [{k: v for k, v in tool.items() if k != "run"} for tool in TOOLS]}
    if method == "resources/list":
        return {"resources": [{"uri": GUIDE_URI, "name": "guide", "title": f"Guide: {SERVER_NAME}",
                               "mimeType": "text/markdown",
                               "description": "How to use this server and the SolidCraft panel: steps, review, "
                                              "marking pictures, giving feedback, what to do about errors."}]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        if params.get("uri") != GUIDE_URI:
            raise LookupError(f"unknown resource: {params.get('uri')}")
        with open(GUIDE, encoding="utf-8") as fh:
            return {"contents": [{"uri": GUIDE_URI, "mimeType": "text/markdown", "text": fh.read()}]}
    if method == "tools/call":
        tool = next((t for t in TOOLS if t["name"] == params.get("name")), None)
        if tool is None:
            raise LookupError(f"unknown tool: {params.get('name')}")
        pictures = []
        try:
            result, pictures = tool["run"](params.get("arguments") or {})
            failed = False
        except ToolError as error:
            result, failed = {"error": str(error)}, True
        except Exception as error:  # keep the server alive; report the cause
            result, failed = {"error": f"{type(error).__name__}: {error}"}, True
        content = [{"type": "text", "text": json.dumps(result, indent=1, ensure_ascii=False)}]
        for data, mime in pictures:
            content.append({"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": mime})
        return {"content": content, "isError": failed}
    raise LookupError(f"method not found: {method}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--allow-path", action="append", default=[],
                        help="folder pictures may be read from (repeatable)")
    options = parser.parse_args()
    ALLOWED.extend(os.path.realpath(p) for p in (options.allow_path or [os.getcwd()]))

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            if not isinstance(message, dict) or "id" not in message:
                continue  # notification: nothing to answer
            try:
                reply = {"jsonrpc": "2.0", "id": message["id"], "result": handle(message)}
            except LookupError as error:
                reply = {"jsonrpc": "2.0", "id": message["id"],
                         "error": {"code": -32601, "message": str(error.args[0])}}
        sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
