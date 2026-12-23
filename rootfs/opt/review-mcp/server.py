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
import queue
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

SERVER_NAME = "review"
SERVER_VERSION = "1.2.0"
GUIDE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "GUIDE.md")
GUIDE_URI = "guide://usage"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_TIMEOUT = 900       # seconds request_review waits for the user
PROGRESS_EVERY = 15         # seconds between two signs of life while it waits
MAX_IMAGES = 6              # pictures per request, and per reply
MAX_IMAGE_BYTES = 4 * 1024 * 1024
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}

ALLOWED = []

# Written by the thread that reads stdin, so that a waiting request_review
# notices when the user stops the AI or closes the chat.
CANCELLED = []                      # ids of the calls the client gave up
CLOSED = threading.Event()          # stdin has ended


class Cancelled(Exception):
    """The client no longer waits for the reply to this call."""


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


def project_named(value):
    """The project of the `project` argument, or None if none was given."""
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ToolError("project is the path of a folder")
    # an absolute path stays as it is in join()
    for base in (os.getcwd(), common.WORKSPACE):
        folder = os.path.normpath(os.path.join(base, value))
        project = common.project_of(folder)
        if project is not None and os.path.isdir(folder):
            return project
    raise ToolError(f"project is not a folder in {common.WORKSPACE}: {value}")


def project_here():
    """The project this server's session was started in, "" if none."""
    return common.project_of(os.getcwd()) or ""


def project_of_images(images):
    found = [common.project_of(image["path"]) for image in images]
    found = [project for project in found if project]
    return max(found, key=found.count) if found else ""


def timeout_seconds():
    try:
        return max(0.0, float(os.environ.get("REVIEW_TIMEOUT", DEFAULT_TIMEOUT)))
    except ValueError:
        return float(DEFAULT_TIMEOUT)


def reply_of(item):
    """An outbox item as (data for the text part, the marked pictures)."""
    data = {
        "kind": item.get("kind", "feedback"),
        "project": item.get("project") or "",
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
    """Move one outbox file to delivered/ and read it. The move comes first: if
    two sessions ask at the same time, only one of them gets the item."""
    target = os.path.join(common.DELIVERED, os.path.basename(path))
    try:
        os.rename(path, target)
    except OSError:
        return None
    # an answered review is no longer open in the panel
    remove(os.path.join(common.REQUESTS, os.path.basename(path)))
    return common.read_json(target)


def remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def replace_older(project):
    """A new request takes the place of an unanswered one of the same project,
    unless another session still waits for that one."""
    for path in common.json_files(common.REQUESTS):
        old = common.read_json(path)
        if old is None or (old.get("project") == project and not common.is_waited_for(old)
                           and not os.path.exists(os.path.join(common.OUTBOX, os.path.basename(path)))):
            remove(path)


def request_review(args, given_up, still_waiting):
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

    project = project_named(args.get("project"))
    if project is None:
        project = project_here() or project_of_images(shown)

    common.ensure_dirs()
    replace_older(project)
    # with the process id: two sessions may ask in the same millisecond
    request_id = "%d-%d" % (time.time() * 1000, os.getpid())
    path = os.path.join(common.REQUESTS, f"{request_id}.json")
    answer = os.path.join(common.OUTBOX, f"{request_id}.json")
    deadline = time.time() + timeout_seconds()
    request = {"id": request_id, "time": time.time(), "summary": summary.strip(), "project": project,
               "images": shown, "pid": os.getpid(), "until": deadline}
    common.write_json(path, request)

    told = time.time()
    while True:
        if time.time() - told >= PROGRESS_EVERY:
            told = time.time()
            still_waiting(told - request["time"], deadline - request["time"])
        if given_up():
            # The AI was stopped: nobody reads the reply. The request stays in
            # the panel, and the answer is left for pending_feedback, also one
            # that has just arrived.
            if os.path.exists(path):
                common.write_json(path, dict(request, until=0))
            raise Cancelled
        late = time.time() >= deadline
        if late and os.path.exists(path):
            # nobody waits from here on: an answer now goes to pending_feedback.
            # Written before the last look, so that no answer falls in between.
            common.write_json(path, dict(request, until=0))
        if os.path.exists(answer):
            item = deliver(answer)
            if item is None:
                raise ToolError("the review could not be read; ask the user to send it again")
            data, pictures = reply_of(item)
            data["next"] = ("The user accepted the work." if item.get("verdict") == "accept" else
                            "Rework what the user rejected or marked, then call request_review again with "
                            "new pictures of the changed places.")
            return data, pictures
        if late:
            break
        time.sleep(0.5)

    # The request stays in the panel: the user can still answer it. Their
    # answer then waits in the outbox and comes with pending_feedback.
    return {"status": "pending", "project": project,
            "note": "The user has not answered yet. The request stays open in the SolidCraft panel. Tell the "
                    "user that the work waits for their review there, and stop. When they have sent it, "
                    "pending_feedback returns it; you are told so with their next message."}, []


def last_record(project):
    """The file that holds what was handed over last for a project, or None."""
    for path in reversed(common.json_files(common.DELIVERED)):
        item = common.read_json(path)
        if item is not None and (item.get("project") or "") == project:
            record = item.get("record")
            return record if record and os.path.exists(record) else None
    return None


def pending_feedback(args, given_up, still_waiting):
    common.ensure_dirs()
    wanted = project_named(args.get("project"))
    if wanted is None:
        wanted = project_here()
    items, pictures, others = [], [], {}
    for path, project in common.pending_items():
        if project not in (wanted, ""):
            others[project] = others.get(project, 0) + 1
            continue
        item = deliver(path)
        if item is None:
            continue
        data, images = reply_of(item)
        items.append(data)
        pictures.extend(images[:max(0, MAX_IMAGES - len(pictures))])
    result = {"feedback": items,
              "note": "Pictures follow in the order listed. A mark's x and y are fractions of the picture's "
                      "width and height from the top left." if items else "Nothing is waiting."}
    if not items:
        # a client that gave up on request_review without saying so never saw
        # the reply: the record of it is still there
        last = last_record(wanted)
        if last:
            result["last_review"] = last
            result["last_review_note"] = ("Handed over before. Read the file only if you have not seen that "
                                          "review in this conversation.")
    if others:
        result["other_projects"] = [{"project": common.folder_of(project), "waiting": number}
                                    for project, number in sorted(others.items())]
        result["other_projects_note"] = ("Not fetched, because another session may be working on it. If this "
                                         "conversation is about that project, call again with `project`.")
    return result, pictures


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
                            "description": "Folder of the project the work belongs to, absolute or relative "
                                           "to where you were started. Always give it when several projects "
                                           "are in the workspace: the panel lists the review and the steps "
                                           "under it, and the record goes into its reviews/ folder. Default: "
                                           "the repository you were started in, else that of the pictures"},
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
                       "told that feedback is waiting. Returns the feedback on one project; what waits for others is "
                       "only counted. Each item is given once.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string",
                            "description": "Folder of the project, absolute or relative to where you were "
                                           "started. Default: the repository you were started in"},
            },
        },
        "run": pending_feedback,
    },
]


