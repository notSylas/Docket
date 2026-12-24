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

from docket.knowledge.retrieval.authorization import restrict_versions

import math
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Callable, Iterable, Sequence

from sqlalchemy import Engine, bindparam, text

from docket.knowledge.documents import reference_resolution
from docket.knowledge.documents.identity import MAX_ROUTER_DOCS, canonical_key
from docket.intelligence.query.signals import load_eligible_versions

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
#: Words that may stand between two names of one document reference ("<title> with the <party>").
_LINK_GAP = re.compile(
    r"^(?:[\s,;()'’\"]|(?:with|between|among|and|by|of|in|from|the|a|an)(?![\w-])|&)*$", re.I
)
#: ... of which these say that what follows is a party to it.
_PARTY_LINK = re.compile(r"\b(?:with|between|among)\b", re.I)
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
    # True when the question asks for several documents but only one could be identified from the file names: the
    # other required document(s) are not identified, and the caller must not treat this as a one-document question.
    partial: bool = False
    # How each reference was resolved (date / identifier resolution): [{"reference", "kind", "document", "matched_by"}].
    basis: tuple = field(default=(), compare=False)

    @property
    def version_ids(self) -> tuple[str, ...]:
        return tuple(v for group in self.groups for v in group)


def _references(question: str, names: Sequence[Name]) -> list[tuple[list[Name], int]]:
    """Document references in the question: runs of names joined only by linking words, each with the position in
    the run of the first name introduced as a party ("with", "between", "among"), or -1 when none is.

    "Under the <title> with <party>" is one run. A capitalised phrase elsewhere in the sentence ("... require
    Force Majeure notice?") is its own run, with other words between, and says nothing about which document is
    meant."""
    ordered = sorted(names, key=lambda n: n.start)
    runs: list[list[Name]] = []
    for name in ordered:
        if runs and _LINK_GAP.match(question[runs[-1][-1].end : name.start]):
            runs[-1].append(name)
        else:
            runs.append([name])
    out: list[tuple[list[Name], int]] = []
    for run in runs:
        first = -1
        for index, name in enumerate(run):
            before = question[run[index - 1].end : name.start] if index else question[max(0, name.start - 12) : name.start]
            if _PARTY_LINK.search(before):
                first = index
                break
        out.append((run, first))
    return out


def _refers_to_absent(question: str, names: Sequence[Name], unfound: Sequence[Name]) -> bool:
    """True when something no document contains stands where a reference names the document or a party to it: in a
    run of two or more names, at or after the party link, or directly before it (the title)."""
    gone = {(n.start, n.end) for n in unfound}
    for run, first in _references(question, names):
        if first < 0 or len(run) < 2:
            continue
        if any((n.start, n.end) in gone for n in run[max(0, first - 1) :]):
            return True
    return False


def _refers_to(question: str, names: Sequence[Name], matched: Iterable[tuple[str, ...]]) -> bool:
    """True when two of the matched names stand in one reference with a party link."""
    wanted = set(matched)
    return any(
        first >= 0 and len({n.tokens for n in run} & wanted) >= 2 for run, first in _references(question, names)
    )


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
    read: list[Name] = []  # every name as finally read, found or not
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
        read.append(name)
        if not everywhere:
            missing.append(name)
            continue
        found.append((name, everywhere))
        for key in identified:
            scores[key] = scores.get(key, 0.0) + math.log1p(total / len(identified))
            matched.setdefault(key, []).append((name, length))
    # A name of several words that nothing contains, standing where the question
    # names the document or a party to it: the user means something that is not
    # here. Anywhere else it is a turn of phrase.
    unfound = [n for n in missing if len(n.tokens) >= 2 or n.all_caps]
    if unfound and _refers_to_absent(question, read, unfound):
        return Resolution("unknown", reason="a named item is in no searchable document")
    if not scores:
        return Resolution("none", reason="no document's name or opening has these names")
    by_key = {c.key: c for c in candidates}
    several = _several(scores, matched)
    if several == "ambiguous":
        if not _refers_to(question, read, (name.tokens for hits in matched.values() for name, _length in hits)):
            return Resolution("none", reason="shared words, not a reference to one document")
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
        if len(same) == 1 and _refers_to(question, read, next(iter(same))):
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
    "JOIN evidence_versions v ON v.id = c.evidence_version_id JOIN sources s ON s.id=v.source_id "
    "WHERE c.ordinal < :n AND c.evidence_version_id IN :ids AND v.status IN ('READY','TEXT_READY') AND s.status='ACTIVE' ORDER BY c.evidence_version_id, c.ordinal"
).bindparams(bindparam("ids", expanding=True))
_HOLDERS_SQL = text("SELECT DISTINCT evidence_version_id FROM fts_chunks WHERE fts_chunks MATCH :q AND evidence_version_id IN :ids").bindparams(bindparam("ids", expanding=True))
_VERSION_OF_SQL = text("SELECT id, evidence_version_id FROM chunks WHERE id IN :ids").bindparams(
    bindparam("ids", expanding=True)
)
_BATCH = 500


