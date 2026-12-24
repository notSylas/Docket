"""Evidence completeness: ask clauses, chunk-boundary continuity, absence note (no model, in-memory SQLite)."""
from types import SimpleNamespace

import dataclasses
from sqlalchemy import create_engine, text

from docket.knowledge.retrieval import clauses as C
from docket.knowledge.retrieval import continuity as K
from docket.intelligence.query.citations import absence_note, multi_document_note

Q = ("I'm building a WebSocket service that authenticates clients with JWTs. What is the maximum payload length of a "
     "control frame in RFC 6455, and what does RFC 7519 say about the current time and the exp claim when I process a token?")


def test_ask_clauses_split_two_asks():
    got = C.ask_clauses(Q)
    assert len(got) == 2 and "RFC 6455" in got[0] and "RFC 7519" in got[1]


def test_ask_clauses_single_ask_is_empty():
    assert C.ask_clauses("What is the total revenue for fiscal 2022 in the report?") == []
    assert C.ask_clauses("") == []


def test_clauses_assigned_to_named_document_only():
    m = [C.document_markers("rfc6455_websocket.txt", ["RFC 6455"]), C.document_markers("rfc7519_jwt.txt", ["RFC 7519"])]
    a, b = C.clauses_for_documents(C.ask_clauses(Q), m)
    assert len(a) == 1 and "6455" in a[0] and len(b) == 1 and "7519" in b[0]


def test_unnamed_clause_goes_to_every_document():
    m = [C.document_markers("alpha_policy.txt"), C.document_markers("beta_policy.txt")]
    out = C.clauses_for_documents(["what is the notice period for termination"], m)
    assert out == [["what is the notice period for termination"]] * 2


def test_shared_marker_names_no_document():
    m = [C.document_markers("eclipse_license.txt"), C.document_markers("mozilla_license.txt")]
    out = C.clauses_for_documents(["who must indemnify under the license terms"], m)
    assert all(len(x) == 1 for x in out)


def test_continuation_and_lead_in():
    assert K.continuation("length of 125 bytes or less\n   and MUST NOT be fragmented.\n\n5.5.1. Close") == \
        "length of 125 bytes or less\n   and MUST NOT be fragmented."
    assert K.lead_in("Other text. Control frames can be sent.\n\n   All control frames MUST have a payload ") == \
        "All control frames MUST have a payload"
    assert K.ends_mid_sentence("MUST have a payload ", "length of 125") is True
    assert K.ends_mid_sentence("A full sentence.", "length of") is False
    assert K.ends_mid_sentence("heading", "Next Sentence") is False


def _engine():
    e = create_engine("sqlite://")
    with e.begin() as c:
        c.execute(text("CREATE TABLE evidence_units (id TEXT, unit_kind TEXT, locator_json TEXT)"))
        c.execute(text("CREATE TABLE chunks (id TEXT, evidence_version_id TEXT, ordinal INT, text TEXT, evidence_unit_id TEXT)"))
        # bridging reads neighbours only of eligible versions (READY version of an ACTIVE source)
        c.execute(text("CREATE TABLE evidence_versions (id TEXT, source_id TEXT, status TEXT)"))
        c.execute(text("CREATE TABLE sources (id TEXT, status TEXT)"))
        c.execute(text("INSERT INTO evidence_versions VALUES ('v', 's', 'READY')"))
        c.execute(text("INSERT INTO sources VALUES ('s', 'ACTIVE')"))
        rows = [("c0", 0, "Intro sentence. All control frames MUST have a payload ", 0, 55),
                ("c1", 1, "length of 125 bytes or less and MUST NOT be fragmented. Next topic starts.", 55, 120),
                ("c2", 2, "Unrelated.", 130, 140)]
        for cid, o, t, a, b in rows:
            c.execute(text("INSERT INTO evidence_units VALUES (:u,'text_lines',:l)"),
                      {"u": "u" + cid, "l": '{"char_start": %d, "char_end": %d}' % (a, b)})
            c.execute(text("INSERT INTO chunks VALUES (:i,'v',:o,:t,:u)"), {"i": cid, "o": o, "t": t, "u": "u" + cid})
    return e


def _ev(cid, text_):
    return SimpleNamespace(chunk_id=cid, text=text_, evidence_version_id="v", formula_regions=[])


def test_bridge_completes_cut_sentence_forward_and_back():
    e = _engine()
    with e.connect() as c:
        rows = {r.id: r.text for r in c.execute(text("SELECT id, text FROM chunks"))}

    @dataclasses.dataclass(frozen=True)
    class Ev:
        chunk_id: str
        text: str
        evidence_version_id: str = "v"
        formula_regions: tuple = ()

    out = K.bridge_boundaries(e, [Ev("c0", rows["c0"])])
    assert "payload length of 125 bytes or less and MUST NOT be fragmented." in out[0].text.replace("  ", " ")
    assert "Next topic" not in out[0].text and out[0].chunk_id == "c0"
    back = K.bridge_boundaries(e, [Ev("c1", rows["c1"])])
    assert back[0].text.startswith("All control frames MUST have a payload")


def test_bridge_skips_neighbour_already_in_evidence_and_complete_chunks():
    e = _engine()

    @dataclasses.dataclass(frozen=True)
    class Ev:
        chunk_id: str
        text: str
        evidence_version_id: str = "v"
        formula_regions: tuple = ()

    both = [Ev("c0", "Intro sentence. All control frames MUST have a payload "), Ev("c1", "length of 125 bytes or less and MUST NOT be fragmented. Next topic starts.")]
    assert [x.text for x in K.bridge_boundaries(e, both)] == [x.text for x in both]
    done = [Ev("c2", "Unrelated.")]
    assert K.bridge_boundaries(e, done)[0].text == "Unrelated."


def test_bridge_total_budget_and_failure_safe():
    e = _engine()

    @dataclasses.dataclass(frozen=True)
    class Ev:
        chunk_id: str
        text: str
        evidence_version_id: str = "v"
        formula_regions: tuple = ()

    ev = [Ev("c0", "Intro sentence. All control frames MUST have a payload ")]
    assert K.bridge_boundaries(e, ev, max_total=0)[0].text == ev[0].text
    assert K.bridge_boundaries(object(), ev) == ev  # broken engine: evidence unchanged


def test_absence_note_any_route():
    assert "retrieved" in absence_note("No indemnification obligations are explicitly outlined in the Mozilla license.")
    assert absence_note("The notice period is 30 days [a.txt #chk_1].") == ""
    assert "does not establish" in absence_note("The 2022 float is not specified in the context.")
    assert multi_document_note("It is not explicitly stated.", None).count("Note:") == 1
