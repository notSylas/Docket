"""INT-01B: inference preflight, ledger resolution, requested combinations, and the prose-fallback contract (invented data)."""
import sys
from decimal import Decimal
from types import ModuleType, SimpleNamespace

import pytest
from pydantic import ValidationError

from docket.core.config import Settings
from docket.inference.providers import gateway, preflight
from docket.intelligence.query import unified
from docket.intelligence.query.service import QueryService
from docket.intelligence.tables import combine
from docket.intelligence.tables.errors import Refusal

GOOD = SimpleNamespace(gen_model="m1:7b", embed_model="e1")


# ---- configuration is refused before a request is sent -----------------------------------------------------------------
@pytest.mark.parametrize("value", ["null", "NULL", "none", "two words", "undefined"])
def test_settings_refuse_a_placeholder_model_id(value):
    with pytest.raises(ValidationError):
        Settings(gen_model=value)
    with pytest.raises(ValidationError):
        Settings(embed_model=value)


def test_a_blank_model_id_is_no_value_and_the_default_stands(monkeypatch):
    assert Settings(gen_model="  ").gen_model == "qwen3.5:9b-q4_K_M"
    monkeypatch.setenv("DOCKET_GEN_MODEL", "")
    assert Settings(_env_file=None).gen_model == "qwen3.5:9b-q4_K_M"


def test_environment_null_is_refused_and_a_real_id_wins_over_the_default(monkeypatch):
    monkeypatch.setenv("DOCKET_GEN_MODEL", "null")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)
    monkeypatch.setenv("DOCKET_GEN_MODEL", "other:3b")
    assert Settings(_env_file=None).gen_model == "other:3b"
    monkeypatch.delenv("DOCKET_GEN_MODEL")
    assert Settings(_env_file=None).gen_model == "qwen3.5:9b-q4_K_M"


def test_gateway_never_sends_a_request_for_a_null_model(monkeypatch):
    sent = []
    monkeypatch.setattr(gateway._ollama, "generate", lambda **k: sent.append(k))
    monkeypatch.setattr(gateway._ollama, "embed", lambda **k: sent.append(k))
    g = gateway.OllamaGateway.__new__(gateway.OllamaGateway)
    g.gen_model, g.embed_model, g._think_unsupported = "null", "null", set()
    with pytest.raises(gateway.InferenceConfigError):
        g.generate(system="s", prompt="p")
    with pytest.raises(gateway.InferenceConfigError):
        list(g.generate_stream(system="s", prompt="p"))
    with pytest.raises(gateway.InferenceConfigError):
        g.embed_batch(["x"])
    assert sent == []


def codes(report):
    return {p["code"] for p in report.problems}


def test_preflight_names_a_missing_model_without_probing():
    report = preflight.check(SimpleNamespace(gen_model=None, embed_model="e"), probe=False, environ={}, require_canonical_ledger=False)
    assert "model_not_configured" in codes(report) and not report.ok


def test_preflight_provider_and_model_availability(monkeypatch):
    env = {"OLLAMA_HOST": "127.0.0.1:1"}
    monkeypatch.setattr(preflight, "provider_models", lambda host, timeout=3.0: (_ for _ in ()).throw(OSError("refused")))
    assert "provider_unreachable" in codes(preflight.check(GOOD, environ=env, require_canonical_ledger=False))
    monkeypatch.setattr(preflight, "provider_models", lambda host, timeout=3.0: ["m1:7b", "other"])
    assert codes(preflight.check(GOOD, environ=env, require_canonical_ledger=False)) == {"model_unavailable"}
    monkeypatch.setattr(preflight, "provider_models", lambda host, timeout=3.0: ["m1:7b", "e1:latest"])
    assert preflight.check(GOOD, environ=env, require_canonical_ledger=False).ok
    with pytest.raises(preflight.PreflightError):
        preflight.require(SimpleNamespace(gen_model="nope", embed_model="e1"), environ=env, require_canonical_ledger=False)


def fake_ledger(monkeypatch, where):
    module = ModuleType("ledger")
    module.__file__ = str(where)
    monkeypatch.setitem(sys.modules, "ledger", module)


def test_a_historical_ledger_implementation_or_destination_is_refused(monkeypatch, tmp_path):
    root = preflight.repo_root()
    assert root is not None
    fake_ledger(monkeypatch, tmp_path / "ledger.py")
    assert "historical_ledger_implementation" in codes(preflight.check(GOOD, probe=False, environ={}))
    fake_ledger(monkeypatch, root / "scripts" / "alpha" / "ledger.py")
    assert preflight.check(GOOD, probe=False, environ={}).ok
    bad = {"ALPHA_GEN_LOG": str(tmp_path / "inference-ledger.jsonl")}
    assert "historical_ledger_destination" in codes(preflight.check(GOOD, probe=False, environ=bad))
    named = {"ALPHA_GEN_LOG": str(tmp_path / "mine.jsonl")}
    assert preflight.check(GOOD, probe=False, environ=named).ok  # another named ledger is allowed and reported


