/**
 * A tiny, safe formatter for model output. It understands only paragraphs, bullet/numbered lists, `code spans` and
 * citation markers like `[1]`, and `[text](url)` links ONLY for https URLs and app routes (`/o/...`), which the server
 * keeps live only for allowlisted hosts (RT-001: everything else arrives as inert text); images, autolinks, bare URLs
 * and HTML stay literal text. It returns a data structure (never HTML), and the
 * renderer turns it into React text nodes, so no model output is ever parsed as markup. Pure.
 */
export type Inline =
  | { t: "text"; text: string }
  | { t: "code"; text: string }
  | { t: "cite"; marker: string; raw: string }
  | { t: "link"; text: string; href: string; external: boolean };
export type Block = { t: "p"; inline: Inline[] } | { t: "ul"; items: Inline[][] } | { t: "ol"; items: Inline[][] };

const MARKER_RE = /\[(\d{1,3})\]/g;
const BULLET_RE = /^\s{0,3}[-*•]\s+(.*)$/;
const NUMBERED_RE = /^\s{0,3}\d{1,3}[.)]\s+(.*)$/;
const MAX_CHARS = 100_000;
// `[label](https://host/...)` or `[label](/o/...)`; never after `!` (an image stays text).
const LINK_RE = /(?<!!)\[([^[\]\n]{1,200})\]\((https:\/\/[^\s()<>"'`\\]+|\/o\/[^\s()<>"'`\\]*)\)/g;

/** An https URL with a plain host (no credentials), or an app route without traversal. */
export function safeHref(href: string): { ok: boolean; external: boolean } {
  if (href.startsWith("/o/")) return { ok: !href.includes("..") && !href.includes("//"), external: false };
  try {
    const u = new URL(href);
    return { ok: u.protocol === "https:" && !u.username && !u.password && u.hostname !== "", external: true };
  } catch {
    return { ok: false, external: true };
  }
}

function links(text: string): Inline[] {
  const out: Inline[] = [];
  let at = 0;
  for (const m of text.matchAll(LINK_RE)) {
    const index = m.index ?? 0;
    const { ok, external } = safeHref(m[2]);
    if (!ok) continue;
    if (index > at) out.push(...citations(text.slice(at, index)));
    out.push({ t: "link", text: m[1], href: m[2], external });
    at = index + m[0].length;
  }
  if (at < text.length) out.push(...citations(text.slice(at)));
  return out;
}

function citations(text: string): Inline[] {
  const out: Inline[] = [];
  let at = 0;
  for (const m of text.matchAll(MARKER_RE)) {
    const index = m.index ?? 0;
    if (index > at) out.push({ t: "text", text: text.slice(at, index) });
    out.push({ t: "cite", marker: m[0], raw: m[0] });
    at = index + m[0].length;
  }
  if (at < text.length) out.push({ t: "text", text: text.slice(at) });
  return out;
}

export function parseInline(line: string): Inline[] {
  const out: Inline[] = [];
  let rest = line;
  while (rest.length > 0) {
    const open = rest.indexOf("`");
    const close = open === -1 ? -1 : rest.indexOf("`", open + 1);
    if (open === -1 || close === -1) {
      out.push(...links(rest));
      break;
    }
    if (open > 0) out.push(...links(rest.slice(0, open)));
    const code = rest.slice(open + 1, close);
    if (code !== "") out.push({ t: "code", text: code });
    rest = rest.slice(close + 1);
  }
  return out;
}

export function parseBlocks(input: string): Block[] {
  const lines = input.slice(0, MAX_CHARS).replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  let para: string[] = [];
  let list: { kind: "ul" | "ol"; items: string[] } | null = null;
  const flushPara = () => {
    if (para.length > 0) blocks.push({ t: "p", inline: parseInline(para.join("\n")) });
    para = [];
  };
  const flushList = () => {
    if (list) blocks.push({ t: list.kind, items: list.items.map(parseInline) });
    list = null;
  };
  for (const line of lines) {
    const bullet = BULLET_RE.exec(line);
    const numbered = bullet ? null : NUMBERED_RE.exec(line);
    const item = bullet ?? numbered;
    if (item) {
      flushPara();
      const kind = bullet ? "ul" : "ol";
      if (list && list.kind !== kind) flushList();
      list ??= { kind, items: [] };
      list.items.push(item[1]);
    } else if (line.trim() === "") {
      flushPara();
      flushList();
    } else {
      flushList();
      para.push(line);
    }
  }
  flushPara();
  flushList();
  return blocks;
}
