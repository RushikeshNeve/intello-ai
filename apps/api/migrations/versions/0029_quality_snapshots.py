"""M13.05 daily quality snapshots and the ``quality_drift`` security event kind.

* ``quality_snapshots``: one row per (org, UTC day), numbers only (rates, means, counts).
  FORCE RLS by org. Written by the worker role (drift job); read by the API role.
* ``quality_active_orgs(since)`` and ``quality_day_stats(org, from, to)``: SECURITY DEFINER (the
  worker has no user context, so chat visibility rules would hide every answer); they return org ids
  and aggregate numbers only.
* ``security_events.kind`` also accepts ``quality_drift``.

Revision ID: 0029_quality_snapshots
Revises: 0028_org_hosted_optin
Create Date: 2026-11-24
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence

from alembic import context, op

revision: str = "0029_quality_snapshots"
down_revision: str | None = "0028_org_hosted_optin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CUR_ORG = "nullif(current_setting('app.current_org_id', true), '')::uuid"
ROLE_PATTERN = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
FN = "quality_active_orgs(timestamptz)"
FN2 = "quality_day_stats(uuid, timestamptz, timestamptz)"


def _role(name: str, env_var: str, default: str) -> str:
    value = (
        context.config.attributes.get(name)
        or context.get_x_argument(as_dictionary=True).get(name)
        or os.environ.get(env_var)
        or default
    )
    if not ROLE_PATTERN.fullmatch(value):
        raise ValueError(f"invalid {name} name")
    return str(value)


SCHEMA_SQL = """
CREATE TABLE quality_snapshots (
    org_id uuid NOT NULL,
    day date NOT NULL,
    runs integer NOT NULL,
    abstain_rate double precision NOT NULL,
    citation_invalid_rate double precision NOT NULL,
    mean_latency_ms double precision NOT NULL,
    tokens_per_answer double precision NOT NULL,
    retrieval_hits_mean double precision NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_quality_snapshots PRIMARY KEY (org_id, day),
    CONSTRAINT fk_quality_snapshots_org_id FOREIGN KEY (org_id)
        REFERENCES organizations (id) ON DELETE CASCADE
);
ALTER TABLE security_events DROP CONSTRAINT ck_security_events_kind;
ALTER TABLE security_events ADD CONSTRAINT ck_security_events_kind
    CHECK (kind IN ('abuse_anomaly', 'canary_hit', 'quality_drift'));
CREATE FUNCTION quality_active_orgs(since timestamptz) RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT DISTINCT org_id FROM public.chat_messages
    WHERE role = 'assistant' AND created_at >= since
$$;
CREATE FUNCTION quality_day_stats(p_org uuid, p_from timestamptz, p_to timestamptz)
RETURNS TABLE (runs bigint, abstain_rate double precision, citation_invalid_rate double precision,
               mean_latency_ms double precision, tokens_total double precision,
               retrieval_hits_mean double precision)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    WITH ans AS (
        SELECT verification, citations FROM public.chat_messages
        WHERE org_id = p_org AND role = 'assistant' AND created_at >= p_from AND created_at < p_to),
    use AS (
        SELECT tokens_in + tokens_out AS tokens, latency_ms FROM public.usage_events
        WHERE org_id = p_org AND kind = 'chat' AND created_at >= p_from AND created_at < p_to)
    SELECT (SELECT count(*) FROM ans),
      (SELECT coalesce(avg((verification->>'status' = 'abstained')::int), 0)::float8 FROM ans),
      (SELECT coalesce(avg((coalesce((verification->>'withheld_count')::int, 0) > 0)::int), 0)
         ::float8 FROM ans),
      (SELECT coalesce(avg(latency_ms), 0)::float8 FROM use),
      (SELECT coalesce(sum(tokens), 0)::float8 FROM use),
      (SELECT coalesce(avg(jsonb_array_length(citations)), 0)::float8 FROM ans)
$$;
"""


def upgrade() -> None:
    app = _role("app_role", "POSTGRES_APP_USER", "ukos_app")
    worker = _role("worker_role", "POSTGRES_WORKER_USER", "ukos_worker")
    op.execute(SCHEMA_SQL)
    op.execute("ALTER TABLE quality_snapshots ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE quality_snapshots FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY quality_snapshots_org ON quality_snapshots USING (org_id = {CUR_ORG})"
        f" WITH CHECK (org_id = {CUR_ORG})"
    )
    op.execute(f'GRANT SELECT ON quality_snapshots TO "{app}"')
    op.execute(f'GRANT SELECT, INSERT ON quality_snapshots TO "{worker}"')
    op.execute(f"REVOKE ALL ON FUNCTION {FN} FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION {FN} TO "{worker}"')
    op.execute(f"REVOKE ALL ON FUNCTION {FN2} FROM PUBLIC")
    op.execute(f'GRANT EXECUTE ON FUNCTION {FN2} TO "{worker}"')


def downgrade() -> None:
    op.execute(f"DROP FUNCTION IF EXISTS {FN2}")
    op.execute(f"DROP FUNCTION IF EXISTS {FN}")
    op.execute("DELETE FROM security_events WHERE kind = 'quality_drift'")
    op.execute("ALTER TABLE security_events DROP CONSTRAINT ck_security_events_kind")
    op.execute(
        "ALTER TABLE security_events ADD CONSTRAINT ck_security_events_kind"
        " CHECK (kind IN ('abuse_anomaly', 'canary_hit'))"
    )
    op.execute("DROP TABLE IF EXISTS quality_snapshots")
