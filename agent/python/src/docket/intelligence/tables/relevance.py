"""How well a table's own words (caption, sheet, column headings, row labels) match a question.

Retrieval ranks passages; a document of fifty tables is then represented by whichever tables happened to hold a retrieved
passage, and the table that answers the question may hold none. This scores every table of a represented document by the
question's words it carries, each weighted by how rare it is among the tables being compared. It reads only table records
that the caller already holds (and their printed captions) and calls no model.
"""

from __future__ import annotations

import math
import re

from docket.intelligence.tables.units import cell_text

_STOP = frozenset(
    "the and for are was were what which who whom whose when where how many much does did has have had that this these those with from "
    "into than then them they their there its not but any all one two per over under between about each both more most less "
    "than also can could would should will may might out off its our your his her she him you we by of in on at to as is be or an a "
    "table tables data figure number total".split()
)
_WORD = re.compile(r"[a-z0-9]+")
_SHEET_TITLE = re.compile(r"\bTable\s+\d+[A-Za-z]?\s*[:.]\s*([^:|]{3,160})")


def _terms(text: str) -> set[str]:
    out: set[str] = set()
    for word in _WORD.findall(re.sub(r"['\u2019]s\b", "", str(text)).lower()):
        if word in _STOP or (len(word) < 3 and not word.isdigit()):
            continue
        out.add(word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word)
    return out


def heading_terms(table: dict) -> set[str]:
    """The words of the table's column headings: the measure a question asks for is usually named there."""
    words: set[str] = set()
    for column in table.get("columns") or []:
        words |= _terms(column.get("name") or "")
        for part in column.get("header_path") or []:
            words |= _terms(part)
    return words


def table_terms(table: dict, captions: tuple[str, ...] = (), *, label_limit: int = 600) -> set[str]:
    """The table's own words: sheet, printed caption lines, column headings, and the labels of its rows (with their section paths)."""
    words: set[str] = set()
    words |= _terms(table.get("sheet") or "")
    for line in captions:
        if not line.startswith("Sheet:"):  # a spreadsheet chunk's own coordinates ("Sheet: T | Row: 9 Column B: ...") are not a caption
            words |= _terms(line)
    for column in table.get("columns") or []:
        words |= _terms(column.get("name") or "")
        for part in column.get("header_path") or []:
            words |= _terms(part)
    seen = 0
    for row in table.get("rows") or []:
        for part in (row.get("context") or {}).get("path") or []:
            words |= _terms(part)
        for cell in row.get("cells") or []:
            if cell.get("value_type", "text") == "text":
                words |= _terms(cell_text(cell))
        seen += 1
        if seen >= label_limit:
            break
    return words


def _stem_key(word: str) -> str:
    """A coarse stem so that "generate"/"generation"/"generated" and "availability"/"available" meet: the first six letters of a word of seven or more."""
    return word[:6] if len(word) >= 7 else word


def caption_stems(table: dict, captions: tuple[str, ...] = ()) -> set[str]:
    """The stems of the table's printed caption and heading lines and sheet name: what the table says it is about."""
    words: set[str] = _terms(table.get("sheet") or "")
    for line in captions:
        if line.startswith("Sheet:"):  # a spreadsheet chunk: "Sheet: S | Row: 2 Table 1: Units produced by line, Jan to Jun 2025: Unit: units"
            found = _SHEET_TITLE.search(line)
            if found:
                words |= _terms(found.group(1))
        elif "|" not in line:  # a line holding table cells is the neighbour table's tail, not a caption
            words |= _terms(line)
    return {_stem_key(w) for w in words}


def heading_stems(table: dict) -> set[str]:
    """The stems of the table's column headings (never its row labels, which tables of one subject share)."""
    words: set[str] = set()
    for column in table.get("columns") or []:
        words |= _terms(column.get("name") or "")
        for part in column.get("header_path") or []:
            words |= _terms(part)
    return {_stem_key(w) for w in words}


