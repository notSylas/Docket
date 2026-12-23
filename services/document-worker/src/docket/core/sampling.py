"""Sampling options for every generation whose output becomes (part of) a grounded answer or an evidence plan.

One place decides temperature and seed so the call sites cannot drift apart. With `deterministic_generation` on (the default)
grounded answer synthesis runs at temperature 0 and every grounded call carries the fixed `generation_seed`, so the same
question over the same evidence gives the same text on the same model build. Turning it off (DOCKET_DETERMINISTIC_GENERATION=false)
restores the earlier behaviour exactly: `answer_temperature` for answers, no seed anywhere. Thinking and `num_predict` are
not touched here.
"""
from __future__ import annotations

from typing import Any


def sampling(settings: Any, *, temperature: float | None = None) -> dict[str, Any]:
    """Options for one grounded call. `temperature=None` means answer synthesis (the answer temperature unless deterministic)."""
    deterministic = bool(getattr(settings, "deterministic_generation", True))
    if temperature is None:
        temperature = 0.0 if deterministic else float(settings.answer_temperature)
    out: dict[str, Any] = {"temperature": temperature}
    if deterministic:
        out["seed"] = int(settings.generation_seed)
    return out
