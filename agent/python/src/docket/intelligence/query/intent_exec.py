"""PROTOTYPE (not wired into QueryService, no flags): one intent call decides what the question is about, then
deterministic code checks the retrieved evidence against what the answer needs before the model answers.

  1. CATALOG   only the documents the scope allows (D1..: file name, one-line title from the first chunk, tables?).
  2. INTENT    one JSON call (think off): documents, mode text|table, needs (facts the evidence must hold), simple,
               and a standalone question. The only call that sees conversation history. Repaired deterministically.
  3. TABLE     mode=table over documents with tables: the existing planner/validator/engine. Answered -> code-built
               answer. A damaged/ambiguous-data limitation is terminal; any other failure continues on the text path.
  4. TEXT      retrieval limited to the chosen documents, each `need` checked against the chunks (tokens, numbers
               exact), at most two bounded recovery retrievals, evidence ordered covering-first and capped, then ONE
               answer call (thinking off iff intent.simple) and the existing citation validation.
Every generate call goes through `CountingGateway` (per question, per kind; optional hard `CallBudget`).
"""

from __future__ import annotations

import json
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import text as sql

from docket.core.sampling import sampling
from docket.core.db.engine import get_session_factory
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.evidence.structure_store import load_structure
from docket.documents.parsing.structure import SCHEMA_VERSION
from docket.prompts.query import ADAPTIVE_QUOTE_NOTE
from docket.prompts.shared import ABSTENTION_PHRASE
from docket.intelligence.query import adaptive
from docket.intelligence.query.citations import validate_citations
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.conversation import ConversationTurn, format_history_block, trim_history
from docket.intelligence.query.scope import QueryScope, resolve as resolve_scope
from docket.intelligence.query.service import Citation, QueryService
from docket.intelligence.query.signals import load_eligible_versions
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.query import TableQuery

EVIDENCE_CAP = 8
MAX_RECOVERIES = 2
MAX_NEEDS = 4
KIND: ContextVar[str] = ContextVar("intent_call_kind", default="other")


class BudgetExceeded(RuntimeError):
    pass


class CallBudget:
    """A hard cap on generate calls, shared across questions; `charge` raises BEFORE the call that would exceed it."""

    def __init__(self, limit: int):
        self.limit, self.used = limit, 0

    def charge(self) -> None:
        if self.used + 1 > self.limit:
            raise BudgetExceeded(f"call budget of {self.limit} would be exceeded")
        self.used += 1


class CountingGateway:
    """Delegates everything; counts generate/generate_stream by the current KIND (embeddings are not counted)."""

    def __init__(self, inner: Any, budget: CallBudget | None = None):
        self.inner, self.budget = inner, budget
        self.by_kind: dict[str, int] = {}

    def reset(self) -> None:
        self.by_kind = {}

    def _count(self) -> None:
        if self.budget is not None:
            self.budget.charge()
        self.by_kind[KIND.get()] = self.by_kind.get(KIND.get(), 0) + 1

    def generate(self, *, system, prompt, **opts):
        self._count()
        return self.inner.generate(system=system, prompt=prompt, **opts)

    def generate_stream(self, *, system, prompt, **opts):
        self._count()
        yield from self.inner.generate_stream(system=system, prompt=prompt, **opts)

    def __getattr__(self, name):
        return getattr(self.inner, name)


@dataclass
class Entry:
    label: str
    version_id: str
    file: str
    title: str
    tables: bool


@dataclass
class Intent:
    documents: list[str] = field(default_factory=list)  # catalog labels
    mode: str = "text"
    needs: list[str] = field(default_factory=list)
    simple: bool = False
    question: str = ""
    repairs: list[str] = field(default_factory=list)
    raw: str = ""


@dataclass
class IntentResult:
    answer: str
    citations: list[Citation]
    route: str
    intent: dict
    calls: dict
    timings: dict
    record: dict
    abstained: bool = False
    warnings: list[str] = field(default_factory=list)


INTENT_SYSTEM = "You route questions over a document library. Reply with one JSON object and nothing else."
INTENT_RULES = """Return {"documents": [ids], "mode": "text" or "table", "needs": [...], "simple": true or false, "question": "..."}
- documents: ids of the documents the question is about; [] when none can be identified.
- mode: "table" ONLY when the answer is a lookup, count, sum or difference over rows and columns of a table or spreadsheet. A question about facts, counts or amounts stated in running text is "text".
- needs: up to 4 short phrases naming the specific facts, values, entities or periods the evidence must contain.
- simple: true when one fact is asked and one passage should hold it; false for several asks, comparisons or reasoning.
- question: the question rewritten so it stands alone (unchanged when it already does).
Examples:
Question: Who chairs the board and how many seats does it have? -> {"documents":["D2"],"mode":"text","needs":["board chair","number of seats"],"simple":false,"question":"Who chairs the board and how many seats does it have?"}
Question: What was the 2021 revenue in the sales workbook? -> {"documents":["D5"],"mode":"table","needs":["revenue","2021"],"simple":true,"question":"What was the 2021 revenue in the sales workbook?"}"""

