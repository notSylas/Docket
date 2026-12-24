"""KAG-lite: a small deterministic entity graph over the document layer.

Build side (ingest, flag DOCKET_KAG_SCOPING=on): parties and corporate names
read from a document's preamble become shared `kag_entities` (with normalised
variants: case, punctuation and Inc/Corp/LLC/Ltd stripped); every chunk is
tagged with the clause types it mentions (`kag_document_clauses`). Every edge
keeps its source chunk id, so answers still cite real text.

Query side: `plan(engine, question)` finds entities named in the question by
exact variant match, maps them to documents, and detects the clause type asked
about. It never raises and never decides alone: the caller fuses the scoped
candidates with the global pool (soft scoping); with no confident match the
plan is empty and behaviour is exactly the unflagged path.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import Engine, text

from docket.core.db.models import SourceStatus, VersionStatus

# --- name normalisation --------------------------------------------------

_SUFFIX_WORDS = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "llc", "ltd", "limited", "plc", "lp",
    "llp", "sa", "nv", "bv", "gmbh", "ag", "lc", "pllc", "pty", "holdings", "holding",
}
_STOP = {
    "the", "a", "an", "of", "and", "or", "for", "to", "in", "on", "by", "with", "under", "what", "which", "who",
    "when", "where", "how", "does", "do", "is", "are", "was", "were", "this", "that", "any", "all", "each",
    "company", "party", "parties", "agreement", "contract", "distributor", "licensee", "licensor", "customer",
    "supplier", "seller", "buyer", "client", "vendor", "manufacturer", "agent", "lessee", "lessor", "employee",
    "employer", "contractor", "consultant", "borrower", "lender", "purchaser", "provider", "partner", "us", "u",
    "s", "state", "states", "united", "new", "master", "services", "service", "license", "general", "amendment",
}


def _clean(s: str) -> list[str]:
    s = s.lower().replace("&", " and ")
    s = re.sub(r"[’'`]", "", s)  # Reed's -> reeds
    return re.findall(r"[a-z0-9]+", s)


def normalize_name(s: str) -> str:
    """Case/punctuation-folded full name (suffixes kept): 'Reed's, Inc.' -> 'reeds inc'."""
    toks = _clean(s)
    if toks and toks[0] == "the":
        toks = toks[1:]
    return " ".join(toks)


def core_name(s: str) -> str:
    """Normalised name without trailing corporate suffixes: 'Skype Communications, S.A.' -> 'skype communications'."""
    toks = _clean(s)
    if toks and toks[0] == "the":
        toks = toks[1:]
    # 'S.A.' cleans to ['s', 'a']; fold the dotted forms before stripping
    joined = " ".join(toks)
    joined = re.sub(r"\bs a\b$", "sa", joined)
    joined = re.sub(r"\bl l c\b$", "llc", joined)
    joined = re.sub(r"\bn v\b$", "nv", joined)
    joined = re.sub(r"\bb v\b$", "bv", joined)
    toks = joined.split()
    while toks and toks[-1] in _SUFFIX_WORDS:
        toks.pop()
    return " ".join(toks)


def usable_variant(v: str) -> bool:
    toks = v.split()
    if not toks or all(t in _STOP or t in _SUFFIX_WORDS for t in toks):
        return False
    if len(toks) == 1 and (len(v) < 4 or v in _STOP):
        return False
    return len(v) >= 3


def name_variants(display: str) -> set[str]:
    """All lookup keys for one name. Empty when the name is too generic to match on."""
    out = {normalize_name(display), core_name(display)}
    return {v for v in out if usable_variant(v)}


_CORP_IN_TEXT = re.compile(
    r"\b((?:[A-Z][\w'’&.\-]*)(?:\s+(?:[A-Z][\w'’&.\-]*|of|and|&|de|the))*?,?\s+"
    r"(?i:Inc\.?|Incorporated|Corp\.?|Corporation|LLC|L\.L\.C\.|Ltd\.?|Limited|Co\.|Company|PLC|GmbH|S\.A\.|N\.V\.|B\.V\.|LP|L\.P\.|LLP))(?![\w])"
)


def plausible_name(display: str) -> bool:
    """A company/party name, not a sentence fragment: short, mostly capitalised words, no field labels."""
    words = display.split()
    if not (1 <= len(words) <= 8) or re.search(r"[:;\[\]]|\d{3,}", display):
        return False
    alpha = [w for w in words if re.search(r"[A-Za-z]", w)]
    if not alpha:
        return False
    # a sentence end inside the name ("... Property. Company") means two phrases were glued together
    if any(w.endswith(".") and len(w) > 4 and w[:-1].lower() not in _SUFFIX_WORDS for w in words[:-1]):
        return False
    caps = sum(1 for w in alpha if w[:1].isupper() or w.lower() in ("of", "and", "&", "de", "the", "for"))
    return caps / len(alpha) >= 0.8


def filename_entity(file_name: str | None) -> str | None:
    """Company-like leading segment of a file name ('ReedsInc_2019_..pdf' -> 'Reeds Inc'); None when it is a
    generic word or does not look like a name."""
    if not file_name:
        return None
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", file_name)
    seg = re.split(r"[_\-]\s*\d|_|\s+-\s+|\s\(", stem)[0].strip()
    seg = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", seg)  # camel case -> words
    seg = re.sub(r"\s+", " ", seg).strip(" ,.-")
    if not seg or len(seg) < 4 or len(seg.split()) > 5 or re.search(r"\d", seg):
        return None
    key = core_name(seg)
    return seg if usable_variant(key) else None


