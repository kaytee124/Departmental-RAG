"""Unit tests for the local mock S3 store."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.integrations.mock_s3 import MockS3Store, parse_s3_uri


def test_parse_and_roundtrip(tmp_path: Path) -> None:
    store = MockS3Store(tmp_path, default_bucket="ep-ai-recon")
    uri = store.build_uri("chat-1/incoming/Interpay.xlsx")
    assert uri == "s3://ep-ai-recon/chat-1/incoming/Interpay.xlsx"
    store.put_bytes(uri, b"hello")
    assert store.exists(uri)
    assert store.get_bytes(uri) == b"hello"
    dest = tmp_path / "out.xlsx"
    store.materialise_to(uri, dest)
    assert dest.read_bytes() == b"hello"


def test_rejects_path_traversal() -> None:
    with pytest.raises(ValueError):
        parse_s3_uri("s3://ep-ai-recon/../etc/passwd")
