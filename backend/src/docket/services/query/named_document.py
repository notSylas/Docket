"""Named-document-first retrieval (EXPERIMENTAL, off by default).

A question such as "Under the <title> with <party>, ..." says which document it
is about. Those words then dominate both searches, so the clause actually asked
for ranks low. This module decides, from the library's own text and without a
model, whether the question names exactly one document; the caller then searches
inside that document for the rest of the question.

It can only narrow: candidates are the versions the caller is already allowed to
search. It has no list of document types or subjects. It works from:

* the capitalised names in the question;
* each document's file name and opening passages (where a document says what it
  is and who it is between);
* the keyword index, to tell whether a name occurs anywhere at all.

Outcomes
--------
resolved   one document (all byte-identical copies) matches at least two of the
           names, such as its title and a party; search inside it.
ambiguous  two or more different documents match the same two or more names.
unknown    the question names something no searchable document contains, in the
           same breath as names that do match; answering would mean substituting
           another document.
none       no document is clearly named; search as usual.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from pathlib import PurePath
from typing import Callable, Iterable, Sequence

from sqlalchemy import Engine, bindparam, text

from docket.services.query.signals import load_eligible_versions

#: Characters of a document's opening passages that identify it.
OPENING_CHARS = 4000
#: Chunks read to build that opening.
OPENING_CHUNKS = 8
#: A retrieval query keeps the original wording when fewer words would remain.
MIN_QUERY_WORDS = 3

_PIECE = re.compile(r"[^\W_](?:[\w&.'’\-]*[^\W_])?\.?|&|[,;:()\[\]\"“”?!]")
#: Lower-case words that may sit inside a name ("Bank of the North").
_JOINERS = {"of", "and", "&", "the", "for", "de"}
#: English function and question words: capitalised only because they open a
#: sentence, so never the start or end of a name.
_FUNCTION_WORDS = frozenset(
    "a an and any are as at be been being between both but by can compare could describe did do does each "
    "explain find for from give had has have how i if in into is it its list may me might must name of on or "
    "our over per please quote shall should show state summarise summarize tell than that the their there "
    "these this those to under was we were what when where whether which while who whom whose why will with "
    "within would you your according".split()
)


def normalise(value: str) -> list[str]:
    value = unicodedata.normalize("NFKC", value).casefold()
    value = re.sub(r"['’]s(?![^\W_])", "", value)
    return re.findall(r"[^\W_]+", value)


@dataclass(frozen=True)
class Name:
    """A capitalised name in the question, with where it stands there."""

    tokens: tuple[str, ...]
    start: int
    end: int
    all_caps: bool
    words: tuple[tuple[str, int, int, bool], ...] = ()  # (word, start, end, capitalised)

    def parts(self) -> list["Name"]:
        """The names on either side of "and" / "&", for when the whole is no name."""
        groups: list[list[tuple[str, int, int, bool]]] = [[]]
        for word in self.words:
            if word[0].casefold() in ("and", "&"):
                groups.append([])
            else:
                groups[-1].append(word)
        if len(groups) < 2:
            return []
        return [n for group in groups if (n := _name(group)) is not None and n.usable]

    @property
    def usable(self) -> bool:
        """Two words or more, or one word written as an acronym-like name. A
        single ordinary capitalised word (a place, a month) never names a
        document, and neither does an amount or a code ("GBP 15", "FV-4047")."""
        lettered = sum(any(c.isalpha() for c in t) for t in self.tokens)
        return lettered >= 2 or (len(self.tokens) == 1 and self.all_caps and len(self.tokens[0]) >= 4)


def _name(words: Sequence[tuple[str, int, int, bool]]) -> Name | None:
    words = list(words)
    while words and words[0][0].casefold().rstrip(".") in _FUNCTION_WORDS | _JOINERS:
        words.pop(0)
    while words and (words[-1][0].casefold().rstrip(".") in _FUNCTION_WORDS | _JOINERS or words[-1][0] == ","):
        words.pop()
    spoken = " ".join(w[0] for w in words if w[0] != ",")
    tokens = tuple(normalise(spoken))
    if not tokens:
        return None
    letters = "".join(c for c in spoken if c.isalpha())
    return Name(tokens, words[0][1], words[-1][2], bool(letters) and letters.isupper(), tuple(words))


def question_names(question: str) -> list[Name]:
    names: list[Name] = []
    run: list[tuple[str, int, int, bool]] = []

    def flush() -> None:
        if (name := _name(run)) is not None:
            names.append(name)
        run.clear()

    pieces = list(_PIECE.finditer(question))
    for index, piece in enumerate(pieces):
        word = piece.group()
        following = pieces[index + 1].group() if index + 1 < len(pieces) else ""
        capitalised = word[:1].isupper() or bool(run and word[:1].isdigit())  # "Acme 2005 Limited"
        if (
            capitalised
            or (run and word.casefold() in _JOINERS)
            or (run and word == "," and following[:1].isupper() and len(following.rstrip(".")) <= 4)  # "Acme, Inc."
        ):
            run.append((word, piece.start(), piece.end(), capitalised))
        else:
            flush()
    flush()
    return [n for n in names if n.usable]


def _contains(haystack: Sequence[str], needle: Sequence[str]) -> bool:
    n = len(needle)
    first = needle[0]
    return any(haystack[i] == first and list(haystack[i : i + n]) == list(needle) for i in range(len(haystack) - n + 1))


@dataclass(frozen=True)
class Candidate:
    """One distinct document: every byte-identical version of it."""

    key: str
    version_ids: tuple[str, ...]
    name: str
    identity: tuple[str, ...]


@dataclass(frozen=True)
class Resolution:
    status: str  # resolved | ambiguous | unknown | none
    version_ids: tuple[str, ...] = ()
    file_names: tuple[str, ...] = ()
    query: str = ""  # the question with the document's names removed
    reason: str = ""


def identity_tokens(file_name: str, opening: str) -> tuple[str, ...]:
    stem = PurePath(file_name).stem
    split = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem)
    # "|" keeps a name from matching across two of these parts.
    parts = [normalise(stem), normalise(split), normalise(opening)]
    return tuple(parts[0] + ["|"] + parts[1] + ["|"] + parts[2])


def _prefixes(tokens: Sequence[str]) -> Iterable[tuple[str, ...]]:
    """The whole name, then shorter leading parts. A name's distinctive words come
    first, so a trailing part never counts; a leading part must still be at least
    half the name, hold two words of substance and not stop on a joining word."""
    yield tuple(tokens)
    minor = _FUNCTION_WORDS | _JOINERS
    for length in range(len(tokens) - 1, max(1, (len(tokens) - 1) // 2), -1):
        part = tuple(tokens[:length])
        if part[-1] not in minor and sum(t not in minor for t in part) >= 2:
            yield part


def resolve(
    question: str,
    candidates: Sequence[Candidate],
    holders: Callable[[tuple[str, ...]], set[str]],
) -> Resolution:
    """Decide which candidate `question` names. `holders(tokens)` returns the keys
    of candidates whose text contains that phrase anywhere."""
    names = question_names(question)
    if not names or not candidates:
        return Resolution("none", reason="no name in the question")
    total = len(candidates)
    cache: dict[tuple[str, ...], set[str]] = {}

    def anywhere(tokens: tuple[str, ...]) -> set[str]:
        if tokens not in cache:
            cache[tokens] = holders(tokens)
        return cache[tokens]

    scores: dict[str, float] = {}
    matched: dict[str, list[tuple[Name, int]]] = {}
    found: list[tuple[Name, set[str]]] = []  # name -> every candidate that has it at all
    missing: list[Name] = []
    pending = list(names)
    while pending:
        name = pending.pop(0)
        identified: set[str] = set()
        length = 0
        for prefix in _prefixes(name.tokens):
            identified = {c.key for c in candidates if _contains(c.identity, prefix)}
            if identified:
                length = len(prefix)
                break
        everywhere = set(identified)
        for prefix in _prefixes(name.tokens):
            if more := anywhere(prefix):
                everywhere |= more
                break
        if name.parts() and not any(_contains(c.identity, name.tokens) for c in candidates) and not anywhere(name.tokens):
            pending[:0] = name.parts()
            continue
        if not everywhere:
            missing.append(name)
            continue
        found.append((name, everywhere))
        for key in identified:
            scores[key] = scores.get(key, 0.0) + math.log1p(total / len(identified))
            matched.setdefault(key, []).append((name, length))
    # A name of several words that nothing contains: the user means something that
    # is not here. Alone it may be a turn of phrase; beside another it is not.
    unfound = [n for n in missing if len(n.tokens) >= 2 or n.all_caps]
    if unfound and (found or len(unfound) >= 2):
        return Resolution("unknown", reason="a named item is in no searchable document")
    if not scores:
        return Resolution("none", reason="no document's name or opening has these names")
    best = max(scores.values())
    top = sorted(key for key, score in scores.items() if score >= best - 1e-9)
    # One name is not a document reference: a place or a company is mentioned by
    # documents that are not the one asked about.
    if len(matched[top[0]]) < 2:
        return Resolution("none", reason="only one name points to a document")
    if len(top) > 1:
        same = {frozenset(name.tokens for name, _length in matched[key]) for key in top}
        if len(same) == 1:
            return Resolution("ambiguous", reason=f"{len(top)} documents fit equally")
        return Resolution("none", reason="the question names several documents")
    key = top[0]
    if any(key not in holding for _name, holding in found):
        return Resolution("none", reason="the question also names something outside that document")
    hits = matched[key]
    document = next(c for c in candidates if c.key == key)
    return Resolution(
        "resolved",
        version_ids=document.version_ids,
        file_names=(document.name,),
        query=_without_names(question, [name for name, length in hits if length == len(name.tokens)]),
    )


def _without_names(question: str, names: Sequence[Name]) -> str:
    """The question minus the document's names and the words that introduced them."""
    remaining = question
    for name in sorted(names, key=lambda n: -n.start):
        before = remaining[: name.start]
        # "Under the X with Y, ..." -> drop "Under the", "with".
        while match := re.search(r"([^\W_]+)\s*$", before):
            if match.group(1).casefold() not in _FUNCTION_WORDS:
                break
            before = before[: match.start()]
        remaining = before + " " + remaining[name.end :]
    remaining = re.sub(r"\s+", " ", remaining)
    remaining = re.sub(r"\s+([,.;:?!])", r"\1", remaining)
    remaining = re.sub(r"^[\s,.;:]+", "", re.sub(r"([,;:])(?:\s*[,.;:])+", r"\1", remaining)).strip()
    if len(normalise(remaining)) < MIN_QUERY_WORDS:
        return question
    return remaining


