"""Shadow mode: the answer is identical with the flag on or off, a failing
verifier cannot break it, and the default configuration leaves it untouched."""

from __future__ import annotations

import pytest
import json
from pathlib import Path

from sqlalchemy import Engine

from docket.core.config import Settings
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.verification import shadow as shadow_module
from tests.unit import test_query_service as base
from tests.unit.test_query_service import CHUNK_TEXT, _index_chunk, _service

built = base.built  # the fixture, re-exported so pytest finds it in this module


def _ask(engine: Engine, tmp_path: Path, built: dict, settings, answer_template: str, **kwargs):
    gateway = FakeInferenceGateway()
    table = _index_chunk(engine, tmp_path, gateway, built)
    label = f"[report.pdf #{built['chunk_id'][:12]}]"
    gateway.canned_response = answer_template.format(label=label)
    service = _service(engine, table, gateway, built, settings=settings)
    return service.ask(CHUNK_TEXT, mode=QueryMode.FAST, **kwargs), gateway


def _frozen(result):
    return (
        result.answer, [c.model_dump() for c in result.citations], result.abstained,
        result.validation_warnings, result.mode, result.abstention_reason,
        [g.model_dump() for g in result.evidence_grants],
    )


ANSWER = "Reciprocal Rank Fusion combines multiple ranked search results into one. {label}"


def test_default_settings_leave_the_pipeline_untouched(migrated_sqlite_engine, tmp_path, built, monkeypatch):
    assert Settings().claim_verification_shadow is False and Settings().claim_verification_semantic is False
    called = []
    monkeypatch.setattr(shadow_module, "shadow_verify", lambda **k: called.append(k))
    import docket.intelligence.query.service as service_module
    monkeypatch.setattr(service_module, "shadow_verify", lambda **k: called.append(k))
    result, _ = _ask(migrated_sqlite_engine, tmp_path, built, Settings(), ANSWER)
    assert called == [] and result.claim_verification is None and not result.abstained


def test_flag_on_is_byte_identical_for_answer_citations_and_abstain(migrated_sqlite_engine, tmp_path, built):
    off, _ = _ask(migrated_sqlite_engine, tmp_path, built, Settings(claim_verification_shadow=False), ANSWER)
    # the same index again in a fresh tmp dir keeps the two runs independent
    on, _ = _ask(migrated_sqlite_engine, tmp_path / "on", built, Settings(claim_verification_shadow=True), ANSWER)
    assert _frozen(on) == _frozen(off)
    assert json.dumps(_frozen(on)) == json.dumps(_frozen(off))
    assert off.claim_verification is None
    record = on.claim_verification
    assert record["mode"] == "shadow" and record["rollup"] in {"verified", "unverified", "flagged"}
    assert record["claims"] and record["claims"][0]["citations"] == [on.citations[0].citation_label]


def test_a_raising_verifier_does_not_break_the_answer(migrated_sqlite_engine, tmp_path, built, monkeypatch):
    off, _ = _ask(migrated_sqlite_engine, tmp_path, built, Settings(), ANSWER)

    def boom(*a, **k):
        raise RuntimeError("verifier exploded")

    monkeypatch.setattr(shadow_module, "verify_answer", boom)
    on, _ = _ask(migrated_sqlite_engine, tmp_path / "on", built, Settings(claim_verification_shadow=True), ANSWER)
    assert _frozen(on) == _frozen(off) and on.claim_verification is None

    import docket.intelligence.query.service as service_module
    monkeypatch.setattr(service_module, "shadow_verify", boom)  # even if shadow_verify itself raised
    on2, _ = _ask(migrated_sqlite_engine, tmp_path / "on2", built, Settings(claim_verification_shadow=True), ANSWER)
    assert _frozen(on2) == _frozen(off) and on2.claim_verification is None


def test_abstention_is_not_verified_and_stays_an_abstention(migrated_sqlite_engine, tmp_path, built):
    result, _ = _ask(migrated_sqlite_engine, tmp_path, built, Settings(claim_verification_shadow=True), "An uncited draft.")
    assert result.abstained and result.claim_verification is None


PARAPHRASE = "RRF merges several ranked result lists into a single list. {label}"


@pytest.mark.without_publication_gate
def test_semantic_flag_only_adds_calls_after_the_answer(migrated_sqlite_engine, tmp_path, built):
    off, g_off = _ask(migrated_sqlite_engine, tmp_path, built, Settings(), PARAPHRASE)
    on, g_on = _ask(migrated_sqlite_engine, tmp_path / "on", built,
                    Settings(claim_verification_shadow=True, claim_verification_semantic=True), PARAPHRASE)
    assert _frozen(on) == _frozen(off)
    # the fake gateway answers the verifier call with the canned (non-JSON) text: INSUFFICIENT, not an error
    assert len(g_on.generate_calls) == len(g_off.generate_calls) + 1
    assert on.claim_verification["claims"][0]["verdict"] == "INSUFFICIENT"
    assert on.claim_verification["claims"][0]["method"] == "semantic"
    _, g_shadow = _ask(migrated_sqlite_engine, tmp_path / "s", built, Settings(claim_verification_shadow=True), PARAPHRASE)
    assert len(g_shadow.generate_calls) == len(g_off.generate_calls)  # deterministic shadow makes no model call


def test_shadow_verify_never_raises_on_bad_inputs():
    class BadResolver:
        def resolve_many(self, ids):
            raise OSError("db gone")

    assert shadow_module.shadow_verify(answer="x y z", abstained=False, cited=[("[a #1]", "c1")], resolver=BadResolver()) is None
    assert shadow_module.shadow_verify(answer="x y z", abstained=True, cited=[], resolver=None) is None
    assert shadow_module.shadow_verify(answer="", abstained=False, cited=[], resolver=None) is None


def test_deadline_stops_semantic_calls(monkeypatch):
    from docket.intelligence.verification.models import Claim, Verdict
    from docket.intelligence.verification.semantic import StubSemanticVerifier

    stub = StubSemanticVerifier()
    deadline = shadow_module._Deadline(stub, -1.0)
    assert deadline.verify(Claim(text="x"), []).verdict is Verdict.INSUFFICIENT and stub.calls == []
