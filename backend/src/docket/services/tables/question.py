"""Checks that a proposed plan is the one the question asks for.

A model proposes the plan, and a plan can be valid, executable and wrong: a
condition dropped, a filter value it made up, "highest" read as lowest, or one
of two similar tables picked silently. These deterministic checks refuse the
cases that can be seen from the words of the question. They cannot prove the
plan is right.
"""

from __future__ import annotations

import re
from pathlib import Path

from docket.services.tables.engine import OperationResult
from docket.services.tables.errors import Refusal
from docket.services.tables.plan import Plan, plan_columns, plan_filters
from docket.services.tables.units import cell_text, fold, parse_amount

_NUMBERED_RE = re.compile(r"[^\s?!;:()\"']*\d[^\s?!;:()\"']*")
_NEGATION_RE = re.compile(r"\b(?:not|except|excluding|exclude[sd]?|without|other than|apart from)\b|n't\b")
_DIRECTIONS = (
    # longest first: "on or after" before "after"
    ("on or after", "gte"), ("on or before", "lte"), ("no less than", "gte"), ("no more than", "lte"),
    ("at least", "gte"), ("at most", "lte"), ("more than", "gt"), ("greater than", "gt"), ("less than", "lt"),
    ("fewer than", "lt"), ("exceeding", "gt"), ("exceeds", "gt"), ("over", "gt"), ("above", "gt"),
    ("after", "gt"), ("under", "lt"), ("below", "lt"), ("before", "lt"), ("since", "gte"),
)
_UNSUPPORTED_RE = re.compile(
    r"\b(?:median|ratio|growth|variance|standard deviation|percent(?:age)? (?:of|change)|share of|"
    r"proportion|per cent of|group(?:ed)? by|for each|by (?:region|month|year))\b"
)
_AVERAGE_RE = re.compile(r"\b(?:average|mean)\b")
_HIGHEST_RE = re.compile(r"\b(?:highest|largest|greatest|maximum|biggest|most expensive|latest)\b")
# Superlatives that name a measure ("deepest" = highest depth): only read when spreadsheet recovery is on.
_HIGHEST_WIDE_RE = re.compile(r"\b(?:deepest|longest|tallest|heaviest|widest|fastest|strongest|oldest|newest|hottest)\b")
_LOWEST_WIDE_RE = re.compile(r"\b(?:shallowest|shortest|lightest|narrowest|slowest|weakest|youngest|coldest)\b")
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


def _tokens(question: str) -> list[str]:
    return [t.rstrip(".,'’").lstrip(",.") for t in _NUMBERED_RE.findall(question)]


def _amounts(text: str) -> set:
    return {p[0] for p in (parse_amount(t) for t in _tokens(text)) if p}


def _names(record: dict, table: dict) -> list[str]:
    stem = Path(record["identity"]["file_name"]).stem
    return [fold(x) for x in (
        record["identity"]["file_name"], stem, table.get("sheet") or "", *(c["name"] for c in table["columns"])
    ) if x]


