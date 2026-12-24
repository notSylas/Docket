"""M-B1: document identity resolution and default-off soft routing (synthetic fixtures only).

Covers: exact filename with `(1)`, punctuated filenames, byte-identical and near-duplicate documents,
ambiguous titles, same-company siblings, explicit scope overriding inference, named-but-revoked and
superseded sources, stale/missing metadata, scope isolation, fallback on failure, flag off, citation
identity after fusion, and "no unauthorized document in the final context"."""
from __future__ import annotations

import json
import random
import re
from pathlib import Path

import pytest
from sqlalchemy import text

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.core.db.models import SourceStatus, VersionStatus
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.hybrid import RankedChunk
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.knowledge.documents import builder, identity
from docket.knowledge.documents.layer import DocumentLayer
from docket.intelligence.query.scope import ResolvedScope, ScopeKind
from docket.intelligence.query.signals import EligibleFile, extract_signals, load_eligible_files
from test_document_layer import _name, _rec
from test_hybrid_retrieval import _insert_metadata

ALDER = ("SUPPLY AGREEMENT\nThis Supply Agreement is made and entered into as of March 3, 2019 by and between "
         "Alder Works, Inc., a Delaware corporation, and Birch Holdings LLC.")
ALDER2 = "Either party may terminate this Agreement for convenience upon sixty (60) days written notice. Governing law: Ohio."
ALDER_V2 = ALDER.replace("Delaware", "Nevada")                      # near-duplicate: different bytes, same title/date
ASHW = ("PROMOTION AGREEMENT\nThis Promotion Agreement is entered into as of May 1, 2018 by and between "
        "Ashworth Brands, Inc. and Nantz Communications, Inc.")
HAZ1 = ("SERVICES AGREEMENT\nThis Services Agreement is made as of January 10, 2020 by and between Hazelnut Systems, Inc. and Quill LLC.")
HAZ2 = ("MASTER LICENSE AGREEMENT\nThis Master License Agreement is made as of February 11, 2021 by and between Hazelnut Systems, Inc. and Reed LLC.")
LIC = ("LICENSE AGREEMENT\nThis License Agreement is made as of June 6, 2017 by and between Fennel Media Ltd. and Orchid LLC.")
JOINT = ("FRANCHISE AGREEMENT\nThis Franchise Agreement is made as of April 4, 2014 by and between The Joint Corp. and Marlow LLC.")
CAP = ("AGENCY AGREEMENT\nThis Agency Agreement is made as of May 21, 2015 by and between Capital Inc. and Sorrel LLC.")
SVC = [("SERVICES AGREEMENT\nThis Services Agreement is made as of July %d, 2016 by and between %s Ltd. and %s LLC." % (d, a, b))
       for d, a, b in ((1, "Tamarind", "Ulmo"), (2, "Vetch", "Wren"), (3, "Yarrow", "Zinnia"))]
REVOKED = ("DISTRIBUTION AGREEMENT\nThis Distribution Agreement is made as of August 8, 2012 by and between Quince Co. and Rowan LLC.")

