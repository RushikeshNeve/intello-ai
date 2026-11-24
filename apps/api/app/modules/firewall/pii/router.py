"""Admin API for PII settings (M14.04 follow-up). Audit metadata holds flags/ids only.

* ``GET/PUT /v1/orgs/{o}/ai-policy/pii``  outbound guard + provider zero-retention (org owner/admin)
* ``GET/PUT /v1/orgs/{o}/workspaces/{w}/pii-settings``  ``record_counts`` / ``mask_indexed``
  (workspace admin). ``mask_indexed`` applies to documents indexed AFTER the change: re-index to
  mask existing ones. Originals stay in the object store; the index holds masked text, so a search
  for the raw value will not match it.
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.api.deps import Tenant, TenantRequest, not_found
from app.modules.ai import policy_store
from app.modules.audit import AuditEventType, record_event
from app.modules.authorization.policy import Action
from app.modules.documents import catalog_service as svc
from app.modules.firewall.pii.ingest import IngestPiiSettings, load_workspace_settings
from app.modules.firewall.pii.models import WorkspacePiiSettings
from app.modules.organizations import service
from app.modules.organizations.service import OrgAccess

router = APIRouter(prefix="/v1/orgs", tags=["pii"])

TARGET = "pii_settings"


class OutboundIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pii_outbound: Literal["off", "redact", "block"]
    pii_restore: bool = False
    pii_secrets: Literal["block", "redact"] = "block"
    provider_zero_retention: bool = True


class OutboundOut(OutboundIn):
    is_default: bool


class WorkspaceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_counts: bool
    mask_indexed: bool


def _access(tenant: TenantRequest, session: Session, org_id: uuid.UUID) -> OrgAccess:
    access = service.load_org_access(session, org_id, tenant.user_id)
    if access is None:
        raise not_found()
    access.require(Action.ORG_UPDATE, target_type=TARGET)
    return access


def _outbound_out(stored: policy_store.StoredPolicy) -> OutboundOut:
    p = stored.policy
    return OutboundOut(
        pii_outbound=p.pii_outbound,  # type: ignore[arg-type]
        pii_restore=p.pii_restore,
        pii_secrets=p.pii_secrets,  # type: ignore[arg-type]
        provider_zero_retention=p.provider_zero_retention,
        is_default=stored.is_default,
    )


@router.get("/{org_id}/ai-policy/pii", response_model=OutboundOut)
def get_outbound(tenant: Tenant, org_id: uuid.UUID) -> OutboundOut:
    with tenant.transaction(org_id) as session:
        _access(tenant, session, org_id)
        return _outbound_out(policy_store.load_stored_policy(session, org_id))


@router.put("/{org_id}/ai-policy/pii", response_model=OutboundOut)
def put_outbound(tenant: Tenant, org_id: uuid.UUID, body: OutboundIn) -> OutboundOut:
    with tenant.transaction(org_id) as session:
        _access(tenant, session, org_id)
        stored = policy_store.save_pii_policy(
            session,
            org_id,
            pii_outbound=body.pii_outbound,
            pii_restore=body.pii_restore,
            pii_secrets=body.pii_secrets,
            provider_zero_retention=body.provider_zero_retention,
            updated_by=tenant.user_id,
        )
        record_event(
            session,
            event_type=AuditEventType.ORG_AI_POLICY_UPDATED,
            actor_user_id=tenant.user_id,
            org_id=org_id,
            target_type=TARGET,
            target_id=str(org_id),
            outcome="success",
            request_id=tenant.request_id,
            metadata={"action": "pii_outbound", **body.model_dump()},
        )
        return _outbound_out(stored)


def _ws_admin(
    tenant: TenantRequest, session: Session, org_id: uuid.UUID, workspace_id: uuid.UUID
) -> svc.WorkspaceCtx:
    ctx = svc.resolve_workspace(tenant, session, org_id, workspace_id, Action.WORKSPACE_UPDATE)
    ctx.require(Action.WORKSPACE_UPDATE, target_type=TARGET, target_id=str(workspace_id))
    return ctx


@router.get("/{org_id}/workspaces/{workspace_id}/pii-settings", response_model=WorkspaceIn)
def get_workspace(tenant: Tenant, org_id: uuid.UUID, workspace_id: uuid.UUID) -> WorkspaceIn:
    with tenant.transaction(org_id) as session:
        _ws_admin(tenant, session, org_id, workspace_id)
        s: IngestPiiSettings = load_workspace_settings(session, workspace_id)
    return WorkspaceIn(record_counts=s.record_counts, mask_indexed=s.mask_indexed)


@router.put("/{org_id}/workspaces/{workspace_id}/pii-settings", response_model=WorkspaceIn)
def put_workspace(
    tenant: Tenant, org_id: uuid.UUID, workspace_id: uuid.UUID, body: WorkspaceIn
) -> WorkspaceIn:
    with tenant.transaction(org_id) as session:
        ctx = _ws_admin(tenant, session, org_id, workspace_id)
        stmt = pg_insert(WorkspacePiiSettings).values(
            workspace_id=workspace_id,
            org_id=org_id,
            record_counts=body.record_counts,
            mask_indexed=body.mask_indexed,
            updated_by=tenant.user_id,
        )
        session.execute(
            stmt.on_conflict_do_update(
                index_elements=[WorkspacePiiSettings.workspace_id],
                set_={
                    "record_counts": stmt.excluded.record_counts,
                    "mask_indexed": stmt.excluded.mask_indexed,
                    "updated_by": stmt.excluded.updated_by,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
        )
        svc.audit(
            tenant,
            session,
            AuditEventType.DOCUMENT_UPDATED,
            ctx=ctx,
            document_id=workspace_id,
            metadata={"action": "pii_settings", **body.model_dump()},
        )
    return body
