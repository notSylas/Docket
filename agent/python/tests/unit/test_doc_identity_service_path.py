"""M-B1b: service-path safety tests for the default-off document-identity routing.

Everything here goes through the real `QueryService.ask` / `_ask_fast` with the REAL hybrid search (FTS5 +
LanceDB over a scratch SQLite database, deterministic fake embeddings) and the real document layer. Only the
generation model is a fake. No private library is read or written.

`build_library` is a plain function so that `evals/suites/experiments/mb1b_flagoff_compare.py` can run the same
scenario against another commit (flag-off compatibility)."""
from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.knowledge.documents import identity
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.scope import QueryScope
from docket.intelligence.query.service import QueryService
from docket.intelligence.query.trust import AbstentionReason

from _doc_identity_library import NAME, OLD_GARNET, ORION, SPEC, Spy, build_library  # noqa: F401

@pytest.fixture
def fx(migrated_sqlite_engine, tmp_path, monkeypatch):
    gw = FakeInferenceGateway(canned_response="The answer is in the text [x].")
    table = build_library(migrated_sqlite_engine, tmp_path, gw)
    spy = Spy(monkeypatch)
    sf = get_session_factory(migrated_sqlite_engine)

    def svc(flag="on", **kw):
        return QueryService(engine=migrated_sqlite_engine, table=table, gateway=gw, resolver=EvidenceResolver(sf),
                            top_k=8, settings=Settings(doc_identity_routing=flag, **kw))

    return SimpleNamespace(engine=migrated_sqlite_engine, gw=gw, spy=spy, svc=svc, sf=sf, table=table)


def prompt(gw) -> str:
    return gw.generate_calls[-1]["prompt"] if gw.generate_calls else ""


def trace(result) -> dict:
    return (result.doc_layer or {}).get("identity") or {}


def ask(svc, q, scope=None):
    return svc.ask(q, mode=QueryMode.FAST, scope=scope)


# 1 -- explicit in-scope named source -----------------------------------------------------------------

def test_explicit_named_source_wins_and_is_never_inferred(fx):
    for flag in ("off", "on"):
        fx.spy.calls.clear()
        fx.gw.generate_calls.clear()
        r = ask(fx.svc(flag), 'What is the governing law in "ORION_03_03_2019-EX-1-SUPPLY AGREEMENT(1).txt"?')
        assert fx.spy.scopes() == [["ev_o1"]], flag                 # exactly the quoted copy, one search, no extra leg
        assert r.scoped_to == ["ORION_03_03_2019-EX-1-SUPPLY AGREEMENT(1).txt"]
        assert "zqorionnear" not in prompt(fx.gw) and "zqquince" not in prompt(fx.gw)
        assert not trace(r)                                          # inference never consulted


def test_punctuated_exact_filename_scopes_only_with_the_flag_and_never_widens(fx):
    name = "ASHWORTH_05_01_2018-(D)-PROMOTION AGREEMENT AND NANTZ COMMUNICATIONS, INC..txt"
    q = f"Under the contract file {name} who are the parties?"
    fx.spy.calls.clear()
    r_on = ask(fx.svc("on"), q)
    assert fx.spy.scopes() == [["ev_p"]] and r_on.scoped_to == [name]
    fx.spy.calls.clear()
    ask(fx.svc("off"), q)                                              # flag off: the pre-existing (documented) behaviour
    assert all(s is None or s == ["ev_p"] for s in fx.spy.scopes())


# 2 -- named but revoked -------------------------------------------------------------------------------

def test_named_revoked_source_abstains_and_never_answers_from_its_identical_twin(fx):
    q = 'What does "QUINCE_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt" say about termination?'
    r = ask(fx.svc("on"), q)
    assert r.abstained and r.abstention_reason == AbstentionReason.SOURCE_UNAVAILABLE.value
    assert r.citations == [] and fx.gw.generate_calls == []           # the model was never called
    assert "zqquince" not in r.answer
    assert fx.spy.calls == []                                         # M-B2: refused before any retrieval


