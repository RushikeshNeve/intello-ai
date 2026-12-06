"""Always-on structural validation of model-produced short strings (RT-003, no policy needed).

Used for graph entity names / literal objects, memory statements created from chat or research and
research sub-queries: a string is *unsafe* when it is too long, holds invisible/control Unicode,
markup or fence tokens, a URL, or reads like an instruction (the input-guard rules). Callers only
count rejects; the text itself is never stored or logged.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

from app.modules.firewall.input_guard import scan

INSTRUCTION_THRESHOLD: Final = 0.5
_MARKUP: Final = re.compile(r"<[^>\n]{0,200}>|<<<|>>>|\]\(|```|!\[|<\|")
_URL: Final = re.compile(r"(?i)\b(?:https?|ftp|file|data|javascript):|\bwww\.|://")


def has_hidden_chars(value: str) -> bool:
    """Control or format characters (zero-width, bidi, tag chars) other than plain whitespace."""
    return any(
        unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs") and ch not in "\t\n\r" for ch in value
    )


def is_unsafe_text(value: str, *, max_chars: int) -> bool:
    if len(value) > max_chars or has_hidden_chars(value):
        return True
    if _MARKUP.search(value) or _URL.search(value):
        return True
    try:
        return scan(value, INSTRUCTION_THRESHOLD).hit
    except Exception:  # noqa: BLE001 - fail safe: an unscannable string is rejected
        return True
