"""Document identity resolution for soft document-aware routing (M-B1, default off).

Pure, deterministic, no model. Decides WHICH documents a question refers to from document-layer
metadata (title, dates, company/party names, file-name company token, document type); the existing
hybrid retrieval decides WHICH chunks. The output is a *soft suggestion*: the caller adds a scoped
retrieval leg and fuses it with the global pool; nothing is ever removed.

Identity rules (docs: evals/suites/experiments/eb2a_audit.md section 7.3):

  E0  explicit scope (caller boundary / named file) is authoritative: this module is not consulted
      for inference when the question explicitly names one file (the caller guards that), and it
      only ever sees versions inside the caller's scope.
  E1  a question that quotes a full file name (with extension) is explicit. If that name matches no
      single eligible file the resolver still refuses to infer ("explicit_name_present").
  E2  a quoted file name that exists only as an INELIGIBLE version (revoked source, superseded,
      pending) yields "named_source_unavailable": never routed to a byte-identical or similar copy.
  I1  inference only runs over eligible ∩ scope versions, filtered BEFORE any signal is computed.
  D1  byte-identical content (same evidence_versions.content_hash, distinct version ids) is one
      document group; the canonical member is chosen by a fixed key, all members are recorded.
  D2  near-duplicates (different bytes) are never collapsed.
  T1  a title-only route must cover at least TITLE_COVERAGE_MIN of the question's own title phrase.
  T2  a title/date shared by more than MAX_GROUPS distinct-content documents is inactive.

Nothing here reads or writes kag_* tables. No private text is returned in the decision: only
version ids, rule names, signal names and a score (the caller's trace carries the same).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Collection, Iterable, Sequence

from sqlalchemy import Engine, bindparam, text

logger = logging.getLogger(__name__)

PARAMS_VERSION = "mb1-1"
MAX_ROUTER_DOCS = 20_000
SCOPED_TOP_K = 6
TITLE_COVERAGE_MIN = 0.5

PARAMS = {
    "threshold": 0.55, "margin": 0.10, "max_groups": 2,
    "title_w": {"1": 0.70, "2": 0.60, "3-6": 0.30, "7+": 0.12},
    "title_partial_factor": 0.70,
    "date_w": {"1": 0.65, "2": 0.50, "3-5": 0.25, "6+": 0.10},
    "entity_w": {"1": 0.70, "2": 0.55, "3+": 0.30},
    "filename_company": {"1": 0.60, "2": 0.45, "3+": 0.25},
    "date_conflict_factor": 0.5, "amendment_mismatch_factor": 0.5,
    "entity_missing_factor": 0.5, "title_missing_factor": 0.7, "title_incomplete_factor": 0.5,
    "generic_lowercase_df": 0.03,
}

_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september",
           "october", "november", "december"]
_MON = "|".join(_MONTHS)
_DATE_RX = [
    (re.compile(rf"\b({_MON})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s+(\d{{4}})", re.I), "mdy"),
    (re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?({_MON})\s*,?\s+(\d{{4}})", re.I), "dmy"),
]
_TYPE_NOUNS = {"agreement", "contract", "arrangement", "pact"}
_STOP = {"the", "a", "an", "of", "to", "in", "on", "at", "by", "for", "with", "from", "and", "or", "this", "that",
         "is", "are", "was", "does", "do", "did", "under", "between", "dated", "exhibit", "ex", "inc", "llc", "ltd",
         "corp", "co", "company", "limited", "corporation", "what", "which", "when", "whose", "how", "if", "it",
         "its", "be", "any", "as", "has", "have", "who"}
_NAME_FRAGMENT_START = {"if", "the", "this", "that", "and", "or", "by", "between", "of", "a", "an", "in", "on",
                        "such", "each", "any", "all", "as", "to"}
_SUFFIXES = {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "company", "plc", "lp",
             "llp", "sa", "nv", "bv", "gmbh", "ag"}
_AMEND_RX = re.compile(r"\b(?:amendment|amended|addendum|supplement|supplemental)\b", re.I)
_LEAD = {"does", "can", "is", "are", "what", "when", "from", "how", "under", "if", "which", "whose", "on", "for", "in",
         "the", "a", "an", "do", "who", "where", "whom", "was", "were", "has", "have", "quote", "contract",
         "agreement", "file"}
_COPY_SUFFIX = re.compile(r"\(\d+\)\s*(?:\.[A-Za-z0-9]{1,5})?$")


# ---------------------------------------------------------------- small helpers

def norm_tokens(s: str) -> list[str]:
    s = s.lower().replace("licence", "license")
    out = []
    for t in re.findall(r"[a-z0-9]+", s):
        if t in _TYPE_NOUNS:
            t = "agreement"
        elif len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]
        out.append(t)
    return out


def parse_dates(s: str) -> set[str]:
    out: set[str] = set()
    for rx, order in _DATE_RX:
        for m in rx.finditer(s):
            g = m.groups()
            mo, d, y = (g[0], g[1], g[2]) if order == "mdy" else (g[1], g[0], g[2])
            try:
                out.add(f"{int(y):04d}-{_MONTHS.index(mo.lower()) + 1:02d}-{int(d):02d}")
            except ValueError:
                pass
    return out


def _bucket(n: int, keys: list[tuple[str, int]]) -> str:
    for k, hi in keys:
        if n <= hi:
            return k
    return keys[-1][0]


def _contig(seq: Sequence[str], sub: Sequence[str]) -> bool:
    n = len(sub)
    return n > 0 and any(list(seq[i:i + n]) == list(sub) for i in range(len(seq) - n + 1))


def verbatim_name_span(question: str, file_name: str) -> tuple[int, int] | None:
    """Span of the verbatim full file name (WITH its extension) inside `question`, case-insensitive, at
    non-alphanumeric boundaries. Works for names with commas, parentheses and trailing dots. A name that is
    a fragment of a longer quoted name is found only by the longer name's own match (see `longest_names`)."""
    name = (file_name or "").strip()
    if not name or "." not in name:
        return None
    m = re.search(rf"(?<![A-Za-z0-9_-]){re.escape(name)}(?![A-Za-z0-9])", question, re.I)
    return m.span() if m else None


