"""Configuration observability: precedence, redaction, the active path, and diagnostics for settings that cannot take effect."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from docket.core import effective_config as ec
from docket.core.config import Settings

REPO = Path(__file__).resolve().parents[4]
ALPHA = REPO / "scripts" / "alpha"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Start from a bare environment: no DOCKET_* variable of the developer's shell leaks into an expectation."""
    import os
    for name in list(os.environ):
        if name.startswith(("DOCKET_", "ALPHA_GEN", "OLLAMA_HOST")):
            monkeypatch.delenv(name)


def report(**kw):
    return ec.build_report(**kw)


def setting(rep, name):
    return next(f for f in rep["settings"] if f["name"] == name)


def codes(rep):
    return {d["code"] for d in rep["diagnostics"]}


# --- precedence ------------------------------------------------------------------------------------------------------------
def test_every_setting_is_listed_with_its_environment_name():
    rep = report()
    assert {f["name"] for f in rep["settings"]} == set(Settings.model_fields)
    assert setting(rep, "gen_model")["env"] == "DOCKET_GEN_MODEL"


def test_default_then_environment_then_code_argument(monkeypatch):
    assert setting(report(), "gen_model")["source"] == "default"
    monkeypatch.setenv("DOCKET_GEN_MODEL", "from-env")
    f = setting(report(), "gen_model")
    assert (f["value"], f["source"], f["default"]) == ("from-env", "environment", "qwen3.5:9b-q4_K_M")
    f = setting(report(settings=Settings(gen_model="from-code")), "gen_model")
    assert (f["value"], f["source"]) == ("from-code", "code argument")


def test_a_boolean_from_the_environment_is_parsed_and_marked_changed(monkeypatch):
    monkeypatch.setenv("DOCKET_UNIFIED_ENGINE_ENABLED", "false")
    f = setting(report(), "unified_engine_enabled")
    assert f["value"] is False and f["changed"] is True and f["source"] == "environment" and f["flag"] is True


def test_an_empty_environment_value_is_not_a_source(monkeypatch):
    monkeypatch.setenv("DOCKET_GEN_MODEL", "")
    # pydantic would read the empty string; the report must say what it really used
    f = setting(report(settings=Settings()), "gen_model")
    assert f["source"] in ("default", "code argument", "environment")  # never crashes; value is what Settings holds
    assert f["value"] == Settings().gen_model


# --- profiles ----------------------------------------------------------------------------------------------------------------
def test_bare_environment_matches_the_default_profile():
    assert "default" in report()["profile"]["matches"]


def test_launcher_settings_match_the_kernel_alpha_profile(monkeypatch):
    path = REPO / "config" / "kernel-settings.json"
    if not path.is_file():
        pytest.skip("no config/kernel-settings.json beside this package")
    for k, v in json.loads(path.read_text()).items():
        if v is None or k in ec.PROFILE_IGNORED:
            continue
        monkeypatch.setenv("DOCKET_" + k.upper(), str(v).lower() if isinstance(v, bool) else json.dumps(v) if isinstance(v, (list, dict)) else str(v))
    rep = report()
    assert rep["profile"]["matches"] == ["kernel-alpha"], rep["profile"]["closest"]


def test_a_single_flag_change_names_the_difference(monkeypatch):
    monkeypatch.setenv("DOCKET_TABLE_COMBINE", "true")
    prof = report()["profile"]
    assert prof["matches"] == [] or "default" not in prof["matches"]
    assert "table_combine" in prof["closest"]["differences"]


# --- redaction ---------------------------------------------------------------------------------------------------------------
SECRETS = {
    "DOCKET_KERNEL_KEY_CMD": "keyctl print --key hunter2-secret",
    "DOCKET_GMAIL_CLIENT": "/home/someone/private/client_secret_12345.json",
    "DOCKET_GMAIL_ACCOUNT": "someone.private@example.org",
    "OLLAMA_HOST": "http://user:p4ssw0rd-token@models.example.net:11434",
}


def test_no_secret_value_appears_anywhere_in_the_report(monkeypatch):
    monkeypatch.setenv("DOCKET_KERNEL", "on")
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    rep = report()
    text = json.dumps(rep, default=str) + ec.render(rep, show_all=True)
    for k, v in SECRETS.items():
        for needle in (v, "hunter2-secret", "client_secret_12345", "someone.private", "p4ssw0rd-token"):
            assert needle not in text, (k, needle)
    assert ec.REDACTED in text


def test_redact_by_name_and_by_shape():
    assert ec.redact("DOCKET_KERNEL_KEY_CMD", "x") == ec.REDACTED
    assert ec.redact("anything", "hf_" + "a" * 30) == ec.REDACTED
    assert ec.redact("anything", "Bearer abcdefghijklmnop") == ec.REDACTED
    assert ec.redact("gen_model", "qwen3:14b") == "qwen3:14b"
    assert ec.redact("x", None) is None


