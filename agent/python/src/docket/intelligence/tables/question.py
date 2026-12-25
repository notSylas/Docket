"""Checks that a proposed plan is the one the question asks for.

A model proposes the plan, and a plan can be valid, executable and wrong: a
condition dropped, a filter value it made up, "highest" read as lowest, or one
of two similar tables picked silently. These deterministic checks refuse the
cases that can be seen from the words of the question. They cannot prove the
plan is right.

Numbers in the question are judged by ROLE, not by their digits:

* limit        "top 5", "first 3", "5 largest": the closed plan set cannot express it -> ``unsupported``;
* document id  a number governed by a structural noun or an acronym ("table 5", "section 8", "RFC 3986"): it
               selects the document or table (`check_only_table`), the plan need not repeat it;
* temporal     years, "July 1", "Q3", dates: the plan must carry it, in a chosen column's heading path, in a
               filter value, or in the file or sheet name;
* threshold    a number governed by a comparator ("more than 500", "before 2020"): it must be kept as a filter
               with the matching operator;
* identifier   a number that is part of a name ("S&P 500", "3M", digits inside the file stem "sp500" or a
               column name): it selects the data, the plan need not repeat it;
* quantity     any other number: a user constraint, it must be preserved in a filter value.

Every filter value must still be grounded in the question: its words, in order (a few words may sit between),
case, punctuation and plural folded. A row label written "Parent / Label" is grounded when each part is.

Calculations the plan set cannot do (median, ratio, variance, "percentage of", "share of", growth, grouping) are
``unsupported``. The words "percent change" alone are not a calculation: a plain lookup or filter of a stored column
whose heading carries the phrase is accepted ("what was the percent change from the preceding month ..."), unless the
question asks to compute it (calculate, compute, work out, "growth between X and Y").
"""

from __future__ import annotations

from collections.abc import Iterable

import re
from pathlib import Path
from types import SimpleNamespace

from docket.intelligence.tables import periods
from docket.intelligence.tables.relevance import discriminates, measure_stems
from docket.intelligence.tables.derive import percent_base
from docket.intelligence.tables.entities import check_entity_plan, check_entity_result
from docket.intelligence.tables.engine import _SUBPART_MARK, OperationResult
from docket.intelligence.tables.adjust import file_version_kind, select_as_of
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import Aggregate, ColumnsSum, ExtremumLookup, GroupBy, Lookup, Pairwise, Plan, RowAggregate, Select, plan_columns, plan_filters
from docket.intelligence.tables.units import cell_text, fold, is_label_column, parse_amount, strip_accounting_prefix

_NUMBERED_RE = re.compile(r"[^\s?!;:()\"']*\d[^\s?!;:()\"']*")
_NEGATION_RE = re.compile(r"\b(?:not|except|excluding|exclude[sd]?|without|other than|apart from)\b|n't\b")
# "without and with donor restrictions", "with and without": both sides are asked for, nothing is excluded.
_BOTH_SIDES_RE = re.compile(r"\bwithout\b[^.?;]{0,60}?\band\s+with\b|\bwith\s+(?:and|or)\s+without\b")
_DIRECTIONS = (
    # longest first: "on or after" before "after"
    ("on or after", "gte"), ("on or before", "lte"), ("no less than", "gte"), ("no more than", "lte"),
    ("at least", "gte"), ("at most", "lte"), ("more than", "gt"), ("greater than", "gt"), ("less than", "lt"),
    ("fewer than", "lt"), ("exceeding", "gt"), ("exceeds", "gt"), ("over", "gt"), ("above", "gt"),
    ("after", "gt"), ("under", "lt"), ("below", "lt"), ("before", "lt"), ("since", "gte"),
)
_UNSUPPORTED_RE = re.compile(
    r"\b(?:median|ratio|variance|standard deviation|proportion|group(?:ed)? by|for each|by (?:region|month|year))\b"
)
# Phrases that name a calculation but are also column headings ("Percent change from preceding month").
_HEADING_CALC_RE = re.compile(r"\b(?:percent(?:age)? (?:of|change)|per cent of|share of|growth)\b")
_COMPUTE_RE = re.compile(
    r"\b(?:calculate|compute|work out|derive|how much (?:did|has|have|does)\b.*\b(?:grow|grew|increase|rise|change)"
    r"|(?:percent(?:age)? change|growth|change)\s+(?:between|from\s+\S+\s+to))\b"
)
_AVERAGE_RE = re.compile(r"\b(?:average|mean)\b")
_AVERAGE_COLUMN_RE = re.compile(r"\b(?:average|mean|ave|avg)\b")  # a stored heading may abbreviate: "1972- 2025 ave."
_HIGHEST_PICK = re.compile(r"\b(?:which|what|who)\b.{0,80}?\b(?:most(?!\s+recent)|busiest|best|top|peak|biggest)\b", re.S)
_HIGHEST_RE = re.compile(r"\b(?:highest|largest|greatest|maximum|biggest|most expensive|latest)\b")
# Superlatives that name a measure ("deepest" = highest depth): only read when spreadsheet recovery is on.
_HIGHEST_WIDE_RE = re.compile(r"\b(?:deepest|longest|tallest|heaviest|widest|fastest|strongest|oldest|newest|hottest)\b")
_LOWEST_WIDE_RE = re.compile(r"\b(?:shallowest|shortest|lightest|narrowest|slowest|weakest|youngest|coldest)\b")
# Synonyms for the end of a column that ranks a row in a dependent extremum ("the store with the weakest growth"). Weak, low and
# poor words map to the minimum; strong, high and good words to the maximum. A question that matches both is ambiguous: refused.
EXTREMUM_HIGH_RE = re.compile(r"\b(?:highest|largest|greatest|biggest|maximum|strongest|best|top|most|peak|fastest|leading)\b")
EXTREMUM_LOW_RE = re.compile(r"\b(?:lowest|smallest|least|minimum|weakest|worst|poorest|fewest|slowest|bottom|lagging)\b")
_LOWEST_RE = re.compile(r"\b(?:lowest|smallest|minimum|cheapest|earliest|fewest|(?<!at )least)\b")
_DIFFERENCE_RE = re.compile(r"\b(?:difference|how much (?:more|less|higher|lower|bigger|smaller))\b")
_CURRENCY_WORDS = {
    "usd": "USD", "dollar": "USD", "dollars": "USD", "$": "USD", "gbp": "GBP", "£": "GBP",
    "sterling": "GBP", "eur": "EUR", "euro": "EUR", "euros": "EUR", "€": "EUR",
    "inr": "INR", "rupee": "INR", "rupees": "INR", "₹": "INR",
}
_COMMON_VALUES = frozenset("the and for all any yes not one two per with from each row new".split())


def _contains(text: str, phrase: str) -> bool:
    return bool(phrase) and re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text) is not None


_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_MONTH_RE = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
_STRUCTURAL = frozenset(
    "table tables section sections sec clause clauses article articles page pages figure figures fig chart appendix "
    "schedule exhibit row rows column columns sheet chapter part item note notes line lines paragraph version rfc "
    "iso id no number nr annex tab step rule law act".split()
)
_LIMIT_BEFORE = re.compile(r"\b(?:top|first|last|bottom|best|worst)\s+$")
_LIMIT_AFTER = re.compile(r"^\s*(?:largest|smallest|highest|lowest|biggest|most|least|top|best|worst|cheapest)\b")
_TIME_AFTER = re.compile(r"^\s*(?:day|week|month|year|hour|minute|second|quarter|period)s?\b")
_PUNCT = re.compile(r"[^\w\s]|_")
_STOP_AFTER = ("percent", "%")


def _tokens(question: str) -> list[str]:
    return [t.rstrip(".,'’").lstrip(",.") for t in _NUMBERED_RE.findall(question)]


def _amounts(text: str) -> set:
    return {p[0] for p in (parse_amount(t) for t in _tokens(text)) if p}


def _names(record: dict, table: dict) -> list[str]:
    stem = Path(record["identity"]["file_name"]).stem
    return [fold(x) for x in (
        record["identity"]["file_name"], stem, table.get("sheet") or "", *(c["name"] for c in table["columns"])
    ) if x]


def _words(text: str) -> list[str]:
    return _PUNCT.sub(" ", fold(text).replace("&", " & ")).split()


def _forms(word: str) -> set[str]:
    out = {word}
    if word.endswith("es") and len(word) > 4:
        out.add(word[:-2])
    if word.endswith("s") and len(word) > 3:
        out.add(word[:-1])
    return out


def _phrase_in(phrase: str, asked_words: list[str], max_gap: int = 3) -> bool:
    """The phrase's words occur in order in the question, at most `max_gap` other words between neighbours
    (punctuation and plurals folded)."""
    wanted = _words(phrase)
    if not wanted:
        return False
    for start, word in enumerate(asked_words):
        if not _forms(word) & _forms(wanted[0]):
            continue
        position, ok = start, True
        for nxt in wanted[1:]:
            window = asked_words[position + 1: position + 2 + max_gap]
            hit = next((i for i, w in enumerate(window) if _forms(w) & _forms(nxt)), None)
            if hit is None:
                ok = False
                break
            position += hit + 1
        if ok:
            return True
    return False


