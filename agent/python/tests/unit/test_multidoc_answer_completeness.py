"""Answer-level completeness check for explicit multi-document comparisons (`query.completeness`).

Real `QueryService` over a scratch SQLite + FTS5 + LanceDB library; generation is a scripted fake (no Ollama).
Answers use `<<name>>` placeholders that are replaced by the citation label of that document found in the prompt."""
from __future__ import annotations

from tests.unit._plain import plain

import random
import re
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.core.db.models import SourceStatus, VersionStatus
from docket.knowledge.index.base import ChunkRecord
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import EvidenceResolver, ResolvedEvidence
from docket.interfaces.worker import FEATURES  # noqa: F401  (worker imports must keep working)
from docket.intelligence.query import completeness as comp, table_rows
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.scope import QueryScope
from docket.intelligence.query.service import QueryService
from docket.knowledge.sources.documents import document_id_for
from docket.operations.status import ask_metadata

from test_hybrid_retrieval import _insert_metadata

LABEL = re.compile(r"^\[([^\]\n#]+) #[^\]\n]+\]$", re.M)


class Scripted(FakeInferenceGateway):
    def __init__(self, *answers):
        super().__init__()
        self.answers = list(answers)

    def generate(self, *, system, prompt, **opts):
        super().generate(system=system, prompt=prompt, **opts)
        labels = {m.group(1): m.group(0) for m in LABEL.finditer(prompt)}
        raw = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return re.sub(r"<<([^>]+)>>", lambda m: labels.get(m.group(1), "[nolabel #x]"), raw)


@pytest.fixture
def lib(migrated_sqlite_engine, tmp_path):
    engine = migrated_sqlite_engine
    sf = get_session_factory(engine)
    writer = LanceIndexWriter(tmp_path / "lancedb")
    holder = SimpleNamespace(table=None, n=0)
    emb = FakeInferenceGateway()

    def add(name, body):
        holder.n += 1
        vid, sid = f"ev_{holder.n}", f"src_{holder.n}"
        recs = [ChunkRecord(chunk_id=f"{vid}_0", source_id=sid, evidence_version_id=vid, evidence_unit_id=f"eu_{vid}",
                            chunk_recipe_id="rcp_1", ordinal=0, heading=None, text=body, content_hash=f"h_{vid}")]
        _insert_metadata(engine, recs, status=SourceStatus.ACTIVE, version_status=VersionStatus.READY)
        with engine.begin() as c:
            c.execute(text("UPDATE sources SET path='/lib' WHERE id=:s"), {"s": sid})
            c.execute(text("UPDATE evidence_versions SET file_path=:p WHERE id=:i"), {"p": f"/lib/{name}", "i": vid})
        FtsIndexWriter(engine).upsert(recs, embeddings=None)
        writer.upsert(recs, embeddings=[emb.embed(body)])
        holder.table = writer._open_table()
        return document_id_for(sid, f"/lib/{name}")

    def ask(gw, ids, question, mode=QueryMode.FAST, scope=True, agent=None):
        svc = QueryService(engine=engine, table=holder.table, gateway=gw, resolver=EvidenceResolver(sf), top_k=8,
                           settings=Settings(), agent=agent)
        sc = QueryScope.for_documents(ids) if scope else None
        return svc.ask(question, mode=mode, scope=sc)

    return SimpleNamespace(add=add, ask=ask)


LEASE_A = "Lease A. The monthly rent is USD 3,275. The security deposit is one month of rent. The tenant must give 60 days notice of termination."
LEASE_B = "Lease B. The monthly rent is USD 4,100. The security deposit is two months of rent. The tenant must give 30 days notice of termination."
QRENT = "Which agreement has the higher monthly rent, and what is the notice period in each?"
FULL = ("<<lease-b.txt>> Lease B has the higher rent, USD 4,100. <<lease-a.txt>> Lease A rent is USD 3,275. "
        "<<lease-a.txt>> Notice is 60 days in A. <<lease-b.txt>> Notice is 30 days in B.")
MISSING_A_RENT = ("Lease B has the higher monthly rent of USD 4,100 <<lease-b.txt>>. Lease A needs 60 days notice <<lease-a.txt>>, "
                  "Lease B needs 30 days notice <<lease-b.txt>>.")


def two_leases(lib):
    return lib.add("lease-a.txt", LEASE_A), lib.add("lease-b.txt", LEASE_B)


def names(r):
    return {d["name"]: d["status"] for d in r.completeness["documents"]}


# ---- repair flow -------------------------------------------------------------------------------------------------

