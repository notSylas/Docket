"""P0-A: verification is authoritative. An unsupported material figure never survives into a successful answer.

Synthetic fixtures only (an invented council budget table with the structure of the MT07/MT08 case); no model, no corpus text.
Each negative test injects an unsupported figure at one point of the worker path and requires that it is removed there; the
positive tests require that a valid answer passes through unchanged.
"""

from __future__ import annotations

from tests.unit._plain import plain

from types import SimpleNamespace as NS

import pytest

from docket.intelligence import outcome as oc
from docket.operations import status
from docket.intelligence.outcome import AnswerOutcome as O
from docket.intelligence.query import citation_audit as ca
from docket.intelligence.query import enforcement

HEAD = "| Directorate / service | Apr | May | Jun | Jul | Aug | Sep |\n|---|---|---|---|---|---|---|\n"
PAGE1 = HEAD + "| Libraries | 140 | 141 | 139 | 150 | 148 | 211 |\n| Parks and open spaces | 232 | 240 | 251 | 260 | 270 | 255 |\n"
PAGE2 = "| Highways | 500 | 510 | 520 | 530 | 540 | 550 |\n"
Q = "What did Parks and open spaces cost in September 2024?"


def chunk(cid, text):
    return NS(chunk_id=cid, text=text, citation_label=f"[budget.pdf #{cid}]", evidence_version_id="v1",
              source_display_name="budget.pdf", location="page 1", heading="Monthly expenditure", title=None)


def audit(answer, cited_text, retrieved_texts=(), question=Q):
    c = chunk("c1", cited_text)
    retrieved = [(c.chunk_id, cited_text), *[(f"r{i}", t) for i, t in enumerate(retrieved_texts)]]
    return ca.audit(f"{answer} {c.citation_label}", [c], allowed_version_ids={"v1"}, question=question, retrieved=retrieved)


def codes(rec):
    return {v["code"] for v in rec["violations"]}


# ---------------------------------------------------------------- the MT07 mechanism: a figure the cited passage does not hold
def test_a_figure_held_by_another_row_is_named_unsupported_and_removed():
    # 211 is printed in the retrieved set (the Libraries row) but not in the passage cited for the Parks answer.
    rec = audit("The cost for Parks and open spaces in September 2024 was 211.", PAGE2, retrieved_texts=[PAGE1])
    assert "numeric_unsupported" in codes(rec) and "211" in rec["checked"]["unsupported_figures"]
    out = enforcement.withhold(f"The cost for Parks and open spaces in September 2024 was 211. [budget.pdf #c1]\n\nNote: none of the cited "
                               f"passages contains the figure(s) stated above (211); check the source before relying on them.", rec, Q)
    assert out is not None and out.withdrawn and "211" not in plain(out.text) and not any(ch.isdigit() for ch in out.text)


def test_a_valid_answer_is_not_touched():
    rec = audit("The cost for Parks and open spaces in September 2024 was 255.", PAGE1, retrieved_texts=[PAGE2])
    assert not (codes(rec) & enforcement.SUPPORT_CODES), rec
    assert enforcement.withhold("The cost for Parks and open spaces in September 2024 was 255. [budget.pdf #c1]", rec, Q) is None


def test_the_supported_part_of_a_mixed_answer_survives_and_the_unsupported_figure_does_not():
    answer = ("Parks and open spaces cost 255 in September 2024. [budget.pdf #c1] Libraries cost 999 in September 2024. [budget.pdf #c1]")
    rec = audit(answer.replace(" [budget.pdf #c1]", ""), PAGE1)
    assert "999" in rec["checked"]["unsupported_figures"] and "255" not in rec["checked"]["unsupported_figures"]
    out = enforcement.withhold(answer + " [budget.pdf #c1]", rec, Q)
    assert out is not None and not out.withdrawn
    assert "255" in out.text and "999" not in plain(out.text) and "Not established" in out.text


@pytest.mark.parametrize("bad", ["211", "1,000", "7.5", "0.25"])
def test_no_form_of_an_unsupported_figure_remains(bad):
    rec = audit(f"Parks and open spaces cost {bad} in September 2024.", PAGE1)
    out = enforcement.withhold(f"Parks and open spaces cost {bad} in September 2024. [budget.pdf #c1]", rec, Q)
    assert out is not None and bad not in out.text and bad.replace(",", "") not in out.text


def test_an_audit_that_cannot_name_the_figure_withdraws_rather_than_keeps():
    rec = {"violations": [{"code": "numeric_unsupported", "detail": "x"}], "checked": {}}
    out = enforcement.withhold("It was 255 [t]", rec, Q)
    assert out is not None and out.withdrawn


def test_enforcement_faults_withdraw():
    assert enforcement.withhold("x 5", {"violations": [{"code": "numeric_unsupported"}], "checked": {"unsupported_figures": [None, "bad"]}}, None).withdrawn  # type: ignore[arg-type]


# ---------------------------------------------------------------- through the service boundary (`_audit_answer`) and the closed outcome
def _service(tmp_path):
    from test_evidence_get import Lib

    from docket.knowledge.retrieval.resolver import EvidenceResolver
    from docket.intelligence.query.service import QueryService

    lib = Lib(tmp_path)
    svc = QueryService.__new__(QueryService)
    svc._resolver = EvidenceResolver(lib.factory)
    svc._engine = lib.engine
    s = lib.source("/a")
    v = lib.version(s, file_path="/a/budget.pdf")
    return lib, svc, v, lib.chunk(s, v, 0, PAGE2), lib.chunk(s, v, 1, PAGE1)


