"""Dev/test isolation by what documents say, not by what their files are called."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import PurePosixPath
from typing import Any

from docket.eval.schema import GoldSet
from docket.eval.scoring import normalize_text

SHINGLE_WORDS = 5
NEAR_DUPLICATE = 0.8  # share of word sequences two documents have in common
_VERSION_RE = re.compile(r"(?:[ _.-]*(?:\(\d+\)|v\d+|rev\d*|final|draft|copy|signed|\d{4}-\d{2}-\d{2}))+$", re.IGNORECASE)


def filename_family(path: str) -> str:
    """`policy_v2 (1).docx` and `policy-final.docx` are revisions of `policy`."""
    stem = PurePosixPath(path).stem
    return (_VERSION_RE.sub("", stem) or stem).casefold()


def _shingles(text: str) -> set[tuple[str, ...]]:
    words = re.findall(r"\w+", normalize_text(text))
    return {tuple(words[i:i + SHINGLE_WORDS]) for i in range(max(1, len(words) - SHINGLE_WORDS + 1))} if words else set()


def document_splits(gold: GoldSet) -> dict[str, set[str]]:
    splits: dict[str, set[str]] = defaultdict(set)
    for question in gold.questions:
        for document in question.source_documents:
            splits[document].add(question.split.value)
    return splits


def split_contamination(gold: GoldSet, chunks: Iterable[Any] = ()) -> list[str]:
    """Pairs of documents on opposite sides of the split that are copies, revisions or near duplicates.
    `chunks` are the indexed chunks (`source_document`, `text`); without them only names are compared."""
    splits = document_splits(gold)
    texts: dict[str, list[str]] = defaultdict(list)
    for chunk in chunks:
        if chunk.source_document in splits:
            texts[chunk.source_document].append(chunk.text)
    shingles = {name: _shingles(" ".join(parts)) for name, parts in texts.items()}
    problems = []
    names = sorted(splits)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if len(splits[a] | splits[b]) < 2:
                continue
            x, y = shingles.get(a), shingles.get(b)
            if x and y and len(x & y) / len(x | y) >= NEAR_DUPLICATE:
                problems.append(f"{a} and {b} have nearly the same text")
            elif filename_family(a) == filename_family(b):
                problems.append(f"{a} and {b} look like versions of one document")
    return problems