def test_complete_answer_is_verified_without_repair(lib):
    gw = Scripted(FULL)
    r = lib.ask(gw, list(two_leases(lib)), QRENT)
    assert names(r) == {"lease-a.txt": "complete", "lease-b.txt": "complete"}
    assert r.completeness["status"] == "verified" and len(gw.generate_calls) == 1


def test_citing_both_but_omitting_a_figure_triggers_one_repair_then_verified(lib):
    gw = Scripted(MISSING_A_RENT, FULL)
    r = lib.ask(gw, list(two_leases(lib)), QRENT)
    assert len(gw.generate_calls) == 2
    assert r.completeness["status"] == "verified" and "3,275" in r.answer
    repair = gw.generate_calls[1]["prompt"]
    assert 'Document "lease-a.txt"' in repair and "The monthly rent is USD 3,275." in repair
    assert 'Document "lease-b.txt"' not in repair
    assert {c.source_display_name for c in r.citations} == {"lease-a.txt", "lease-b.txt"}


def test_still_incomplete_keeps_answer_flags_and_makes_no_third_call(lib):
    gw = Scripted(MISSING_A_RENT, MISSING_A_RENT)
    r = lib.ask(gw, list(two_leases(lib)), QRENT)
    assert len(gw.generate_calls) == 2
    assert r.completeness["status"] == "incomplete" and names(r)["lease-a.txt"] == "incomplete"
    assert names(r)["lease-b.txt"] == "complete"
    assert "3,275" not in plain(r.answer) and not r.abstained and r.citations


def test_repair_with_invalid_citations_is_discarded(lib):
    gw = Scripted(MISSING_A_RENT, "Lease A rent is USD 3,275 [bogus #nope].")
    r = lib.ask(gw, list(two_leases(lib)), QRENT)
    assert len(gw.generate_calls) == 2
    assert r.completeness["status"] == "incomplete" and r.answer.startswith("Lease B has the higher")
    assert not r.validation_warnings


def test_repair_failure_keeps_answer(lib):
    class Boom(Scripted):
        def generate(self, **kw):
            if self.generate_calls:
                raise RuntimeError("model down")
            return super().generate(**kw)

    r = lib.ask(Boom(MISSING_A_RENT), list(two_leases(lib)), QRENT)
    assert r.completeness["status"] == "incomplete" and not r.abstained and "4,100" in r.answer


def test_repair_prompt_stays_inside_selected_documents(lib):
    a, b = two_leases(lib)
    lib.add("lease-c.txt", "Lease C. The monthly rent is USD 9,999. The tenant must give 10 days notice zqcee.")
    gw = Scripted(MISSING_A_RENT, FULL)
    lib.ask(gw, [a, b], QRENT)
    for call in gw.generate_calls:
        assert "9,999" not in call["prompt"] and "zqcee" not in call["prompt"] and "lease-c" not in call["prompt"]
    assert gw.generate_calls[1]["prompt"].startswith(gw.generate_calls[0]["prompt"])


def test_agent_path_goes_through_the_check(lib):
    from langchain_core.messages import AIMessage

    a, b = two_leases(lib)

    class Agent:
        def invoke(self, state, config=None):
            return {"messages": [AIMessage(content="x")], "iterations": 1, "tool_calls_made": 0, "blocked_calls": []}

    gw = Scripted(MISSING_A_RENT, FULL)
    r = lib.ask(gw, [a, b], QRENT, mode=QueryMode.AGENT, agent=Agent())
    assert r.completeness is not None and r.completeness["status"] == "verified"
    assert len(gw.generate_calls) >= 2 and "3,275" in r.answer


# ---- damaged named rows must terminate answer repair ------------------------------------------------------------

