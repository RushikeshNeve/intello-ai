"""M14.04 follow-up: masking an extracted document keeps it valid and chunkable."""

from __future__ import annotations

import uuid

from app.modules.firewall.pii.ingest import mask_document
from app.modules.ingestion.chunking import chunk_document
from app.modules.ingestion.contracts import SourceInfo
from app.modules.ingestion.processors import extract

EMAIL = "jane.doe.private@example-corp.com"


def test_mask_document_replaces_pii_and_stays_consistent() -> None:
    data = f"First paragraph.\n\nMail {EMAIL} now.\n\nLast one {EMAIL}.".encode()
    doc = extract(
        data,
        "text/plain",
        source=SourceInfo(
            version_id=uuid.uuid4(), sha256="a" * 64, content_type="text/plain", byte_size=len(data)
        ),
    )
    masked = mask_document(doc)  # re-validates offsets and stats on the masked stream
    assert EMAIL not in masked.stream()
    assert masked.stream().count("[EMAIL_1]") == 2  # stable placeholder per value
    assert doc.stream().count(EMAIL) == 2  # the original is untouched
    chunks = chunk_document(masked, uuid.uuid4())
    assert all(EMAIL not in c.text for c in chunks)
