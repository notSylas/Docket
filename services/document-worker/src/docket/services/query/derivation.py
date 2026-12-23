"""WP-2: deterministic derivation verifier.

A prose answer often states a figure that no passage prints because the model calculated it ("net assets = total assets - total
liabilities = 39,762"). The audit used to report every such figure as ``numeric_unsupported``. This module recomputes the stated
figure with exact ``Decimal`` arithmetic from operands that ARE established (printed in a cited passage, or given by the question,
or itself a verified derivation) and says how it was obtained, so that the figure is *supported by derivation* with operand
provenance. A figure that cannot be recomputed is never accepted here.

What it checks, and what it does not:

* Existence and arithmetic: the result equals ``op(operands)`` to the precision the answer states it with (round-half-up or
  half-even at the stated decimals). Operations: sum, difference, product, ratio, percent, percent change, mean, percent-of.
* Operand identification: operands are taken from the figures the ANSWER itself states (so the answer shows its working), each of
  which must be printed in a cited passage or in the question; a derived intermediate can be an operand of the next step. Operands
  the answer does not state are never searched for: guessing operands in a large table finds a coincidental derivation for almost
  any figure, so an answer that shows no working stays unsupported.
* Unit agreement: figures that are added, subtracted or averaged must carry one currency / quantity unit and one scale word, and
  the result must carry the same; a scale restatement (thousand to units) is accepted only when the answer states both scales.
* Semantic agreement with the question: when the question cues an operation (difference, total, share, average, per ...), the
  derivation's operation must be one that cue allows.

It does not decide whether the operands are the RIGHT ones for the question's entity and period: the entity, period and measure
binding checks of ``citation_audit`` still run on every stated operand. Pure functions, no model.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation

_NUM = re.compile(r"(?<![\w.,])(-?)\s?((?:\d[\d,]*)(?:\.\d+)?)(?![\w])")
_CURRENCY_SYMBOL = {"£": "gbp", "$": "usd", "€": "eur", "¥": "jpy"}
_CURRENCY_CODES = frozenset("gbp usd eur jpy chf cad aud nzd inr cny sek nok dkk zar".split())
_SCALE_WORDS = {"thousand": 3, "thousands": 3, "k": 3, "million": 6, "millions": 6, "m": 6, "mn": 6, "billion": 9, "billions": 9, "bn": 9}
_QTY_WORDS = frozenset("mwh kwh gwh twh kw mw tonnes tonne tons kg km miles hours hour days day nights night months month years year beds bed "
                       "admissions units people staff passengers vehicles".split())
_MAX_OPERANDS = 10


@dataclass(frozen=True)
class Occurrence:
    value: Decimal
    decimals: int
    currency: str | None
    scale: int | None
    quantity: str | None
    percent: bool
    start: int
    end: int


@dataclass
class Derivation:
    value: Decimal
    op: str
    operands: list[tuple[Decimal, str]]  # (value, provenance: "passage" | "question" | "derived")
    tier: int = 1  # kept in the record for forward compatibility: 1 = operands stated by the answer
    note: str = ""

    def record(self) -> dict:
        return {"value": format(self.value, "f"), "operation": self.op, "tier": self.tier,
                "operands": [{"value": format(v, "f"), "from": src} for v, src in self.operands]}


@dataclass
class Result:
    verified: dict[Decimal, Derivation] = field(default_factory=dict)
    rejected: dict[Decimal, str] = field(default_factory=dict)  # value -> reason (arithmetic fits but semantics/units do not)


def occurrences(text: str) -> list[Occurrence]:
    """Every number in ``text`` with the unit tokens written next to it (currency before/after, scale word, percent, quantity)."""
    out: list[Occurrence] = []
    for m in _NUM.finditer(text):
        try:
            value = Decimal((m.group(1) + m.group(2)).replace(",", ""))
        except InvalidOperation:
            continue
        decimals = len(m.group(2).split(".")[1]) if "." in m.group(2) else 0
        before = text[max(0, m.start() - 6):m.start()]
        after = text[m.end():m.end() + 24]
        currency = None
        sym = re.search(r"([£$€¥])\s?$", before)
        code = re.search(r"\b([A-Za-z]{3})\s?$", before)
        if sym:
            currency = _CURRENCY_SYMBOL[sym.group(1)]
        elif code and code.group(1).casefold() in _CURRENCY_CODES:
            currency = code.group(1).casefold()
        tail = re.match(r"[\s*_)(]{0,4}(%|percent\b|per\s?cent\b)?[\s*_)(]{0,4}([A-Za-z]{1,9})?[\s*_]{0,2}([A-Za-z]{1,9})?", after)
        percent = bool(tail and tail.group(1))
        scale = quantity = None
        words = [w.casefold() for w in (tail.group(2), tail.group(3)) if w] if tail else []
        for i, w in enumerate(words):
            if w in _SCALE_WORDS and scale is None and (i == 0 or words[0] in _CURRENCY_CODES):
                scale = _SCALE_WORDS[w]
            elif w in _CURRENCY_CODES and currency is None:
                currency = w
            elif w in _QTY_WORDS and quantity is None:
                quantity = w.rstrip("s") if w not in ("mwh", "kwh", "gwh", "twh") else w
        out.append(Occurrence(value, decimals, currency, scale, quantity, percent, m.start(), m.end()))
    return out


def _units_of(occs: list[Occurrence], value: Decimal) -> tuple[set, set, set]:
    mine = [o for o in occs if o.value.normalize() == value.normalize()]
    return ({o.currency for o in mine if o.currency}, {o.scale for o in mine if o.scale is not None}, {o.quantity for o in mine if o.quantity})


def _rounds_to(result: Decimal, stated: Decimal, decimals: int) -> bool:
    q = Decimal(1).scaleb(-decimals)
    try:
        return result.quantize(q, rounding=ROUND_HALF_UP) == stated.quantize(q) or result.quantize(q, rounding=ROUND_HALF_EVEN) == stated.quantize(q)
    except InvalidOperation:
        return False


# operation cue words in a question -> the derivation operations such a cue allows
_CUES: list[tuple[re.Pattern, frozenset[str]]] = [
    (re.compile(r"\b(?:differ\w*|rise[ns]?|raise[ds]?|how much (?:more|less|larger|smaller|higher|lower|greater|bigger)|(?:larger|smaller|higher|lower|greater|bigger|more|less) than|gap|change[ds]?|increase[ds]?|decrease[ds]?|"
                r"unspent|underspend\w*|overspend\w*|net|minus|exceed\w*|fell|rose|grew|growth|decline\w*)\b", re.I), frozenset({"diff", "pct_change"})),
    (re.compile(r"\b(?:total|combined|sum|altogether|together|aggregate|overall|plus|add(?:ed)?|in all|both|cumulative)\b", re.I), frozenset({"sum", "product"})),
    (re.compile(r"\b(?:percentage points?)\b", re.I), frozenset({"diff"})),
    (re.compile(r"\b(?:higher|lower|larger|smaller|greater|bigger|more|less|weaker|stronger)\b", re.I), frozenset({"diff", "pct_change"})),
    (re.compile(r"\b(?:percent(?!age points?)\w*|%|share|proportion|fraction|rate|margin|ratio|per\s?cent)\b", re.I), frozenset({"percent", "pct_change", "ratio", "percent_of"})),
    (re.compile(r"\b(?:per|each|ratio|divided|quotient)\b", re.I), frozenset({"ratio", "percent"})),
    (re.compile(r"\b(?:average|mean|typical)\b", re.I), frozenset({"mean", "ratio"})),
    (re.compile(r"\b(?:times|product|multipl\w+|cap|capped|at \w+ (?:rate|per))\b", re.I), frozenset({"product", "sum", "percent_of"})),
]


_EXPLICIT_SUM = re.compile(r"\b(?:combined|sum|altogether|together|aggregate|plus|add(?:ed)?|in all|cumulative|in total|total of)\b", re.I)


def allowed_operations(question: str) -> frozenset[str] | None:
    """Operations the question's own wording allows; None when it cues none (then any operation is acceptable)."""
    allowed: set[str] = set()
    compares = bool(_CUES[0][0].search(question))
    for pat, ops in _CUES:
        if pat.search(question):
            if compares and pat is _CUES[1][0] and not _EXPLICIT_SUM.search(question):
                continue  # "how much larger was the TOTAL revenue of A than B's": "total" names the row, not a sum
            allowed |= ops
    return frozenset(allowed) or None


