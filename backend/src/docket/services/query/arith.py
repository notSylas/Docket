"""Deterministic arithmetic post-processing of a finished answer (no LLM call).

Small models often leave a computation unevaluated ("850:650 = 17:13",
"(120 - 100) / 100") or give the operands without the ratio / percentage /
change the question asked for. This module finds those cases and APPENDS the
computed value as a short note, using the safe Decimal arithmetic of
`docket.services.agent.calculator`. It never rewrites the model's own text, never
adds a number the answer already contains, and never touches abstentions. The
note carries citation labels the answer already had, so citation validation is
unchanged.
"""

from __future__ import annotations

import ast
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from docket.prompts.shared import ABSTENTION_PHRASE
from docket.services.agent.calculator import CalculationError, _compute
from docket.services.query.citations import CITATION_TAG_RE

_MULT = {"thousand": 10**3, "k": 10**3, "million": 10**6, "m": 10**6, "mn": 10**6,
         "billion": 10**9, "b": 10**9, "bn": 10**9}
_NUM = r"\(?-?[$€£]?\s?\d[\d,]*(?:\.\d+)?\)?%?(?:\s?(?:thousand|million|billion|mn|bn|k|m|b)\b)?"
_NUM_RE = re.compile(_NUM, re.I)
_OP = r"(?:\s*[×÷*]\s*|\s+[/x+\-–−]\s+)"
_EXPR_RE = re.compile(rf"(?<![\w.])\(*\s*{_NUM}(?:{_OP}\(*\s*{_NUM}\)*)+", re.I)
_RATIO_RE = re.compile(rf"(?<![\w:.])({_NUM})\s*:\s*({_NUM})(?![\w:])", re.I)


def parse_number(tok: str) -> Decimal | None:
    """'$1,234.50' -> 1234.50; '(1,234)' -> -1234; '12.5%' -> 12.5; '1.2 million' -> 1200000."""
    t = tok.strip()
    neg = t.startswith("(") and t.rstrip("%").endswith(")")
    t = t.strip("()").replace(" ", " ")
    mult = Decimal(1)
    m = re.search(r"\s?(thousand|million|billion|mn|bn|k|m|b)$", t, re.I)
    if m:
        mult = Decimal(_MULT[m.group(1).lower()])
        t = t[: m.start()]
    t = t.replace("%", "").replace(",", "").replace("$", "").replace("€", "").replace("£", "").strip()
    if t.startswith("-") or t.startswith("−"):
        neg = not neg if False else True
        t = t[1:]
    try:
        v = Decimal(t) * mult
    except InvalidOperation:
        return None
    return -v if neg else v


def _fmt(v: Decimal, places: int = 2) -> str:
    q = v.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    s = f"{q:,.{places}f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


_TOK_RE = re.compile(
    r"\s*(?:(?P<num>[$€£]?\s?\d[\d,]*(?:\.\d+)?%?(?:\s?(?:thousand|million|billion|mn|bn|k|m|b)\b)?)"
    r"|(?P<op>[-+*/()]))", re.I)


def _eval_expr(expr: str) -> Decimal | None:
    """Safely evaluate + - * / and parentheses over numbers (commas, currency,
    %, magnitude words allowed) with a small recursive-descent parser."""
    s = expr.replace("×", "*").replace("÷", "/").replace("–", "-").replace("−", "-")
    s = re.sub(r"(?<=[\d)%])\s+x\s+(?=[\d(])", " * ", s, flags=re.I)
    toks: list = []
    pos = 0
    while pos < len(s):
        if not s[pos:].strip():
            break
        m = _TOK_RE.match(s, pos)
        if not m:
            return None
        if m.group("num"):
            v = parse_number(m.group("num"))
            if v is None:
                return None
            toks.append(v)
        else:
            toks.append(m.group("op"))
        pos = m.end()
    i = 0

    def peek():
        return toks[i] if i < len(toks) else None

    def atom():
        nonlocal i
        t = peek()
        if t == "(":
            i += 1
            v = add()
            if peek() != ")":
                raise ValueError("unbalanced")
            i += 1
            return v
        if t == "-":
            i += 1
            return -atom()
        if isinstance(t, Decimal):
            i += 1
            return t
        raise ValueError("bad token")

    def mul():
        nonlocal i
        v = atom()
        while peek() in ("*", "/"):
            op = toks[i]
            i += 1
            r = atom()
            if op == "*":
                v = v * r
            else:
                if r == 0:
                    raise CalculationError("division by zero")
                v = v / r
        return v

    def add():
        nonlocal i
        v = mul()
        while peek() in ("+", "-"):
            op = toks[i]
            i += 1
            r = mul()
            v = v + r if op == "+" else v - r
        return v

    try:
        v = add()
        return v if i == len(toks) else None
    except (ValueError, CalculationError, ArithmeticError):
        return None


def _mask(answer: str) -> str:
    """Blank out citation tags so their digits are never read as operands."""
    return CITATION_TAG_RE.sub(lambda m: " " * len(m.group(0)), answer)


def _numbers(text: str) -> list[tuple[Decimal, str]]:
    out = []
    for m in _NUM_RE.finditer(text):
        v = parse_number(m.group(0))
        if v is not None:
            out.append((v, m.group(0)))
    return out


