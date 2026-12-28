"""What the running system is actually configured to do, and why.

Read-only. It changes no setting and no behaviour: it reads the same environment the engine reads, says where every value came
from, which path a question will take, which models and provider are named, and which settings have no effect in the
combination chosen. Secrets are never printed.

The dependency rules below each name the source line that makes the setting inert; `tests/unit/test_effective_config.py`
fails when a rule names a setting that no longer exists, so the table cannot drift quietly.
"""
from __future__ import annotations

import json
import os
import re
import typing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from docket.core.config import Settings, effective_env, provider_file_values

SCHEMA = 1
ENV_PREFIX = "DOCKET_"

PRECEDENCE = [
    "1. Arguments passed in code (tests, embedding applications)",
    "2. Process environment: DOCKET_<SETTING NAME IN CAPITALS> (no .env file is read)",
    "3. The settings file <config>/docket/provider.env (or DOCKET_CONFIG_FILE): allow-listed model and server keys only",
    "4. Defaults in docket/core/config.py",
    "Launchers: scripts/launch/kernel.sh removes every inherited DOCKET_* variable, then exports config/kernel-settings.json "
    "as DOCKET_<NAME>, then its own values: apart from the model and server choices, a DOCKET_* value set in your shell does not reach the service.",
    "Kernel (Rust) variables are read once at start-up from the same environment; only the exact words given below enable a feature.",
]

# Settings whose wrong value weakens a protection or moves data. Shown as a group; never hidden.
SAFETY_SETTINGS = (
    "query_scope_enabled", "query_ambiguity_enabled", "deterministic_citations", "bare_citation_repair",
    "table_row_years_need_table", "table_row_grounding", "ingest_ignore_enabled", "reference_mode",
    "store_page_images", "feedback_enabled", "pdf_table_repair",
)

_SENSITIVE_NAME = re.compile(r"(KEY|SECRET|TOKEN|PASSWORD|PASSWD|CREDENTIAL|CLIENT|ACCOUNT)", re.I)
_SECRET_VALUE = re.compile(
    r"(hf_[A-Za-z0-9]{12,}|sk-[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_\-]{20,}|Bearer\s+\S{12,}|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY|://[^/\s:@]+:[^/\s@]+@)")
REDACTED = "<redacted>"


def redact(name: str, value: Any) -> Any:
    """The value to print: names that carry credentials or accounts, and anything shaped like a secret, are replaced."""
    if value is None:
        return None
    if _SENSITIVE_NAME.search(name):
        return REDACTED
    if isinstance(value, str) and _SECRET_VALUE.search(value):
        return REDACTED
    return value


# --- kernel variables (read by agent/daemon/src/kernel/mod.rs `KernelConfig::from_env`) --------------------------------------
@dataclass(frozen=True)
class KernelVar:
    name: str
    needs: tuple[str, ...]     # variables that must be set (and the first one switched on) for this one to matter
    exact: str | None          # the only value that switches it on; any other value is silently off
    meaning: str


