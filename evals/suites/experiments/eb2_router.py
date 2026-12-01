"""E-B2 experiment-only document router (deterministic, no model, no production code touched).

Identifies the document(s) a question refers to from: verbatim file name / file-name company token, title (token sequence vs the
document's title, first line and file-name tail), dates (question date vs documents.dates_json and date strings in the document head),
strictly validated company names, and a document-type (amendment vs base) check. Output is a SOFT routing suggestion: the caller adds a
scoped retrieval leg and fuses it with the global list; nothing is ever excluded.

Frozen constants are in ROUTER_PARAMS (hashed into eb2_manifest.json before any comparison run)."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field

from sqlalchemy import text

ROUTER_PARAMS = {
    "threshold": 0.55, "margin": 0.10, "max_groups": 2,
    "title_w": {"1": 0.70, "2": 0.60, "3-6": 0.30, "7+": 0.12},
    "title_partial_factor": 0.70,
    "date_w": {"1": 0.65, "2": 0.50, "3-5": 0.25, "6+": 0.10},
    "entity_w": {"1": 0.70, "2": 0.55, "3+": 0.30},
    "filename_full": 1.0, "filename_company": {"1": 0.60, "2": 0.45, "3+": 0.25},
    "date_conflict_factor": 0.5, "amendment_mismatch_factor": 0.5,
    "entity_missing_factor": 0.5, "title_missing_factor": 0.7, "title_incomplete_factor": 0.5,
    "generic_lowercase_df": 0.03,
}
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_MON = "|".join(MONTHS)
_DATE_RX = [
    (re.compile(rf"\b({_MON})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s+(\d{{4}})", re.I), "mdy"),
    (re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:day\s+of\s+)?({_MON})\s*,?\s+(\d{{4}})", re.I), "dmy"),
]
TYPE_NOUNS = {"agreement", "contract", "arrangement", "pact"}
STOP = {"the", "a", "an", "of", "to", "in", "on", "at", "by", "for", "with", "from", "and", "or", "this", "that", "is", "are", "was",
        "does", "do", "did", "under", "between", "dated", "exhibit", "ex", "inc", "llc", "ltd", "corp", "co", "company", "limited",
        "corporation", "what", "which", "when", "whose", "how", "if", "it", "its", "be", "any", "as", "has", "have", "who"}
NAME_FRAGMENT_START = {"if", "the", "this", "that", "and", "or", "by", "between", "of", "a", "an", "in", "on", "such", "each", "any", "all", "as", "to"}
SUFFIXES = {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "company", "plc", "lp", "llp", "sa", "nv", "bv", "gmbh", "ag"}
AMEND_RX = re.compile(r"\b(?:amendment|amended|addendum|supplement|supplemental)\b", re.I)


def norm_tokens(s: str) -> list[str]:
    s = s.lower().replace("licence", "license").replace(" ", " ")
    out = []
    for t in re.findall(r"[a-z0-9]+", s):
        if t in TYPE_NOUNS:
            t = "agreement"
        elif len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
            t = t[:-1]
        out.append(t)
    return out


def parse_dates(s: str) -> set[str]:
    out = set()
    for rx, order in _DATE_RX:
        for m in rx.finditer(s):
            g = m.groups()
            mo, d, y = (g[0], g[1], g[2]) if order == "mdy" else (g[1], g[0], g[2])
            try:
                out.add(f"{int(y):04d}-{MONTHS.index(mo.lower()) + 1:02d}-{int(d):02d}")
            except ValueError:
                pass
    return out


def _bucket(n: int, keys: list[tuple[str, int]]) -> str:
    for k, hi in keys:
        if n <= hi:
            return k
    return keys[-1][0]


def _contig(seq: list[str], sub: list[str]) -> bool:
    n = len(sub)
    return n > 0 and any(seq[i:i + n] == sub for i in range(len(seq) - n + 1))


@dataclass
class Doc:
    did: int
    version_id: str
    file_name: str
    doc_type: str
    chash: str
    dates: set[str]
    date_conflict_set: set[str]
    titles: list[list[str]]
    company_key: str
    doc_text_head: str
    head_tokens: list = field(default_factory=list)


@dataclass
class Route:
    active: bool
    reason: str
    version_ids: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    score: float = 0.0
    signals: dict = field(default_factory=dict)
    named_file_version_ids: list[str] = field(default_factory=list)
    candidates: list[tuple[str, float]] = field(default_factory=list)


class RouterIndex:
    """In-memory view of the document layer + KAG tables of one scratch index (read-only)."""

    def __init__(self, engine, eligible: set[str]):
        self.engine = engine
        self.docs: dict[int, Doc] = {}
        with engine.connect() as c:
            rows = c.execute(text(
                "SELECT d.id, d.evidence_version_id, COALESCE(d.file_name,''), d.doc_type, COALESCE(d.title,''), d.dates_json, d.doc_text, ev.content_hash "
                "FROM documents d JOIN evidence_versions ev ON ev.id = d.evidence_version_id JOIN sources s ON s.id = ev.source_id")).all()
            tagrows = c.execute(text("SELECT document_id, clause_type, chunk_id, confidence FROM kag_document_clauses")).all()
        n_docs = 0
        lower_df: dict[str, int] = defaultdict(int)
        for did, vid, fn, dt, title, dj, dtext, ch in rows:
            if vid not in eligible:          # authorization / ACTIVE+READY filter BEFORE any routing signal is computed
                continue
            n_docs += 1
            head = (dtext or "")[:3000]
            for w in set(re.findall(r"\b[a-z]{3,}\b", dtext or "")):   # words seen in lower case somewhere in the text
                lower_df[w] += 1
            dates = set()
            try:
                dates |= {v for v in json.loads(dj).values() if v} if dj else set()
            except (ValueError, AttributeError):
                pass
            dates |= parse_dates(head)
            stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", fn)
            tails = []
            first = (dtext or "").split("\n", 1)[0]
            for cand in (title, first, re.split(r"[-_]", re.sub(r"\(\d+\)$", "", stem))[-1]):
                cs = re.sub(r"\(\d+\)", "", cand).strip()
                if cs and len(cs) <= 120 and not re.search(r"\d{4}|\d\s\d{2}\s", cs):
                    tk = [t for t in norm_tokens(cs) if t not in ("exhibit", "ex") and not t.isdigit()]
                    if 1 <= len(tk) <= 12 and tk not in tails:
                        tails.append(tk)
            self.docs[did] = Doc(did, vid, fn, dt, ch, dates, set(dates), tails,
                                 re.split(r"[_,\- (]", stem)[0].lower(), head, norm_tokens((dtext or "")[:4000]))
        self.n_docs = n_docs
        self.generic = {w for w, k in lower_df.items() if k / max(1, n_docs) >= ROUTER_PARAMS["generic_lowercase_df"]}
        self.tags: dict[str, set[str]] = defaultdict(set)       # chunk id -> clause types
        self.doc_tags: dict[tuple[int, str], list[str]] = defaultdict(list)
        for did, ct, cid, cf in tagrows:
            if did in self.docs:
                self.tags[cid].add(ct)
                self.doc_tags[(did, ct)].append(cid)
        self.by_hash: dict[str, list[int]] = defaultdict(list)
        for d in self.docs.values():
            self.by_hash[d.chash].append(d.did)

    @staticmethod
    def _name_runs(question: str):
        """Maximal runs of capitalised words (allowing of/and/& inside), stripped of leading question words, split before type nouns."""
        lead = {"does", "can", "is", "are", "what", "when", "from", "how", "under", "if", "which", "whose", "on", "for", "in", "the", "a", "an",
                "do", "who", "where", "whom", "was", "were", "has", "have", "quote", "contract", "agreement", "file"}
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
            while r and r[0].lower() in lead:
                r = r[1:]
            while r and r[-1].lower() in ("of", "and", "the", "&"):
                r = r[:-1]
            if not r:
                continue
            r = [x for x in r if x.lower().strip(".,") not in MONTHS and not x.isdigit()]
            while r and r[0].lower() in lead:
                r = r[1:]
            if not r:
                continue
            low = [x.lower().strip(".,") for x in r]
            if any(x in ("agreement", "contract", "licence", "license", "amendment") for x in low[-1:]):
                continue                                       # title-like run
            has_suffix = low[-1].strip(".") in SUFFIXES or (len(low) > 1 and low[-1] in SUFFIXES)
            out.append((r, has_suffix))
        return out

    # ------------------------------------------------------------------ routing
    def route(self, question: str, scope: set[str] | None = None) -> Route:
        P = ROUTER_PARAMS
        qlow = question.lower()
        qtok = norm_tokens(question)
        qdates = parse_dates(question)
        want_amend = bool(AMEND_RX.search(question))
        docs = {k: d for k, d in self.docs.items() if scope is None or d.version_id in scope}
        if not docs:
            return Route(False, "no eligible documents")
        sig: dict[int, dict[str, float]] = defaultdict(dict)
        named_files: set[int] = set()
        # 1. file name
        for d in docs.values():
            stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", d.file_name).lower()
            if d.file_name.lower() in qlow or (len(stem) >= 12 and stem in qlow):
                sig[d.did]["file"] = P["filename_full"]
                named_files.add(d.did)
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
        # 2. title: longest contiguous title match wins
        qwords = re.findall(r"[A-Za-z0-9]+", question)
        lead = {"does", "can", "is", "are", "what", "when", "from", "how", "under", "if", "which", "whose", "do", "who", "the", "a", "an", "quote"}

        def incomplete(sub: list[str]) -> bool:
            """True when capitalised words directly precede the matched title (the question's title is longer than the document's)."""
            for i in range(len(qtok) - len(sub) + 1):
                if qtok[i:i + len(sub)] == sub:
                    j = i - 1
                    extra = 0
                    while j >= 0 and qwords[j][:1].isupper() and qwords[j].lower() not in lead and qwords[j].lower() not in MONTHS and j > 0:
                        extra += 1
                        j -= 1
                    return extra > 0
            return False

        matches: dict[int, tuple[int, bool]] = {}
        inc: dict[int, bool] = {}
        for d in docs.values():
            best = None
            for t in d.titles:
                if _contig(qtok, t) and (len(t) >= 2 or t[0] != "agreement"):
                    if (len(t), False) >= (best or (0, False)):
                        best = (len(t), False)
                        inc[d.did] = incomplete(t)
                tp = [x for x in t if x != "agreement"]
                if tp and tp != t and _contig(qtok, tp) and len(tp) >= 2 and (len(tp), True) > (best or (0, False)):
                    best = (len(tp), True)
                    inc[d.did] = incomplete(tp)
            if best:
                matches[d.did] = best
        if matches:
            top = max(v[0] for v in matches.values())
            matches = {k: v for k, v in matches.items() if v[0] == top}
            groups = len({docs[k].chash for k in matches})
            w = P["title_w"][_bucket(groups, [("1", 1), ("2", 2), ("3-6", 6), ("7+", 10**9)])]
            for k, (_, partial) in matches.items():
                sig[k]["title"] = w * (P["title_partial_factor"] if partial else 1.0) * (P["title_incomplete_factor"] if inc.get(k) else 1.0)
        # 3. dates
        if qdates:
            dm = [d.did for d in docs.values() if d.dates & qdates]
            groups = len({docs[k].chash for k in dm})
            w = P["date_w"][_bucket(groups, [("1", 1), ("2", 2), ("3-5", 5), ("6+", 10**9)])]
            for k in dm:
                sig[k]["date"] = w
        # 4. company/party names: capitalised runs of the question found contiguously in the document head (word-boundary, token level).
        #    Rejects title-like runs, question words, single generic words (lower-case document frequency) and anything not in the head.
        title_tokens = {x for k in matches for t in self.docs[k].titles for x in t} if matches else set()
        ent_hits: dict[int, float] = {}
        for run, has_suffix in self._name_runs(question):
            rt = norm_tokens(" ".join(run))
            core = [t for t in rt if t not in SUFFIXES]
            if not core or core[0] in NAME_FRAGMENT_START:
                continue
            if len(core) == 1:
                w = core[0]
                distinctive = len(w) >= 5 and w not in self.generic and w not in STOP and w not in title_tokens
                if not (distinctive or (has_suffix and len(w) >= 4 and w not in STOP)):
                    continue
            if all(t in self.generic or t in STOP for t in core) and len(core) < 3 and not has_suffix:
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
        # score
        scored: list[tuple[float, int]] = []
        for did, s in sig.items():
            p = 1.0
            for w in s.values():
                p *= 1 - w
            sc = 1 - p
            d = docs[did]
            if s.get("file"):                     # an explicitly quoted file name is not second-guessed
                scored.append((sc, did))
                continue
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
        scored.sort(reverse=True)
        if not scored or scored[0][0] < P["threshold"]:
            return Route(False, "below threshold", candidates=[(docs[d].file_name, round(s, 3)) for s, d in scored[:4]])
        best = scored[0][0]
        near = [(s, d) for s, d in scored if s >= P["threshold"] and best - s <= P["margin"]]
        groups_order: list[str] = []
        for s, d in near:
            if docs[d].chash not in groups_order:
                groups_order.append(docs[d].chash)
        if len(groups_order) > P["max_groups"]:
            return Route(False, f"ambiguous ({len(groups_order)} distinct documents)", candidates=[(docs[d].file_name, round(s, 3)) for s, d in scored[:4]])
        dids = [d for g in groups_order for d in self.by_hash[g] if d in docs]
        return Route(True, "routed", version_ids=[docs[d].version_id for d in dids], names=[docs[d].file_name for d in dids], score=best,
                     signals={docs[d].file_name: sig[d] for d in dids if d in sig},
                     named_file_version_ids=[docs[d].version_id for d in dids if d in named_files],
                     candidates=[(docs[d].file_name, round(s, 3)) for s, d in scored[:4]])
