"""Keeps an answer about a named table row on that row.

A local model reading a long table can report the row next to the one asked
about, with the same confidence and a valid citation. For tables in PDF
evidence this module, working only on the passages already authorised for the
question:

* copies the rows the question names to the end of the context, labelled with
  their column headings when the passage has trustworthy ones;
* says so, instead of answering, when the only copy of a named row was plainly
  read badly (two values in one cell, or most of the row blank);
* checks a generated answer for numbers that sit in a different row, and for a
  citation that does not hold the named row.

Nothing here changes stored evidence, creates a value or widens what the model
may cite. A question that names no row is left exactly as it was.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from docket.knowledge.retrieval.resolver import ResolvedEvidence

# A name that picks out more rows than this is a filter ("which rows are in
# Aldwick"), not a row.
_MAX_ROWS_PER_NAME = 3
_MAX_NAMED_ROWS = 8
# A column "holds one value per cell" when this share of its filled cells is one word.
_SINGLE_SHARE = 0.9
_MIN_OTHER_ROWS = 5

_SEPARATOR = re.compile(r"\|(?:\s*:?-+:?\s*\|)+")
_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")
_CITATION = re.compile(r"\[[^\[\]]*#[^\[\]]*\]")
# An identifier-like name: at least four characters, holding a digit.
_IDENTIFIER = re.compile(r"(?<![\w.,/-])(?=[\w./-]*\d)[A-Za-z0-9][\w./-]{2,}[A-Za-z0-9%](?![\w/-])")
_NUMBERISH = re.compile(r"[\w.%/-]*\d[\w.%/-]*")
# A calendar year on its own, and the words by which a question refers to a table. A year in a question usually
# dates a fact ("in 2022"); it picks out a table row only when the question is about a table.
_YEAR = re.compile(r"(?:19|20)\d\d")
_YEAR_WORD = re.compile(r"(?<![\d.,])(?:19|20)\d\d(?![\d.,]\d)")
# A fiscal/half/quarter/calendar period label ("FY2023", "H1 2024", "Q3-24", "2024/25"): it dates a column or a table, it is never the
# name of a row, and a row that holds one only in its column headings is not the row the question names.
_PERIOD_LABEL = re.compile(r"(?<![\w])(?:(?:FY|CY|H[12]|Q[1-4])[-\s]?(?:\d{2}|\d{4})(?:[-/]\d{2,4})?|(?:19|20)\d{2}[-/](?:\d{2}|\d{4}))(?![\w])", re.IGNORECASE)
_TABLE_CUE = re.compile(r"\b(?:tables?|rows?|columns?|schedules?|tabulated|spreadsheets?)\b", re.IGNORECASE)


# What the guard's own replies begin with: they quote a stored row and are never a finished answer to the question.
GUARD_PREFIXES = ("I can't give reliable values for", "I could not give a reliable answer from this table")


@dataclass(frozen=True)
class Row:
    label: str  # citation tag of the passage holding the row
    chunk_id: str
    source: str
    heading: tuple[str, ...] | None  # None when the passage's heading cannot be trusted
    cells: tuple[str, ...]


@dataclass(frozen=True)
class NamedRows:
    rows: tuple[tuple[str, Row], ...] = ()  # (name in the question, readable row)
    damaged: tuple[tuple[str, Row], ...] = ()  # names whose every copy was read badly

    @property
    def names(self) -> list[str]:
        return list(dict.fromkeys(name for name, _ in self.rows))


def _cells(line: str) -> tuple[str, ...]:
    body = line.strip()
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") and not body.endswith("\\|") else body
    return tuple(cell.strip() for cell in _UNESCAPED_PIPE.split(body))


def _kind(value: str) -> str:
    return re.sub(r"[^\W\d_]+", "a", re.sub(r"\d+", "9", value))


def _heading_reads_as_data(heading: tuple[str, ...], body: list[tuple[str, ...]]) -> bool:
    """True when the top row looks like the rows under it: the parser sometimes
    returns a data row as the heading, and its values must not become labels."""
    if not all(heading) or len(set(heading)) != len(heading):
        return True
    return any(
        re.search(r"\d", value) and any(len(row) > col and _kind(row[col]) == _kind(value) for row in body)
        for col, value in enumerate(heading)
    )


def tables(chunk: ResolvedEvidence) -> list[Row]:
    """The data rows of the Markdown tables in one passage."""
    lines = chunk.text.split("\n")
    out: list[Row] = []
    index = 0
    while index < len(lines):
        if not (lines[index].startswith("|") and index + 1 < len(lines) and _SEPARATOR.fullmatch(lines[index + 1].strip())):
            index += 1
            continue
        end = index + 2
        while end < len(lines) and lines[end].startswith("|"):
            end += 1
        heading = _cells(lines[index])
        body = [_cells(line) for line in lines[index + 2 : end]]
        trusted = None if _heading_reads_as_data(heading, body) else heading
        data = body if trusted else [heading, *body]
        out.extend(
            Row(chunk.citation_label, chunk.chunk_id, chunk.source_display_name, trusted, cells) for cells in data
        )
        index = end
    return out


def pdf_rows(chunks: list[ResolvedEvidence]) -> list[Row]:
    return [row for chunk in chunks if str(chunk.source_display_name).lower().endswith(".pdf") for row in tables(chunk)]


def _written_in(value: str, text: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", text, re.IGNORECASE) is not None


def _year_heading_row(row: Row) -> bool:
    """A column-heading row of a time series: two or more of its cells carry a calendar year ("2023 | 2022 | 2021",
    "Dec. 31 2023 | Dec. 31 2022"). Its years label columns; they do not pick out the row."""
    if row.cells and _YEAR.fullmatch(row.cells[0]):
        return False  # a row labelled by its year is a data row
    return sum(len(_YEAR_WORD.findall(cell)) for cell in row.cells) >= 2


def _heading_like(row: Row) -> bool:
    """A row of words only: once its period labels and years are set aside no digit is left in any cell. A table's repeated
    heading rows ("Region | FY2023 half-year | FY2023") have this shape; a data row has a figure or an identifier."""
    if len(row.cells) < 2 or not any(row.cells):
        return False
    text = _PERIOD_LABEL.sub(" ", " ".join(row.cells))
    return not re.search(r"\d", _YEAR_WORD.sub(" ", text)) and bool(_PERIOD_LABEL.search(" ".join(row.cells)) or _YEAR.search(" ".join(row.cells)))


def is_guard_answer(text: str | None) -> bool:
    """An answer this module wrote itself when it could not stand behind a reply (see `quoted_answer`, `unreadable_answer`)."""
    return bool(text) and text.lstrip().startswith(GUARD_PREFIXES)


def _names(question: str, row: Row, *, years_need_table: bool = False) -> list[str]:
    """What in the question picks out this row: an identifier standing in any of
    its cells; or the whole of its first cell, when the question also mentions
    one of the table's column headings ("the headcount at Brenmoor"). A name
    alone is not enough: contracts mention parties that also fill table cells."""
    asked = {m.group(0).casefold(): m.group(0) for m in _IDENTIFIER.finditer(question) if not _PERIOD_LABEL.fullmatch(m.group(0))}
    if _heading_like(row):
        return []  # a column-heading row (a repeated table head) holds no figure to answer from; it names nothing
    # Years do not name a row when the question is not about a table, nor ever a column-heading row (a question that
    # names its table still does not ask for the heading row).
    skip_years = years_need_table and (not _TABLE_CUE.search(question) or _year_heading_row(row))
    if skip_years:
        asked = {key: value for key, value in asked.items() if not _YEAR.fullmatch(key)}
    found = []
    for cell in row.cells:
        for part in (cell, *cell.split()):
            name = asked.get(part.casefold())
            if name:
                found.append(name)
    first = row.cells[0] if row.cells else ""
    if skip_years and _YEAR.fullmatch(first):
        return list(dict.fromkeys(found))
    if len(first) >= 4 and not found and _written_in(first, question) and _asks_a_column(question, row):
        found.append(first)
    return list(dict.fromkeys(found))


def _asks_a_column(question: str, row: Row) -> bool:
    """The question writes out one of the table's column headings (without any
    unit in brackets), the first column's aside."""
    for head in (row.heading or ())[1:]:
        label = re.sub(r"\([^)]*\)", " ", head).strip()
        if len(label) >= 4 and len(label.split()) <= 4 and _written_in(label, question):
            return True
    return False


