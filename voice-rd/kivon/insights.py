"""Three different requests that used to share one template:

  suggest    "what else could we analyze?"      -> options (kivon/context.py)
  observe    "do you see anything interesting?" -> statements computed from the rows this conversation has cited
  recommend  "which document next, and why?"    -> one document and the reason for it

Figures come only from rows the engine cited (kept in memory, never written to disk); arithmetic is exact and done here.
Nothing is called profit: a column of costs subtracted from another is "less the recorded costs".
"""
import re
from collections import OrderedDict
from decimal import Decimal, InvalidOperation

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_COSTS = re.compile(r"cost|expense|spend|fee|wage|salary|rent|refund|return|waste|outgoing|debit", re.I)
_OBSERVE = re.compile(
    r"\b(?:see|notice|spot|find|observe)\b.{0,30}\b(?:interesting|unusual|odd|strange|notable|remarkable|pattern|trend|surprising|anything)\b|"
    r"\b(?:anything|something|what)\b.{0,20}\b(?:interesting|unusual|odd|strange|notable|surprising|stands? out|jumps? out)\b|"
    r"\bwhat (?:do|does) (?:these|this|those|the) (?:figures|numbers|data|results)\b.{0,15}\b(?:tell|show|say|mean)\b|\bany (?:trends?|patterns?|insights?|observations?)\b", re.I)
_RECOMMEND = re.compile(
    r"\bwhich\b.{0,30}\b(?:documents?|files?|one)\b.{0,30}\b(?:should|would|do you (?:suggest|recommend))\b|"
    r"\b(?:what|which) (?:should|would) (?:i|we) (?:read|open|review)\b.{0,10}\b(?:next|first)\b|"
    r"\brecommend (?:a|which) (?:document|file)\b", re.I)


def wants(low: str) -> str | None:
    if _RECOMMEND.search(low):
        return "recommend"
    return "observe" if _OBSERVE.search(low) else None


def parse_values(excerpt: str, columns) -> dict:
    out: dict = {}
    for line in re.split(r"\n|\s\|\s", excerpt or ""):
        name, sep, value = line.partition(":")
        if not sep:
            continue
        name, value = name.strip(), value.strip().replace(",", "")
        if name.lower() == "row" and value.isdigit():
            out["#row"] = int(value)
            continue
        plain = re.sub(r"\s*\(.*?\)\s*$", "", name)
        if plain in columns:
            try:
                out[plain] = Decimal(value)
            except InvalidOperation:
                pass
    return out


def _say(x: Decimal) -> str:
    return f"{x:,.0f}" if x == x.to_integral_value() else f"{x:,.2f}"


def _pct(a: Decimal, b: Decimal) -> str:
    return f"{((b - a) / abs(a) * 100).quantize(Decimal('0.1'))}%".lstrip("-")


def _moved(a: Decimal, b: Decimal) -> str:
    if a == b:
        return "stayed level"
    word = "rose" if b > a else "fell"
    return f"{word} {_pct(a, b)}" if a != 0 else f"{word} from zero"


def _ordered(keys: list[str], rows: dict) -> tuple[list[str], bool]:
    """(keys in order, whether that order is time)."""
    low = [k.lower() for k in keys]
    if all(k in MONTHS for k in low):
        return sorted(keys, key=lambda k: MONTHS.index(k.lower())), True
    if all(re.fullmatch(r"(?:q[1-4]\s*)?(?:fy)?\s*(?:19|20)\d\d(?:[-/ ]?q[1-4]|-\d\d(?:-\d\d)?)?|q[1-4]|week \d+", k) for k in low):
        return sorted(keys, key=str.lower), True
    return sorted(keys, key=lambda k: rows[k].get("#row", 0)), False


