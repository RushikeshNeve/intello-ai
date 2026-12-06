"""M14.04 follow-ups: ``ai_policies.provider_zero_retention`` and API-writable PII columns.

* ``provider_zero_retention`` (default true): send the provider's zero-retention flag (OpenAI
  ``store: false``) on hosted calls.
* The app role may now UPDATE the M14.04 columns (``pii_outbound``, ``pii_restore``,
  ``pii_secrets``) and the new flag; the existing ``ai_policies`` RLS (owner/admin write) applies.

Revision ID: 0030_pii_followups
Revises: 0029_quality_snapshots
Create Date: 2026-11-24
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence

from alembic import context, op

revision: str = "0030_pii_followups"
down_revision: str | None = "0029_quality_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE_PATTERN = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
COLS = "pii_outbound, pii_restore, pii_secrets, provider_zero_retention"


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


def upgrade() -> None:
    app = _role("app_role", "POSTGRES_APP_USER", "ukos_app")
    op.execute(
        "ALTER TABLE ai_policies ADD COLUMN provider_zero_retention boolean NOT NULL DEFAULT true"
    )
    op.execute(f'GRANT UPDATE ({COLS}) ON ai_policies TO "{app}"')


def downgrade() -> None:
    app = _role("app_role", "POSTGRES_APP_USER", "ukos_app")
    op.execute(
        f'REVOKE UPDATE (pii_outbound, pii_restore, pii_secrets) ON ai_policies FROM "{app}"'
    )
    op.execute("ALTER TABLE ai_policies DROP COLUMN provider_zero_retention")
