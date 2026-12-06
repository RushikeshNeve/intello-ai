"""RT-001: structural sanitiser for model-produced answer / claim / report text. ALWAYS ON.

Not a detector (nothing is scored or blocked): it rewrites every construct that could make a
renderer or an export fetch, navigate or execute, and leaves prose alone.

* zero-width / bidi / control characters are removed; HTML entities are decoded except ``< > &``
  (kept encoded, so they stay inert text);
* raw HTML: active blocks (script, iframe, style, ...) and comments are dropped, every other tag is
  stripped, a dangling ``<tag`` gets a harmless U+2039 (single angle quote);
* markdown images (inline, reference, shortcut) become ``image: alt`` (never auto-fetched);
* markdown links, autolinks ``<http://..>``, reference definitions and bare URLs stay live only for
  an allowlisted host or an app evidence route (``/o/...``); otherwise the target is shown as inert
  defanged text (``hxxps://evil[.]example/x``); ``javascript:`` / ``vbscript:`` / ``data:`` targets
  are dropped;
* markdown table cells starting a spreadsheet formula get a leading ``'``
  (:func:`csv_cell` for CSV).

Idempotent: sanitising sanitised text changes nothing. :class:`SanitizeStream` cuts the stream only
at whitespace outside any open construct, so unsanitised text is never flushed.
"""

from __future__ import annotations

import html
import re
from collections.abc import Collection
from typing import Final
from urllib.parse import urlsplit

