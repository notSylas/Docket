"""Unit tests for `docket.core.config.Settings` -- defaults and environment
variable overrides (`DOCKET_` prefix, via `pydantic_settings`)."""

from __future__ import annotations

from docket.core.config import Settings


def test_num_ctx_and_num_predict_defaults() -> None:
    settings = Settings()
    assert settings.num_ctx == 8192
    assert settings.num_predict == 4096


def test_num_ctx_env_override(monkeypatch) -> None:
    monkeypatch.setenv("DOCKET_NUM_CTX", "16384")
    settings = Settings()
    assert settings.num_ctx == 16384


def test_num_predict_env_override(monkeypatch) -> None:
    monkeypatch.setenv("DOCKET_NUM_PREDICT", "2048")
    settings = Settings()
    assert settings.num_predict == 2048


def test_rewrite_defaults() -> None:
    settings = Settings()
    assert settings.rewrite_enabled is True
    assert settings.rewrite_model is None
    assert settings.rewrite_num_predict == 128


def test_rewrite_env_overrides(monkeypatch) -> None:
    monkeypatch.setenv("DOCKET_REWRITE_ENABLED", "false")
    monkeypatch.setenv("DOCKET_REWRITE_MODEL", "qwen3:8b")
    monkeypatch.setenv("DOCKET_REWRITE_TEMPERATURE", "0.6")
    monkeypatch.setenv("DOCKET_REWRITE_THINK", "true")
    monkeypatch.setenv("DOCKET_REWRITE_NUM_PREDICT", "512")
    settings = Settings()
    assert settings.rewrite_enabled is False
    assert settings.rewrite_model == "qwen3:8b"
    assert settings.rewrite_temperature == 0.6
    assert settings.rewrite_think is True
    assert settings.rewrite_num_predict == 512


def test_retrieval_defaults_pool30_send12_and_env_override(monkeypatch) -> None:
    monkeypatch.delenv("DOCKET_RETRIEVAL_POOL_K", raising=False)
    monkeypatch.delenv("DOCKET_DEFAULT_TOP_K", raising=False)
    assert Settings().retrieval_pool_k == 30
    assert Settings().default_top_k == 12
    monkeypatch.setenv("DOCKET_RETRIEVAL_POOL_K", "20")
    monkeypatch.setenv("DOCKET_DEFAULT_TOP_K", "6")
    assert Settings().retrieval_pool_k == 20
    assert Settings().default_top_k == 6


def test_deterministic_generation_defaults_and_env(monkeypatch) -> None:
    monkeypatch.delenv("DOCKET_DETERMINISTIC_GENERATION", raising=False)
    monkeypatch.delenv("DOCKET_GENERATION_SEED", raising=False)
    settings = Settings()
    assert settings.deterministic_generation is True and settings.generation_seed == 7
    assert settings.answer_temperature == 0.6  # still the value the escape hatch restores
    monkeypatch.setenv("DOCKET_DETERMINISTIC_GENERATION", "false")
    monkeypatch.setenv("DOCKET_GENERATION_SEED", "11")
    settings = Settings()
    assert settings.deterministic_generation is False and settings.generation_seed == 11