def _result(svc, chunk_id, answer):
    from docket.intelligence.query.service import Citation, QueryResult

    ev = svc._resolver.resolve_many([chunk_id])[0]
    return QueryResult(question=Q, answer=answer.replace("LABEL", ev.citation_label), abstained=False, validation_warnings=[],
                       mode="fast", citations=[Citation(citation_label=ev.citation_label, chunk_id=chunk_id,
                                                        source_display_name=ev.source_display_name)])


def test_service_withdraws_the_mt07_answer_and_states_no_figure(tmp_path):
    lib, svc, v, wrong, right = _service(tmp_path)
    try:
        draft = _result(svc, wrong, "The cost for Parks and open spaces in September 2024 was 211. LABEL")
        sink = {"ids": [v], "retrieved_passages": [(wrong, PAGE2), (right, PAGE1)]}
        out = svc._audit_answer(draft, {}, None, sink, Q)
        assert out["abstained"] is True and out["citations"] == [] and "211" not in plain(out["answer"])
        final = draft.model_copy(update=out)
        assert oc.classify(final) is O.INSUFFICIENT_EVIDENCE
        meta = status.ask_metadata(final)
        assert meta["answer_outcome"] == "insufficient_evidence" and "resolved_value" not in meta
        assert "numeric_unsupported" not in meta.get("citation_violations", []) and "figure_withheld" in meta["citation_violations"]
    finally:
        lib.close() if hasattr(lib, "close") else None


def test_service_keeps_a_valid_answer_unchanged(tmp_path):
    lib, svc, v, wrong, right = _service(tmp_path)
    try:
        draft = _result(svc, right, "The cost for Parks and open spaces in September 2024 was 255. LABEL")
        out = svc._audit_answer(draft, {}, None, {"ids": [v], "retrieved_passages": [(wrong, PAGE2), (right, PAGE1)]}, Q)
        assert "answer" not in out and out["answer_checks"]["violations"] == []
        assert oc.classify(draft.model_copy(update=out)) is O.COMPLETE
    finally:
        lib.close() if hasattr(lib, "close") else None


def test_service_partial_keeps_only_supported_claims_and_reports_the_closed_code(tmp_path):
    lib, svc, v, wrong, right = _service(tmp_path)
    try:
        draft = _result(svc, right, "Parks and open spaces cost 255 in September 2024. LABEL Libraries cost 999 in September 2024. LABEL")
        out = svc._audit_answer(draft, {}, None, {"ids": [v], "retrieved_passages": [(right, PAGE1)]}, Q)
        assert not out.get("abstained") and "999" not in plain(out["answer"]) and "255" in out["answer"]
        final = draft.model_copy(update=out)
        assert oc.classify(final) is O.PARTIAL
        meta = status.ask_metadata(final)
        assert meta["answer_outcome"] == "partial" and "resolved_value" not in meta
        assert not (set(meta["citation_violations"]) & enforcement.SUPPORT_CODES) and "figure_withheld" in meta["citation_violations"]
    finally:
        lib.close() if hasattr(lib, "close") else None


# ---------------------------------------------------------------- the MT08 label figure: the source's own column heading is not an unsupported claim
def test_a_year_printed_in_the_column_heading_is_not_an_unsupported_figure():
    heading = "Month (financial year 2024/25: April 2024 to March 2025) / Apr"
    record = {"status": "answered", "answer_status": "complete", "result": "232", "operation": "sum",
              "operands": [{"column": heading, "number": "232", "original": "232", "chunk_ids": ["c1"],
                            "unit_info": {"sources": [{"text": "Table 1: Net revenue expenditure by service and month, 2024/25 (GBP thousands)"}]}}],
              "row_ids": ["r1"]}
    answer = f"Sum of {heading} over 1 rows where Directorate / service is Parks and open spaces: 232 GBP thousands [budget.pdf #c1]"
    c = chunk("c1", PAGE1)
    rec = ca.audit(answer, [c], allowed_version_ids={"v1"}, question="total for Parks and open spaces", table_record=record,
                   retrieved=[("c1", PAGE1)])
    assert "numeric_unsupported" not in codes(rec), rec["violations"]
    # a figure that is neither a label nor an operand is still caught on the same answer
    rec2 = ca.audit(answer + " It is 77 in total. ", [c], allowed_version_ids={"v1"}, question="total for Parks and open spaces",
                    table_record=record, retrieved=[("c1", PAGE1)])
    assert "numeric_unsupported" in codes(rec2) and "77" in rec2["checked"]["unsupported_figures"]


# ---------------------------------------------------------------- the typed value is never offered for a qualified answer
def _table_result(outcome_violations):
    return NS(answer="x", abstained=False, citations=[1], abstention_reason=None, index_coverage=None, scope_file_count=None, completeness=None,
              answer_checks={"violations": outcome_violations, "checked": {}},
              table_query={"status": "answered", "answer_status": "complete", "result": "232", "unit": "GBP thousands", "operands": [{"number": "232", "unit": "GBP thousands"}]},
              validation_warnings=[], ambiguity=None)


def test_a_typed_figure_is_published_only_for_a_complete_answer():
    assert status.ask_metadata(_table_result([])).get("resolved_value") == {"number": "232", "unit": "GBP thousands"}
    assert "resolved_value" not in status.ask_metadata(_table_result([{"code": "citation_irrelevant", "detail": "x"}]))