_STOP_RUN = frozenset({"the", "a", "an"})
_MIN_HEADING_RUN = 3  # words of a block heading the question must repeat, in order, to single out its block


def _norm_part(text: str) -> str:
    return fold(_SUBPART_MARK.sub("", strip_accounting_prefix(text))).strip(" :")


def _label_column(table: dict) -> dict | None:
    return next((c for c in table["columns"] if is_label_column(c)), table["columns"][0] if table["columns"] else None)


def _labelled_rows(table: dict) -> list[tuple[dict, list[str], str]]:
    """``(row, parent headings, label)`` for every row of the table that has a label."""
    column = _label_column(table)
    if column is None:
        return []
    found = []
    for row in table["rows"]:
        cell = next((c for c in row["cells"] if c["column_id"] == column["id"]), None)
        label = cell_text(cell).strip() if cell else ""
        if label:
            found.append((row, list((row.get("context") or {}).get("path") or []), label))
    return found


_FUNCTION_WORDS = frozenset(
    "to from of in on at by for with and or as is was were are be been than then that this these those it its into over under "
    "between during after before per via not no".split())


def _longest_run(asked_words: list[str], text: str, drop: frozenset = frozenset()) -> int:
    """The most consecutive words (articles ignored) the question and the text share."""
    a = [w for w in asked_words if w not in _STOP_RUN and w not in drop]
    b = [w for w in _words(text) if w not in _STOP_RUN and w not in drop]
    best = 0
    previous = [0] * (len(b) + 1)
    for x in a:
        current = [0] * (len(b) + 1)
        for j, y in enumerate(b, 1):
            if _forms(x) & _forms(y):
                current[j] = previous[j - 1] + 1
                best = max(best, current[j])
        previous = current
    return best


def block_row(value: str, asked_words: list[str], table: dict, min_run: int | None = None) -> dict | None:
    """The one stored row a "Block / Label" value names, when the question grounds the label and only the block
    heading is not repeated word for word.

    The value must be exactly the stored path of one row (parents and label, accounting prefixes aside). If other
    rows carry the same label, the question must repeat at least `_MIN_HEADING_RUN` words of THIS row's block
    headings, in order, and more of them than of any other such row's: otherwise the row is not singled out by the
    question and nothing is accepted."""
    parts = [p.strip() for p in value.split(" / ") if p.strip(" :")]
    if len(parts) < 2 or not _phrase_in(strip_accounting_prefix(parts[-1]), asked_words):
        return None
    wanted = [_norm_part(p) for p in parts]
    same = [(row, parents, label) for row, parents, label in _labelled_rows(table) if _norm_part(label) == wanted[-1]]
    named = [item for item in same if [_norm_part(x) for x in (*item[1], item[2])] == wanted]
    if len(named) != 1:
        return None
    if len(same) == 1:
        return named[0][0]

    def strength(item: tuple[dict, list[str], str]) -> int:
        drop = _FUNCTION_WORDS if min_run is not None and min_run < _MIN_HEADING_RUN else frozenset()  # one-word mode: content words only
        return max((_longest_run(asked_words, parent, drop) for parent in item[1]), default=0)

    mine = strength(named[0])
    if mine >= (_MIN_HEADING_RUN if min_run is None else min_run) and all(strength(other) < mine for other in same if other is not named[0]):
        return named[0][0]
    return None


def _column_values(table: dict, name: str) -> list[str]:
    """The distinct stored texts of the column called `name` (case-folded match on the heading)."""
    ids = {c["id"] for c in table["columns"] if fold(c["name"]) == fold(name)}
    seen: dict[str, str] = {}
    for row in table["rows"]:
        for cell in row["cells"]:
            if cell["column_id"] in ids:
                text = " ".join(cell_text(cell).split())
                if text:
                    seen.setdefault(fold(text), text)
    return list(seen.values())


def _shared_type_words(value: str, asked_words: list[str], column: list[str]) -> bool:
    """Source-supported partial naming: the question names only part of a stored column value, and that is enough
    because (1) what it leaves out are words every distinct value of the column carries ("Hospital" in a column of
    hospitals), and (2) the words it does name belong to exactly one distinct value. Never a fuzzy or prefix match."""
    words = _words(value)
    if len(words) < 2 or len(column) < 2:
        return False
    sets = [set(_words(v)) for v in column]
    common = set.intersection(*sets)
    named = [w for w in words if w not in common]
    if not named or len(named) == len(words) or not all(w in common for w in words if w not in named):
        return False
    if not _phrase_in(" ".join(named), asked_words, max_gap=0):
        return False
    return sum(1 for ws in sets if set(named) <= ws) == 1


_MIN_COMPLETION_RUN = 3


def _stem_match(a: str, b: str) -> bool:
    if _forms(a) & _forms(b):
        return True
    n = min(len(a), len(b))
    return n >= 4 and (a.startswith(b) or b.startswith(a)) and min(len(a), len(b)) >= 4 and abs(len(a) - len(b)) <= 3


def _unique_completion(value: str, asked_words: list[str], column: list[str]) -> bool:
    """Source-supported completion: the question repeats, in order, at least `_MIN_COMPLETION_RUN` consecutive content
    words of one stored value (a word and its inflection, "joint"/"jointly", count as the same), and no other
    distinct value of the column is matched as long a run. The rest of the stored value is only the source's own
    wording of what the question named; nothing is guessed from another value."""
    def run_length(text: str) -> int:
        a = [w for w in asked_words if w not in _STOP_RUN]
        b = [w for w in _words(text) if w not in _STOP_RUN]
        best, previous = 0, [0] * (len(b) + 1)
        for x in a:
            current = [0] * (len(b) + 1)
            for j, y in enumerate(b, 1):
                if _stem_match(x, y):
                    current[j] = previous[j - 1] + 1
                    best = max(best, current[j])
            previous = current
        return best

    mine = run_length(value)
    if mine < _MIN_COMPLETION_RUN or len(_words(value)) > 3 * mine + 6:
        return False
    return all(run_length(other) < mine for other in column if fold(other) != fold(value))


def _average_measure_named(asked_words: list[str], measures: list[str]) -> bool:
    """"average stay" with the stored measure column "avg_stay_days": the question's word after "average"/"mean" is a
    word of a measure column whose own name says it is an average/mean. The stored column, not the operation, is the
    average the question asks for (so `max` over it is "the longest average")."""
    marks = {"average", "avg", "mean"}
    for i, word in enumerate(asked_words):
        if word not in {"average", "mean"}:
            continue
        follow = next((w for w in asked_words[i + 1:i + 3] if w not in _FUNCTION_WORDS), None)
        if follow is None:
            continue
        for column in measures:
            tokens = [t for t in re.split(r"[\W_]+", fold(column)) if t]
            if marks & set(tokens) and any(_forms(follow) & _forms(t) for t in tokens if t not in marks):
                return True
    return False


_AVERAGE_OPERATION_CUE = re.compile(
    r"\b(?:on average|averaged|averaging|(?:average|mean) (?:of|across|over|per|for each|for all|between)|the mean of|average and|averages)\b")


def _average_modifies_measure(asked: str, asked_words: list[str], operation: str, table: dict, record: dict,
                              context: tuple[str, ...], plan: Plan | None = None) -> bool:
    """"Hotel Sierra's average room occupancy in Q3" is a stored figure that the source itself calls an average, or a rate (a percentage)
    that is an average by nature; "average" there names the measure, not an operation to perform. It is a measure word only when the
    plan READS stored figures (lookup/filter, never a computed aggregate), nothing in the question asks for averaging ("on average",
    "average of/across/over/per"), the words that follow "average" name something the table prints (a column heading, its
    caption or heading lines, its sheet, its file name), AND either the printed text itself puts "average"/"mean" next to that
    measure, or the figures read are percentages. A plain amount read for "the average revenue" is NOT accepted: one month's
    figure is not an average, so such a plan is still refused."""
    if operation not in ("lookup", "filter") or _AVERAGE_OPERATION_CUE.search(asked):
        return False
    follow: list[str] = []
    for index, word in enumerate(asked_words):
        if word in ("average", "mean"):
            follow += [w for w in asked_words[index + 1:index + 4] if w not in _FUNCTION_WORDS][:2]
    follow = [f for f in follow if len(f) >= 4]
    if not follow:
        return False
    texts = [*(c["name"] for c in table["columns"]), *(p for c in table["columns"] for p in (c.get("header_path") or [])),
             *context, table.get("sheet") or "", Path(record["identity"]["file_name"]).stem.replace("_", " ")]
    printed: set[str] = set()
    for text in texts:
        for w in _words(str(text)):
            printed |= _forms(w)
    if not any(_forms(f) & printed for f in follow):
        return False
    joined = fold(" | ".join(str(t) for t in texts))
    if any(re.search(rf"\b(?:average|mean|avg)\b\W+(?:\w+\W+){{0,3}}{re.escape(f)}", joined) for f in follow):
        return True
    names = {fold(c) for c in (getattr(plan, "columns", None) or [getattr(plan, "column", None)]) if c}
    ids = {c["id"] for c in table["columns"] if fold(c["name"]) in names or fold((c.get("header_path") or [""])[-1]) in names}
    cells = [cell_text(c).strip() for r in table["rows"] for c in r["cells"] if c["column_id"] in ids and cell_text(c).strip()]
    return bool(cells) and all(t.endswith("%") for t in cells)