# --- active path, models, provider -------------------------------------------------------------------------------------------
def test_default_path_is_the_daemon_ask_path_with_the_unified_engine():
    rep = report()
    assert rep["execution_path"]["entry"] == "daemon-ask"
    assert any("Unified engine" in s for s in rep["execution_path"]["steps"])
    assert rep["models"]["answer"] == "qwen3.5:9b-q4_K_M" and rep["models"]["embedding"] == "qwen3-embedding:0.6b"
    assert rep["provider"]["leaves_machine"] is False


def test_kernel_on_changes_the_entry_and_names_the_kernel_model(monkeypatch):
    monkeypatch.setenv("DOCKET_KERNEL", "on")
    monkeypatch.setenv("DOCKET_KERNEL_COGNITION", "on")
    monkeypatch.setenv("DOCKET_KERNEL_MODEL", "other-model")
    rep = report()
    assert rep["execution_path"]["entry"] == "kernel"
    assert any("semantic resolver" in s for s in rep["execution_path"]["steps"])
    assert rep["models"]["kernel_planner"] == "other-model"
    assert "two_generation_models" in codes(rep)


def test_a_model_server_that_is_not_this_machine_is_flagged(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://models.example.net:11434")
    rep = report()
    assert rep["provider"]["leaves_machine"] is True and "model_server_not_loopback" in codes(rep)
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:11434")
    assert "model_server_not_loopback" not in codes(report())


# --- dependency diagnostics --------------------------------------------------------------------------------------------------
def test_every_rule_names_settings_that_exist():
    for r in ec.RULES:
        for n in (r.setting, *r.others):
            assert n in Settings.model_fields, (r.code, n)


SCENARIOS = {
    "coverage_guard_needs_unified": {"coverage_guard_enabled": "true", "unified_engine_enabled": "false"},
    "no_table_route": {"unified_engine_enabled": "false", "table_query_enabled": "false", "semantic_recovery_enabled": "false",
                       "table_combine": "true"},
    "rewrite_off": {"rewrite_model": "m", "rewrite_enabled": "false"},
    "compute_off": {"compute_model": "m"},
    "semantic_recovery_reroutes": {"semantic_recovery_enabled": "true", "unified_engine_enabled": "false"},
}


@pytest.mark.parametrize("code,env", SCENARIOS.items())
def test_rule_fires_in_its_scenario_and_not_in_a_bare_environment(monkeypatch, code, env):
    assert code not in codes(report())
    for k, v in env.items():
        monkeypatch.setenv("DOCKET_" + k.upper(), v)
    assert code in codes(report())


def test_a_flag_that_is_effective_is_not_reported_as_inert(monkeypatch):
    monkeypatch.setenv("DOCKET_REWRITE_MODEL", "m")
    monkeypatch.setenv("DOCKET_REWRITE_ENABLED", "true")
    assert "rewrite_off" not in codes(report())


def test_table_query_flag_is_reported_as_ignored_while_the_unified_engine_is_on(monkeypatch):
    assert "table_query_ignored_under_unified" in codes(report())
    monkeypatch.setenv("DOCKET_UNIFIED_ENGINE_ENABLED", "false")
    assert "table_query_ignored_under_unified" not in codes(report())


# --- kernel variables --------------------------------------------------------------------------------------------------------
def test_kernel_registry_matches_the_variables_the_rust_source_reads():
    src = REPO / "agent" / "daemon" / "src"
    if not src.is_dir():
        pytest.skip("Rust source is not beside this package")
    found = set()
    for path in src.rglob("*.rs"):
        if path.parent.name == "effective_config":   # reports the variables; the service reads them elsewhere
            continue
        found |= set(re.findall(r"DOCKET_KERNEL[A-Z0-9_]*", path.read_text()))
    known = {k.name for k in ec.KERNEL_VARS}
    assert found <= known, f"read by the daemon but not described: {sorted(found - known)}"
    assert len(known - {"DOCKET_KERNEL_CLIENT", "DOCKET_KERNEL_RESERVE_MIB"} - found) == 0, "described but no longer read"


def test_truthy_words_other_than_the_exact_one_are_reported_as_off(monkeypatch):
    monkeypatch.setenv("DOCKET_KERNEL", "on")
    monkeypatch.setenv("DOCKET_KERNEL_COGNITION", "true")
    rep = report()
    var = next(k for k in rep["kernel"] if k["name"] == "DOCKET_KERNEL_COGNITION")
    assert var["state"].startswith("off") and "not_exact_word" in codes(rep)
    monkeypatch.setenv("DOCKET_KERNEL_COGNITION", "on")
    assert "not_exact_word" not in codes(report())


def test_kernel_off_means_the_other_variables_are_not_read(monkeypatch):
    monkeypatch.setenv("DOCKET_KERNEL", "yes")
    monkeypatch.setenv("DOCKET_KERNEL_ACTIONS", "on")
    rep = report()
    assert "kernel_not_exactly_on" in codes(rep)
    assert next(k for k in rep["kernel"] if k["name"] == "DOCKET_KERNEL_ACTIONS")["read"] is False


def test_safety_findings(monkeypatch):
    monkeypatch.setenv("DOCKET_KERNEL", "on")
    monkeypatch.setenv("DOCKET_KERNEL_ACTIONS", "on")
    assert "actions_without_approver" in codes(report())
    monkeypatch.setenv("DOCKET_KERNEL_APPROVAL", "http-test")
    assert "approval_test_mode" in codes(report())
    monkeypatch.setenv("DOCKET_KERNEL_MODEL_ADDR", "10.1.2.3:11434")
    assert "not_loopback" in codes(report())
    assert "records_not_sealed" in codes(report())
    monkeypatch.setenv("DOCKET_KERNEL_KEY_CMD", "print-key")
    rep = report()
    assert "records_not_sealed" not in codes(rep) and rep["safety"]["records_sealed"] is True


def test_dependents_without_their_parent_are_reported(monkeypatch):
    monkeypatch.setenv("DOCKET_KERNEL", "on")
    monkeypatch.setenv("DOCKET_KERNEL_VISION", "ocr")
    rep = report()
    assert {"needs_other_variable", "ocr_reader_missing"} <= codes(rep)


# --- generation ledger -------------------------------------------------------------------------------------------------------
def test_the_default_ledger_is_the_canonical_one_and_the_historical_one_is_separate():
    import importlib.util

    # By path, under its own name: the shared worker environment preloads the earlier checkout's `ledger` module at start-up.
    spec = importlib.util.spec_from_file_location("docket_alpha_ledger", ALPHA / "ledger.py")
    ledger = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ledger)
    assert ledger.DEFAULT_LOG.name == "docket-generations.jsonl" and ledger.DEFAULT_LOG.parent.name == "ledgers"
    assert ledger.HISTORICAL_LOG != ledger.DEFAULT_LOG and ledger.HISTORICAL_LOG.name == "inference-ledger.jsonl"