_INVISIBLE = re.compile("[­͏؜ᅟᅠ឴឵᠋-᠏​-‏‪-‮⁠-⁯ㅤ︀-️﻿ﾠ\U000e0000-\U000e007f\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_ENTITY = re.compile(r"&(?:#[0-9]{1,7};?|#[xX][0-9a-fA-F]{1,6};?|[A-Za-z][A-Za-z0-9]{1,31};)")
_KEEP_ENCODED: Final = {"<": "&lt;", ">": "&gt;", "&": "&amp;"}

_BLOCK_TAGS: Final = (
    "script|style|iframe|frame|frameset|object|embed|applet|svg|math|template|noscript|textarea|"
    "title|xmp|noembed|noframes|plaintext"
)
_HTML_BLOCK = re.compile(rf"<\s*({_BLOCK_TAGS})\b[^>]*>.*?<\s*/\s*\1\s*>", re.I | re.S)
_HTML_COMMENT = re.compile(r"<!--.*?(?:-->|$)|<!\[CDATA\[.*?(?:\]\]>|$)|<[!?][^<>]*>", re.S)
_HTML_TAG = re.compile(r"<\s*/?\s*[A-Za-z][A-Za-z0-9:-]*(?:\s[^<>]*)?/?\s*>")
_ANGLE: Final = "\u2039"  # a harmless look-alike of "<"
_DANGLING_TAG = re.compile(r"<(?=[A-Za-z/!?])")

# link text: brackets nested one level deep; target: optional <..>, parentheses one level deep
_TEXT = r"((?:[^\[\]\n]|\[[^\[\]\n]*\])*)"
_TARGET = (
    r"\s*(<[^<>\n]*>|(?:[^\s()<>]|\([^\s()<>]*\))*)"
    r"(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^()\n]*\)))?\s*"
)
_MD_IMAGE = re.compile(r"!\[" + _TEXT + r"\]\(" + _TARGET + r"\)")
_MD_LINK = re.compile(r"\[" + _TEXT + r"\]\(" + _TARGET + r"\)")
_REF_IMAGE = re.compile(r"!\[([^\[\]\n]*)\](?:\[([^\[\]\n]*)\])?")
_REF_DEF = re.compile(r"^( {0,3})\[([^\[\]\n]+)\]:[ \t]*(<[^<>\n]*>|\S+)(.*)$", re.M)
_AUTOLINK = re.compile(r"<((?:[A-Za-z][A-Za-z0-9+.-]{1,31}:|www\.)[^\s<>]*|[^\s<>@]+@[^\s<>@]+)>")
_BARE_URL = re.compile(
    r"(?i)\b(?:https?|ftp)://[^\s<>\"'`\[\]()]+(?:\([^\s<>()]*\)[^\s<>\"'`\[\]()]*)*"
)
_WWW = re.compile(r"(?i)(?<![\w./@-])www\.[^\s<>\"'`\[\]()]+")
_JS_SCHEME = re.compile(r"(?i)\b(javascript|vbscript|livescript|mocha)\s*:")
_DATA_SCHEME = re.compile(r"(?i)\bdata\s*:(?=\s*[a-z]+/[a-z0-9.+-]+\s*[;,])")
_DANGEROUS = re.compile(r"(?i)^\s*(?:javascript|vbscript|livescript|mocha|data|file|blob)\s*:")
_APP_ROUTE = re.compile(
    r"^/o/[A-Za-z0-9._~%/-]*(?:\?[A-Za-z0-9._~%=&+-]*)?(?:#[A-Za-z0-9._~%-]*)?$"
)
_MARKERS_ONLY = re.compile(r"^\s*\d{1,3}(?:\s*,\s*\d{1,3})*\s*$")
_NUMBER = re.compile(r"^[+-]?\d[\d.,]*%?$")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$", re.M)
_TABLE_SEP = re.compile(r"^[\s|:-]+$")
FORMULA_STARTERS: Final = ("=", "+", "-", "@", "\t", "\r")


def _host_allowed(host: str, allowed: Collection[str]) -> bool:
    host = host.lower().rstrip(".")
    for pat in allowed:
        p = pat.strip().lower()
        if not p:
            continue
        if p.startswith("*."):
            if host.endswith(p[1:]):
                return True
        elif host == p:
            return True
    return False


def url_allowed(target: str, allowed_hosts: Collection[str] = ()) -> bool:
    """A live link is kept only for an app evidence route or an http(s) URL on an allowlisted
    host (no userinfo, no backslash, no whitespace, no control characters)."""
    t = target.strip()
    if _APP_ROUTE.match(t) and ".." not in t and "//" not in t:
        return True
    if not allowed_hosts or "\\" in t or any(c.isspace() for c in t):
        return False
    try:
        parts = urlsplit(t)
        host = parts.hostname or ""
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https") or "@" in parts.netloc or not host:
        return False
    return _host_allowed(host, allowed_hosts)


def defang(url: str) -> str:
    """Inert form of a URL: ``https://a.b/c`` -> ``hxxps://a[.]b/c`` (no renderer links it)."""
    m = re.match(r"(?i)^(https?|ftp)(://)([^/?#]*)(.*)$", url)
    if m:
        scheme = {"http": "hxxp", "https": "hxxps", "ftp": "fxp"}[m.group(1).lower()]
        return scheme + m.group(2) + m.group(3).replace(".", "[.]") + m.group(4)
    if url.lower().startswith("//"):
        rest = url[2:]
        host, _, tail = rest.partition("/")
        return "//" + host.replace(".", "[.]") + ("/" + tail if tail or rest.endswith("/") else "")
    if url.lower().startswith("www."):
        host, sep, tail = url.partition("/")
        return host.replace(".", "[.]") + sep + tail
    return _JS_SCHEME.sub(r"\1[:]", url)


def _entity(m: re.Match[str]) -> str:
    raw = m.group(0)
    decoded = html.unescape(raw)
    if decoded == raw:
        return raw
    return _KEEP_ENCODED.get(decoded) or _INVISIBLE.sub("", decoded)


def _unwrap(target: str) -> str:
    t = target.strip()
    if t.startswith("<") and t.endswith(">"):
        t = t[1:-1]
    return html.unescape(t).strip()


def _clean_label(text: str) -> str:
    return " ".join(text.split())


def sanitize_answer_text(text: str, allowed_hosts: Collection[str] = ()) -> str:
    """The inert form of model output (see the module docstring). Never raises on str input."""
    if not text:
        return text
    hosts = tuple(allowed_hosts)
    s = _INVISIBLE.sub("", text)
    s = _ENTITY.sub(_entity, s)
    s = _HTML_BLOCK.sub("", s)
    s = _HTML_COMMENT.sub("", s)

    def image(m: re.Match[str]) -> str:
        alt = _clean_label(m.group(1))
        return f"image: {alt}" if alt else "image"

    s = _MD_IMAGE.sub(image, s)

    def link(m: re.Match[str]) -> str:
        label, target = m.group(1), _unwrap(m.group(2))
        if url_allowed(target, hosts):
            return f"[{label}]({target})"
        if _MARKERS_ONLY.match(label):  # a citation marker followed by a link: keep the marker
            label = f"[{label.strip()}]"
        if not target or _DANGEROUS.match(target):
            return label
        shown = defang(target)
        return shown if _clean_label(label) in ("", target) else f"{label} ({shown})"

    s = _MD_LINK.sub(link, s)

    def definition(m: re.Match[str]) -> str:
        indent, label, target, rest = m.group(1), m.group(2), _unwrap(m.group(3)), m.group(4)
        if url_allowed(target, hosts):
            return m.group(0)
        shown = "" if _DANGEROUS.match(target) else defang(target)
        return f"{indent}{label}: {shown}{rest}".rstrip()

    s = _REF_DEF.sub(definition, s)

    def ref_image(m: re.Match[str]) -> str:
        if m.group(2) is None and _MARKERS_ONLY.match(m.group(1)):
            return m.group(0)  # "text![1]" is a citation, not an image
        return image(m)

    s = _REF_IMAGE.sub(ref_image, s)

    def autolink(m: re.Match[str]) -> str:
        inner = html.unescape(m.group(1))
        if "@" in inner and "://" not in inner and not inner.lower().startswith("mailto:"):
            return inner  # e-mail autolink: plain text
        if url_allowed(inner, hosts):
            return inner
        return "" if _DANGEROUS.match(inner) else defang(inner)

    s = _AUTOLINK.sub(autolink, s)
    s = _HTML_TAG.sub("", s)
    s = _DANGLING_TAG.sub(_ANGLE, s)

    def bare(m: re.Match[str]) -> str:
        url = m.group(0)
        trail = ""
        while url and url[-1] in ".,;:!?*_~":
            trail, url = url[-1] + trail, url[:-1]
        return (url if url_allowed(url, hosts) else defang(url)) + trail

    s = _BARE_URL.sub(bare, s)
    s = _WWW.sub(bare, s)
    s = _JS_SCHEME.sub(r"\1[:]", s)
    s = _DATA_SCHEME.sub("data[:]", s)
    return _TABLE_ROW.sub(_table_row, s)


def _table_row(m: re.Match[str]) -> str:
    row = m.group(0)
    if _TABLE_SEP.match(row):
        return row
    lead = row[: len(row) - len(row.lstrip())]
    body = row.strip()
    cells = body[1:-1].split("|")
    fixed = []
    for cell in cells:
        stripped = cell.strip()
        if stripped and stripped[0] in "=+-@" and not _NUMBER.match(stripped):
            cell = cell.replace(stripped, "'" + stripped, 1)
        fixed.append(cell)
    return lead + "|" + "|".join(fixed) + "|"


def csv_cell(value: object) -> str:
    """One CSV/spreadsheet cell: a value starting a formula (``= + - @`` tab CR) gets a ``'``."""
    s = "" if value is None else str(value)
    return "'" + s if s.startswith(FORMULA_STARTERS) else s


# ------------------------------------------------------------------------------------- streaming

STREAM_MAX_HOLD: Final = 2048  # an unclosed construct longer than this is flushed (still sanitised)


def _safe_cut(seg: str) -> int:
    """Index (exclusive) of the last whitespace in ``seg`` outside any open link/image/tag and
    not on a line that may be a reference definition; 0 when there is none."""
    cut = 0
    depth = 0  # [ ] nesting
    paren = 0  # ( ) after "]("
    tag = False
    line_start = True
    ref_line = False
    prev = ""
    for i, ch in enumerate(seg):
        if tag:
            if ch == ">":
                tag = False
        elif paren:
            if ch == "(":
                paren += 1
            elif ch == ")":
                paren -= 1
        elif ch == "<" and i + 1 < len(seg) and (seg[i + 1].isalpha() or seg[i + 1] in "/!?"):
            tag = True
        elif ch == "<" and i + 1 == len(seg):
            tag = True  # could start a tag in the next piece
        elif ch == "[":
            if line_start:
                ref_line = True
            depth += 1
        elif ch == "]":
            depth = max(0, depth - 1)
        elif ch == "(" and prev == "]":
            paren = 1
        if ch == "\n":
            ref_line = False
        if ch.isspace() and not tag and not paren and not depth and not ref_line:
            cut = i + 1
        line_start = ch == "\n" or (line_start and ch == " ")
        prev = ch
    return cut


class SanitizeStream:
    """Incremental :func:`sanitize_answer_text`: ``feed`` returns sanitised text that is safe to
    send now, ``finish`` the rest."""

    def __init__(self, allowed_hosts: Collection[str] = ()) -> None:
        self.hosts = tuple(allowed_hosts)
        self._buf = ""

    def feed(self, piece: str) -> str:
        if not piece:
            return ""
        self._buf += piece
        cut = _safe_cut(self._buf)
        if cut == 0 and len(self._buf) > STREAM_MAX_HOLD:
            cut = len(self._buf) - 1 if not self._buf[-1].isspace() else len(self._buf)
            ws = max(self._buf.rfind(" ", 0, cut), self._buf.rfind("\n", 0, cut))
            cut = ws + 1 if ws > 0 else cut
        if cut == 0:
            return ""
        out, self._buf = self._buf[:cut], self._buf[cut:]
        return sanitize_answer_text(out, self.hosts)

    def finish(self) -> str:
        out, self._buf = self._buf, ""
        return sanitize_answer_text(out, self.hosts)
