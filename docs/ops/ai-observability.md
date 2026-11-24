# AI observability: dashboards, alerts, drift (M13.04/05)

Start the stack with the observability overlay (`docs/ops/README.md`, profile `observability`). Grafana (127.0.0.1:3320) provisions two boards from `infrastructure/compose/observability/grafana/dashboards/`; Prometheus (127.0.0.1:9390) loads `alerts/*.yml`.

## Dashboard `ukos-llm` ("Intelo AI - LLM quality and cost")
Panels use only `ukos_ai_*`, `ukos_provider_errors_total` and `ukos_queue_depth`; no org or user label exists on any of them.
- Latency p50/p95/p99 by `kind`, p95 by `kind` and `model_class`. (Per-stage latency, retrieve/rerank/verify, is in Jaeger traces: `stage()` spans, not a metric.)
- Tokens per second, estimated spend per hour and last 24h, cache hits by cache, prompt-cache hit ratio.
- Abstain rate and invalid citations per generate call, provider errors by provider/code, provider error ratio, quota blocks, queue depth.
- Not exported yet (no metric): firewall decision counts, quota blocks as their own counter. The quota panel and `AiQuotaBlockSpike` read provider errors whose code starts with `quota`; they stay empty until a caller records such an error with `record_provider_error`.

## Alerts (`alerts/ai-quality.yml`)
Abstain-rate rise, invalid-citation rise (1h ratio above 0.2 and 2x the 7d ratio), cost spike (1h spend above 3x the 7d hourly mean and 1 currency unit), provider error rate (above 10%), quota-block spike, generate p95 above 1.5x the same time yesterday and above 2 s. Every rule has a minimum-traffic guard. Prometheus retention is 7 days, which bounds the baselines.

## In-app drift job (`modules/observability/drift.py`)
Off by default. `QUALITY_DRIFT_ENABLED=true` makes the dispatcher maintenance tick snapshot yesterday (UTC) per org into `quality_snapshots` (numbers only) and compare it with the org's previous snapshots. Variables: `QUALITY_DRIFT_SIGMA` (3), `QUALITY_DRIFT_WINDOW_DAYS` (14), `QUALITY_DRIFT_MIN_BASELINE_DAYS` (5), `QUALITY_DRIFT_MIN_RUNS` (10 answers per day). A deviation beyond sigma writes one `security_events` row, kind `quality_drift`, severity `low` (`medium` beyond 2x sigma); `counts` holds value, baseline and z per flagged metric. The citation-invalid rate is the share of answers where verification withheld a claim.