def _measure_columns(plan: Plan) -> list[str]:
    if isinstance(plan, Pairwise):
        return [plan.left.column, plan.right.column]
    if isinstance(plan, (Lookup, Select, RowAggregate, ColumnsSum, ExtremumLookup)):
        return list(plan.columns)
    return [plan.column] if plan.column else []


_YYYYMM_RE = re.compile(r"^(\d{4})[-/ ]?(\d{2})$")


def _month_in_question(value: str, asked: str) -> bool:
    """A stored year-month key ("201601", "2016-01") is the month and year the question names ("January 2016")."""
    found = _YYYYMM_RE.match(value.strip())
    if not found or not 1 <= int(found.group(2)) <= 12:
        return False
    year, month = found.group(1), int(found.group(2))
    name = _MONTHS[month - 1]
    short = name[:3]
    return bool(re.search(rf"(?<![a-z]){short}[a-z]*\.?,?\s+(?:\d{{1,2}}(?:st|nd|rd|th)?,?\s+)?{year}\b", asked)
                or re.search(rf"\b{year}[-/]{month:02d}\b|\b{month:02d}/{year}\b", asked))


def _grounded(value: str, asked: str, asked_words: list[str], amounts: set, table: dict | None = None, min_run: int | None = None,
              shared_words_in: list[str] | None = None, dates: bool = False) -> bool:
    """A filter value comes from the question: as written, as a number the question states, or word for word
    (a row label "Parent / Label" is grounded when each part is). A stored label's accounting prefix ("Equals:") is
    not required in the question. With `table`, a "Block / Label" value whose label is in the question and whose
    block heading is only partly repeated is grounded when `block_row` singles that one row out."""
    folded = fold(value)
    parsed = parse_amount(value)
    if _contains(asked, folded) or (parsed and parsed[0] in amounts):
        return True
    if dates and _month_in_question(value, asked):
        return True
    parts = [p for p in (strip_accounting_prefix(x.strip()) for x in value.split(" / ")) if p.strip(" :")]
    if not parts:
        return False
    *parents, label = parts
    if _phrase_in(label, asked_words) and all(
        _phrase_in(p, asked_words) or _phrase_in(_without_period_kind(p), asked_words) for p in parents
    ):
        return True
    if table is not None and block_row(value, asked_words, table, min_run) is not None:
        return True
    return shared_words_in is not None and (
        _shared_type_words(value, asked_words, shared_words_in) or _unique_completion(value, asked_words, shared_words_in))


# Words that only say what kind of period a section heading is ("Year 2025", "Fiscal 2023"): the question's own
# "2025" grounds such a parent without repeating the kind word. Applied to the parent parts of a "Parent / Label" value.
_PERIOD_KIND = frozenset({"year", "fiscal", "calendar"})


def _without_period_kind(part: str) -> str:
    kept = [w for w in part.split() if fold(w) not in _PERIOD_KIND]
    return " ".join(kept) if kept and any(ch.isdigit() for ch in " ".join(kept)) else part


_CONDITION_WORDS_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(w) for w, _ in _DIRECTIONS) + r"|between|within|up to|zero|one|two|three|four|five|six|seven|"
    r"eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|hundred|thousand|million|billion|half|dozen)\b"
)


def _normalize_sides(plan: Pairwise, question: str, table: dict | None) -> tuple[Plan, list[dict]]:
    """The same rule for the two sides of a difference or comparison: a side that also filters on the column it reads, by a
    value the question never states, is guessing the answer (the planner copied a figure out of the table). The guess is
    dropped and recorded; a side with no other condition left is not changed, so the grounding check refuses it as before."""
    asked, asked_words, amounts = fold(question), _words(question), _amounts(question)
    # no condition-word exemption here: a side reads ONE cell, so a condition on the very column it reads, by a value the question
    # does not state, cannot be the user's ("between Q1 and Q4" is a range of periods, not a threshold)
    sides, dropped = {}, []
    for name in ("left", "right"):
        side = getattr(plan, name)
        kept, gone = [], []
        for item in side.filters:
            if item.op == "eq" and fold(item.column) == fold(side.column) and not _grounded(item.value, asked, asked_words, amounts, table):
                gone.append({"action": "dropped_filter_on_output_column", "column": item.column, "op": item.op, "value": item.value,
                             "side": name, "reason": "the value is not in the question and its column is the one read"})
            else:
                kept.append(item)
        if gone and kept:
            sides[name] = side.model_copy(update={"filters": kept})
            dropped += gone
    return (plan.model_copy(update=sides), dropped) if dropped else (plan, [])


def normalize_plan(plan: Plan, question: str, table: dict | None = None) -> tuple[Plan, list[dict]]:
    """Drop a model-guessed answer from a lookup/filter plan, before validation.

    A filter on one of the plan's own OUTPUT columns whose value the question does not state is the planner's guess
    at the answer, not a condition of the user's ("Nov. percent change = 0.4" when the question asks for that
    percent change). It is removed and recorded. A grounded filter on an output column (the user really names the
    value) stays, and so does every filter on any other column: those still meet the unchanged grounding check, so an
    invented value for another column is refused as before. If no filter is left the plan is returned with an empty
    filter list; the caller refuses it (a lookup needs at least one condition)."""
    if isinstance(plan, Pairwise):
        return _normalize_sides(plan, question, table)
    if plan.operation != "lookup":
        return plan, []  # a filter (many rows) could lose a real condition; only a single-row lookup is normalized
    asked, asked_words, amounts = fold(question), _words(question), _amounts(question)
    if _CONDITION_WORDS_RE.search(asked):
        return plan, []  # the question states a threshold or a spelled-out amount: a filter may be a real constraint
    outputs = {fold(c) for c in plan.columns}
    kept, dropped = [], []
    for item in plan.filters:
        if item.op == "eq" and fold(item.column) in outputs and not _grounded(item.value, asked, asked_words, amounts, table):
            dropped.append({"action": "dropped_filter_on_output_column", "column": item.column, "op": item.op,
                            "value": item.value, "reason": "the value is not in the question and its column is requested"})
        else:
            kept.append(item)
    if not dropped:
        return plan, []
    return plan.model_copy(update={"filters": kept}), dropped


def _header_text(plan: Plan, table: dict) -> str:
    """Names and heading paths of the columns the plan uses."""
    wanted = {fold(c) for c in plan_columns(plan)}
    found: list[str] = []
    for column in table["columns"]:
        path = column.get("header_path") or []
        if fold(column["name"]) in wanted or (path and fold(path[-1]) in wanted):
            found += [fold(column["name"]), *(fold(p) for p in path)]
    return " | ".join(found)


def _numeric_roles(question: str, names: list[str]) -> list[tuple[str, str, str]]:
    """``(token, role, month)`` for each number (`month` only for the day of a month) in the question: limit, document, temporal, threshold, identifier or
    quantity. The rules are general and look only at the words around the number."""
    roles: list[tuple[str, str, str]] = []
    lowered = question.lower()
    name_words = {w for n in names for w in _words(n)}
    for match in _NUMBERED_RE.finditer(question):
        token = match.group(0).rstrip(".,'’").lstrip(",.")
        if not token:
            continue
        before, after = lowered[: match.start()], lowered[match.end():]
        core = re.search(r"\d[\d,.]*\d|\d", token)
        digits = core.group(0).replace(",", "") if core else token
        prev = re.search(r"([^\s]+)\s*$", question[: match.start()])
        prev_word = prev.group(1) if prev else ""
        prev_clean = prev_word.strip("(\"'“,.:;").lower()
        if _LIMIT_BEFORE.search(before) and not _TIME_AFTER.match(after) or _LIMIT_AFTER.match(after) and token.isdigit() and len(token) <= 3:
            roles.append((token, "limit", ""))
        elif prev_clean in _STRUCTURAL or (
            re.fullmatch(r"[A-Z]{2,}", prev_word.strip("(\"'“,.:;")) and prev_clean not in _CURRENCY_WORDS
            and not re.fullmatch(r"(?:1\d|2\d)\d{2}", token)
        ) or token.startswith("#"):
            roles.append((token, "document", ""))
        elif re.fullmatch(r"[Qq]\d", token) or re.fullmatch(r"\d{4}-\d{2}(?:-\d{2})?|\d{1,2}/\d{1,2}/\d{2,4}", token) or re.fullmatch(
            rf"{_MONTH_RE}", prev_clean
        ) and token.isdigit() and len(token) <= 2 or re.match(rf"\s*{_MONTH_RE}\b", after) and token.isdigit() and len(token) <= 2:
            month = prev_clean if re.fullmatch(_MONTH_RE, prev_clean) else (re.match(rf"\s*({_MONTH_RE})", after) or [""])[0].strip()
            roles.append((token, "temporal", month[:3]))
        elif any(re.search(rf"\b{re.escape(w)}\s+(?:\S+\s+)?$", before) for w, _ in _DIRECTIONS):
            roles.append((token, "threshold", ""))
        elif re.fullmatch(r"(?:1\d|2\d)\d{2}", token):
            roles.append((token, "temporal", ""))
        elif re.search(r"[A-Za-z]", token) and re.fullmatch(r"\d+[A-Z][A-Za-z&]*|[A-Za-z&]+\d+[A-Za-z]*", token):
            roles.append((token, "identifier", ""))
        elif "&" in prev_word or (
            prev_word[:1].isupper() and prev_clean not in name_words and token.isdigit() and before.strip()
            and not re.search(r"[.?!]\s*$", before)
        ):
            roles.append((token, "identifier", ""))
        elif len(digits) >= 3 and any(digits in n for n in names) and not any(
            after.lstrip().startswith(u) for u in _STOP_AFTER
        ):
            roles.append((token, "identifier", ""))
        else:
            roles.append((token, "quantity", ""))
    return roles