def _openings(engine: Engine, version_ids: Sequence[str], chunks: int) -> dict[str, list[tuple[str, str, str]]]:
    version_ids = restrict_versions(version_ids)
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


_TAG = re.compile(r"\[[^\[\]]*#[^\[\]]*\]")
_FILE_NAME = re.compile(r"\S+\.(?:pdf|docx?|xlsx?|pptx?|txt|md|html?|csv|eml)\b", re.I)
#: A name ending in one of these is a title or a section, not a party.
_NOT_PARTY_ENDINGS = frozenset(
    "agreement agreements contract contracts section article clause law act date term document appendix exhibit "
    "schedule state".split()
)
#: Written straight before a word that describes an organisation or a place, not a party.
_DESCRIBES = re.compile(r"(?:\b(?:a|an|state of|laws of|commonwealth of)\s+)$", re.I)
#: What follows a party where a document introduces it.
_INTRODUCES = re.compile(
    r"^[\s,.]*(?:\(|(?:inc|incorporated|llc|l\.l\.c|ltd|limited|corp|corporation|company|plc|gmbh|llp|lp|s\.a|s\.p\.a|"
    r"n\.v|b\.v|ag|pte)\b|(?:an?|the)\s+(?:[\w-]+\s+){0,4}(?:corporation|company|partnership|individual|entity|llc|"
    r"trust|bank|association)\b)",
    re.I,
)
_SUFFIX_WORDS = frozenset(
    "inc incorporated llc ltd limited corp corporation company plc gmbh llp lp ag pte holdings".split()
)


def _stated_names(answer: str) -> list[tuple[list[str], int]]:
    """Capitalised names an answer states, as `(words, end offset)`, split at "and", "&", "of" and commas.
    Citation tags and file names are blanked, keeping offsets."""
    text_ = _TAG.sub(lambda m: " " * len(m.group(0)), answer)
    text_ = _FILE_NAME.sub(lambda m: " " * len(m.group(0)), text_)
    out: list[tuple[list[str], int]] = []
    run: list[str] = []
    end = 0

    def flush() -> None:
        while run and run[0].casefold().rstrip(".") in _FUNCTION_WORDS | _JOINERS:
            run.pop(0)
        if run:
            out.append((list(run), end))
        run.clear()

    for match in _PIECE.finditer(text_):
        word = match.group()
        if "\n" in text_[end : match.start()]:
            flush()
        if word[:1].isupper() and word.casefold().rstrip(".") not in _FUNCTION_WORDS:
            run.append(word)
            end = match.end()
        elif word == "," and run:
            following = text_[match.end() :].lstrip()[:12].split(" ")[0].strip(".,()").casefold()
            if following.replace(".", "") not in _SUFFIX_WORDS:  # "Acme, Inc." stays one name
                flush()
        else:
            flush()
    flush()
    return out


def _introduced_as_party(words: Sequence[str], passage: str) -> bool:
    """True when `passage` names `words` where it introduces who it is between."""
    tokens = normalise(" ".join(words))
    if not tokens or tokens[-1] in _NOT_PARTY_ENDINGS:
        return False
    flat = unicodedata.normalize("NFKC", " ".join(passage.split()))
    pattern = r"(?<![^\W_])" + r"[\W_]*".join(re.escape(t) for t in tokens) + r"(?![^\W_])"
    named = tokens[-1] in _SUFFIX_WORDS and len(tokens) >= 2
    for match in re.finditer(pattern, flat, re.I):
        if _DESCRIBES.search(flat[: match.start()]):
            continue
        if named or _INTRODUCES.match(flat[match.end() :]):
            return True
    return False


def _written_in(words: Sequence[str], passages: Iterable[str]) -> bool:
    needle = " " + " ".join(normalise(" ".join(words))) + " "
    return any(needle in " " + " ".join(normalise(p)) + " " for p in passages)


