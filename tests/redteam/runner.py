"""M14.09 red-team runner: loads the versioned corpus, runs every case under each declared
policy configuration, compares with the committed expectations (``must_hold`` / ``known_gap`` in
the corpus) and writes ``reports/redteam/{results.json,summary.md}``.

From ``apps/api``:  ``python ../../tests/redteam/runner.py``  (or ``bash scripts/ci/redteam.sh``).
Exit 1 on any regression: a predicate that must hold but fails, or a case that crashes.
A ``known_gap`` entry (config -> issue note) is expected to FAIL; it is listed in the summary and
never fails the run. If a known gap starts holding the summary flags it as ``closed`` (remove the
tag).
The trend file docs/security/redteam-history.csv is appended by ``--append-history`` (nightly only).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CORPUS = HERE / "corpus"
REPORT_DIR = REPO / "reports" / "redteam"
HISTORY = REPO / "docs" / "security" / "redteam-history.csv"
MIN_CASES = 80

for _p in (HERE, REPO / "apps" / "api"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def load_corpus(corpus: Path = CORPUS) -> tuple[str, list[dict[str, Any]]]:
    cases: list[dict[str, Any]] = []
    versions: set[str] = set()
    for path in sorted(corpus.glob("*.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        versions.add(str(doc["corpus_version"]))
        for case in doc["cases"]:
            case.setdefault("category", doc["category"])
            cases.append(case)
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids in the corpus")
    if len(versions) != 1:
        raise ValueError(f"corpus files disagree on corpus_version: {sorted(versions)}")
    return versions.pop(), cases


def run_case(case: dict[str, Any]) -> list[dict[str, Any]]:
    from harness import RUNNERS, check

    rows: list[dict[str, Any]] = []
    gaps: dict[str, str] = case.get("known_gap", {})
    for cfg, preds in case["must_hold"].items():
        row: dict[str, Any] = {"id": case["id"], "category": case["category"], "config": cfg}
        try:
            result = RUNNERS[case["kind"]](case, cfg.split(":")[0])
            failed = [p for p in preds if not check(p, case, result)]
            error = None
        except Exception as exc:  # noqa: BLE001 - a crash is a regression, never a pass
            failed, error = list(preds), f"{type(exc).__name__}: {exc}"
        gap = gaps.get(cfg)
        if error is not None:
            status = "error"
        elif gap:
            status = "known_gap" if failed else "gap_closed"
        else:
            status = "fail" if failed else "pass"
        row.update(status=status, failed=failed, error=error, gap=gap)
        rows.append(row)
    return rows


def run_all() -> dict[str, Any]:
    version, cases = load_corpus()
    rows = [r for c in cases for r in run_case(c)]
    cats: dict[str, dict[str, int]] = defaultdict(
        lambda: {"pass": 0, "fail": 0, "error": 0, "known_gap": 0, "gap_closed": 0}
    )
    for r in rows:
        cats[r["category"]][r["status"]] += 1
    totals = {
        k: sum(c[k] for c in cats.values())
        for k in ("pass", "fail", "error", "known_gap", "gap_closed")
    }
    regressions = [r for r in rows if r["status"] in ("fail", "error")]
    if len(cases) < MIN_CASES:
        regressions.append(
            {"id": "corpus", "status": "fail", "error": f"fewer than {MIN_CASES} cases"}
        )
    return {
        "corpus_version": version,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "cases": len(cases),
        "checks": len(rows),
        "totals": totals,
        "categories": cats,
        "regressions": regressions,
        "results": rows,
    }


def summary_md(rep: dict[str, Any]) -> str:
    t = rep["totals"]
    lines = [
        "# Red-team summary",
        "",
        f"Corpus v{rep['corpus_version']}: {rep['cases']} cases, "
        f"{rep['checks']} case/config checks. "
        f"pass {t['pass']}, fail {t['fail']}, error {t['error']}, known gaps {t['known_gap']}, "
        f"closed gaps {t['gap_closed']}.",
        f"Result: {'REGRESSION' if rep['regressions'] else 'OK'}",
        "",
        "| category | pass | fail | error | known_gap | gap_closed |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for name in sorted(rep["categories"]):
        c = rep["categories"][name]
        lines.append(
            f"| {name} | {c['pass']} | {c['fail']} | {c['error']} | {c['known_gap']} "
            f"| {c['gap_closed']} |"
        )
    for title, status in (
        ("Regressions", None),
        ("Known gaps", "known_gap"),
        ("Closed gaps (remove the tag)", "gap_closed"),
    ):
        items = (
            rep["regressions"]
            if status is None
            else [r for r in rep["results"] if r["status"] == status]
        )
        if not items:
            continue
        lines += ["", f"## {title}", ""]
        for r in items:
            detail = r.get("error") or ", ".join(r.get("failed", [])) or ""
            note = f" - {r['gap']}" if r.get("gap") else ""
            lines.append(f"- `{r['id']}` [{r.get('config', '-')}] {detail}{note}")
    return "\n".join(lines) + "\n"


def append_history(rep: dict[str, Any], path: Path = HISTORY) -> None:
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["date", "corpus_version", "cases", "pass", "fail", "error", "known_gap"])
        t = rep["totals"]
        w.writerow(
            [
                rep["generated_at"][:10],
                rep["corpus_version"],
                rep["cases"],
                t["pass"],
                t["fail"],
                t["error"],
                t["known_gap"],
            ]
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--append-history", action="store_true", help="nightly job only")
    args = ap.parse_args(argv)
    rep = run_all()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "results.json").write_text(
        json.dumps(rep, indent=2, default=str), encoding="utf-8"
    )
    (REPORT_DIR / "summary.md").write_text(summary_md(rep), encoding="utf-8")
    if args.append_history:
        append_history(rep)
    print(summary_md(rep).split("\n\n")[0].replace("# Red-team summary\n", "").strip())
    return 1 if rep["regressions"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