def _candidates(target: Decimal, pool: list[tuple[Decimal, str]], decimals: int, scale_shifts: tuple[int, ...], max_combo: int = 4):
    """Yield (op, operands) whose exact result rounds to ``target``. Pool order is preference order."""
    vals = pool
    n = len(vals)

    def fits(r: Decimal | None) -> bool:
        if r is None:
            return False
        for k in scale_shifts:
            if _rounds_to(r.scaleb(k), target, decimals):
                return True
        return False

    seen: set[tuple] = set()

    def emit(op: str, items: tuple[tuple[Decimal, str], ...]):
        key = (op, tuple(sorted(v for v, _ in items)))
        if key in seen:
            return None
        seen.add(key)
        return op, list(items)

    for a, b in itertools.permutations(vals, 2):
        (x, _), (y, _) = a, b
        if fits(x - y):
            if (e := emit("diff", (a, b))):
                yield e
        if y != 0 and fits(x / y) and abs(x) != abs(y):
            if (e := emit("ratio", (a, b))):
                yield e
        if y != 0 and fits(x / y * 100):
            if (e := emit("percent", (a, b))):
                yield e
        if y != 0 and fits((x - y) / y * 100):
            if (e := emit("pct_change", (a, b))):
                yield e
        if fits(x * y / 100) and y != 0:
            if (e := emit("percent_of", (a, b))):
                yield e
    for size in range(2, max_combo + 1):
        if size > n:
            break
        for combo in itertools.combinations(vals, size):
            xs = [v for v, _ in combo]
            if fits(sum(xs)):
                if (e := emit("sum", combo)):
                    yield e
            if fits(sum(xs) / size):
                if (e := emit("mean", combo)):
                    yield e
            if size <= 3:
                prod = Decimal(1)
                for v in xs:
                    prod *= v
                if fits(prod):
                    if (e := emit("product", combo)):
                        yield e


