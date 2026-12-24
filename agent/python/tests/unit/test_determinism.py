"""Every generation whose output becomes (part of) a grounded answer or an evidence plan is deterministic by default
(temperature 0, fixed seed), and the backend translations carry those options. Scripted gateways only: no model is called."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from docket.core.config import Settings
from docket.core.sampling import sampling


def test_sampling_helper_defaults_and_escape_hatch():
    on, off = Settings(), Settings(deterministic_generation=False)
    assert sampling(on) == {"temperature": 0.0, "seed": 7}
    assert sampling(on, temperature=0.3) == {"temperature": 0.3, "seed": 7}
    assert sampling(off) == {"temperature": 0.6}  # the earlier answer sampling, unseeded
    assert sampling(off, temperature=0.0) == {"temperature": 0.0}
    assert sampling(Settings(generation_seed=99))["seed"] == 99


class _Gw:
    def __init__(self, reply="{}"):
        self.calls, self.reply = [], reply

    def generate(self, **kw):
        self.calls.append(kw)
        return self.reply


def test_table_plan_call_carries_temperature_zero_and_seed():
    from docket.intelligence.tables.query import TableQuery

    gw = _Gw('{"operation": "none"}')
    tq = TableQuery(SimpleNamespace(), gw, seed=7)
    tq._plan_call("q?", [])
    assert gw.calls[0]["options"]["temperature"] == 0.0 and gw.calls[0]["options"]["seed"] == 7
    gw2 = _Gw()
    TableQuery(SimpleNamespace(), gw2)._plan_call("q?", [])
    assert "seed" not in gw2.calls[0]["options"]  # unseeded caller: the earlier behaviour


def test_bound_planner_call_options():
    from docket.intelligence.tables import bound

    src = open(bound.__file__).read()
    assert "sampling(settings, temperature=0.0)" in src


def test_semantic_verifier_options():
    from docket.intelligence.verification.models import Claim, EvidenceItem
    from docket.intelligence.verification.semantic import LlmSemanticVerifier

    gw = _Gw('{"verdict": "insufficient", "quote": "", "reason": "x"}')
    LlmSemanticVerifier(gw, seed=7).verify(Claim(text="Sales were 5."), [EvidenceItem("L", "c", "d.pdf", "Sales were 5.")])
    assert gw.calls[0]["options"]["temperature"] == 0.0 and gw.calls[0]["options"]["seed"] == 7
    gw = _Gw('{"verdict": "insufficient", "quote": "", "reason": "x"}')
    LlmSemanticVerifier(gw).verify(Claim(text="Sales were 5."), [EvidenceItem("L", "c", "d.pdf", "Sales were 5.")])
    assert "seed" not in gw.calls[0]["options"]


def test_ollama_gateway_forwards_temperature_and_seed_and_adds_only_context_defaults(monkeypatch):
    from docket.inference.providers import gateway as g

    seen = {}

    class Backend:
        def generate(self, **kw):
            seen.update(kw)
            return {"response": "ok"}

    gw = g.OllamaGateway(config=Settings())
    monkeypatch.setattr(gw, "_backend", lambda: Backend())
    gw._generate_response(system="s", prompt="p", options={**sampling(Settings()), "num_predict": 64}, think=False)
    assert seen["options"]["temperature"] == 0.0 and seen["options"]["seed"] == 7
    assert seen["options"]["num_predict"] == 64 and seen["think"] is False  # thinking / num_predict untouched


def test_openai_compat_translation_carries_temperature_and_seed():
    from docket.inference.providers.openai_compat import OpenAICompatibleGateway

    gw = OpenAICompatibleGateway.__new__(OpenAICompatibleGateway)
    gw._settings = Settings()
    body = gw._payload("m", [{"role": "user", "content": "x"}], {"options": {**sampling(Settings()), "num_predict": 64}})
    assert body["temperature"] == 0.0 and body["seed"] == 7 and body["max_tokens"] == 64


def _svc(**settings):
    from docket.intelligence.query.service import QueryService
    from docket.inference.providers.gateway import FakeInferenceGateway

    gw = FakeInferenceGateway(canned_response="{}")
    svc = QueryService(engine=None, table=None, gateway=gw, resolver=None, settings=Settings(**settings))  # type: ignore[arg-type]
    return svc, gw


def test_compute_plan_call_options():
    svc, gw = _svc()
    svc._plan_call("q?", [])
    assert gw.generate_calls[0]["options"]["temperature"] == 0.0 and gw.generate_calls[0]["options"]["seed"] == 7
    assert gw.generate_calls[0]["think"] is False  # thinking behaviour unchanged
    svc, gw = _svc(deterministic_generation=False)
    svc._plan_call("q?", [])
    assert gw.generate_calls[0]["options"] == {"temperature": 0.0, "num_predict": Settings().compute_num_predict}


def test_answer_options_all_call_sites_share_one_helper():
    svc, _ = _svc()
    assert svc._answer_opts()["options"] == {"temperature": 0.0, "seed": 7}
    svc, _ = _svc(deterministic_generation=False, answer_temperature=0.4)
    assert svc._answer_opts()["options"] == {"temperature": 0.4}
    assert svc._answer_opts()["think"] is Settings().answer_think  # thinking untouched


def test_every_generation_call_site_in_the_answer_and_plan_paths_uses_the_helper():
    """A new literal answer temperature in these modules would reintroduce sampling; fail loudly."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "src" / "docket"
    for rel in ("intelligence/query/service.py", "intelligence/query/execution.py", "intelligence/query/intent_exec.py",
                "intelligence/tables/bound.py", "intelligence/tables/query.py", "intelligence/verification/semantic.py"):
        assert "answer_temperature" not in (root / rel).read_text(), rel  # only core/sampling.py reads it
        assert not re.search(r'"temperature":\s*(?:0\.[1-9]|[1-9])', (root / rel).read_text()), rel
