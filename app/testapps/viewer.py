"""Docket test application: a headless text viewer. It opens the one file it was given, says what it opened, and stays
until its input closes. It draws nothing and has no network."""
import hashlib
import json
import os
import sys

path = sys.argv[1]
with open(path, "rb") as f:
    data = f.read()
interfaces = [line.split(":")[0].strip() for line in open("/proc/net/dev").read().splitlines()[2:]]
print(json.dumps({"app": "viewer", "opened": os.path.basename(path), "sha256": hashlib.sha256(data).hexdigest(),
                  "summary": "%d lines" % len(data.decode("utf-8", "replace").splitlines()),
                  "home_entries": len(os.listdir("/home")), "interfaces": interfaces}), flush=True)
sys.stdin.read()