def _unit_ok(op: str, operands: list[tuple[Decimal, str]], target: Decimal, answer_occs: list[Occurrence]) -> tuple[bool, tuple[int, ...]]:
    """Unit agreement of a derivation. Returns (ok, permitted scale shifts)."""
    cur_ops, scale_ops, qty_ops = set(), set(), set()
    for v, _ in operands:
        c, s, q = _units_of(answer_occs, v)
        cur_ops |= c
        scale_ops |= s
        qty_ops |= q
    cur_t, scale_t, qty_t = _units_of(answer_occs, target)
    same_unit_ops = op in ("sum", "diff", "mean", "pct_change", "percent", "ratio")
    if same_unit_ops:
        if len(cur_ops) > 1 or len(qty_ops) > 1:
            return False, ()
        if op in ("sum", "diff", "mean"):
            if len(scale_ops) > 1:
                return False, ()
            if (cur_ops and cur_t and cur_ops != cur_t) or (qty_ops and qty_t and qty_ops != qty_t):
                return False, ()
    if op in ("sum", "diff", "mean") and scale_ops and scale_t and scale_ops != scale_t:
        # a restatement of scale is fine when both are stated: thousand (3) to units (0) etc.
        shifts = tuple(sorted({a - b for a in scale_ops for b in scale_t}))
        return True, shifts
    if op in ("sum", "diff", "mean") and scale_ops and not scale_t and target not in {v for v, _ in operands}:
        return True, (0, *tuple(sorted(scale_ops)))
    return True, (0,)