def check_plan(plan: Plan, question: str, record: dict, table: dict, *, wide_superlatives: bool = False) -> None:
    """Before execution: `Refusal("plan_mismatch" | "unsupported")`."""
    asked = fold(question)
    operation = plan.operation
    filters = plan_filters(plan)
    names = _names(record, table)

    def mismatch(message: str) -> None:
        raise Refusal("plan_mismatch", message)

    if _UNSUPPORTED_RE.search(asked):
        raise Refusal("unsupported", "the question asks for a calculation that is not supported")
    amounts = _amounts(question)
    for item in filters:
        value = fold(item.value)
        parsed = parse_amount(item.value)
        if not _contains(asked, value) and not (parsed and parsed[0] in amounts):
            mismatch(f"the filter value {item.value!r} is not in the question")
        for words, expected in _DIRECTIONS:
            if re.search(rf"\b{words}\s+(?:\S+\s+)?{re.escape(value)}(?!\w)", asked):
                if item.op != expected:
                    mismatch(f"the question says {words!r} {item.value!r}, the plan does not")
                break
    used = [fold(f.value) for f in filters]
    used_amounts = {p[0] for p in (parse_amount(f.value) for f in filters) if p}
    for token in _tokens(question):
        word = fold(token)
        parsed = parse_amount(token)
        if (
            any(_contains(v, word) for v in used) or (parsed and parsed[0] in used_amounts)
            or any(_contains(n, word) or word in n.split() or word in re.split(r"[\W_]+", n) for n in names)
        ):
            continue
        mismatch(f"the question mentions {token!r}, which the operation does not use")
    if _NEGATION_RE.search(asked) and not any(f.op == "ne" for f in filters):
        mismatch("the question excludes something and the plan does not")
    columns = " ".join(fold(c) for c in plan_columns(plan))
    if _AVERAGE_RE.search(asked) and operation != "average" and not _AVERAGE_RE.search(columns):
        mismatch("the question asks for an average")
    if operation == "average" and not _AVERAGE_RE.search(asked):
        mismatch("the question does not ask for an average")
    highest, lowest = bool(_HIGHEST_RE.search(asked)), bool(_LOWEST_RE.search(asked))
    if wide_superlatives:
        highest, lowest = highest or bool(_HIGHEST_WIDE_RE.search(asked)), lowest or bool(_LOWEST_WIDE_RE.search(asked))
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


def check_result(result: OperationResult, question: str, record: dict, table: dict) -> None:
    """After execution: nothing the question names was left out, and any
    currency it names is the result's."""
    asked = fold(question)
    stated = {code for word, code in _CURRENCY_WORDS.items()
              if (word in asked if not word.isalpha() else _contains(asked, word))}
    held = {part for o in result.operands if o.unit for part in o.unit.split()} | set((result.unit or "").split())
    if stated and held & set(_CURRENCY_WORDS.values()) and not stated & held:
        raise Refusal("plan_mismatch", f"the question asks about {', '.join(sorted(stated))}")
    filters = plan_filters(result.plan)
    used = " | ".join(fold(f.value) for f in filters)
    names = " | ".join(_names(record, table))
    rows = [r for r in table["rows"] if r["id"] in set(result.row_ids)]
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
    preferred: frozenset[str] = frozenset(),
) -> None:
    """Refuse when another table in scope could equally be meant and the
    question does not say which: `Refusal("ambiguous_table")`."""
    version_id, record, table = chosen
    wanted = {fold(c) for c in plan_columns(plan)}
    filters = plan_filters(plan)

    def could_answer(other: dict) -> bool:
        held = {}
        for column in other["columns"]:
            for name in (column["name"], (column["header_path"] or [""])[-1]):
                held.setdefault(fold(name), set()).add(column["id"])
        if not wanted <= set(held):
            return False
        return not filters or all(
            any(
                c["column_id"] in held[fold(f.column)]
                and (f.op != "eq" or fold(cell_text(c)) == fold(f.value))
                for row in other["rows"] for c in row["cells"]
            )
            for f in filters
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
        return score

    mine = named(record, table, version_id)
    chosen_position = next(i for i, t in enumerate(record["tables"]) if t["id"] == table["id"])
    rivals = []
    for other_version, other_record in records.items():
        # The same bytes stored twice hold the same table, not a rival to it.
        copy = (
            other_version != version_id
            and other_record["identity"]["content_hash"] == record["identity"]["content_hash"]
        )
        for position, other in enumerate(other_record["tables"]):
            if other["id"] == table["id"] or (copy and position == chosen_position):
                continue
            if could_answer(other) and named(other_record, other, other_version) >= mine:
                rivals.append(other_record["identity"]["file_name"]
                              + (f" ({other['sheet']})" if other.get("sheet") else ""))
    if rivals:
        raise Refusal(
            "ambiguous_table",
            "more than one table could answer this (also " + ", ".join(sorted(set(rivals))[:4])
            + "); name the file or sheet",
        )
