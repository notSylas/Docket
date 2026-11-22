#!/usr/bin/env python3
"""Reject unpinned, conflicting, missing, or GPU wheels before packaging.

The following pip dry-run in build-dev-preview.sh checks dependency closure.
This check uses wheel METADATA rather than trusting filenames.
"""
import email
import re
import sys
import zipfile
from pathlib import Path


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def verify(lock, wheelhouse):
    pins = {}
    for line in Path(lock).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+!-]+", line):
            raise ValueError(f"not an exact pin: {line}")
        name, version = line.split("==")
        name = canonical(name)
        if name in pins:
            raise ValueError(f"duplicate pin: {name}")
        pins[name] = version
    cpu = pins.get("torch", "").endswith("+cpu")
    seen = set()
    for path in sorted(Path(wheelhouse).iterdir()):
        if path.suffix != ".whl":
            raise ValueError(f"non-wheel artifact: {path.name}")
        with zipfile.ZipFile(path) as wheel:
            metadata = [n for n in wheel.namelist() if n.endswith(".dist-info/METADATA") and n.count("/") == 1]
            if len(metadata) != 1:
                raise ValueError(f"invalid wheel metadata: {path.name}")
            meta = email.message_from_bytes(wheel.read(metadata[0]))
        name, version = canonical(meta["Name"]), meta["Version"]
        if name in seen:
            raise ValueError(f"conflicting wheels: {name}")
        seen.add(name)
        if cpu and (name.startswith(("nvidia-", "cuda-")) or name == "triton"):
            raise ValueError(f"GPU wheel in CPU bundle: {name}")
        expected = "0.1.0" if name == "docket" else pins.get(name)
        if expected != version:
            raise ValueError(f"unpinned wheel: {name}=={version}; expected {expected}")
    missing = (set(pins) | {"docket"}) - seen
    if missing:
        raise ValueError(f"missing wheels: {sorted(missing)}")
    return len(seen)


if __name__ == "__main__":
    print(f"Verified {verify(*sys.argv[1:])} pinned wheels")
