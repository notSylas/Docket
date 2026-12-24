"""Deterministic claim boundaries for citation coverage (not semantic support)."""
from __future__ import annotations

import re

from docket.intelligence.query.citations import CITATION_TAG_RE

_SOURCE_LINE = re.compile(r"\s*Cited source:")


def segments(text: str) -> list[str]:
    """Keep trailing citation tags with their sentence; inspect every line and table row."""
    out = []
    for line in text.splitlines():
        start = 0
        pos = 0
        while pos < len(line):
            tag = CITATION_TAG_RE.match(line, pos)
            if tag:
                pos = tag.end()
                continue
            if line[pos] in '.!?' and (pos + 1 == len(line) or line[pos + 1].isspace()):
                end = pos + 1
                while True:
                    at = end
                    while at < len(line) and line[at].isspace():
                        at += 1
                    tag = CITATION_TAG_RE.match(line, at)
                    if tag is None:
                        break
                    end = tag.end()
                if line[start:end].strip():
                    out.append(line[start:end].strip())
                start = pos = end
            else:
                pos += 1
        if line[start:].strip():
            out.append(line[start:].strip())
    return out


def uncovered(text: str, labels) -> list[str]:
    """Material segments no citation tag covers. A tag covers the sentences before it in its own line; a tag-only line covers
    the untagged lines directly above it; Docket's own source lines need none. Attribution only: support is proved separately."""
    pending: list[str] = []
    for line in text.splitlines():
        here: list[str] = []
        for part in segments(line):
            if any(label in part for label in labels):
                if material(part):
                    here = []
                else:
                    here, pending = [], []
            elif material(part) and not _SOURCE_LINE.match(part):
                here.append(part)
        pending += here
    return pending


def material(text: str) -> bool:
    body = CITATION_TAG_RE.sub('', text)
    # Blank separators, markdown alignment and bare headings carry no assertion.
    if not re.search(r'[A-Za-z0-9]', body):
        return False
    if body.rstrip().endswith(':') and not re.search(r'[.!?]', body):
        return False
    return True
