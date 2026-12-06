# M13 contracts: AI observability

## M13.01 GenAI traces
- `core/tracing_genai.py`; hooked in `UsageRecorder.record` (`on_usage`, same numbers as the usage event, no second counting), try/except wrapped. Spans only when `OTEL_ENABLED` (else a plain `yield`); metrics always on.
- Spans `ukos.generate|embed` (back-dated by `latency_ms`): `gen_ai.system`, `gen_ai.request.model`, `gen_ai.operation.name`, `gen_ai.usage.input_tokens|output_tokens`, `ukos.cache.hit|cost.micros|prompt.version_id|prompt.sha256|quota.state|latency_ms`. Stages: `with tracing_genai.stage("retrieve"|"rerank"|"verify", ...)`; attrs are numbers/bools/identifier-like strings only, anything else is dropped (never pass text).
- Callers set `set_prompt(version_id, sha256)` / `set_quota_state(s)` (contextvars) before the model call; `record_cache_hit(cache)`, `record_abstain()`, `record_citation_invalid(n)`, `record_provider_error(provider, code)` feed the counters.
- Metrics in `tracing.metrics()`: `ukos_ai_request_duration_seconds{kind,model_class,outcome}`, `ukos_ai_tokens_total{kind,direction}`, `ukos_ai_cost_micros_total`, `ukos_ai_cache_hits_total{cache}`, `ukos_ai_abstain_total`, `ukos_ai_citation_invalid_total`, `ukos_provider_errors_total{provider,code}`. Outcome is "ok" for metered events; failures go through `record_provider_error`.
- Wired at integration: `ai/chat.py` wraps retrieval in `stage("retrieve")` and verification in `stage("verify")`, calls `set_prompt` after `prompts.resolve`, `record_abstain()` for every abstained answer and `record_citation_invalid(n)` for citation numbers that point at no usable evidence; the embedding cache calls `record_cache_hit("embedding"|"embedding_query")`. Research and graph runs are not staged yet (follow-up).

## M13.02/03 capture and feedback
- Capture is OFF by default. `ai_policies.capture_mode` (`off|redacted|full_admin_only`) and `capture_retention_days` (1-90, default 14); admin API `GET/PUT /v1/orgs/{o}/ai-captures/settings`.
- `ai_run_captures` (migration 0020, FORCE RLS): redacted prompt messages + answer (hard-limited 32k/16k chars), evidence `chunk_ids` and `document_ids`, `expires_at`. Written by the chat worker after a completed run (best effort, never logged); read/deleted by org owners/admins only (`GET /ai-captures`, `GET|DELETE /ai-captures/{id}`).
- Redaction: `app.modules.firewall.pii.redact` when present (its `RedactionResult.text`, then the built-in regex on top; a detector error falls back), else the built-in conservative regex (`capture.builtin_redact`: emails, 8+ digit runs, key-like tokens). `full_admin_only` stores unredacted.
- Lifetime: dispatcher sweep calls `ai_run_captures_sweep()` (definer) for expired rows; `deny_in_postgres` (document deletion) deletes captures whose `document_ids` contain the document, in the same transaction.
- `answer_feedback` (migration 0021): one row per (message, user), rating `up|down`, reason code only for `down` (wrong_answer, wrong_citation, missing_info, unsafe, other), no free text; RLS: own rows, owners/admins read all.
- API: `PUT|GET /v1/orgs/{o}/chat/messages/{id}/feedback` (message must be the caller's: concealed 404); `GET /v1/orgs/{o}/feedback/review-queue` (admins): down-voted run ids + chunk ids (cited chunks plus captured evidence) in golden-set review shape.
- Web: `features/chat/feedback-buttons.tsx` thumbs + reason select on assistant messages.
- Migrations chain on `0019c_shadow_runs`; coordinator re-chains. Shared additive edits: `core/models.py` (table list + imports), `main.py`, `dispatcher.py`, `knowledge/deletion.py`, `chat.py`, m04 schema test chain/grants.

## M13.04/05 dashboards, alerts, drift
- Board `ukos-llm` (`grafana/dashboards/ukos-llm.json`) and `alerts/ai-quality.yml` (mounted into Prometheus via `rule_files`); a unit test checks every referenced metric exists in `tracing.metrics()` (plus `ukos_queue_depth`). No quota/firewall counters exist yet; the quota panel and alert key on provider-error codes `quota*`.
- Migration `0029_quality_snapshots` (chains on 0028): `quality_snapshots(org_id, day, runs, 5 numeric metrics)` FORCE RLS; definer fns `quality_active_orgs(since)` and `quality_day_stats(org, from, to)` (the worker has no user context, so chat RLS would hide answers); `security_events.kind` gains `quality_drift`.
- `modules/observability/drift.py`: `run_daily(engine)` is called from the dispatcher maintenance tick, off unless `QUALITY_DRIFT_ENABLED`; idempotent per org-day (flags only when the snapshot row is newly inserted).
- Shared additive edits: `core/models.py` (table list), `observability/models.py`, `firewall/abuse_models.py` (kind), `dispatcher.py`, `observability.yml` + `prometheus.yml` (rules mount), m03/m04 migration-chain tests, m03 grants list.

## M13.06
- Optional export: `infrastructure/compose/llm-observability.yml` (profile `llm-observability`, overlay on `observability.yml`) adds Phoenix (pinned `arizephoenix/phoenix:version-8.20.0`, UI on 127.0.0.1:6006) and swaps the collector config for `observability/otel-collector-llm.yaml` (second pipeline, only `ukos.*` spans). Off by default; docs `docs/ops/llm-observability-export.md` (Langfuse variant, keys env-driven, none committed).
- Follow-up (4) done: research stages `ukos.research.plan|retrieve|synthesize|report` (attrs `seq`, `subquery_budget`) in `ResearchExecutor._run`, `ukos.graph.extract` (`chunks`) in `graph/tasks.py`; `set_prompt` called for both. Same `stage()` no-op when OTEL is off; test `tests/research/test_research_spans.py` (canary).
