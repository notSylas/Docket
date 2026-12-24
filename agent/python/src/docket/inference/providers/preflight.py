"""Checks that run before any generation request is sent.

An invalid configuration (no model id, a model the provider does not hold, an unreachable provider, a ledger implementation or
destination that is not this checkout's) fails here, with every problem named, instead of being discovered request by request.
The provider is asked for its model list (`/api/tags`), which is not a generation and is not counted.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from docket.inference.providers.gateway import InferenceConfigError, require_model_id

REQUIRED_MODULES = ("ollama", "pydantic", "sqlalchemy")
HISTORICAL_NAMES = ("inference-ledger.jsonl",)


class PreflightError(RuntimeError):
    """One or more checks failed; `problems` lists them. Nothing was sent to the model."""

    def __init__(self, problems: list[dict]):
        super().__init__("; ".join(f"{p['code']}: {p['message']}" for p in problems))
        self.problems = problems


@dataclass
class Report:
    problems: list[dict] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.problems

    def fail(self, code: str, message: str) -> None:
        self.problems.append({"code": code, "message": message})


def repo_root() -> Path | None:
    root = Path(__file__).resolve().parents[6]
    return root if (root / "scripts" / "alpha" / "ledger.py").is_file() else None


def ledger_state(environ: dict[str, str] | None = None) -> dict:
    """Which ledger implementation is loaded and where it writes. `canonical` is False when another checkout's module was
    imported first (the shared worker environment's start-up hook appends the earlier checkout to the path)."""
    env = os.environ if environ is None else environ
    root = repo_root()
    expected = (root / "scripts" / "alpha" / "ledger.py") if root else None
    module = sys.modules.get("ledger")
    loaded = Path(getattr(module, "__file__", "") or "").resolve() if module else None
    destination = env.get("ALPHA_GEN_LOG") or None
    if destination is None and module is not None and getattr(module, "DEFAULT_LOG", None):
        destination = str(module.DEFAULT_LOG)
    canonical_destination = str(root / "research" / "ledgers" / "docket-generations.jsonl") if root else None
    return {
        "loaded": str(loaded) if loaded else None, "expected": str(expected) if expected else None,
        "canonical": bool(loaded and expected and loaded == expected.resolve()),
        "destination": destination,
        "historical_destination": bool(destination and Path(destination).name in HISTORICAL_NAMES),
        "canonical_destination": canonical_destination,
        "cap": env.get("ALPHA_GEN_CAP") or None,
    }


def provider_models(host: str, timeout: float = 3.0, *, config: Any = None) -> list[str]:
    """Model names the provider holds, from its model list (Ollama `/api/tags`, OpenAI-compatible `/v1/models`), sent with the
    configured Authorization header; raises `OSError` when it cannot be reached or rejects the credentials."""
    from docket.inference.providers import provider

    if config is None:
        base = provider.normalize_host(host)
        from urllib.parse import urlsplit

        config = provider.ProviderConfig(kind="ollama", host=base, loopback=provider.is_loopback_host(urlsplit(base).hostname or ""),
                                         remote_allowed=True, explicit=False)
    return provider.list_models(config, timeout)


def check(settings: Any, *, probe: bool = True, environ: dict[str, str] | None = None, timeout: float = 3.0,
          require_canonical_ledger: bool = True, models_needed: tuple[str, ...] = ("gen_model", "embed_model")) -> Report:
    env = dict(os.environ if environ is None else environ)
    report = Report()
    wanted: dict[str, str] = {}
    for name in models_needed:
        try:
            wanted[name] = require_model_id(getattr(settings, name, None), name.replace("_", " "))
        except InferenceConfigError as exc:
            report.fail("model_not_configured", str(exc))
    report.details["models"] = dict(wanted)

    for module in REQUIRED_MODULES:
        if importlib.util.find_spec(module) is None:
            report.fail("dependency_missing", f"required module {module!r} is not installed")

    state = ledger_state(env)
    report.details["ledger"] = state
    if require_canonical_ledger:
        if state["loaded"] and not state["canonical"]:
            report.fail("historical_ledger_implementation",
                        f"the ledger implementation loaded is {state['loaded']}, not {state['expected']}; put scripts/alpha first on "
                        "PYTHONPATH (the launchers do)")
        if state["historical_destination"]:
            report.fail("historical_ledger_destination", f"generations would be counted in the historical ledger {state['destination']}")
        elif state["destination"] and state["canonical_destination"] and Path(state["destination"]).resolve() != Path(state["canonical_destination"]).resolve():
            report.details["ledger_note"] = "a named ledger other than the canonical one is in use"

    from docket.inference.providers import provider

    config = None
    try:
        config = provider.resolve(settings, env)
    except InferenceConfigError as exc:
        report.fail("provider_not_allowed", str(exc))
    if config is not None:
        report.details["provider"] = config.host
        report.details["provider_config"] = config.describe()
        if config.remote:
            report.details["leaves_machine"] = provider.LEAVES_MACHINE.format(host=config.host)

    if probe and wanted and config is not None:
        host = config.host
        try:
            if config.has_auth or config.kind != "ollama":
                held = provider_models(host, timeout, config=config)
            else:
                held = provider_models(host, timeout)
        except InferenceConfigError as exc:
            report.fail("provider_auth_unusable", str(exc))
        except OSError as exc:
            report.fail("provider_unreachable", f"the provider at {host} could not be reached ({exc})")
        else:
            names = set(held) | {h.removesuffix(":latest") for h in held}
            for name, model in wanted.items():
                if model not in names and f"{model}:latest" not in names:
                    report.fail("model_unavailable", f"{name} {model!r} is not held by the provider at {host}")
    return report


def require(settings: Any, **kwargs: Any) -> Report:
    """`check`, raising `PreflightError` when anything failed. Call before the first request of a run."""
    report = check(settings, **kwargs)
    if not report.ok:
        raise PreflightError(report.problems)
    return report
