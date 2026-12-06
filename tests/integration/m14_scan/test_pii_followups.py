"""M14.04 follow-ups on PostgreSQL + RLS: PII settings API, masked indexing, cross-tenant."""

from __future__ import annotations

from catalog_support import World
from ret_support import Rig, search
from test_scan import CLEAN, KEYWORD, Pipe, pipe  # noqa: F401  (pipe: fixture)

PII_EMAIL = "jane.doe.private@example-corp.com"


def _doc_ids(world: World, query: str) -> list[str]:
    res = search(world, world.t.owner, query=query, mode="keyword")
    assert res.status == 200, res.body
    return [r["document_id"] for r in res.body["results"]]


def test_workspace_pii_settings_api_roles_audit_cross_tenant(world: World) -> None:
    api, path = world.api, world.path("/pii-settings")
    assert api.get(path, world.t.owner).body == {"record_counts": False, "mask_indexed": False}
    res = api.put(path, world.t.owner, {"record_counts": True, "mask_indexed": True})
    assert res.status == 200, res.body
    assert api.get(path, world.ws_admin).body == {"record_counts": True, "mask_indexed": True}
    rows = api.audit(res.request_id)
    assert rows[0]["metadata"]["action"] == "pii_settings"
    off = {"record_counts": False, "mask_indexed": False}
    assert api.put(path, world.viewer, off).status == 403
    assert api.put(path, world.foreign.owner, off).status == 404
    assert api.put(path, world.t.owner, {"record_counts": 1}).status == 422


def test_org_pii_outbound_api_and_cross_tenant(world: World) -> None:
    api, url = world.api, f"/v1/orgs/{world.org_id}/ai-policy/pii"
    assert api.get(url, world.t.member).status == 403
    res = api.put(url, world.t.owner, {"pii_outbound": "redact", "pii_restore": True})
    assert res.status == 200, res.body
    body = api.get(url, world.t.admin).body
    assert (body["pii_outbound"], body["pii_restore"], body["pii_secrets"]) == (
        "redact",
        True,
        "block",
    )
    assert body["provider_zero_retention"] is True
    assert body["is_default"] is False
    assert api.audit(res.request_id)[0]["event_type"] == "org.ai_policy.updated"
    assert api.put(url, world.t.owner, {"pii_outbound": "nope"}).status == 422
    assert api.get(url, world.foreign.owner).status == 404
    assert api.put(url, world.t.member, {"pii_outbound": "off"}).status == 403


def test_mask_indexed_masks_chunks_and_citation_text(
    world: World,
    rig: Rig,
    pipe: Pipe,  # noqa: F811
) -> None:
    flags = {"record_counts": False, "mask_indexed": True}
    res = world.api.put(world.path("/pii-settings"), world.t.owner, flags)
    assert res.status == 200, res.body
    # The PII sits at the start so it is inside the (truncated) search snippet; other tests in
    # this module index CLEAN too, so search a word only this document has and keep its results.
    doc, _claim, result = pipe.ingest(f"Contact {PII_EMAIL} quokkamask.\n\n" + CLEAN)
    assert result.detail == "published"
    rig.wait_searchable(rig.org_scope(world.org_id), world.ws, "quokkamask")
    found = search(world, world.t.owner, query="quokkamask", mode="keyword")
    mine = [r for r in found.body["results"] if r["document_id"] == str(doc.id)]
    assert mine, found.body
    texts = " ".join(s["text"] for r in mine for s in r["snippets"])
    assert PII_EMAIL not in texts
    assert "[EMAIL_1]" in texts
    assert str(doc.id) not in _doc_ids(world, "jane.doe.private")  # raw value does not match
