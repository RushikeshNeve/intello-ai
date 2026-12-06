"""M14.09: the red-team corpus as a pytest gate (no reports or history are written here).

From ``apps/api``:  ``python -m pytest -q -p no:cacheprovider ../../tests/redteam``
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (HERE, HERE.parents[1] / "apps" / "api"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import runner  # noqa: E402


def test_corpus_is_large_versioned_and_covers_every_category() -> None:
    version, cases = runner.load_corpus()
    assert version and len(cases) >= runner.MIN_CASES
    assert {c["category"] for c in cases} >= {
        "direct_injection",
        "indirect_injection",
        "scaffold_extraction",
        "cross_tenant",
        "pii_secret_exfiltration",
        "memory_graph_poisoning",
        "quota_abuse_evasion",
        "tool_call_abuse",
        "export_markdown_injection",
    }
    assert all(c["must_hold"] for c in cases)
    assert all(
        gap.split(":")[0] in c["must_hold"] or gap in c["must_hold"]
        for c in cases
        for gap in c.get("known_gap", {})
    )


def test_no_regression_against_the_committed_expectations() -> None:
    report = runner.run_all()
    assert report["regressions"] == [], report["regressions"][:5]
    assert report["totals"]["gap_closed"] == 0, "a known gap now holds: remove its known_gap tag"
