"""M13.06: research runs emit stage spans (plan, retrieve, synthesize, report), numbers/ids only."""

from __future__ import annotations

import contextlib
import uuid
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("opentelemetry.sdk")
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core import tracing, tracing_genai
from app.modules.research import planner as research_planner
from app.modules.research import repo as research_repo
from app.modules.research import runtime
from app.modules.research.repo import StepRow

CANARY = "CANARY-question-text-do-not-leak"


def _run(monkeypatch: pytest.MonkeyPatch, otel: bool) -> InMemorySpanExporter:
    exp = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exp))
    monkeypatch.setattr(tracing, "_otel_ready", otel)
    monkeypatch.setattr(tracing_genai, "_tracer", lambda: provider.get_tracer("t"))
    steps = [
        StepRow(1, "search", CANARY, "pending", {}),
        StepRow(2, "synthesize", CANARY, "pending", {}),
        StepRow(3, "report", None, "pending", {}),
    ]
    row = SimpleNamespace(
        limits={"timeout_seconds": 60}, usage={}, scope_snapshot={}, question=CANARY
    )
    monkeypatch.setattr(research_repo, "load_for_run", lambda s, f: (row, steps))
    monkeypatch.setattr(research_repo, "update_step", lambda *a, **k: None)
    monkeypatch.setattr(research_planner, "subquery_budget", lambda limits: 1)
    ex: Any = runtime.ResearchExecutor.__new__(runtime.ResearchExecutor)
    ex.fence = None
    ex._check = lambda: None
    ex._clock = lambda: 0.0
    ex._remaining = lambda: 10.0
    ex._session = lambda: contextlib.nullcontext()
    ex._plan = lambda q: None
    ex._search = lambda s: None
    ex._synthesize = lambda s, b: None
    ex._report = lambda s, b: "done"
    ex._current_seq = None
    ex.claim = SimpleNamespace(org_id=uuid.uuid4())
    assert ex._run() == "done"
    return exp


def test_research_emits_stage_spans_without_text(monkeypatch: pytest.MonkeyPatch) -> None:
    exp = _run(monkeypatch, True)
    names = {s.name for s in exp.get_finished_spans()}
    assert {
        "ukos.research.plan",
        "ukos.research.retrieve",
        "ukos.research.synthesize",
        "ukos.research.report",
    } <= names
    dump: Any = [(s.name, dict(s.attributes or {}), s.events) for s in exp.get_finished_spans()]
    assert CANARY not in repr(dump)


def test_research_no_spans_when_off(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _run(monkeypatch, False).get_finished_spans() == ()