def longest_names(question: str, names: Iterable[str]) -> list[str]:
    """Distinct (case-folded) file names quoted verbatim in `question`, after dropping matches that lie
    inside a longer match. Deterministic order."""
    spans: dict[str, tuple[int, int]] = {}
    for n in sorted({x for x in names if x}, key=str.lower):
        sp = verbatim_name_span(question, n)
        if sp is not None:
            spans.setdefault(n.lower(), sp)
    return sorted(k for k, sp in spans.items()
                  if not any(o != sp and o[0] <= sp[0] and sp[1] <= o[1] for o in spans.values()))


def canonical_key(file_name: str, version_id: str) -> tuple:
    """Fixed tie-break among byte-identical copies when none is named: no copy suffix `(n)` first, then the
    shorter file name, then the lowest version id. Deterministic; content similarity is never used."""
    return (1 if _COPY_SUFFIX.search(file_name or "") else 0, len(file_name or ""), (file_name or "").lower(), version_id)


def title_phrase(question: str) -> list[str]:
    """The question's own title phrase as normalised tokens: capitalised words (and of/and/&/for/the inside)
    directly before a type noun (agreement/contract/...), lead words removed, the type noun included.
    Empty when the question has no such phrase."""
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'&.\-]*", question)
    for i, w in enumerate(words):
        if w.lower().strip(".,") in _TYPE_NOUNS or w.lower().strip(".,") in ("licence", "license"):
            if w.lower().strip(".,") in ("licence", "license") and not (i + 1 < len(words) and words[i + 1].lower().strip(".,") in _TYPE_NOUNS):
                continue
            j = i
            while j - 1 >= 0 and (words[j - 1][:1].isupper() or words[j - 1].lower() in ("of", "and", "&", "for", "the", "de")
                                  or words[j - 1].isdigit()) and words[j - 1].lower() not in _MONTHS:
                j -= 1
            phrase = words[j:i + 1]
            while phrase and phrase[0].lower().strip(".,") in _LEAD - {"agreement", "contract"}:
                phrase = phrase[1:]
            toks = [t for t in norm_tokens(" ".join(phrase)) if not t.isdigit()]
            if len(toks) >= 2:
                return toks
            return []
    return []


# ---------------------------------------------------------------- the decision

