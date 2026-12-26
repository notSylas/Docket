"""The flagged table path through the real `QueryService.ask`: real FTS5, LanceDB
and structured records, a scripted model."""

from __future__ import annotations

from tests.unit._plain import plain

import csv
import json
import re
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.models import EvidenceVersion, VersionStatus
from docket.knowledge.evidence.structure_store import delete_structures
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.prompts.query import TABLE_PLAN_SYSTEM_PROMPT
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.scope import QueryScope
from docket.intelligence.query.service import QueryService
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.question import check_plan

ORDERS = [
    ["Order", "Region", "Status", "Units", "Amount (GBP)"],
    ["O-1001", "North", "open", "5", "1,250.50"],
    ["O-1002", "North", "closed", "3", "300.25"],
    ["O-1003", "South", "closed", "0", "99.99"],
    ["O-1004", "South", "open", "7", "45.00"],
]


class Scripted(FakeInferenceGateway):
    """Answers planner calls with `plan`; every other call with a fixed text."""

    def __init__(self):
        super().__init__(canned_response="Ordinary answer.")
        self.plan: object = {"operation": "none"}

    def generate(self, *, system: str, prompt: str, **opts) -> str:
        self.generate_calls.append({"system": system, "prompt": prompt, **opts})
        if system == TABLE_PLAN_SYSTEM_PROMPT:
            if isinstance(self.plan, Exception):
                raise self.plan
            if callable(self.plan):
                return json.dumps(self.plan(prompt))
            return self.plan if isinstance(self.plan, str) else json.dumps(self.plan)
        return self.canned_response

    def planner_calls(self) -> list[dict]:
        return [c for c in self.generate_calls if c["system"] == TABLE_PLAN_SYSTEM_PROMPT]


