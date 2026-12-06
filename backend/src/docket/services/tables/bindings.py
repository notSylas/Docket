"""Source-backed binding of a plan's filter value to the question (used under `table_recovery`).

The literal rule ("the value's words occur in the question") refuses plans whose value is justified by something the
question implies and the source states. A value is bound here only when ALL of these hold:

  * it is a value the table actually stores in that column (an invented value is never bound);
  * one named rule below supports it, and the rule's source (what the table or an established alias says) is returned
    so it can be recorded with the answer.

Rules: `alias` (established abbreviation or fiscal-period spelling), `footnote_marker` (a stored label with a trailing
note number whose bare label the question names, when no other row carries that bare label), `content_words` (every
content word of the stored label is in the question, in any order), `section_member` (a row inside a section whose
heading the question names), `unqualified_block` (one of several blocks sharing a label, chosen because its heading is
covered by the question and the other headings carry qualifiers the question lacks), `year_month_keys` (a column of
YYYYMM keys filtered by every month of the year the question states).

Nothing here weakens entity, period or measure checks: those run on the plan separately and unchanged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from docket.services.tables.units import cell_text, fold, strip_accounting_prefix


@dataclass(frozen=True)
class Binding:
    column: str
    value: str
    rule: str
    source: str

    def to_record(self) -> dict:
        return {"column": self.column, "value": self.value, "rule": self.rule, "source": self.source}


# Established abbreviations and period spellings (word sequences, folded). Applied to the question and the value alike.
_ALIASES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("u", "s", "a"), ("united", "states")), (("u", "s"), ("united", "states")), (("usa",), ("united", "states")),
    (("us",), ("united", "states")), (("uk",), ("united", "kingdom")),
    (("fiscal", "year"), ("fy",)), (("fiscal",), ("fy",)),
    (("govt",), ("government",)), (("dept",), ("department",)), (("gov",), ("government",)),
)
_FUNCTION = frozenset("the a an of and or for to in on at by with all from as is per".split())
_AGGREGATE = frozenset({"total", "subtotal"})
_AGGREGATE_CUES = frozenset({"total", "overall", "gross", "net", "all", "combined", "aggregate", "whole"})


def _words(text: str) -> list[str]:
    return re.sub(r"[^\w\s&]", " ", fold(text).replace("&", " & ")).split()


def _stem(word: str) -> str:
    for suffix in ("ies", "es", "s"):
        if word.endswith(suffix) and len(word) > len(suffix) + 2:
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def _canonical(words: list[str]) -> list[str]:
    out, i = [], 0
    while i < len(words):
        for src, dst in _ALIASES:
            if tuple(words[i:i + len(src)]) == src:
                out += list(dst)
                i += len(src)
                break
        else:
            out.append(words[i])
            i += 1
    return out


def _phrase_in_order(wanted: list[str], asked: list[str], gap: int = 2) -> bool:
    if not wanted:
        return False
    for start, word in enumerate(asked):
        if _stem(word) != _stem(wanted[0]):
            continue
        position, ok = start, True
        for nxt in wanted[1:]:
            window = asked[position + 1: position + 2 + gap]
            hit = next((i for i, w in enumerate(window) if _stem(w) == _stem(nxt)), None)
            if hit is None:
                ok = False
                break
            position += hit + 1
        if ok:
            return True
    return False


def _label_column(table: dict, column_name: str) -> list[dict]:
    ids = {c["id"] for c in table["columns"] if " ".join(str(c["name"]).split()).casefold() == " ".join(column_name.split()).casefold()}
    return [c for c in table["columns"] if c["id"] in ids]


def _stored(table: dict, column_name: str) -> dict[str, list[dict]]:
    """Distinct stored texts (whitespace-collapsed, case-folded) of a column -> the rows carrying them."""
    ids = {c["id"] for c in _label_column(table, column_name)}
    found: dict[str, list[dict]] = {}
    for row in table["rows"]:
        for cell in row["cells"]:
            if cell["column_id"] in ids:
                text = " ".join(cell_text(cell).split())
                if text:
                    found.setdefault(text.casefold(), []).append(row)
    return found


def _last(value: str) -> str:
    return strip_accounting_prefix(value.split(" / ")[-1]).strip(" :")


def _content(words: list[str]) -> list[str]:
    return [w for w in words if w not in _FUNCTION]


def justify(value: str, column: str, question: str, table: dict, *, op: str = "eq", siblings: tuple[str, ...] = ()) -> Binding | None:
    """The binding that supports `value` for `column`, or None. `siblings`: the other values of the same `in` filter."""
    stored = _stored(table, column)
    key = " ".join(value.split()).casefold()
    asked = _words(question)
    asked_canon = _canonical(asked)

    # year-month keys -------------------------------------------------------------------------------------------------
    if re.fullmatch(r"\d{6}", value.strip()) and 1900 <= int(value[:4]) <= 2100 and 1 <= int(value[4:]) <= 12:
        year = value[:4]
        every = {f"{year}{m:02d}" for m in range(1, 13)}
        listed = {value.strip(), *(s.strip() for s in siblings)}
        if year in re.findall(r"\b(?:19|20)\d{2}\b", question) and listed == every and every <= {k for k in stored}:
            return Binding(column, value, "year_month_keys",
                           f"column '{column}' stores YYYYMM keys; the question states {year} and the filter lists its twelve months")
        return None
    if key not in stored:
        return _path_binding(value, column, question, table, asked)  # "Block / Label" values are not a stored cell as a whole

    # alias -----------------------------------------------------------------------------------------------------------
    vwords = _canonical(_words(_last(value)))
    if vwords != _words(_last(value)) or asked_canon != asked:
        if _phrase_in_order(vwords, asked_canon):
            used = [f"{' '.join(s)} = {' '.join(d)}" for s, d in _ALIASES
                    if any(tuple(asked[i:i + len(s)]) == s or tuple(_words(_last(value))[i:i + len(s)]) == s for i in range(len(asked)))]
            return Binding(column, value, "alias", "established alias: " + ", ".join(dict.fromkeys(used)))

    # footnote marker -------------------------------------------------------------------------------------------------
    m = re.fullmatch(r"(.*\S)\s+(\d{1,2})", _last(value))
    if m and _phrase_in_order(_words(m.group(1)), asked):
        bare = " ".join(m.group(1).split()).casefold()
        siblings_with_number = [k for k in stored if re.fullmatch(rf"{re.escape(bare)}\s+\d{{1,2}}", k)]
        if bare not in stored and len(siblings_with_number) == 1:
            return Binding(column, value, "footnote_marker",
                           f"stored label '{value}' is '{m.group(1)}' with note number {m.group(2)}; no other row carries that label")

    # content words ---------------------------------------------------------------------------------------------------
    words = _words(_last(value))
    aggregate = bool(words) and words[0] in _AGGREGATE
    core = _content([w for w in words if not (aggregate and w in _AGGREGATE)])
    if len(core) >= 2 and all(any(_stem(w) == _stem(a) for a in asked_canon) for w in core):
        if not aggregate or any(a in _AGGREGATE_CUES for a in asked):
            qualifier = " (aggregate row; the question asks for a gross/net/total figure)" if aggregate else ""
            return Binding(column, value, "content_words", f"every content word of the stored label '{value}' is in the question{qualifier}")

    # label with parenthetical qualifiers: "Unmarried Individuals (other than ...) (§ 1(j)(2)(C))" ---------------------
    bare_label = _last(value)
    while True:
        stripped = re.sub(r"\([^()]*\)", " ", bare_label)
        if stripped == bare_label:
            break
        bare_label = stripped
    if bare_label.strip() != _last(value).strip():
        lead = _content(_words(bare_label))
        if len(lead) >= 2 and all(any(_stem(w) == _stem(a) for a in asked_canon) for w in lead):
            others = [k for k in stored if k != key and _content(_words(re.sub(r"\([^()]*\)", " ", k))) == lead]
            if not others:
                return Binding(column, value, "label_qualifier",
                               f"the stored label '{value}' is '{bare_label.strip()}' plus parenthetical qualifiers; the question names the label and no other row shares it")

    # section member --------------------------------------------------------------------------------------------------
    rows = stored[key]
    if len(rows) == 1:
        for heading in (rows[0].get("context") or {}).get("path") or []:
            hw = _content(_words(strip_accounting_prefix(heading).strip(" :")))
            if len(hw) >= 2 and _phrase_in_order(hw, asked, gap=1):
                return Binding(column, value, "section_member", f"row lies under the heading '{heading}', which the question names")
    return _path_binding(value, column, question, table, asked)


def _path_binding(value: str, column: str, question: str, table: dict, asked: list[str]) -> Binding | None:
    """"Block / Label": the label is in the question; the stored path is exactly this value; the block is the one the question
    covers best and no other block sharing the label is covered as well."""
    parts = [p.strip() for p in value.split(" / ") if p.strip(" :")]
    if len(parts) < 2:
        return None
    label_column = _label_column(table, column)
    if not label_column:
        return None
    ids = {c["id"] for c in label_column}
    candidates = []
    for row in table["rows"]:
        cell = next((c for c in row["cells"] if c["column_id"] in ids), None)
        if cell is None:
            continue
        label = " ".join(cell_text(cell).split())
        path = list((row.get("context") or {}).get("path") or [])
        if label and fold(strip_accounting_prefix(label)).strip(" :") == fold(strip_accounting_prefix(parts[-1])).strip(" :"):
            candidates.append((path, row))
    named = [c for c in candidates if [fold(p).strip(" :") for p in c[0]] == [fold(p).strip(" :") for p in parts[:-1]]]
    if len(named) != 1 or not _phrase_in_order(_words(parts[-1]), asked, gap=1):
        return None
    if len(candidates) == 1:
        return Binding(column, value, "section_member", f"the only row labelled '{parts[-1]}' lies under '{' / '.join(parts[:-1])}'")

    def coverage(path: list[str]) -> float:
        words = [w for w in _content(_words(" ".join(path))) if len(w) > 1]
        return (sum(any(_stem(w) == _stem(a) for a in asked) for w in words) / len(words)) if words else 0.0

    mine = coverage(named[0][0])
    others = [coverage(c[0]) for c in candidates if c is not named[0]]
    if mine >= 0.6 and all(mine - o >= 0.2 for o in others):
        return Binding(column, value, "unqualified_block",
                       f"of {len(candidates)} blocks labelled '{parts[-1]}', the heading '{named[0][0][-1] if named[0][0] else ''}' is covered by the "
                       f"question ({mine:.2f}) and the others carry qualifiers it lacks")
    return None