KERNEL_VARS: tuple[KernelVar, ...] = (
    KernelVar("DOCKET_KERNEL", (), "on", "Agent kernel in the daemon. Anything but exactly `on` leaves every DOCKET_KERNEL_* variable unread."),
    KernelVar("DOCKET_KERNEL_DIR", ("DOCKET_KERNEL",), None, "Folder for conversations, memory, tasks and action records (default: $DOCKET_DATA_DIR/kernel)."),
    KernelVar("DOCKET_KERNEL_MODEL", ("DOCKET_KERNEL",), None, "Model the kernel's planner asks, when it is not the answer model (default: DOCKET_GEN_MODEL)."),
    KernelVar("DOCKET_KERNEL_MODEL_ADDR", ("DOCKET_KERNEL",), None, "Where that model is served; must be a loopback ip:port (default 127.0.0.1:11434)."),
    KernelVar("DOCKET_KERNEL_MODEL_RETRIES", ("DOCKET_KERNEL",), None, "Bounded retries of a transient model failure (connection reset, 5xx, timeout before any token); default 2, at most 4."),
    KernelVar("DOCKET_KERNEL_INTERPRET", ("DOCKET_KERNEL",), "on", "The model reads each request into a typed proposal."),
    KernelVar("DOCKET_KERNEL_COGNITION", ("DOCKET_KERNEL",), "on", "One semantic resolver reads each request (instead of the earlier planner)."),
    KernelVar("DOCKET_KERNEL_EMBED", ("DOCKET_KERNEL",), None, "Embedding model for meaning-based memory search."),
    KernelVar("DOCKET_KERNEL_EMBED_ADDR", ("DOCKET_KERNEL", "DOCKET_KERNEL_EMBED"), None, "Where that embedding model is served; loopback only."),
    KernelVar("DOCKET_KERNEL_KEY_CMD", ("DOCKET_KERNEL",), None, "Command that prints the key records are sealed with. Without it records are plain owner-only files."),
    KernelVar("DOCKET_KERNEL_CONSENT_WINDOW", ("DOCKET_KERNEL",), None, "Window that may confirm saved memory and schedules when actions are off."),
    KernelVar("DOCKET_KERNEL_MAILBOX", ("DOCKET_KERNEL",), None, "Simulated mailbox file."),
    KernelVar("DOCKET_KERNEL_BROWSER", ("DOCKET_KERNEL",), None, "Browser executable for the local page view."),
    KernelVar("DOCKET_KERNEL_WORKSPACE", ("DOCKET_KERNEL",), None, "Synthetic scratch workspace folder."),
    KernelVar("DOCKET_KERNEL_TESTAPPS", ("DOCKET_KERNEL", "DOCKET_KERNEL_WORKSPACE"), None, "Test applications run against that workspace."),
    KernelVar("DOCKET_KERNEL_ACTIONS", ("DOCKET_KERNEL",), "on", "Changes to the simulated mailbox, portal and workspace (each needs approval)."),
    KernelVar("DOCKET_KERNEL_APPROVER", ("DOCKET_KERNEL", "DOCKET_KERNEL_ACTIONS"), None, "The separate window process that is the only one able to approve an action."),
    KernelVar("DOCKET_KERNEL_APPROVAL", ("DOCKET_KERNEL", "DOCKET_KERNEL_ACTIONS"), "http-test", "`http-test`: any local process may approve. Fixtures only."),
    KernelVar("DOCKET_KERNEL_APPROVAL_TTL_S", ("DOCKET_KERNEL", "DOCKET_KERNEL_ACTIONS"), None, "How long an approval request stays open, clamped to 5-900 seconds."),
    KernelVar("DOCKET_KERNEL_ACTION_TIMEOUT_MS", ("DOCKET_KERNEL", "DOCKET_KERNEL_ACTIONS"), None, "Deadline for one action."),
    KernelVar("DOCKET_KERNEL_WEB", ("DOCKET_KERNEL",), None, "Launcher of the sandboxed controlled browser."),
    KernelVar("DOCKET_KERNEL_PAGEREAD", ("DOCKET_KERNEL", "DOCKET_KERNEL_WEB"), None, "`on`: optional read-only page reader (Obscura in a sandbox). Off by default."),
    KernelVar("DOCKET_KERNEL_PAGEREAD_OBSCURA", ("DOCKET_KERNEL", "DOCKET_KERNEL_WEB", "DOCKET_KERNEL_PAGEREAD"), None, "Absolute path of the obscura binary."),
    KernelVar("DOCKET_KERNEL_PAGEREAD_BWRAP", ("DOCKET_KERNEL", "DOCKET_KERNEL_WEB", "DOCKET_KERNEL_PAGEREAD"), None, "Path of bubblewrap (default: found on PATH)."),
    KernelVar("DOCKET_KERNEL_PAGEREAD_TIMEOUT_S", ("DOCKET_KERNEL", "DOCKET_KERNEL_WEB", "DOCKET_KERNEL_PAGEREAD"), None, "Page read time limit in seconds (2-120, default 25)."),
    KernelVar("DOCKET_KERNEL_PAGEREAD_MAX_BYTES", ("DOCKET_KERNEL", "DOCKET_KERNEL_WEB", "DOCKET_KERNEL_PAGEREAD"), None, "Largest page output kept (1 KiB-4 MiB, default 256 KiB)."),
    KernelVar("DOCKET_KERNEL_COMPUTER", ("DOCKET_KERNEL",), None, "`fixture`: permissioned computer control against the test application only. Off by default."),
    KernelVar("DOCKET_KERNEL_WEB_SITE",("DOCKET_KERNEL", "DOCKET_KERNEL_WEB"), None, "Synthetic portal to open (default studio)."),
    KernelVar("DOCKET_KERNEL_WEB_HEADED", ("DOCKET_KERNEL", "DOCKET_KERNEL_WEB"), "1", "Show the browser window."),
    KernelVar("DOCKET_KERNEL_WEB_SHOTS", ("DOCKET_KERNEL", "DOCKET_KERNEL_WEB"), "1", "Keep pictures of the test portal."),
    KernelVar("DOCKET_KERNEL_VISION", ("DOCKET_KERNEL", "DOCKET_KERNEL_WEB"), None, "`ocr` or `image`: look at pictures of the test application only."),
    KernelVar("DOCKET_KERNEL_OCR", ("DOCKET_KERNEL", "DOCKET_KERNEL_WEB", "DOCKET_KERNEL_VISION"), None, "Sandboxed picture-text reader."),
    KernelVar("DOCKET_KERNEL_DESK", ("DOCKET_KERNEL", "DOCKET_KERNEL_WEB", "DOCKET_KERNEL_VISION"), None, "Record viewer on a private virtual display."),
    KernelVar("DOCKET_KERNEL_CLIENT", (), None, "Set for the window the service starts (read by the window, not the service)."),
    KernelVar("DOCKET_KERNEL_RESERVE_MIB", (), None, "Memory reserved by the voice runtime's model gate."),
)