NAMES = {
    "ev_ald": "ALDERWORKSINC_03_03_2019-EX-1-SUPPLY AGREEMENT.txt",
    "ev_ald1": "ALDERWORKSINC_03_03_2019-EX-1-SUPPLY AGREEMENT(1).txt",
    "ev_aldv2": "ALDERWORKSINC_03_03_2019-EX-1-SUPPLY AGREEMENT-v2.txt",
    "ev_ashw": "ASHWORTHINC_05_01_2018-(D)-PROMOTION AGREEMENT AND NANTZ COMMUNICATIONS, INC..txt",
    "ev_haz1": "HAZELNUTSYSTEMS_01_10_2020-EX-1-SERVICES AGREEMENT.txt",
    "ev_haz2": "HAZELNUTSYSTEMS_02_11_2021-EX-2-LICENSE AGREEMENT.txt",
    "ev_lic": "FENNELMEDIA_06_06_2017-EX-3-LICENSE AGREEMENT.txt",
    "ev_joint": "JOINTCORP_04_04_2014-EX-4-FRANCHISE AGREEMENT.txt",
    "ev_cap": "OLDAPIWIND_05_21_2015-EX-5-AGENCY AGREEMENT.txt",
    "ev_s1": "TAMARIND_07_01_2016-EX-6-SERVICES AGREEMENT.txt",
    "ev_s2": "VETCH_07_02_2016-EX-7-SERVICES AGREEMENT.txt",
    "ev_s3": "YARROW_07_03_2016-EX-8-SERVICES AGREEMENT.txt",
    "ev_rev": "QUINCE_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt",
    "ev_rev_twin": "QUINCE_COPY_08_08_2012-EX-9-DISTRIBUTION AGREEMENT.txt",
    "ev_sup": "ROWAN_01_01_2011-EX-10-DISTRIBUTION AGREEMENT.txt",
}
BODIES = {"ev_ald": ALDER, "ev_ald1": ALDER, "ev_aldv2": ALDER_V2, "ev_ashw": ASHW, "ev_haz1": HAZ1, "ev_haz2": HAZ2,
          "ev_lic": LIC, "ev_joint": JOINT, "ev_cap": CAP, "ev_s1": SVC[0], "ev_s2": SVC[1], "ev_s3": SVC[2],
          "ev_rev": REVOKED, "ev_rev_twin": REVOKED, "ev_sup": REVOKED.replace("2012", "2011")}
SOURCE = {v: "src_a" for v in NAMES}
SOURCE.update({"ev_haz1": "src_b", "ev_haz2": "src_b", "ev_rev": "src_r", "ev_rev_twin": "src_a"})
CORPUS: dict[str, tuple[str, str]] = {}                      # chunk id -> (version id, text)


@pytest.fixture
def lib(migrated_sqlite_engine):
    e = migrated_sqlite_engine
    for vid, body in BODIES.items():
        recs = [_rec(f"{vid}_0", vid, body, 0, source=SOURCE[vid]),
                _rec(f"{vid}_1", vid, ALDER2 if vid.startswith("ev_ald") else "Standard boilerplate: this Agreement shall be governed by Ohio law.", 1, source=SOURCE[vid])]
        status = SourceStatus.REVOKED if SOURCE[vid] == "src_r" else SourceStatus.ACTIVE
        vstat = VersionStatus.SUPERSEDED if vid == "ev_sup" else VersionStatus.READY
        _insert_metadata(e, recs, status=status, version_status=vstat)
        _name(e, vid, "/lib/" + NAMES[vid], 100.0)
        for r in recs:
            CORPUS[r.chunk_id] = (vid, r.text)
    with e.begin() as c:                                      # byte-identical twins share the file hash
        for a, b in (("ev_ald", "ev_ald1"), ("ev_rev", "ev_rev_twin")):
            c.execute(text("UPDATE evidence_versions SET content_hash='H_' || :a WHERE id IN (:a,:b)"), {"a": a, "b": b})
        c.execute(text("UPDATE chunks SET content_hash='C_' || ordinal || '_ald' WHERE evidence_version_id IN ('ev_ald','ev_ald1')"))
        c.execute(text("UPDATE chunks SET content_hash='C_' || ordinal || '_rev' WHERE evidence_version_id IN ('ev_rev','ev_rev_twin')"))
    sf = get_session_factory(e)
    builder.build_all(sf)
    return e, sf


def _layer(e, sf, **kw):
    return DocumentLayer(e, sf, Settings(doc_identity_routing="on", **kw))


def _vids(e, *names):
    return {n: n for n in names}


def _hybrid_fake(calls, corpus=None):
    """A scope-honouring fake of `hybrid_search`: ranks corpus chunks by token overlap, restricted to the scope."""
    corpus = corpus or CORPUS

    def fake(**kw):
        calls.append(kw)
        q = set(re.findall(r"[a-z0-9]+", kw["query"].lower()))
        scope = set(kw["scope_version_ids"]) if kw.get("scope_version_ids") is not None else None
        sc = []
        for cid, (vid, body) in corpus.items():
            if scope is not None and vid not in scope:
                continue
            if vid in ("ev_rev", "ev_sup"):
                continue                                       # the real legs never return ineligible versions
            sc.append((len(q & set(re.findall(r"[a-z0-9]+", body.lower()))), cid))
        sc.sort(key=lambda x: (-x[0], x[1]))
        return [RankedChunk(chunk_id=c, score=float(s)) for s, c in sc[: kw["top_k"]]]
    return fake


