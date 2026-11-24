"""Quality drift job (M13.05): daily per-org quality snapshots and deviation flags.

OFF by default (``QUALITY_DRIFT_ENABLED=true`` turns the dispatcher maintenance hook on). For one
finished UTC day and one org it stores NUMBERS ONLY, derived from existing run metadata: abstain
rate, citation-invalid rate (share of answers where verification withheld a claim, a proxy: the
verification summary keeps counts, never text), mean chat latency, tokens per answer and mean
citations (retrieval hits) per answer. A metric that sits more than ``sigma`` standard deviations
from the org's own rolling baseline (the previous ``window`` snapshots) is flagged as one
``security_events`` row of kind ``quality_drift`` (severity ``low``, ``medium`` beyond 2 x sigma).
Nothing leaves the org: every read and write runs under that org's RLS context.
"""

from __future__ import annotations

import json
import os
import statistics
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Final

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

METRICS: Final = (
    "abstain_rate",
    "citation_invalid_rate",
    "mean_latency_ms",
    "tokens_per_answer",
    "retrieval_hits_mean",
)
# Smallest believable spread per metric: keeps a flat baseline (std 0) from flagging noise.
_RATE_FLOOR: Final = 0.03
_REL_FLOOR: Final = 0.10  # for non-rate metrics: 10 % of the baseline mean


@dataclass(frozen=True)
class DriftConfig:
    enabled: bool = False
    sigma: float = 3.0
    window: int = 14
    min_baseline: int = 5
    min_runs: int = 10

    @classmethod
    def from_env(cls) -> DriftConfig:
        env = os.environ
        return cls(
            enabled=env.get("QUALITY_DRIFT_ENABLED", "false").lower() in ("1", "true", "yes"),
            sigma=float(env.get("QUALITY_DRIFT_SIGMA", "3")),
            window=int(env.get("QUALITY_DRIFT_WINDOW_DAYS", "14")),
            min_baseline=int(env.get("QUALITY_DRIFT_MIN_BASELINE_DAYS", "5")),
            min_runs=int(env.get("QUALITY_DRIFT_MIN_RUNS", "10")),
        )


@dataclass(frozen=True)
class Deviation:
    metric: str
    value: float
    mean: float
    z: float


def evaluate(
    today: Mapping[str, float],
    history: Sequence[Mapping[str, float]],
    cfg: DriftConfig,
) -> list[Deviation]:
    """Metrics of ``today`` beyond ``cfg.sigma`` std-devs of ``history`` (pure)."""
    if len(history) < cfg.min_baseline:
        return []
    out: list[Deviation] = []
    for metric in METRICS:
        series = [float(h[metric]) for h in history]
        mean = statistics.fmean(series)
        std = statistics.pstdev(series)
        floor = _RATE_FLOOR if metric.endswith("_rate") else max(abs(mean) * _REL_FLOOR, 1e-9)
        z = (float(today[metric]) - mean) / max(std, floor)
        if abs(z) > cfg.sigma:
            out.append(Deviation(metric, float(today[metric]), mean, z))
    return out


def severity_for(devs: Sequence[Deviation], cfg: DriftConfig) -> str:
    return "medium" if any(abs(d.z) > 2 * cfg.sigma for d in devs) else "low"


_DAY_SQL = text("SELECT * FROM quality_day_stats(:o, :a, :b)")


def compute_day(session: Session, org_id: uuid.UUID, day: date) -> dict[str, float] | None:
    """One org-day of aggregate numbers (definer function), or None without answers."""
    a = datetime.combine(day, time.min, tzinfo=UTC)
    row = session.execute(_DAY_SQL, {"o": org_id, "a": a, "b": a + timedelta(days=1)}).one()
    runs = int(row[0])
    if runs == 0:
        return None
    return {
        "runs": float(runs),
        "abstain_rate": float(row[1]),
        "citation_invalid_rate": float(row[2]),
        "mean_latency_ms": float(row[3]),
        "tokens_per_answer": float(row[4]) / runs,
        "retrieval_hits_mean": float(row[5]),
    }


def snapshot_org(
    session: Session, org_id: uuid.UUID, day: date, cfg: DriftConfig
) -> list[Deviation]:
    """Store the org-day snapshot (once) and flag deviations. Returns the deviations flagged."""
    today = compute_day(session, org_id, day)
    if today is None or today["runs"] < cfg.min_runs:
        return []
    inserted = session.execute(
        text(
            "INSERT INTO quality_snapshots (org_id, day, runs, abstain_rate, citation_invalid_rate,"
            " mean_latency_ms, tokens_per_answer, retrieval_hits_mean)"
            " VALUES (:o, :d, :runs, :abstain_rate, :citation_invalid_rate, :mean_latency_ms,"
            " :tokens_per_answer, :retrieval_hits_mean) ON CONFLICT DO NOTHING RETURNING 1"
        ),
        {"o": org_id, "d": day, "runs": int(today["runs"]), **{m: today[m] for m in METRICS}},
    ).first()
    if inserted is None:  # already evaluated: never flag a day twice
        return []
    rows = session.execute(
        text(
            "SELECT abstain_rate, citation_invalid_rate, mean_latency_ms, tokens_per_answer,"
            " retrieval_hits_mean FROM quality_snapshots WHERE day < :d AND runs >= :min_runs"
            " ORDER BY day DESC LIMIT :n"
        ),
        {"d": day, "min_runs": cfg.min_runs, "n": cfg.window},
    ).all()
    history = [dict(zip(METRICS, map(float, r), strict=True)) for r in rows]
    devs = evaluate(today, history, cfg)
    if devs:
        counts: dict[str, float | int] = {"runs": int(today["runs"]), "metrics": len(devs)}
        for d in devs:
            counts[f"{d.metric}_value"] = round(d.value, 4)
            counts[f"{d.metric}_baseline"] = round(d.mean, 4)
            counts[f"{d.metric}_z"] = round(d.z, 2)
        session.execute(
            text(
                "INSERT INTO security_events (id, org_id, kind, severity, counts)"
                " VALUES (:i, :o, 'quality_drift', :s, CAST(:c AS jsonb))"
            ),
            {
                "i": uuid.uuid4(),
                "o": org_id,
                "s": severity_for(devs, cfg),
                "c": json.dumps(counts),
            },
        )
    return devs


def run_daily(engine: Engine, *, day: date | None = None, cfg: DriftConfig | None = None) -> int:
    """Maintenance entry: snapshot ``day`` (default: yesterday, UTC) for every org that answered.
    Returns the number of orgs flagged. No-op unless enabled."""
    from app.workers.worker_db import system_connection, worker_session

    cfg = cfg or DriftConfig.from_env()
    if not cfg.enabled:
        return 0
    target = day or (datetime.now(UTC).date() - timedelta(days=1))
    since = datetime.combine(target, time.min, tzinfo=UTC)
    with system_connection(engine) as conn:
        orgs = list(conn.execute(text("SELECT quality_active_orgs(:s)"), {"s": since}).scalars())
    flagged = 0
    for org_id in orgs:
        with worker_session(engine, org_id) as session:
            if snapshot_org(session, org_id, target, cfg):
                flagged += 1
    return flagged