# Other variables that decide the path or the accounting. (name, meaning)
RELATED_ENV = (
    ("DOCKET_SEARCH_FIRST", "The library is searched before settling how a request is answered; `off` turns this off. On by default."),
    ("DOCKET_UNVERIFIED_CALC", "A calculation or comparison the checks refused is shown, marked as not verified; `off` turns this off. On by default."),
    ("DOCKET_DOCUMENT_FIRST", "`on` also searches inside the documents a question most likely means. Off by default."),
    ("DOCKET_DATA_DIR", "Library folder (Settings.data_dir)."),
    ("DOCKET_SOCKET", "Unix socket of the daemon."),
    ("DOCKET_WORKER_CMD", "Command the daemon runs as its document worker."),
    ("DOCKET_IMPORT_CMD", "Command the daemon runs for imports."),
    ("DOCKET_GMAIL_CLIENT", "Gmail OAuth client file (read only mail)."),
    ("DOCKET_GMAIL_ACCOUNT", "Account the Gmail connection must match."),
    ("DOCKET_GMAIL_KEYRING_CMD", "Command that keeps the Gmail sign-in in the desktop keyring."),
    ("DOCKET_TASKS", "`off` removes the task routes."),
    ("DOCKET_CONFIG_FILE", "Another settings file than <config>/docket/provider.env."),
    ("DOCKET_ALLOW_REMOTE_PLANNER", "With DOCKET_ALLOW_REMOTE_INFERENCE, lets the conversation planner use a remote server."),
    ("OLLAMA_HOST", "Where the document worker finds its model server when inference_host is not set."),
    ("ALPHA_GEN_LOG", "Generation ledger: one line is appended before every model call."),
    ("ALPHA_GEN_CAP", "Refuses model calls once the ledger holds this many lines."),
    ("ALPHA_GEN_BY", "Label written on each ledger line."),
)


# --- dependency rules ------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Rule:
    code: str
    level: str               # "warning": a stated choice has no effect; "info": a side effect worth knowing
    setting: str             # the setting the rule is about
    when: Any                # callable(values) -> bool, true when the finding applies
    message: str
    source: str              # file:line that makes it so
    others: tuple[str, ...] = ()   # other settings named by the rule (checked to exist)


def _table_route_possible(v: Mapping[str, Any]) -> bool:
    return bool(v["unified_engine_enabled"] or v["table_query_enabled"] or v["semantic_recovery_enabled"])


TABLE_ROUTE_FLAGS = (
    "spreadsheet_recovery_enabled", "table_recovery", "table_alternatives", "table_combine", "table_source_bound",
    "table_period_binding", "planner_typed_schema", "planner_source_grounding", "planner_repeated_labels",
    "heading_single_word_grounding", "temporal_normalization_enabled", "physical_units_enabled",
    "table_unit_provenance", "table_unit_suffixes", "table_validator_retry",
)
RULES: list[Rule] = [
    Rule("coverage_guard_needs_unified", "warning", "coverage_guard_enabled",
         lambda v: v["coverage_guard_enabled"] and not v["unified_engine_enabled"],
         "coverage_guard_enabled acts only on a unified-engine plan; with unified_engine_enabled off it does nothing.",
         "intelligence/query/service.py:729-739", ("unified_engine_enabled",)),
    Rule("table_query_ignored_under_unified", "info", "table_query_enabled",
         lambda v: v["unified_engine_enabled"],
         "With unified_engine_enabled on, table routing follows the unified plan; table_query_enabled is consulted only for a question "
         "that gets no plan (a follow-up with history while semantic_recovery_enabled is off). Turning it off does not disable table answers.",
         "intelligence/query/service.py:746-748", ("unified_engine_enabled",)),
    Rule("no_table_route", "warning", "table_query_enabled",
         lambda v: not _table_route_possible(v) and any(v[f] for f in TABLE_ROUTE_FLAGS),
         "Table-route settings are on, but neither unified_engine_enabled, table_query_enabled nor semantic_recovery_enabled is: "
         "no question can reach the table path, so those settings have no effect.",
         "intelligence/query/service.py:729-760", TABLE_ROUTE_FLAGS + ("unified_engine_enabled", "semantic_recovery_enabled")),
    Rule("answer_temperature_overridden", "info", "answer_temperature",
         lambda v: v["deterministic_generation"],
         "With deterministic_generation on (the default) grounded answers are generated at temperature 0 with generation_seed; "
         "answer_temperature is used only when deterministic_generation is off.",
         "core/sampling.py:sampling", ("deterministic_generation", "generation_seed")),
    Rule("rewrite_off", "warning", "rewrite_model",
         lambda v: v["rewrite_model"] and not v["rewrite_enabled"],
         "rewrite_model is used only when rewrite_enabled is on (and the question has history).",
         "intelligence/query/service.py:2429-2453", ("rewrite_enabled",)),
    Rule("compute_off", "warning", "compute_model",
         lambda v: v["compute_model"] and not v["compute_stage_enabled"],
         "compute_model is used only when compute_stage_enabled is on.",
         "intelligence/query/service.py:1840,2409", ("compute_stage_enabled",)),
    Rule("period_binding_blocks_streaming", "info", "table_period_binding",
         lambda v: v["table_period_binding"],
         "With table_period_binding on, an answer to a question that names a year is not streamed (it may be withdrawn first).",
         "intelligence/query/service.py:769-772"),
    Rule("semantic_recovery_reroutes", "info", "semantic_recovery_enabled",
         lambda v: v["semantic_recovery_enabled"] and not v["unified_engine_enabled"],
         "semantic_recovery_enabled sends analytical follow-ups to the table path even though unified_engine_enabled is off.",
         "intelligence/query/service.py:735-745", ("unified_engine_enabled",)),
    Rule("vision_model_unused", "info", "vision_model",
         lambda v: not v["visual_index_enabled"] and not v["formula_transcription_enabled"],
         "vision_model is read only by the visual index and formula transcription, both off.",
         "documents/ingestion/visual_indexer.py:100; formula_transcriber.py:104", ("visual_index_enabled", "formula_transcription_enabled")),
]