def verify(stray: set[Decimal], *, answer_lines: list[str], passage_texts: list[str], question: str, supported: set[Decimal],
           asked: set[Decimal]) -> Result:
    """Verify each figure of ``stray`` (stated by the answer, printed nowhere) by derivation.

    ``supported``: figures the answer states that are printed in a cited passage or given by the question (the usable operands).
    ``passage_texts``: cited passages, for operand provenance."""
    from docket.services.query.citation_audit import figures  # local: citation_audit imports this module

    result = Result()
    if not stray:
        return result
    claims = "\n".join(answer_lines)
    claims = re.sub(r"(?i)\bpages?\s+\d+(?:\s*[-\u2013]\s*\d+)?", " ", claims)
    occs = occurrences(claims)
    q_occs = occurrences(question)
    passage_figs: set[Decimal] = set()
    for t in passage_texts:
        passage_figs |= figures(t)
    allowed = allowed_operations(question)

    def provenance(v: Decimal) -> str:
        if v in result.verified:
            return "derived"
        if v in asked:
            return "question"
        return "passage" if v in passage_figs else "answer"

    ordered_stray = sorted(stray, key=lambda d: (abs(d), d))
    progress = True
    pending = list(ordered_stray)
    while progress and pending:
        progress = False
        for target in list(pending):
            operands_pool = sorted((s for s in supported | set(result.verified) if s != target), key=lambda d: (abs(d), d))
            decimals = max([o.decimals for o in occs if o.value.normalize() == target.normalize()] or [0])
            pool_t = [(v, provenance(v)) for v in operands_pool][:_MAX_OPERANDS]
            hit = _search(target, pool_t, decimals, allowed, occs + q_occs, result=result)
            if hit is not None:
                result.verified[target] = hit
                pending.remove(target)
                progress = True
    return result


def _search(target: Decimal, pool: list[tuple[Decimal, str]], decimals: int, allowed: frozenset[str] | None, occs: list[Occurrence], *,
            result: Result) -> Derivation | None:
    if len(pool) < 2:
        return None
    found = list(_candidates(target, pool, decimals, (0, 3, -3, 6, -6), 4))
    order = {"diff": 0, "sum": 1, "product": 2, "percent_of": 3, "percent": 4, "pct_change": 5, "mean": 6, "ratio": 7}
    found.sort(key=lambda c: (order.get(c[0], 9), len(c[1])))
    for op, operands in found:
        if not any(src in ("passage", "question") for _, src in operands):
            continue  # a derivation must rest on at least one established, non-derived operand
        if allowed is not None and op not in allowed:
            result.rejected.setdefault(target, f"operation {op} does not match what the question asks")
            continue
        ok, shifts = _unit_ok(op, operands, target, occs)
        if not ok:
            result.rejected.setdefault(target, "operand and result units disagree")
            continue
        exact = _apply(op, [v for v, _ in operands])
        if exact is None or not any(_rounds_to(exact.scaleb(k), target, decimals) for k in shifts):
            continue
        return Derivation(target, op, operands, 1)
    return None


def _apply(op: str, xs: list[Decimal]) -> Decimal | None:
    try:
        if op == "sum":
            return sum(xs, Decimal(0))
        if op == "mean":
            return sum(xs, Decimal(0)) / len(xs)
        if op == "product":
            p = Decimal(1)
            for x in xs:
                p *= x
            return p
        a, b = xs[0], xs[1]
        return {"diff": a - b, "ratio": a / b if b else None, "percent": a / b * 100 if b else None,
                "pct_change": (a - b) / b * 100 if b else None, "percent_of": a * b / 100}[op]
    except (InvalidOperation, ZeroDivisionError):
        return None