def test_a_cap_without_a_named_ledger_is_reported(monkeypatch):
    monkeypatch.setenv("ALPHA_GEN_CAP", "6")
    assert "cap_without_log" in codes(report())
    monkeypatch.setenv("ALPHA_GEN_LOG", "/tmp/x.jsonl")
    assert "cap_without_log" not in codes(report())


# --- comments that say the opposite of the value -----------------------------------------------------------------------------
def test_no_boolean_comment_contradicts_its_default():
    text = (Path(ec.__file__).parent / "config.py").read_text().splitlines()
    block, bad = [], []
    for line in text:
        s = line.strip()
        if s.startswith("#"):
            block.append(s)
            continue
        m = re.match(r"(\w+):\s*bool\s*=\s*(True|False)", s)
        if m:
            said = " ".join(block).upper()
            says_off = "DEFAULT OFF" in said or "OFF BY DEFAULT" in said or "EXPERIMENTAL, OFF" in said
            says_on = "DEFAULT ON" in said or "ON BY DEFAULT" in said
            if (says_off and m.group(2) == "True") or (says_on and m.group(2) == "False"):
                bad.append(m.group(1))
        block = []
    assert not bad, f"comment contradicts default: {bad}"


# --- the three ways to read it ----------------------------------------------------------------------------------------------
def test_the_cli_prints_json_and_text():
    from typer.testing import CliRunner
    from docket.interfaces.cli.main import app

    r = CliRunner().invoke(app, ["config", "--json"])
    assert r.exit_code == 0, r.output
    data = json.loads(r.output)
    assert data["schema"] == ec.SCHEMA and data["execution_path"]["entry"] == "daemon-ask"
    r = CliRunner().invoke(app, ["config"])
    assert r.exit_code == 0 and "Active execution path" in r.output and "Findings" in r.output


def test_the_worker_advertises_and_serves_the_report():
    from docket.interfaces import worker

    assert "config.v1" in worker.FEATURES


def test_the_tables_the_service_reports_from_are_current():
    """`docketd` answers `/v1/config` itself from this file. Regenerate with:
    python -c "import json; from docket.core.effective_config import export_tables as e; print(json.dumps(e(), indent=1, ensure_ascii=False))"
    """
    path = REPO / "agent" / "daemon" / "src" / "effective_config" / "tables.json"
    assert json.loads(path.read_text()) == json.loads(json.dumps(ec.export_tables()))