def _service(e, settings, monkeypatch, calls):
    import docket.intelligence.query.service as sm

    monkeypatch.setattr(sm, "hybrid_search", _hybrid_fake(calls))
    return sm.QueryService(engine=e, table=object(), gateway=FakeInferenceGateway(),
                           resolver=EvidenceResolver(get_session_factory(e)), settings=settings)


def _decide(e, sf, q, scope=None):
    return _layer(e, sf).identity_route(q, None if scope is None else list(scope))


# 1 -- exact filename with (1) suffix ------------------------------------------------------------

def test_exact_filename_with_copy_suffix_names_exactly_one_copy(lib):
    e, _ = lib
    files = load_eligible_files(e)
    q1 = 'What does "ALDERWORKSINC_03_03_2019-EX-1-SUPPLY AGREEMENT(1).txt" say about termination?'
    q0 = 'What does "ALDERWORKSINC_03_03_2019-EX-1-SUPPLY AGREEMENT.txt" say about termination?'
    s1 = extract_signals(q1, files, verbatim_names=True)
    s0 = extract_signals(q0, files, verbatim_names=True)
    assert s1.scope_version_ids == ["ev_ald1"]                 # the plain twin is NOT also named (the E-B2 defect)
    assert s0.scope_version_ids == ["ev_ald"]
    # the resolver itself never infers when a full file name is quoted
    d = identity.IdentityIndex(e, {v.version_id for v in __import__("docket.intelligence.query.signals", fromlist=["x"]).load_eligible_versions(e)}).decide(q1)
    assert not d.routed and d.reason == "explicit_name_present"


def test_service_named_copy_scopes_to_that_copy_only(lib, monkeypatch):
    e, _ = lib
    calls: list = []
    svc = _service(e, Settings(doc_identity_routing="on"), monkeypatch, calls)
    r = svc._ask_fast('What is the governing law in "ALDERWORKSINC_03_03_2019-EX-1-SUPPLY AGREEMENT(1).txt"?')
    assert calls and all(c.get("scope_version_ids") == ["ev_ald1"] for c in calls)
    assert not (r.doc_layer or {}).get("identity")             # explicit scope: inference never consulted


# 2 -- commas, parentheses and trailing punctuation ---------------------------------------------

PUNCT = NAMES["ev_ashw"]


def test_punctuated_filenames_resolve_verbatim_and_only_with_flag(lib):
    e, _ = lib
    files = load_eligible_files(e)
    q = f"Under the contract file {PUNCT} who are the parties?"
    on = extract_signals(q, files, verbatim_names=True)
    assert on.scope_version_ids == ["ev_ashw"]
    off = extract_signals(q, files)                            # flag off: behaviour unchanged (documented gap)
    assert off.scope_version_ids == [] or off.scope_version_ids == ["ev_ashw"]
    assert verbatim_ok(PUNCT, f"see ({PUNCT}) now") and not verbatim_ok(PUNCT, "see X" + PUNCT)
    longer = PUNCT.replace(".txt", "(1).txt")
    assert identity.longest_names(f"see {longer}", [PUNCT, longer]) == [longer.lower()]    # a name inside a longer one never counts
    assert identity.longest_names("see foo-REPORT FINAL.txt", ["REPORT FINAL.txt"]) == []     # left boundary: no fragment match


def verbatim_ok(name, q):
    return __import__("docket.intelligence.query.signals", fromlist=["x"]).verbatim_name_span(q, name) is not None


# 3 -- byte-identical documents stay distinct, canonical choice deterministic -----------------------