# ---- a requested combination is computed or refused, never reported as operands ---------------------------------------
def part(value, table="t1", unit=None, column="Amount"):
    plan = SimpleNamespace(operation="sum", column=column, filters=[])
    return SimpleNamespace(operation="sum", value=Decimal(value), unit=unit, operands=[], table={"table_id": table}, plan=plan,
                           to_record=lambda: {})


@pytest.mark.parametrize("physical", [False, True])
def test_unitless_figures_of_one_measure_in_one_table_share_its_unit(physical):
    out = combine.combine_results("difference", "difference", [part(10), part(4)], physical=physical)
    assert out.unmet is None and out.value == Decimal(6)
    out = combine.combine_results("percent_change", "change", [part(100), part(125)], physical=physical)
    assert out.unmet is None and out.value == Decimal(25)


def test_a_ratio_of_unitless_figures_is_still_refused_in_physical_mode():
    with pytest.raises(Refusal):
        combine.align("ratio", None, None, same_table=True, physical=True)


def test_a_requested_combination_that_cannot_be_computed_is_marked_in_the_record():
    out = combine.combine_results("difference", "difference", [part(10, "a"), part(4, "b")], physical=True)
    record = out.to_record()
    assert record["combination_computed"] is False and record["combination_unmet"]["code"] == "incompatible_units"
    assert "combination_computed" not in combine.combine_results("difference", "d", [part(10), part(4)]).to_record()


@pytest.mark.parametrize("physical", [False, True])
def test_sitting_in_one_table_does_not_make_two_different_measures_share_a_unit(physical):
    out = combine.combine_results("difference", "d", [part(10, column="Units sold"), part(4, column="Revenue")], physical=physical)
    assert out.unmet and out.unmet[0] == "incompatible_units" and out.kind == "report"


def test_columns_that_differ_only_by_their_period_are_one_measure():
    out = combine.combine_results("difference", "d", [part(10, column="Q1 Revenue"), part(4, column="Q2 Revenue")])
    assert out.unmet is None and out.value == Decimal(6)


def test_unitless_figures_of_different_tables_are_not_combined_and_say_so():
    out = combine.combine_results("difference", "difference", [part(10, "a"), part(4, "b")], physical=True)
    assert out.unmet and out.unmet[0] == "incompatible_units" and out.kind == "report"


def test_a_stated_unit_against_none_is_not_combined():
    out = combine.combine_results("difference", "difference", [part(10, unit="USD"), part(4)], physical=False)
    assert out.unmet and out.unmet[0] == "incompatible_units"


# ---- prose fallback contract ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("question,computed", [
    ("What is the total fee after the annual increase?", True),
    ("What is the revised budget?", True),
    ("How many days of written notice does the Orchid agreement require?", False),
    ("Who signs the Orchid agreement?", False),
])
def test_questions_that_build_a_figure_are_marked(question, computed):
    assert unified.asks_for_computed_figure(question) is computed


def service(tables=False):
    svc = QueryService.__new__(QueryService)
    svc._settings = SimpleNamespace(table_period_binding=True)
    passage = SimpleNamespace(evidence_version_id="v1", source_display_name="Orchid_Agreement.docx",
                              text="Orchid agreement: written notice of termination requires sixty days, in writing.")
    svc._resolver = SimpleNamespace(resolve_many=lambda ids: [passage])
    svc._has_tables = lambda versions, question=None: tables
    return svc


def record(category="not_applicable", engaged=True):
    return {"contract": {"class": "unresolved_intent", "engaged": engaged},
            "refusal": {"code": "unsupported", **({"category": category} if category else {})}}


QUESTION = "How many days of written notice does the Orchid agreement require?"
RANKED = [SimpleNamespace(chunk_id="c1")]


def test_prose_answers_a_prose_question_when_no_table_operation_applies():
    assert service()._prose_instead(QUESTION, record(), RANKED, ["v1"]) == ["v1"]


def test_prose_never_stands_in_for_a_figure_built_from_a_table_and_a_change():
    assert service()._prose_instead("What is the total notice days after the Orchid agreement amendment?", record(), RANKED, ["v1"]) is None


def test_prose_is_refused_when_the_document_holds_a_table_that_is_part_of_the_answer():
    assert service(tables=True)._prose_instead(QUESTION, record(), RANKED, ["v1"]) is None


@pytest.mark.parametrize("category", [None, "ambiguous_entity", "invalid_plan"])
def test_only_the_not_applicable_category_may_fall_back_when_a_table_was_engaged(category):
    assert service()._prose_instead(QUESTION, record(category=category), RANKED, ["v1"]) is None


def test_an_unengaged_table_keeps_the_earlier_prose_route():
    assert service(tables=True)._prose_instead(QUESTION, record(category=None, engaged=False), RANKED, ["v1"]) == ["v1"]
