#!/usr/bin/python3 -IS
"""Stands in front of solidcraft-cli (as /usr/local/bin/solidcraft-cli), for the SolidCraft panel.

An AI may build a design in the terminal, `solidcraft-cli run part.json --save Part.sc`,
instead of through the MCP server. That neither passes tap.py nor shows in the
app's window. So a `run` or `exec` that saves a design into the workspace is written down
as a step, too, and the panel then loads the design in the window.

This process becomes the real solidcraft-cli, so input, output, signals and exit
code are the program's own. A second, detached process waits for its end and
looks whether the file was written. Every other call is passed on untouched.
"""
import os
import sys

REAL = os.environ.get("SOLIDCRAFT_CLI_REAL", "/usr/bin/solidcraft-cli")
WORKSPACE = os.path.normpath(os.environ.get("SOLIDCRAFT_WORKSPACE", "/config/workspace"))

WITH_VALUE = ("--in", "--out", "--save", "--json-out", "--profile-out", "--plugin-limits")     # options with a value


def saved_design(args):
    """The file `run --save` or `exec --save` writes, if it lies in the workspace."""
    if args[:1] not in (["run"], ["exec"]):
        return None
    name = None
    for index, arg in enumerate(args):
        if arg == "--save" and index + 1 < len(args):
            name = args[index + 1]
        elif arg.startswith("--save="):
            name = arg[len("--save="):]
    if not name:
        return None
    path = os.path.abspath(name)
    return path if path.startswith(WORKSPACE + os.sep) else None


def subject(args):
    """What was run: the script of `run`, the command of `exec`."""
    rest = iter(args[1:])
    for arg in rest:
        if arg in WITH_VALUE:
            next(rest, None)
        elif arg == "-" or not arg.startswith("-"):
            return os.path.basename(arg)
    return "-"


def state_of(path):
    try:
        found = os.stat(path)
        return found.st_mtime_ns, found.st_ino, found.st_size
    except OSError:
        return None


def watch(program, design, before, args):
    """In the detached process: wait for the program's end, then write the step."""
    import select
    os.setsid()
    nothing = os.open(os.devnull, os.O_RDWR)
    for number in (0, 1, 2):
        os.dup2(nothing, number)        # or a pipe of the caller would stay open
    os.closerange(3, 1024)
    try:
        ended = os.pidfd_open(program)
    except ProcessLookupError:
        ended = None
    if ended is not None and os.getppid() == program:         # else it has ended already, and the id may be another's
        select.select([ended], [], [])
    written = state_of(design) not in (None, before)

    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    import steps
    text = "saved %s" % design if written else "%s was not saved: the run failed or was stopped" % design
    steps.record("solidcraft", args[0],
                 {"command": "%s %s" % (args[0], subject(args)), "save": design,
                  "terminal": " ".join(["solidcraft-cli"] + args)},
                 {"isError": not written, "content": [{"type": "text", "text": text}]},
                 None, None, os.getcwd(), design=design if written else None, outside=True)


def main():
    args = sys.argv[1:]
    try:
        design = saved_design(args)
        if design:
            program, before = os.getpid(), state_of(design)
            if os.fork() == 0:
                try:
                    watch(program, design, before, args)
                finally:
                    os._exit(0)
    except Exception:       # the panel must never keep a run from starting
        pass
    os.execv(REAL, ["solidcraft-cli"] + args)


if __name__ == "__main__":
    main()