def preamble_entities(parties: list[str], preamble: str, file_name: str | None = None) -> list[tuple[str, str]]:
    """[(display, role)] : parties first, then other corporate names in the preamble, then the file-name company."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for p in parties:
        k = core_name(p)
        if k and k not in seen and plausible_name(p) and usable_variant(k):
            seen.add(k)
            out.append((p, "party"))
    for m in _CORP_IN_TEXT.finditer(re.sub(r"\s+", " ", preamble)[:3000]):
        d = m.group(1).strip(" ,")
        words = d.split()
        while words and words[0].lower() in _STOP:
            words.pop(0)
        d = " ".join(words)
        k = core_name(d)
        if k and usable_variant(k) and k not in seen and plausible_name(d):
            seen.add(k)
            out.append((d, "mention"))
    fe = filename_entity(file_name)
    if fe:
        k = core_name(fe)
        if k not in seen:
            out.append((fe, "filename"))
    return out


# --- clause types --------------------------------------------------------

@dataclass(frozen=True)
class ClauseType:
    name: str
    label: str
    chunk_re: re.Pattern[str]
    question_re: re.Pattern[str]
    hint: str  # extra terms for the scoped search
    can_be_absent: bool  # True: no chunk with these keywords => the contract has no such clause


def _c(p: str) -> re.Pattern[str]:
    return re.compile(p, re.I)


# Order matters for question matching: the first matching type wins.
CLAUSE_TYPES: tuple[ClauseType, ...] = (
    ClauseType("insurance", "insurance", _c(r"\binsur(?:ance|ed|er|ers|e)\b"),
               _c(r"\binsur"), "insurance coverage maintain policy insured", True),
    ClauseType("audit_rights", "audit rights", _c(r"\baudit|\binspect(?:ion)?\s+(?:of\s+)?(?:the\s+)?(?:books|records)"),
               _c(r"\baudit"), "audit books records inspect examine", True),
    ClauseType("exclusivity", "exclusivity", _c(r"exclusiv"),
               _c(r"exclusiv"), "exclusive exclusivity sole", True),
    ClauseType("non_compete", "non-compete", _c(r"\bcompet(?:e|es|ing|ition|itor|itors|itive)\b"),
               _c(r"\bcompet|non-?compet"), "compete competing competitor non-compete restrict", True),
    ClauseType("anti_assignment", "assignment restriction", _c(r"\bassign(?:s|ed|ing|ment|ments|able)?\b"),
               _c(r"\bassign"), "assign assignment consent transfer", True),
    ClauseType("liability_cap", "liability cap", _c(r"limitation\s+of\s+liabilit|liabilit\w*[^.]{0,200}(?:exceed|cap|limit|aggregate|maximum)|(?:exceed|cap|limit|aggregate|maximum)[^.]{0,200}liabilit|in\s+no\s+event"),
               _c(r"(?:cap|caps|capped|limit\w*)\b[^?]{0,40}liabilit|liabilit\w*\s+cap|maximum\s+liabilit"), "limitation of liability aggregate exceed cap", True),
    ClauseType("termination_for_convenience", "termination for convenience", _c(r"\bconvenience\b|without\s+(?:cause|reason)|any\s+reason|no\s+reason|at\s+will"),
               _c(r"terminat\w*[^?]{0,80}convenience|convenience[^?]{0,80}terminat|notice[^?]{0,40}(?:is\s+)?(?:required|needed)[^?]{0,20}terminat|how\s+(?:much|many)[^?]{0,30}notice[^?]{0,40}terminat"),
               "terminate termination convenience without cause written notice days", True),
    ClauseType("license_grant", "license grant", _c(r"\bgrants?\b|licen[sc]e"),
               _c(r"licen[sc]e\s+grant|grants?\b[^?]{0,40}licen|scope\s+of\s+(?:the\s+)?licen"), "grant license licensed rights scope", True),
    ClauseType("termination", "termination", _c(r"\bterminat"),
               _c(r"\bterminat"), "terminate termination notice", True),
    ClauseType("renewal", "renewal", _c(r"\brenew|\bextend|\bextension|successive"),
               _c(r"\brenew|auto-?renew"), "renew renewal extended successive period", True),
    ClauseType("governing_law", "governing law", _c(r"governing\s+law|governed\s+(?:by|in)|laws?\s+of\s+the\s+(?:state|commonwealth|republic)|construed\s+in\s+accordance"),
               _c(r"governing\s+law|\bgoverned\b|\bjurisdiction\b[^?]{0,30}\b(?:law|govern)|which\s+law|what\s+law|\bgoverns\b|law\s+govern"), "governed by laws of the state governing law", False),
    ClauseType("effective_date", "effective date", _c(r"effective\s+date|entered\s+into\s+as\s+of|dated\s+as\s+of|made\s+(?:and\s+entered\s+into\s+)?as\s+of"),
               _c(r"effective\s+date|become\s+effective|take\s+effect|enter(?:ed)?\s+into\s+effect"), "effective date entered into as of dated", False),
    ClauseType("expiration", "term and expiration", _c(r"\bexpir|\binitial\s+term\b|\bterm\s+of\s+this\s+agreement"),
               _c(r"\bexpir|initial\s+term|term\s+of\s+the\s+(?:agreement|contract)|how\s+long\s+(?:is|does)"), "term expire expiration initial term years", False),
    ClauseType("parties", "parties", _c(r"\bbetween\b|\bby\s+and\s+between\b|\bparties\b"),
               _c(r"counterpart|who\s+(?:are|is)\s+the\s+(?:other\s+)?part|parties\s+to"), "between parties agreement entered into", False),
)
_BY_NAME = {c.name: c for c in CLAUSE_TYPES}


def clause_type_by_name(name: str) -> ClauseType | None:
    return _BY_NAME.get(name)


def detect_clause_type(question: str) -> ClauseType | None:
    for c in CLAUSE_TYPES:
        if c.question_re.search(question):
            return c
    return None


def classify_chunk(chunk_text: str, heading: str | None = None) -> list[tuple[str, float]]:
    """[(clause_type, confidence)] for one chunk. Heading hits are stronger."""
    out: list[tuple[str, float]] = []
    for c in CLAUSE_TYPES:
        if c.name == "parties":
            continue  # the preamble is found through the parties edge, not by keyword
        if heading and c.chunk_re.search(heading):
            out.append((c.name, 0.9))
        elif c.chunk_re.search(chunk_text):
            out.append((c.name, 0.6))
    return out


# --- build ---------------------------------------------------------------

# Provenance kinds. NULL (legacy) is deliberately NOT one of them: rows written before migration 0019
# carry no verdict and must never be reported as spans.
EVIDENCE_SPAN = "span"      # entity edge: chunk + code-point span, validated against the persisted text
EVIDENCE_NONE = "none"      # entity edge: no textual mention found (e.g. file-name-only company)
EVIDENCE_CHUNK = "chunk"    # clause edge: chunk-level only; the keyword classifier does not expose a span
KIND_LEGACY = "legacy"      # reported for rows whose columns are NULL (pre-0019): unverified

MAX_SEARCH_CHUNKS = 64      # entity mentions are searched in the first N chunks (by ordinal)

_ALNUM = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")


def _tokens_with_spans(text_: str) -> list[tuple[str, int, int]]:
    """Name-normalisation tokens of `text_` (the same folding as `_clean`: lower case, '&' -> 'and',
    apostrophes dropped, [a-z0-9]+ runs) with their [start, end) code-point offsets in `text_`."""
    out: list[tuple[str, int, int]] = []
    cur: list[str] = []
    cs = ce = 0
    for i, ch in enumerate(text_):
        if ch in "\u2019'`":
            continue  # transparent inside a word: "Reed's" -> "reeds"
        if ch == "&":
            if cur:
                out.append(("".join(cur), cs, ce))
                cur = []
            out.append(("and", i, i + 1))
            continue
        lc = ch.lower()
        if lc and all(c in _ALNUM for c in lc):
            if not cur:
                cs = i
            cur.append(lc)
            ce = i + 1
        elif cur:
            out.append(("".join(cur), cs, ce))
            cur = []
    if cur:
        out.append(("".join(cur), cs, ce))
    return out


def _candidate_keys(display: str) -> list[str]:
    """Lookup keys for one entity in a FIXED preference order: full normalised name, core name, then the
    remaining recorded variants alphabetically."""
    full, core = normalize_name(display), core_name(display)
    ordered = [full, core] + sorted(name_variants(display) - {full, core})
    seen: set[str] = set()
    return [k for k in ordered if k and usable_variant(k) and not (k in seen or seen.add(k))]


def _span_valid(chunk_text: str, start: int | None, end: int | None, allowed: set[str]) -> bool:
    """True when chunk_text[start:end] is a real, non-empty slice whose name-normalisation is one of the
    recorded variants. Used both when writing and when auditing."""
    if start is None or end is None or not (0 <= start < end <= len(chunk_text)):
        return False
    return normalize_name(chunk_text[start:end]) in allowed


def find_mention(chunks, display: str) -> tuple[str, int, int] | None:
    """Deterministic REPRESENTATIVE mention of `display`: (chunk_id, start, end) or None.

    Chunks are searched in ordinal order (first MAX_SEARCH_CHUNKS); the first chunk with any match wins;
    inside it the earliest occurrence wins, ties going to the earlier key in `_candidate_keys`. Matching is
    case-, punctuation- and whitespace-insensitive, but the result is a real slice of the persisted chunk
    text (end exclusive, Python code-point indices) and is re-validated before being returned. This is ONE
    mention, not proof that every mention was found."""
    keys = _candidate_keys(display)
    if not keys:
        return None
    allowed = set(name_variants(display)) | set(keys)
    seqs = [(k, tuple(k.split())) for k in keys]
    for ch in sorted(chunks, key=lambda c: (c.ordinal, c.id))[:MAX_SEARCH_CHUNKS]:
        toks = _tokens_with_spans(ch.text)
        words = [t for t, _s, _e in toks]
        best: tuple[int, int, int, int] | None = None  # (start, key_rank, end, _)
        for rank, (_k, seq) in enumerate(seqs):
            n = len(seq)
            for j in range(len(words) - n + 1):
                if tuple(words[j:j + n]) == seq:
                    cand = (toks[j][1], rank, toks[j + n - 1][2], 0)
                    if best is None or cand[:2] < best[:2]:
                        best = cand
                    break  # earliest occurrence of this key
        if best is not None and _span_valid(ch.text, best[0], best[2], allowed):
            return ch.id, best[0], best[2]
    return None


def write_graph(session, document_id: int, chunks, parties: list[str], preamble: str, file_name: str | None = None) -> tuple[int, int]:
    """Replace this document's graph rows (caller commits). `chunks`: objects with id/text/heading/ordinal.
    Returns (entity_edges, clause_links).

    Provenance: each entity edge stores ONE deterministic representative mention (see `find_mention`):
    chunk_id + chunk-relative [span_start, span_end) with evidence_kind='span', or, when the name has no
    validated textual mention (file-name-only company), NULL chunk/span with evidence_kind='none'. Clause
    edges are chunk-level only (evidence_kind='chunk', no span): the classifier does not expose its match.
    Rows from before migration 0019 keep NULL evidence_kind (legacy, unverified)."""
    from sqlalchemy import delete, select

    from docket.core.db.models import KagDocumentClause, KagDocumentEntity, KagEntity, KagEntityVariant

    session.execute(delete(KagDocumentEntity).where(KagDocumentEntity.document_id == document_id))
    session.execute(delete(KagDocumentClause).where(KagDocumentClause.document_id == document_id))
    edges = 0
    for display, role in preamble_entities(parties, preamble, file_name):
        key = core_name(display)
        if not usable_variant(key):
            continue
        ent = session.execute(select(KagEntity).where(KagEntity.norm == key)).scalar_one_or_none()
        if ent is None:
            ent = KagEntity(norm=key, display=display, kind="party")
            session.add(ent)
            session.flush()
        for v in name_variants(display) | {key}:
            if usable_variant(v) and session.get(KagEntityVariant, (ent.id, v)) is None:
                session.add(KagEntityVariant(entity_id=ent.id, variant=v))
        if session.get(KagDocumentEntity, (document_id, ent.id, role)) is None:
            hit = find_mention(chunks, display)
            if hit is None:
                session.add(KagDocumentEntity(document_id=document_id, entity_id=ent.id, role=role, chunk_id=None,
                                              span_start=None, span_end=None, evidence_kind=EVIDENCE_NONE))
            else:
                session.add(KagDocumentEntity(document_id=document_id, entity_id=ent.id, role=role, chunk_id=hit[0],
                                              span_start=hit[1], span_end=hit[2], evidence_kind=EVIDENCE_SPAN))
            edges += 1
    links = 0
    for ch in chunks:
        for ctype, conf in classify_chunk(ch.text, getattr(ch, "heading", None)):
            session.add(KagDocumentClause(document_id=document_id, clause_type=ctype, chunk_id=ch.id,
                                          confidence=conf, evidence_kind=EVIDENCE_CHUNK))
            links += 1
    return edges, links


# --- provenance read helper + integrity ---------------------------------

def _provenance(chunk_id, start, end, kind) -> dict:
    """The R2b contract: {chunk_id, span_start, span_end, kind}. A span is only ever reported for kind
    'span' with a complete, ordered span; 'none' reports no chunk; 'chunk' (clause) reports the chunk only.
    Legacy rows (NULL kind, written before 0019) report NO chunk id and no span: their old chunk id was
    always the document's first chunk, so it must not be presented as evidence. A 'span' row with
    inconsistent columns, or an unknown kind, is 'stale', never promoted to 'span' or 'legacy' evidence."""
    empty = {"chunk_id": None, "span_start": None, "span_end": None}
    if kind == EVIDENCE_SPAN:
        if chunk_id and start is not None and end is not None and 0 <= start < end:
            return {"chunk_id": chunk_id, "span_start": start, "span_end": end, "kind": EVIDENCE_SPAN}
        return {**empty, "kind": "stale"}
    if kind == EVIDENCE_NONE:
        return {**empty, "kind": EVIDENCE_NONE}
    if kind == EVIDENCE_CHUNK:
        return {"chunk_id": chunk_id, "span_start": None, "span_end": None, "kind": EVIDENCE_CHUNK}
    if kind is None:
        return {**empty, "kind": KIND_LEGACY}
    return {**empty, "kind": "stale"}


def entity_edge_provenance(session, document_id: int, entity_id: int, role: str = "party", *, verify: bool = True) -> dict | None:
    """Provenance of one document->entity edge, or None when the edge does not exist. With `verify`, a
    'span' edge whose chunk is gone, belongs to another version, or no longer slice-matches a recorded
    variant is reported as kind 'stale' with no span."""
    row = session.execute(text(
        "SELECT chunk_id, span_start, span_end, evidence_kind FROM kag_document_entities "
        "WHERE document_id = :d AND entity_id = :e AND role = :r"), {"d": document_id, "e": entity_id, "r": role}).first()
    if row is None:
        return None
    prov = _provenance(*row)
    if verify and prov["kind"] == EVIDENCE_SPAN:
        chunk = session.execute(text(
            "SELECT c.text, c.evidence_version_id = d.evidence_version_id FROM chunks c, documents d "
            "WHERE c.id = :c AND d.id = :d"), {"c": prov["chunk_id"], "d": document_id}).first()
        variants = set(session.execute(text(
            "SELECT variant FROM kag_entity_variants WHERE entity_id = :e"), {"e": entity_id}).scalars())
        if chunk is None or not chunk[1] or not _span_valid(chunk[0], prov["span_start"], prov["span_end"], variants):
            return {"chunk_id": None, "span_start": None, "span_end": None, "kind": "stale"}
    return prov


def clause_edge_provenance(session, clause_row_id: int, *, verify: bool = True) -> dict | None:
    """Provenance of one kag_document_clauses row (chunk-level; never a span). With `verify`, a 'chunk' row
    whose chunk is gone or belongs to another evidence version than its document is reported 'stale'."""
    row = session.execute(text(
        "SELECT chunk_id, span_start, span_end, evidence_kind, document_id FROM kag_document_clauses WHERE id = :i"),
        {"i": clause_row_id}).first()
    if row is None:
        return None
    prov = _provenance(*row[:4])
    if verify and prov["kind"] == EVIDENCE_CHUNK:
        ok = session.execute(text(
            "SELECT c.evidence_version_id = d.evidence_version_id FROM chunks c, documents d "
            "WHERE c.id = :c AND d.id = :d"), {"c": prov["chunk_id"], "d": row[4]}).first()
        if ok is None or not ok[0]:
            return {"chunk_id": None, "span_start": None, "span_end": None, "kind": "stale"}
    return prov


@dataclass(frozen=True)
class IntegrityReport:
    """Counts only (no names, no text). `dangling` = chunk id with no chunks row; `version_mismatch` =
    chunk belongs to a different evidence version than the edge's document; `span_mismatch` = 'span'
    edge that no longer slices to a recorded variant (or has inconsistent columns)."""
    entity_edges: int = 0
    entity_span: int = 0
    entity_none: int = 0
    entity_legacy: int = 0
    clause_edges: int = 0
    clause_chunk: int = 0
    clause_legacy: int = 0
    dangling: int = 0
    version_mismatch: int = 0
    span_mismatch: int = 0
    documents: int = 0              # info: documents of servable (READY, ACTIVE) versions
    documents_no_graph: int = 0     # info only, NOT a problem: no graph rows (KAG off, or invalidated and not rebuilt)
    documents_affected: int = 0     # distinct documents with dangling/mismatched/stale-span/legacy edges (repair targets)

    @property
    def problems(self) -> int:
        return self.dangling + self.version_mismatch + self.span_mismatch

    @property
    def legacy_edges(self) -> int:
        return self.entity_legacy + self.clause_legacy


_SERVABLE_DOCS = (
    "SELECT COUNT(*) FROM documents d JOIN evidence_versions ev ON ev.id = d.evidence_version_id "
    "JOIN sources s ON s.id = ev.source_id WHERE ev.status = 'READY' AND s.status = 'ACTIVE'{extra}")
_NO_GRAPH = (" AND NOT EXISTS (SELECT 1 FROM kag_document_entities x WHERE x.document_id = d.id)"
             " AND NOT EXISTS (SELECT 1 FROM kag_document_clauses c WHERE c.document_id = d.id)")


def affected_document_ids(session) -> set[int]:
    """Read-only: ids of documents that own at least one dangling, version-mismatched, span-stale,
    inconsistent or legacy (unverified) graph edge. These are the only documents `repair_graph` touches."""
    ids: set[int] = set()
    for tbl in ("kag_document_entities", "kag_document_clauses"):
        chunk_nullable = tbl == "kag_document_entities"
        ids.update(session.execute(text(
            f"SELECT DISTINCT x.document_id FROM {tbl} x JOIN documents d ON d.id = x.document_id "
            f"WHERE x.evidence_kind IS NULL "
            f"OR ({'x.chunk_id IS NOT NULL AND ' if chunk_nullable else ''}NOT EXISTS "
            "(SELECT 1 FROM chunks c WHERE c.id = x.chunk_id AND c.evidence_version_id = d.evidence_version_id))"
        )).scalars())
    ids.update(session.execute(text(
        "SELECT DISTINCT document_id FROM kag_document_entities "
        "WHERE (evidence_kind = 'span' AND (chunk_id IS NULL OR span_start IS NULL OR span_end IS NULL)) "
        "OR (evidence_kind = 'none' AND (chunk_id IS NOT NULL OR span_start IS NOT NULL OR span_end IS NOT NULL))")).scalars())
    ids.update(session.execute(text(
        "SELECT DISTINCT document_id FROM kag_document_clauses WHERE span_start IS NOT NULL OR span_end IS NOT NULL")).scalars())
    variants: dict[int, set[str]] = {}
    for eid, v in session.execute(text("SELECT entity_id, variant FROM kag_entity_variants")):
        variants.setdefault(eid, set()).add(v)
    for did, eid, s, e, ctext in session.execute(text(
            "SELECT x.document_id, x.entity_id, x.span_start, x.span_end, c.text FROM kag_document_entities x "
            "JOIN chunks c ON c.id = x.chunk_id WHERE x.evidence_kind = 'span' "
            "AND x.span_start IS NOT NULL AND x.span_end IS NOT NULL")):
        if did not in ids and not _span_valid(ctext, s, e, variants.get(eid, set())):
            ids.add(did)
    return ids


def check_graph_integrity(session) -> IntegrityReport:
    """Read-only audit of graph provenance. Never writes."""
    def one(sql: str) -> int:
        return int(session.execute(text(sql)).scalar_one())

    ent = "kag_document_entities"
    cl = "kag_document_clauses"
    dangling = one(f"SELECT COUNT(*) FROM {ent} x WHERE x.chunk_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM chunks c WHERE c.id = x.chunk_id)") \
        + one(f"SELECT COUNT(*) FROM {cl} x WHERE NOT EXISTS (SELECT 1 FROM chunks c WHERE c.id = x.chunk_id)")
    mismatch = one(
        f"SELECT COUNT(*) FROM {ent} x JOIN chunks c ON c.id = x.chunk_id JOIN documents d ON d.id = x.document_id "
        "WHERE c.evidence_version_id <> d.evidence_version_id") + one(
        f"SELECT COUNT(*) FROM {cl} x JOIN chunks c ON c.id = x.chunk_id JOIN documents d ON d.id = x.document_id "
        "WHERE c.evidence_version_id <> d.evidence_version_id")
    bad_span = one(  # internally inconsistent provenance columns
        f"SELECT COUNT(*) FROM {ent} WHERE (evidence_kind = 'span' AND (chunk_id IS NULL OR span_start IS NULL OR span_end IS NULL)) "
        "OR (evidence_kind = 'none' AND (chunk_id IS NOT NULL OR span_start IS NOT NULL OR span_end IS NOT NULL))") + one(
        f"SELECT COUNT(*) FROM {cl} WHERE span_start IS NOT NULL OR span_end IS NOT NULL")
    variants: dict[int, set[str]] = {}
    for eid, v in session.execute(text("SELECT entity_id, variant FROM kag_entity_variants")):
        variants.setdefault(eid, set()).add(v)
    for eid, s, e, ctext in session.execute(text(
            f"SELECT x.entity_id, x.span_start, x.span_end, c.text FROM {ent} x JOIN chunks c ON c.id = x.chunk_id "
            "WHERE x.evidence_kind = 'span' AND x.span_start IS NOT NULL AND x.span_end IS NOT NULL")):
        if not _span_valid(ctext, s, e, variants.get(eid, set())):
            bad_span += 1
    return IntegrityReport(
        documents=one(_SERVABLE_DOCS.format(extra="")),
        documents_no_graph=one(_SERVABLE_DOCS.format(extra=_NO_GRAPH)),
        documents_affected=len(affected_document_ids(session)),
        entity_edges=one(f"SELECT COUNT(*) FROM {ent}"),
        entity_span=one(f"SELECT COUNT(*) FROM {ent} WHERE evidence_kind = 'span'"),
        entity_none=one(f"SELECT COUNT(*) FROM {ent} WHERE evidence_kind = 'none'"),
        entity_legacy=one(f"SELECT COUNT(*) FROM {ent} WHERE evidence_kind IS NULL"),
        clause_edges=one(f"SELECT COUNT(*) FROM {cl}"),
        clause_chunk=one(f"SELECT COUNT(*) FROM {cl} WHERE evidence_kind = 'chunk'"),
        clause_legacy=one(f"SELECT COUNT(*) FROM {cl} WHERE evidence_kind IS NULL"),
        dangling=dangling, version_mismatch=mismatch, span_mismatch=bad_span,
    )


@dataclass(frozen=True)
class GcReport:
    """Counts only: entity names are never reported (they may be deleted private data)."""
    entities: int = 0
    variants: int = 0


_ORPHAN = "NOT EXISTS (SELECT 1 FROM kag_document_entities de WHERE de.entity_id = {t}.id)"


def gc_orphan_entities(session, *, dry_run: bool = False) -> GcReport:
    """Delete kag_entities rows no document references, plus their variants (caller commits, so the
    delete shares the caller's transaction and rolls back with it). Idempotent; entities still
    referenced by any document are never touched. Runs regardless of the kag_scoping flag."""
    from sqlalchemy import text

    session.flush()  # pending edges must be visible, or their entities would look orphaned
    n_ent = session.execute(text(f"SELECT COUNT(*) FROM kag_entities e WHERE {_ORPHAN.format(t='e')}")).scalar_one()
    if not n_ent:
        return GcReport()
    n_var = session.execute(text(
        "SELECT COUNT(*) FROM kag_entity_variants v WHERE v.entity_id IN "
        f"(SELECT e.id FROM kag_entities e WHERE {_ORPHAN.format(t='e')})")).scalar_one()
    if not dry_run:
        session.execute(text(  # explicit, not relying on the FK cascade alone
            "DELETE FROM kag_entity_variants WHERE entity_id IN "
            f"(SELECT e.id FROM kag_entities e WHERE {_ORPHAN.format(t='e')})"))
        session.execute(text(f"DELETE FROM kag_entities WHERE {_ORPHAN.format(t='kag_entities')}"))
    return GcReport(int(n_ent), int(n_var))


def gc_graph(session_factory, lock, *, apply: bool = False) -> GcReport:
    """Maintenance path for historical orphans. Dry-run (default) counts only and takes no write lock;
    apply deletes in ONE transaction under the library writer lock."""
    if not apply:
        with session_factory() as session:
            return gc_orphan_entities(session, dry_run=True)
    with lock.hold("removing orphaned graph entities"):
        with session_factory() as session:
            report = gc_orphan_entities(session)
            session.commit()  # an exception above leaves the session uncommitted -> rolled back
            return report


def invalidate_graph_for_version(session, evidence_version_id: str) -> int:
    """Drop the graph EDGES (kag_document_entities, kag_document_clauses) of the documents of ONE evidence
    version, then orphan-GC entities no document references any more. Runs in the CALLER's session and
    transaction (no commit), so it commits or rolls back together with the chunk replace/delete that
    triggers it. Returns the number of edges removed.

    Design: the `documents` row and its `document_fields` are deliberately KEPT (they carry their own
    deterministic fields and document-level matching depends on them); only the graph derived from the
    now-replaced chunks goes. A version with no graph rows is simply "no graph evidence": kag.plan() cannot
    match it (matching starts from entity edges), so it degrades to the non-KAG path. Nothing is rebuilt here
    (no flag lookup, no models); the ingest hook (when enabled) or `docket library graph-integrity --repair
    --apply` / `docket documents build` rebuild it. Other versions' documents and shared entities are untouched
    (an entity survives while any document references it). Harmless and cheap when KAG never wrote a graph."""
    p = {"v": evidence_version_id}
    n = 0
    for tbl in ("kag_document_entities", "kag_document_clauses"):
        n += session.execute(text(
            f"DELETE FROM {tbl} WHERE document_id IN (SELECT id FROM documents WHERE evidence_version_id = :v)"), p).rowcount or 0
    if n:
        gc_orphan_entities(session)
    return n


@dataclass(frozen=True)
class RepairReport:
    """Counts only. `candidates` = documents with dangling/mismatched/stale/legacy edges. `repairable` = of
    those, current (READY, ACTIVE) with stored chunks. Unrepairable ones are reported, never changed."""
    candidates: int = 0
    repairable: int = 0
    rebuilt: int = 0
    failed: int = 0
    deferred: int = 0            # repairable but beyond the per-run bound
    unrepairable_not_current: int = 0   # version not READY or source not ACTIVE
    unrepairable_no_chunks: int = 0     # no stored chunks to rebuild from
    orphan_entities_removed: int = 0


def repair_graph(session_factory, lock, *, apply: bool = False, max_documents: int = 500) -> RepairReport:
    """Rebuild the graph of ONLY the affected documents, from the stored chunks (no original files, models
    or network). Dry-run (default) takes no lock and writes nothing. Apply runs under the library writer
    lock, one transaction per document (`build_for_version`, kag=True: rebuilds regardless of the
    kag_scoping setting because the user asked explicitly), then one orphan GC. Idempotent: rebuilt documents
    are clean, so a second run has nothing repairable."""
    from sqlalchemy import select

    from docket.core.db.models import Chunk, Document, EvidenceVersion, Source

    with session_factory() as session:
        todo: list[str] = []
        not_current = no_chunks = 0
        for did in sorted(affected_document_ids(session)):
            d = session.get(Document, did)
            v = session.get(EvidenceVersion, d.evidence_version_id) if d else None
            src = session.get(Source, v.source_id) if v else None
            if v is None or src is None or v.status != VersionStatus.READY or src.status != SourceStatus.ACTIVE:
                not_current += 1
            elif session.execute(select(Chunk.id).where(Chunk.evidence_version_id == v.id).limit(1)).first() is None:
                no_chunks += 1
            else:
                todo.append(v.id)
    batch, deferred = todo[:max_documents], max(0, len(todo) - max_documents)
    base = dict(candidates=len(todo) + not_current + no_chunks, repairable=len(todo), deferred=deferred,
                unrepairable_not_current=not_current, unrepairable_no_chunks=no_chunks)
    if not apply or not batch:
        return RepairReport(**base)
    from docket.knowledge.documents.builder import build_for_version

    rebuilt = failed = 0
    with lock.hold("repairing the entity graph"):
        for vid in batch:
            if build_for_version(session_factory, vid, True):
                rebuilt += 1
            else:
                failed += 1
        with session_factory() as session:
            gc = gc_orphan_entities(session)
            session.commit()
    return RepairReport(**base, rebuilt=rebuilt, failed=failed, orphan_entities_removed=gc.entities)


# --- query ---------------------------------------------------------------

@dataclass
class KagPlan:
    active: bool = False
    reason: str = ""
    mode: str = "none"  # none | unique | multi
    entities: list[str] = field(default_factory=list)
    version_ids: list[str] = field(default_factory=list)
    document_ids: list[int] = field(default_factory=list)
    clause: ClauseType | None = None
    clause_chunk_ids: dict[str, float] = field(default_factory=dict)  # chunk id -> confidence (the requested type)
    clause_absent: bool = False
    file_name: str | None = None
    top_version_id: str | None = None

    def to_dict(self) -> dict:
        return {
            "mode": self.mode, "reason": self.reason, "entities": self.entities,
            "documents": len(self.version_ids), "clause": self.clause.name if self.clause else None,
            "clause_chunks": len(self.clause_chunk_ids), "clause_absent": self.clause_absent,
        }


MAX_SOFT_DOCS = 3

_VARIANT_SQL = (
    "SELECT v.variant, e.id FROM kag_entity_variants v JOIN kag_entities e ON e.id = v.entity_id "
    "WHERE v.variant IN ({ph})"
)
_DOCS_SQL = (
    "SELECT de.entity_id, d.id, d.evidence_version_id, d.file_name, d.doc_text, de.role, d.title "
    "FROM kag_document_entities de JOIN documents d ON d.id = de.document_id "
    "JOIN evidence_versions ev ON ev.id = d.evidence_version_id JOIN sources s ON s.id = ev.source_id "
    "WHERE de.entity_id IN ({ph}) AND s.status = :active AND ev.status = :ready"
)


def _windows(question: str, max_n: int = 6):
    """(norm_text, start_token_idx, end_idx, first_token_capitalised) for each token window."""
    toks = [(m.group(0), m.start()) for m in re.finditer(r"[A-Za-z0-9][A-Za-z0-9'’&.\-]*", question)]
    cleaned = [(_clean(t), pos) for t, pos in toks]
    # one raw token may split into several cleaned tokens (hyphens); flatten with a capitalisation flag
    flat: list[tuple[str, bool, int]] = []
    for i, (ctoks, _pos) in enumerate(cleaned):
        raw = toks[i][0]
        for j, t in enumerate(ctoks):
            flat.append((t, raw[:1].isupper() or raw.isupper(), i))
    n = len(flat)
    for i in range(n):
        for k in range(1, max_n + 1):
            if i + k > n:
                break
            seg = flat[i:i + k]
            yield " ".join(t for t, _, _ in seg), i, i + k, seg[0][1]


def match_entities(engine: Engine, question: str) -> list[tuple[int, str, tuple[int, int]]]:
    """Entities named in the question: [(entity_id, matched variant, (start, end))], longest spans only."""
    wins = [(w, s, e, cap) for w, s, e, cap in _windows(question) if usable_variant(w)]
    if not wins:
        return []
    keys = sorted({w for w, *_ in wins})
    found: dict[str, set[int]] = {}
    with engine.connect() as conn:
        for i in range(0, len(keys), 400):
            part = keys[i:i + 400]
            rows = conn.execute(
                text(_VARIANT_SQL.format(ph=",".join(f":p{j}" for j in range(len(part))))),
                {f"p{j}": v for j, v in enumerate(part)},
            ).all()
            for v, eid in rows:
                found.setdefault(v, set()).add(eid)
    hits: list[tuple[int, str, tuple[int, int]]] = []
    spans: list[tuple[int, int, set[int], str]] = []
    for w, s, e, cap in wins:
        if w in found:
            if len(w.split()) == 1 and not cap:
                continue  # a lone lower-case word is an ordinary word, not a name
            spans.append((s, e, found[w], w))
    spans.sort(key=lambda x: (-(x[1] - x[0]), x[0]))
    kept: list[tuple[int, int, set[int], str]] = []
    for s, e, ids, w in spans:
        if any(s >= ks and e <= ke for ks, ke, _, _ in kept):
            continue  # inside a longer matched name
        kept.append((s, e, ids, w))
    for s, e, ids, w in kept:
        for eid in sorted(ids):
            hits.append((eid, w, (s, e)))
    return hits


def plan(engine: Engine, question: str, scope_version_ids: list[str] | None = None) -> KagPlan:
    """Never raises. An inactive plan means 'do exactly what happens without KAG'."""
    try:
        return _plan(engine, question, scope_version_ids)
    except Exception:  # noqa: BLE001
        import logging

        logging.getLogger(__name__).warning("kag planning failed; searching globally", exc_info=True)
        return KagPlan(reason="error")


def _graph_trustworthy(engine: Engine, document_ids: list[int]) -> bool:
    """'No clause rows' only means 'clause absent' when the document's graph provably belongs to its current
    chunks: its version has chunks and none of its edges is dangling or points at another version's chunk.
    A stale/partial graph is UNKNOWN, never evidence of absence (fail safe: the caller falls back to normal
    retrieval and abstention rules). Fully built documents are unaffected."""
    ids = ",".join(str(int(d)) for d in document_ids)
    with engine.connect() as conn:
        no_chunks = conn.execute(text(
            "SELECT COUNT(*) FROM documents d WHERE d.id IN (" + ids + ") AND NOT EXISTS "
            "(SELECT 1 FROM chunks c WHERE c.evidence_version_id = d.evidence_version_id)")).scalar_one()
        stale = 0
        for tbl, nullable in (("kag_document_entities", True), ("kag_document_clauses", False)):
            stale += conn.execute(text(
                f"SELECT COUNT(*) FROM {tbl} x JOIN documents d ON d.id = x.document_id WHERE d.id IN ({ids}) "
                f"AND {'x.chunk_id IS NOT NULL AND ' if nullable else ''}NOT EXISTS "
                "(SELECT 1 FROM chunks c WHERE c.id = x.chunk_id AND c.evidence_version_id = d.evidence_version_id)")).scalar_one()
    return not no_chunks and not stale


def _plan(engine: Engine, question: str, scope_version_ids: list[str] | None) -> KagPlan:
    clause = detect_clause_type(question)
    hits = match_entities(engine, question)
    if not hits:
        return KagPlan(reason="no entity named", clause=clause)
    by_span: dict[tuple[int, int], set[int]] = {}
    for eid, _w, span in hits:
        by_span.setdefault(span, set()).add(eid)
    ent_ids = sorted({e for ids in by_span.values() for e in ids})
    with engine.connect() as conn:
        rows = conn.execute(
            text(_DOCS_SQL.format(ph=",".join(f":e{j}" for j in range(len(ent_ids))))),
            {**{f"e{j}": e for j, e in enumerate(ent_ids)}, "active": SourceStatus.ACTIVE.name, "ready": VersionStatus.READY.name},
        ).all()
        names = {r[0]: r[1] for r in conn.execute(
            text("SELECT id, display FROM kag_entities WHERE id IN (" + ",".join(str(int(e)) for e in ent_ids) + ")"))}
    scope = set(scope_version_ids) if scope_version_ids is not None else None
    # entity -> {document_id: (version_id, file_name, doc_text, role_rank, title)}
    docs_by_entity: dict[int, dict[int, tuple[str, str | None, str, int, str]]] = {}
    for eid, did, vid, fname, dtext, role, title in rows:
        if scope is not None and vid not in scope:
            continue
        rank = 0 if role in ("party", "filename") else 1
        old_ = docs_by_entity.setdefault(eid, {}).get(did)
        if old_ is None or rank < old_[3]:
            docs_by_entity[eid][did] = (vid, fname, dtext or "", rank, title or "")
    ent_names = [names.get(e, str(e)) for e in ent_ids]
    # each named span is satisfied by the docs of ANY of its candidate entities; all spans must hold
    per_span: list[dict[int, tuple[str, str | None, str, int, str]]] = []
    for span, ids in by_span.items():
        union: dict[int, tuple[str, str | None, str, int, str]] = {}
        for e in ids:
            for did, v in docs_by_entity.get(e, {}).items():
                if did not in union or v[3] < union[did][3]:
                    union[did] = v
        per_span.append(union)
    if any(not d for d in per_span):
        return KagPlan(reason="named entity has no document in scope", entities=ent_names, clause=clause)
    common = set(per_span[0])
    for d in per_span[1:]:
        common &= set(d)
    if not common:
        return KagPlan(reason="named entities share no document", entities=ent_names, clause=clause)
    docs = {did: (lambda vs: (vs[0][0], vs[0][1], vs[0][2], max(v[3] for v in vs), vs[0][4]))([d[did] for d in per_span]) for did in common}
    # Narrow a crowd of candidates: a document where the name is a party beats one that merely
    # mentions it, then the one whose title shares the most words with the question.
    if len(docs) > 1:
        q_tokens = _title_tokens(question)
        def key(did: int) -> tuple[int, int]:
            v = docs[did]
            return (v[3], -len(q_tokens & _title_tokens(f"{v[4]} {v[1] or ''}")))
        best = min(key(d) for d in docs)
        docs = {d: v for d, v in docs.items() if key(d) == best}
    # exact copies of one file (same text) count as one document
    distinct_text = {t[2][:2000] for t in docs.values()}
    if len(docs) == 1 or len(distinct_text) == 1:
        mode = "unique"
    elif len(docs) <= MAX_SOFT_DOCS:
        mode = "multi"
    else:
        return KagPlan(reason=f"{len(docs)} documents match; too ambiguous", entities=ent_names, clause=clause)
    dids = sorted(docs)
    p = KagPlan(
        active=True, reason="matched", mode=mode, entities=ent_names, document_ids=dids,
        version_ids=[docs[d][0] for d in dids], clause=clause,
        file_name=docs[dids[0]][1], top_version_id=docs[dids[0]][0],
    )
    if clause is not None:
        with engine.connect() as conn:
            crow = conn.execute(
                text("SELECT chunk_id, confidence FROM kag_document_clauses WHERE clause_type = :t AND document_id IN ("
                     + ",".join(str(int(d)) for d in dids) + ")"), {"t": clause.name}).all()
        p.clause_chunk_ids = {c: float(cf) for c, cf in crow}
        p.clause_absent = bool(mode == "unique" and clause.can_be_absent and not crow and _graph_trustworthy(engine, dids))
    return p


_TITLE_STOP = _STOP | _SUFFIX_WORDS | {
    "pdf", "txt", "docx", "exhibit", "ex", "what", "much", "many", "does", "required", "notice", "party", "between",
}


def _title_tokens(s: str) -> set[str]:
    return {t[:-1] if len(t) > 4 and t.endswith("s") else t for t in _clean(s) if len(t) > 3 and t not in _TITLE_STOP and not t.isdigit()}


def dedupe_ids(engine: Engine, ids: list[str]) -> list[str]:
    """Drop chunks whose text hash repeats an earlier id (the same file ingested under several
    sources would otherwise fill every slot with identical passages). Order is preserved."""
    if len(ids) < 2:
        return ids
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, content_hash FROM chunks WHERE id IN (" + ",".join(f":i{j}" for j in range(len(ids))) + ")"),
                            {f"i{j}": c for j, c in enumerate(ids)}).all()
    h = {r[0]: r[1] for r in rows}
    seen: set[str] = set()
    out: list[str] = []
    for c in ids:
        k = h.get(c) or c
        if k in seen:
            continue
        seen.add(k)
        out.append(c)
    return out


def scoped_query(question: str, plan_: KagPlan) -> str:
    """Clause-focused wording for the in-document search."""
    if plan_.clause is None:
        return question
    return f"{question} {plan_.clause.hint}"


def fuse(global_ids: list[str], scoped_ids: list[str], limit: int, *, scoped_weight: float = 1.5, k: int = 60) -> list[tuple[str, float]]:
    """Weighted RRF of the scoped list and the global list. With these weights the first
    ~8 scoped candidates outrank any global-only candidate, but nothing global is dropped
    unless the limit cuts it."""
    scores: dict[str, float] = {}
    for r, cid in enumerate(scoped_ids):
        scores[cid] = scores.get(cid, 0.0) + scoped_weight / (k + r + 1)
    for r, cid in enumerate(global_ids):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + r + 1)
    return sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:limit]


def absent_note(plan_: KagPlan, cite_label: str | None = None) -> str:
    """Prompt addendum for a deterministic "no such clause" finding.

    `cite_label` must be the citation tag of a REAL excerpt of the named document that is in the
    prompt (the caller picks it); without one the model is not told to cite and the normal
    citation/abstention rules apply, so nothing is ever cited that was not shown."""
    name = plan_.file_name or "the named document"
    label = plan_.clause.label if plan_.clause else "that clause"
    head = (
        f"\n\nClause check (deterministic scan of every passage of {name}): no passage of that document mentions "
        f"{label}. "
    )
    if not cite_label:
        return head + (
            f"If the excerpts above do not show it, say plainly that {name} contains no {label} provision. "
            "Do not guess a value."
        )
    return head + (
        f"The excerpts above do not show it, so the answer to the question is that {name} contains no {label} "
        "provision. That is a complete, answerable finding: do NOT reply with the abstention sentence. "
        f"State it plainly in one sentence naming {name}, and end the sentence with the citation tag {cite_label} "
        "(an excerpt of that same document). Do not guess a value or describe a clause that is not in the excerpts."
    )


def pick_cite_label(plan_: KagPlan, resolved) -> str | None:
    """Citation tag of the best-ranked prompt excerpt that belongs to the planned document."""
    for rc in resolved:
        if rc.evidence_version_id in set(plan_.version_ids):
            return rc.citation_label
    return None
