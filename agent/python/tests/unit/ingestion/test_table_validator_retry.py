"""Validator-authoritative single re-plan (flag `table_validator_retry`). Real engine over a scratch CSV, scripted planner, no model.
Every acceptance has a refusing counterpart; each planner call is counted."""

from __future__ import annotations

import csv
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.models import EvidenceVersion, VersionStatus
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.query import TableQuery, retry_feedback_for, TableOutcome

BUDGET = [["Category", "Year 1", "Year 2", "Year 3"], ["Personnel", "50", "60", "70"], ["Equipment", "20", "10", "5"],
          ["Travel", "3", "4", "5"], ["Consumables", "1", "2", "3"]]
Q_TOTAL = "What is the total direct cost of the project over all three years?"
INVENTED = {"operation": "sum", "table": "T1", "column": "Year 1",
            "filters": [{"column": "Category", "op": "eq", "value": v} for v in ("Personnel", "Equipment", "Travel", "Consumables")]}
NONE_NEEDED = {"operation": "sum", "table": "T1", "column": "Year 1", "filters": []}


class Scripted:
    """Planner returning the scripted replies in order; every call is recorded (this is the generation count)."""
    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []

    def generate(self, *, system, prompt, **_):
        self.prompts.append(prompt)
        return json.dumps(self.replies[min(len(self.prompts), len(self.replies)) - 1])


@pytest.fixture()
def lib(env: SimpleNamespace, monkeypatch):
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    with open(env.folder / "budget.csv", "w", newline="", encoding="utf-8") as out:
        csv.writer(out).writerows(BUDGET)
    assert env.pipeline.run_ingestion_for_source(env.source.id).files_failed == 0
    with env.session_factory() as session:
        ids = {v.file_path.rsplit("/", 1)[-1]: v.id for v in session.execute(
            select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    return SimpleNamespace(ids=ids, engine=TableEngine(env.session_factory, env.pipeline._evidence_manager.store))


def run(lib, question, planner, *, retry):
    allowed = [lib.ids["budget.csv"]]
    chunks = [p for r in lib.engine.records(allowed).values() for t in r["tables"] for row in t["rows"] for p in row["passages"]]
    return TableQuery(lib.engine, planner, wide_superlatives=True, refuse_unmatched_filters=True, numeric_contract=True,
                      source_grounding=True, recovery=True, validator_retry=retry).run(question, allowed, chunks, [])


def test_without_the_flag_the_invented_filters_are_a_single_safe_refusal(lib):
    planner = Scripted(INVENTED, NONE_NEEDED)
    out = run(lib, Q_TOTAL, planner, retry=False)
    assert out.status == "limitation" and out.record["refusal"]["code"] == "plan_mismatch"
    assert len(planner.prompts) == 1 and "validator_retry" not in out.record


def test_one_retry_with_the_validator_reason_recovers_the_total(lib):
    planner = Scripted(INVENTED, NONE_NEEDED)
    out = run(lib, Q_TOTAL, planner, retry=True)
    assert out.status == "answered", out.record.get("refusal")
    assert len(planner.prompts) == 2
    assert "rejected by the validator" in planner.prompts[1] and "'Personnel'" in planner.prompts[1] and "Category" in planner.prompts[1]
    assert "rejected" not in planner.prompts[0]
    assert out.record["validator_retry"]["generations"] == 1
    assert out.record["validator_retry"]["first_refusal"]["code"] == "plan_mismatch"
    assert ": 233 " in out.answer  # 74 + 76 + 83, all three year columns over all four rows, exact


def test_the_second_plan_is_validated_again_and_the_original_refusal_stands(lib):
    planner = Scripted(INVENTED, INVENTED)
    out = run(lib, Q_TOTAL, planner, retry=True)
    assert out.status == "limitation" and out.record["refusal"]["code"] == "plan_mismatch"
    assert len(planner.prompts) == 2  # never a third
    assert out.record["validator_retry"]["outcome"] == "limitation"


def test_a_question_that_names_the_values_is_not_retried(lib):
    planner = Scripted({**INVENTED, "filters": INVENTED["filters"][:1]}, NONE_NEEDED)
    out = run(lib, "What is the total Personnel cost in Year 1?", planner, retry=True)
    assert len(planner.prompts) == 1 and out.status == "answered"


def test_other_refusals_are_terminal_and_never_retried(lib):
    planner = Scripted({"operation": "sum", "table": "T1", "column": "Nope", "filters": []}, NONE_NEEDED)
    out = run(lib, Q_TOTAL, planner, retry=True)
    assert len(planner.prompts) == 1 and "validator_retry" not in out.record


@pytest.mark.parametrize("record", [
    {"refusal": {"code": "no_matching_row", "message": "x"}},
    {"refusal": {"code": "plan_mismatch", "message": "the question asks for an average"}},  # no ungrounded values
    {"refusal": {"code": "plan_mismatch", "message": "m", "ungrounded": ["C", "v", "eq"], "period_status": "ambiguous"}},
    {"refusal": {"code": "plan_mismatch", "message": "m", "ungrounded": ["C", "v", "eq"]}, "validator_retry": {}},
])
def test_ineligible_outcomes_give_no_feedback(record):
    assert retry_feedback_for(TableOutcome("limitation", record)) is None
    assert retry_feedback_for(TableOutcome("answered", {"refusal": {"code": "plan_mismatch", "ungrounded": ["C", "v", "eq"]}})) is None