def test_byte_identical_copies_distinct_ids_deterministic_canonical(lib):
    e, sf = lib
    q = "Under the Supply Agreement dated March 3, 2019 with Alder Works, Inc., how many days notice is needed?"
    d = _decide(e, sf, q)
    assert d.routed and "ev_ald" in d.version_ids and "ev_ald1" not in d.version_ids
    assert d.shadow == {"ev_ald": ("ev_ald1",)} or d.shadow.get("ev_ald") == ("ev_ald1",)
    assert d.trace()["n_shadow"] == 1 and "D1" in d.rules
    # scoped to the twin only: the twin is the canonical (never an out-of-scope copy)
    d2 = _decide(e, sf, q, scope={"ev_ald1", "ev_lic"})
    assert d2.routed and d2.version_ids == ("ev_ald1",) and not d2.shadow
    # fused de-duplication keeps the canonical copy's chunk and never merges different files
    ids = ["ev_ald1_1", "ev_ald_1", "ev_lic_1"]
    assert identity.dedupe_preferring(e, ids, {"ev_ald"}) == ["ev_ald_1", "ev_lic_1"]
    assert identity.dedupe_preferring(e, ["ev_ald_1", "ev_ald1_1"], {"ev_ald1"}) == ["ev_ald1_1"]
    with e.begin() as c:                                       # same boilerplate chunk hash in two DIFFERENT files: kept
        c.execute(text("UPDATE chunks SET content_hash='SAME' WHERE id IN ('ev_s1_1','ev_s2_1')"))
    assert identity.dedupe_preferring(e, ["ev_s1_1", "ev_s2_1"], set()) == ["ev_s1_1", "ev_s2_1"]


# 4 -- near-duplicates stay distinct ----------------------------------------------------------------

def test_near_duplicates_are_not_collapsed(lib):
    e, sf = lib
    d = _decide(e, sf, "Under the Supply Agreement dated March 3, 2019 with Alder Works, Inc., what is the governing law?")
    assert d.routed
    assert {"ev_ald", "ev_aldv2"} <= set(d.version_ids)        # both distinct-content documents compete
    assert "ev_aldv2" not in {x for v in d.shadow.values() for x in v}


# 5 -- ambiguous titles ---------------------------------------------------------------------------

def test_ambiguous_title_shared_by_many_documents_is_inactive(lib):
    e, sf = lib
    d = _decide(e, sf, "What is the governing law of the Services Agreement?")
    assert not d.routed and d.reason in ("below_threshold", "ambiguous")


def test_title_collision_requires_title_coverage(lib):
    e, sf = lib
    d = _decide(e, sf, "Does the Media Content and License contract allow sublicensing?")
    assert not d.routed                                        # T1: the question's title is not covered by "License Agreement"
    assert _decide(e, sf, "Under the Fennel Media license agreement dated June 6, 2017 may it be assigned?").routed


def test_generic_word_and_fragment_entities_never_collide(lib):
    e, sf = lib
    assert not _decide(e, sf, "Does the Master Joint Development Agreement restrict assignment?").routed   # "Joint" vs The Joint Corp.
    assert not _decide(e, sf, "How much notice is required to terminate the Unconditional Capital Maintenance Agreement?").routed
    assert not _decide(e, sf, "If the Strategic Alliance Agreement keeps going after the first term, how long is each extension?").routed


# 6 -- same-company siblings --------------------------------------------------------------------

def test_same_company_siblings(lib):
    e, sf = lib
    ok = _decide(e, sf, "Under the Master License Agreement dated February 11, 2021 with Hazelnut Systems, Inc., what is the term?")
    assert ok.routed and ok.version_ids == ("ev_haz2",)
    bare = _decide(e, sf, "What does the Hazelnut Systems contract say about renewal?")
    # company only: at most 2 distinct documents may be suggested (soft, additive), never one guessed sibling
    assert (not bare.routed) or set(bare.version_ids) == {"ev_haz1", "ev_haz2"}


# 7 -- explicit scope overrides inference; a mention never expands authorization -------------------