def test_flag_off_named_revoked_source_is_refused_too(fx):
    """INTENTIONAL BEHAVIOUR CHANGE (M-B2). Before, with the flag off the baseline searched everything and answered
    from other files (incl. the revoked file's identical twin). A question that explicitly names an unavailable file
    is now refused with SOURCE_UNAVAILABLE for every flag value."""
    r = ask(fx.svc("off"), 'What does "QUINCE_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt" say about termination?')
    assert r.abstained and r.abstention_reason == "SOURCE_UNAVAILABLE"
    assert fx.spy.calls == [] and fx.gw.generate_calls == []


# 3 -- superseded versions -----------------------------------------------------------------------------

def test_named_superseded_only_version_abstains(fx):
    r = ask(fx.svc("on"), 'Summarise "ROWAN_01_01_2011-EX-10-DISTRIBUTION AGREEMENT.txt".')
    assert r.abstained and r.abstention_reason == "SOURCE_UNAVAILABLE" and fx.gw.generate_calls == []


def test_superseded_predecessor_never_enters_candidates_or_context(fx):
    """A re-ingested file: the old (SUPERSEDED) version stays in both indexes but must never be served."""
    q = 'What does "GARNET_01_02_2013-EX-11-LICENSE AGREEMENT.txt" say about governing law?'
    for flag in ("off", "on"):
        fx.gw.generate_calls.clear()
        ask(fx.svc(flag), q)
        assert "zqgarnetold" not in prompt(fx.gw) and "zqgarnetnew" in prompt(fx.gw), flag
    r = ask(fx.svc("on"), "Which license agreement dated January 2, 2013 with Garnet Media Ltd. has a governing law clause?")
    assert "zqgarnetold" not in prompt(fx.gw)
    assert not ({"ev_gold", "ev_sup", "ev_rev"} & set(trace(r).get("version_ids", [])))


# 4 -- named source outside the authorized scope -------------------------------------------------------

def test_named_source_outside_scope_is_refused_not_widened(fx):
    scope = QueryScope.for_folder("/lib/sub")                          # holds only the Hazelnut documents
    q = 'What is the governing law in "ORION_03_03_2019-EX-1-SUPPLY AGREEMENT.txt"?'
    for flag in ("off", "on"):
        fx.spy.calls.clear()
        fx.gw.generate_calls.clear()
        r = ask(fx.svc(flag), q, scope=scope)
        assert r.abstained and "outside the selected folder" in r.answer, flag
        assert fx.spy.calls == [] and fx.gw.generate_calls == []


def test_inference_never_leaves_the_authorized_scope(fx):
    scope = QueryScope.for_folder("/lib/sub")
    r = ask(fx.svc("on"), "Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., what is the governing law?",
            scope=scope)
    inside = {"ev_h1", "ev_h2"}
    for s in fx.spy.scopes():
        assert s is not None and set(s) <= inside                     # the Orion documents exist but are outside
    assert "zqorion" not in prompt(fx.gw)
    assert trace(r)["mode"] == "none" and trace(r)["version_ids"] == []


# 5 -- ambiguous title or date; date-only identification ------------------------------------------------

def test_ambiguous_title_is_inactive_and_changes_nothing(fx):
    q = "What does the Services Agreement say about termination?"
    r_on = ask(fx.svc("on"), q)
    on_prompt = prompt(fx.gw)
    fx.gw.generate_calls.clear()
    r_off = ask(fx.svc("off"), q)
    assert trace(r_on)["mode"] == "none" and trace(r_on)["version_ids"] == []
    assert on_prompt == prompt(fx.gw)                                  # identical context to the baseline
    assert r_on.answer == r_off.answer


def test_date_only_question_identifies_the_document_softly(fx):
    r = ask(fx.svc("on"), "What notice is needed to terminate the agreement dated July 2, 2016?")
    t = trace(r)
    assert t["mode"] == "inferred" and t["version_ids"] == ["ev_s2"] and t["signals"] == ["date"]
    assert fx.spy.scopes()[0] is None                                  # the global leg always runs first, unscoped
    assert ["ev_s2"] in fx.spy.scopes()                                # then one scoped leg inside the routed document only
    assert "zqstwo" in prompt(fx.gw)


