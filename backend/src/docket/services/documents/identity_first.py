"""Identity-first retrieval (default off: `doc_identity_routing = "first"`).

A question such as "Under the <title> with <party>, ..." says which document it
is about. Those words then dominate both searches, so the passage actually asked
for ranks low. This module decides, from the library's own stored text and
without a model, which document or documents the question names. The caller
searches inside them for the rest of the question and sends the passage that
says who each document is between.

It can only narrow: candidates are the versions the caller is already allowed to
search. It has no list of document types or subjects. It works from:

* the capitalised names in the question;
* each document's file name and opening passages (where a document says what it
  is and who it is between);
* the keyword index, to tell whether a name occurs anywhere at all.

Outcomes
--------
resolved   each document asked about matches at least two of the names, such as
           its title and a party. Byte-identical copies are one document, and
           only the canonical copy is searched.
ambiguous  two or more different documents fit the same names equally well.
unknown    the question names something no searchable document contains, in the
           same breath as names that do match; answering would mean substituting
           another document.
none       no document is clearly named; search as usual.

It reads existing chunks only: no schema change, no re-chunking, no document
layer backfill. Chunk and version ids are the stored ones, so citations are
unaffected. The decision carries ids and counts for traces, never question text.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from pathlib import PurePath
from typing import Callable, Iterable, Sequence

from sqlalchemy import Engine, bindparam, text

from docket.services.documents.identity import MAX_ROUTER_DOCS, canonical_key
from docket.services.query.signals import load_eligible_versions

#: Characters of a document's opening passages that identify it.
OPENING_CHARS = 4000
#: Chunks read to build that opening.
OPENING_CHUNKS = 8
#: Chunks searched for the passage that says who a document is between.
PREAMBLE_CHUNKS = 12
#: A passage this long can stand for a document when no preamble is found.
SUBSTANTIAL_WORDS = 20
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
_DOCS = r"(?:contracts?|agreements?|documents?|files?)"
_DOCS_PLURAL = r"(?:contracts|agreements|documents|files)"
#: A question about the library as a whole names no one document.
_LIBRARY_QUESTION = re.compile(
    rf"\b(?:which\s+(?:of\s+(?:the\s+|these\s+|my\s+|our\s+)?)?{_DOCS_PLURAL}"
    # "every agreement", "all the Supply Agreements": only capitalised title words may stand between.
    rf"|(?:all|every|each)\s+(?:of\s+)?(?:the\s+|these\s+|my\s+|our\s+)?(?-i:(?:[A-Z][\w-]*\s+){{0,3}})(?i:{_DOCS})"
    rf"|how\s+many\s+{_DOCS_PLURAL}|in\s+(?:this|my|the|our)\s+library)\b",
    re.I,
)
#: The question asks who the parties are (not merely what "a party" may do).
_ASKS_PARTIES = re.compile(
    r"\bcounter-?part(?:y|ies)\b|\bsignator(?:y|ies)\b|\bparties\s+to\b"
    r"|\b(?:name|names|identify|list|who\s+(?:are|is|were)|which\s+are)\b[^.?]{0,80}?\bparties\b"
    r"|\bwho\s+(?:signed|entered\s+into)\b",
    re.I,
)
_BETWEEN = re.compile(r"\b(?:between|among)\b", re.I)
_ORGANISATION = re.compile(
    r"\b(?:inc|incorporated|llc|ltd|limited|corp|corporation|company|plc|gmbh|llp|partnership)\b", re.I
)


def normalise(value: str) -> list[str]:
    value = unicodedata.normalize("NFKC", value).casefold()
    value = re.sub(r"['’]s(?![^\W_])", "", value)
    return re.findall(r"[^\W_]+", value)


def asks_parties(question: str) -> bool:
    return bool(_ASKS_PARTIES.search(question))


def about_the_library(question: str) -> bool:
    return bool(_LIBRARY_QUESTION.search(question))


@dataclass(frozen=True)
class Name:
    """A capitalised name in the question, with where it stands there."""

    tokens: tuple[str, ...]
    start: int
    end: int
    all_caps: bool
    words: tuple[tuple[str, int, int, bool], ...] = ()  # (word, start, end, capitalised)

    def parts(self) -> list["Name"]:
        """The names a longer run joins, for when the whole is no name: first
        "<title> of <party>", only when both sides are names in their own right
        (so nothing is silently dropped), else the sides of "and" / "&"."""
        for separators, every_side in ((("of", "for"), True), (("and", "&"), False)):
            groups: list[list[tuple[str, int, int, bool]]] = [[]]
            for word in self.words:
                if word[0].casefold() in separators:
                    groups.append([])
                else:
                    groups[-1].append(word)
            if len(groups) < 2:
                continue
            names = [n for group in groups if (n := _name(group)) is not None and n.usable]
            if names and (not every_side or len(names) == len(groups)):
                return names
        return []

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
    """One distinct document: every byte-identical version of it, the one to
    search first."""

    key: str
    version_ids: tuple[str, ...]
    name: str
    identity: tuple[str, ...]


@dataclass(frozen=True)
class Resolution:
    status: str  # resolved | ambiguous | unknown | none
    groups: tuple[tuple[str, ...], ...] = ()  # one group of versions per document asked about
    file_names: tuple[str, ...] = ()
    query: str = ""  # the question with the documents' names removed
    reason: str = ""

    @property
    def version_ids(self) -> tuple[str, ...]:
        return tuple(v for group in self.groups for v in group)


def _resolved(question: str, documents: Sequence[Candidate], matched: dict) -> Resolution:
    whole = {
        (name.start, name.end): name
        for document in documents
        for name, length in matched[document.key]
        if length == len(name.tokens)
    }
    return Resolution(
        "resolved",
        # The canonical copy only: identical copies would fill the evidence twice.
        groups=tuple((document.version_ids[0],) for document in documents),
        file_names=tuple(document.name for document in documents),
        query=_without_names(question, list(whole.values())),
    )


def _several(scores: dict[str, float], matched: dict) -> list[str] | str | None:
    """Keys of two or more documents the question asks about together, each with
    two names of its own matching and one name no earlier choice accounts for.
    "ambiguous" when another document fits a chosen one's names just as well."""
    fitting = sorted((k for k in scores if len(matched[k]) >= 2), key=lambda k: (-scores[k], k))
    names = {k: {name.tokens for name, _length in matched[k]} for k in fitting}
    chosen: list[str] = []
    covered: set[tuple[str, ...]] = set()
    for key in fitting:
        if names[key] <= covered:
            continue
        if any(other != key and other not in chosen and names[key] <= names[other] for other in fitting):
            return "ambiguous"
        chosen.append(key)
        covered |= names[key]
    return chosen if len(chosen) >= 2 else None


