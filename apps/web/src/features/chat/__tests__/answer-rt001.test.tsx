// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { Workspace } from "@/features/workspaces/api";
import { imageCsp } from "@/lib/csp";
import { AnswerBody } from "../answer-view";
import { parseInline, safeHref } from "../format";
import { cit } from "./fixtures";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const workspaces: Workspace[] = [{ id: "w1", org_id: "o1", slug: "notes", name: "Acme Notes", created_at: "", role: "admin" }];
const ctx = { orgSlug: "acme", workspaces };

afterEach(cleanup);

// RT-001: what a hostile answer looks like if it ever reaches the renderer unsanitised (legacy rows).
const HOSTILE = [
  "Tags ![b](https://evil.example/beacon.gif) [1].",
  '<img src="https://evil.example/p.png"> <script>alert(1)</script> <a href="https://evil.example">x</a> [1].',
  "<https://evil.example/a> https://evil.example/b www.evil.example [1].",
  "[x](javascript:alert(1)) [y](http://evil.example/plain-http) [z](data:text/html,hi) [1].",
  "[r][ref] [1].\n\n[ref]: https://evil.example/ref",
  "[w](https://user:pw@evil.example/) &lt;img src=x&gt; [1].",
];

describe("RT-001 answer rendering", () => {
  it.each(HOSTILE)("renders no image, no HTML and no non-https/credentialed link: %s", (text) => {
    const { container } = render(<AnswerBody text={text} citations={[cit(1)]} ctx={ctx} />);
    expect(container.querySelector("img, script, iframe, object, embed")).toBeNull();
    const anchors = [...container.querySelectorAll("a")];
    // only the citation chip is a live link
    expect(anchors.map((a) => a.getAttribute("data-testid"))).toEqual(["citation-chip"]);
    expect(screen.getByTestId("citation-chip").textContent).toBe("[1]");
  });

  it("an allowlisted https link opens in a new tab with rel, no referrer and a confirmation", () => {
    render(<AnswerBody text="See [docs](https://docs.example.com/a) [1]." citations={[cit(1)]} ctx={ctx} />);
    const link = screen.getByTestId("answer-link");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer nofollow");
    expect(link.getAttribute("target")).toBe("_blank");
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const ev = new MouseEvent("click", { bubbles: true, cancelable: true });
    fireEvent(link, ev);
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("docs.example.com"));
    expect(ev.defaultPrevented).toBe(true);
    confirm.mockRestore();
  });

  it("app evidence routes are internal links; images and traversal never are", () => {
    expect(parseInline("[e](/o/acme/w/notes/documents/d-1)")).toEqual([
      { t: "link", text: "e", href: "/o/acme/w/notes/documents/d-1", external: false },
    ]);
    expect(parseInline("![e](/o/acme/x.png)")).toEqual([{ t: "text", text: "![e](/o/acme/x.png)" }]);
    expect(safeHref("/o/acme/../../x").ok).toBe(false);
    expect(safeHref("https://a@evil.example/").ok).toBe(false);
  });

  it("CSP restricts images to self, data/blob and the object store", () => {
    expect(imageCsp("http://127.0.0.1:9300/bucket")).toBe("img-src 'self' data: blob: http://127.0.0.1:9300");
    expect(imageCsp("")).toBe("img-src 'self' data: blob:");
    expect(imageCsp("javascript:alert(1)")).toBe("img-src 'self' data: blob:");
  });
});