@pytest.mark.parametrize("mode", [QueryMode.FAST, QueryMode.AGENT])
@pytest.mark.parametrize("scope", [True, False], ids=["selected-documents", "named-files"])
def test_damaged_row_refusal_is_terminal(lib, mode, scope):
    from langchain_core.messages import AIMessage

    heading = "| Part | Stock |\n|---|---|\n"
    ordinary = "\n".join(f"| SL-10{i:02d} | {i + 3} |" for i in range(10, 22))
    a = lib.add("stock-a.pdf", heading + ordinary + "\n| Brenmoor | 22 9 |")
    b = lib.add("stock-b.pdf", heading + ordinary + "\n| Aldwick | 17 |")
    question = "Compare the stock for Brenmoor in stock-a.pdf and Aldwick in stock-b.pdf."
    # This citation-valid answer satisfies completeness using the damaged value.
    unsafe = "Brenmoor stock is 22 9 <<stock-a.pdf>>. Aldwick stock is 17 <<stock-b.pdf>>."
    gw = Scripted(unsafe)
    # Establish the precise conflict: the safe limitation is incomplete to the
    # generic checker, and its proposed replacement would pass that checker.
    evidence = [
        ResolvedEvidence(chunk_id=f"ev_{i}_0", evidence_version_id=f"ev_{i}",
                         source_display_name=name, heading=None, text=body,
                         citation_label=f"[{name} #ev_{i}_0]")
        for i, name, body in [
            (1, "stock-a.pdf", heading + ordinary + "\n| Brenmoor | 22 9 |"),
            (2, "stock-b.pdf", heading + ordinary + "\n| Aldwick | 17 |"),
        ]
    ]
    named = table_rows.named_rows(question, evidence)
    assert named.damaged and named.rows
    groups = [(ev.evidence_version_id,) for ev in evidence]
    assert comp.check_completeness(question, table_rows.unreadable_answer(named), evidence, groups).incomplete
    replacement = unsafe.replace("<<stock-a.pdf>>", evidence[0].citation_label).replace(
        "<<stock-b.pdf>>", evidence[1].citation_label,
    )
    assert comp.check_completeness(question, replacement, evidence, groups).status == "verified"

    class Agent:
        def invoke(self, state, config=None):
            return {"messages": [AIMessage(content="x")], "iterations": 1, "tool_calls_made": 0, "blocked_calls": []}

    r = lib.ask(gw, [a, b], question, mode=mode, scope=scope, agent=Agent())
    assert "was not read cleanly" in r.answer
    assert "22 9" not in r.answer
    assert "17" in r.answer  # the readable comparison row is still quoted
    assert {c.source_display_name for c in r.citations} == {"stock-a.pdf", "stock-b.pdf"}
    assert not r.abstained and not r.validation_warnings
    assert r.completeness is None
    # Agent coverage may generate once; neither finalization path may repair the refusal.
    assert len(gw.generate_calls) == (1 if mode == QueryMode.AGENT else 0)


@pytest.mark.parametrize("mode", [QueryMode.FAST, QueryMode.AGENT])
def test_readable_table_comparison_still_works(lib, mode):
    from langchain_core.messages import AIMessage

    heading = "| Plant | Stock |\n|---|---|\n"
    a = lib.add("stock-a.pdf", heading + "| Brenmoor | 22 |")
    b = lib.add("stock-b.pdf", heading + "| Aldwick | 17 |")
    full = "Brenmoor stock is 22 <<stock-a.pdf>>. Aldwick stock is 17 <<stock-b.pdf>>."
    gw = Scripted(full)

    class Agent:
        def invoke(self, state, config=None):
            return {"messages": [AIMessage(content="x")], "iterations": 1, "tool_calls_made": 0, "blocked_calls": []}

    r = lib.ask(gw, [a, b], "Compare stock for Brenmoor and Aldwick.", mode=mode, agent=Agent())
    assert "22" in r.answer and "17" in r.answer and "not read cleanly" not in r.answer
    assert not r.abstained and not r.validation_warnings
    assert r.completeness["status"] == "verified" and len(gw.generate_calls) == 1


# ---- non-applicable paths are untouched --------------------------------------------------------------------------

def test_single_document_and_unscoped_are_unaffected(lib):
    a, b = two_leases(lib)
    ans = "Lease B has the higher monthly rent of USD 4,100 <<lease-b.txt>>."
    g1 = Scripted(ans)
    r1 = lib.ask(g1, [b], QRENT)
    g2 = Scripted(ans)
    r2 = lib.ask(g2, [], QRENT, scope=False)
    for r, g in ((r1, g1), (r2, g2)):
        assert r.completeness is None and len(g.generate_calls) == 1
        assert "completeness" not in ask_metadata(r)
        assert "completeness" in r.model_dump() and r.model_dump()["completeness"] is None
    assert r1.answer.startswith("Lease B has the higher monthly rent of USD 4,100 [lease-b.txt #") and len(r1.citations) == 1
    assert r1.model_dump()["completeness"] is None


def test_named_files_in_question_apply_without_scope(lib):
    two_leases(lib)
    gw = Scripted(MISSING_A_RENT, FULL)
    r = lib.ask(gw, [], f'Compare "lease-a.txt" and "lease-b.txt": {QRENT}', scope=False)
    assert r.completeness is not None and r.completeness["status"] == "verified" and len(gw.generate_calls) == 2


# ---- metadata ----------------------------------------------------------------------------------------------------

