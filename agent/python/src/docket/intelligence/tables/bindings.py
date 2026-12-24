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
YYYYMM keys filtered by every month of the year the question states), `aggregate_row` (a stored total/subtotal row such as
"Subtotal - Europe" or "Total council" whose remaining words the question names, when it asks for a total), `numeric_band`
(a stored band label such as "6 to 9 years of service" or "Availability below 99.5% but at least 99.0%" that is the ONLY
one containing the number the question states), `parenthetical_name` ("Line A (Assembly)" when the question names the
parenthetical word and no other row shares it) and `initialism` ("Gdansk DC" for "Gdansk distribution centre").

Nothing here weakens entity, period or measure checks: those run on the plan separately and unchanged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from docket.intelligence.tables.units import cell_text, fold, strip_accounting_prefix


@dataclass(frozen=True)
class Binding:
    column: str
    value: str
    rule: str
    source: str
    numbers: tuple = ()  # numbers of the question this binding consumed (a band label stands for the figure that falls in it)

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


def _has_figures(row: dict, table: dict, needed: tuple[str, ...]) -> bool:
    """True when the row holds a non-empty cell in every needed column (matched by heading)."""
    for name in needed:
        ids = {c["id"] for c in _label_column(table, name)}
        if not any(c["column_id"] in ids and cell_text(c).strip() for c in row["cells"]):
            return False
    return True


def _last(value: str) -> str:
    return strip_accounting_prefix(value.split(" / ")[-1]).strip(" :")


def _content(words: list[str]) -> list[str]:
    return [w for w in words if w not in _FUNCTION]


# ----------------------------------------------------------------------------------------------------------------------
# Structure-derived labels: row/band/subtotal/abbreviation names that the table itself states and the question references by
# words, a number, or an abbreviation. Each helper binds only a label that is stored in the column, and only when it is the
# one and only label the rule selects; otherwise nothing is bound and the plan is refused as before.

_NUMBER_WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                 "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
                 "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
_NUM = r"-?\d[\d,]*(?:\.\d+)?"
_BAND_NOISE = frozenset({"below", "under", "less", "than", "but", "at", "least", "over", "more", "above", "up", "to", "or", "and",
                         "from", "between", "greater", "fewer", "up", "upto", "inclusive", "exclusive", "not", "exceeding"})
_MONTHS_RE = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"


def _to_number(text: str):
    from decimal import Decimal, InvalidOperation

    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


def parse_band(label: str):
    """The numeric interval a band label states, as (low, low_inclusive, high, high_inclusive) with None for an open end; None
    when the label is not a band. Recognised forms (case-folded): "A to B", "A-B", "below B but at least A", "under B", "B or more",
    "over A", "more than A", "at least A", "up to B", "A and over"."""
    t = " ".join(fold(label).replace("\u2013", "-").replace("\u2014", "-").split())
    n = lambda x: _to_number(x)  # noqa: E731
    patterns = (
        (rf"\b(?:below|under|less than|fewer than)\s+(?:\w+\s+)?({_NUM})\s*%?\s*\w*\s*but\s+(?:at least|not below|from)\s+({_NUM})", lambda a, b: (n(b), True, n(a), False)),
        (rf"\b(?:at least|from)\s+({_NUM})\b.*?\b(?:but\s+)?(?:below|under|less than)\s+({_NUM})", lambda a, b: (n(a), True, n(b), False)),
        (rf"(?<![\w.])({_NUM})\s*(?:%|\w+)?\s*(?:to|-)\s*({_NUM})(?![\w])", lambda a, b: (n(a), True, n(b), True)),
        (rf"\b(?:below|under|less than|fewer than)\s+({_NUM})", lambda a: (None, False, n(a), False)),
        (rf"\b(?:up to|not more than|at most)\s+({_NUM})", lambda a: (None, False, n(a), True)),
        (rf"({_NUM})\s*(?:\+|or more|and over|and above|or over|or above)", lambda a: (n(a), True, None, False)),
        (rf"\b(?:over|more than|above|greater than|exceeding)\s+({_NUM})", lambda a: (n(a), False, None, False)),
        (rf"\bat least\s+({_NUM})", lambda a: (n(a), True, None, False)),
    )
    for rx, build in patterns:
        m = re.search(rx, t)
        if m:
            out = build(*m.groups())
            if out[0] is None and out[2] is None:
                return None
            return out
    return None


