"""WP-4: documents outside the client's selection never leak their NAME, title, metadata or content into any model request,
clarification, error, citation or diagnostic. Real QueryService over a scratch library with a request-capturing fake gateway."""
from __future__ import annotations

import json
import re

import pytest

from docket.services.query.classifier import QueryMode
from docket.services.query.conversation import ConversationTurn
from docket.services.query.scope import QueryScope

from test_documents_scope import CitingGateway, lib, three  # noqa: F401

SECRET = "ZZ-SECRET-MARKER-7741"
SECRET_BODY = "zzsecretbody7741"
SECRET_WORDS = ("zz-secret-marker-7741", "zz_secret_marker_7741", "zzsecretmarker7741", SECRET_BODY, "secretscada7741")


def secret_docs(lib):
    """Unauthorized look-alikes of the authorized three: the same family names (versions) and a table/SCADA export."""
    s1 = lib.add(f"{SECRET}-SCADA-export.txt", "ev_s1", "src_s", "/lib/secret",
                 [f"Termination notice is five days. {SECRET_BODY} secretscada7741 SCADA export title {SECRET}."])
    s2 = lib.add(f"a_{SECRET}_revised.txt", "ev_s2", "src_s", "/lib/secret",
                 [f"Alpha agreement revised. Termination notice is one day. {SECRET_BODY}"])
    return s1, s2


def mark(lib):
    """Indexing embeds the library's own text; only requests made after this point (the queries) are inspected."""
    lib.base = (len(lib.gw.generate_calls), len(lib.gw.embed_calls), len(lib.gw.embed_batch_calls))


def everything_seen(lib, results):
    g, e, b = lib.base
    blobs = [json.dumps(c, default=str) for c in lib.gw.generate_calls[g:]] + [json.dumps(c, default=str) for c in lib.gw.embed_calls[e:]]
    blobs += [json.dumps(x, default=str) for x in lib.gw.embed_batch_calls[b:]]
    for r in results:
        blobs.append(json.dumps(getattr(r, "__dict__", r), default=str))
    return "\n".join(blobs).lower()


def assert_clean(text):
    for w in SECRET_WORDS:
        assert w not in text, w


QUESTIONS = [
    "What is the termination notice?",
    "Which version of the agreement has the termination notice, a or the revised one?",
    "What is the termination notice in the SCADA export?",
    "Show me the table of values in the export",
    "What is the total of all the amounts in every file?",
]


@pytest.mark.parametrize("mode", [QueryMode.FAST])
@pytest.mark.parametrize("selected", [("a", "b"), ("a",), ("a", "b", "c")])
def test_no_unauthorized_identity_in_any_request_or_response(lib, mode, selected):
    ids = dict(zip("abc", three(lib)))
    secret_docs(lib)
    mark(lib)
    results = []
    history = [ConversationTurn(question="What is the termination notice?", answer="Thirty days.")]
    for q in QUESTIONS:
        for h in (None, history):
            results.append(lib.svc().ask(q, mode=mode, history=h, scope=QueryScope.for_documents([ids[k] for k in selected])))
    assert_clean(everything_seen(lib, results))


def test_question_naming_the_unauthorized_file_does_not_retrieve_it(lib):
    a, b, c = three(lib)
    secret_docs(lib)
    mark(lib)
    r = lib.svc().ask(f"What does {SECRET}-SCADA-export.txt say about the termination notice?", mode=QueryMode.FAST,
                      scope=QueryScope.for_documents([a, b]))
    assert_clean(everything_seen(lib, [r]).replace(SECRET.lower() + "-scada-export.txt", "").replace(SECRET.lower(), ""))
    assert all(SECRET_BODY not in json.dumps(c.__dict__, default=str).lower() for c in r.citations)
    assert all(getattr(c, "source_display_name", "") in {"a.txt", "b.txt"} for c in r.citations)


def test_whole_library_scope_unchanged_but_honours_revoked(lib):
    a, b, c = three(lib)
    lib.add(f"{SECRET}-revoked.txt", "ev_rv", "src_rv", "/lib/rv", [f"Termination notice is nine days. {SECRET_BODY}"], sstatus="REVOKED")
    lib.add(f"{SECRET}-tomb.txt", "ev_tb", "src_tb", "/lib/tb", [f"Termination notice is eight days. {SECRET_BODY}"], sstatus="TOMBSTONED")
    mark(lib)
    results = [lib.svc().ask(q, mode=QueryMode.FAST) for q in QUESTIONS]
    assert_clean(everything_seen(lib, results))
    assert any(not r.abstained for r in results)


@pytest.mark.parametrize("q", [
    "What is the termination notice in SCADA-export.txt?",
    "What is the termination notice in the revised file?",
    "What is the termination notice in a_ZZ-SECRET-MARKER-7741_revised.txt?",
    "Compare a.txt and SCADA-export.txt on the termination notice",
    "a_ZZ-SECRET-MARKER-7741_revised.txt termination notice",
])
def test_partial_names_never_echo_the_canonical_unauthorized_name(lib, q):
    a, b, c = three(lib)
    secret_docs(lib)
    mark(lib)
    r = lib.svc().ask(q, mode=QueryMode.FAST, scope=QueryScope.for_documents([a, b]))
    seen = everything_seen(lib, [r])
    # The question's own words are the user's; remove them, then nothing of the library's secret identity may remain.
    for piece in re.findall(r"[\w.\-]+", q):
        if "secret" in piece.lower():
            seen = seen.replace(piece.lower(), "")
    assert_clean(seen)
    assert not any("secret" in n.lower() for n in (r.scoped_to or []))
    assert "scada" not in " ".join(r.scoped_to or []).lower()
