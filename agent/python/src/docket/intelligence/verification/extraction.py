"""Splitting a finished answer into atomic claims and tying each to its citations.

Deterministic and conservative: a claim is one sentence (or list item), never
rewritten. The citation tags written in that sentence are its citations; a
sentence with none is marked as inheriting the answer's citations, and the
verifier will not use that to contradict it.
"""

from __future__ import annotations

import re

from docket.prompts.shared import ABSTENTION_PHRASE
from docket.intelligence.query.citations import CITATION_TAG_RE
from docket.intelligence.verification.models import Claim, ClaimKind
from docket.intelligence.verification.values import (
    mask_dates,
    parse_dates,
    parse_jurisdictions,
    parse_numbers,
    parse_party_names,
)

_ABBREVIATIONS = frozenset(
    ["inc", "corp", "co", "ltd", "llc", "llp", "lp", "no", "nos", "mr", "mrs", "ms", "dr", "st", "sec", "art", "cl", "vs", "v", "etc", "eg", "ie", "cf", "al", "fig", "approx", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "s.a", "n.v"]
)
_REFERENCE_WORDS = frozenset(["section", "sec", "article", "clause", "paragraph", "para", "exhibit", "schedule", "appendix", "annex", "item"])
_OPEN, _CLOSE = "", ""
_QUOTE_RE = re.compile(r'"[^"\n]*"|“[^”\n]*”')
_BULLET_RE = re.compile(r"^\s*(?:[-*•]+|\d{1,2}[.)])\s+")
_BOUNDARY_RE = re.compile(rf"[.!?]+(?:\s*{_OPEN}T\d+{_CLOSE})*\s+")

_EXCEPTION_RE = re.compile(r"\b(?:except|unless|excluding|excludes|other than|save for|exception)\b", re.IGNORECASE)
_CONDITION_RE = re.compile(r"\b(?:if|provided that|subject to|in the event|upon|conditional|only when|where)\b", re.IGNORECASE)
_NEGATION_RE = re.compile(
    r"\b(?:not|no|never|nothing|neither|nor|cannot|without|none|does not|do not|may not|shall not|is not|are not)\b", re.IGNORECASE
)
_RELATION_RE = re.compile(
    r"\b(?:between|counterpart(?:y|ies)|assign|terminate|renew|grants?|exclusive|obligat\w+|requires?|restricts?|"
    r"licens\w+|owns?|employs?|supplies|distribut\w+)\b", re.IGNORECASE
)


def _split_sentences(line: str) -> list[str]:
    pieces, start = [], 0
    for m in _BOUNDARY_RE.finditer(line):
        before = line[start : m.start()].split()
        last = before[-1].lower().strip(".,;:()\"'") if before else ""
        if last in _ABBREVIATIONS or (len(last) == 1 and last.isalpha()):
            continue
        if len(before) >= 2 and re.fullmatch(r"\d+(?:\.\d+)*", last) and before[-2].lower().strip("([") in _REFERENCE_WORDS:
            continue  # "Section 24. GOVERNING LAW": a numbered heading, not a sentence end
        pieces.append(line[start : m.end()].strip())
        start = m.end()
    tail = line[start:].strip()
    if tail:
        pieces.append(tail)
    return pieces


def _kind(text: str) -> ClaimKind:
    if parse_jurisdictions(text):
        return ClaimKind.GOVERNING_LAW
    if parse_dates(text):
        return ClaimKind.DATE
    if parse_numbers(mask_dates(text)):
        return ClaimKind.NUMBER
    if parse_party_names(text):
        return ClaimKind.PARTY
    if _EXCEPTION_RE.search(text):
        return ClaimKind.EXCEPTION
    if _CONDITION_RE.search(text):
        return ClaimKind.CONDITION
    if _NEGATION_RE.search(text):
        return ClaimKind.NEGATION
    if _RELATION_RE.search(text):
        return ClaimKind.RELATIONSHIP
    return ClaimKind.OTHER