# --- profiles --------------------------------------------------------------------------------------------------------------
PROFILE_IGNORED = {"data_dir", "embed_tokenizer"}   # the launcher sets these per run


def _profile_file() -> Path | None:
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "config" / "kernel-settings.json"
        if candidate.is_file():
            return candidate
    return None


def profiles() -> dict[str, dict[str, Any]]:
    """Named sets of overrides. `default` is the code defaults; `kernel-alpha` is config/kernel-settings.json, which the
    launchers export as DOCKET_<NAME>. A profile never changes anything by being listed: it is only compared with what is set."""
    out: dict[str, dict[str, Any]] = {"default": {}}
    path = _profile_file()
    if path is not None:
        out["kernel-alpha"] = {k: v for k, v in json.loads(path.read_text()).items() if k not in PROFILE_IGNORED}
    return out


# --- the tables the service shares ------------------------------------------------------------------------------------------
_KINDS = {bool: ("bool", False), int: ("int", False), float: ("float", False), str: ("str", False), Path: ("path", False),
          str | None: ("str", True), int | None: ("int", True)}
_COMPUTED = {"data_dir", "parse_workers"}   # depend on the machine; the service works them out itself


def export_tables() -> dict[str, Any]:
    """What `docketd` needs to report the configuration itself (agent/daemon/src/effective_config/tables.json, held equal
    by tests/unit/test_effective_config.py). The conditions of the rules are written twice: here and in the service."""
    settings = []
    for name, field in Settings.model_fields.items():
        kind, optional = _KINDS.get(field.annotation, ("choice", False))
        entry: dict[str, Any] = {"name": name, "kind": kind, "optional": optional,
                                 "default": None if name in _COMPUTED else _coerce(field.get_default(call_default_factory=True))}
        if kind == "choice":
            entry["choices"] = list(typing.get_args(field.annotation))
        settings.append(entry)
    return {
        "schema": SCHEMA,
        "precedence": PRECEDENCE,
        "safety_settings": list(SAFETY_SETTINGS),
        "profile_ignored": sorted(PROFILE_IGNORED),
        "table_route_flags": list(TABLE_ROUTE_FLAGS),
        "kernel_vars": [{"name": k.name, "needs": list(k.needs), "exact": k.exact, "meaning": k.meaning} for k in KERNEL_VARS],
        "related_env": [list(pair) for pair in RELATED_ENV],
        "rules": [{"code": r.code, "level": r.level, "setting": r.setting, "message": r.message, "source": r.source} for r in RULES],
        "settings": settings,
    }


# --- the report -------------------------------------------------------------------------------------------------------------
def _is_loopback(host: str) -> bool:
    host = host.strip().lower()
    return host in ("localhost", "::1") or host.startswith("127.") or host == "[::1]"


def _host_of(address: str) -> str:
    address = re.sub(r"^[a-z]+://", "", address.strip())
    address = address.split("/")[0].split("@")[-1]
    return address.rsplit(":", 1)[0] if ":" in address and not address.endswith("]") else address


def _coerce(value: Any) -> Any:
    return str(value) if isinstance(value, Path) else value


