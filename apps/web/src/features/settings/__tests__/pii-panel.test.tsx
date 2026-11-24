// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { PiiOutboundPanel, PiiWorkspacePanel } from "../pii-panel";
import { jsonResponse, mount, O, W } from "./helpers";

afterEach(cleanup);
const ORG = O.split("/").pop() as string;
const WS = W.split("/").pop() as string;

describe("PII panels", () => {
  it("org admin saves outbound settings", async () => {
    const out = { pii_outbound: "off", pii_restore: false, pii_secrets: "block", provider_zero_retention: true, is_default: true };
    const put = vi.fn(() => jsonResponse(200, { ...out, pii_outbound: "redact" }));
    mount(<PiiOutboundPanel orgId={ORG} />, { [`GET ${O}/ai-policy/pii`]: () => jsonResponse(200, out), [`PUT ${O}/ai-policy/pii`]: put });
    await userEvent.selectOptions(await screen.findByLabelText("Personal data in prompts"), "redact");
    await userEvent.click(screen.getByTestId("pii-outbound-save"));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
  });

  it("workspace panel saves masking and is hidden for non-admins", async () => {
    const put = vi.fn(() => jsonResponse(200, { record_counts: false, mask_indexed: true }));
    mount(<PiiWorkspacePanel orgId={ORG} workspaceId={WS} canEdit />, { [`GET ${W}/pii-settings`]: () => jsonResponse(200, { record_counts: false, mask_indexed: false }), [`PUT ${W}/pii-settings`]: put });
    await userEvent.click(await screen.findByLabelText(/Mask personal data/));
    await userEvent.click(screen.getByTestId("pii-workspace-save"));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    cleanup();
    mount(<PiiWorkspacePanel orgId={ORG} workspaceId={WS} canEdit={false} />, {});
    expect(screen.queryByTestId("pii-workspace-panel")).toBeNull();
  });
});