def test_metadata_contract_display_names_only(lib):
    r = lib.ask(Scripted(MISSING_A_RENT, MISSING_A_RENT), list(two_leases(lib)), QRENT)
    meta = ask_metadata(r)["completeness"]
    assert meta == {"status": "incomplete", "documents": [{"name": "lease-a.txt", "status": "incomplete"},
                                                          {"name": "lease-b.txt", "status": "complete"}]}
    blob = repr(meta)
    assert "3,275" not in blob and "/lib" not in blob and "ev_" not in blob and "doc_" not in blob


# ---- pure logic: different domains, formats, three docs, unverified ------------------------------------------------

def mk(name, body, label=None):
    return SimpleNamespace(evidence_version_id=f"v_{name}", text=body, source_display_name=name,
                           citation_label=label or f"[{name} #c_{name}]")


def run(question, answer, docs):
    ev = [mk(n, b) for n, b in docs]
    groups = [(e.evidence_version_id,) for e in ev]
    return comp.check_completeness(question, answer, ev, groups)


def st(rep):
    return {d.name: d.status for d in rep.documents}


def test_warranty_periods_and_prices_other_documents():
    docs = [("phone.pdf", "The warranty period is 24 months. The price is $1,299.50. Shipping is free."),
            ("laptop.pdf", "The warranty period is 36 months. The price is $2,150. Shipping costs $45.")]
    q = "Compare the warranty period and the price of the two products."
    ok = "Phone: 24 months warranty [phone.pdf #c_phone.pdf], price $1299.50. Laptop: 36 months, 2,150 dollars [laptop.pdf #c_laptop.pdf]."
    assert comp.check_completeness and run(q, ok, docs).status == "verified"
    bad = "Phone has 24 months warranty and costs $1,299.50 [phone.pdf #c_phone.pdf]. Laptop has 36 months warranty [laptop.pdf #c_laptop.pdf]."
    rep = run(q, bad, docs)
    assert rep.status == "incomplete" and st(rep) == {"phone.pdf": "complete", "laptop.pdf": "incomplete"}
    assert rep.documents[1].missing == ["The price is $2,150."]


def test_dates_percentages_headcounts_and_word_numbers():
    docs = [("q1.txt", "The audit finished on 14 March 2024. Headcount is 120 employees. Churn was 4.5%."),
            ("q2.txt", "The audit finished on 2 June 2024. Headcount is five hundred employees. Churn was 7%.")]
    q = "When did each audit finish, what was the headcount and the churn?"
    full = ("q1: 14 March 2024, 120 staff, 4.5 percent [q1.txt #c_q1.txt]. "
            "q2: June 2, 2024, 500 staff, 7 percent [q2.txt #c_q2.txt].")
    assert run(q, full, docs).status == "verified"
    no_head = ("q1: 14 March 2024, 120 staff, 4.5 percent [q1.txt #c_q1.txt]. q2: 2 June 2024, 7% churn [q2.txt #c_q2.txt].")
    rep = run(q, no_head, docs)
    assert rep.status == "incomplete" and any("five hundred" in s for s in rep.documents[1].missing)


def test_number_format_equivalences():
    docs = [("a.txt", "The fee is USD 3,275. The term is sixty days."), ("b.txt", "The fee is USD 4,100. The term is 30 days.")]
    q = "What is the fee and the term in each?"
    for a_fee, a_term in (("3275", "60 days"), ("USD 3,275", "sixty days"), ("$3,275.00", "60-day")):
        ans = f"A: fee {a_fee}, term {a_term} [a.txt #c_a.txt]. B: fee 4100, term thirty days [b.txt #c_b.txt]."
        assert run(q, ans, docs).status == "verified", (a_fee, a_term)
    assert run("What is the fee?", "A fee 3.275 million [a.txt #c_a.txt]; B 4,100 [b.txt #c_b.txt]", docs).status == "incomplete"


def test_scaled_numbers():
    docs = [("a.txt", "Revenue was $3.2 million."), ("b.txt", "Revenue was $5 million.")]
    ans = "A revenue 3,200,000 [a.txt #c_a.txt]; B revenue $5M [b.txt #c_b.txt]."
    assert run("What was the revenue of each?", ans, docs).status == "verified"


def test_irrelevant_extra_figures_do_not_trigger():
    docs = [("a.txt", LEASE_A), ("b.txt", LEASE_B)]
    ans = "A rent 3,275 notice 60 days [a.txt #c_a.txt]; B rent 4,100 notice 30 days [b.txt #c_b.txt]."
    rep = run(QRENT, ans, docs)
    assert rep.status == "verified"          # deposits (one / two months) are not asked for and not required