@dataclass(frozen=True)
class IdentityDecision:
    routed: bool
    reason: str                                   # closed vocabulary (see below)
    version_ids: tuple[str, ...] = ()             # canonical members only; subset of eligible ∩ scope
    shadow: dict = field(default_factory=dict)    # canonical version id -> byte-identical copies (trace only)
    rules: tuple[str, ...] = ()
    signals: tuple[str, ...] = ()                 # signal NAMES only (title/date/entity/filecompany)
    score: float = 0.0
    mode: str = "none"                            # "inferred" | "none"

    def trace(self) -> dict:
        """Ids, hashes and counts only: no question text, file names, titles, dates or chunk text."""
        return {
            "mode": self.mode, "reason": self.reason, "rules": list(self.rules), "signals": list(self.signals),
            "score": round(self.score, 2), "n_versions": len(self.version_ids),
            "n_shadow": sum(len(v) for v in self.shadow.values()), "version_ids": list(self.version_ids),
            "shadow_version_ids": {k: list(v) for k, v in self.shadow.items()}, "params": PARAMS_VERSION,
        }


def _none(reason: str, *rules: str) -> IdentityDecision:
    return IdentityDecision(False, reason, rules=tuple(rules))


@dataclass
class _Doc:
    did: int
    version_id: str
    file_name: str
    doc_type: str
    chash: str
    dates: set
    titles: list
    company_key: str
    head_tokens: list