def test_explicit_scope_overrides_inference_and_never_widens(lib, monkeypatch):
    e, _ = lib
    q = "Under the Master License Agreement dated February 11, 2021 with Hazelnut Systems, Inc., what is the term?"
    calls: list = []
    svc = _service(e, Settings(doc_identity_routing="on"), monkeypatch, calls)
    boundary = ResolvedScope(ScopeKind.SOURCE, "src_a", 3, ("ev_ald", "ev_lic", "ev_joint"), False)
    r = svc._ask_fast(q, boundary=boundary)
    # the routed document (ev_haz2, source b) is outside the boundary: it is never searched, never in the context
    for c in calls:
        assert set(c.get("scope_version_ids") or []) <= {"ev_ald", "ev_lic", "ev_joint"}
        assert c.get("scope_version_ids") is not None
    assert (r.doc_layer or {}).get("identity", {}).get("mode") == "none"
    # a named file wins: inference is not consulted at all
    calls.clear()
    r2 = svc._ask_fast('Look at "ALDERWORKSINC_03_03_2019-EX-1-SUPPLY AGREEMENT.txt" and the Master License Agreement dated February 11, 2021 with Hazelnut Systems, Inc.')
    assert all(c.get("scope_version_ids") == ["ev_ald"] for c in calls)
    assert "identity" not in (r2.doc_layer or {})


# 8 -- named but revoked ---------------------------------------------------------------------------

def test_named_but_revoked_source_is_never_replaced_by_an_identical_copy(lib):
    e, sf = lib
    q = f'Under "{NAMES["ev_rev"]}", the Distribution Agreement dated August 8, 2012 with Quince Co., what is the term?'
    d = _decide(e, sf, q)
    assert not d.routed and d.reason == "named_source_unavailable" and d.rules == ("E2",)
    # without the quoted name the eligible byte-identical twin is an ordinary candidate (it is a different source)
    d2 = _decide(e, sf, "Under the Distribution Agreement dated August 8, 2012 with Quince Co., what is the term?")
    assert (not d2.routed) or ("ev_rev" not in d2.version_ids and "ev_rev" not in {x for v in d2.shadow.values() for x in v})


# 9 -- superseded version -------------------------------------------------------------------------

def test_superseded_version_never_routed_or_recorded(lib):
    e, sf = lib
    d = _decide(e, sf, f'Under "{NAMES["ev_sup"]}" what is the term?')
    assert not d.routed and d.reason == "named_source_unavailable"
    for q in ("Under the Distribution Agreement dated August 8, 2012 with Quince Co., what is the term?",
              "Under the Distribution Agreement dated August 8, 2011 with Quince Co., what is the term?"):
        dd = _decide(e, sf, q)
        everything = set(dd.version_ids) | {x for v in dd.shadow.values() for x in v}
        assert "ev_sup" not in everything and "ev_rev" not in everything


# 10 -- stale or missing metadata ------------------------------------------------------------------

def test_missing_and_stale_metadata_fall_back(lib):
    e, sf = lib
    layer = _layer(e, sf)
    q = "Under the Supply Agreement dated March 3, 2019 with Alder Works, Inc., what is the governing law?"
    assert layer.identity_route(q, None).routed
    with e.begin() as c:                                       # null metadata must never raise
        c.execute(text("UPDATE documents SET dates_json=NULL, parties_json=NULL, title=NULL WHERE evidence_version_id='ev_lic'"))
    assert layer.identity_route(q, None).routed
    with e.begin() as c:                                       # a document row is missing for one eligible version
        c.execute(text("DELETE FROM documents WHERE evidence_version_id='ev_cap'"))
    d = layer.identity_route(q, None)
    assert not d.routed and d.reason == "stale_index"
    # a scope that excludes the stale version routes normally again
    elig = {"ev_ald", "ev_ald1", "ev_lic"}
    assert layer.identity_route(q, list(elig)).routed
    with e.begin() as c:
        c.execute(text("DELETE FROM documents"))
    assert not layer.identity_route(q, None).routed


def test_index_rebuilds_when_the_eligible_set_changes(lib):
    e, sf = lib
    layer = _layer(e, sf)
    q = "Under the Supply Agreement dated March 3, 2019 with Alder Works, Inc., what is the governing law?"
    d1 = layer.identity_route(q, None)
    ix1 = layer._identity_index
    with e.begin() as c:                                       # revoke the source holding the canonical copy
        c.execute(text("UPDATE sources SET status='REVOKED' WHERE id='src_a'"))
    d2 = layer.identity_route(q, None)
    assert d1.routed
    assert not (set(d2.version_ids) & {"ev_ald", "ev_ald1"})        # the revoked source is gone from the very next decision
    assert layer._identity_index is not ix1 or d2.reason == "no_eligible_documents"