def _in_band(band, x) -> bool:
    lo, lo_in, hi, hi_in = band
    if lo is not None and (x < lo or (x == lo and not lo_in)):
        return False
    if hi is not None and (x > hi or (x == hi and not hi_in)):
        return False
    return True


def _question_numbers(question: str, edge_max) -> list:
    """The numbers a question states (digits or number words). A four-digit year or a day of a date is not a measurement when the
    band edges are small, so it is left out."""
    from decimal import Decimal

    found = []
    text = fold(question)
    for m in re.finditer(rf"(?<![\w.])({_NUM})(?![\w])", text):
        value = _to_number(m.group(1))
        if value is None:
            continue
        tail = text[m.end(): m.end() + 12]
        head = text[max(0, m.start() - 12): m.start()]
        if re.match(rf"\s*{_MONTHS_RE}\b", tail) or re.search(rf"{_MONTHS_RE}\s*$", head):
            continue  # a day of a date
        if value == value.to_integral_value() and 1900 <= value <= 2100 and edge_max < 1000:
            continue
        found.append(value)
    for w in re.findall(r"[a-z]+", text):
        if w in _NUMBER_WORDS:
            found.append(Decimal(_NUMBER_WORDS[w]))
    return found


def _numeric_band(value: str, column: str, question: str, stored: dict, asked: list[str], needed) -> "Binding | None":
    band = parse_band(value)
    if band is None:
        return None
    bands = {k: parse_band(k) for k in stored}
    if sum(b is not None for b in bands.values()) < 2 or any(b is None for b in bands.values()):
        return None  # every label of the column must be a band: the column is a partition by number
    edges = [x for b in bands.values() for x in (b[0], b[2]) if x is not None]
    candidates = _question_numbers(question, max((abs(x) for x in edges), default=0))
    if not candidates:
        return None
    hits = {k for k, b in bands.items() for x in candidates if _in_band(b, x)}
    if hits != {" ".join(value.split()).casefold()}:
        return None  # the question's numbers fall in no band, or in several: not decidable from the words
    context = [w for w in _content(_words(re.sub(_NUM, " ", value))) if w not in _BAND_NOISE]
    if context and not any(_stem(w) == _stem(a) for w in context for a in asked):
        return None  # the band must also be about what the question talks about ("years", "availability")
    used = tuple(x for x in candidates if _in_band(band, x))
    return Binding(column, value, "numeric_band",
                   f"the question states a number that lies in the stored band '{value}', the only band of column '{column}' containing it",
                   used)


def _aggregate_row(value: str, column: str, question: str, asked: list[str], asked_raw: list[str]) -> "Binding | None":
    words = _words(_last(value))
    head = [w for w in words if w in _AGGREGATE or w in {"grand"}]
    if not words or words[0] not in {"total", "subtotal", "grand"} or not head:
        return None
    if not any(a in _AGGREGATE_CUES for a in asked_raw):
        return None
    core = _content([w for w in words if w not in _AGGREGATE and w != "grand"])
    if not core or not all(any(_stem(w) == _stem(a) for a in asked) for w in core):
        return None
    return Binding(column, value, "aggregate_row",
                   f"'{value}' is the stored total row for '{' '.join(core)}', which the question names while asking for a total")


def _parenthetical_name(value: str, column: str, question: str, stored: dict, asked: list[str]) -> "Binding | None":
    m = re.fullmatch(r"(.*?)\s*\(([^()]+)\)\s*", " ".join(value.split()))
    if not m:
        return None
    inner = _content(_words(m.group(2)))
    if not inner or any(re.search(r"\d", w) for w in inner) or not all(any(_stem(w) == _stem(a) for a in asked) for w in inner):
        return None
    others = [k for k in stored if k != " ".join(value.split()).casefold() and re.search(rf"\(\s*{re.escape(' '.join(inner))}\s*\)", k)]
    if others:
        return None
    return Binding(column, value, "parenthetical_name",
                   f"the question names '{' '.join(inner)}', the parenthetical name of the stored label '{value}'; no other row has it")