def _describe(text: str, kind: ClaimKind) -> dict[str, str | None]:
    """entity / attribute / value / unit as written in the sentence. Best effort:
    descriptive metadata only, the checks read the sentence itself."""
    out: dict[str, str | None] = {"entity": None, "attribute": None, "value": None, "unit": None}
    names = parse_party_names(text)
    out["entity"] = names[0] if names else None
    if kind is ClaimKind.GOVERNING_LAW:
        out.update(attribute="governing law", value=parse_jurisdictions(text)[0])
    elif kind is ClaimKind.DATE:
        iso = min(parse_dates(text)[0].isos)
        out.update(attribute="date", value=iso)
    elif kind is ClaimKind.NUMBER:
        first = parse_numbers(mask_dates(text))[0]
        out.update(attribute=" ".join(sorted(first.context)[:3]) or None, value=format(first.value, "f"),
                   unit=first.unit_key)
    elif kind is ClaimKind.PARTY:
        out.update(attribute="party", value=names[0])
    return out


def extract_claims(answer: str, *, calculation: dict | None = None) -> list[Claim]:
    """The answer's claims, in order. An abstention has none."""
    if not answer or answer.strip() == ABSTENTION_PHRASE:
        return []
    tags: list[str] = []

    def hide_tag(m: re.Match) -> str:
        tags.append(m.group(0))
        return f"{_OPEN}T{len(tags) - 1}{_CLOSE}"

    work = CITATION_TAG_RE.sub(hide_tag, answer)
    quotes: list[str] = []

    def hide_quote(m: re.Match) -> str:
        quotes.append(m.group(0))
        return f"{_OPEN}Q{len(quotes) - 1}{_CLOSE}"

    work = _QUOTE_RE.sub(hide_quote, work)
    work = work.replace("**", "").replace("__", "")

    def restore(text: str, *, keep_tags: bool) -> str:
        text = re.sub(rf"{_OPEN}Q(\d+){_CLOSE}", lambda m: quotes[int(m.group(1))], text)
        return re.sub(rf"{_OPEN}T(\d+){_CLOSE}", lambda m: tags[int(m.group(1))] if keep_tags else "", text)

    # A block is a run of lines with no blank line between; every bullet is its own block.
    blocks: list[list[tuple[str, list[str]]]] = [[]]
    for raw_line in work.splitlines():
        if not raw_line.strip():
            blocks.append([])
            continue
        if _BULLET_RE.match(raw_line) and blocks[-1]:
            blocks.append([])
        line = _BULLET_RE.sub("", raw_line).strip().lstrip("#").strip()
        for piece in _split_sentences(line):
            own = [tags[int(i)] for i in re.findall(rf"{_OPEN}T(\d+){_CLOSE}", piece)]
            text = " ".join(restore(piece, keep_tags=False).split())
            if not re.search(r"[A-Za-z0-9]", text):
                if blocks[-1] and own:  # a citation tag standing alone belongs to the previous sentence
                    blocks[-1][-1][1].extend(own)
                elif own:
                    blocks[-1].append(("", own))
                continue
            blocks[-1].append((text, own))
    merged: list[list[tuple[str, list[str]]]] = []
    for block in blocks:
        if merged and block and all(not text for text, _ in block):
            # a block of citation tags alone (after a blank line) belongs to the block before it
            merged[-1].append(("", [t for _, own in block for t in own]))
        elif block:
            merged.append(block)
    blocks = merged
    claims: list[Claim] = []
    all_tags = list(dict.fromkeys(t for block in blocks for _, own in block for t in own))
    for block in blocks:
        block_tags = list(dict.fromkeys(t for _, own in block for t in own))
        for text, own in block:
            if not text:
                continue
            words = text.split()
            if len(words) < 3 or (text.endswith(":") and len(words) <= 14):
                continue  # a heading or a lead-in such as "Specifically:", not a claim
            own = list(dict.fromkeys(own))
            scope, labels = ("sentence", own) if own else (("block", block_tags) if block_tags else ("answer", all_tags))
            kind = _kind(text)
            claims.append(Claim(
                text=text, kind=kind, citation_labels=tuple(labels), citation_scope=scope,
                index=len(claims), calculation=calculation, **_describe(text, kind),
            ))
    return claims
