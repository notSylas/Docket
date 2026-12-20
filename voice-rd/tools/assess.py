"""Is there material uncertainty in what was heard? Deterministic; nothing here rewrites the transcript.

Ask only when (1) a second, different recognizer heard a material item differently, (2) the recognizer itself was very
unsure of a word that carries one, or (3) the text contradicts itself. A number on its own is not a reason.
Agreement between two recognizers is not proof: they can share an error. See bench/compare_stt.py for measured rates."""
from __future__ import annotations
import re
from collections import Counter

from speech_norm import words_to_number

LOW_CONFIDENCE = 0.35  # development threshold on whisper.cpp word probability; not a calibrated probability

_UNITS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_SCALES = ("hundred", "thousand", "lakh", "lakhs", "million", "crore", "crores", "billion")
_NUMWORDS = set(_UNITS) | set(_TENS) | set(_SCALES)
_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "1st": 1, "2nd": 2, "3rd": 3, "4th": 4}
_MONTHS = "january february march april may june july august september october november december".split()
_NEG = re.compile(r"\b(?:not|no|never|none|nothing|neither|nor|without|except|excluding|cannot|\w+n't)\b")
_UNITWORDS = {"percent": "%", "percentage": "%", "rupees": "INR", "rupee": "INR", "rs": "INR", "inr": "INR", "₹": "INR",
              "dollars": "USD", "dollar": "USD", "$": "USD", "usd": "USD", "paise": "paise",
              "kg": "kg", "kilograms": "kg", "kilometres": "km", "kilometers": "km", "km": "km", "days": "day", "day": "day", "hours": "hour"}


def _say_number(toks: list[str]) -> int | float | None:
    toks = [{"lakhs": "lakh", "crores": "crore"}.get(t, t) for t in toks]
    # "twenty twenty-five" and "nineteen ninety nine" are years, not sums
    if len(toks) >= 2 and not any(t in _SCALES for t in toks) and toks[0] in ("nineteen", "twenty"):
        rest = words_to_number(" ".join(toks[1:]))
        if rest is not None and 10 <= rest <= 99:
            return (19 if toks[0] == "nineteen" else 20) * 100 + int(rest)
    v = words_to_number(" ".join(toks))
    return None if v is None else (int(v) if v == int(v) else float(v))


def canonical(text: str) -> str:
    """One spelling for the ways recognizers write the same thing."""
    s = text.lower().replace("’", "'")
    s = re.sub(r"(?<=\d),(?=\d)", "", s)
    s = re.sub(r"\bf\.?\s?y\.?(?=\W|\d)", "fy ", s)
    s = re.sub(r"\b(?:financial|fiscal) year\b", "fy ", s)
    s = re.sub(r"\bq\s?\.?\s?(one|two|three|four)\b", lambda m: f"q{_UNITS.index(m[1])}", s)
    s = re.sub(r"\bq[\s.-]+([1-4])\b", r"q\1", s)
    s = re.sub(r"\b(first|second|third|fourth|1st|2nd|3rd|4th) quarter\b", lambda m: f"q{_ORD[m[1]]}", s)
    s = re.sub(r"\bquarter ([1-4]|one|two|three|four)\b", lambda m: f"q{m[1] if m[1].isdigit() else _UNITS.index(m[1])}", s)
    s = re.sub(r"\bper cent\b", "percent", s)
    # "5 lakh" and "five lakh" are the same amount
    mult = {"hundred": 100, "thousand": 10**3, "lakh": 10**5, "lakhs": 10**5, "million": 10**6, "crore": 10**7, "crores": 10**7, "billion": 10**9}
    s = re.sub(r"\b(\d+(?:\.\d+)?)\s+(" + "|".join(mult) + r")\b",
               lambda m: f"{round(float(m[1]) * mult[m[2]], 2):.10g} {m[2]}" if float(m[1]) < mult[m[2]] else m[0], s)
    out, run = [], []

    def flush():
        # "twenty twenty-five twenty-six" is a year and then another number
        while len(run) >= 2 and run[0] in ("nineteen", "twenty") and not any(t in _SCALES for t in run):
            n = next((k for k in (3, 2) if len(run) >= k and (v := _say_number(run[:k])) is not None and v > 1900), None)
            if n is None:
                break
            out.append(str(_say_number(run[:n])))
            del run[:n]
        if run:
            v = None if all(t in _SCALES for t in run) else _say_number(run)
            out.extend(run if v is None else [str(v)] + [t for t in run[-1:] if t in _SCALES and t != "hundred"])
            run.clear()

    for tok in re.findall(r"q[1-4]|\d+(?:\.\d+)?|[a-z]+(?:'[a-z]+)?|[%₹$]", s):
        if tok in _NUMWORDS or (tok == "and" and run and run[-1] in _SCALES) or (tok == "point" and run):
            run.append(tok)
        else:
            flush()
            out.append(tok)
    flush()
    return " ".join(out)