def _write(path, rows) -> None:
    with open(path, "w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows(rows)


@pytest.fixture()
def fx(env: SimpleNamespace, monkeypatch, tmp_path):
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    _write(env.folder / "orders.csv", ORDERS)
    store = env.pipeline._evidence_manager.store

    def ingest() -> dict[str, str]:
        result = env.pipeline.run_ingestion_for_source(env.source.id)
        assert result.files_failed == 0
        with env.session_factory() as session:
            return {
                v.file_path.rsplit("/", 1)[-1]: v.id for v in session.execute(
                    select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()
            }

    gateway = Scripted()

    def service(**overrides) -> QueryService:
        settings = Settings(**{"table_query_enabled": True, "data_dir": tmp_path, **overrides})
        assert settings.evidence_store_path == store.root
        return QueryService(
            engine=env.session_factory.kw["bind"], table=env.vector.table, gateway=gateway,
            resolver=EvidenceResolver(env.session_factory), top_k=12, settings=settings,
        )

    versions = ingest()
    table = TableEngine(env.session_factory, store).records(versions.values())
    return SimpleNamespace(env=env, gw=gateway, service=service, ingest=ingest, versions=versions, store=store,
                           record=table[versions["orders.csv"]])


def f(column, value, op="eq"):
    return {"column": column, "op": op, "value": value}


def plan(operation="sum", table="T1", **rest):
    if operation == "sum" and "column" not in rest:
        rest["column"] = "Amount (GBP)"
    return {"operation": operation, "table": table, **rest}


def ask(fx, question, scope=None, mode=QueryMode.FAST, **settings):
    return fx.service(**settings).ask(question, mode=mode, scope=scope)


# -- answered ------------------------------------------------------------------------


def test_a_computed_answer_is_cited_recorded_and_not_written_by_the_model(fx):
    fx.gw.plan = plan(filters=[f("Region", "North")])
    result = ask(fx, "What is the total Amount (GBP) for the North region?")

    assert not result.abstained and result.table_query["status"] == "answered"
    assert "Sum of Amount (GBP) over 2 rows where Region is North: 1,550.75 GBP" in result.answer
    assert result.table_query["result"] == "1550.75" and result.table_query["verification"] == "verified"
    assert [o["original"] for o in result.table_query["operands"]] == ["1,250.50", "300.25"]
    assert [c["system"] for c in fx.gw.generate_calls] == [TABLE_PLAN_SYSTEM_PROMPT]  # no answering call
    assert result.citations and all(c.citation_label in result.answer for c in result.citations)
    resolved = EvidenceResolver(fx.env.session_factory).resolve_many([c.chunk_id for c in result.citations])
    assert all(any(v in e.text for e in resolved) for v in ("1,250.50", "300.25", "North"))
    assert {g.chunk_id for g in result.evidence_grants} == {c.chunk_id for c in result.citations}


def test_the_planner_sees_headings_and_samples_and_is_deterministic(fx):
    fx.gw.plan = plan("count", filters=[f("Status", "open")])
    ask(fx, "How many orders are open?")
    [call] = fx.gw.planner_calls()
    assert 'column "Amount (GBP)"' in call["prompt"] and '"North", "South"' in call["prompt"]
    assert call["options"]["temperature"] == 0.0 and call["think"] is False and all("operation" in branch["required"] for branch in call["format"]["oneOf"])
    assert "1,550.75" not in call["prompt"]


def test_multi_step_routing_uses_the_same_table_path(fx):
    fx.gw.plan = plan("difference", left={"filters": [f("Order", "O-1001")], "column": "Amount (GBP)"},
                      right={"filters": [f("Order", "O-1002")], "column": "Amount (GBP)"})
    result = ask(fx, "What is the difference between the amounts of O-1001 and O-1002?", mode=QueryMode.AGENT)
    assert result.table_query["result"] == "950.25" and result.mode == "agent"


def test_dollar_amounts_survive_answer_cleanup(fx):
    _write(fx.env.folder / "usd.csv", [["Part", "Price"], ["alpha", "$100"], ["beta", "$40"]])
    fx.ingest()
    fx.gw.plan = plan("difference", left={"filters": [f("Part", "alpha")], "column": "Price"},
                      right={"filters": [f("Part", "beta")], "column": "Price"})
    result = ask(fx, "What is the difference in Price between alpha and beta in usd.csv?")
    assert result.table_query["status"] == "answered", result.table_query
    assert "$100" in result.answer and "$40" in result.answer and "60 USD" in result.answer


# -- limitations and fallbacks ---------------------------------------------------------


def test_unreliable_data_is_a_stated_limitation_with_no_model_answer(fx):
    _write(fx.env.folder / "gaps.csv", [["Crate", "Mass"], ["c1", "4"], ["c2", ""]])
    fx.ingest()
    fx.gw.plan = plan(column="Mass")
    result = ask(fx, "What is the total Mass in gaps.csv?")
    assert result.abstained and result.abstention_reason == "INSUFFICIENT_SUPPORT"
    assert result.table_query["status"] == "limitation"
    assert result.table_query["refusal"]["code"] == "missing_values"
    assert "did not calculate" in result.answer and not result.citations
    assert len(fx.gw.generate_calls) == 1


@pytest.mark.parametrize(("question", "proposed", "code"), [
    ("What is the total Amount (GBP) for the North region?", plan(), "plan_mismatch"),  # condition dropped
    ("What is the total Amount (GBP)?", plan(filters=[f("Region", "North")]), "plan_mismatch"),  # made up
    ("What is the total Amount (GBP) for open orders in the North region?",
     plan(filters=[f("Region", "North")]), "plan_mismatch"),
    ("What is the total Amount (GBP) for orders not in the North region?",
     plan(filters=[f("Region", "North")]), "plan_mismatch"),
    ("What is the total Units of orders with Amount (GBP) over 100?",
     plan(column="Units", filters=[f("Amount (GBP)", "100")]), "plan_mismatch"),
    ("What is the total Units of orders with Amount (GBP) under 100?",
     plan(column="Units", filters=[f("Amount (GBP)", "100", "gt")]), "plan_mismatch"),
    ("What is the lowest Amount (GBP)?", plan("max", column="Amount (GBP)"), "plan_mismatch"),
    ("What is the average Units?", plan(column="Units"), "plan_mismatch"),
    ("What is the total Amount in USD?", plan(), "plan_mismatch"),
    ("What is the median Units?", plan("average", column="Units"), "unsupported"),
    ("What are the total Units in 2031?", plan(column="Units"), "plan_mismatch"),
    ("What is the total Amount (GBP)?", {"operation": "none"}, "unsupported"),
    ("What is the total Amount (GBP)?", "SELECT SUM(amount) FROM orders", "invalid_plan"),
    ("What is the total Amount (GBP)?", {**plan(), "result": "999"}, "invalid_plan"),
    ("What is the total Amount (GBP)?", plan(table="T9"), "unknown_table"),
    ("What is the total Price?", plan(column="Price"), "unknown_column"),
    ("What is the Amount (GBP) of order O-9999?",
     plan("lookup", filters=[f("Order", "O-9999")], columns=["Amount (GBP)"]), "no_matching_row"),
])
def test_a_doubtful_plan_falls_back_to_the_ordinary_answer(fx, question, proposed, code):
    fx.gw.plan = proposed
    result = ask(fx, question)
    if "order O-9999" in question:
        assert result.table_query["status"] == "limitation"
        assert result.table_query["refusal"]["code"] == "entity_unresolved"
        assert len(fx.gw.generate_calls) == 1
        return
    assert result.table_query["status"] == "fallback", result.table_query
    assert result.table_query["refusal"]["code"] == code
    assert "result" not in result.table_query and "Computed by Docket" not in result.answer
    assert len(fx.gw.generate_calls) >= 2  # the ordinary path answered


def test_a_planner_failure_never_fails_the_question(fx):
    fx.gw.plan = RuntimeError("model gone")
    result = ask(fx, "What is the total Amount (GBP)?")
    assert result.table_query["status"] == "fallback" and result.answer


def test_two_tables_that_could_answer_need_the_file_to_be_named(fx):
    _write(fx.env.folder / "returns.csv", [ORDERS[0], ["R-1", "North", "open", "1", "5.00"]])
    versions = fx.ingest()

    def picking(name):
        """A planner that chooses the table of file `name`."""
        def reply(prompt):
            return plan(table=re.search(rf'(T\d+): file "{name}"', prompt).group(1))
        return reply

    fx.gw.plan = picking("returns.csv")
    unclear = ask(fx, "What is the total Amount (GBP)?")
    assert unclear.table_query["refusal"]["code"] == "ambiguous_table" and unclear.abstained

    named = ask(fx, "What is the total Amount (GBP) in returns.csv?")
    assert named.table_query["status"] == "answered" and named.table_query["result"] == "5.00"
    assert named.table_query["table"]["evidence_version_id"] == versions["returns.csv"]

    fx.gw.plan = picking("orders.csv")  # the other file than the one named
    wrong = ask(fx, "What is the total Amount (GBP) in returns.csv?")
    assert wrong.table_query["status"] != "answered"


# -- scope, flags, compatibility ---------------------------------------------------------


def test_only_tables_inside_the_selected_scope_are_offered_or_computed(fx):
    _write(fx.env.folder / "secret.csv", [["Order", "Salary"], ["S-1", "90000"]])
    versions = fx.ingest()
    from docket.knowledge.sources.documents import document_id_for

    with fx.env.session_factory() as session:
        row = session.get(EvidenceVersion, versions["orders.csv"])
        selected = QueryScope.for_documents([document_id_for(row.source_id, row.file_path)])
    fx.gw.plan = plan(column="Salary")
    result = ask(fx, "What is the total Salary?", scope=selected)
    assert "secret.csv" not in fx.gw.planner_calls()[0]["prompt"]
    assert result.table_query["status"] == "fallback" and "90000" not in plain(result.answer).replace(",", "")

    fx.env.source_manager.deactivate_source(fx.env.source.id)
    before = len(fx.gw.planner_calls())
    gone = ask(fx, "What is the total Amount (GBP)?")
    assert gone.table_query is None and len(fx.gw.planner_calls()) == before


def test_off_by_default_and_off_changes_nothing(fx):
    assert Settings().table_query_enabled is False
    fx.gw.plan = plan()
    result = ask(fx, "What is the total Amount (GBP)?", table_query_enabled=False)
    assert result.table_query is None and not fx.gw.planner_calls()


def test_no_planner_call_without_a_structured_table_or_in_a_follow_up(fx):
    from docket.intelligence.query.conversation import ConversationTurn

    fx.service().ask("And the total?", mode=QueryMode.FAST,
                     history=[ConversationTurn(question="q", answer="a")])
    assert not fx.gw.planner_calls()

    delete_structures(fx.store, list(fx.versions.values()))
    result = ask(fx, "What is the total Amount (GBP)?")
    assert result.table_query is None and not fx.gw.planner_calls()


@pytest.mark.parametrize(("question", "proposed"), [
    ("What is the total Amount (GBP)?", plan()),
    ("How many orders are open?", plan("count", filters=[f("Status", "open")])),
    ("Which is the highest Amount (GBP)?", plan("max", column="Amount (GBP)")),
    ("How many orders have Units of at least 3?", plan("count", filters=[f("Units", "3", "gte")])),
    ("What are the total Units in the North region with status open?",
     plan(column="Units", filters=[f("Region", "North"), f("Status", "open")])),
    ("List the Order for rows with Status other than open.",
     plan("filter", filters=[f("Status", "open", "ne")], columns=["Order"])),
])
def test_faithful_plans_pass_the_question_checks(fx, question, proposed):
    table = fx.record["tables"][0]
    check_plan(parse_plan({**proposed, "table": table["id"]}), question, fx.record, table)


def test_checks_do_not_prove_a_plan_right(fx):
    """A known gap: the wrong column, with nothing in the words to show it."""
    table = fx.record["tables"][0]
    wrong = parse_plan(plan(table=table["id"], column="Units"))
    try:
        check_plan(wrong, "What is the total value of all orders?", fx.record, table)
    except Refusal:
        pytest.fail("if this is now detected, update the documented limitation")


# -- unsupported model-introduced filters (spreadsheet recovery closeout) ---------------------------------


@pytest.mark.parametrize(("question", "proposed"), [
    ("What is the total Amount (GBP) for the North region?", plan(filters=[f("Region", "North")])),
    ("What is the total Amount (GBP) for the north region?", plan(filters=[f("Region", "North")])),
    ("What is the total Amount (GBP) where Status is 'open'?", plan(filters=[f("Status", "open")])),
    ("What is the total Amount (GBP) for orders with Units above 4?",
     plan(filters=[f("Units", "4", "gt")])),
    ("What is the total Amount (GBP) of order O-1003?", plan(filters=[f("Order", "O-1003")])),
])
def test_filters_whose_values_are_in_the_question_pass_in_several_surface_forms(fx, question, proposed):
    table = fx.record["tables"][0]
    check_plan(parse_plan({**proposed, "table": table["id"]}), question, fx.record, table)


@pytest.mark.parametrize(("question", "proposed"), [
    ("What is the total Amount (GBP)?", plan(filters=[f("Order", "2024")])),  # a year nobody asked for
    ("What is the total Amount (GBP)?", plan(filters=[f("Region", "East")])),  # an entity nobody named
    ("What is the total Amount (GBP)?", plan(filters=[f("Units", "5", "gt")])),  # a threshold nobody set
    ("What is the total Amount (GBP) for the North region?",
     plan(filters=[f("Region", "North"), f("Order", "2024")])),  # one supported, one invented
])
def test_filters_the_question_does_not_support_are_refused(fx, question, proposed):
    table = fx.record["tables"][0]
    with pytest.raises(Refusal) as caught:
        check_plan(parse_plan({**proposed, "table": table["id"]}), question, fx.record, table)
    assert caught.value.code == "plan_mismatch"


def _midlands(fx):
    # The question names "Midlands": a filter value that is in the question, supported by its words, but no row has.
    return "What is the total Amount (GBP) for the Midlands region?", plan(filters=[f("Region", "Midlands")])


def test_a_calculation_whose_filters_match_no_row_is_refused_not_answered_from_text_when_recovering(fx):
    question, proposed = _midlands(fx)
    fx.gw.plan = proposed
    result = ask(fx, question, spreadsheet_recovery_enabled=True)
    assert result.abstained and result.table_query["status"] == "limitation"
    assert result.table_query["refusal"]["code"] == "unsupported_filter"
    assert result.table_query["refusal_before"]["code"] == "no_matching_row"
    assert "did not calculate" in result.answer and not result.citations
    assert len(fx.gw.generate_calls) == 1  # the ordinary text path was not asked


def test_without_recovery_the_unmatched_calculation_still_falls_back_as_before(fx):
    question, proposed = _midlands(fx)
    fx.gw.plan = proposed
    result = ask(fx, question)
    assert result.table_query["status"] == "fallback" and result.table_query["refusal"]["code"] == "no_matching_row"
    assert len(fx.gw.generate_calls) >= 2


def test_a_lookup_that_matches_no_row_is_not_answered_from_text_when_recovering(fx):
    fx.gw.plan = plan("lookup", filters=[f("Order", "O-9999")], columns=["Amount (GBP)"])
    result = ask(fx, "What is the Amount (GBP) of order O-9999?", spreadsheet_recovery_enabled=True)
    assert result.abstained and result.table_query["status"] == "limitation" and not result.citations
    assert result.table_query["refusal"]["code"] == "entity_unresolved"
    assert "does not establish" in result.answer and "has no row" not in result.answer
    assert len(fx.gw.generate_calls) == 1  # the ordinary text path was not asked


def test_absence_is_not_claimed_when_the_table_may_be_incomplete(fx, monkeypatch):
    from docket.intelligence.tables.engine import TableEngine
    from docket.intelligence.tables.errors import Refusal

    def unreliable(self, ctx, problem):
        raise Refusal("incomplete_data", "only the first pages of this PDF were read")

    monkeypatch.setattr(TableEngine, "_require_whole_table", unreliable)
    fx.gw.plan = plan("lookup", filters=[f("Order", "O-9999")], columns=["Amount (GBP)"])
    result = ask(fx, "What is the Amount (GBP) of order O-9999?", spreadsheet_recovery_enabled=True)
    assert result.abstained and result.table_query["refusal"]["code"] == "entity_unresolved"
    assert "does not establish" in result.answer and "has no row" not in result.answer
    assert "no row matching" not in result.answer and len(fx.gw.generate_calls) == 1


def test_terminal_integrity_refusals_stay_terminal_when_recovering(fx):
    _write(fx.env.folder / "gaps2.csv", [["Crate", "Mass"], ["c1", "4"], ["c2", ""]])
    fx.ingest()
    fx.gw.plan = plan(column="Mass")
    result = ask(fx, "What is the total Mass in gaps2.csv?", spreadsheet_recovery_enabled=True)
    assert result.table_query["status"] == "limitation" and result.table_query["refusal"]["code"] == "missing_values"
    assert result.abstained and len(fx.gw.generate_calls) == 1


def test_an_unbound_entity_is_terminal_even_without_recovery(fx):
    fx.gw.plan = plan("lookup", filters=[f("Order", "O-9999")], columns=["Amount (GBP)"])
    result = ask(fx, "What is the Amount (GBP) of order O-9999?")
    assert result.abstained and result.table_query["refusal"]["code"] == "entity_unresolved"
    assert len(fx.gw.generate_calls) == 1


def test_an_unresolved_entity_plan_is_terminal_when_recovering(fx):
    fx.gw.plan = {"operation": "none"}
    result = ask(fx, "What is the Amount (GBP) of order O-1?", spreadsheet_recovery_enabled=True)
    assert result.abstained and result.table_query["refusal"]["code"] == "entity_unresolved"
    assert len(fx.gw.generate_calls) == 1


def test_the_guard_does_not_touch_a_calculation_that_matches_rows_or_other_refusals(fx):
    fx.gw.plan = plan(filters=[f("Region", "North")])
    ok = ask(fx, "What is the total Amount (GBP) for the North region?", spreadsheet_recovery_enabled=True)
    assert ok.table_query["status"] == "answered" and ok.table_query["result"] == "1550.75"
    fx.gw.plan = plan()  # condition dropped: still a plan_mismatch fallback, unchanged
    dropped = ask(fx, "What is the total Amount (GBP) for the North region?", spreadsheet_recovery_enabled=True)
    assert dropped.table_query["refusal"]["code"] == "plan_mismatch"


def test_integrity_limitations_still_win_when_recovering(fx):
    _write(fx.env.folder / "gaps.csv", [["Crate", "Mass"], ["c1", "4"], ["c2", ""]])
    fx.ingest()
    fx.gw.plan = plan(column="Mass")
    result = ask(fx, "What is the total Mass in gaps.csv?", spreadsheet_recovery_enabled=True)
    assert result.table_query["refusal"]["code"] == "missing_values" and result.abstained


# -- the numerical execution contract (recovery on) ---------------------------------------------------------------


def _only_the_planner_called(fx):
    assert [c["system"] for c in fx.gw.generate_calls] == [TABLE_PLAN_SYSTEM_PROMPT]


def test_a_computed_answer_records_the_computed_class(fx):
    fx.gw.plan = plan(filters=[f("Region", "North")])
    result = ask(fx, "What is the total Amount (GBP) for the North region?", spreadsheet_recovery_enabled=True)
    assert result.table_query["contract"]["class"] == "computed"


@pytest.mark.parametrize(("question", "proposed", "cls"), [
    ("What is the total Amount (GBP)?", {"operation": "none"}, "unresolved_intent"),
    ("What is the total Amount (GBP) for the North region?", plan(), "invalid_plan"),  # condition dropped
    ("How many orders are open?", plan("count", filters=[f("Status", "pending")]), "invalid_plan"),  # invented value
    ("What is the median Units?", plan("average", column="Units"), "unresolved_intent"),
    ("What is the total Price?", plan(column="Price"), "invalid_plan"),
])
def test_a_failed_numeric_question_is_a_limitation_with_no_generation_call_not_a_text_fallback(
    fx, question, proposed, cls
):
    fx.gw.plan = proposed
    result = ask(fx, question, spreadsheet_recovery_enabled=True)
    assert result.abstained and result.table_query["status"] == "limitation" and not result.citations
    assert result.table_query["contract"]["class"] == cls and result.table_query["contract"]["final"] is True
    assert "could not be completed" in result.answer and "No figure is given." in result.answer
    _only_the_planner_called(fx)


def test_a_failed_lookup_of_a_numeric_column_is_final_but_a_text_column_still_falls_back(fx):
    fx.gw.plan = plan("lookup", filters=[f("Order", "O-1002")], columns=["Amount (GBP)"])  # asked about O-1001
    numeric = ask(fx, "What is the Amount (GBP) of order O-1001?", spreadsheet_recovery_enabled=True)
    assert numeric.abstained and numeric.table_query["refusal"]["code"] == "entity_mismatch"
    _only_the_planner_called(fx)

    fx.gw.generate_calls.clear()
    fx.gw.plan = plan("lookup", filters=[f("Order", "O-1002")], columns=["Region"])
    text = ask(fx, "What is the Region of order O-1001?", spreadsheet_recovery_enabled=True)
    assert text.abstained and text.table_query["refusal"]["code"] == "entity_mismatch"
    assert len(fx.gw.generate_calls) == 1


def test_a_prose_question_that_merely_contains_numbers_still_falls_through_to_text(fx):
    fx.gw.plan = {"operation": "none"}
    result = ask(fx, "What does section 8 say after 30 days?", spreadsheet_recovery_enabled=True)
    assert result.table_query["status"] == "fallback" and result.table_query["contract"]["class"] == "prose_fact"
    assert len(fx.gw.generate_calls) >= 2


def test_a_numeric_planner_failure_is_a_limitation_when_the_contract_is_on(fx):
    fx.gw.plan = RuntimeError("model gone")
    result = ask(fx, "What is the total Amount (GBP)?", spreadsheet_recovery_enabled=True)
    assert result.abstained and result.table_query["contract"]["class"] == "invalid_plan"


def test_damaged_and_unmatched_data_have_their_own_classes(fx):
    _write(fx.env.folder / "gaps3.csv", [["Crate", "Mass"], ["c1", "4"], ["c2", ""]])
    fx.ingest()
    # plan against whichever label gaps3.csv is offered under: fake-embedding retrieval order is not what is tested here
    fx.gw.plan = lambda prompt: plan(column="Mass", table=re.search(r'(T\d+): file "gaps3\.csv"', prompt).group(1))
    damaged = ask(fx, "What is the total Mass in gaps3.csv?", spreadsheet_recovery_enabled=True)
    assert damaged.table_query["contract"]["class"] == "damaged_source"
    question, proposed = _midlands(fx)
    fx.gw.plan = proposed
    unmatched = ask(fx, question, spreadsheet_recovery_enabled=True)
    assert unmatched.table_query["contract"]["class"] == "no_matching_record"
    fx.gw.plan = plan("sum", column="Units", filters=[f("Region", "North")])


def test_the_contract_is_off_without_recovery_or_the_unified_route(fx):
    fx.gw.plan = {"operation": "none"}
    result = ask(fx, "What is the total Amount (GBP)?")
    assert result.table_query["status"] == "fallback" and len(fx.gw.generate_calls) >= 2


# -- several named rows: the `in` filter (complete or refused) ---------------------------------------------------------


def _in(column, *values):
    return {"column": column, "op": "in", "values": list(values)}


def test_a_sum_over_several_named_rows_is_exact_cited_and_lists_every_operand(fx):
    fx.gw.plan = plan(column="Units", filters=[_in("Order", "O-1001", "O-1002", "O-1004")])
    result = ask(fx, "What are the total Units of orders O-1001, O-1002 and O-1004?", spreadsheet_recovery_enabled=True)
    assert not result.abstained and result.table_query["status"] == "answered"
    assert result.table_query["result"] == "15"
    assert [o["original"] for o in result.table_query["operands"]] == ["5", "3", "7"]
    assert "Order is one of O-1001, O-1002, O-1004" in result.answer and "Values used:" in result.answer
    assert result.answer.count("[orders.csv") >= 3 and result.table_query["contract"]["class"] == "computed"
    _only_the_planner_called(fx)


def test_an_in_filter_is_combined_with_other_filters_and_other_operations(fx):
    fx.gw.plan = plan("average", column="Units", filters=[_in("Order", "O-1001", "O-1002"), f("Region", "North")])
    result = ask(fx, "What is the average Units of orders O-1001 and O-1002 in the North region?")
    assert result.table_query["result"] == "4"
    fx.gw.plan = plan("count", filters=[_in("Order", "O-1001", "O-1004"), f("Status", "open")])
    result = ask(fx, "How many of orders O-1001 and O-1004 have Status open?")
    assert result.table_query["result"] == "2"
    # a listed row that fails another filter is a missing row, not silently dropped
    fx.gw.plan = plan("count", filters=[_in("Order", "O-1001", "O-1003"), f("Status", "open")])
    result = ask(fx, "How many of orders O-1001 and O-1003 have Status open?", spreadsheet_recovery_enabled=True)
    assert result.abstained and result.table_query["refusal"]["code"] == "incomplete_data"


def test_an_in_filter_never_gives_a_partial_sum(fx):
    # O-1009 is named in the question and the plan but is not in the table: refuse, never 15 - 7.
    fx.gw.plan = plan(column="Units", filters=[_in("Order", "O-1001", "O-1002", "O-1009")])
    result = ask(fx, "What are the total Units of orders O-1001, O-1002 and O-1009?", spreadsheet_recovery_enabled=True)
    assert result.abstained and result.table_query["status"] == "limitation"
    assert result.table_query["refusal"]["code"] == "incomplete_data" and "O-1009" in result.answer
    assert not result.table_query.get("result")
    _only_the_planner_called(fx)


def test_an_in_value_that_matches_several_rows_is_ambiguous_not_summed(fx):
    fx.gw.plan = plan(column="Units", filters=[_in("Region", "North", "South")])
    result = ask(fx, "What are the total Units for the North and South regions?", spreadsheet_recovery_enabled=True)
    assert result.abstained and result.table_query["refusal"]["code"] == "ambiguous_row"


def test_an_in_value_not_in_the_question_is_refused(fx):
    fx.gw.plan = plan(column="Units", filters=[_in("Order", "O-1001", "O-1002")])
    result = ask(fx, "What are the total Units of order O-1001 and the others?", spreadsheet_recovery_enabled=True)
    assert result.abstained and result.table_query["contract"]["class"] == "invalid_plan"


@pytest.mark.parametrize("bad", [
    {"operation": "sum", "table": "T1", "column": "Units", "filters": [{"column": "Order", "op": "in", "value": "O-1001"}]},
    {"operation": "sum", "table": "T1", "column": "Units", "filters": [_in("Order", "O-1001")]},  # one value
    {"operation": "sum", "table": "T1", "column": "Units", "filters": [_in("Order", "O-1001", "o-1001")]},  # repeated
    {"operation": "sum", "table": "T1", "column": "Units", "filters": [
        {"column": "Order", "op": "eq", "values": ["a", "b"]}]},
    {"operation": "lookup", "table": "T1", "columns": ["Units"], "filters": [_in("Order", "O-1001", "O-1002")]},
    {"operation": "difference", "table": "T1", "left": {"column": "Units", "filters": [_in("Order", "a", "b")]},
     "right": {"column": "Units", "filters": [f("Order", "O-1001")]}},
    {"operation": "sum", "table": "T1", "column": "Units", "filters": [_in("Order", "a", "b"), _in("Region", "c", "d")]},
])
def test_malformed_in_filters_do_not_parse(bad):
    with pytest.raises(Refusal) as caught:
        parse_plan(bad)
    assert caught.value.code == "invalid_plan"


def test_a_year_section_label_is_grounded_by_the_question_year():
    from docket.intelligence.tables.question import _grounded, _words
    q = "What was net generation in January, February and March of 2025 combined?"
    for value in ("Year 2025 / January", "Year 2025 / March"):
        assert _grounded(value, q.lower(), _words(q), set())
    assert not _grounded("Year 2024 / January", q.lower(), _words(q), set())
    assert not _grounded("Year 2025 / April", q.lower(), _words(q), set())


# -- structural grounding of stored label prefixes, through the real ask -------------------------------------------

SAVING = [
    ["Line", "Jan.", "Feb."],
    ["Personal income", "23,560.0", "23,626.3"],
    ["Less: Personal outlays", "22,729.9", "22,800.0"],
    ["Equals: Personal saving", "830.1", "826.3"],
]


def test_a_row_stored_with_an_accounting_prefix_is_answered_through_ask_with_its_label_kept(fx):
    _write(fx.env.folder / "saving.csv", SAVING)
    fx.ingest()
    question = "In saving.csv, what was personal saving in Jan.?"
    for written in ("Equals: Personal saving", "Personal saving"):
        fx.gw.generate_calls.clear()
        fx.gw.plan = plan("lookup", filters=[f("Line", written)], columns=["Jan."])
        result = ask(fx, question)
        assert result.table_query["status"] == "answered", result.answer
        assert [o["original"] for o in result.table_query["operands"]] == ["830.1"]
        assert "Equals: Personal saving" in result.answer and "[saving.csv" in result.answer  # stored label kept
        _only_the_planner_called(fx)

    for bad in (f("Line", "Equals: Total income"), f("Line", "Less: Personal saving")):  # invented / wrong marker
        fx.gw.plan = plan("lookup", filters=[bad], columns=["Jan."])
        result = ask(fx, question)
        assert result.abstained and result.table_query["status"] != "answered"
        assert "830.1" not in plain(result.answer)


def test_a_prefix_relaxation_never_reaches_a_table_outside_the_selected_scope(fx):
    _write(fx.env.folder / "saving.csv", SAVING)
    versions = fx.ingest()
    from docket.knowledge.sources.documents import document_id_for

    with fx.env.session_factory() as session:
        row = session.get(EvidenceVersion, versions["orders.csv"])
        selected = QueryScope.for_documents([document_id_for(row.source_id, row.file_path)])
    fx.gw.plan = plan("lookup", filters=[f("Line", "Equals: Personal saving")], columns=["Jan."])
    result = ask(fx, "What was personal saving in Jan.?", scope=selected)
    assert "saving.csv" not in fx.gw.planner_calls()[0]["prompt"]
    assert result.table_query["status"] != "answered" and "830.1" not in plain(result.answer)
