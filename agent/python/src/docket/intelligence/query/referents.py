"""Referent cardinality of a prose answer: does the question's label name more than one thing in the cited evidence?

The typed table engine refuses an ambiguous row (`ambiguous_row`); the prose path used to answer with whichever reading the
model met first. This is a deterministic check on the passages the answer cited: a markdown table row whose label occurs under
more than one parent group (a region, a segment, an entity heading row) while the question names none of those groups is
ambiguous. The answer is then a clarification that lists every candidate with its own value, never one silently picked.

Pure functions; no model, no I/O, no retrieval. Only text already cited (hence already authorized) is read.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

_WORD = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*")
_STOP = frozenset("""a an and are as at be by did do does for from how in is it its of on or the to was were what which who whom
when where why with total much many me us our my your their this that these those per""".split())
_MAX_CANDIDATES = 6
# a word that turns a row label into another measure: "net assets" is not the row "Assets"
_QUALIFIERS = frozenset("net gross adjusted underlying free average avg median pre post".split())


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _key(words: Iterable[str]) -> tuple[str, ...]:
    return tuple(w for w in words if w not in _STOP)


def _cells(line: str) -> list[str]:
    inner = line.strip().strip("|")
    return [c.strip() for c in inner.split("|")]


def _is_rule(cells: list[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c) and any(cells)


def _rows(text: str) -> list[dict[str, Any]]:
    """The labelled rows of every markdown table in `text`: label, parent group, header, cells."""
    out: list[dict[str, Any]] = []
    header: list[str] | None = None
    parent = ""
    in_table = False
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            in_table, header, parent = False, None, ""
            continue
        cells = _cells(line)
        if _is_rule(cells):
            continue
        if not in_table:
            in_table, header, parent = True, cells, ""
            continue
        label = cells[0] if cells else ""
        rest = cells[1:]
        if not label:
            continue
        if not any(rest):
            parent = label  # a group heading row: a label with nothing in the other cells
            continue
        out.append({"label": label, "parent": parent, "header": header or [], "cells": rest})
    return out


def _value_for(row: dict[str, Any], question: set[str]) -> str | None:
    """The cell of the column the question names (by its heading words), when exactly one column does."""
    best, at = 0, None
    for i, head in enumerate(row["header"][1:]):
        score = len({w for w in _words(head) if w not in _STOP and w not in ("quarter", "half", "year", "full")} & question)
        if score > best:
            best, at = score, i
    if at is None or at >= len(row["cells"]) or not row["cells"][at]:
        return None
    return row["cells"][at]


def check(question: str, answer: str, cited: Iterable[Any]) -> dict[str, Any] | None:
    """`None` when the question's label names one referent (or the question names its group); otherwise
    `{"label", "candidates": [{"parent", "value"}]}`. `cited` items carry `.text` and `.source_display_name`."""
    qwords = _words(question)
    q = set(qwords)
    answer_words = set(_words(answer))
    if not q:
        return None
    for passage in cited:
        text = getattr(passage, "text", "") or ""
        matches: dict[tuple[str, ...], list[dict[str, Any]]] = {}
        for row in _rows(text):
            label = _key(_words(row["label"]))
            if label and set(label) <= q and not _qualified(label, qwords):
                matches.setdefault(label, []).append(row)
        for label, rows in matches.items():
            parents: dict[str, dict[str, Any]] = {}
            for row in rows:
                if row["parent"] and row["parent"].lower() not in parents:
                    parents[row["parent"].lower()] = row
            if len(parents) < 2:
                continue
            named = [p for p in parents if (k := _key(_words(p))) and set(k) <= q]
            if named:
                continue  # the question says which group
            said = [p for p in parents if (k := _key(_words(p))) and set(k) <= answer_words]
            if len(said) >= 2:
                continue  # the answer already gives each reading
            candidates = [{"parent": r["parent"], "value": _value_for(r, q)} for r in list(parents.values())[:_MAX_CANDIDATES]]
            if sum(c["value"] is not None for c in candidates) == 1 and any(_value_for(r, q) is not None for r in rows) and all(
                    _asks_column(r, q) for r in list(parents.values())[:1]):
                continue  # only one candidate carries the measure the question names: nothing is left to choose between
            return {"label": rows[0]["label"], "candidates": candidates}
    return None


def _qualified(label: tuple[str, ...], qwords: list[str]) -> bool:
    """The question puts a measure-changing word directly before the label's words ("net" + "assets")."""
    n = len(label)
    kept = [w for w in qwords if w not in _STOP]
    return any(kept[i - 1] in _QUALIFIERS and tuple(kept[i:i + n]) == label for i in range(1, len(kept) - n + 1))


def _asks_column(row: dict[str, Any], question: set[str]) -> bool:
    return any(w in question for head in row["header"][1:] for w in _words(head) if w not in _STOP)


def clarification(found: dict[str, Any]) -> str:
    """The answer text for an ambiguous referent: each candidate with its own value, and the question that settles it."""
    groups = ", ".join(c["parent"] for c in found["candidates"])
    shown = "; ".join(f"{c['parent']}: {c['value']}" if c.get("value") else c["parent"] for c in found["candidates"])
    return (f"\"{found['label']}\" appears under more than one group in the cited table ({groups}), and the question does not say which one it means, "
            f"so no single figure is given. By group: {shown}. Which group do you mean?")