def resolve(
    question: str,
    candidates: Sequence[Candidate],
    holders: Callable[[tuple[str, ...]], set[str]],
) -> Resolution:
    """Decide which candidates `question` names. `holders(tokens)` returns the
    keys of candidates whose text contains that phrase anywhere."""
    if about_the_library(question):
        return Resolution("none", reason="a question about the library")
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
    by_key = {c.key: c for c in candidates}
    several = _several(scores, matched)
    if several == "ambiguous":
        return Resolution("ambiguous", reason="more than one document fits a name equally")
    if several:
        if any(not (holding & set(several)) for _name_, holding in found):
            return Resolution("none", reason="the question also names something outside those documents")
        return _resolved(question, [by_key[k] for k in several], matched)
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
    if any(key not in holding for _name_, holding in found):
        return Resolution("none", reason="the question also names something outside that document")
    return _resolved(question, [by_key[key]], matched)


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


def _without_names(question: str, names: Sequence[Name]) -> str:
    """The question minus the documents' names and the words that introduced them."""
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
_VERSION_OF_SQL = text("SELECT id, evidence_version_id FROM chunks WHERE id IN :ids").bindparams(
    bindparam("ids", expanding=True)
)
_BATCH = 500


def _openings(engine: Engine, version_ids: Sequence[str], chunks: int) -> dict[str, list[tuple[str, str, str]]]:
    out: dict[str, list[tuple[str, str, str]]] = {}
    with engine.connect() as conn:
        for start in range(0, len(version_ids), _BATCH):
            batch = list(version_ids[start : start + _BATCH])
            for version, chunk, body, content_hash in conn.execute(_OPENING_SQL, {"n": chunks, "ids": batch}):
                out.setdefault(version, []).append((chunk, body or "", content_hash))
    return out


def names_parties(passage: str) -> bool:
    """True when the passage reads as the sentence saying who a document is
    between: "between"/"among" with an organisation named close by."""
    flat = " ".join(passage.split())
    return any(
        _ORGANISATION.search(flat[max(0, m.start() - 300) : m.end() + 400]) for m in _BETWEEN.finditer(flat)
    )


def identity_passages(engine: Engine, version_ids: Sequence[str]) -> dict[str, str]:
    """For each version, the chunk that says what it is and who it is between:
    the first opening passage naming parties, else the first substantial one.
    The caller passes only versions it is allowed to search."""
    out: dict[str, str] = {}
    for version, rows in _openings(engine, sorted(set(version_ids)), PREAMBLE_CHUNKS).items():
        chosen = next((chunk for chunk, body, _h in rows if names_parties(body)), None)
        if chosen is None:
            chosen = next(
                (chunk for chunk, body, _h in rows if len(body.split()) >= SUBSTANTIAL_WORDS), rows[0][0]
            )
        out[version] = chosen
    return out


def versions_of(engine: Engine, chunk_ids: Sequence[str]) -> dict[str, str]:
    """chunk id -> evidence version id."""
    out: dict[str, str] = {}
    with engine.connect() as conn:
        for start in range(0, len(chunk_ids), _BATCH):
            batch = list(chunk_ids[start : start + _BATCH])
            if batch:
                out.update({c: v for c, v in conn.execute(_VERSION_OF_SQL, {"ids": batch})})
    return out


def resolve_in_library(engine: Engine, question: str, scope_ids: Sequence[str] | None) -> Resolution:
    """Resolve against the versions this question may search: eligible (active
    source, current version) and inside `scope_ids` when given."""
    eligible = {v.version_id: v.path for v in load_eligible_versions(engine)}
    if scope_ids is not None:
        allowed = set(scope_ids)
        eligible = {v: p for v, p in eligible.items() if v in allowed}
    if not eligible or not question_names(question):
        return Resolution("none", reason="nothing to resolve")
    if len(eligible) > MAX_ROUTER_DOCS:
        return Resolution("none", reason="library too large to resolve names")
    openings = _openings(engine, sorted(eligible), OPENING_CHUNKS)
    groups: dict[str, list[str]] = {}
    for version, rows in openings.items():
        groups.setdefault(rows[0][2], []).append(version)
    candidates = []
    for key, versions in sorted(groups.items()):
        versions.sort(key=lambda v: canonical_key(PurePath(eligible[v]).name, v))
        names = [PurePath(eligible[v]).name for v in versions]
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
    if not set(found.version_ids) <= set(eligible):  # defence in depth: never outside eligible and scope
        return Resolution("none", reason="resolution left the allowed versions")
    return found
