"""M13.04/05: provisioned dashboards and alert rules are well-formed and use only real metrics."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from app.core import tracing

OBS = Path(__file__).resolve().parents[4] / "infrastructure" / "compose" / "observability"
# Exported outside tracing.metrics(): the queue-depth collector in start_metrics_listener.
EXTRA = {"ukos_queue_depth"}
_NAME = re.compile(r"\b(ukos_[a-z0-9_]+)")
_RECORDED = re.compile(r"\bukos:[a-z0-9_]+")


def _known() -> set[str]:
    pytest.importorskip("prometheus_client")
    known = set(EXTRA)
    for m in tracing.metrics().values():
        base = m._name  # prometheus_client stores the name without the _total suffix
        known |= {base, f"{base}_total", f"{base}_bucket", f"{base}_count", f"{base}_sum"}
    return known


def _used(expr: str) -> set[str]:
    return set(_NAME.findall(_RECORDED.sub("", expr)))


def test_dashboard_loads_and_uses_existing_metrics() -> None:
    path = OBS / "grafana" / "dashboards" / "ukos-llm.json"
    text = path.read_text(encoding="utf-8")
    board: dict[str, Any] = json.loads(text)
    assert board["uid"] == "ukos-llm"
    assert len(board["panels"]) >= 10
    assert "org_id" not in text
    assert "user_id" not in text
    known = _known()
    for panel in board["panels"]:
        assert panel["datasource"]["uid"] == "ukos-prom"
        for target in panel["targets"]:
            missing = _used(target["expr"]) - known
            assert not missing, (panel["title"], missing)


def test_alert_rules_are_structurally_valid() -> None:
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load((OBS / "alerts" / "ai-quality.yml").read_text(encoding="utf-8"))
    known = _known()
    alerts: set[str] = set()
    records: set[str] = set()
    rules = [r for g in doc["groups"] for r in g["rules"]]
    for rule in rules:
        assert rule["expr"].count("(") == rule["expr"].count(")")
        if "record" in rule:
            records.add(rule["record"])
            continue
        assert rule["labels"]["severity"] in ("warning", "critical")
        assert rule["annotations"]["summary"]
        assert rule["annotations"]["description"]
        assert re.fullmatch(r"\d+[smh]", rule["for"])
        alerts.add(rule["alert"])
    for rule in rules:
        assert not _used(rule["expr"]) - known, rule
        assert set(_RECORDED.findall(rule["expr"])) <= records
        assert "org_id" not in rule["expr"]
        assert "user_id" not in rule["expr"]
    assert alerts >= {
        "AiAbstainRateRise",
        "AiCitationInvalidRateRise",
        "AiCostSpike",
        "AiProviderErrorRate",
        "AiQuotaBlockSpike",
        "AiLatencyP95Regression",
    }
    assert "/etc/prometheus/alerts/*.yml" in (OBS / "prometheus.yml").read_text(encoding="utf-8")
