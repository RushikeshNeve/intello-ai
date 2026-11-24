"""M13.05 drift evaluation (pure): a synthetic jump flags, noise does not."""

from __future__ import annotations

import random

import pytest

from app.modules.observability.drift import METRICS, DriftConfig, evaluate, severity_for

CFG = DriftConfig(enabled=True)


def _day(rng: random.Random, **over: float) -> dict[str, float]:
    base = {
        "abstain_rate": 0.10 + rng.uniform(-0.01, 0.01),
        "citation_invalid_rate": 0.05 + rng.uniform(-0.01, 0.01),
        "mean_latency_ms": 2000 + rng.uniform(-80, 80),
        "tokens_per_answer": 900 + rng.uniform(-30, 30),
        "retrieval_hits_mean": 4 + rng.uniform(-0.2, 0.2),
    }
    base.update(over)
    return base


def test_jump_is_flagged_and_noise_is_not() -> None:
    rng = random.Random(7)  # noqa: S311 - deterministic test data
    history = [_day(rng) for _ in range(14)]
    assert evaluate(_day(rng), history, CFG) == []
    devs = evaluate(_day(rng, abstain_rate=0.45), history, CFG)
    assert [d.metric for d in devs] == ["abstain_rate"]
    assert devs[0].z > CFG.sigma
    assert severity_for(devs, CFG) == "medium"  # far beyond 2 x sigma
    mild = evaluate(_day(rng, abstain_rate=0.20), history, CFG)
    assert mild
    assert severity_for(mild, CFG) == "low"


def test_flat_baseline_and_short_history_do_not_flag() -> None:
    flat = [dict.fromkeys(METRICS, 0.1) for _ in range(10)]
    assert evaluate(dict.fromkeys(METRICS, 0.11), flat, CFG) == []
    assert evaluate(dict.fromkeys(METRICS, 9.0), flat[:3], CFG) == []


def test_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QUALITY_DRIFT_ENABLED", raising=False)
    assert DriftConfig.from_env().enabled is False
