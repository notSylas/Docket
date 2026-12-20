"""Docket test application: a headless table viewer for CSV. Same contract as viewer.py."""
import csv
import hashlib
import io
import json
import os
import sys

path = sys.argv[1]
with open(path, "rb") as f:
    data = f.read()
rows = list(csv.reader(io.StringIO(data.decode("utf-8", "replace"))))
interfaces = [line.split(":")[0].strip() for line in open("/proc/net/dev").read().splitlines()[2:]]
print(json.dumps({"app": "table", "opened": os.path.basename(path), "sha256": hashlib.sha256(data).hexdigest(),
                  "summary": "%d rows, %d columns" % (max(len(rows) - 1, 0), len(rows[0]) if rows else 0),
                  "home_entries": len(os.listdir("/home")), "interfaces": interfaces}), flush=True)
sys.stdin.read()