def _temporal_found(token: str, month: str, headers: str, filters_text: str, names_text: str, context_text: str = "",
                    suffix_ok: bool = False) -> bool:
    word = fold(token)
    if re.fullmatch(r"\d{1,2}", word):  # a day of the month: "July 1" in the headings, a filter value or the table's printed caption
        mon = re.escape(month) + r"[a-z]*\.?" if month else _MONTH_RE
        pattern = rf"\b{mon}\s*{word}\b|\b{word}\s*{mon}"
        return any(re.search(pattern, text) for text in (headers, filters_text, context_text))
    if suffix_ok and re.fullmatch(r"(?:1\d|2\d)\d{2}", word):  # a year heading with one period-status letter: "2026F", "2025E", "2024P"
        return any(
            _contains(text, word) or word in re.split(r"[\W_]+", text)
            or any(re.fullmatch(rf"{word}[a-z]", t) for t in re.split(r"[\W_]+", text))
            for text in (headers, filters_text, names_text)
        ) or any(re.fullmatch(rf"{word}[-/ ]?\d{{2}}", t.strip()) for t in filters_text.split(" | "))  # year-month key "201601"
    return any(_contains(text, word) or word in re.split(r"[\W_]+", text) for text in (headers, filters_text, names_text))


def _stored_blocks(plan: Plan, asked_words: list[str], table: dict) -> str:
    """The block headings (parents) of the rows the plan's "Block / Label" filter values name, as folded text."""
    found: list[str] = []
    for item in plan_filters(plan):
        for text in item.texts:
            row = block_row(text, asked_words, table) if " / " in text else None
            if row is not None:
                found += [fold(p) for r, parents, _ in _labelled_rows(table) if r is row for p in parents]
    return " | ".join(found)


_YEAR_RE = r"(?<!\d)(?:19|20)\d{2}(?!\d)"


def _year_established(word: str, headers: str, filters_text: str, names_text: str, context_text: str, row_text: str, inherited: str = "") -> bool:
    """A year the selected document, table caption or selected row states establishes it (a plan filter is not needed):
    "fy2024" in a file name, "June 30, 2024" in the printed caption, "2026 Feb-Dec" in the selected row."""
    if not re.fullmatch(r"(?:19|20)\d{2}", word):
        return False
    return any(re.search(rf"(?<!\d){word}(?!\d)", t) for t in (headers, filters_text, names_text, context_text, row_text, inherited) if t)


def _year_conflict(word: str, headers: str, filters_text: str, row_text: str, inherited: str = "") -> str:
    """Document-level metadata says the year, but the selected row (or the plan's own headings and filters) states a
    different one and not this one: the metadata and the cell disagree, so the period is not established."""
    if re.search(rf"(?<!\d){word}(?!\d)", " | ".join((headers, filters_text, row_text, inherited))):
        return ""
    other = sorted(set(re.findall(_YEAR_RE, row_text)) - {word})
    return ", ".join(other)


def caption_text(lines: Iterable[str], table: dict) -> str:
    """The printed lines about a table (title, caption, notes) without its own heading row: "Item | 2025 | 2026F" lists every
    column's heading, so a year there is not stated for the columns a plan did not choose."""
    names = {fold(" ".join(str(c["name"]).split())) for c in table["columns"]} | {
        fold(" ".join(str(p).split())) for c in table["columns"] for p in c.get("header_path") or []}
    kept = []
    for line in lines:
        parts = [fold(" ".join(p.split())) for p in str(line).strip("| ").split("|") if p.strip()]
        if (len(parts) >= 2 and sum(p in names for p in parts) * 2 >= len(parts)) or fold(" ".join(str(line).split())) in names:
            continue  # a heading row of this table, or one column's heading on its own
        kept.append(fold(line))
    return " | ".join(kept)


def inherited_years(plan: Plan, table: dict) -> str:
    """Years a column heading carries by position: in a heading row such as "2026 May r | June r | July r", the year printed on the
    first column of a run states the period of the columns after it until another year is printed. Only the plan's own chosen
    columns are read, and only the nearest year-bearing heading to the left of each."""
    by_name = {" ".join(str(c["name"]).split()).casefold(): i for i, c in enumerate(table["columns"])}
    found: list[str] = []
    for name in plan_columns(plan):
        i = by_name.get(" ".join(name.split()).casefold())
        if i is None:
            continue
        for j in range(i - 1, -1, -1):
            hit = re.search(_YEAR_RE, str(table["columns"][j]["name"]))
            if hit:
                found.append(hit.group(0))
                break
            if j < i - 14:
                break
    return " ".join(dict.fromkeys(found))


def selected_row_text(plan: Plan, table: dict) -> str:
    """Folded text of the non-numeric cells of the rows the plan's equality filters pick out (cell-level period evidence)."""
    if isinstance(plan, GroupBy):  # the groups are the rows' own labels (every month of the table): they carry the period
        column = next((c for c in table["columns"] if fold(plan.group_by) in (fold(c["name"]), fold((c["header_path"] or [""])[-1]))), None)
        if column is not None:
            labels = {" ".join(cell_text(c).split()) for r in table["rows"] for c in r["cells"] if c["column_id"] == column["id"]}
            return fold(" | ".join(sorted(x for x in labels if x)))
    wanted = [fold(" ".join(t.split())) for f in plan_filters(plan) if f.op in ("eq", "in") for t in f.texts]
    if not wanted:
        return ""
    out = []
    for row in table["rows"]:
        texts = [" ".join(cell_text(c).split()) for c in row["cells"]]
        folded = [fold(t) for t in texts]
        if all(any(w == f or w.endswith(" / " + f) for f in folded) for w in wanted[:1]):
            out += [t for t in texts if t and not re.fullmatch(r"[-+$(),.\d\s%]+", t)]
    return fold(" | ".join(out))


def bind_value(text: str, item, question: str, table: dict, needed: tuple[str, ...] = ()):
    """The source-backed binding for a filter value the literal rule did not ground (see `bindings.justify`)."""
    from docket.intelligence.tables import bindings

    siblings = tuple(t for t in item.texts if t != text)
    return bindings.justify(text, item.column, question, table, op=item.op, siblings=siblings, needed=needed)


_CODE_TOKEN_RE = re.compile(r"^[A-Za-z]{1,6}[-/_](\d+)$")


def numeric_constraints(
    question: str, names: list[str], headers: str, filters: list, names_text: str, context_text: str = "",
    relaxed: bool = False, row_text: str = "", inherited: str = "", row_years: frozenset[str] = frozenset(),
    consumed: frozenset = frozenset(),
) -> None:
    """Every number the question states, judged by its role, is carried by the plan's filters, the chosen columns'
    headings, the file or sheet name or (for the day of a month) the table's own printed caption.
    Raises `Refusal("plan_mismatch" | "unsupported")`. `filters` and `headers` may be the union over several parts."""
    used = [fold(t) for f in filters for t in f.texts]
    used_amounts = {p[0] for p in (parse_amount(t) for f in filters for t in f.texts) if p} | set(consumed)
    filters_text = " | ".join(used)

    def mismatch(message: str) -> None:
        raise Refusal("plan_mismatch", message)

    for token, role, month in _numeric_roles(question, names):
        word = fold(token)
        parsed = parse_amount(token)
        if role == "limit":
            raise Refusal("unsupported", f"the question asks for a limited number of results ({token}), "
                                         "which the supported operations cannot express")
        if role in ("document", "identifier"):
            continue
        if any(_contains(v, word) for v in used) or (parsed and parsed[0] in used_amounts):
            continue
        code = _CODE_TOKEN_RE.match(token)
        if relaxed and code and any(_contains(v, code.group(1)) for v in used):
            continue  # "GS-13": the table's own Grade column holds "13"; the letters are the label, the number the value
        if relaxed and re.fullmatch(r"(?:19|20)\d{2}\s*[-\u2013]\s*(?:19|20)?\d{2,4}", token) and re.sub(r"[\s\u2013]", "", word).replace("\u2013", "-") in re.sub(
            r"[\s\u2013]", "", " ".join((headers, filters_text))
        ):
            continue  # a printed range ("1972-2025") whose heading the extraction spaced ("1972- 2025 ave.")
        if relaxed and re.fullmatch(r"[A-Za-z]{1,3}\.\d{1,3}", token) and any(
            token.replace(".", "").lower() in re.sub(r"[\W_]+", "", n.lower()) for n in names
        ):
            continue  # a release code ("G.17") that the selected file's own name carries ("fed_g17_..."): it scopes the document
        if role == "temporal":
            if row_years and re.fullmatch(r"(?:19|20)\d{2}", word):  # the selected month rows have known calendar years
                if word not in row_years or not row_years <= periods.asked_years(question):
                    mismatch(f"the period {token!r} is not the one of the selected rows ({', '.join(sorted(row_years))})")
                continue
            if not _temporal_found(token, month, headers, filters_text, names_text, context_text if relaxed else "", relaxed):
                if not (relaxed and _year_established(word, headers, filters_text, names_text, context_text, row_text, inherited)):
                    mismatch(f"the question mentions the period {token!r}, which the plan does not use")
                if relaxed and _year_conflict(word, headers, filters_text, row_text, inherited):
                    mismatch(f"the period {token!r} is only established by the document or caption, but the selected row states "
                             f"a different period ({_year_conflict(word, headers, filters_text, row_text, inherited)})")
            continue
        if role == "quantity" and any(_contains(n, word) or word in n.split() or word in re.split(r"[\W_]+", n)
                                      for n in names):
            continue
        mismatch(f"the question mentions {token!r}, which the operation does not use")