def build_report(settings: Settings | None = None, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    base = os.environ if environ is None else environ
    env = effective_env(base)
    saved = provider_file_values(base)
    passed = settings is not None
    settings = settings or Settings()
    defaults = {n: f.get_default(call_default_factory=True) for n, f in Settings.model_fields.items()}
    values = {n: getattr(settings, n) for n in Settings.model_fields}
    # What the environment alone would give: a value that differs was passed in code, which outranks the environment.
    from_env = {n: getattr(Settings(), n) for n in Settings.model_fields} if passed else values
    fields: list[dict[str, Any]] = []
    for name, field in Settings.model_fields.items():
        var = ENV_PREFIX + name.upper()
        in_env = var in base and base[var] != ""
        value = _coerce(values[name])
        fields.append({
            "name": name, "env": var, "value": redact(name, value), "default": redact(name, _coerce(defaults[name])),
            "source": "code argument" if _coerce(from_env[name]) != value else ("environment" if in_env else "settings file" if var in saved else "default"), "changed": _coerce(defaults[name]) != value,
            "flag": field.annotation is bool, "safety": name in SAFETY_SETTINGS,
        })

    kvars = []
    for kv in KERNEL_VARS:
        raw = env.get(kv.name, "")
        set_ = raw.strip() != ""
        needs_ok = all(env.get(n, "").strip() for n in kv.needs)
        kernel_on = env.get("DOCKET_KERNEL", "").strip() == "on"
        if kv.exact is not None and set_:
            state = "on" if raw.strip() == kv.exact else "off (value is not exactly `%s`)" % kv.exact
        elif set_:
            state = "set"
        else:
            state = "unset"
        kvars.append({"name": kv.name, "value": redact(kv.name, raw.strip()) if set_ else None, "state": state,
                      "read": bool(set_ and (kv.name in ("DOCKET_KERNEL", "DOCKET_KERNEL_CLIENT", "DOCKET_KERNEL_RESERVE_MIB") or kernel_on) and needs_ok),
                      "meaning": kv.meaning})
    related = [{"name": n, "value": redact(n, env.get(n)) if env.get(n) else None, "meaning": m} for n, m in RELATED_ENV]

    diagnostics: list[dict[str, Any]] = []
    for r in RULES:
        if r.when(values):
            diagnostics.append({"level": r.level, "code": r.code, "setting": r.setting, "message": r.message, "source": r.source})
    diagnostics += _kernel_diagnostics(env)

    # provider and models
    from docket.inference.providers import provider as _provider
    from docket.inference.providers.gateway import InferenceConfigError

    kernel_on = env.get("DOCKET_KERNEL", "").strip() == "on"
    kernel_addr = env.get("DOCKET_KERNEL_MODEL_ADDR", "") or "127.0.0.1:11434"
    ollama_host = values["inference_host"] or env.get("OLLAMA_HOST", "") or "127.0.0.1:11434"
    refused: str | None = None
    try:
        pconf = _provider.resolve(settings, env, enforce=False)
        worker_local, shown, p_desc = pconf.loopback, pconf.host, pconf.describe()
    except InferenceConfigError as exc:
        pconf, refused, shown, p_desc = None, str(exc), ollama_host, None
        worker_local = _is_loopback(_host_of(ollama_host))
    if refused:
        diagnostics.append({"level": "warning", "code": "inference_provider_invalid", "setting": "inference_provider",
                            "message": refused, "source": "docket/inference/providers/provider.py resolve()"})
    elif not worker_local and not values["allow_remote_inference"]:
        diagnostics.append({"level": "warning", "code": "model_server_not_loopback", "setting": "OLLAMA_HOST",
                            "message": f"The model server {_host_of(shown)} is not this machine. Docket REFUSES to send anything there "
                                       "(every generation and embedding fails) unless DOCKET_ALLOW_REMOTE_INFERENCE=true.",
                            "source": "docket/inference/providers/provider.py resolve()"})
    elif not worker_local:
        diagnostics.append({"level": "warning", "code": "remote_inference_enabled", "setting": "allow_remote_inference",
                            "message": f"REMOTE INFERENCE IS ENABLED: documents, retrieved passages and questions leave this machine "
                                       f"and are sent to {_host_of(shown)}"
                                       + (" with a bearer token in clear text (http)." if p_desc and p_desc["auth"]["cleartext_to_remote"] else "."),
                            "source": "docket/inference/providers/provider.py resolve()"})
    if pconf is not None and pconf.auth_file_loose():
        diagnostics.append({"level": "warning", "code": "inference_token_file_permissions", "setting": "inference_auth_file",
                            "message": "The inference token file is readable by group or others.", "source": "docket/inference/providers/provider.py"})
    if pconf is not None and pconf.kind == "openai_compatible" and not pconf.has_auth and not worker_local:
        diagnostics.append({"level": "info", "code": "remote_provider_without_auth", "setting": "inference_auth_env",
                            "message": "A remote provider is configured without a token.", "source": "docket/inference/providers/provider.py"})
    from docket.core import portability

    for finding in portability.couplings():
        diagnostics.append({"level": finding["level"], "code": finding["code"], "setting": "environment",
                            "message": f"{finding['message']} {finding['evidence']}. Fix: {finding['fix']}",
                            "source": "docket/core/portability.py"})
    models = {
        "answer": values["gen_model"], "embedding": values["embed_model"],
        "query_rewrite": values["rewrite_model"] or values["gen_model"] if values["rewrite_enabled"] else None,
        "table_plan": values["table_query_model"] or values["gen_model"],
        "compute": (values["compute_model"] or values["gen_model"]) if values["compute_stage_enabled"] else None,
        "vision": values["vision_model"] if (values["visual_index_enabled"] or values["formula_transcription_enabled"]) else None,
        "kernel_planner": (env.get("DOCKET_KERNEL_MODEL", "").strip() or values["gen_model"]) if kernel_on else None,
        "kernel_embedding": env.get("DOCKET_KERNEL_EMBED", "").strip() or None if kernel_on else None,
    }
    if kernel_on and models["kernel_planner"] != values["gen_model"]:
        diagnostics.append({"level": "info", "code": "two_generation_models", "setting": "DOCKET_KERNEL_MODEL",
                            "message": f"The kernel planner uses {models['kernel_planner']} and the document worker uses {values['gen_model']}.",
                            "source": "agent/daemon/src/kernel/mod.rs:136"})
    provider = {
        "document_worker": {"kind": values["inference_provider"], "address": redact("OLLAMA_HOST", shown), "loopback": worker_local,
                            "remote_allowed": bool(values["allow_remote_inference"]), "refused": refused,
                            "auth": p_desc["auth"] if p_desc else None},
        "kernel": {"kind": "ollama-compatible", "address": kernel_addr, "loopback": True} if kernel_on else None,
        "leaves_machine": not worker_local,
    }

    execution = _execution_path(values, env, kernel_on)

    current = {n: _coerce(v) for n, v in values.items()}
    matches, closest = [], None
    for pname, overrides in profiles().items():
        expected = {n: _coerce(defaults[n]) for n in defaults if n not in PROFILE_IGNORED}
        expected.update({k: v for k, v in overrides.items() if k in expected})
        diff = {n: {"effective": redact(n, current[n]), "profile": redact(n, expected[n])} for n in expected if current[n] != expected[n]}
        if not diff:
            matches.append(pname)
        if closest is None or len(diff) < len(closest["differences"]):
            closest = {"name": pname, "differences": diff}

    ledger_log = env.get("ALPHA_GEN_LOG") or None
    ledger = {"log": ledger_log or "(none named: the default ledger research/ledgers/docket-generations.jsonl)",
              "cap": env.get("ALPHA_GEN_CAP") or None,
              "historical_ledger": "research/inference-ledger.jsonl (kept, never written by new runs)"}
    from docket.inference.providers import preflight

    state = preflight.ledger_state(env)
    ledger["implementation"] = state["loaded"]
    ledger["canonical_implementation"] = state["canonical"]
    if state["loaded"] and not state["canonical"]:
        diagnostics.append({"level": "warning", "code": "historical_ledger_implementation", "setting": "ledger",
                            "message": f"The generation ledger implementation loaded is {state['loaded']}, not this checkout's. "
                                       "Put scripts/alpha first on PYTHONPATH (the launchers do); a worker that counts generations refuses to start otherwise.",
                            "source": "inference/providers/preflight.py ledger_state()"})
    if env.get("ALPHA_GEN_CAP") and not ledger_log:
        diagnostics.append({"level": "info", "code": "cap_without_log", "setting": "ALPHA_GEN_CAP",
                            "message": "A cap is set but no ledger is named; calls are counted in the default ledger, which also holds earlier runs.",
                            "source": "scripts/alpha/ledger.py reserve()"})

    safety = {
        "settings": {f["name"]: f["value"] for f in fields if f["safety"]},
        "kernel": {k["name"]: k["state"] if k["value"] is None else k["value"] for k in kvars
                   if k["name"] in ("DOCKET_KERNEL", "DOCKET_KERNEL_ACTIONS", "DOCKET_KERNEL_APPROVER", "DOCKET_KERNEL_APPROVAL",
                                    "DOCKET_KERNEL_KEY_CMD", "DOCKET_KERNEL_WEB", "DOCKET_KERNEL_WORKSPACE")},
        "records_sealed": bool(env.get("DOCKET_KERNEL_KEY_CMD", "").strip()) if kernel_on else None,
        "model_leaves_machine": not worker_local,
    }
    return {"schema": SCHEMA, "precedence": PRECEDENCE, "profile": {"matches": matches, "closest": closest},
            "execution_path": execution, "models": models, "provider": provider, "settings": fields,
            "kernel": kvars, "related": related, "safety": safety, "ledger": ledger, "diagnostics": diagnostics}


def _kernel_diagnostics(env: Mapping[str, str]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    get = lambda n: env.get(n, "").strip()  # noqa: E731
    kernel_on = get("DOCKET_KERNEL") == "on"
    if get("DOCKET_KERNEL") and not kernel_on:
        out.append({"level": "warning", "code": "kernel_not_exactly_on", "setting": "DOCKET_KERNEL",
                    "message": f"DOCKET_KERNEL={get('DOCKET_KERNEL')!r} is not exactly `on`: the kernel is off and every DOCKET_KERNEL_* variable is ignored.",
                    "source": "agent/daemon/src/kernel/mod.rs:116"})
    if not kernel_on:
        stray = [kv.name for kv in KERNEL_VARS if kv.name not in ("DOCKET_KERNEL", "DOCKET_KERNEL_CLIENT", "DOCKET_KERNEL_RESERVE_MIB") and get(kv.name)]
        if stray and not get("DOCKET_KERNEL"):
            out.append({"level": "warning", "code": "kernel_vars_without_kernel", "setting": "DOCKET_KERNEL",
                        "message": "Kernel variables are set (%s) but DOCKET_KERNEL is not `on`; they are ignored." % ", ".join(stray),
                        "source": "agent/daemon/src/kernel/mod.rs:116"})
        return out
    for kv in KERNEL_VARS:
        raw = get(kv.name)
        if kv.exact and raw and raw != kv.exact and kv.name != "DOCKET_KERNEL":
            out.append({"level": "warning", "code": "not_exact_word", "setting": kv.name,
                        "message": f"{kv.name}={raw!r} is silently treated as off: only the exact value `{kv.exact}` enables it.",
                        "source": "agent/daemon/src/kernel/mod.rs:136-160"})
        elif raw and kv.needs and not all(get(n) for n in kv.needs):
            missing = [n for n in kv.needs if not get(n)]
            out.append({"level": "warning", "code": "needs_other_variable", "setting": kv.name,
                        "message": f"{kv.name} has no effect without {', '.join(missing)}.", "source": "agent/daemon/src/kernel/mod.rs:136-160"})
    if get("DOCKET_KERNEL_ACTIONS") == "on" and not get("DOCKET_KERNEL_APPROVER") and get("DOCKET_KERNEL_APPROVAL") != "http-test":
        out.append({"level": "warning", "code": "actions_without_approver", "setting": "DOCKET_KERNEL_ACTIONS",
                    "message": "Actions are on but no approver is configured: no change can be approved.", "source": "agent/daemon/src/kernel/mod.rs:140-142"})
    if get("DOCKET_KERNEL_ACTIONS") == "on" and get("DOCKET_KERNEL_APPROVAL") == "http-test":
        out.append({"level": "warning", "code": "approval_test_mode", "setting": "DOCKET_KERNEL_APPROVAL",
                    "message": "SAFETY: http-test approval lets any local process approve actions. Fixtures only.",
                    "source": "scripts/launch/kernel.sh (KERNEL_APPROVAL_TEST)"})
    if get("DOCKET_KERNEL_VISION") == "ocr" and not get("DOCKET_KERNEL_OCR"):
        out.append({"level": "warning", "code": "ocr_reader_missing", "setting": "DOCKET_KERNEL_VISION",
                    "message": "vision=ocr needs DOCKET_KERNEL_OCR; without it vision stays off.", "source": "agent/daemon/src/kernel/mod.rs:149-157"})
    if get("DOCKET_KERNEL_VISION") not in ("", "ocr", "image"):
        out.append({"level": "warning", "code": "vision_value", "setting": "DOCKET_KERNEL_VISION",
                    "message": "DOCKET_KERNEL_VISION must be `ocr` or `image`; anything else leaves vision off.", "source": "agent/daemon/src/kernel/mod.rs:149-157"})
    for name in ("DOCKET_KERNEL_MODEL_ADDR", "DOCKET_KERNEL_EMBED_ADDR"):
        if get(name) and not _is_loopback(_host_of(get(name))):
            out.append({"level": "warning", "code": "not_loopback", "setting": name,
                        "message": f"{name} must be a loopback address; the daemon refuses to start otherwise.", "source": "agent/daemon/src/kernel/mod.rs:121-126"})
    if not get("DOCKET_KERNEL_KEY_CMD"):
        out.append({"level": "info", "code": "records_not_sealed", "setting": "DOCKET_KERNEL_KEY_CMD",
                    "message": "Conversations, memory and action records are stored as plain owner-only files (no key command).",
                    "source": "agent/daemon/src/kernel/mod.rs:103"})
    return out


def _execution_path(values: Mapping[str, Any], env: Mapping[str, str], kernel_on: bool) -> dict[str, Any]:
    steps: list[str] = []
    if kernel_on:
        reader = ("a semantic resolver reads each request" if env.get("DOCKET_KERNEL_COGNITION", "").strip() == "on"
                  else "the model reads each request into a typed proposal" if env.get("DOCKET_KERNEL_INTERPRET", "").strip() == "on"
                  else "rule-based reading (no interpreting model)")
        steps.append(f"Window or voice -> /v1/kernel/turns: {reader}; a document question becomes the tool documents.ask")
        steps.append("documents.ask -> the document worker (query.ask)")
    else:
        steps.append("Window -> /v1/ask (task, optional SSE stream) -> the document worker (query.ask)")
    if values["rewrite_enabled"]:
        steps.append("With history: one model call rewrites the question into a standalone search query")
    if values["unified_engine_enabled"]:
        steps.append("Unified engine picks one route per question without a model call: ordinary retrieval, identity-first, clause evidence, table operations, or multi-document comparison")
    elif values["table_query_enabled"]:
        steps.append("Table path is tried first for questions about tables; otherwise ordinary retrieval")
    else:
        steps.append("Ordinary retrieval only (no table route unless semantic_recovery_enabled reroutes an analytical follow-up)")
    if values["unified_engine_enabled"] or values["table_query_enabled"] or values["semantic_recovery_enabled"]:
        steps.append("Table questions: the model proposes one typed operation, code validates it against the stored table, code executes it")
    steps.append("Answer: retrieval -> generation with %s thinking -> citation validation" % (
        "adaptive" if values["adaptive_thinking_enabled"] else ("on" if values["answer_think"] else "no")))
    return {"entry": "kernel" if kernel_on else "daemon-ask", "steps": steps}


# --- text ------------------------------------------------------------------------------------------------------------------
def render(report: Mapping[str, Any], show_all: bool = False) -> str:
    out: list[str] = []
    w = out.append
    w("Docket effective configuration")
    w("")
    w("Precedence")
    out.extend("  " + p for p in report["precedence"])
    prof = report["profile"]
    w("")
    w("Profile: " + (", ".join(prof["matches"]) if prof["matches"] else
                     "matches none exactly; closest %s (%d differences)" % (prof["closest"]["name"], len(prof["closest"]["differences"]))))
    w("")
    w("Active execution path (%s)" % report["execution_path"]["entry"])
    out.extend("  - " + s for s in report["execution_path"]["steps"])
    w("")
    w("Models")
    out.extend(f"  {k:20s} {v}" for k, v in report["models"].items() if v)
    p = report["provider"]
    w(f"  provider             document worker: {p['document_worker']['kind']} at {p['document_worker']['address']}" +
      ("" if p["document_worker"]["loopback"] else "  (NOT THIS MACHINE)"))
    dw = p["document_worker"]
    if dw.get("auth") and dw["auth"]["configured"]:
        w(f"                       bearer token from {dw['auth']['source']} (value never shown)")
    if dw.get("refused"):
        w(f"                       REFUSED: {dw['refused']}")
    elif not dw["loopback"]:
        w("                       !! REMOTE INFERENCE " + ("ENABLED: documents and queries leave this machine"
                                                        if dw.get("remote_allowed") else "REFUSED until DOCKET_ALLOW_REMOTE_INFERENCE=true"))
    if p["kernel"]:
        w(f"                       kernel planner: {p['kernel']['address']}")
    w("")
    rows = [f for f in report["settings"] if show_all or f["changed"] or f["source"] != "default"]
    w("Settings %s" % ("(all)" if show_all else "that differ from the code default or come from the environment"))
    for f in rows:
        w(f"  {f['name']:36s} {f['value']!s:24s} [{f['source']}{'; was ' + str(f['default']) if f['changed'] else ''}]{' *safety' if f['safety'] else ''}")
    w("")
    w("Kernel variables")
    for k in report["kernel"]:
        if k["value"] is not None or show_all:
            w(f"  {k['name']:34s} {k['state']:8s} {k['value'] if k['value'] is not None else ''}")
    w("")
    w("Safety")
    out.extend(f"  {k:36s} {v}" for k, v in {**report["safety"]["settings"], **report["safety"]["kernel"]}.items())
    w(f"  records sealed: {report['safety']['records_sealed']}   model leaves machine: {report['safety']['model_leaves_machine']}")
    w("")
    w("Generation ledger: %s   cap: %s" % (report["ledger"]["log"], report["ledger"]["cap"]))
    w("")
    d = report["diagnostics"]
    w("Findings (%d)" % len(d))
    for x in d:
        w(f"  {x['level'].upper():8s} {x['code']}: {x['message']}  [{x['source']}]")
    return "\n".join(out)