def damage(row: Row, others: list[Row]) -> str | None:
    """Why this row was plainly read badly, judged against the document's other
    rows of the same width; ``None`` when nothing shows it."""
    peers = [o for o in others if o.source == row.source and len(o.cells) == len(row.cells) and o.cells != row.cells]
    if len(peers) < _MIN_OTHER_ROWS:
        return None
    blank_where_usually_filled = 0
    for col, value in enumerate(row.cells):
        filled = [p.cells[col] for p in peers if p.cells[col]]
        if not value:
            blank_where_usually_filled += len(filled) >= _SINGLE_SHARE * len(peers)
            continue
        words = value.split()
        if len(words) < 2 or len(filled) < _MIN_OTHER_ROWS:
            continue
        single = [v for v in filled if len(v.split()) == 1]
        if len(single) < _SINGLE_SHARE * len(filled):
            continue
        shapes = Counter(_kind(v) for v in single)
        usual, count = shapes.most_common(1)[0]
        numbered = any(ch.isdigit() for ch in usual)
        if numbered and any(_kind(word) == usual for word in words):
            return "one cell holds two values"
        if not numbered and all(word in single for word in words):
            return "one cell holds two values"
        if count == len(single) and sum(_kind(word) == usual for word in words) >= 2 and numbered:
            return "one cell holds two values"
    if blank_where_usually_filled >= 2 and blank_where_usually_filled * 2 >= len(row.cells):
        return "most of the row is blank"
    return None