_AVERAGE_INTENT = re.compile(r"\b(?:average|averaged|averages|mean|on average)\b")
_TOTAL_INTENT = re.compile(r"\b(?:total|totals|sum|combined|altogether|in total|overall|aggregate|together)\b")
_COUNT_OF_THINGS = re.compile(r"\b(?:total|overall|combined)\s+(?:number|count)\b|\bhow many\b")
_HIGH_INTENT = re.compile(r"\b(?:highest|largest|greatest|biggest|maximum|peak)\b")
_LOW_INTENT = re.compile(r"\b(?:lowest|smallest|minimum|fewest)\b")
def _date_pair(plan, table: dict) -> bool:
    """A difference whose two sides read a column that prints calendar dates (`units.read_date`)."""
    from docket.intelligence.tables.units import cell_text, read_date

    if not isinstance(plan, Pairwise) or plan.operation != "difference":
        return False
    for side in (plan.left, plan.right):
        column = next((c for c in table.get("columns", []) if fold(side.column) in (fold(c.get("name")), fold(c.get("id")))), None)
        if column is None:
            return False
        cells = [c for r in table.get("rows", []) for c in r["cells"] if c["column_id"] == column["id"] and cell_text(c).strip()]
        if not cells or sum(read_date(c) is not None for c in cells) * 2 < len(cells):
            return False
    return True


_READS = {"lookup", "filter", "difference", "compare"}  # reading a stored figure, or relating two, never contradicts a word
_INTENT_ALLOWED = {
    "average": _READS | {"average"},
    "total": _READS | {"sum"},
    "count": _READS | {"count", "sum"},
    "high": _READS | {"max"},
    "low": _READS | {"min"},
}


def operation_intent(question: str) -> str | None:
    """The one aggregate the question's own words ask for: "average", "total", "count", "high" or "low". None when it asks
    for none or for more than one (a "highest total" or an "average and total" is left to the other checks)."""
    asked = fold(question)
    found = [name for name, rule in (("average", _AVERAGE_INTENT), ("total", _TOTAL_INTENT), ("high", _HIGH_INTENT),
                                      ("low", _LOW_INTENT)) if rule.search(asked)]
    if _COUNT_OF_THINGS.search(asked) and found in ([], ["total"]):
        return "count"
    return found[0] if len(found) == 1 else None


_CHANGE_RE = re.compile(r"\b(?:chang(?:e|ed|es)|increas(?:e|ed|es)|decreas(?:e|ed|es)|grew|grow(?:th|n)?|fell|fall|rose|rise|drop(?:ped)?|went (?:up|down))\b")
_FROM_TO_RE = re.compile(r"\b(?:from|between)\b")


def _side_position(side, other, asked: str) -> int | None:
    """Where the question first names this side: the earliest position of any of its own words (period or entity words the
    other side does not share)."""
    own = {w for text in [side.column, *(v for f in side.filters for v in ([f.value] if f.value else (f.values or [])))] for w in _words(str(text))}
    shared = {w for text in [other.column, *(v for f in other.filters for v in ([f.value] if f.value else (f.values or [])))] for w in _words(str(text))}
    positions = [m.start() for w in own - shared if len(w) >= 2 for m in re.finditer(rf"\b{re.escape(w)}\b", asked)]
    return min(positions) if positions else None


def orient_change(plan: Plan, question: str) -> tuple[Plan, dict | None]:
    """Put the sides of a difference in the order the question's own words fix: a change "from A to B" is B minus A, so the
    side named second is the left one. Only the order changes, and it is recorded; when the order cannot be read from the
    words the plan is returned unchanged (and `check_change_direction` asserts nothing)."""
    try:
        check_change_direction(plan, question)
    except Refusal:
        swapped = plan.model_copy(update={"left": plan.right, "right": plan.left})
        return swapped, {"action": "difference_sides_ordered_by_the_question", "reason": "a change from the first period named to the second is the second minus the first"}
    return plan, None


def check_change_direction(plan: Plan, question: str) -> None:
    """A change "from A to B" (or "between A and B") is B minus A. A difference plan reads left minus right, so its left side
    must be the one the question names second. When the question names no change, or the order of the sides cannot be read from
    its words, nothing is asserted."""
    if not isinstance(plan, Pairwise) or plan.operation != "difference":
        return
    asked = fold(question)
    if not (_CHANGE_RE.search(asked) and _FROM_TO_RE.search(asked)):
        return
    left, right = _side_position(plan.left, plan.right, asked), _side_position(plan.right, plan.left, asked)
    if left is None or right is None or left == right:
        return
    if left < right:  # left minus right, where the question names left first: the earlier minus the later
        raise Refusal("plan_mismatch", "the question asks for the change from the first period named to the second, "
                      "but the plan subtracts the later from the earlier", operation_intent="change_direction")


def check_operation_intent(plan: Plan, question: str) -> None:
    """Refuse a plan whose aggregate is not the one the question asks for, even though it is structurally valid and its
    arithmetic is right: "total admissions" answered with an average. A stored figure read by `lookup` or `filter` is always
    allowed (a published total), as is a difference or comparison of two figures."""
    intent = operation_intent(question)
    if intent is None:
        return
    operation = (plan.aggregate if isinstance(plan, GroupBy) else "sum" if isinstance(plan, ColumnsSum)
                 else plan.pick if isinstance(plan, ExtremumLookup) else plan.operation.removeprefix("row_"))
    stored = {"average": r"\b(?:avg|average|mean)", "total": r"\b(?:total|sum)"}.get(intent)
    if stored and any(re.search(stored, fold(c).replace("_", " ")) for c in plan_columns(plan)):
        return  # the column itself is the stored measure the question names ("avg_stay_days"): its max or min is still that measure
    if operation not in _INTENT_ALLOWED[intent]:
        raise Refusal("plan_mismatch", f"the question asks for the {intent if intent in ('average', 'total', 'count') else 'highest' if intent == 'high' else 'lowest'} "
                      f"figure, not {'an' if operation == 'average' else 'a'} {operation}", operation_intent=intent)


_EXTREMUM_HEAD_RE = re.compile(r"\b(?:what|which|how much|how many)\b(?:\s+(?:was|were|is|are|did|does|do))?\s+(?:the\s+)?(.+?)\s+of\s+(?:the|that|this)\b")


def check_extremum_output(plan: ExtremumLookup, question: str, table: dict, context: tuple[str, ...] = ()) -> None:
    """An extremum lookup must return the measure the question asks for, not the row's name or the ranking column.
    (1) An output column that is the table's label column only names the row: the answer would be the store, not its figures.
    (2) When the question phrases the measure as "the <measure> of the <row> with the ..." the measure's words must appear in
    an output column's heading or in the table's own caption; otherwise the figure asked for is in another table (or nowhere)
    and the plan answers a different question."""
    from docket.intelligence.tables import relevance

    by_name = {fold(c["name"]): c for c in table["columns"]}
    outputs = [by_name.get(fold(n)) for n in plan.columns]
    if any(c is not None and is_label_column(c) for c in outputs):
        raise Refusal("plan_mismatch", "the plan returns only the row's label, not a measure of that row", operation_intent="extremum_output")
    found = _EXTREMUM_HEAD_RE.search(fold(question))
    if not found:
        return
    asked = relevance.question_stems(found.group(1))
    if not asked:
        return
    mine: set[str] = set()
    for c in outputs:
        if c is not None:
            mine |= relevance.heading_stems({"columns": [c]})
    mine |= relevance.caption_stems(table, tuple(context))
    if not asked & mine:
        raise Refusal("plan_mismatch", f"the question asks for {found.group(1)!r}, which is not among the columns the plan returns "
                      f"({', '.join(plan.columns)}) or the table's caption", operation_intent="extremum_output")