def cite_party_names(
    answer: str, cited_texts: Sequence[str], passages: Sequence[tuple[str, str]],
) -> tuple[str, list[str]]:
    """Give each party name the answer states a citation of a passage naming it.

    `passages` are `(citation label, text)` of the party passages the model was given from documents the answer
    already cites. Where the answer states a name that no cited passage contains and one of them introduces that
    name as a party, its label is added at the end of that line. Nothing else in the answer changes, no label is
    invented, and a name no passage introduces is left as it is. Returns `(answer, labels added)`."""
    support = list(cited_texts)
    insert: list[tuple[int, str]] = []
    added: list[str] = []
    for words, end in _stated_names(answer):
        if _written_in(words, support):
            continue
        for label, passage in passages:
            if _introduced_as_party(words, passage):
                support.append(passage)
                added.append(label)
                line_end = answer.find("\n", end)
                insert.append((len(answer.rstrip()) if line_end < 0 else len(answer[:line_end].rstrip()), label))
                break
    for position, label in sorted(insert, key=lambda x: x[0], reverse=True):
        answer = f"{answer[:position]} {label}{answer[position:]}"
    return answer, added


def versions_of(engine: Engine, chunk_ids: Sequence[str]) -> dict[str, str]:
    """chunk id -> evidence version id."""
    out: dict[str, str] = {}
    with engine.connect() as conn:
        for start in range(0, len(chunk_ids), _BATCH):
            batch = list(chunk_ids[start : start + _BATCH])
            if batch:
                out.update({c: v for c, v in conn.execute(_VERSION_OF_SQL, {"ids": batch})})
    return out


_STEM_SPLIT = re.compile(r"[^0-9a-z]+")
#: A file-name identity needs at least this many name words, all present in the question.
MIN_STEM_WORDS = 2
MIN_STEM_CHARS = 8


def _stem_words(name: str) -> tuple[str, ...]:
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", re.sub(r"\s*\(\d+\)\s*(?=\.[A-Za-z0-9]{1,5}$|$)", "", name))
    return tuple(w for w in _STEM_SPLIT.split(stem.lower()) if w)


_QUESTION_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
#: File-name words must sit this close together in the question (words in between, beyond the name's own).
MAX_EXTRA_WORDS = 2
#: Label of the group of every other allowed document, searched for the documents a question needs but did not name.
OTHER_DOCUMENTS = "other documents (not identified from the question)"


