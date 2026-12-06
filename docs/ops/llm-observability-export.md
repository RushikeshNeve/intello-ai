# LLM observability export (M13.06)

Optional. Disabled by default: a plain `docker compose up` and the plain `observability` overlay are unchanged.

## What is exported

The existing OTLP traces (M08.02/M13.01). GenAI spans: `ukos.generate`, `ukos.embed`, `ukos.retrieve`,
`ukos.rerank`, `ukos.verify`, `ukos.research.{plan,retrieve,synthesize,report}`, `ukos.graph.extract`.
Attributes are numbers, booleans and identifier-like strings only: model, provider, token counts, cost micros,
latency, cache hit, prompt version id and sha256, step seq, chunk counts.

## Redaction

There is nothing to redact: spans never carry prompt, answer, question, chunk or user text. `tracing_genai._safe`
drops any attribute that is not a number, bool or short identifier-like string, and a test asserts a canary
question never reaches an exported span. The collector additionally forwards only spans named `ukos.*`.
Prompt/answer inspection stays in the admin-only, redacted capture store (M13.02), not in these tools.

## Enable (Arize Phoenix, bundled)

```
docker compose -f compose.yaml -f compose.override.yaml \
  -f infrastructure/compose/observability.yml -f infrastructure/compose/llm-observability.yml \
  --profile observability --profile llm-observability up -d
```

Phoenix UI: `http://127.0.0.1:6006` (loopback only; the OTLP port is internal to the compose network).
The image is pinned (`PHOENIX_IMAGE`, default `arizephoenix/phoenix:version-8.20.0`); bump deliberately.
To require login set `PHOENIX_ENABLE_AUTH=true` and `PHOENIX_SECRET` (generate with `openssl rand -hex 32`,
keep it in your untracked `.env`). No keys are committed.

## Langfuse (self-hosted) instead

Langfuse v3 needs Postgres, Clickhouse, Redis and S3 storage, so it is not bundled; run it per its
self-hosting guide on the same compose network (internal only), create a project in its UI, and copy the
project public and secret keys (Settings, API keys). In `otel-collector-llm.yaml` change the `otlphttp/llm`
exporter to `endpoint: http://langfuse-web:3000/api/public/otel` and add
`headers: { Authorization: "Basic ${env:LANGFUSE_BASIC_AUTH}" }` where `LANGFUSE_BASIC_AUTH` is
`base64(public:secret)` (`printf '%s:%s' "$PK" "$SK" | base64`), supplied via the collector's environment.

## Disable

Drop the `-f ...llm-observability.yml` file and the `llm-observability` profile; the collector config returns
to Jaeger only. Config check: `docker compose ... config --quiet` validates with and without the profile.
