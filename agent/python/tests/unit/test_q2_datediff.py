"""Q2 (deterministic, not yet model-verified): the number of days between two printed dates is verified by exact recomputation; wrong
counts, unprinted dates, dates not shown in the answer and other units are never accepted."""

from __future__ import annotations

from decimal import Decimal

import pytest

from docket.intelligence.query import datediff, derivation

PASSAGE = ("Flood barrier west was completed on 3 February 2025. The Riverside footbridge is expected to open to the public on "
           "12 September 2025.")
Q = "How many days after Flood barrier west was completed is the Riverside footbridge due to open?"
GOOD = "Flood barrier west was completed on 3 February 2025 and the footbridge opens on 12 September 2025, which is 221 days later."


def test_exact_day_count_is_recomputed():
    # 3 Feb -> 12 Sep 2025: 25 (Feb) + 31 + 30 + 31 + 30 + 31 + 31 + 31 + 12 = 221
    assert datediff.verify_day_count(Decimal(221), GOOD, [PASSAGE], Q) == {"from": "2025-02-03", "to": "2025-09-12", "days": 221}


def test_off_by_one_is_rejected():
    for wrong in (220, 222):
        assert datediff.verify_day_count(Decimal(wrong), GOOD.replace("221", str(wrong)), [PASSAGE], Q) is None


def test_date_not_printed_in_a_cited_passage_is_rejected():
    claims = "It was completed on 3 February 2025 and opens on 14 September 2025, 223 days later."
    assert datediff.verify_day_count(Decimal(223), claims, [PASSAGE], Q) is None


def test_dates_not_written_in_the_answer_are_rejected():
    assert datediff.verify_day_count(Decimal(221), "The footbridge opens 221 days after completion.", [PASSAGE], Q) is None


def test_other_units_and_non_integers_are_rejected():
    assert datediff.verify_day_count(Decimal(221), GOOD.replace("221 days", "221 weeks"), [PASSAGE], Q) is None
    assert datediff.verify_day_count(Decimal("221.5"), GOOD.replace("221 days", "221.5 days"), [PASSAGE], Q) is None
    assert datediff.verify_day_count(Decimal(-221), GOOD.replace("221 days", "-221 days"), [PASSAGE], Q) is None


def test_month_first_and_iso_dates_are_read():
    assert datediff.dates_in("on February 3, 2025 and 2025-09-12") == {datediff.date(2025, 2, 3), datediff.date(2025, 9, 12)}
    assert datediff.dates_in("31 February 2025") == set()


def test_verify_accepts_the_day_count_and_records_its_dates():
    out = derivation.verify({Decimal(221)}, answer_lines=[GOOD], passage_texts=[PASSAGE], question=Q,
                            supported={Decimal(3), Decimal(2025), Decimal(12)}, asked=set())
    assert Decimal(221) in out.verified and out.verified[Decimal(221)].op == "date_diff"
    assert out.verified[Decimal(221)].note == "2025-02-03 to 2025-09-12"


def test_verify_still_rejects_a_wrong_day_count():
    out = derivation.verify({Decimal(230)}, answer_lines=[GOOD.replace("221", "230")], passage_texts=[PASSAGE], question=Q,
                            supported={Decimal(3), Decimal(2025), Decimal(12)}, asked=set())
    assert Decimal(230) not in out.verified


# ---- through the citation audit (the production path) --------------------------------------------------------------------
from types import SimpleNamespace

from docket.intelligence.query import citation_audit


def _audit(answer):
    p = SimpleNamespace(text=PASSAGE, source_display_name="cap.pdf", citation_label="[cap.pdf #c1]", chunk_id="c1", evidence_version_id="e", heading="h", location="p1")
    return citation_audit.audit(answer, [p], allowed_version_ids=None, question=Q, retrieved=[("c1", PASSAGE)])