def _initialism(value: str, column: str, question: str, stored: dict, asked: list[str]) -> "Binding | None":
    parts = " ".join(value.split()).split(" ")
    if len(parts) < 2:
        return None
    short = parts[-1]
    if not (2 <= len(short) <= 4 and short.isalpha() and short.isupper()):
        return None
    lead = _content(_words(" ".join(parts[:-1])))
    if not lead or not all(any(_stem(w) == _stem(a) for a in asked) for w in lead):
        return None
    letters = short.casefold()
    for start in range(len(asked) - len(letters) + 1):
        if all(asked[start + j][:1] == letters[j] for j in range(len(letters))) and not any(asked[start + j] in _FUNCTION for j in range(len(letters))):
            return Binding(column, value, "initialism", f"'{short}' abbreviates '{' '.join(asked[start:start + len(letters)])}', which the question writes out")
    return None


def justify(value: str, column: str, question: str, table: dict, *, op: str = "eq", siblings: tuple[str, ...] = (),
            needed: tuple[str, ...] = ()) -> Binding | None:
    """The binding that supports `value` for `column`, or None. `siblings`: the other values of the same `in` filter. `needed`: the
    columns the plan reads; a bare-label row that holds no figure in one of them cannot be the row the plan answers from."""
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
        return _path_binding(value, column, question, table, asked_canon)  # "Block / Label" values are not a stored cell as a whole

    # alias -----------------------------------------------------------------------------------------------------------
    vwords = _canonical(_words(_last(value)))
    if vwords != _words(_last(value)) or asked_canon != asked:
        if _phrase_in_order(vwords, asked_canon):
            used = [f"{' '.join(s)} = {' '.join(d)}" for s, d in _ALIASES
                    if any(tuple(asked[i:i + len(s)]) == s or tuple(_words(_last(value))[i:i + len(s)]) == s for i in range(len(asked)))]
            return Binding(column, value, "alias", "established alias: " + ", ".join(dict.fromkeys(used)))

    # the same year span written two ways: "21-22" stored, "2021-22" or "2021-2022" asked ------------------------------------
    stored_span = re.fullmatch(r"(\d{2}|\d{4})\s*[-\u2013/]\s*(\d{2}|\d{4})", value.strip())
    if stored_span:
        def span(a: str, b: str) -> tuple[int, int]:
            return int(a[-2:]), int(b[-2:])
        want = span(*stored_span.groups())
        for a, b in re.findall(r"(?<!\d)((?:19|20)\d{2})\s*[-\u2013/]\s*(\d{2}|\d{4})(?!\d)", question):
            if span(a, b) == want and (want[1] - want[0]) % 100 == 1 and (len(stored_span.group(1)) == 2 or len(stored_span.group(2)) == 2):
                return Binding(column, value, "year_span_form",
                               f"the stored span '{value}' and the question's '{a}-{b}' are the same consecutive years")

    # footnote marker -------------------------------------------------------------------------------------------------
    m = re.fullmatch(r"(.*\S)\s+(\d{1,2})", _last(value))
    if m and _phrase_in_order(_words(m.group(1)), asked):
        bare = " ".join(m.group(1).split()).casefold()
        siblings_with_number = [k for k in stored if re.fullmatch(rf"{re.escape(bare)}\s+\d{{1,2}}", k)]
        bare_rows = [r for r in stored.get(bare, []) if _has_figures(r, table, needed)] if needed else stored.get(bare, [])
        if not bare_rows and len(siblings_with_number) == 1:
            return Binding(column, value, "footnote_marker",
                           f"stored label '{value}' is '{m.group(1)}' with note number {m.group(2)}; no other row carries that label")

    # structure-derived labels ----------------------------------------------------------------------------------------
    for found in (_numeric_band(value, column, question, stored, asked_canon, needed),
                  _aggregate_row(value, column, question, asked_canon, asked),
                  _parenthetical_name(value, column, question, stored, asked_canon),
                  _initialism(value, column, question, stored, asked_canon)):
        if found is not None:
            return found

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
            # the whole heading, or its closing words when the question drops the lead-in ("investing activities" for
            # "Cash flows from investing activities:"); at least two content words either way
            if len(hw) >= 2 and (_phrase_in_order(hw, asked, gap=1) or _phrase_in_order(hw[-2:], asked, gap=0)):
                return Binding(column, value, "section_member", f"row lies under the heading '{heading}', which the question names")
    return _path_binding(value, column, question, table, asked_canon)


