"""Conservative, auditable corrections of recognizer output for Indian currency terms.

The original transcript is always returned unchanged next to the corrected one. A word is changed only where the
surrounding tokens make the reading unambiguous; anything doubtful is flagged and left as recognized. Digits are never
edited, so an amount can never change value here."""
from __future__ import annotations
import re

_NUM = r"(?:\d[\d,]*(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred)"

# (rule name, pattern, replacement)
_SAFE = [
    # "12 lack" is not English; "a lack of" and "no lack" are not preceded by a number
    ("lack->lakh", re.compile(rf"\b({_NUM})([\s-]+)(?:lack|lac|lak|lakhh)(s?)\b(?!\s+of\b)", re.I), r"\1\2lakh\3"),
    # only inside an amount already introduced by "rupees ... and N pays"
    ("pays->paise", re.compile(rf"\b(rupees?\b[^.?!]{{0,40}}?\band\s+{_NUM}(?:[\s-]+{_NUM})?\s+)(?:pays|pice|paisey)\b", re.I),
     r"\1paise"),
    ("crores-spelling", re.compile(rf"\b({_NUM})([\s-]+)(?:crorre|krore|karor)(s?)\b", re.I), r"\1\2crore\3"),
]
_DOUBT = [
    ("'core' after a number may be 'crore' (or CPU cores)", re.compile(rf"\b{_NUM}[\s-]+cores?\b", re.I)),
    ("'crow', 'grow' or 'crew' after a number may be 'crore'", re.compile(rf"\b{_NUM}[\s-]+(?:crows?|grows?|crews?|crawl)\b", re.I)),
    ("'ruby' or 'rupee' sounds: confirm the currency", re.compile(rf"\b{_NUM}[\s-]+(?:rubies|ruby|rupay)\b", re.I)),
    ("'pays' after a number may be 'paise'", re.compile(rf"\b{_NUM}\s+pays\b", re.I)),
    ("'lack of' after a number may be 'lakh of'", re.compile(rf"\b{_NUM}\s+lack\s+of\b", re.I)),
    ("'fifteen/fifty'-type words are often confused; confirm the figure",
     re.compile(r"\b(?:thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|thirty|forty|fifty|sixty|seventy|eighty|ninety)\b", re.I)),
]


def correct(text: str) -> dict:
    out, corrections = text, []
    for name, pat, repl in _SAFE:
        for m in list(pat.finditer(out)):
            corrections.append({"rule": name, "from": m[0], "to": m.expand(repl)})
        out = pat.sub(repl, out)
    flags = [{"why": why, "span": m[0]} for why, pat in _DOUBT for m in pat.finditer(out)]
    return {"original": text, "text": out, "corrections": corrections, "flags": flags}

