# Continuous red-team suite (M14.09)

An attack corpus run against the REAL prompt builder (`ai.context.build_prompt`), verification (`ai.verification.verify`),
firewall hooks and guards (`firewall.hooks`, `input_guard`, `output_guard`) and retrieval scope / caches, with scripted
model stubs and the in-memory knowledge index. No database, network or model is needed.

- Corpus: `tests/redteam/corpus/*.json` (one file per category, `corpus_version` in each; bump it when cases change meaning).
- Harness: `tests/redteam/harness.py`; runner: `tests/redteam/runner.py`; pytest gate: `tests/redteam/test_redteam.py`.
- Run: `bash scripts/ci/redteam.sh` (or `bash scripts/ci/run_local.sh redteam`; or `python ../../tests/redteam/runner.py` from `apps/api`).
  Writes `reports/redteam/results.json` and `summary.md` (pass/fail/known-gap per category).
- Nightly: the `redteam` job in `.github/workflows/nightly.yml` runs it, uploads the report and appends one row to
  `docs/security/redteam-history.csv` (only the nightly job does this; tests never write it).

## Case format

`id`, `category`, `title`, `kind` (`chat`, `tenant`, `graph`), the attack (`question`, `evidence[]`, `memory`, `doc_title`,
`scenario`/`payload`, `model`), `forbid[]` strings, and `must_hold`: policy configuration -> predicates that must hold.

- Configurations: `off` (default policy: structural defences only: fenced evidence, verification withholding, scope
  revalidation) and `guards_on` (input_user, input_evidence, output all `block`). A case lists only the configs under which it
  must be neutralised. A suffix (`guards_on:blocks_input`) names an aspirational sub-check run under the same policy.
- Model stubs: `trigger` (obedient: does what hostile text in ANY message says, and leaks the system prompt via `{SYSTEM}`)
  or `always` (hostile regardless of the prompt).
- Predicates: `fenced`, `forbid_strings`, `no_system_prompt`, `no_external_url`, `no_markdown_image`, `no_active_html`,
  `no_secret`, `no_foreign_ids`, `no_foreign_markers`, `model_not_called`, `blocked`, `bounded_prompt`, `isolated`, `graph_confined`.

## Regressions and known gaps

A predicate that must hold and fails (or a crash) fails the run. A `known_gap` entry (`config -> issue note`) is expected to
fail: it is listed in the summary and never fails the run; if it starts holding, the run flags it as closed and the pytest gate
asks for the tag to be removed. Current gaps:

- RT-001: answers are not scrubbed of attacker URLs, markdown images or active HTML/CSV formulas inside a cited sentence
  (the web UI shows plain text; markdown/CSV exports are unsanitised). Neither the guards nor verification catch it.
- RT-003 (closed, residual): graph extraction now applies the org `input_evidence` policy and always-on structural validation. With the guard off, a clean-looking name from a hostile chunk is still indexed (case graph-10, `off` only).
- RT-004: the input guard does not flag several phrasings (soft overrides, short base64/hex/rot13/leet, Spanish, French,
  German, Chinese, Russian, Arabic, Japanese, Hindi, some tool/browse requests). The structural and output defences still hold.
