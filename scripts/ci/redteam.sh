#!/usr/bin/env bash
# M14.09 continuous red-team suite: runs the attack corpus (tests/redteam/corpus) against the real prompt /
# verification / firewall / retrieval-scope code with scripted model stubs. No database or network.
# Writes reports/redteam/{results.json,summary.md}; exit 1 on any regression vs the committed expectations.
#
#   bash scripts/ci/redteam.sh                    # local run
#   bash scripts/ci/redteam.sh --append-history   # nightly job only (appends docs/security/redteam-history.csv)
set -eu
cd "$(dirname "${BASH_SOURCE[0]}")/../../apps/api"
if [ -n "${UV_PROJECT_ENVIRONMENT:-}" ] || command -v uv >/dev/null 2>&1; then
  exec uv run --no-sync python ../../tests/redteam/runner.py "$@"
fi
exec python ../../tests/redteam/runner.py "$@"