def test_prose_facts_without_numbers():
    docs = [("a.txt", "Termination requires written notice delivered by registered post. The tenant keeps the garden."),
            ("b.txt", "Termination requires notice delivered by courier. Pets are allowed.")]
    q = "How must termination notice be delivered in each?"
    assert run(q, "A: by registered post [a.txt #c_a.txt]. B: by courier [b.txt #c_b.txt].", docs).status == "verified"
    rep = run(q, "A: by registered post [a.txt #c_a.txt]. B: in writing [b.txt #c_b.txt].", docs)
    assert rep.status == "incomplete" and st(rep) == {"a.txt": "complete", "b.txt": "incomplete"}


def test_no_relevant_sentence_is_unverified_not_incomplete():
    docs = [("a.txt", "The monthly rent is USD 3,275."), ("b.txt", "The garden is large and the building has a lift.")]
    rep = run("What is the monthly rent?", "A rent is 3,275 [a.txt #c_a.txt]. B says nothing [b.txt #c_b.txt].", docs)
    assert st(rep) == {"a.txt": "complete", "b.txt": "unverified"} and rep.status == "unverified"


def test_three_documents_and_reordering():
    docs = [("x.txt", "Capacity is 40 seats."), ("y.txt", "Capacity is 55 seats."), ("z.txt", "Capacity is 70 seats.")]
    q = "What is the capacity of each venue?"
    ans = "x: 40 [x.txt #c_x.txt], y: 55 [y.txt #c_y.txt], z: seventy [z.txt #c_z.txt]"
    assert run(q, ans, docs).status == "verified"
    assert run(q, ans, list(reversed(docs))).status == "verified"
    rep = run(q, "x: 40 [x.txt #c_x.txt], z: 70 [z.txt #c_z.txt]", docs)
    assert rep.status == "incomplete" and st(rep) == {"x.txt": "complete", "y.txt": "incomplete", "z.txt": "complete"}
    rep2 = run(q, "x: 40 [x.txt #c_x.txt], z: 70 [z.txt #c_z.txt]", list(reversed(docs)))
    assert st(rep2) == st(rep)


def test_shared_number_needs_attribution_to_its_document():
    docs = [("a.txt", "The notice period is 30 days."), ("b.txt", "The notice period is 30 days.")]
    q = "What is the notice period in each?"
    both = "A needs 30 days [a.txt #c_a.txt]. B needs 30 days [b.txt #c_b.txt]."
    assert run(q, both, docs).status == "verified"
    only_b = "B needs 30 days [b.txt #c_b.txt]. A is also mentioned [a.txt #c_a.txt]."
    assert st(run(q, only_b, docs)) == {"a.txt": "incomplete", "b.txt": "complete"}


def test_citation_alone_is_not_proof_and_fewer_than_two_groups_is_not_applicable():
    docs = [("a.txt", "The fee is 10."), ("b.txt", "The fee is 20.")]
    assert run("What is the fee?", "See [a.txt #c_a.txt] and [b.txt #c_b.txt].", docs).status == "incomplete"
    ev = [mk("a.txt", "The fee is 10.")]
    assert comp.check_completeness("What is the fee?", "x", ev, [(ev[0].evidence_version_id,)]) is None


def test_property_logic_is_not_example_specific():
    rng = random.Random(7)
    nouns = ["voltage", "capacity", "latency", "payload", "warranty", "tariff", "quota", "depth"]
    fillers = ["The unit was inspected on site.", "Colour options include red.", "Packaging is recyclable material."]
    for trial in range(60):
        term = rng.choice(nouns)
        vals = rng.sample(range(11, 9999), 3)
        fmt = rng.choice(["{:,}", "{}", "USD {:,}"])
        docs = [(f"doc{i}.txt", " ".join(rng.sample(fillers, 2) + [f"The {term} is {fmt.format(v)} units."]))
                for i, v in enumerate(vals)]
        q = f"What is the {term} of each document?"
        cites = [f"[doc{i}.txt #c_doc{i}.txt]" for i in range(3)]
        drop = rng.choice([None, 0, 1, 2])
        parts = [f"doc{i} {term} {vals[i]} {cites[i]}" for i in range(3) if i != drop]
        rep = run(q, ". ".join(parts) + ".", docs)
        if drop is None:
            assert rep.status == "verified", (trial, docs)
        else:
            assert rep.status == "incomplete" and st(rep)[f"doc{drop}.txt"] == "incomplete"
            assert sum(s == "incomplete" for s in st(rep).values()) == 1
