"""A rule stated for a range ("Grade 5 and above") applies to a value inside the range.

The prose path sometimes answers "the context does not specify the notice period for Grade 6" and then, in the same breath, quotes
"Employees at Grade 5 and above must give 3 months notice". Whether the question's value lies inside a range a retrieved passage states
is a comparison of two numbers, so code does it: it finds, in the passages the model was shown, sentences that bind a rule to a
labelled number with an open or closed range ("Grade 5 and above", "Grades 3 to 6", "Band 2 or below") and keeps those whose range
holds the labelled number the question names ("Grade 6"). Two uses: a note to the model naming the clause, and, when the answer still
says the passages do not specify what that clause specifies, a replacement that quotes the clause verbatim with its citation.

Limits: only "<Label> <number>" pairs with a capitalised label of the same word on both sides; ranges in words ("senior grades"),
mixed labels, or a question that names two values of the label are left to the model. When two covering clauses differ, nothing is
asserted.
"""

from __future__ import annotations

import re

_LABEL_NUM = re.compile(r"\b([A-Z][a-z]{2,})\s+(\d{1,3})\b")
# A label written in lower case counts only when it is one of these ("grade 6"): any capitalised word + number is a label, but
# "page 12" or "room 4" in lower case is not a rank.
_RANK_WORDS = ("grade", "band", "level", "tier", "class", "category", "step", "rank", "scale", "stage", "bracket", "zone", "group")
_LOWER_LABEL_NUM = re.compile(rf"\b({'|'.join(_RANK_WORDS)})\s+(\d{{1,3}})\b")
_NOT_SCOPE = frozenset("january february march april may june july august september october november december monday tuesday wednesday "
                       "thursday friday saturday sunday i".split())
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_ABSENT = re.compile(
    r"\b(?:does|do|did) not (?:specify|state|mention|provide|say|include|give|list|show)\b|\bnot (?:specified|stated|mentioned|provided)\b"
    r"|\bno (?:information|mention)\b", re.I)


def _ranges(label: str):
    word = re.escape(label)
    num = r"(\d{1,3})"
    yield re.compile(rf"\b{word}s?\s+{num}\s*(?:and|or)\s+(?:above|over|higher|upwards|more|greater)\b", re.I), "min"
    yield re.compile(rf"\b{word}s?\s+{num}\s*\+", re.I), "min"
    yield re.compile(rf"\b(?:at least|from)\s+{word}\s+{num}\b(?!\s*(?:to|-|\u2013))", re.I), "min"
    yield re.compile(rf"\b{word}s?\s+{num}\s*(?:and|or)\s+(?:below|under|lower|less|fewer)\b", re.I), "max"
    yield re.compile(rf"\b(?:up to|below|under)\s+{word}\s+{num}\b", re.I), "max_excl"
    yield re.compile(rf"\b{word}s?\s+{num}\s*(?:to|-|\u2013|through)\s*(?:{word}\s+)?{num}\b", re.I), "span"
    yield re.compile(rf"\b{word}s?\s+between\s+{num}\s+and\s+{num}\b", re.I), "span"
    yield re.compile(rf"\b(?:above|over|more than|greater than|higher than|exceeding|beyond)\s+{word}\s+{num}\b", re.I), "min_excl"


def asked(question: str) -> tuple[str, int] | None:
    """The one "<Label> <number>" the question names, or None when it names none or several different ones."""
    found = {(m.group(1).lower(), int(m.group(2))) for m in _LABEL_NUM.finditer(question)}
    found |= {(m.group(1).lower(), int(m.group(2))) for m in _LOWER_LABEL_NUM.finditer(question)}
    if len(found) != 1:
        return None
    label, number = next(iter(found))
    return label, number


def _scope_words(text: str, label: str) -> set[str]:
    """Capitalised words that name a team, place or document inside ``text`` (not its first word, the label, months or days)."""
    words = re.findall(r"[A-Za-z][A-Za-z'-]+", text)
    return {w.lower() for w in words[1:] if w[0].isupper() and w.lower() not in _NOT_SCOPE and w.lower().rstrip("s") != label.rstrip("s")}


def covering(question: str, passages: list[tuple[str, str]]) -> list[tuple[str, str, str]]:
    """``[(chunk_id, sentence, range text)]``: ranges, in sentences of the passages, that hold the question's labelled number.
    A sentence scoped to something the question does not name (another team, site or document) is not applied."""
    want = asked(question)
    if want is None:
        return []
    label, number = want
    out: list[tuple[str, str, str]] = []
    named = _scope_words(question, label)
    for chunk_id, text in passages:
        for sentence in (s.strip() for s in _SENTENCE.split(text or "") if s and s.strip()):
            if not re.search(r"\d", sentence) or _scope_words(sentence, label) - named:
                continue
            for pattern, kind in _ranges(label):
                for m in pattern.finditer(sentence):
                    low = int(m.group(1))
                    high = int(m.group(2)) if kind == "span" else None
                    ok = (kind == "min" and number >= low) or (kind == "min_excl" and number > low) or (kind == "max" and number <= low) \
                        or (kind == "max_excl" and number < low) or (kind == "span" and high is not None and low <= number <= high)
                    if ok:
                        out.append((chunk_id, sentence[:400], m.group(0)))
    return out


def one_clause(question: str, passages: list[tuple[str, str]]) -> tuple[str, str, str] | None:
    """The single covering clause, or None when there is none or the covering clauses differ."""
    found = covering(question, passages)
    # Several covering ranges must be one and the same clause (the same passage text repeated), never two different rules.
    return found[0] if found and len({(f[1], f[2].lower()) for f in found}) == 1 else None


def model_note(question: str, passages: list[tuple[str, str]], label_of=None) -> str:
    clause = one_clause(question, passages)
    if clause is None:
        return ""
    chunk_id, sentence, span = clause
    tag = f" {label_of(chunk_id)}" if label_of and label_of(chunk_id) else ""
    return (f"\n\nThe question names a value that lies inside a range one passage states: the clause \"{sentence}\"{tag} covers it "
            f"(\"{span}\"). Apply that clause to the value asked about and say which range covers it; do not say the context does not "
            "specify it.")


def says_unspecified(answer: str) -> bool:
    return bool(_ABSENT.search(answer))


def repair(question: str, answer: str, passages: list[tuple[str, str]], label_of) -> str | None:
    """A replacement answer when ``answer`` says the passages do not specify what a covering clause specifies; None otherwise."""
    if not says_unspecified(answer):
        return None
    clause = one_clause(question, passages)
    if clause is None:
        return None
    chunk_id, sentence, span = clause
    label = label_of(chunk_id)
    if not label:
        return None
    want = asked(question)
    return (f"{sentence} {label}\n"
            f"The value asked about ({want[0].capitalize()} {want[1]}) lies in the range \"{span}\" of this clause, so the clause applies to it.")
