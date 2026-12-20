"""What is SAID for an answer, as opposed to what is SHOWN. The screen keeps the full answer, evidence and citations; the
spoken version leads with the finding, in the words a person would use, and never narrates internals.

Rules (deterministic; nothing here calls a model, and nothing is computed):
  * every figure in the spoken text must already be in the answer; otherwise the composition is discarded and the answer is
    read as it is (fail closed)
  * an answer with warnings, an incomplete-evidence notice, a table or a qualification in its later sentences is never shortened
  * refusals say what the user can do, not which internal check failed
"""
from __future__ import annotations
import re
from spoken_clean import source_phrase

_LABEL = re.compile(r"\s*\[[^\]\n]*#chk_[0-9a-f]+\]")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_QUALIFIER = re.compile(r"\b(?:unless|except|however|but|only if|provided|subject to|although|though|not|never|no longer|exception|"
                        r"may|might|approximately|about|estimated|at least|at most|up to)\b", re.I)
_INVENTORY = re.compile(r"^\s*(?:there (?:is|are)|you have)\s+(\d+|no)\s+(?:indexed\s+)?documents?\b[^\n]*\n?", re.I)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+(.+?)\s*$")
_NUMBER_WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()

# Answers the engine gives when it declines. The wording is internal; what the user needs is the limitation and a way forward.
_COULD_NOT_COMPUTE = re.compile(r"could not be completed|could not be turned into|did not match the question or the table|operation proposed", re.I)
_NOT_FOUND = re.compile(r"^\s*I don'?t know based on the available evidence\.?\s*$", re.I)
_SHORT_LONG = 70


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUMBER.findall(text)}


def _count_word(n: int) -> str:
    return _NUMBER_WORDS[n] if 0 <= n < len(_NUMBER_WORDS) else str(n)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", re.sub(r"\s+", " ", text).strip()) if s.strip()]


def _listing(lines: list[str]) -> list[str]:
    items = []
    for l in lines:
        m = _BULLET.match(l)
        if m:
            items.append(m[1])
    return items


def compose(question: str, answer: str, abstained: bool, citations: list[dict] | None = None, *, warned: bool = False) -> list[str] | None:
    """Spoken sentences for the answer, or None to speak it as it is."""
    if warned:
        return None
    text = _LABEL.sub("", answer or "").strip()
    if not text:
        return None
    # A calculation shows its working on screen; aloud, only the result is said (operators would be read as noise).
    worked = re.fullmatch(r"[\d\s().+*/,-]+=\s*(.+?)", text)
    if worked:
        return [f"That comes to {worked[1].rstrip('.')}."]
    if abstained:
        return _decline(text)
    out = _inventory(text) or _bullets(text) or _long_prose(text)
    if out is None:
        return None
    spoken = " ".join(out)
    fixed = ("There's more detail on your screen.", "The full list is on your screen.")
    checked = " ".join(x for x in out if x not in fixed)
    if not _numbers(spoken) <= _numbers(text):          # never a figure the engine did not give
        return None
    if not faithful(checked, text):                       # nor a figure bound to other words, a flipped direction or a lost negation
        return None
    return out


_DIRECTION = {"higher": 1, "more": 1, "greater": 1, "larger": 1, "up": 1, "increase": 1, "increased": 1, "rose": 1, "grew": 1,
              "lower": -1, "less": -1, "fewer": -1, "smaller": -1, "down": -1, "decrease": -1, "decreased": -1, "fell": -1, "dropped": -1,
              "before": -2, "after": 2, "earlier": -2, "later": 2}
_NEGATION = re.compile(r"\b(?:not|no|never|none|neither|nor|cannot|can't|won't|isn't|aren't|wasn't|weren't|doesn't|don't|without|unless|except)\b", re.I)
_FILLER = set("the a an of in on at to for and or is are was were be by with from that this it its as than then there their".split())


def _near(text: str, width: int = 3) -> dict[str, set[str]]:
    """For each figure, the content words within `width` words on either side, in its own sentence."""
    out: dict[str, set[str]] = {}
    for sent in _sentences(text):
        words = re.findall(r"[A-Za-z]+|\d[\d,]*(?:\.\d+)?", sent.lower())
        for i, w in enumerate(words):
            if w[0].isdigit():
                near = {x for x in words[max(0, i - width):i + width + 1] if not x[0].isdigit() and x not in _FILLER}
                out.setdefault(w.replace(",", "").rstrip("."), set()).update(near)
    return out