_STOP = frozenset("the a an of in on at to for and or is are was were be by with from as that this which what who how many much "
                  "does do did it its their than then there any all".split())


def _tokens(text: str) -> list[str]:
    return re.findall(r"\d+(?:\.\d+)?|[a-z]+", re.sub(r"(?<=\d),(?=\d{3})", "", (text or "").lower().replace("’", "'")))


_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")


def _stem(token: str) -> str:
    """Light, symmetric normalisation (plurals, -ed/-ing/-es, month names to three letters); numbers are left exact."""
    if token[0].isdigit():
        return token
    if token in _MONTHS or token == "sept":
        return token[:3]
    for suffix in ("ing", "ed", "es", "s"):
        if len(token) > len(suffix) + 3 and token.endswith(suffix) and not token.endswith("ss"):
            token = token[: -len(suffix)]
            break
    return token[:-1] if len(token) > 4 and token.endswith("e") else token


def _content(need: str) -> set[str]:
    return {_stem(t) for t in _tokens(need) if t not in _STOP and (len(t) > 1 or t.isdigit())}


def repair_intent(raw: str, catalog: list[Entry], question: str) -> Intent:
    """Deterministic repair: never raises; unknown ids dropped; mode defaults to text; missing fields get defaults."""
    intent = Intent(question=question, raw=(raw or "")[:600])
    start, end = (raw or "").find("{"), (raw or "").rfind("}")
    try:
        data = json.loads(raw[start: end + 1]) if 0 <= start < end else None
    except (ValueError, TypeError):
        data = None
    if not isinstance(data, dict):
        intent.repairs.append("unparseable")
        return intent
    known = {e.label.upper(): e.label for e in catalog}
    docs = data.get("documents")
    docs = [docs] if isinstance(docs, str) else docs if isinstance(docs, list) else []
    for item in docs:
        key = re.sub(r"\s", "", str(item)).upper()
        label = known.get(f"D{key}" if key.isdigit() else key)
        if label is None:
            intent.repairs.append(f"unknown_document:{str(item)[:20]}")
        elif label not in intent.documents:
            intent.documents.append(label)
    intent.mode = "table" if str(data.get("mode", "")).strip().lower() == "table" else "text"
    needs = data.get("needs")
    needs = [needs] if isinstance(needs, str) else needs if isinstance(needs, list) else []
    intent.needs = [" ".join(str(n).split())[:120] for n in needs if isinstance(n, (str, int, float)) and str(n).strip()][:MAX_NEEDS]
    simple = data.get("simple")
    intent.simple = simple is True or str(simple).strip().lower() == "true"
    standalone = data.get("question")
    if isinstance(standalone, str) and standalone.strip():
        intent.question = " ".join(standalone.split())[:600]
    for key in ("documents", "mode", "needs", "simple"):
        if key not in data:
            intent.repairs.append(f"missing:{key}")
    return intent


def coverage(needs: list[str], chunks: list[Any]) -> dict[str, list[str]]:
    """need -> ids of the chunks that cover it ([] = uncovered). Covered: all content tokens in ONE chunk; a short need
    (at most 3 content tokens) is also covered when its tokens are spread over several chunks (those chunks are listed)."""
    sets = [(c.chunk_id, {_stem(t) for t in _tokens(c.text)}) for c in chunks]
    found: dict[str, list[str]] = {}
    for need in needs:
        want = _content(need)
        if not want:
            continue
        whole = [cid for cid, have in sets if want <= have]
        if not whole and len(want) <= 3 and set().union(*(h for _, h in sets), set()) >= want:
            contributing = {next(cid for cid, h in sets if t in h) for t in want}
            whole = [cid for cid, _ in sets if cid in contributing]  # in rank order
        found[need] = whole
    return found


def select_evidence(chunks: list[Any], covers: dict[str, list[str]], chosen: set[str], cap: int = EVIDENCE_CAP) -> tuple[list[Any], frozenset[str]]:
    """Covering chunks first, then rank order, capped; at least one chunk per chosen document that has any."""
    by_id = {c.chunk_id: c for c in chunks}
    first = list(dict.fromkeys(cid for ids in covers.values() for cid in ids[:2]))
    order = [by_id[i] for i in first] + [c for c in chunks if c.chunk_id not in first]
    docs = {c.evidence_version_id for c in chunks if c.evidence_version_id in chosen}
    cap = max(cap, len(docs) if len(chosen) > 1 else 0)
    picked = order[:cap]
    for doc in sorted(docs - {c.evidence_version_id for c in picked}):
        extra = next(c for c in order if c.evidence_version_id == doc)
        spare = next((i for i in range(len(picked) - 1, -1, -1) if picked[i].chunk_id not in first), len(picked) - 1)
        picked[spare] = extra
        first.append(extra.chunk_id)
    return picked, frozenset(first)