# ---------------------------------------------------------------- library access

_OPENING_SQL = text(
    "SELECT c.evidence_version_id, c.id, c.text, v.content_hash FROM chunks c "
    "JOIN evidence_versions v ON v.id = c.evidence_version_id "
    "WHERE c.ordinal < :n AND c.evidence_version_id IN :ids ORDER BY c.evidence_version_id, c.ordinal"
).bindparams(bindparam("ids", expanding=True))
_HOLDERS_SQL = text("SELECT DISTINCT evidence_version_id FROM fts_chunks WHERE fts_chunks MATCH :q")
_BATCH = 500


def _openings(engine: Engine, version_ids: Sequence[str]) -> dict[str, list[tuple[str, str, str]]]:
    out: dict[str, list[tuple[str, str, str]]] = {}
    with engine.connect() as conn:
        for start in range(0, len(version_ids), _BATCH):
            batch = list(version_ids[start : start + _BATCH])
            for version, chunk, body, content_hash in conn.execute(_OPENING_SQL, {"n": OPENING_CHUNKS, "ids": batch}):
                out.setdefault(version, []).append((chunk, body or "", content_hash))
    return out


def opening_chunk_ids(engine: Engine, version_ids: Sequence[str]) -> dict[str, str]:
    """The first passage of each version: its title and, usually, its parties."""
    return {v: rows[0][0] for v, rows in _openings(engine, version_ids).items()}