def test_audit_accepts_the_exact_day_count_and_rejects_a_wrong_one():
    good = _audit("Flood barrier west was completed on 3 February 2025 [cap.pdf #c1] and the footbridge is due to open on 12 September 2025 [cap.pdf #c1], which is 221 days later.")
    assert not [v for v in good["violations"] if v["code"] == "numeric_unsupported"], good["violations"]
    bad = _audit("Flood barrier west was completed on 3 February 2025 [cap.pdf #c1] and the footbridge is due to open on 12 September 2025 [cap.pdf #c1], which is 228 days later.")
    assert any(v["code"] == "numeric_unsupported" for v in bad["violations"])


# -- TV10 routing: no plan, the engaged table has no date column, the question asks a day span -> prose may answer
from types import SimpleNamespace

from docket.intelligence.query.datediff import asks_day_span, holds_dates
from docket.intelligence.query.service import QueryService


def _table(columns, *rows):
    return {"columns": [{"name": c} for c in columns], "rows": [{"cells": [{"value": v} for v in r]} for r in rows]}


BUDGET = _table(["Project", "Budget", "Spend to date"], ["Harbour wall", "1,200", "900"])
DATED = _table(["Project", "Completion date"], ["Harbour wall", "3 May 2024"])
UNNAMED_DATES = _table(["Project", "Status"], ["Harbour wall", "Mar 2024"])
SPAN = "How many days after the Harbour wall was completed is the Quay bridge due to open?"


@pytest.mark.parametrize("question,expected", [
    (SPAN, True),
    ("How many calendar days elapsed between the Harbour wall completion and the Quay bridge opening?", True),
    ("What is the number of days from the order to the delivery?", True),
    ("How many days of written notice does the agreement require?", False),
    ("What is the total number of days lost between April and June?", False),
    ("How much did spending change after the revision?", False),
])
def test_day_span_questions_are_recognised(question, expected):
    assert asks_day_span(question) is expected


def test_a_table_holds_dates_by_heading_or_by_cell():
    assert not holds_dates(BUDGET)
    assert holds_dates(DATED)
    assert holds_dates(UNNAMED_DATES)
    assert holds_dates(_table(["Item", "When"], ["A", "2024-05-03"]))
    assert holds_dates(_table(["Item", "When"], ["A", "03/05/2024"]))


def _service(monkeypatch, tables):
    from docket.intelligence.query import service as module

    monkeypatch.setattr(module, "load_structure", lambda *a: {"tables": tables})
    monkeypatch.setattr(module, "ContentAddressedStore", lambda path: None)
    svc = QueryService.__new__(QueryService)
    svc._settings = SimpleNamespace(table_period_binding=True, evidence_store_path="/nonexistent")
    passage = SimpleNamespace(evidence_version_id="v1", source_display_name="programme.pdf",
                              text="The Harbour wall was completed on 3 May 2024. The Quay bridge is due to open in days to come.")
    svc._resolver = SimpleNamespace(resolve_many=lambda ids: [passage])
    return svc


def _prose(svc, question=SPAN, category="not_applicable"):
    record = {"contract": {"class": "unresolved_intent", "engaged": True}, "refusal": {"code": "unsupported", "category": category}}
    return svc._prose_instead(question, record, [SimpleNamespace(chunk_id="c1")], ["v1"])


def test_a_day_span_falls_back_to_prose_when_the_engaged_table_has_no_dates(monkeypatch):
    assert _prose(_service(monkeypatch, [BUDGET])) == ["v1"]


def test_a_day_span_stays_refused_when_the_engaged_table_holds_dates(monkeypatch):
    assert _prose(_service(monkeypatch, [DATED])) is None
    assert _prose(_service(monkeypatch, [BUDGET, DATED])) is None


def test_other_computed_questions_and_other_refusals_are_unchanged(monkeypatch):
    svc = _service(monkeypatch, [BUDGET])
    assert _prose(svc, "What is the Harbour wall budget after the Quay bridge change?") is None
    assert _prose(svc, category="ambiguous_entity") is None