def check_plan(plan: Plan, question: str, record: dict, table: dict, **options) -> None:
    """Before execution: `Refusal("plan_mismatch" | "unsupported")`. The more specific checks run first; the operation the
    question asks for is checked last, so a refusal that names the exact problem is never replaced by a general one."""
    _check_plan(plan, question, record, table, **options)
    check_operation_intent(plan, question)
    check_change_direction(plan, question)
    from docket.intelligence.tables import agreement

    agreement.check(plan, question, table, context=tuple(options.get("context") or ()))


def _check_plan(
    plan: Plan, question: str, record: dict, table: dict, *, wide_superlatives: bool = False,
    context: tuple[str, ...] = (), heading_min_run: int | None = None, source_grounding: bool = False,
    derived_columns: frozenset[str] = frozenset(), relaxed: bool = False, bindings: list | None = None,
    period_binding: bool = False, temporal_normalization: bool = False,
) -> None:
    """Before execution: `Refusal("plan_mismatch" | "unsupported")`. `bindings` (relaxed only) receives, for each filter value
    justified by a source-backed rule instead of the question's own words, the rule and the source that supports it. `context`: lines printed with the table
    (its caption), used only to recognise a stored measure such as "percent change"."""
    check_entity_plan(question, table, plan_filters(plan))  # Independent of selected row IDs.
    asked = fold(question)
    asked_words = _words(question)
    operation = plan.operation.removeprefix("row_")  # an aggregate across columns is judged like the same aggregate down a column
    if isinstance(plan, GroupBy):  # a grouped pick is judged by what it picks: the highest or lowest group of the aggregate
        operation = plan.pick if plan.pick != "all" else plan.aggregate
    elif isinstance(plan, ColumnsSum):
        operation = "sum"
    elif isinstance(plan, ExtremumLookup):  # judged by the extreme it picks (the figures it then reads are stored, not computed)
        operation = plan.pick
    filters = plan_filters(plan)
    names = _names(record, table)
    headers = _header_text(plan, table)

    def mismatch(message: str, **details: object) -> None:
        raise Refusal("plan_mismatch", message, **details)

    if _UNSUPPORTED_RE.search(asked):
        raise Refusal("unsupported", "the question asks for a calculation that is not supported")
    if isinstance(plan, ExtremumLookup):
        check_extremum_output(plan, question, table, context)
    if temporal_normalization:
        from docket.intelligence.tables.temporal import validate_source_year

        validate_source_year(question, record, table, [v for f in filters for v in f.texts])
    if period_binding and periods.scenario_conflicts(question, record, table):
        mismatch(f"the selected table holds {periods.scenario(record, table)} figures, which the question does not ask for")
    if period_binding and periods.other_document_named(question, record, table):
        mismatch("the question also asks about a written document, which this table does not hold")
    if period_binding and not isinstance(plan, Pairwise) and periods.range_stated(question) and any(
        f.op == "eq" and periods.is_month(t) for f in filters for t in f.texts
    ):
        mismatch("the question asks for a range of months and the plan reads one of them")
    if period_binding:
        wrong = periods.pair_conflict(question, record, table, [t for f in filters if f.op in ("eq", "in") for t in f.texts])
        sides = [plan.left, plan.right] if isinstance(plan, Pairwise) else []
        for side in sides:
            wrong = wrong or periods.pair_conflict(question, record, table, [t for f in side.filters if f.op in ("eq", "in") for t in f.texts])
        if wrong:
            mismatch(f"the plan reads {wrong}, which is not the month and year asked")
    for found in _HEADING_CALC_RE.finditer(asked):
        phrase = found.group(0).replace("percentage", "percent")
        if relaxed and phrase in ("percent of", "per cent of") and percent_base(plan, question) is not None:
            continue  # a difference expressed as a share of one named operand: derived by code after execution
        stored_text = " | ".join([headers, _stored_blocks(plan, asked_words, table), *(fold(c) for c in context)])
        stored = (operation in ("lookup", "filter") or isinstance(plan, ExtremumLookup)) and phrase in stored_text.replace("percentage", "percent")
        if not stored or _COMPUTE_RE.search(asked):
            raise Refusal("unsupported", "the question asks for a calculation that is not supported")
    amounts = _amounts(question)
    consumed_numbers: set = set()
    date_pair = _date_pair(plan, table)  # "how many days after A is B": "after" relates two dated rows, it is not a comparison filter
    for item in filters:
        if period_binding and item.op == "in" and periods.month_list_incomplete(item.texts, question, periods.fiscal_start_of(record)):
            mismatch("the months listed are not exactly the months asked for", ungrounded=[item.column, ",".join(item.texts), item.op])
        for text in item.texts:
            value = fold(text)
            if fold(item.column) in derived_columns:
                pass  # a value taken from the table as one of several alternatives (see TableQuery._category_alternatives)
            elif period_binding and periods.row_label_grounded(text, question, tuple(item.texts)):
                pass
            elif temporal_normalization and (periods.list_bound(item.texts, question) if item.op == "in" else False):
                pass  # every month of the named year (or quarter, half year, range), listed in full
            elif temporal_normalization and _temporal_grounded(text, question, _file_years(record, table)):
                pass
            elif not _grounded(text, asked, asked_words, amounts, table, heading_min_run,
                               _column_values(table, item.column) if source_grounding else None, relaxed):
                bound = bind_value(text, item, question, table, tuple(plan_columns(plan))) if relaxed else None
                if bound is None:
                    if temporal_normalization:
                        status, why = periods.bind_period(text, question, _file_years(record, table))
                        if status in ("contradictory", "ambiguous"):
                            mismatch(why, ungrounded=[item.column, text, item.op], period_status=status)
                    mismatch(f"the filter value {text!r} is not in the question", ungrounded=[item.column, text, item.op])
                if bindings is not None:
                    bindings.append(bound.to_record())
                consumed_numbers.update(bound.numbers)
            for candidate in dict.fromkeys([value, fold(text.split(" / ")[-1].strip(" :"))]):
                hit = False
                for words, expected in _DIRECTIONS:
                    if re.search(rf"\b{words}\s+(?:\S+\s+)?{re.escape(candidate)}(?!\w)", asked):
                        hit = True
                        if item.op != expected and not date_pair:
                            mismatch(f"the question says {words!r} {text!r}, the plan does not")
                        break
                if hit:
                    break
    names_text = " | ".join(  # a period in the file or sheet name scopes the whole table
        fold(x) for x in (record["identity"]["file_name"], Path(record["identity"]["file_name"]).stem,
                          table.get("sheet") or "") if x)
    used = [fold(t) for f in filters for t in f.texts]
    if isinstance(plan, GroupBy):  # the table's own group labels (every month it holds) are what the plan reads
        labels = [t for t in (selected_row_text(plan, table).split(" | ")) if t][:400]
        filters = [*filters, SimpleNamespace(texts=labels, op="label")]
    numeric_constraints(question, names, headers, filters, names_text, caption_text(context, table), relaxed,
                        row_text=selected_row_text(plan, table) if relaxed else "",
                        inherited=inherited_years(plan, table) if relaxed else "",
                        row_years=frozenset(periods.period_years(record, table, [t for f in filters if f.op in ("eq", "in")
                                                                                for t in f.texts])) if period_binding else frozenset(),
                        consumed=frozenset(consumed_numbers))
    both = [m.span() for m in _BOTH_SIDES_RE.finditer(asked)] if relaxed else []
    negations = [m for m in _NEGATION_RE.finditer(asked)
                 if not any(a <= m.start() < b for a, b in both)
                 and not any(" ".join(_words(asked[m.start():])[:3]) in " ".join(_words(v)) for v in used)]
    if negations and not any(f.op == "ne" for f in filters):
        mismatch("the question excludes something and the plan does not")
    columns = " ".join(fold(c) for c in plan_columns(plan))
    if _AVERAGE_RE.search(asked) and operation != "average" and not _AVERAGE_COLUMN_RE.search(columns) and not (
        source_grounding and operation != "sum" and _average_measure_named(asked_words, _measure_columns(plan))
    ) and not (relaxed and _average_modifies_measure(asked, asked_words, operation, table, record, context, plan)):
        mismatch("the question asks for an average")
    if operation == "average" and not _AVERAGE_RE.search(asked):
        mismatch("the question does not ask for an average")
    highest, lowest = bool(_HIGHEST_RE.search(asked)), bool(_LOWEST_RE.search(asked))
    if wide_superlatives or isinstance(plan, (GroupBy, ExtremumLookup)):
        highest, lowest = highest or bool(_HIGHEST_WIDE_RE.search(asked)), lowest or bool(_LOWEST_WIDE_RE.search(asked))
    if isinstance(plan, ExtremumLookup):  # the superlative names which end of the column ranks the row (see EXTREMUM_HIGH/LOW)
        highest, lowest = highest or bool(EXTREMUM_HIGH_RE.search(asked)), lowest or bool(EXTREMUM_LOW_RE.search(asked))
    if isinstance(plan, GroupBy):  # "which month had the most": the superlative names the group to pick
        highest = highest or bool(re.search(r"\b(?:the|had|has|have|with) most\b", asked))
    if not highest and not lowest and _HIGHEST_PICK.search(asked):  # INT-07: "which month had the most / busiest ..."
        highest = True
    if operation == "max" and (lowest or not highest):
        mismatch("the question does not ask for the highest value")
    if operation == "min" and (highest or not lowest):
        mismatch("the question does not ask for the lowest value")
    if (highest or lowest) and operation not in ("min", "max", "compare") and not (
        _HIGHEST_RE.search(columns) or _LOWEST_RE.search(columns)
    ):
        mismatch("the question asks for a highest or lowest value")
    if _DIFFERENCE_RE.search(asked) and operation not in ("difference", "compare"):
        mismatch("the question asks for a difference between two values")