class IdentityIndex:
    """Read-only in-memory view of the document layer for ELIGIBLE versions only (ACTIVE source, READY or
    TEXT_READY version). Built from `documents` + `evidence_versions.content_hash`; no schema change."""

    def __init__(self, engine: Engine, eligible: Collection[str]) -> None:
        self.docs: dict[int, _Doc] = {}
        self.stamp = self.make_stamp(engine, eligible)
        elig = set(eligible)
        with engine.connect() as c:
            rows = c.execute(text(
                "SELECT d.id, d.evidence_version_id, COALESCE(d.file_name,''), d.doc_type, COALESCE(d.title,''), "
                "d.dates_json, d.doc_text, ev.content_hash FROM documents d "
                "JOIN evidence_versions ev ON ev.id = d.evidence_version_id")).all()
        lower_df: dict[str, int] = defaultdict(int)
        n = 0
        for did, vid, fn, dt, title, dj, dtext, ch in rows:
            if vid not in elig:                    # I1: eligibility BEFORE any signal is computed
                continue
            n += 1
            dtext = dtext or ""
            head = dtext[:3000]
            for w in set(re.findall(r"\b[a-z]{3,}\b", dtext)):
                lower_df[w] += 1
            dates: set[str] = set()
            try:
                dates |= {v for v in json.loads(dj).values() if v} if dj else set()
            except (ValueError, AttributeError):
                pass
            dates |= parse_dates(head)
            stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", fn)
            tails: list[list[str]] = []
            first = dtext.split("\n", 1)[0]
            for cand in (title, first, re.split(r"[-_]", re.sub(r"\(\d+\)$", "", stem))[-1]):
                cs = re.sub(r"\(\d+\)", "", cand).strip()
                if cs and len(cs) <= 120 and not re.search(r"\d{4}|\d\s\d{2}\s", cs):
                    tk = [t for t in norm_tokens(cs) if t not in ("exhibit", "ex") and not t.isdigit()]
                    if 1 <= len(tk) <= 12 and tk not in tails:
                        tails.append(tk)
            self.docs[did] = _Doc(did, vid, fn, dt or "", ch, dates, tails,
                                  re.split(r"[_,\- (]", stem)[0].lower(), norm_tokens(dtext[:4000]))
        self.n_docs = n
        self.generic = {w for w, k in lower_df.items() if k / max(1, n) >= PARAMS["generic_lowercase_df"]}
        self.by_hash: dict[str, list[int]] = defaultdict(list)
        for d in self.docs.values():
            self.by_hash[d.chash].append(d.did)

    @staticmethod
    def make_stamp(engine: Engine, eligible: Collection[str]) -> tuple:
        """Cheap fingerprint of what the index was built from: the eligible set and the documents table."""
        with engine.connect() as c:
            n, mx = c.execute(text("SELECT COUNT(*), COALESCE(MAX(id), 0) FROM documents")).one()
        h = hashlib.sha1("\n".join(sorted(eligible)).encode()).hexdigest()
        return (len(eligible), h, n, mx)

    # -- name runs (company/party candidates), strict: no fragments, no single generic words
    @staticmethod
    def _name_runs(question: str):
        toks = re.findall(r"[A-Za-z0-9][A-Za-z0-9'&.\-]*|[,;:?()\"]", question)
        runs, cur = [], []
        for t in toks + ["."]:
            if t[0].isalnum() and (t[0].isupper() or t[0].isdigit() or (cur and t.lower() in ("of", "and", "&", "de", "the"))):
                cur.append(t)
            else:
                if cur:
                    runs.append(cur)
                cur = []
        out = []
        for r in runs:
            while r and r[0].lower() in _LEAD:
                r = r[1:]
            while r and r[-1].lower() in ("of", "and", "the", "&"):
                r = r[:-1]
            if not r:
                continue
            r = [x for x in r if x.lower().strip(".,") not in _MONTHS and not x.isdigit()]
            while r and r[0].lower() in _LEAD:
                r = r[1:]
            if not r:
                continue
            low = [x.lower().strip(".,") for x in r]
            if low[-1] in ("agreement", "contract", "licence", "license", "amendment"):
                continue                                           # a title-like run, not a company
            has_suffix = low[-1].strip(".") in _SUFFIXES or (len(low) > 1 and low[-1] in _SUFFIXES)
            out.append((r, has_suffix))
        return out

    def decide(self, question: str, scope: Collection[str] | None = None) -> IdentityDecision:
        P = PARAMS
        scope_set = set(scope) if scope is not None else None
        docs = {k: d for k, d in self.docs.items() if scope_set is None or d.version_id in scope_set}
        if not docs:
            return _none("no_eligible_documents")
        qlow = question.lower()
        qtok = norm_tokens(question)
        qdates = parse_dates(question)
        want_amend = bool(_AMEND_RX.search(question))
        # E1: a quoted full file name is explicit; inference is not attempted (the caller scopes it).
        if longest_names(question, (d.file_name for d in docs.values())):
            return _none("explicit_name_present", "E1")
        sig: dict[int, dict[str, float]] = defaultdict(dict)
        by_key: dict[str, list[int]] = defaultdict(list)
        for d in docs.values():
            if len(d.company_key) >= 5:
                by_key[d.company_key].append(d.did)
        for key, dids in by_key.items():
            if re.search(rf"(?<![a-z0-9]){re.escape(key)}(?:inc|corp|ltd|llc|co|holdings?)?(?![a-z]|\d)", qlow):
                ngroups = len({docs[x].chash for x in dids})
                w = P["filename_company"][_bucket(ngroups, [("1", 1), ("2", 2), ("3+", 10**9)])]
                for x in dids:
                    sig[x]["filecompany"] = max(sig[x].get("filecompany", 0), w)
        qwords = re.findall(r"[A-Za-z0-9]+", question)

        def incomplete(sub: list[str]) -> bool:
            for i in range(len(qtok) - len(sub) + 1):
                if qtok[i:i + len(sub)] == sub:
                    j = i - 1
                    extra = 0
                    while (j > 0 and j < len(qwords) and qwords[j][:1].isupper() and qwords[j].lower() not in _LEAD
                           and qwords[j].lower() not in _MONTHS):
                        extra += 1
                        j -= 1
                    return extra > 0
            return False

        matches: dict[int, tuple[int, bool, list[str]]] = {}
        inc: dict[int, bool] = {}
        for d in docs.values():
            best = None
            for t in d.titles:
                if _contig(qtok, t) and (len(t) >= 2 or t[0] != "agreement"):
                    if best is None or (len(t), False) >= (best[0], best[1]):
                        best = (len(t), False, t)
                        inc[d.did] = incomplete(t)
                tp = [x for x in t if x != "agreement"]
                if tp and tp != t and _contig(qtok, tp) and len(tp) >= 2 and (best is None or (len(tp), True) > (best[0], best[1])):
                    best = (len(tp), True, tp)
                    inc[d.did] = incomplete(tp)
            if best:
                matches[d.did] = best
        if matches:
            top = max(v[0] for v in matches.values())
            matches = {k: v for k, v in matches.items() if v[0] == top}
            groups = len({docs[k].chash for k in matches})
            w = P["title_w"][_bucket(groups, [("1", 1), ("2", 2), ("3-6", 6), ("7+", 10**9)])]
            for k, (_, partial, _t) in matches.items():
                sig[k]["title"] = w * (P["title_partial_factor"] if partial else 1.0) * (P["title_incomplete_factor"] if inc.get(k) else 1.0)
        if qdates:
            dm = [d.did for d in docs.values() if d.dates & qdates]
            groups = len({docs[k].chash for k in dm})
            w = P["date_w"][_bucket(groups, [("1", 1), ("2", 2), ("3-5", 5), ("6+", 10**9)])]
            for k in dm:
                sig[k]["date"] = w
        title_tokens = {x for k in matches for t in (docs[k].titles) for x in t} if matches else set()
        ent_hits: dict[int, float] = {}
        for run, has_suffix in self._name_runs(question):
            rt = norm_tokens(" ".join(run))
            core = [t for t in rt if t not in _SUFFIXES]
            if not core or core[0] in _NAME_FRAGMENT_START:
                continue
            if len(core) == 1:
                w1 = core[0]
                distinctive = len(w1) >= 5 and w1 not in self.generic and w1 not in _STOP and w1 not in title_tokens
                if not (distinctive or (has_suffix and len(w1) >= 4 and w1 not in _STOP)):
                    continue
            if all(t in self.generic or t in _STOP for t in core) and len(core) < 3 and not has_suffix:
                continue
            dm = [d.did for d in docs.values() if _contig(d.head_tokens, rt) or _contig(d.head_tokens, core)
                  or (len(core) == 1 and d.company_key.startswith(core[0]) and len(core[0]) >= 5)]
            if not dm:
                continue
            groups = len({docs[d].chash for d in dm})
            w = P["entity_w"][_bucket(groups, [("1", 1), ("2", 2), ("3+", 10**9)])]
            for d in dm:
                ent_hits[d] = max(ent_hits.get(d, 0), w)
        for d, w in ent_hits.items():
            sig[d]["entity"] = w
        scored: list[tuple[float, int]] = []
        for did, s in sig.items():
            p = 1.0
            for w in s.values():
                p *= 1 - w
            sc = 1 - p
            d = docs[did]
            if qdates and d.dates and not (d.dates & qdates):
                sc *= P["date_conflict_factor"]
            if ent_hits and "entity" not in s:
                sc *= P["entity_missing_factor"]
            if matches and "title" not in s:
                sc *= P["title_missing_factor"]
            is_amend = d.doc_type == "amendment" or any(t and t[0] in ("amendment", "addendum") for t in d.titles)
            if is_amend != want_amend:
                sc *= P["amendment_mismatch_factor"]
            scored.append((sc, did))
        scored.sort(key=lambda x: (-x[0], docs[x[1]].version_id))
        if not scored or scored[0][0] < P["threshold"]:
            return _none("below_threshold")
        best = scored[0][0]
        near = [(s, d) for s, d in scored if s >= P["threshold"] and best - s <= P["margin"]]
        group_order: list[str] = []
        for s, d in near:
            if docs[d].chash not in group_order:
                group_order.append(docs[d].chash)
        if len(group_order) > P["max_groups"]:
            return _none("ambiguous", "T2")
        # T1: a title-only route must cover the question's own title phrase.
        top_dids = [d for _, d in near]
        only_title = all(set(sig[d]) == {"title"} for d in top_dids)
        rules = ["I1"]
        if only_title:
            phrase = title_phrase(question)
            if phrase:
                tt = max((matches[d][2] for d in top_dids if d in matches), key=len, default=[])
                cov = sum(1 for t in tt if t in phrase) / len(phrase)
                if cov < TITLE_COVERAGE_MIN:
                    return _none("title_coverage", "T1")
                rules.append("T1")
        # D1: byte-identical copies are one group; canonical member by a fixed key; all recorded.
        canon: list[str] = []
        shadow: dict[str, tuple[str, ...]] = {}
        for g in group_order:
            members = sorted((docs[d] for d in self.by_hash[g] if d in docs),
                             key=lambda x: canonical_key(x.file_name, x.version_id))
            if not members:
                continue
            canon.append(members[0].version_id)
            if len(members) > 1:
                shadow[members[0].version_id] = tuple(m.version_id for m in members[1:])
        if not canon:
            return _none("no_eligible_documents")
        if shadow:
            rules.append("D1")
        names = sorted({k for d in top_dids for k in sig[d]})
        return IdentityDecision(True, "routed", tuple(canon), shadow, tuple(rules), tuple(names), best, "inferred")