# 11 -- source-scope isolation ---------------------------------------------------------------------

QUESTIONS = [
    "Under the Supply Agreement dated March 3, 2019 with Alder Works, Inc., what is the governing law?",
    "Under the Master License Agreement dated February 11, 2021 with Hazelnut Systems, Inc., what is the term?",
    "Under the Services Agreement dated January 10, 2020 with Hazelnut Systems, Inc., what is the term?",
    "Does the Fennel Media license agreement dated June 6, 2017 restrict assignment?",
    "What does the Promotion Agreement dated May 1, 2018 with Ashworth Brands, Inc. say?",
]


def test_scope_isolation_property(lib):
    e, sf = lib
    layer = _layer(e, sf)
    eligible = {r[0] for r in e.connect().execute(text(
        "SELECT ev.id FROM evidence_versions ev JOIN sources s ON s.id=ev.source_id WHERE s.status='ACTIVE' AND ev.status='READY'"))}
    rng = random.Random(7)
    pool = sorted(eligible)
    for _ in range(60):
        scope = set(rng.sample(pool, rng.randint(1, len(pool))))
        for q in QUESTIONS:
            d = layer.identity_route(q, sorted(scope))
            seen = set(d.version_ids) | {x for v in d.shadow.values() for x in v}
            assert seen <= scope & eligible, (q, scope, seen)


# 12 -- routing failure and fallback ------------------------------------------------------------

def test_failure_falls_back_to_the_baseline(lib, monkeypatch):
    e, _ = lib
    q = QUESTIONS[0]
    base_calls: list = []
    off = _service(e, Settings(), monkeypatch, base_calls)
    base = off._ask_fast(q)
    calls: list = []
    on = _service(e, Settings(doc_identity_routing="on"), monkeypatch, calls)

    def boom(self, *a, **k):
        raise RuntimeError("index exploded")

    monkeypatch.setattr(identity.IdentityIndex, "decide", boom)
    r = on._ask_fast(q)
    assert len(calls) == 1 and "scope_version_ids" not in calls[0]          # only the global search ran
    assert [c.chunk_id for c in r.citations] == [c.chunk_id for c in base.citations]
    assert r.doc_layer["identity"]["reason"] == "error"


def test_leg_exception_returns_the_pool_unchanged(lib, monkeypatch):
    e, _ = lib
    calls: list = []
    svc = _service(e, Settings(doc_identity_routing="on"), monkeypatch, calls)
    layer = svc._get_doc_layer()
    monkeypatch.setattr(layer, "identity_route", lambda q, s: (_ for _ in ()).throw(RuntimeError("x")))
    pool = [RankedChunk("ev_lic_0", 1.0)]
    info: dict = {}
    out = svc._identity_leg(layer, QUESTIONS[0], None, None, pool, info)
    assert out == pool and info["identity"]["reason"] == "error"


# 13 -- flag disabled -----------------------------------------------------------------------------

def test_flag_off_is_identical_and_never_touches_the_resolver(lib, monkeypatch):
    e, _ = lib

    def forbidden(*a, **k):
        raise AssertionError("identity code reached with the flag off")

    monkeypatch.setattr(identity.IdentityIndex, "__init__", forbidden)
    monkeypatch.setattr(identity, "named_unavailable", forbidden)
    for settings in (Settings(), Settings(doc_identity_routing="off"), Settings(kag_scoping="off")):
        calls: list = []
        svc = _service(e, settings, monkeypatch, calls)
        r = svc._ask_fast(QUESTIONS[0])
        assert len(calls) == 1 and "scope_version_ids" not in calls[0]
        assert not r.doc_layer
        assert svc._get_doc_layer() is None
    assert Settings().doc_identity_routing == "off" and Settings().kag_scoping == "off" and Settings().doc_routing == "off"
    # E1b is gated by the flag: flag off keeps today's explicit-scoping behaviour byte for byte
    files = [EligibleFile("A.B,C-D.txt", "v")]
    assert extract_signals("see A.B,C-D.txt now", files).scope_version_ids == extract_signals("see A.B,C-D.txt now", files, verbatim_names=False).scope_version_ids


