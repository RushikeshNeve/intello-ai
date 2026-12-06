"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { SurfaceCard } from "@/components/ui/surface";
import { useToast } from "@/components/ui/toast";
import { useApiFetcher } from "@/lib/query/provider";
import { invalid, isRecord, requestJson, str, type ApiPath, type Fetcher } from "@/features/organizations/api/http";
import { actionError } from "./permissions";

export const OUTBOUND_MODES = ["off", "redact", "block"] as const;
export const SECRET_MODES = ["block", "redact"] as const;

export type PiiOutbound = { pii_outbound: string; pii_restore: boolean; pii_secrets: string; provider_zero_retention: boolean };
export type PiiWorkspace = { record_counts: boolean; mask_indexed: boolean };

const bool = (v: Record<string, unknown>, k: string): boolean => {
  if (typeof v[k] !== "boolean") invalid();
  return v[k] as boolean;
};
export function parseOutbound(v: unknown): PiiOutbound {
  if (!isRecord(v)) invalid();
  return { pii_outbound: str(v, "pii_outbound"), pii_restore: bool(v, "pii_restore"), pii_secrets: str(v, "pii_secrets"), provider_zero_retention: bool(v, "provider_zero_retention") };
}
export function parseWorkspace(v: unknown): PiiWorkspace {
  if (!isRecord(v)) invalid();
  return { record_counts: bool(v, "record_counts"), mask_indexed: bool(v, "mask_indexed") };
}

const orgPath = (o: string) => `/v1/orgs/${encodeURIComponent(o)}/ai-policy/pii` as ApiPath;
const wsPath = (o: string, w: string) => `/v1/orgs/${encodeURIComponent(o)}/workspaces/${encodeURIComponent(w)}/pii-settings` as ApiPath;
const put = (body: unknown): RequestInit => ({ method: "PUT", body: JSON.stringify(body), headers: { "content-type": "application/json" } });
export const getOutbound = (f: Fetcher, o: string) => requestJson(f, orgPath(o), parseOutbound);
export const putOutbound = (f: Fetcher, o: string, d: PiiOutbound) => requestJson(f, orgPath(o), parseOutbound, put(d));
export const getWorkspacePii = (f: Fetcher, o: string, w: string) => requestJson(f, wsPath(o, w), parseWorkspace);
export const putWorkspacePii = (f: Fetcher, o: string, w: string, d: PiiWorkspace) => requestJson(f, wsPath(o, w), parseWorkspace, put(d));

/** Org owners/admins: what personal data may leave to a hosted AI provider. Default: off. */
export function PiiOutboundPanel({ orgId }: { orgId: string }) {
  const fetcher = useApiFetcher();
  const q = useQuery({ queryKey: ["org", orgId, "pii-outbound"], retry: false, queryFn: () => getOutbound(fetcher, orgId) });
  return (
    <SurfaceCard className="grid gap-3 p-5" data-testid="pii-outbound-panel">
      <h2 className="text-card-title font-semibold">Personal data sent to hosted AI</h2>
      <p className="text-sm text-text-secondary">Applies only to hosted providers. Local models never receive anything different. Matched values are never logged.</p>
      {q.isPending ? <Skeleton className="h-24 w-full" /> : q.isError ? <p role="alert" className="text-sm text-danger">{actionError(q.error)}</p> : <OutboundForm key={q.dataUpdatedAt} orgId={orgId} initial={q.data} />}
    </SurfaceCard>
  );
}

