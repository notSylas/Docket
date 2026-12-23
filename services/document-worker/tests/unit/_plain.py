"""Test helper: an answer's text without its citation markers.

A citation marker is "[file #chk_<random hex>]": the hex is a content hash, so a digit string such as "20" or "258" can occur inside
it by chance. An assertion that a figure is NOT in an answer must look at the prose only, never at the identifiers.
"""

from __future__ import annotations

import re

_MARKER = re.compile(r"\[[^\[\]]*#[^\[\]]*\]")


def plain(text: str) -> str:
    return _MARKER.sub(" ", text or "")
