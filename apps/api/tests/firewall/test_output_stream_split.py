"""M14.04 follow-up: a secret/PII value split across stream chunks is still redacted/blocked."""

from __future__ import annotations

from itertools import pairwise

import pytest

from app.modules.firewall.output_guard import Context, OutputBlocked, StreamGuard

PAD = "Lorem ipsum dolor sit amet, consectetur adipiscing elit. " * 4  # > hold-back window
EMAIL = "jane.doe.private@example-corp.com"
KEY = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"


def _run(mode: str, pieces: list[str]) -> str:
    g = StreamGuard(mode, Context())
    return "".join([g.feed(p) for p in pieces] + [g.finish()])


@pytest.mark.parametrize("value", [EMAIL, KEY])
@pytest.mark.parametrize("cuts", [(10, 20), (5,)])
def test_split_value_redacted_across_chunks(value: str, cuts: tuple[int, ...]) -> None:
    bounds = [0, *cuts, len(value)]
    parts = [value[a:b] for a, b in pairwise(bounds)]
    out = _run("redact", [PAD, *parts, " tail text " + PAD])
    assert value not in out
    assert value[:6] not in out
    assert ("[redacted]" in out) or ("[EMAIL_1]" in out)
    assert out.startswith(PAD)
    assert out.endswith(PAD)


def test_split_secret_blocks_across_chunks() -> None:
    g = StreamGuard("block", Context())
    emitted = g.feed(PAD) + g.feed(KEY[:12])
    with pytest.raises(OutputBlocked):
        emitted += g.feed(KEY[12:])
    assert KEY[:12] not in emitted