# 6 -- byte-identical documents --------------------------------------------------------------------------

def test_byte_identical_copies_stay_distinct_and_unnamed_routing_is_deterministic(fx):
    q = "Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., how long is the notice period?"
    seen = set()
    for _ in range(3):                                                 # repeated runs, fresh service each time
        fx.spy.calls.clear()
        r = ask(fx.svc("on"), q)
        seen.add(tuple(trace(r).get("version_ids", [])))
    assert len(seen) == 1
    (vids,) = seen
    assert "ev_o1" not in vids and "ev_o" in vids                     # canonical = the copy without a "(1)" suffix
    assert trace(r)["n_shadow"] == 1 and trace(r)["shadow_version_ids"] == {"ev_o": ["ev_o1"]} and "D1" in trace(r)["rules"]
    assert {c.evidence_version_id for c in EvidenceResolver(fx.sf).resolve_many(["ev_o_0", "ev_o1_0"])} == {"ev_o", "ev_o1"}


def test_naming_the_copy_selects_the_copy_even_though_a_canonical_exists(fx):
    r = ask(fx.svc("on"), 'Quote the notice clause of "ORION_03_03_2019-EX-1-SUPPLY AGREEMENT(1).txt".')
    assert fx.spy.scopes() == [["ev_o1"]] and r.scoped_to and r.scoped_to[0].endswith("(1).txt")


# 7 -- near-duplicate documents ------------------------------------------------------------------------

def test_near_duplicates_are_never_collapsed(fx):
    r = ask(fx.svc("on"), "Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., what is the governing law?")
    t = trace(r)
    routed = set(t.get("version_ids", []))
    assert routed == {"ev_o", "ev_ov2"}                               # both distinct documents kept; the identical copy only as shadow
    assert "ev_o1" not in routed and t["shadow_version_ids"] == {"ev_o": ["ev_o1"]}


# 8 -- missing / stale metadata ----------------------------------------------------------------------------

def test_missing_document_metadata_falls_back_without_broadening(fx):
    with fx.engine.begin() as c:
        c.execute(text("DELETE FROM documents WHERE evidence_version_id='ev_o'"))
    q = "Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., what is the governing law?"
    scope = QueryScope.for_folder("/lib/sub")
    r = ask(fx.svc("on"), q)
    assert trace(r).get("reason") == "stale_index" and fx.spy.scopes() == [None]
    fx.spy.calls.clear()
    ask(fx.svc("on"), q, scope=scope)                                  # a scope that does not contain the stale document
    assert all(s is not None and set(s) <= {"ev_h1", "ev_h2"} for s in fx.spy.scopes())


# 9 -- interrupted / cancelled query, error semantics, background work ---------------------------------

def test_cancellation_during_routing_propagates_and_leaves_no_state(fx, monkeypatch):
    """The daemon cancels by terminating the worker process; inside the process a BaseException raised while
    routing must propagate (no late successful answer) and must not poison the cached index."""
    svc = fx.svc("on")
    q = "Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., what is the governing law?"
    real_decide = identity.IdentityIndex.decide

    def boom(self, *a, **k):
        raise KeyboardInterrupt("cancelled")

    monkeypatch.setattr(identity.IdentityIndex, "decide", boom)
    with pytest.raises(KeyboardInterrupt):
        ask(svc, q)
    assert fx.gw.generate_calls == []                                  # no model call after the interruption
    monkeypatch.setattr(identity.IdentityIndex, "decide", real_decide)
    r = ask(svc, q)                                                    # the same service recovers on the next question
    assert trace(r)["mode"] == "inferred" and fx.gw.generate_calls


