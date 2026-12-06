"""M13.05 drift job on PostgreSQL + RLS: spike flagged once, noise not, numbers only, per-org."""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from catalog_support import World
from m03_support import make_url
from sqlalchemy import Engine, create_engine, text

from app.modules.observability.drift import DriftConfig, run_daily
from app.workers.worker_db import worker_session

CFG = DriftConfig(enabled=True, min_runs=10)
START = date(2026, 6, 1)


@pytest.fixture(scope="session")
def worker_engine(stack, migrated) -> Iterator[Engine]:  # type: ignore[no-untyped-def]
    engine = create_engine(make_url(stack, "worker"), pool_pre_ping=True)
    yield engine
    engine.dispose()


def _seed_day(
    engine: Engine, org: uuid.UUID, ws: uuid.UUID, user: uuid.UUID, day: date, abstained: int
) -> None:
    """12 assistant answers on ``day``; ``abstained`` of them abstained. Content is irrelevant."""
    thread = uuid.uuid4()
    at = datetime(day.year, day.month, day.day, 10, tzinfo=UTC)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO chat_threads (id, org_id, workspace_id, created_by)"
                " VALUES (:t, :o, :w, :u)"
            ),
            {"t": thread, "o": org, "w": ws, "u": user},
        )
        for i in range(12):
            status = "abstained" if i < abstained else "grounded"
            conn.execute(
                text(
                    "INSERT INTO chat_messages (id, org_id, thread_id, role, content, citations,"
                    " verification, created_at) VALUES (:m, :o, :t, 'assistant', 'secret text',"
                    " CAST(:c AS jsonb), CAST(:v AS jsonb), :at)"
                ),
                {
                    "m": uuid.uuid4(),
                    "o": org,
                    "t": thread,
                    "c": '[{"a": 1}, {"a": 2}]',
                    "v": json.dumps({"status": status, "withheld_count": 0, "flagged_count": 0}),
                    "at": at,
                },
            )
            conn.execute(
                text(
                    "INSERT INTO usage_events (id, org_id, user_id, kind, provider, model,"
                    " tokens_in, tokens_out, latency_ms, created_at)"
                    " VALUES (:i, :o, :u, 'chat', 'local', 'm', 800, 100, 2000, :at)"
                ),
                {"i": uuid.uuid4(), "o": org, "u": user, "at": at},
            )


def _events(engine: Engine, org: uuid.UUID) -> list[tuple[str, str, dict[str, float]]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT kind, severity, counts FROM security_events WHERE org_id = :o"),
            {"o": org},
        ).all()
    return [(r[0], r[1], r[2]) for r in rows]


def test_spike_flagged_once_noise_not_and_orgs_isolated(
    world: World, worker_engine: Engine
) -> None:
    a, b = world.org_id, world.foreign.org_id
    ua, ub = world.t.owner.id, world.foreign.owner.id
    days = [START + timedelta(days=i) for i in range(8)]
    for i, d in enumerate(days):
        noise = i % 2  # 1 or 0 abstained of 12
        _seed_day(world.engine, a, world.ws, ua, d, 12 if i == 7 else noise)  # spike on last day
        _seed_day(world.engine, b, world.foreign_ws, ub, d, noise)
    for d in days:
        run_daily(worker_engine, day=d, cfg=CFG)
    run_daily(worker_engine, day=days[-1], cfg=CFG)  # idempotent: no second event

    ev_a = _events(world.engine, a)
    assert len(ev_a) == 1
    kind, severity, counts = ev_a[0]
    assert kind == "quality_drift"
    assert severity in ("low", "medium")
    assert counts["abstain_rate_z"] > 3
    assert all(isinstance(v, int | float) for v in counts.values())  # numbers only
    assert _events(world.engine, b) == []  # org B only had noise

    with worker_session(worker_engine, a) as session:
        assert session.execute(text("SELECT count(*) FROM quality_snapshots")).scalar_one() == 8
        other = session.execute(
            text("SELECT count(*) FROM quality_snapshots WHERE org_id = :o"), {"o": b}
        ).scalar_one()
        assert other == 0  # RLS: org A's context never sees org B's snapshots
    with world.engine.connect() as conn:
        cols = conn.execute(
            text(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'quality_snapshots' AND data_type NOT IN"
                " ('double precision', 'integer', 'date', 'uuid', 'timestamp with time zone')"
            )
        ).all()
    assert cols == []  # no text columns at all