def observations(rows: OrderedDict, values: OrderedDict) -> str | None:
    """What stands out in the most recently used table, from at least two cited rows. None when there is not enough."""
    held = [ident for ident in rows if values.get(ident)]
    if not held:
        return None
    source, field = held[-1][0], held[-1][1]
    table = {ident[2]: values[ident] for ident in held if ident[0] == source and ident[1] == field}
    columns = [c for c in dict.fromkeys(c for v in table.values() for c in v if c != "#row") if all(c in v for v in table.values())]
    if len(table) < 2 or not columns:
        return None
    keys, timed = _ordered(list(table), table)
    costs = [c for c in columns if _COSTS.search(c)]
    gains = [c for c in columns if c not in costs]
    first, last = keys[0], keys[-1]
    span = f"{first} to {last}" if timed else f"{len(keys)} rows"
    facts: list[str] = []
    if timed:
        for c in (gains[:1] + costs[:1]) or columns[:2]:
            a, b = table[first][c], table[last][c]
            facts.append(f"{c} {_moved(a, b)} from {first} to {last} ({_say(a)} to {_say(b)}).")
        if gains and costs:
            g, k = gains[0], costs[0]
            if table[first][g] and table[first][k]:
                up_g = (table[last][g] - table[first][g]) / abs(table[first][g])
                up_k = (table[last][k] - table[first][k]) / abs(table[first][k])
                if up_g != up_k:
                    facts.append(f"So {g.lower()} grew {'faster' if up_g > up_k else 'more slowly'} than the recorded {k.lower()}.")
            left = {key: table[key][g] - table[key][k] for key in keys}
            facts.append(f"{g} less the recorded {k.lower()} went from {_say(left[first])} in {first} to {_say(left[last])} in {last}.")
        lead = (gains or columns)[0]
        dips = [(a, b) for a, b in zip(keys, keys[1:]) if table[b][lead] < table[a][lead]]
        if dips and table[last][lead] > table[first][lead]:
            a, b = dips[0]
            facts.append(f"It was not a steady climb: {lead.lower()} {_moved(table[a][lead], table[b][lead])} from {a} to {b}.")
        jumps = sorted(zip(keys, keys[1:]), key=lambda p: abs(table[p[1]][lead] - table[p[0]][lead]), reverse=True)
        if len(keys) > 2:
            a, b = jumps[0]
            facts.append(f"The largest single move in {lead.lower()} was {a} to {b}.")
    else:
        for c in (gains + costs)[:3]:
            hi, lo = max(keys, key=lambda k: table[k][c]), min(keys, key=lambda k: table[k][c])
            if table[hi][c] != table[lo][c]:
                facts.append(f"{c} is highest for {hi} ({_say(table[hi][c])}) and lowest for {lo} ({_say(table[lo][c])}).")
    if not facts:
        return None
    note = " These are recorded figures only; the sheet doesn't show whether they include every cost, so I wouldn't call the difference profit." if gains and costs else ""
    name = source.rsplit(".", 1)[0].replace("-", " ").replace("_", " ")
    return f"Looking at {span} in {name}: " + " ".join(facts) + note


def _kind(name: str) -> str:
    return "table" if name.lower().endswith((".csv", ".xlsx", ".xls", ".tsv")) else "text"


def _title(name: str) -> str:
    return name.rsplit(".", 1)[0].replace("-", " ").replace("_", " ")


def recommendation(names: list[str], seen: list[str], topics: list[str], measures: list[str]) -> tuple[str | None, str]:
    """(document, sentence). The reason rests on what has been discussed and on names and file kinds, and says so."""
    if not names:
        return None, "There's nothing in the library yet, so there's nothing to recommend."
    unopened = [n for n in names if n not in seen]
    if not unopened:
        return None, ("We've drawn on every document in the library. Tell me what you're trying to decide and I'll say which one "
                      "bears on it most.")
    talk = " ".join([*topics, *measures, *[_title(n) for n in seen]]).lower()
    words = set(re.findall(r"[a-z]{4,}", talk))

    def score(n):
        shared = words & set(re.findall(r"[a-z]{4,}", _title(n).lower()))
        same_kind = bool(seen) and _kind(n) == _kind(seen[-1])
        return (len(shared), same_kind, _kind(n) == "table")

    pick = max(unopened, key=score)
    if not seen:
        reason = ("it's a table, so I can compare figures in it straight away" if _kind(pick) == "table"
                  else "we haven't opened anything yet and it's a natural place to start")
    elif _kind(pick) == "table" and measures:
        reason = f"it's another table, so it may help explain the {measures[-1].lower()} figures we've been looking at"
    else:
        reason = f"we haven't opened it, and everything so far has come from {_title(seen[-1])}"
    others = [_title(n) for n in unopened if n != pick]
    rest = f" I also haven't opened {' or '.join(others)}." if others else ""
    return pick, (f"I'd look at {_title(pick)} next: {reason}. That's a reason to open it, not something I've found in it.{rest} "
                  "Shall I tell you what it covers?")