function OutboundForm({ orgId, initial }: { orgId: string; initial: PiiOutbound }) {
  const fetcher = useApiFetcher();
  const qc = useQueryClient();
  const toast = useToast();
  const [draft, setDraft] = useState<PiiOutbound>(initial);
  const [error, setError] = useState<string | null>(null);
  const set = (patch: Partial<PiiOutbound>) => setDraft((d) => ({ ...d, ...patch }));
  const save = useMutation({
    mutationFn: () => putOutbound(fetcher, orgId, draft),
    onSuccess: (p) => {
      setError(null);
      qc.setQueryData(["org", orgId, "pii-outbound"], p);
      toast.push({ title: "Personal-data settings saved", tone: "success" });
    },
    onError: (e) => setError(actionError(e)),
  });
  return (
    <form className="grid gap-3" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="grid gap-1.5">
          <Label htmlFor="pii-outbound">Personal data in prompts</Label>
          <Select id="pii-outbound" value={draft.pii_outbound} onChange={(e) => set({ pii_outbound: e.target.value })}>
            {OUTBOUND_MODES.map((m) => <option key={m} value={m}>{m}</option>)}
          </Select>
          <p className="text-meta text-text-secondary">off: sent as is. redact: replaced by placeholders. block: the request is refused.</p>
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="pii-secrets">Secrets and keys</Label>
          <Select id="pii-secrets" value={draft.pii_secrets} onChange={(e) => set({ pii_secrets: e.target.value })}>
            {SECRET_MODES.map((m) => <option key={m} value={m}>{m}</option>)}
          </Select>
          <p className="text-meta text-text-secondary">Used when the setting on the left is not off.</p>
        </div>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={draft.pii_restore} onChange={(e) => set({ pii_restore: e.target.checked })} /> Put the original values back into answers
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={draft.provider_zero_retention} onChange={(e) => set({ provider_zero_retention: e.target.checked })} /> Ask providers not to retain requests (zero retention flag; verify the provider terms)
      </label>
      <Button type="submit" className="w-fit" disabled={save.isPending} data-testid="pii-outbound-save">Save</Button>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    </form>
  );
}

/** Workspace admins: record PII counts per document and optionally mask PII in indexed text. */
export function PiiWorkspacePanel({ orgId, workspaceId, canEdit }: { orgId: string; workspaceId: string; canEdit: boolean }) {
  const fetcher = useApiFetcher();
  const q = useQuery({ queryKey: ["ws", workspaceId, "pii"], retry: false, enabled: canEdit, queryFn: () => getWorkspacePii(fetcher, orgId, workspaceId) });
  if (!canEdit) return null;
  return (
    <SurfaceCard className="grid gap-3 p-5" data-testid="pii-workspace-panel">
      <h2 className="text-card-title font-semibold">Personal data in documents</h2>
      {q.isPending ? <Skeleton className="h-16 w-full" /> : q.isError ? <p role="alert" className="text-sm text-danger">{actionError(q.error)}</p> : <WorkspaceForm key={q.dataUpdatedAt} orgId={orgId} workspaceId={workspaceId} initial={q.data} />}
    </SurfaceCard>
  );
}

function WorkspaceForm({ orgId, workspaceId, initial }: { orgId: string; workspaceId: string; initial: PiiWorkspace }) {
  const fetcher = useApiFetcher();
  const qc = useQueryClient();
  const toast = useToast();
  const [draft, setDraft] = useState<PiiWorkspace>(initial);
  const [error, setError] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: () => putWorkspacePii(fetcher, orgId, workspaceId, draft),
    onSuccess: (p) => {
      setError(null);
      qc.setQueryData(["ws", workspaceId, "pii"], p);
      toast.push({ title: "Document settings saved", tone: "success" });
    },
    onError: (e) => setError(actionError(e)),
  });
  return (
    <form className="grid gap-3" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={draft.record_counts} onChange={(e) => setDraft({ ...draft, record_counts: e.target.checked })} /> Record how many personal-data items each document contains (counts by type only)
      </label>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={draft.mask_indexed} onChange={(e) => setDraft({ ...draft, mask_indexed: e.target.checked })} /> Mask personal data in indexed text
      </label>
      <p className="text-meta text-text-secondary">
        Masking applies to documents indexed after the change; re-index to mask existing ones. Originals stay in storage, but search, citations and the evidence viewer show masked text, so searching for a raw value (such as an email address) will not find it.
      </p>
      <Button type="submit" className="w-fit" disabled={save.isPending} data-testid="pii-workspace-save">Save</Button>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
    </form>
  );
}