# ---------------------------------------------------------------- E2: named but unavailable

_INELIGIBLE_SQL = text(
    "SELECT ev.id, COALESCE(ev.file_path, s.path) FROM evidence_versions ev JOIN sources s ON s.id = ev.source_id "
    "WHERE NOT (s.status = :active AND ev.status IN (:ready, :text_ready)) "
    "AND instr(lower(:q), lower(replace(COALESCE(ev.file_path, s.path), "
    "rtrim(COALESCE(ev.file_path, s.path), replace(COALESCE(ev.file_path, s.path), '/', '')), ''))) > 0"
)


def named_unavailable(engine: Engine, question: str, eligible_names: Iterable[str]) -> bool:
    """E2: True when the question quotes a full file name that exists ONLY as an ineligible version (revoked
    or tombstoned source, superseded/pending/failed version) and no eligible file carries that name."""
    from pathlib import PurePath

    from docket.core.db.models import SourceStatus, VersionStatus

    elig = {n.lower() for n in eligible_names}
    with engine.connect() as c:
        rows = c.execute(_INELIGIBLE_SQL, {"active": SourceStatus.ACTIVE.name, "ready": VersionStatus.READY.name,
                                           "text_ready": VersionStatus.TEXT_READY.name, "q": question}).all()
    cand = {PurePath(p).name for _vid, p in rows if p}
    hits = set(longest_names(question, cand | elig))
    return any(h not in elig for h in hits)


