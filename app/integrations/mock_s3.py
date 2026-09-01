"""Local-directory mock S3 — path-shaped keys without AWS.

Object URIs look like ``s3://{bucket}/{key}``. Bytes live under
``Settings.mock_s3_root``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

_S3_URI = re.compile(r"^s3://([^/]+)/(.+)$")


@dataclass(frozen=True)
class ParsedS3Path:
    bucket: str
    key: str

    @property
    def uri(self) -> str:
        return f"s3://{self.bucket}/{self.key}"


def parse_s3_uri(uri: str) -> ParsedS3Path:
    text = uri.strip()
    match = _S3_URI.match(text)
    if not match:
        raise ValueError(f"Invalid S3 URI {uri!r}; expected s3://bucket/key")
    bucket, key = match.group(1), match.group(2).lstrip("/")
    if not bucket or not key or ".." in PurePosixPath(key).parts:
        raise ValueError(f"Invalid S3 URI {uri!r}")
    return ParsedS3Path(bucket=bucket, key=key)


class MockS3Store:
    """Filesystem-backed put/get for stub platform uploads and artifacts."""

    def __init__(self, root: Path, *, default_bucket: str = "ep-ai-recon") -> None:
        self.root = Path(root)
        self.default_bucket = default_bucket
        self.root.mkdir(parents=True, exist_ok=True)

    def _local_path(self, parsed: ParsedS3Path) -> Path:
        return self.root / parsed.bucket / Path(*PurePosixPath(parsed.key).parts)

    def build_uri(self, key: str, *, bucket: str | None = None) -> str:
        return ParsedS3Path(bucket=bucket or self.default_bucket, key=key.lstrip("/")).uri

    def put_bytes(self, uri: str, data: bytes) -> ParsedS3Path:
        parsed = parse_s3_uri(uri)
        path = self._local_path(parsed)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return parsed

    def put_file(self, uri: str, source: Path) -> ParsedS3Path:
        return self.put_bytes(uri, source.read_bytes())

    def exists(self, uri: str) -> bool:
        try:
            parsed = parse_s3_uri(uri)
        except ValueError:
            return False
        return self._local_path(parsed).is_file()

    def get_bytes(self, uri: str) -> bytes:
        parsed = parse_s3_uri(uri)
        path = self._local_path(parsed)
        if not path.is_file():
            raise FileNotFoundError(f"Object not found: {uri}")
        return path.read_bytes()

    def local_path(self, uri: str) -> Path:
        parsed = parse_s3_uri(uri)
        path = self._local_path(parsed)
        if not path.is_file():
            raise FileNotFoundError(f"Object not found: {uri}")
        return path

    def materialise_to(self, uri: str, destination: Path) -> Path:
        data = self.get_bytes(uri)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        return destination