def _already_present(answer_numbers: list[Decimal], value: Decimal) -> bool:
    for n in answer_numbers:
        for cand in (value, abs(value), value / 100, value * 100):
            if n == cand:
                return True
            if cand != 0 and abs(n - cand) / abs(cand) < Decimal("0.005"):
                return True
    return False


def _looks_year(v: Decimal, raw: str) -> bool:
    return "," not in raw and "." not in raw and Decimal(1900) <= v <= Decimal(2100) and "%" not in raw


_KIND_RES = [
    ("pct_change", re.compile(r"percent(?:age)?\s+(?:change|increase|decrease|growth|decline)|growth rate|"
                              r"(?:increase|decrease|decline|grow|grew|fall|fell|rise|rose|drop)\w*\s+(?:in|by)?\s*(?:percent|%)|"
                              r"how much did .{0,60}(?:grow|increase|decrease|decline)|year[- ]over[- ]year|\byoy\b", re.I)),
    ("percent_of", re.compile(r"what (?:percent|percentage|proportion|share|fraction)\b|\bpercentage of\b|\bpercent of\b|"
                              r"what portion|what share", re.I)),
    ("ratio", re.compile(r"\bratio\b", re.I)),
    ("difference", re.compile(r"\bdifference\b|how much (?:more|less|higher|lower|greater)|\bchange in\b", re.I)),
]


def question_kind(question: str) -> str | None:
    for kind, rx in _KIND_RES:
        if rx.search(question):
            return kind
    return None


def postprocess(question: str, answer: str) -> tuple[str, dict]:
    """Return (answer with an appended computed-value note when warranted, info)."""
    info: dict = {"applied": False}
    stripped = answer.strip()
    if not stripped or stripped == ABSTENTION_PHRASE:
        return answer, info
    labels = []
    for m in CITATION_TAG_RE.finditer(answer):
        if m.group(0) not in labels:
            labels.append(m.group(0))
    masked = _mask(answer)
    ans_nums = [v for v, _ in _numbers(masked)]
    notes: list[str] = []

    # 1. unevaluated inline expressions
    for m in _EXPR_RE.finditer(masked):
        expr = m.group(0).strip()
        tail = masked[m.end(): m.end() + 12].lstrip()
        if tail.startswith(("=", "≈", "→", "is ")):
            continue
        if re.fullmatch(r"[\d,\. ]+", expr):
            continue
        if len(_NUM_RE.findall(expr)) < 2:
            continue
        if not re.search(r"[/*×÷(]|\sx\s", expr):  # bare "3 - 4" is a range or list, not a calculation
            continue
        val = _eval_expr(expr)
        if val is None or _already_present(ans_nums, val) or (abs(val) < Decimal("1e-9")):
            continue
        pct = "%" in expr
        notes.append(f"{expr} = {_fmt(val)}{'%' if pct else ''}")
        ans_nums.append(val)
        if len(notes) >= 2:
            break

    # 2. "a:b" ratio notation (including a simplified "= 17:13") with no decimal ratio
    for m in _RATIO_RE.finditer(masked):
        a, b = parse_number(m.group(1)), parse_number(m.group(2))
        if a is None or b is None or b == 0:
            continue
        ctx = masked[max(0, m.start() - 12): m.start()]
        if re.search(r"\d\s*$", ctx) and ":" in masked[m.start() - 1:m.start() + 1]:
            continue
        val = a / b
        if _already_present(ans_nums, val):
            continue
        notes.append(f"{m.group(1).strip()} / {m.group(2).strip()} = {_fmt(val)}")
        ans_nums.append(val)
        break

    # 3. question asks for a derived quantity; the answer states two operands only
    kind = question_kind(question)
    if kind and not notes:
        ops = [(v, raw) for v, raw in _numbers(masked) if not _looks_year(v, raw)]
        if len(ops) == 2:
            (a, ra), (b, rb) = ops
            val = None
            text = ""
            try:
                if kind == "pct_change" and re.search(r"\bfrom\b.*\bto\b", masked, re.I | re.S):
                    val, _ = _compute("pct_change", [a, b])
                    text = f"({rb.strip()} - {ra.strip()}) / {ra.strip()} * 100 = {_fmt(val)}%"
                elif kind == "percent_of":
                    num, den = (a, b) if abs(a) <= abs(b) else (b, a)
                    val, _ = _compute("ratio", [num, den])
                    val = val * 100
                    text = f"{(ra if num == a else rb).strip()} / {(rb if num == a else ra).strip()} * 100 = {_fmt(val)}%"
                elif kind == "ratio":
                    val, _ = _compute("ratio", [a, b])
                    text = f"{ra.strip()} / {rb.strip()} = {_fmt(val)}"
                elif kind == "difference":
                    val, _ = _compute("difference", [a, b])
                    val = abs(val)
                    text = f"|{ra.strip()} - {rb.strip()}| = {_fmt(val)}"
            except (CalculationError, ArithmeticError):
                val = None
            if val is not None and not _already_present(ans_nums, Decimal(val)):
                notes.append(text)

    if not notes:
        return answer, info
    tags = " ".join(labels)
    note = "Computed from the cited figures: " + "; ".join(notes) + "."
    out = answer.rstrip() + "\n\n" + note + (f" {tags}" if tags else "")
    info.update(applied=True, notes=notes)
    return out, info