def named_rows(question: str, chunks: list[ResolvedEvidence], *, years_need_table: bool = False) -> NamedRows:
    """The table rows the question names. With ``years_need_table`` a bare calendar year names a row only when the
    question also refers to a table, so a prose question that dates its fact is not held to a table row (and is not
    refused because some other passage holds a badly read table with that year in it)."""
    rows = pdf_rows(chunks)
    by_name: dict[str, dict[tuple[str, tuple[str, ...]], Row]] = {}
    for row in rows:
        for name in _names(question, row, years_need_table=years_need_table):
            # The same row stored twice (overlapping passages) counts once; the
            # first copy is from the better-ranked passage.
            by_name.setdefault(name, {}).setdefault((row.source, row.cells), row)
    readable: list[tuple[str, Row]] = []
    damaged: list[tuple[str, Row]] = []
    for name, copies in by_name.items():
        if len(copies) > _MAX_ROWS_PER_NAME:
            continue
        good = [row for row in copies.values() if damage(row, rows) is None]
        if good:
            readable.extend((name, row) for row in good)
        else:
            damaged.append((name, next(iter(copies.values()))))
    return NamedRows(tuple(readable[:_MAX_NAMED_ROWS]), tuple(damaged))


def shown(row: Row) -> str:
    if row.heading and len(row.heading) == len(row.cells):
        return "; ".join(f"{head}: {value or '(blank)'}" for head, value in zip(row.heading, row.cells))
    return "| " + " | ".join(row.cells) + " |"


def note(named: NamedRows) -> str:
    """The addition to the prompt, or "" when the question names no readable row."""
    if not named.rows:
        return ""
    listed = "\n".join(f"{row.label}\n{shown(row)}" for _, row in named.rows)
    return (
        "Rows named in the question, copied from the table passages above. Take the values for "
        f"{', '.join(named.names)} from these rows only, and cite the tag shown with the row:\n{listed}\n\n"
    )


def unreadable_answer(named: NamedRows) -> str:
    """The reply when a named row cannot be trusted: no values from it, one
    citation each. Other named rows are quoted as they were read."""
    lines = [
        f"I can't give reliable values for {name}: its table row in {row.source} was not read cleanly "
        f"from the PDF. Check the cited passage against the page. {row.label}"
        for name, row in named.damaged
    ]
    lines.extend(f"As read from the file: {shown(row)} {row.label}" for _, row in named.rows)
    return "\n".join(lines)


def quoted_answer(named: NamedRows) -> str:
    """The reply when a generated answer strayed from the row: the row itself."""
    listed = "\n".join(f"{shown(row)} {row.label}" for _, row in named.rows)
    return (
        "I could not give a reliable answer from this table. This is the row as read from the file; "
        f"check it against the page.\n{listed}"
    )


def _values(text: str) -> set[str]:
    """The number-bearing words of ``text``, written one way."""
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    out = set()
    for word in _NUMBERISH.findall(text):
        word = word.strip(".-/").casefold()
        if re.fullmatch(r"-?\d+\.\d+%?", word):
            number = word.rstrip("%")
            word = number.rstrip("0").rstrip(".") + ("%" if word.endswith("%") else "")
        if word:
            out.add(word)
    return out


def stray_values(question: str, answer: str, named: NamedRows, chunks: list[ResolvedEvidence]) -> list[str]:
    """Numbers in ``answer`` that the evidence shows only in table rows other than
    the ones asked about. Values of a row the answer itself names are allowed, as
    are those in the question, in prose and in headings."""
    if not named.rows:
        return []
    said = re.sub(r"(?m)^\s*\d+[.)]\s", " ", _CITATION.sub(" ", answer))
    said = re.sub(r"(?i)\bpages?\s+\d+", " ", said)
    stated = _values(said)
    if not stated:
        return []
    rows = pdf_rows(chunks)
    asked = {row.cells for _, row in named.rows}
    allowed = _values(question)
    for chunk in chunks:
        prose = "\n".join(line for line in chunk.text.split("\n") if not line.startswith("|"))
        allowed |= _values(prose)
    others: set[str] = set()
    for row in rows:
        values = _values(" | ".join(row.cells))
        first = _values(row.cells[0]) if row.cells else set()
        if row.heading:
            allowed |= _values(" | ".join(row.heading))
        if row.cells in asked or (first and first <= stated):
            allowed |= values
        else:
            others |= values
    return sorted((stated - allowed) & others)


def cites_the_row(cited_labels: list[str], named: NamedRows, chunks: list[ResolvedEvidence]) -> bool:
    """True unless the answer cites passages none of which holds a named row."""
    if not named.rows or not cited_labels:
        return True
    wanted = {row.cells for _, row in named.rows}
    holding = {row.label for row in pdf_rows(chunks) if row.cells in wanted}
    return bool(holding & set(cited_labels))


def repair_instruction(named: NamedRows, strays: list[str]) -> str:
    problem = (
        f"it stated {', '.join(strays)}, which belong to other rows" if strays
        else "it cited a passage that does not hold the row"
    )
    return (
        f"\n\nYour previous answer was wrong: {problem}. Answer again using only the rows listed under "
        f"'Rows named in the question' for {', '.join(named.names)}, and cite the tag shown with the row."
    )