class IntentExecutor:
    def __init__(self, service: QueryService, budget: CallBudget | None = None):
        self._s = service
        if not isinstance(service._gateway, CountingGateway):
            service._gateway = CountingGateway(service._gateway, budget)
        elif budget is not None:
            service._gateway.budget = budget
        self._gw: CountingGateway = service._gateway
        self._titles: dict[str, str] = {}
        self._tables: dict[str, bool] = {}

    # -- catalog -------------------------------------------------------------------------------------------------
    def catalog(self, boundary) -> list[Entry]:
        s = self._s
        out = []
        for v in load_eligible_versions(s._engine):
            if boundary is not None and not boundary.contains(v.version_id):
                continue  # authorization by construction: documents outside the scope are never listed
            if v.version_id not in self._titles:
                with s._engine.connect() as conn:
                    first = conn.execute(sql("SELECT text FROM chunks WHERE evidence_version_id = :v ORDER BY ordinal LIMIT 1"),
                                         {"v": v.version_id}).scalar() or ""
                self._titles[v.version_id] = " ".join(re.sub(r"<!--.*?-->|[#*_|]", " ", first).split())[:80]
                record = load_structure(ContentAddressedStore(s._settings.evidence_store_path), v.version_id, SCHEMA_VERSION)
                self._tables[v.version_id] = bool(record and record.get("tables"))
            out.append(Entry(f"D{len(out) + 1}", v.version_id, Path(v.path).name, self._titles[v.version_id], self._tables[v.version_id]))
        return out

    # -- one intent call -----------------------------------------------------------------------------------------
    def intent(self, question: str, catalog: list[Entry], history: list[ConversationTurn] | None) -> Intent:
        lines = "\n".join(f"{e.label} | {e.file} | {e.title}{' | has tables' if e.tables else ''}" for e in catalog)
        past = f"Conversation so far:\n{format_history_block(history)}\n\n" if history else ""
        prompt = f"Documents:\n{lines}\n\n{INTENT_RULES}\n\n{past}Question: {question}\nJSON:"
        KIND.set("intent")
        raw = self._gw.generate(system=INTENT_SYSTEM, prompt=prompt, options={**sampling(self._s._settings, temperature=0.0), "num_predict": 256},
                                think=False, format="json")
        return repair_intent(raw or "", catalog, question)

    # -- entry ---------------------------------------------------------------------------------------------------
    def ask(self, question: str, scope: QueryScope | None = None, history: list[ConversationTurn] | None = None) -> IntentResult:
        s = self._s
        self._gw.reset()
        timings: dict[str, float] = {}
        started = time.perf_counter()
        record: dict[str, Any] = {}
        adaptive.THINK_OVERRIDE.set(None)

        def done(answer, route, intent=None, citations=(), abstained=False, warnings=()):
            timings["total"] = round(time.perf_counter() - started, 3)
            calls = {"total": sum(self._gw.by_kind.values()), "by_kind": dict(self._gw.by_kind)}
            return IntentResult(answer, list(citations), route, intent.__dict__ if intent else {}, calls, timings, record,
                                abstained, list(warnings))

        boundary = resolve_scope(s._engine, scope) if scope is not None else None
        catalog = [] if boundary is not None and boundary.empty else self.catalog(boundary)
        timings["catalog"] = round(time.perf_counter() - started, 3)
        if not catalog:
            return done(ABSTENTION_PHRASE, "intent_empty_scope", abstained=True)
        t = time.perf_counter()
        intent = self.intent(question, catalog, trim_history(history) or None)
        timings["intent"] = round(time.perf_counter() - t, 3)
        by_label = {e.label: e for e in catalog}
        entries = [by_label[d] for d in intent.documents if d in by_label] or list(catalog)
        chosen = [e.version_id for e in entries]
        record.update(chosen=[e.file for e in entries], whole_catalog=not intent.documents, catalog_size=len(catalog),
                      repairs=intent.repairs)
        if intent.mode == "table" and any(e.tables for e in entries):
            t = time.perf_counter()
            outcome = self._structured(intent.question, chosen, record)
            timings["structured"] = round(time.perf_counter() - t, 3)
            if outcome is not None:
                return done(outcome[0], outcome[1], intent, outcome[2], outcome[1] == "intent_limitation")
        elif intent.mode == "table":
            record["structured_failed"] = "no_tables_in_chosen_documents"
        return self._text(intent, entries, record, timings, done)

    # -- structured path -------------------------------------------------------------------------------------------
    def _structured(self, question: str, chosen: list[str], record: dict):
        s, st = self._s, self._s._settings
        KIND.set("planner")
        try:
            ranked = s._hybrid(question, None, chosen)
            recovery = bool(getattr(st, "spreadsheet_recovery_enabled", False))
            out = TableQuery(
                TableEngine(get_session_factory(s._engine), ContentAddressedStore(st.evidence_store_path),
                            max_pages=st.parse_max_pages, row_context=recovery),
                s._gateway, model=st.table_query_model, num_predict=st.table_query_num_predict,
                max_tables=st.table_query_max_tables, wide_superlatives=recovery,
                refuse_unmatched_filters=False, numeric_contract=False,  # only data-damage limitations are terminal
                seed=sampling(st, temperature=0.0).get("seed"),
            ).run(question, chosen, [r.chunk_id for r in ranked], chosen)
        except Exception as exc:  # noqa: BLE001 -- budget errors must still stop the run
            if isinstance(exc, BudgetExceeded):
                raise
            record["structured_failed"] = f"error:{type(exc).__name__}"
            return None
        record["table_query"] = out.record
        if out.status == "limitation":
            return out.answer, "intent_limitation", []
        if out.status == "answered":
            cited = [e for e in out.evidence if e.citation_label in out.answer]
            check = validate_citations(out.answer, out.evidence)
            if cited and not check.uncited and not check.unknown_citations:
                return out.answer, "intent_table", [Citation(citation_label=e.citation_label, chunk_id=e.chunk_id,
                                                             source_display_name=e.source_display_name) for e in cited]
            record["structured_failed"] = "citations"
            return None
        record["structured_failed"] = (out.record.get("refusal") or {}).get("code") or out.status
        return None

    # -- text path -------------------------------------------------------------------------------------------------
    def _resolve(self, ranked, allowed: set[str]) -> list[Any]:
        ids = list(dict.fromkeys(r.chunk_id for r in ranked))
        return [c for c in self._s._resolver.resolve_many(ids) if c.evidence_version_id in allowed]

    def _text(self, intent: Intent, entries: list[Entry], record: dict, timings: dict, done):
        s = self._s
        chosen = {e.version_id for e in entries}
        question = intent.question
        t = time.perf_counter()
        chunks = self._resolve(s._hybrid(question, None, list(chosen)), chosen)
        timings["retrieval"] = round(time.perf_counter() - t, 3)
        before = coverage(intent.needs, chunks)
        recovered: list[str] = []
        t = time.perf_counter()
        title = entries[0].title if len(entries) == 1 else ""
        for need in [n for n, ids in before.items() if not ids][:MAX_RECOVERIES]:
            extra = self._resolve(s._hybrid(f"{need} {title}".strip(), None, list(chosen), top_k=2), chosen)
            have = {c.chunk_id for c in chunks}
            fresh = [c for c in extra if c.chunk_id not in have]
            chunks += fresh
            recovered.append(need)
        timings["recovery"] = round(time.perf_counter() - t, 3)
        after = coverage(intent.needs, chunks)
        record["needs"] = {"before": {n: bool(v) for n, v in before.items()}, "after": {n: bool(v) for n, v in after.items()},
                           "recovered": recovered}
        if not chunks:
            return done(ABSTENTION_PHRASE, "intent_text", intent, abstained=True)
        picked, protected = select_evidence(chunks, after, chosen)
        system, prompt, included, dropped = s._fit_prompt(intent.question, None, picked, protected)
        missing = [n for n, ids in after.items() if not ids]
        if missing and intent.simple:
            line = "\n".join(f"Evidence for: {n} was not found in the retrieved passages" for n in missing[:2])
            head, _, tail = prompt.rpartition("Question: ")
            prompt = f"{head}{line}\n\nQuestion: {tail}"
        system += "\n\n" + ADAPTIVE_QUOTE_NOTE
        adaptive.THINK_OVERRIDE.set(not intent.simple)
        t = time.perf_counter()
        try:
            KIND.set("answer")
            answer = s._generate_answer(system, prompt, None)
            result = s._finalize_answer(question=question, answer=answer, resolved=included, mode=QueryMode.FAST,
                                        retry_system=system, retry_prompt=prompt, dropped_chunk_ids=dropped)
        finally:
            adaptive.THINK_OVERRIDE.set(None)
        timings["generation"] = round(time.perf_counter() - t, 3)
        record.update(evidence=[c.chunk_id for c in included], evidence_count=len(included), think=not intent.simple,
                      uncovered=missing)
        return done(result.answer, "intent_text", intent, result.citations, result.abstained, result.validation_warnings)