def test_routing_starts_no_threads_or_tasks(fx, monkeypatch):
    started: list = []
    real_start = threading.Thread.start
    monkeypatch.setattr(threading.Thread, "start", lambda self: (started.append(self.name), real_start(self))[1])
    before = {t.ident for t in threading.enumerate()}
    ask(fx.svc("on"), "Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., what is the governing law?")
    assert started == [] and {t.ident for t in threading.enumerate()} <= before


# 10 -- worker unavailability (database busy) and recovery ---------------------------------------------

def test_transient_database_failure_falls_back_then_recovers(fx, monkeypatch):
    svc = fx.svc("on")
    q = "Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., what is the governing law?"
    from sqlalchemy.exc import OperationalError

    real_init = identity.IdentityIndex.__init__
    state = {"fail": True}

    def flaky(self, *a, **k):
        if state["fail"]:
            raise OperationalError("select", {}, Exception("database is locked"))
        return real_init(self, *a, **k)

    monkeypatch.setattr(identity.IdentityIndex, "__init__", flaky)
    r1 = ask(svc, q)
    assert trace(r1).get("reason") == "error" and fx.gw.generate_calls   # the baseline still answered (model was called)
    assert svc._get_doc_layer()._identity_index is None                # a half-built index is never cached
    state["fail"] = False
    r2 = ask(svc, q)
    assert trace(r2)["reason"] == "routed" and svc._get_doc_layer()._identity_index is not None


# 11 -- flag off versus on ---------------------------------------------------------------------------------

def test_flag_off_never_touches_the_resolver_and_matches_the_baseline_calls(fx, monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("identity code ran with the flag off")

    for name in ("IdentityIndex", "named_unavailable", "dedupe_preferring", "rrf_fuse"):
        monkeypatch.setattr(identity, name, forbidden)
    for q in ("Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., what is the governing law?",
              "What does the Services Agreement say about termination?"):
        fx.spy.calls.clear()
        r = ask(fx.svc("off"), q)
        assert len(fx.spy.calls) == 1 and r.doc_layer is None


def test_flag_on_changes_only_the_additive_leg(fx):
    q = "Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., what is the governing law?"
    fx.spy.calls.clear()
    ask(fx.svc("off"), q)
    off_first = {k: v for k, v in fx.spy.calls[0].items() if k != "engine"}
    fx.spy.calls.clear()
    ask(fx.svc("on"), q)
    on_first = {k: v for k, v in fx.spy.calls[0].items() if k != "engine"}
    assert {k: v for k, v in on_first.items() if k not in ("gateway", "table")} == \
           {k: v for k, v in off_first.items() if k not in ("gateway", "table")}


# 12 -- grants and provenance ---------------------------------------------------------------------------

def test_citation_grants_are_derived_from_the_scope_not_from_routing(fx):
    q = "Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., what is the governing law?"
    gw = FakeInferenceGateway(canned_response="Ohio [1].")
    svc = QueryService(engine=fx.engine, table=fx.table, gateway=gw, resolver=EvidenceResolver(fx.sf), top_k=8,
                       settings=Settings(doc_identity_routing="on"))
    r = ask(svc, q)
    allowed = {"ev_o", "ev_o1", "ev_ov2", "ev_s1", "ev_s2", "ev_s3", "ev_h1", "ev_h2", "ev_p", "ev_twin", "ev_gnew"}
    for g in r.evidence_grants:
        assert g.evidence_version_id in allowed                       # eligible versions only
    for c in r.citations:
        assert not c.chunk_id.startswith(("ev_rev", "ev_sup", "ev_gold"))


# 13 -- partially named unavailable source (M-B1b limitation, fixed in M-B2) -----------------------------------------------------

# Fixed in M-B2 (was a strict xfail): refused for both flag values; full matrix in test_source_completeness.py.
def test_partially_named_unavailable_source_should_not_be_silently_dropped(fx):
    r = ask(fx.svc("on"), 'Compare "QUINCE_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt" with '
                          '"VETCH_07_02_2016-EX-7-SERVICES AGREEMENT.txt".')
    assert r.abstained and r.abstention_reason == AbstentionReason.SOURCE_UNAVAILABLE.value