def _file_years(record: dict, table: dict) -> frozenset[str]:
    """The one calendar year the file establishes for its own rows, if any (a complete period column, no other year)."""
    return frozenset(periods.coverage_year(record, table))


def _temporal_grounded(value: str, question: str, file_years: frozenset[str] = frozenset()) -> bool:
    """The plan's period value is the period the question asks for: the same month and year in another format, or a month
    whose year the question or the file establishes. A different month, a different year, or a month with several possible
    years is not grounded."""
    from docket.intelligence.tables.temporal import equivalent

    status, _ = periods.bind_period(value, question, file_years)
    if status in ("exact", "contextual"):
        return True
    if status in ("contradictory", "ambiguous"):
        return False
    return equivalent(value, question)


def check_result(result: OperationResult, question: str, record: dict, table: dict, *, absence_guard: bool = False,
                 also_used: str = "") -> None:
    """After execution: nothing the question names was left out, and any
    currency it names is the result's."""
    check_entity_result(question, table, result.row_ids)
    if result.operation.removeprefix("row_") in ("sum", "average") and len(result.row_ids) > 1:
        totals = periods.aggregate_rows(table)
        chosen = set(result.row_ids)
        if chosen & totals and chosen - totals:
            raise Refusal("plan_mismatch", "the rows include a printed total as well as the rows it totals; adding them would count them twice")
    if result.operation.removeprefix("row_") in ("sum", "average", "max", "min", "count", "group") and len(result.row_ids) > 2:
        from docket.intelligence.tables import totals as _totals

        found = {r["id"] for r, _why in _totals.printed_totals(table, plan_columns(result.plan))}
        chosen = set(result.row_ids)
        if chosen & found and chosen - found:
            raise Refusal("plan_mismatch", "the rows include a printed total as well as the rows it totals; "
                                           "counting them together would double count (or make the total the extreme)")
    asked = fold(question)
    stated = {code for word, code in _CURRENCY_WORDS.items()
              if (word in asked if not word.isalpha() else _contains(asked, word))}
    held = {part for o in result.operands if o.unit for part in o.unit.split()} | set((result.unit or "").split())
    if stated and held & set(_CURRENCY_WORDS.values()) and not stated & held:
        raise Refusal("plan_mismatch", f"the question asks about {', '.join(sorted(stated))}")
    filters = plan_filters(result.plan)
    used = " | ".join([*(fold(t) for f in filters for t in f.texts), *([also_used] if also_used else [])])  # also_used: what the other parts of a combined plan select
    names = " | ".join(_names(record, table))
    rows = [r for r in table["rows"] if r["id"] in set(result.row_ids)]
    if absence_guard and result.operation == "lookup" and all(not (o.original or "").strip() for o in result.operands):
        # A blank cell is stated as "empty" only in a row that holds other values. A row whose only content is its own
        # label is a heading or group line: the table says nothing about its figure, and "empty" would be a claim the
        # evidence does not carry.
        for row in rows:
            filled = [c for c in row["cells"] if cell_text(c).strip()]
            if len(filled) <= 1:
                raise Refusal("unsupported", "the matched row is a heading with no values of its own, so the table does "
                                              "not state what this figure is")
    mentioned: dict[str, set[str]] = {}
    for row in table["rows"]:
        for cell in row["cells"]:
            value = fold(cell_text(cell))
            if (
                len(value) >= 3 and value not in _COMMON_VALUES and parse_amount(value) is None
                and _contains(asked, value) and not _contains(used, value) and not _contains(names, value)
            ):
                mentioned.setdefault(value, set()).add(cell["column_id"])
    for value, columns in mentioned.items():
        if not any(
            all(any(c["column_id"] == column and fold(cell_text(c)) == value for c in row["cells"]) for row in rows)
            for column in columns
        ):
            raise Refusal("plan_mismatch", f"the question mentions {value!r}, which the operation ignores")


def check_only_table(
    plan: Plan, question: str, chosen: tuple[str, dict, dict], records: dict[str, dict],
    preferred: frozenset[str] = frozenset(), captions=None, period_binding: bool = False,
) -> None:
    """Refuse when another table in scope could equally be meant and the
    question does not say which: `Refusal("ambiguous_table")`. `captions(version_id, table)`: the lines printed
    above a table, so that "Table 6" in the question singles out the table captioned "Table 6." """
    version_id, record, table = chosen
    filters = plan_filters(plan)
    head = (lambda name: periods.heading(fold(name))) if period_binding else fold
    wanted = {head(c) for c in plan_columns(plan)}

    def could_answer(other: dict) -> bool:
        held = {}
        for column in other["columns"]:
            for name in (column["name"], (column["header_path"] or [""])[-1]):
                held.setdefault(head(name), set()).add(column["id"])
        if not wanted <= set(held):
            return False
        def holds(f, text: str | None) -> bool:
            return any(
                c["column_id"] in held[head(f.column)] and (text is None or fold(cell_text(c)) == fold(text))
                for row in other["rows"] for c in row["cells"]
            )

        # an `in` filter names several rows: a table that lacks any of them cannot be the one meant
        return not filters or all(
            all(holds(f, t) for t in f.texts) if f.op in ("eq", "in") else holds(f, None) for f in filters
        )

    def named(other_record: dict, other: dict, other_version: str = "") -> int:
        asked = fold(question)
        stem = fold(Path(other_record["identity"]["file_name"]).stem)
        score = 2 if other_version in preferred else 0  # the file's name words are the question's (recovery)
        words = [w for w in re.split(r"[\W_]+", stem) if w]
        if _contains(asked, fold(other_record["identity"]["file_name"])) or _contains(asked, stem) or (
            words and all(_contains(asked, w) for w in words)
        ):
            score += 2
        sheet = fold(other.get("sheet") or "")
        if sheet and _contains(asked, sheet):
            score += 1
        # INT-04: a question that asks for the original or for the revised/amended figure prefers the file whose own name
        # says it is that version, and does not take the other one as equally meant (closed lexicon, file names only)
        wanted_version, file_version = select_as_of(question), file_version_kind(stem)
        if wanted_version and file_version:
            score += 2 if wanted_version == file_version else -2
        numbers = set(re.findall(r"\btable\s+(\d+)\b", asked))
        printed = set(re.findall(r"\btable\s+(\d+)\b", fold(" ".join(captions(other_version, other))))) if captions and numbers else set()
        if numbers and printed:
            score += 3 if numbers & printed else -10  # the question names a table number; this one is captioned with it or not
        return score

    mine = named(record, table, version_id)
    chosen_position = next(i for i, t in enumerate(record["tables"]) if t["id"] == table["id"])
    rivals = []
    rival_tables: list[tuple[str, dict, dict]] = []
    for other_version, other_record in records.items():
        # The same bytes stored twice hold the same table, not a rival to it.
        copy = (
            other_version != version_id
            and other_record["identity"]["content_hash"] == record["identity"]["content_hash"]
        )
        for position, other in enumerate(other_record["tables"]):
            if other["id"] == table["id"] or (copy and position == chosen_position):
                continue
            if period_binding:  # a table of another scenario or another year is not what the question could mean
                years = periods.period_years(other_record, other, [t for f in filters if f.op in ("eq", "in") for t in f.texts])
                asked_for = periods.asked_years(question)
                if periods.scenario_conflicts(question, other_record, other) or (years and asked_for and not years <= asked_for):
                    continue
            if could_answer(other) and named(other_record, other, other_version) >= mine:
                if captions is not None and discriminates(
                        question, measure_stems(table, captions(version_id, table)), measure_stems(other, captions(other_version, other))) > 0:
                    # the question's own words (its measure) are in this table's caption/headings and not in the rival's: the rival is not
                    # equally meant. When the words do not decide, or point the other way, the ambiguity stands.
                    continue
                rivals.append(other_record["identity"]["file_name"]
                              + (f" ({other['sheet']})" if other.get("sheet") else ""))
                rival_tables.append((other_version, other_record, other))
    if rivals:
        error = Refusal(
            "ambiguous_table",
            "more than one table could answer this (also " + ", ".join(sorted(set(rivals))[:4])
            + "); name the file or sheet",
        )
        error.rival_tables = rival_tables  # type: ignore[attr-defined]  # in scope and authorized: `records` is the caller's scope
        raise error


def _indent(text: str) -> int:
    return len(text) - len(text.lstrip(" \t"))