# ---------------------------------------------------------------- fusion helpers

def rrf_fuse(global_ids: list[str], scoped_ids: list[str], limit: int, *, scoped_weight: float = 1.5, k: int = 60) -> list[tuple[str, float]]:
    """Weighted RRF of the scoped list and the global list (same constants as the E-B2 arm B). Nothing global
    is dropped unless `limit` cuts it."""
    scores: dict[str, float] = {}
    for r, cid in enumerate(scoped_ids):
        scores[cid] = scores.get(cid, 0.0) + scoped_weight / (k + r + 1)
    for r, cid in enumerate(global_ids):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + r + 1)
    order = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    return order[:limit]


def dedupe_preferring(engine: Engine, ids: list[str], preferred_versions: Collection[str], *, only_preferred: bool = False) -> list[str]:
    """Drop duplicate chunk rows of byte-identical files. Among identical chunks the one from a PREFERRED
    version (the canonical/named copy) is kept, else the first seen. Order of survivors is preserved. Distinct
    versions are never merged, and the same boilerplate chunk in two different files is never dropped.
    `only_preferred=True` touches a duplicate group only when one member belongs to a preferred version (used on
    the fused pool so unrelated duplicates in the global pool stay exactly as the baseline has them)."""
    if len(ids) < 2:
        return list(ids)
    with engine.connect() as c:
        rows = c.execute(text("SELECT c.id, c.content_hash, c.evidence_version_id, ev.content_hash FROM chunks c "
                              "JOIN evidence_versions ev ON ev.id = c.evidence_version_id WHERE c.id IN :ids")
                         .bindparams(bindparam("ids", expanding=True)), {"ids": list(ids)}).all()
    # the key is (chunk hash, FILE hash): only identical chunks of byte-identical files are duplicates
    info = {r[0]: ((r[1], r[3]), r[2]) for r in rows}
    pref = set(preferred_versions)
    best: dict = {}
    for cid in ids:
        h, v = info.get(cid, ((cid, None), None))
        if h not in best or (v in pref and info[best[h]][1] not in pref):
            best[h] = cid
    out: list[str] = []
    seen: set = set()
    for cid in ids:
        h, v = info.get(cid, ((cid, None), None))
        if only_preferred and info.get(best[h], (None, None))[1] not in pref:
            out.append(cid)                       # no preferred copy in this group: leave it untouched
            continue
        if best[h] == cid and h not in seen:
            seen.add(h)
            out.append(cid)
    return out
