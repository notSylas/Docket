"""INT-04: explicit updates stated in the prose around a table, as typed adjustments, and the overlay that applies them.

A document may print original figures in a table and, in a paragraph before or after it, state a change ("Update, 14
October: the venue raised its hire charge by $8,000"). This module

1. reads such statements from the document's own structure blocks with a CLOSED grammar (no model, no free arithmetic) into
   `Adjustment` records (JSON-serialisable, language-independent fields; the grammar itself reads English);
2. binds each to ONE row of the table by a documented, conservative rule, or records why it could not;
3. chooses, from the question's own words, whether the original or the revised figure is wanted (`select_as_of`);
4. applies the signed adjustments to cell reads (`RevisionOverlay`), keeping original value, step and evidence.

Grammar (a clause is a sentence part split at ``;`` or a sentence end):

* ``<subject> raised|increased|rose|grew|climbed|went up|up ... by AMOUNT``      increase  (``by N%``: percent_increase)
* ``<subject> cut|reduced|decreased|lowered|trimmed|dropped|fell|down ... by AMOUNT``   decrease  (``by N%``: percent_decrease)
* ``<subject> revised|changed|updated|amended|corrected|raised|cut|... to AMOUNT``, ``<subject> is now AMOUNT``   replace
* ``added AMOUNT to <subject>``, ``removed|deducted AMOUNT from <subject>``   increase / decrease
* ``<subject> was|has been removed|cancelled|dropped|excluded|withdrawn``   exclude (the line counts as zero)

AMOUNT: a number with optional currency symbol or code, optional scale word (thousand, million, billion, k, m, bn) and an
optional percent sign; a small closed set of number words ("two million") is read too. A statement with a modal, a condition,
a plan or a past-period comparison ("would", "if", "proposed", "last year") is not an adjustment. A number that is not the
object of a revision verb ("capped at 240 attendees") is not an adjustment, and "unchanged" produces nothing.

Binding: the words of the subject (what is said before the verb, and what stands between the verb and ``by``/``to``; stop
words and plural endings removed) are compared with the label of each row of the table. Tier 1: every word of the row label
is among the subject's words; the rows with the most label words win. Tier 2, only if tier 1 found none: every subject word
is among the row label's words. Exactly one row left binds; several rows left is ``ambiguous``; none is no adjustment. The
column is the table's only numeric column, or the one whose heading words all appear in the clause.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict

from docket.intelligence.query import injection
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.units import _SYMBOLS, Number, Unit, cell_text, is_missing, is_label_column

KINDS = ("increase", "decrease", "replace", "percent_increase", "percent_decrease", "exclude")
MAX_BLOCKS_EACH_WAY = 8


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AdjustmentEvidence(_Model):
    version_id: str
    block_id: str | None = None
    source_ref: str | None = None
    page: int | None = None
    passages: list[str] = []
    sentence: str  # the verbatim sentence (clause) the adjustment was read from


class AdjustmentRecency(_Model):
    label: str | None = None  # "Update, 14 October", verbatim, when the sentence starts with one
    position: Literal["before_table", "after_table"]
    same_section: bool = True
    order: int  # block position in the document; later statements are applied after earlier ones


class Adjustment(_Model):
    kind: Literal["increase", "decrease", "replace", "percent_increase", "percent_decrease", "exclude"]
    target_text: str  # the subject words as written in the sentence
    row_id: str | None = None
    row_label: str | None = None
    column_id: str | None = None
    column: str | None = None
    amount: str | None = None  # Decimal text, as stated (scale not multiplied in); a percentage for the percent kinds
    currency: str | None = None
    scale: str | None = None  # "thousand" | "million" | "billion" | "lakh" | "crore" as written
    evidence: AdjustmentEvidence
    recency: AdjustmentRecency
    status: Literal["applied", "not_applicable", "ambiguous"]
    reason: str | None = None  # why it is not applied

    def describe(self) -> str:
        return f"{self.recency.label + ': ' if self.recency.label else ''}{self.evidence.sentence}"


# ---- reading the sentences --------------------------------------------------------------------------------------------
_WORDS = {w: n for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty".split())}
_WORDS.update(thirty=30, forty=40, fifty=50, sixty=60, seventy=70, eighty=80, ninety=90, hundred=100)
_SCALES = {"thousand": 1_000, "k": 1_000, "million": 1_000_000, "m": 1_000_000, "billion": 1_000_000_000, "bn": 1_000_000_000,
           "lakh": 100_000, "crore": 10_000_000}
_SCALE_WORD = {"k": "thousand", "m": "million", "bn": "billion"}
_CURRENCY = {"us$": "USD", "$": "USD", "£": "GBP", "€": "EUR", "₹": "INR", "¥": _SYMBOLS["¥"], "rs": "INR", "rs.": "INR"}

_NUM = rf"(?:\d[\d,]*(?:\.\d+)?|(?:{'|'.join(sorted(_WORDS, key=len, reverse=True))}))"
_AMOUNT = re.compile(
    rf"(?P<cur>us\$|\$|£|€|₹|¥|rs\.?|usd|eur|gbp|inr|chf|jpy|aud|cad)?\s?(?P<num>{_NUM})"
    rf"(?:\s?(?P<scale>thousand|million|billion|lakh|crore|bn|k|m)\b)?"
    rf"(?:\s?(?P<pct>%|percent|per\s?cent)(?![a-z]))?(?:\s(?P<cur2>us dollars|dollars|euros|pounds|usd|eur|gbp))?",
    re.IGNORECASE,
)
_AMT_AT_START = r"(?:us\$|\$|£|€|₹|¥|rs\.?|usd|eur|gbp|inr|chf|jpy|aud|cad)?\s?" + _NUM

_INC = r"raised|increased|boosted|bumped up|went up|goes up|rose|risen|grew|climbed|up"
_DEC = r"cut|reduced|decreased|lowered|trimmed|dropped|fell|fallen|declined|slashed|down"
_RIS = r"revised|changed|updated|amended|corrected|raised|increased|cut|reduced|lowered|rose|fell|moved|adjusted|set"
_MAIN = re.compile(
    rf"\b(?P<verb>{_INC}|{_DEC}|{_RIS})\b(?P<obj>[^$€£₹¥\d%]{{0,70}}?)\b(?P<prep>by|to)\s+(?=(?P<amt>.{{0,40}})){_AMT_AT_START}",
    re.IGNORECASE)
_NOW = re.compile(rf"\b(?P<verb>now)\s+(?=(?P<amt>.{{0,40}})){_AMT_AT_START}", re.IGNORECASE)
_ADD = re.compile(rf"\b(?P<verb>added|adds|add)\s+(?P<amt>{_AMT_AT_START}[^.]*?)\s+(?P<prep>to)\s+(?P<obj>[^,.;]+)", re.IGNORECASE)
_TAKE = re.compile(
    rf"\b(?P<verb>removed|deducted|subtracted|took off|taken off)\s+(?P<amt>{_AMT_AT_START}[^.]*?)\s+(?P<prep>from|off)\s+(?P<obj>[^,.;]+)",
    re.IGNORECASE)
_EXCLUDE = re.compile(
    r"\b(?:has|have|had|was|were|is|are|been|now)\s+(?:been\s+)?(?P<verb>removed|cancell?ed|dropped|excluded|withdrawn|scrapped|deleted)\b",
    re.IGNORECASE)

_NOT_STATED = re.compile(
    r"\b(?:would|could|may|might|should|will|shall|proposed|proposal|planned|plans?|plan to|expected to|forecast|if|unless|"
    r"whether|target(?:ed)?|estimated|assum(?:e|ed|ing)|suppose|hypothetical|scenario|option|recommend(?:ed|s)?|"
    r"last (?:year|month|quarter|week)|prior (?:year|period)|previous(?:ly)?|year[- ]on[- ]year|yoy|originally|formerly|"
    r"compared (?:with|to)|versus|vs\.?|in (?:19|20)\d\d)\b", re.IGNORECASE)
_ALREADY = re.compile(r"\b(?:already|included|includes|including|reflect(?:s|ed)?|incorporat\w+|built in|accounted)\b", re.IGNORECASE)
_PREFIX = re.compile(
    r"^\s*(?P<label>(?:update[ds]?|revision|revised|amendment|amended|correction|corrected|change|addendum|errata|note|as of|effective)"
    r"\b[^:]{0,40}):\s*(?P<rest>.+)$", re.IGNORECASE | re.DOTALL)
_STOP = frozenset(
    "the a an its their our his her this that these those of for and in on at to by with from as is are was were be been has have "
    "had it they we which who also then still further additionally however".split())
_AUX_TAIL = re.compile(r"\b(?:has|have|had|was|were|is|are|been|being|also|then|then also|further|again)\s*$", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z$€£\"'(])|;\s+|\n+")


def _tokens(text: str) -> list[str]:
    out = []
    for word in re.findall(r"[a-z0-9&$€£+/#-]+", text.casefold().replace("’", "'")):
        word = word.strip("-&/#")
        if not word or word in _STOP:
            continue
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        out.append(word)
    return out


def _decimal(text: str) -> Decimal | None:
    text = text.strip().casefold()
    if text in _WORDS:
        return Decimal(_WORDS[text])
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


@dataclass(frozen=True)
class _Amount:
    value: Decimal
    currency: str | None
    scale: str | None
    percent: bool


def parse_statement_amount(text: str) -> _Amount | None:
    """The amount at the START of ``text`` ("$8,000 after the table", "5%", "two million", "US$2 million"), or None."""
    m = _AMOUNT.match(text.strip())
    if not m:
        return None
    number = _decimal(m["num"])
    if number is None:
        return None
    cur = (m["cur"] or m["cur2"] or "").casefold()
    currency = _CURRENCY.get(cur) or (cur.upper() if cur in {"usd", "eur", "gbp", "inr", "chf", "jpy", "aud", "cad"} else None)
    if cur in {"us dollars", "dollars"}:
        currency = "USD"
    elif cur == "euros":
        currency = "EUR"
    elif cur == "pounds":
        currency = "GBP"
    scale = (m["scale"] or "").casefold() or None
    scale = _SCALE_WORD.get(scale, scale)
    return _Amount(number, currency, scale, bool(m["pct"]))


def scale_factor(scale: str | None) -> Decimal | None:
    """The multiplier of a scale word as written in a sentence or a table's unit ("million", "millions"); 1 for none."""
    if not scale:
        return Decimal(1)
    found = [f for word, f in _SCALES.items() if len(word) > 2 and re.search(rf"\b{word}s?\b", scale.casefold())]
    return Decimal(found[0]) if len(found) == 1 else None