def _ancestors(table: dict) -> dict[str, tuple[dict, list[str]]]:
    """``row id -> (label cell's column, ancestor labels)`` read from the source's own indentation of the label column
    (a child line is printed further right than its section line). Nothing is inferred from the words."""
    column = _label_column(table)
    if column is None:
        return {}
    stack: list[tuple[int, str]] = []
    found: dict[str, tuple[dict, list[str]]] = {}
    for row in table["rows"]:
        cell = next((c for c in row["cells"] if c["column_id"] == column["id"]), None)
        raw = cell_text(cell)
        label = raw.strip()
        if not label:
            continue
        level = _indent(raw)
        while stack and stack[-1][0] >= level:
            stack.pop()
        found[row["id"]] = (column, [text for _, text in stack])
        stack.append((level, label))
    return found


def merge_parent_filters(plan: Plan, table: dict) -> tuple[Plan, list[dict]]:
    """A plan that filters the label column twice, with a section and a line under it ("Real estate" and
    "Commercial banks"), asks for ONE row: the line printed under that section. Bind the line to that row by identity
    and drop the section filter. Done only when exactly one row carries the line's label under an ancestor whose
    label is the section's value (or begins with it), the indentation being the source's own. Otherwise unchanged."""
    if isinstance(plan, Pairwise) or not getattr(plan, "filters", None) or len(plan.filters) < 2:
        return plan, []
    column = _label_column(table)
    if column is None:
        return plan, []
    same = [f for f in plan.filters if f.op == "eq" and f.value is not None and fold(f.column) == fold(column["name"]) and f.row_ids is None]
    if len(same) != 2:
        return plan, []
    owners = _ancestors(table)
    for child, parent in (same, same[::-1]):
        wanted_child, wanted_parent = _norm_part(child.value), _norm_part(parent.value)
        hits = []
        for row in table["rows"]:
            entry = owners.get(row["id"])
            if entry is None:
                continue
            cell = next((c for c in row["cells"] if c["column_id"] == entry[0]["id"]), None)
            if _norm_part(cell_text(cell)) != wanted_child:
                continue
            if any(a == wanted_parent or a.startswith(wanted_parent + " ")
                   for a in (_norm_part(x) for x in entry[1])):
                hits.append(row["id"])
        if len(hits) == 1:
            kept = [f.model_copy(update={"row_ids": hits}) if f is child else f for f in plan.filters if f is not parent]
            return plan.model_copy(update={"filters": kept}), [
                {"action": "bound_line_to_section_row", "column": child.column, "line": child.value, "section": parent.value}]
    return plan, []


_SUPERLATIVE_QUESTION = re.compile(
    r"\b(?:which|what|who)\b.{0,80}?\b(?:most|least|highest|lowest|largest|smallest|greatest|fewest|biggest|best|worst|"
    r"maximum|minimum|top|peak)\b|\b(?:highest|lowest|largest|smallest|greatest|fewest|biggest)\b.{0,60}?\b(?:was|were|is|are)\b", re.IGNORECASE | re.DOTALL)


def drop_invented_extremum_filters(plan: Plan, question: str, table: dict | None = None) -> tuple[Plan, list[dict]]:
    """INT-06: a "which month had the most ..." question asks for the extreme over EVERY row; a model that restricts a ``min``,
    ``max`` or ``group``-with-pick plan to rows the question never names (a guessed list of months, a guessed name) has
    invented a condition and would answer for the wrong subset. Such a filter (none of its values stated in the question) is
    dropped and recorded; a filter whose value the question states stays, and so does every filter of any other plan or
    question shape, which still meet the ordinary grounding checks."""
    extremum = (isinstance(plan, GroupBy) and plan.pick != "all") or getattr(plan, "operation", None) in ("min", "max")
    if not extremum or not getattr(plan, "filters", None) or not _SUPERLATIVE_QUESTION.search(question):
        return plan, []
    asked, words, amounts = fold(question), _words(question), _amounts(question)
    if _CONDITION_WORDS_RE.search(asked) and re.search(r"\b(?:between|within|up to)\b", asked):
        return plan, []  # the question states a range: a filter may be a real constraint
    kept, dropped = [], []
    for item in plan.filters:
        if item.op in ("eq", "in") and not any(_grounded(v, asked, words, amounts, table, dates=True) for v in item.texts):
            dropped.append({"action": "dropped_ungrounded_filter_on_extremum", "column": item.column, "op": item.op,
                            "value": item.shown, "reason": "the question names none of these values and asks for the extreme over all rows"})
        else:
            kept.append(item)
    if not dropped:
        return plan, []
    return plan.model_copy(update={"filters": kept}), dropped


_IDENTITY_HEAD_RE = re.compile(r"^\s*(?:which|who|whose)\b")


def identity_extremum(plan: Plan, question: str, table: dict) -> tuple[Plan, list[dict]]:
    """Q2 (deterministic, not yet model-verified). "Which bidder put forward the lowest price?" asks for the row's IDENTITY. An
    ``extremum_lookup`` that returns only the row-label column answers exactly that, but the engine (and `check_extremum_output`)
    refuse a label as the returned "measure". The same request is the plain ``min`` / ``max`` of the ranking column, whose answer
    already names the row it was read from. The rewrite applies only when ALL of these hold: every returned column is the label
    column; the question opens with which / who / whose; and it names no heading of a column other than the ranking and label
    columns (so no other measure is being asked for). "What were the sales of the store with the weakest growth" (label only,
    measure asked) is NOT rewritten and stays refused."""
    if not isinstance(plan, ExtremumLookup):
        return plan, []
    by_name = {fold(c["name"]): c for c in table["columns"]}
    outputs = [by_name.get(fold(n)) for n in plan.columns]
    if not outputs or any(c is None or not is_label_column(c) for c in outputs) or not _IDENTITY_HEAD_RE.search(fold(question)):
        return plan, []
    from docket.intelligence.tables import relevance

    asked = relevance.question_stems(question)
    shared = set()  # words of the ranking and label headings: naming them does not name another column
    for column in table["columns"]:
        if is_label_column(column) or fold(column["name"]) == fold(plan.by):
            shared |= relevance.heading_stems({"columns": [column]})
    for column in table["columns"]:
        if is_label_column(column) or fold(column["name"]) == fold(plan.by):
            continue
        if asked & (relevance.heading_stems({"columns": [column]}) - shared):
            return plan, []  # another column is named: its figure is part of the request
    rewritten = Aggregate(operation=plan.pick, table=plan.table, column=plan.by, filters=list(plan.filters))
    return rewritten, [{"action": "identity_extremum_as_min_max", "by": plan.by, "pick": plan.pick,
                        "reason": "the question asks which row holds the extreme; the extreme's own answer names the row"}]


def _column_known(table: dict, name: str) -> bool:
    wanted = fold(name)
    return any(name == c["id"] or wanted in (fold(c["name"]), fold((c.get("header_path") or [None])[-1])) for c in table["columns"])


def unknown_plan_columns(plan: Plan, table: dict) -> list[str]:
    """INT-07: the columns the plan names that the table does not have (what the engine would refuse as ``unknown_column``)."""
    names = list(plan_columns(plan))
    for f in plan_filters(plan):
        names.append(f.column)
    group = getattr(plan, "group_by", None)
    if group:
        names.append(group)
    return [n for n in dict.fromkeys(names) if n and not _column_known(table, n)]


def bind_value_columns(plan: Plan, table: dict) -> tuple[Plan, list[dict]]:
    """INT-07: a ``columns_sum`` whose every named "column" is absent from the table, and whose names are all VALUES of exactly
    one text column of it (Q1, Q2 are values of the column Quarter), is the equivalent sum over rows with an ``in`` filter on
    that column. Done only when the table has exactly one measure column, the plan has no ``in`` filter already, and the
    result is recorded under ``normalized``. Anything else is returned unchanged."""
    from docket.intelligence.tables.plan import Aggregate, Filter  # noqa: PLC0415

    if not isinstance(plan, ColumnsSum) or len(plan.columns) < 2 or any(_column_known(table, c) for c in plan.columns):
        return plan, []
    if any(f.op == "in" for f in plan.filters):
        return plan, []
    wanted = [fold(c).strip() for c in plan.columns]
    holders = []
    for index, column in enumerate(table["columns"]):
        texts = {fold(cell_text(r["cells"][index])).strip() for r in table["rows"] if index < len(r["cells"])}
        if all(w in texts for w in wanted):
            holders.append(column)
    if len(holders) != 1:
        return plan, []
    holder = holders[0]
    measures = []
    for index, column in enumerate(table["columns"]):
        if column is holder:
            continue
        cells = [cell_text(r["cells"][index]).strip() for r in table["rows"] if index < len(r["cells"])]
        cells = [c for c in cells if c]
        if cells and all(parse_amount(c) for c in cells) and not all(re.fullmatch(r"(?:19|20)\d{2}", c) for c in cells):
            measures.append(column)
    if len(measures) != 1:
        return plan, []
    if any(_same_column(f.column, holder) for f in plan.filters):
        return plan, []
    wide = Aggregate(table=plan.table, operation="sum", column=measures[0]["name"],
                     filters=[*plan.filters, Filter(column=holder["name"], op="in", values=list(plan.columns))])
    return wide, [{"action": "value_columns_bound_to_in_filter", "named": list(plan.columns), "column": holder["name"],
                   "measure": measures[0]["name"]}]


def _same_column(name: str, column: dict) -> bool:
    return fold(name) in (fold(column["name"]), fold((column.get("header_path") or [None])[-1])) or name == column["id"]