def send(message):
    sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def progress_reporter(params):
    """Tells a client that asked for it that the call is still alive, so that it
    does not give up on a user who takes their time."""
    token = (params.get("_meta") or {}).get("progressToken")

    def report(done, total):
        if token is not None:
            send({"jsonrpc": "2.0", "method": "notifications/progress",
                  "params": {"progressToken": token, "progress": round(done), "total": round(total),
                             "message": "Waiting for the user's review in the SolidCraft panel"}})
    return report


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
                            "fetches feedback the user gave on their own. Name the project folder in both: other "
                            "sessions may be working on other projects in this workspace. They share one "
                            "SolidCraft app, so run commands with call_command or batch and `document` set to "
                            "the path of your design, not with execute, which acts on whichever design is "
                            "active. When the user asks how to use this "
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
            result, pictures = tool["run"](params.get("arguments") or {},
                                           lambda: CLOSED.is_set() or message.get("id") in CANCELLED,
                                           progress_reporter(params))
            failed = False
        except Cancelled:
            raise
        except ToolError as error:
            result, failed = {"error": str(error)}, True
        except Exception as error:  # keep the server alive; report the cause
            result, failed = {"error": f"{type(error).__name__}: {error}"}, True
        content = [{"type": "text", "text": json.dumps(result, indent=1, ensure_ascii=False)}]
        for data, mime in pictures:
            content.append({"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": mime})
        return {"content": content, "isError": failed}
    raise LookupError(f"method not found: {method}")


def read_messages(messages):
    """Runs in a thread of its own: puts the requests into the queue, notes
    cancelled calls at once, and ends the queue with None."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError as error:
            messages.put(error)
            continue
        if not isinstance(message, dict):
            continue
        if "id" in message:
            messages.put(message)
        elif message.get("method") == "notifications/cancelled":
            call = (message.get("params") or {}).get("requestId")
            if isinstance(call, (str, int)):
                CANCELLED.append(call)
        # other notifications: nothing to do
    CLOSED.set()
    messages.put(None)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--allow-path", action="append", default=[],
                        help="folder pictures may be read from (repeatable)")
    options = parser.parse_args()
    ALLOWED.extend(os.path.realpath(p) for p in (options.allow_path or [os.getcwd()]))

    messages = queue.Queue()
    threading.Thread(target=read_messages, args=(messages,), daemon=True).start()
    while True:
        message = messages.get()
        if message is None:
            break
        if isinstance(message, ValueError):
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            if message["id"] in CANCELLED:
                continue  # given up before it was its turn
            try:
                reply = {"jsonrpc": "2.0", "id": message["id"], "result": handle(message)}
            except Cancelled:
                continue  # a cancelled call gets no reply
            except LookupError as error:
                reply = {"jsonrpc": "2.0", "id": message["id"],
                         "error": {"code": -32601, "message": str(error.args[0])}}
        send(reply)


if __name__ == "__main__":
    main()