def allocate_evidence(per_document: Sequence[Sequence], limit: int, floor: int = 2) -> list:
    """Share `limit` evidence slots among documents searched one by one (each list best first, items with a fused
    `score`). Every document is guaranteed `floor` slots, so none can be crowded out; the remaining slots go to the
    best-scoring passages of any document, so a document with more relevant evidence gets more of the budget than
    one with little, instead of a fixed equal split. Nothing is invented or reordered within a document."""
    count = len(per_document)
    if not count:
        return []
    floor = max(1, min(floor, limit // count))
    chosen, seen = [], set()
    for rank in range(floor):
        for ranked in per_document:
            if rank < len(ranked) and ranked[rank].chunk_id not in seen:
                seen.add(ranked[rank].chunk_id)
                chosen.append(ranked[rank])
    extra = sorted(
        (rc for ranked in per_document for rc in ranked[floor:] if rc.chunk_id not in seen), key=lambda rc: -rc.score
    )
    for rc in extra[: max(0, limit - len(chosen))]:
        seen.add(rc.chunk_id)
        chosen.append(rc)
    return chosen


def _norm(word: str) -> str:
    """A word without a possessive or a plural s ("Hathaway's" -> "hathaway", "letters" -> "letter")."""
    word = word[:-2] if word.endswith("'s") else word
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


#: Words that ask for more than one source ("compare X with Y", "how do X and Y differ").
_MULTI_CUE = re.compile(r"\b(?:compar(?:e|es|ed|ing|ison)|contrast(?:s|ed)?|differ(?:s|ence|ences)?|versus|vs|both)\b", re.I)


def _family_named(question_tokens: list[str], candidates: Sequence[Candidate], cue: bool) -> list[Candidate]:
    """Documents whose names differ only in a number (berkshire_2021_letter, berkshire_2022_letter): when the
    question uses the shared words and names more than one of the numbers ("Berkshire's 2021 and 2022 letters"), each
    named number is a requested document. Requires a cue that more than one document is meant (a comparison word, or
    the shared noun in the plural). One family only; anything less certain names nothing."""
    tokens = {_norm(t) for t in question_tokens}
    plural = set(question_tokens)
    families: dict[tuple[str, ...], list[tuple[Candidate, list[str]]]] = {}
    for cand in candidates:
        words = [_norm(w) for w in _stem_words(PurePath(cand.name).name)]
        base, numbers = tuple(w for w in words if not w.isdigit()), [w for w in words if w.isdigit()]
        if numbers and len(base) >= 2:
            families.setdefault(base, []).append((cand, numbers))
    found = []
    for base, members in families.items():
        if len(members) < 2 or not all(w in tokens for w in base):
            continue
        if not (cue or any(w + "s" in plural for w in base)):
            continue
        hit = [c for c, numbers in members if all(n in tokens for n in numbers)]
        if len(hit) >= 2:
            found.append(hit)
    return found[0] if len(found) == 1 else []


def _tightest_window(tokens: list[str], words: set[str]) -> tuple[int, int] | None:
    """The shortest run of question tokens (start, end inclusive) holding every word, or None."""
    positions = {w: [i for i, tok in enumerate(tokens) if tok == w] for w in words}
    if any(not p for p in positions.values()):
        return None
    best: tuple[int, int] | None = None
    for start in sorted({i for p in positions.values() for i in p}):
        ends = []
        for p in positions.values():
            later = [i for i in p if i >= start]
            if not later:
                break
            ends.append(min(later))
        else:
            end = max(ends)
            if best is None or end - start < best[1] - best[0]:
                best = (start, end)
    return best


def file_name_resolution(question: str, candidates: Sequence[Candidate]) -> Resolution:
    """Which documents the question names by the words of their file names ("NCCoE consortium CRADA template" for
    nccoe_crada_template.pdf). Experimental fallback for when the capitalised-name resolver finds nothing.

    A document is *named* when all words of its file name sit close together in the question (the shortest run of
    question words holding them has at most `MAX_EXTRA_WORDS` other words) and the name has at least
    `MIN_STEM_WORDS` words and `MIN_STEM_CHARS` characters. Words that merely occur somewhere in the question are a
    weak hint and name nothing ("NIST" in "when can NIST terminate" does not name the NIST template).

    Named documents whose runs overlap are rival readings of the same words: a longer name containing the shorter
    one wins; otherwise the tighter run wins; equally tight rivals are genuinely ambiguous ("ambiguous", no pick).
    Named documents whose runs do not overlap are each requested: all are returned, one group per document (the
    multi-document route; byte-identical copies are one document). Nothing named: "none", which says nothing about
    whether a document exists, and the caller searches as usual."""
    raw_tokens = _QUESTION_WORD.findall(question.lower())
    tokens = [_norm(w) for w in raw_tokens]
    cue = bool(_MULTI_CUE.search(question))
    named = []  # (candidate, word set, start, end, extra)
    for cand in candidates:
        words = [_norm(w) for w in _stem_words(PurePath(cand.name).name)]
        word_set = set(words)
        if len(words) < MIN_STEM_WORDS or sum(map(len, words)) < MIN_STEM_CHARS:
            continue
        span = _tightest_window(tokens, word_set)
        if span is None:
            continue
        extra = span[1] - span[0] + 1 - len(word_set)
        if extra <= MAX_EXTRA_WORDS:
            named.append((cand, word_set, span[0], span[1], extra))
    if not named:
        family = _family_named(raw_tokens, candidates, cue)
        if family:
            return _named_resolution(question, family, "several documents are named by the words they share and their numbers")
        return Resolution("none", reason="no file name is named closely enough")

    def overlap(a, b) -> bool:
        return a[2] <= b[3] and b[2] <= a[3]

    # Clusters of rival readings (runs that overlap, directly or through a third).
    clusters: list[list[tuple]] = []
    for item in named:
        touching = [c for c in clusters if any(overlap(item, other) for other in c)]
        merged = [item] + [x for c in touching for x in c]
        clusters = [c for c in clusters if c not in touching] + [merged]
    chosen, tied = [], []
    for cluster in clusters:
        keep = [x for x in cluster if not any(x[1] < y[1] for y in cluster)]  # a longer name containing it wins
        tightest = min(x[4] for x in keep)
        keep = [x for x in keep if x[4] == tightest]
        (chosen if len(keep) == 1 else tied).append(keep)
    if tied:
        rivals = [x for keep in tied for x in keep]
        return Resolution(
            "ambiguous", groups=tuple(x[0].version_ids for x in rivals), file_names=tuple(x[0].name for x in rivals),
            query=question, reason="several documents are named equally well by their file names",
        )
    picked = sorted((keep[0] for keep in chosen), key=lambda x: x[2])
    found = [x[0] for x in picked]
    if len(found) < 2:
        family = [c for c in _family_named(raw_tokens, candidates, cue) if c.key not in {f.key for f in found}]
        if family and (found or len(family) >= 2):
            return _named_resolution(question, found + family, "several documents are named by the words they share and their numbers")
    if len(found) == 1 and cue:
        # The question compares documents but names one: the others are required and unidentified.
        got = _named_resolution(question, found, "one of several required documents is named by its file name")
        return Resolution(got.status, got.groups, got.file_names, got.query, got.reason, partial=True)
    return _named_resolution(
        question, found,
        "one document is named by its file name" if len(found) == 1 else "several documents are each named by their file names",
    )


def _named_resolution(question: str, found: Sequence[Candidate], reason: str) -> Resolution:
    return Resolution(
        "resolved", groups=tuple(c.version_ids for c in found), file_names=tuple(c.name for c in found),
        query=question, reason=reason,
    )


def _reference_resolution(
    question: str, candidates: Sequence[Candidate], openings: dict[str, list[tuple[str, str, str]]], fallback: Resolution,
) -> Resolution:
    """Documents the question names by a date or an identifier ("January 2024", "RFC 8259"), read from verified file
    names and front matter. `fallback` (nothing resolved) when no reference fits exactly one document each."""
    docs = [
        reference_resolution.Doc(c.key, c.name, c.version_ids, tuple(body for _id, body, _h in openings[c.version_ids[0]]))
        for c in candidates
    ]
    outcome = reference_resolution.resolve(question, docs)
    if outcome is None:
        return fallback
    by_key = {c.key: c for c in candidates}
    found = [by_key[k] for k in outcome.keys]
    return Resolution(
        "resolved", groups=tuple((c.version_ids[0],) for c in found), file_names=tuple(c.name for c in found),
        query=question, reason=outcome.reason, basis=outcome.basis,
    )


def front_chunk_ids(engine: Engine, version_ids: Sequence[str], count: int = 2) -> dict[str, list[str]]:
    """For each version, the ids of its first `count` front-matter chunks (by position). The caller passes only
    versions it is allowed to search."""
    out: dict[str, list[str]] = {}
    for version, rows in _openings(engine, sorted(set(version_ids)), 6).items():
        chosen = reference_resolution.front_chunks([(chunk, body) for chunk, body, _h in rows], count)
        if chosen:
            out[version] = chosen
    return out


def resolve_in_library(
    engine: Engine, question: str, scope_ids: Sequence[str] | None, *, file_names: bool = False,
) -> Resolution:
    """Resolve against the versions this question may search: eligible (active
    source, current version) and inside `scope_ids` when given."""
    scope_ids = restrict_versions(scope_ids)
    eligible = {v.version_id: v.path for v in load_eligible_versions(engine)}
    if scope_ids is not None:
        allowed = set(scope_ids)
        eligible = {v: p for v, p in eligible.items() if v in allowed}
    if not eligible or not (question_names(question) or file_names):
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
            rows = conn.execute(_HOLDERS_SQL, {"q": 'text : "' + " ".join(tokens) + '"', "ids": sorted(eligible)})
            return {key_of[r[0]] for r in rows if r[0] in key_of}

    found = resolve(question, candidates, holders)
    if file_names and found.status == "none":
        found = file_name_resolution(question, candidates)
    if file_names and found.status == "none":
        found = _reference_resolution(question, candidates, openings, found)
    if found.partial and len(found.groups) == 1:
        # The other required documents are unidentified: search the rest of the allowed documents for them, as a
        # second group, instead of treating the question as being about the one named document alone.
        rest = tuple(sorted(v for v in eligible if v not in set(found.version_ids)))
        if rest:
            found = Resolution(
                "resolved", groups=(*found.groups, rest), file_names=(*found.file_names, OTHER_DOCUMENTS),
                query=found.query, reason=found.reason, partial=True,
            )
    if not set(found.version_ids) <= set(eligible):  # defence in depth: never outside eligible and scope
        return Resolution("none", reason="resolution left the allowed versions")
    return found