def measure_stems(table: dict, captions: tuple[str, ...] = ()) -> tuple[set[str], set[str]]:
    """(caption stems, heading stems): what a table says it measures, from its title and from its column headings."""
    return caption_stems(table, captions), heading_stems(table)


def question_stems(question: str) -> set[str]:
    return {_stem_key(w) for w in _terms(question)}


def _decides(asked: set[str], mine: set[str], other: set[str]) -> int:
    only_mine, only_other = (asked & mine) - other, (asked & other) - mine
    if only_mine and not only_other:
        return 1
    if only_other and not only_mine:
        return -1
    return 0


def discriminates(question: str, mine: tuple[set[str], set[str]], other: tuple[set[str], set[str]]) -> int:
    """+1 when the question's own words tell this table from the other, -1 when they point to the other, 0 when they do not decide.
    The printed caption speaks first (a title says what the table is about); column headings decide only when the captions
    do not. A side carrying question words the other lacks, while the other carries none this one lacks, is the better fit."""
    asked = question_stems(question)
    return _decides(asked, mine[0], other[0]) or _decides(asked, mine[1], other[1])


def _plain(text: str) -> str:
    text = re.sub(r"['\u2019]s\b", "", str(text))
    return " ".join(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in _WORD.findall(text.lower()))


def question_phrases(question: str) -> list[str]:
    """The question's runs of 2-4 consecutive words that neither start nor end with a function word ("department of education")."""
    words = _plain(question).split()
    out = []
    for n in (2, 3, 4):
        for i in range(len(words) - n + 1):
            gram = words[i:i + n]
            if gram[0] in _STOP or gram[-1] in _STOP or any(w in _STOP for w in gram[1:-1]) and n == 2:
                continue
            out.append(" ".join(gram))
    return out


def table_texts(table: dict, captions: tuple[str, ...] = (), *, label_limit: int = 600) -> list[str]:
    """The table's printed strings (headings, row labels with their section paths, captions), each as plain words."""
    out = [_plain(c) for c in captions if not c.startswith("Sheet:")]
    out += [_plain(c.get("name") or "") for c in table.get("columns") or []]
    for row in (table.get("rows") or [])[:label_limit]:
        out += [_plain(p) for p in (row.get("context") or {}).get("path") or []]
        out += [_plain(cell_text(c)) for c in row.get("cells") or [] if c.get("value_type", "text") == "text"]
    return [t for t in out if t]


def phrase_bonus(question: str, texts: list[str]) -> float:
    """How long a run of the question's own words the table prints in one string: 0 (none) .. 0.3 (a four-word run)."""
    best = 0
    haystack = [f" {t} " for t in texts]
    for gram in question_phrases(question):
        n = gram.count(" ") + 1
        if n > best and any(f" {gram} " in h for h in haystack):
            best = n
    return 0.1 * max(best - 1, 0)


def rank_scores(question: str, tables: list[set[str]], headings: list[set[str]] | None = None) -> list[float]:
    """For each table's term set, the summed rarity of the question's terms it holds (as a share of the question's whole
    weight), damped for tables that carry many more words than the others (BM25-style length normalisation). Rarity is
    measured among the tables compared, so a word every table has counts for nothing."""
    asked = _terms(question)
    if not asked or not tables:
        return [0.0] * len(tables)
    n = len(tables)
    weight = {w: math.log(1 + n / (1 + sum(w in t for t in tables))) for w in asked}
    whole = sum(weight.values()) or 1.0
    mean = (sum(len(t) for t in tables) / n) or 1.0
    k, b = 1.2, 0.75
    headings = headings or [set() for _ in tables]
    return [
        sum(weight[w] * (1.5 if w in head else 1.0) for w in asked if w in terms) / whole * (k + 1) / (1 + k * (1 - b + b * len(terms) / mean))
        for terms, head in zip(tables, headings)
    ]


__all__ = ["discriminates", "measure_stems", "question_stems", "heading_terms", "phrase_bonus", "rank_scores", "table_terms", "table_texts"]