def resolve_in_library(engine: Engine, question: str, scope_ids: Sequence[str] | None) -> Resolution:
    """Resolve against the versions this question may search: eligible (active
    source, current version) and inside `scope_ids` when given."""
    eligible = {v.version_id: v.path for v in load_eligible_versions(engine)}
    if scope_ids is not None:
        eligible = {v: p for v, p in eligible.items() if v in set(scope_ids)}
    if not eligible or not question_names(question):
        return Resolution("none", reason="nothing to resolve")
    openings = _openings(engine, sorted(eligible))
    groups: dict[str, list[str]] = {}
    for version, rows in openings.items():
        groups.setdefault(rows[0][2], []).append(version)
    candidates = []
    for key, versions in sorted(groups.items()):
        versions.sort()
        names = sorted(PurePath(eligible[v]).name for v in versions)
        opening = " ".join(body for _id, body, _hash in openings[versions[0]])[:OPENING_CHARS]
        identity: tuple[str, ...] = identity_tokens(names[0], opening)
        for other in names[1:]:
            identity += ("|",) + identity_tokens(other, "")
        candidates.append(Candidate(key, tuple(versions), names[0], identity))
    key_of = {v: c.key for c in candidates for v in c.version_ids}

    def holders(tokens: tuple[str, ...]) -> set[str]:
        with engine.connect() as conn:
            rows = conn.execute(_HOLDERS_SQL, {"q": 'text : "' + " ".join(tokens) + '"'})
            return {key_of[r[0]] for r in rows if r[0] in key_of}

    found = resolve(question, candidates, holders)
    assert set(found.version_ids) <= set(eligible)
    return found