def _clauses(text: str) -> list[tuple[str | None, str]]:
    """``(recency label, clause)`` for every clause of a paragraph. A label opening a sentence ("Update, 14 October:")
    is kept verbatim and stays with the clauses after a ``;``."""
    out: list[tuple[str | None, str]] = []
    label: str | None = None
    for part in _SENTENCE.split(" ".join(text.replace("\r", "\n").split("\n"))):
        part = part.strip()
        if not part:
            continue
        m = _PREFIX.match(part)
        if m:
            label, part = m["label"].strip(), m["rest"].strip()
        out.append((label, part))
        if part.endswith("."):
            label = None
    return out


# ---- extraction --------------------------------------------------------------------------------------------------------
def _numeric_columns(table: dict) -> list[dict]:
    found = []
    for column in table["columns"]:
        if is_label_column(column):
            continue
        cells = [c for r in table["rows"] for c in r["cells"] if c["column_id"] == column["id"] and not is_missing(c)]
        if cells and sum(1 for c in cells if c.get("derived", {}).get("type") == "number") >= max(1, len(cells) // 2):
            found.append(column)
    return found


def _label_column(table: dict) -> dict | None:
    cols = [c for c in table["columns"] if is_label_column(c)]
    return cols[0] if cols else (table["columns"][0] if table["columns"] else None)


def row_label(table: dict, row: dict) -> str:
    column = _label_column(table)
    if column is None:
        return ""
    cell = next((c for c in row["cells"] if c["column_id"] == column["id"]), None)
    return " ".join(cell_text(cell).split()) if cell else ""


def _bind_row(table: dict, subject: list[str]) -> tuple[list[dict], str | None]:
    """The rows the subject words select by the documented rule; ``([row], None)`` binds."""
    if not subject:
        return [], "the sentence names no subject"
    words = set(subject)
    labelled = [(r, set(_tokens(row_label(table, r)))) for r in table["rows"]]
    labelled = [(r, t) for r, t in labelled if t]
    tier1 = [(r, t) for r, t in labelled if t <= words]
    if tier1:
        best = max(len(t) for _, t in tier1)
        top = [r for r, t in tier1 if len(t) == best]
    else:
        top = [r for r, t in labelled if words <= t]
    if len(top) == 1:
        return top, None
    if len(top) > 1:
        return top, "the sentence matches more than one row: " + "; ".join(row_label(table, r) for r in top[:4])
    return [], "no row of the table is named by the sentence"


def _bind_column(table: dict, clause: str) -> tuple[dict | None, str | None]:
    numeric = _numeric_columns(table)
    if len(numeric) == 1:
        return numeric[0], None
    if not numeric:
        return None, "the table has no numeric column"
    shown = set(_tokens(clause))
    named = [c for c in numeric if (t := set(_tokens(" ".join(c.get("header_path") or [c["name"]])))) and t <= shown]
    if len(named) == 1:
        return named[0], None
    return None, "the table has several numeric columns and the sentence names none of them"


def _scan(clause: str):
    """Yield ``(kind, subject_text, amount|None)`` for each revision statement in a clause."""
    taken: list[tuple[int, int]] = []

    def free(m) -> bool:
        return not any(a < m.end() and m.start() < b for a, b in taken)

    for rx, mode in ((_ADD, "add"), (_TAKE, "take"), (_MAIN, "main"), (_NOW, "now"), (_EXCLUDE, "exclude")):
        for m in rx.finditer(clause):
            if not free(m):
                continue
            taken.append((m.start(), m.end()))
            yield m, mode


def extract_adjustments(record: dict, table: dict, *, version_id: str | None = None) -> list[Adjustment]:
    """Every revision statement the document makes about ``table`` (see the module doc), in document order.
    Sentences that could not be tied to exactly one row and column are returned with ``status`` ``ambiguous`` or
    ``not_applicable`` and a reason; they are never applied."""
    blocks = record.get("blocks") or []
    version_id = version_id or record["identity"]["evidence_version_id"]
    at = next((i for i, b in enumerate(blocks) if b.get("kind") == "table" and b.get("table_id") == table["id"]), None)
    if at is None:
        return []
    tables_at = [i for i, b in enumerate(blocks) if b.get("kind") == "table"]
    found: list[Adjustment] = []
    for direction in (-1, 1):
        crossed = 0
        j = at + direction
        steps = 0
        while 0 <= j < len(blocks) and steps < MAX_BLOCKS_EACH_WAY:
            block = blocks[j]
            kind = block.get("kind")
            if kind == "table":
                break
            if kind == "heading":
                crossed += 1
                if crossed > 1 or (direction == -1):
                    break  # a heading above the table starts its own section; one below may open an adjacent one
            elif kind in ("paragraph", "list_item"):
                nearest = min(tables_at, key=lambda t: (abs(t - j), t))
                ties = [t for t in tables_at if abs(t - j) == abs(nearest - j)]
                if len(ties) == 1 and nearest == at:
                    found += _from_block(record, table, blocks, j, at, version_id)
            j += direction
            steps += 1
    found.sort(key=lambda a: a.recency.order)
    return found


def _from_block(record: dict, table: dict, blocks: list[dict], j: int, at: int, version_id: str) -> list[Adjustment]:
    block = blocks[j]
    same = block.get("section_id") == blocks[at].get("section_id")
    page = next((loc.get("page") for loc in block.get("locators") or [] if isinstance(loc, dict) and loc.get("page")), None)
    out: list[Adjustment] = []
    for label, clause in _clauses(block.get("text") or ""):
        if _NOT_STATED.search(clause) or injection.flagged_spans(clause) or (label and injection.flagged_spans(label)):  # INT-07: text addressed to the assistant is no revision
            continue
        for m, mode in _scan(clause):
            made = _one(table, clause, m, mode)
            if made is None:
                continue
            kind, subject_text, subject, amount = made
            before = j < at
            evidence = AdjustmentEvidence(
                version_id=version_id, block_id=block.get("id"), source_ref=block.get("source_ref"), page=page,
                passages=list(block.get("passages") or []), sentence=clause)
            recency = AdjustmentRecency(label=label, position="before_table" if before else "after_table", same_section=same, order=j)
            rows, problem = _bind_row(table, subject)
            column, column_problem = _bind_column(table, clause)
            status, reason = "applied", None
            if problem or len(rows) != 1:
                status, reason = ("ambiguous" if len(rows) > 1 else "not_applicable"), problem
            elif column is None:
                status, reason = "ambiguous", column_problem
            elif before and _ALREADY.search(clause):
                status, reason = "not_applicable", "the sentence before the table may describe a table that already includes it"
            elif amount is not None and amount.percent and kind in ("replace",):
                status, reason = "not_applicable", "a replacement stated as a percentage is not read"
            row = rows[0] if len(rows) == 1 else None
            out.append(Adjustment(
                kind=kind, target_text=subject_text, row_id=row["id"] if row else None,
                row_label=row_label(table, row) if row else None, column_id=column["id"] if column else None,
                column=column["name"] if column else None,
                amount=None if amount is None else format(amount.value, "f"), currency=amount.currency if amount else None,
                scale=amount.scale if amount else None, evidence=evidence, recency=recency, status=status, reason=reason))
    return out


def _one(table: dict, clause: str, m: re.Match, mode: str):
    """``(kind, subject text, subject words, amount)`` for one grammar match, or None when it is not a clean statement."""
    verb = m["verb"].casefold()
    if mode == "exclude":
        subject_text = clause[: m.start()].strip(" ,:")
        subject_text = _AUX_TAIL.sub("", subject_text).strip(" ,:")
        subject_text = re.split(r"[,:]| (?:and|but|while|whereas) ", subject_text)[-1].strip()
        return "exclude", subject_text, _tokens(subject_text), None
    if mode in ("add", "take"):
        amount = parse_statement_amount(m["amt"])
        if amount is None:
            return None
        subject_text = m["obj"].strip()
        kind = ("percent_" if amount.percent else "") + ("increase" if mode == "add" else "decrease")
        return kind, subject_text, _tokens(subject_text), amount
    amount = parse_statement_amount(m["amt"])
    if amount is None:
        return None
    before = clause[: m.start()]
    before = re.split(r"[,:]| (?:and|but|while|whereas) ", _AUX_TAIL.sub("", before.strip(" ,:")).strip())[-1].strip()
    before = _AUX_TAIL.sub("", before).strip()
    obj = (m.groupdict().get("obj") or "").strip(" ,")
    subject_text = " ".join(f"{before} {obj}".split())
    if mode == "now":
        kind = "replace"
        subject_text = before
    else:
        prep = m["prep"].casefold()
        if prep == "to":
            if verb == "up":
                return None  # "up to" is a ceiling
            kind = "replace"
        else:
            kind = ("percent_" if amount.percent else "") + ("increase" if re.fullmatch(_INC, verb) else
                                                              "decrease" if re.fullmatch(_DEC, verb) else "")
            if kind in ("", "percent_"):
                return None  # "revised by" has no direction
    if not _tokens(before) and not _tokens(obj):
        return None
    return kind, subject_text, _tokens(subject_text), amount


# ---- choosing original or revised ------------------------------------------------------------------------------------
_CHANGE = r"(?:update|revision|amendment|change|increase|decrease|reduction|raise|adjustment|correction|restatement|uplift)s?"
_QUALIFIER = r"(?:[\w'-]+\s+){0,3}"  # "the venue increase", "the later budget revision"
_REVISED = re.compile(
    r"\b(?:revised|updated|amended|after the (?:update|revision|amendment|change)|now|new|current(?:ly)?|latest|as updated|"
    r"restated|corrected|following the update|"
    rf"(?<!not )(?<!without )(?:after|following|including|with|incorporating|reflecting) the {_QUALIFIER}{_CHANGE}|"
    rf"(?<!not )taking (?:the |this |that )?{_QUALIFIER}{_CHANGE} into (?:account|consideration)|"
    r"as (?:revised|amended|restated|corrected|adjusted)|after (?:it|they) (?:was|were) (?:updated|revised|amended|increased|changed))\b",
    re.IGNORECASE)
_ORIGINAL = re.compile(
    r"\b(?:original(?:ly)?|approved|as drafted|initial(?:ly)?|budgeted|before the (?:update|revision|amendment|change)|"
    r"as printed|as first|first draft|"
    rf"(?:before|prior to|excluding|without|ignoring|disregarding) the {_QUALIFIER}{_CHANGE}|"
    rf"not (?:counting|including|taking) the {_QUALIFIER}{_CHANGE}(?: into (?:account|consideration))?)\b", re.IGNORECASE)


def select_as_of(question: str) -> Literal["original", "revised"] | None:
    """The version of a figure the question's own words ask for, or None when it asks for neither (or for both)."""
    revised, original = bool(_REVISED.search(question)), bool(_ORIGINAL.search(question))
    if revised == original:
        return None
    return "revised" if revised else "original"


# ---- the overlay ---------------------------------------------------------------------------------------------------------
@dataclass
class Step:
    adjustment: Adjustment
    before: Decimal
    after: Decimal
    how: str

    def to_record(self) -> dict:
        return {
            "kind": self.adjustment.kind, "before": format(self.before, "f"), "after": format(self.after, "f"),
            "transformation": self.how, "sentence": self.adjustment.evidence.sentence,
            "recency": self.adjustment.recency.label, "source_ref": self.adjustment.evidence.source_ref,
            "page": self.adjustment.evidence.page, "block_id": self.adjustment.evidence.block_id,
            "passages": list(self.adjustment.evidence.passages),
        }


@dataclass
class Revised:
    value: Decimal
    original: Decimal
    steps: list[Step]
    derived_total: bool = False


def _convert(adj: Adjustment, unit: Unit) -> tuple[Decimal | None, str | None]:
    """The adjustment's amount in the table's own unit, or why not."""
    amount = Decimal(adj.amount or 0)
    if adj.kind.startswith("percent"):
        return (None, "the table value is itself a percentage") if unit.percent else (amount, None)
    if adj.currency and not unit.currency:
        return None, f"the sentence states {adj.currency} and the table's unit is not stated"
    if adj.currency and unit.currency and adj.currency != unit.currency:
        return None, f"the sentence states {adj.currency} and the table is in {unit.currency}"
    if unit.percent:
        return None, "the table value is a percentage and the sentence states an amount"
    theirs, ours = scale_factor(adj.scale), scale_factor(unit.scale)
    if theirs is None or ours is None:
        return None, "the scale of the table's unit or of the amount is not recognised"
    return amount * theirs / ours, None


def _step(adj: Adjustment, value: Decimal, unit: Unit) -> tuple[Step | None, str | None]:
    if adj.kind == "exclude":
        return Step(adj, value, Decimal(0), "line excluded: counts as 0"), None
    amount, why = _convert(adj, unit)
    if amount is None:
        return None, why
    if adj.kind == "increase":
        return Step(adj, value, value + amount, f"+ {amount:f}"), None
    if adj.kind == "decrease":
        return Step(adj, value, value - amount, f"- {amount:f}"), None
    if adj.kind == "replace":
        return Step(adj, value, amount, f"replaced by {amount:f}"), None
    sign = 1 if adj.kind == "percent_increase" else -1
    return Step(adj, value, value * (Decimal(100) + sign * amount) / Decimal(100), f"{'+' if sign > 0 else '-'} {amount:f}%"), None


class RevisionOverlay:
    """Revised readings of the cells of one table. ``read(row, column)`` must return the UNADJUSTED `Number`."""

    def __init__(self, table: dict, adjustments: list[Adjustment], read, summary):
        self.table = table
        self.adjustments = [a for a in adjustments if a.status == "applied"]
        self.unapplied = [a for a in adjustments if a.status != "applied"]
        self._read = read
        self._summary = summary  # (row, column) -> bool: the row is a total line
        self._cache: dict[tuple[str, str], Revised | None] = {}
        self.refused: list[tuple[Adjustment, str]] = []  # applied by binding, dropped for their unit

    def __bool__(self) -> bool:
        return bool(self.adjustments)

    def has_column(self, column_id: str) -> bool:
        return any(a.column_id == column_id for a in self.adjustments)

    def touches(self, row: dict, column: dict) -> bool:
        return any(a.column_id == column["id"] and (a.row_id == row["id"] or self._summary(row, column)) for a in self.adjustments)

    def revised(self, row: dict, column: dict, number: Number) -> Revised | None:
        key = (row["id"], column["id"])
        if key not in self._cache:
            self._cache[key] = self._compute(row, column, number)
        return self._cache[key]

    def _direct(self, row: dict, column: dict, number: Number) -> Revised | None:
        mine = [a for a in self.adjustments if a.row_id == row["id"] and a.column_id == column["id"]]
        value, steps = number.value, []
        for adj in sorted(mine, key=lambda a: a.recency.order):
            step, why = _step(adj, value, number.unit)
            if step is None:
                self.refused.append((adj, why or ""))
                continue
            steps.append(step)
            value = step.after
        return Revised(value, number.value, steps) if steps else None

    def _compute(self, row: dict, column: dict, number: Number) -> Revised | None:
        if not self._summary(row, column):
            return self._direct(row, column, number)
        direct = self._direct(row, column, number)
        if direct is not None:
            return direct
        if not self.has_column(column["id"]):
            return None
        # a printed total: revisable only when it verifiably is the sum of the other rows
        totals = [r for r in self.table["rows"] if self._summary(r, column)]
        others = [r for r in self.table["rows"] if r["id"] != row["id"] and r not in totals]
        why = None
        if len(totals) != 1:
            why = "the column has more than one total or subtotal line"
        elif len(others) < 2:
            why = "there are too few lines to check the total"
        else:
            try:
                numbers = [(r, self._read(r, column)) for r in others]
                if len({n.unit for _, n in numbers}) != 1:
                    why = "the lines are not in one unit"
                elif sum((n.value for _, n in numbers), Decimal(0)) != number.value:
                    why = "the printed total is not the sum of the other lines"
            except Refusal as refusal:
                why = f"a line cannot be read ({refusal.message})"
        if why:
            raise Refusal(
                "unverified_revision",
                f"the document states an update that changes this column, but the printed total cannot be revised reliably: {why}",
                answer_status="partial")
        steps: list[Step] = []
        value = number.value
        for r, n in numbers:
            part = self._direct(r, column, n)
            for s in part.steps if part else []:
                steps.append(Step(s.adjustment, value, value + (s.after - s.before),
                                  f"total {'+' if s.after >= s.before else '-'} {abs(s.after - s.before):f} (from line {row_label(self.table, r)})"))
                value += s.after - s.before
        return Revised(value, number.value, steps, derived_total=True) if steps else None


# ---- documents that are versions of one another ----------------------------------------------------------------------------
_FILE_REVISED = frozenset("amended revised updated amendment revision supersedes superseding restated corrected v2 rev2 final2".split())
_FILE_ORIGINAL = frozenset("original initial firstdraft v1 rev1 baseline unamended".split())


def file_version_kind(stem: str) -> Literal["original", "revised"] | None:
    """Whether a file name (stem, folded) says that the file is the original or the amended/revised version; None if it
    says neither or both. Names only: nothing is inferred from dates or sizes."""
    words = {w for w in re.split(r"[\W_]+", stem.casefold()) if w}
    revised, original = bool(words & _FILE_REVISED), bool(words & _FILE_ORIGINAL)
    return None if revised == original else ("revised" if revised else "original")