_PERIOD_TOTALS = frozenset({"year to date", "ytd", "fiscal year to date", "total for the year", "annual total"})
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _period_total(value: str, column: str, named: tuple, candidates: list, label_column: list, table: dict, asked: list[str]) -> Binding | None:
    """"Period / Year-to-Date" for a question that names the period (a fiscal year) and no month: the cumulative line of that period
    section is the period's total only when the section itself lists all twelve months before it (the year is complete) and the
    question covers the section's whole heading. Nothing else makes a cumulative line the answer to a whole-period question."""
    path, _row = named
    words = [w for w in _content(_canonical(_words(" ".join(path)))) if len(w) > 1]
    if not words or not all(any(_stem(w) == _stem(a) for a in asked) for w in words):
        return None
    if any(a for a in asked if a[:3] in _MONTHS and len(a) <= 9 and a in _month_names()):
        return None  # a month is named: the question is not about the whole period
    ids = {c["id"] for c in label_column}
    seen = set()
    for row in table["rows"]:
        if list((row.get("context") or {}).get("path") or []) != list(path):
            continue
        cell = next((c for c in row["cells"] if c["column_id"] in ids), None)
        label = fold(cell_text(cell)).strip() if cell is not None else ""
        if label[:3] in _MONTHS and label.split()[0] in _month_names():
            seen.add(label[:3])
    if len(seen) < 12:
        return None
    return Binding(column, value, "period_total",
                   f"'{path[-1]}' lists all twelve months before its cumulative line; the question names the period and no month")


def _month_names() -> set[str]:
    return {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december",
            "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec"}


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
    wanted_path = [fold(p).strip(" :") for p in parts[:-1]]
    named = [c for c in candidates if [fold(p).strip(" :") for p in c[0]][-len(wanted_path):] == wanted_path]  # the path's own tail
    total_label = " ".join(_words(parts[-1])) in _PERIOD_TOTALS
    if len(named) != 1 or not (_phrase_in_order(_words(parts[-1]), asked, gap=1) or total_label):
        return None
    if total_label and not _phrase_in_order(_words(parts[-1]), asked, gap=1):
        return _period_total(value, column, named[0], candidates, label_column, table, asked)
    if len(candidates) == 1:
        return Binding(column, value, "section_member", f"the only row labelled '{parts[-1]}' lies under '{' / '.join(parts[:-1])}'")

    def coverage(path: list[str]) -> float:
        tail = path[-len(wanted_path):] if wanted_path else path  # the headings the value itself names, not the levels above them
        words = [w for w in _content(_canonical(_words(" ".join(tail)))) if len(w) > 1]
        return (sum(any(_stem(w) == _stem(a) for a in asked) for w in words) / len(words)) if words else 0.0

    mine = coverage(named[0][0])
    others = [coverage(c[0]) for c in candidates if c is not named[0]]
    if (mine >= 0.6 and all(mine - o >= 0.2 for o in others)) or (mine >= 0.5 and all(mine - o >= 0.5 for o in others)):
        return Binding(column, value, "unqualified_block",
                       f"of {len(candidates)} blocks labelled '{parts[-1]}', the heading '{named[0][0][-1] if named[0][0] else ''}' is covered by the "
                       f"question ({mine:.2f}) and the others carry qualifiers it lacks")
    return None