def items(text: str, vocabulary: list[str] = ()) -> Counter:
    """The things that would change the answer if misheard."""
    c = canonical(text)
    got: Counter = Counter()
    # financial years: "fy 2025 26", "fy 2025 to 2026", "fy 25 26" all mean the year that starts in 2025
    def year(m):
        a = int(m[1]) if len(m[1]) == 4 else 2000 + int(m[1])
        if m[2]:
            b = int(m[2]) if len(m[2]) == 4 else a // 100 * 100 + int(m[2])
            got[f"FY{a}" if b == a + 1 else f"inconsistent years {a} and {b}"] += 1
        else:
            got[f"FY{a}"] += 1
        return " "
    c = re.sub(r"\bfy (\d{4}|\d{2})(?: (?:to )?(\d{4}|\d{2})\b)?", year, c)
    for q in re.findall(r"\bq([1-4])\b", c):
        got[f"Q{q}"] += 1
    c = re.sub(r"\bq[1-4]\b", " ", c)
    for n in re.findall(r"\d+(?:\.\d+)?", c):
        got[n.rstrip("0").rstrip(".") if "." in n else n] += 1
    words = c.split()
    for i, w in enumerate(words):
        if w in _MONTHS and (w != "may" or (i and words[i - 1] in ("in", "of", "for", "since", "until", "till", "by"))):
            got[w.capitalize()] += 1
        if w in _UNITWORDS or w in "%₹$":
            got[_UNITWORDS.get(w, "%" if w == "%" else w)] += 1
        elif w == "%":
            got["%"] += 1
    for _ in _NEG.findall(text.lower().replace("’", "'")):
        got["not"] += 1
    said = f" {canonical(text)} "
    for name in vocabulary:  # a document is named by its leading words: "board memo", "ops review"
        lead = []
        for w in re.findall(r"[a-z]+|\d+", name.rsplit(".", 1)[0].lower()):
            if w.isdigit() or w in ("q", "fy"):
                break
            lead.append(w)
        if len(lead) >= 2 and f" {' '.join(lead[:2])} " in said:
            got[" ".join(lead[:2])] += 1
    return got


def assess(text: str, alternative: str | None = None, words: list | None = None, vocabulary: list[str] = ()) -> dict:
    """-> {"risks": [...], "heard": items only in `text`, "other": items only in `alternative`}; empty risks: just send it."""
    a = items(text, vocabulary)
    risks, mine, theirs = [], [], []
    bad = [k for k in a if k.startswith("inconsistent")]
    if bad:
        risks.append(bad[0])
    if alternative is not None and alternative.strip():
        b = items(alternative, vocabulary)
        mine, theirs = sorted((a - b).elements()), sorted((b - a).elements())
        if mine or theirs:
            risks.append("two recognizers disagree")
    for w, p in words or []:
        if p < LOW_CONFIDENCE and items(w):
            risks.append(f"unsure of '{w.strip()}'")
            break
    return {"risks": risks, "heard": mine, "other": theirs}