def faithful(spoken: str, original: str) -> bool:
    """A shorter wording may not change what a figure refers to, which way a comparison runs or whether something is negated.
    Everything checked is a property of the words themselves; nothing is inferred."""
    sw, ow = re.findall(r"[a-z']+", spoken.lower()), re.findall(r"[a-z']+", original.lower())
    sdir = [_DIRECTION[w] for w in sw if w in _DIRECTION]
    odir = [_DIRECTION[w] for w in ow if w in _DIRECTION]
    if any(d not in odir for d in sdir):
        return False
    if len(_NEGATION.findall(spoken)) > len(_NEGATION.findall(original)):
        return False
    o_near = _near(original, 4)
    oset = set(ow)
    for num, near in _near(spoken, 3).items():
        if num in o_near and any(w in oset and w not in o_near[num] for w in near):
            return False                                # the figure now sits among other words than it did in the answer
    # entities in front of a comparison must keep their order: "A ... higher than B" may not become "B ... higher than A"
    for m in re.finditer(r"([A-Z][\w']*)\W+(?:\w+\W+){0,6}?(?:higher|lower|more|less|greater|smaller) than\W+([A-Z][\w']*)", spoken):
        a, b = m[1], m[2]
        if re.search(rf"{re.escape(b)}\W+(?:\w+\W+){{0,6}}?(?:higher|lower|more|less|greater|smaller) than\W+{re.escape(a)}", original):
            return False
    return True


def _decline(text: str) -> list[str] | None:
    if _NOT_FOUND.match(text):
        return ["I couldn't find that in your documents."]
    if _COULD_NOT_COMPUTE.search(text):
        m = re.search(r"\bin ([\w.\- ]+\.(?:xlsx|xls|csv|pdf|docx))", text, re.I)
        where = f" from {source_phrase(m[1])}" if m else ""
        return [f"I couldn't work that out reliably{where}, so I won't give a figure.",
                "Try naming the exact items or periods you mean."]
    return None


def _inventory(text: str) -> list[str] | None:
    m = _INVENTORY.match(text)
    if not m:
        return None
    rest = text[m.end():]
    names = [n for n in _listing(rest.split("\n"))]
    if m[1].lower() == "no" or not names:
        return None
    phrases = [source_phrase(n) for n in names]
    n = len(phrases)
    count = _count_word(n)
    if n <= 6:
        body = ", ".join(phrases[:-1]) + f", and {phrases[-1]}" if n > 2 else " and ".join(phrases)
        return [f"You have {count} document{'s' if n != 1 else ''}: {body}."]
    return [f"You have {n} documents. The first few are {', '.join(phrases[:3])}.", "The full list is on your screen."]


def _bullets(text: str) -> list[str] | None:
    lines = text.split("\n")
    items = _listing(lines)
    if len(items) < 2:
        return None
    intro = [l.strip() for l in lines if l.strip() and not _BULLET.match(l)]
    # Computation output ("- Revenue where Month is March: 10450") is rendered by the difference composer in the runtime.
    if any(re.search(r"\bwhere\b.*:\s*-?[\d,]+", i) for i in items) or any(re.match(r"^(?:Difference|Total|Sum|Average)\b", i) for i in items):
        return None
    if len(items) > 6:
        lead = intro[0] if intro else "There are several items."
        return [_sentences(lead)[0] if _sentences(lead) else lead, "The full list is on your screen."]
    if any(len(i.split()) > 14 for i in items):
        return None
    ordinals = ["First", "Second", "Third", "Fourth", "Fifth", "Sixth"]
    spoken = [f"{ordinals[k]}, {i.rstrip('.').strip()[0].lower() + i.rstrip('.').strip()[1:]}." if not re.match(r"^[A-Z0-9]{2,}", i) else f"{ordinals[k]}, {i.rstrip('.')}." for k, i in enumerate(items)]
    return intro[:1] + spoken if intro else spoken


def _long_prose(text: str) -> list[str] | None:
    if "\n" in text.strip() or len(text.split()) <= _SHORT_LONG:
        return None
    sents = _sentences(text)
    if len(sents) < 4:
        return None
    head, tail = sents[:2], sents[2:]
    if any(_QUALIFIER.search(s) for s in tail):
        return None                                      # something that could change the meaning is further down: read it all
    if _numbers(" ".join(tail)) - _numbers(" ".join(head)):
        return None                                      # figures further down are part of the answer
    return head + ["There's more detail on your screen."]