def test_flag_on_is_independent_of_kag_and_doc_routing(lib, monkeypatch):
    e, _ = lib
    calls: list = []
    svc = _service(e, Settings(doc_identity_routing="on"), monkeypatch, calls)
    layer = svc._get_doc_layer()
    assert layer.identity_on and not layer.routing_on and not layer.lookup_on and not layer.family_on
    assert not svc._kag_on()


# 14 -- citation / evidence identity after fusion -------------------------------------------------

def test_fusion_keeps_the_canonical_copy_and_chunks_resolve(lib, monkeypatch):
    e, sf = lib
    calls: list = []
    svc = _service(e, Settings(doc_identity_routing="on"), monkeypatch, calls)
    q = QUESTIONS[0]
    glob = svc._hybrid(q, None, None, top_k=30)
    info: dict = {}
    out = svc._identity_leg(svc._get_doc_layer(), q, None, None, glob, info)
    ids = [rc.chunk_id for rc in out]
    assert len(ids) == len(set(ids))
    versions = {c.chunk_id: c.evidence_version_id for c in EvidenceResolver(sf).resolve_many(ids)}
    assert set(ids) == set(versions)                                       # every fused chunk resolves
    assert info["identity"]["mode"] == "inferred"
    identical = {i for i in ids if versions[i] in ("ev_ald", "ev_ald1")}
    assert all(versions[i] == "ev_ald" for i in identical if CORPUS[i][1] == ALDER2)   # twin's identical chunk dropped
    # scoped chunks come from routed documents only; the routed set is the decision's set
    assert set(info["identity"]["version_ids"]) == {"ev_ald", "ev_aldv2"}


def test_trace_carries_ids_and_counts_only(lib, monkeypatch):
    e, _ = lib
    calls: list = []
    svc = _service(e, Settings(doc_identity_routing="on"), monkeypatch, calls)
    r = svc._ask_fast(QUESTIONS[0])
    blob = json.dumps(r.doc_layer["identity"]).lower()
    for private in ("alder", "birch", "supply agreement", "march 3", "delaware", "2019", ".txt"):
        assert private not in blob
    assert set(r.doc_layer["identity"]) >= {"mode", "reason", "rules", "signals", "score", "n_versions", "n_shadow"}


# 15 -- no unauthorized document in the final context ------------------------------------------

def test_no_unauthorized_document_in_the_final_context(lib, monkeypatch):
    e, sf = lib
    calls: list = []
    svc = _service(e, Settings(doc_identity_routing="on"), monkeypatch, calls)
    layer = svc._get_doc_layer()
    allowed = ["ev_lic", "ev_joint", "ev_cap"]                            # the boundary excludes the routed Alder documents
    q = QUESTIONS[0]
    glob = svc._hybrid(q, None, allowed, top_k=30)
    info: dict = {}
    out = svc._identity_leg(layer, q, None, allowed, glob, info)
    vers = {c.evidence_version_id for c in EvidenceResolver(sf).resolve_many([rc.chunk_id for rc in out])}
    assert vers <= set(allowed) and info["identity"]["mode"] == "none"
    # a revoked or superseded version is never an eligible candidate for the resolver
    assert not (set(layer.identity_route("Distribution Agreement dated August 8, 2012 with Quince Co.", None).version_ids) & {"ev_rev", "ev_sup"})


def test_routing_is_additive_never_removes_global_candidates(lib, monkeypatch):
    e, _ = lib
    calls: list = []
    svc = _service(e, Settings(doc_identity_routing="on"), monkeypatch, calls)
    q = QUESTIONS[0]
    glob = svc._hybrid(q, None, None, top_k=30)
    out = svc._identity_leg(svc._get_doc_layer(), q, None, None, glob, {})
    kept = {rc.chunk_id for rc in out}
    dropped = {rc.chunk_id for rc in glob} - kept
    # only an identical-content twin of a routed canonical chunk may leave the pool
    assert all(d.startswith("ev_ald1_") for d in dropped)
    assert any(rc.chunk_id.startswith("ev_ald_") for rc in out)
