"""Makes a freshly built virtual environment movable: console scripts find their interpreter from their own location instead of
naming the install folder, and the shell helpers that record the folder (activate*) are removed (nothing in Docket uses them).
Usage: relocate-venv.py VENV/bin"""
import os, re, sys

SELF_DIR = b'"$(dirname "$(readlink -f "$0")")/python"'
EXEC = b"'''exec' "
d = sys.argv[1]
cfg = os.path.join(os.path.dirname(d.rstrip("/")), "pyvenv.cfg")   # its `command =` line records the install folder
if os.path.isfile(cfg):
    keep = [l for l in open(cfg).read().splitlines() if not l.startswith("command =")]
    open(cfg, "w").write("\n".join(keep) + "\n")
for name in os.listdir(d):
    p = os.path.join(d, name)
    if os.path.islink(p) or not os.path.isfile(p):
        continue
    if name in ("activate", "activate.csh", "activate.fish"):
        os.remove(p)
        continue
    with open(p, "rb") as f:
        data = f.read()
    if not data.startswith(b"#!"):
        continue
    lines = data.split(b"\n")
    changed = False
    if re.search(rb"/venv/bin/python[0-9.]*$", lines[0].rstrip()):  # a plain shebang
        lines[:1] = [b"#!/bin/sh", EXEC + SELF_DIR + b' "$0" "$@"', b"' '''"]
        changed = True
    elif lines[0] == b"#!/bin/sh" and len(lines) > 1 and lines[1].startswith(EXEC) and re.search(rb'/venv/bin/python[0-9.]*" ', lines[1]):
        lines[1] = EXEC + SELF_DIR + b' "$0" "$@"'  # the form pip writes when the folder name has a space
        changed = True
    if changed:
        mode = os.stat(p).st_mode
        with open(p, "wb") as f:
            f.write(b"\n".join(lines))
        os.chmod(p, mode)
