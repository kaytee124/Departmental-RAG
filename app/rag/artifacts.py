"""Store narrative Ask artifacts in mock S3 and build department-scoped download URLs."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from app.core.config import Settings
from app.integrations.mock_s3 import MockS3Store, parse_s3_uri
from app.rag.output_intent import CONTENT_TYPES
from app.rag.report_export import NarrativeReport, render_report

_SAFE = re.compile(r"[^A-Za-z0-9_-]+")


@dataclass(frozen=True)
class StoredArtifact:
    filename: str
    content_type: str
    s3_path: str
    download_url: str


def artifact_prefix(department: str) -> str:
    return f"knowledge/{department}/"


def download_url_for(department: str, s3_path: str) -> str:
    return f"/knowledge/{department}/artifacts/download?path={quote(s3_path, safe='')}"


def s3_store(settings: Settings) -> MockS3Store:
    return MockS3Store(Path(settings.mock_s3_root), default_bucket=settings.mock_s3_bucket)


def _slug(text: str, limit: int = 40) -> str:
    slug = _SAFE.sub("_", text.strip()).strip("_")
    return (slug[:limit] or "ask").lower()


def store_narrative(
    settings: Settings,
    *,
    department: str,
    report: NarrativeReport,
    kind: str,
    subfolder: str = "ask",
    stem_hint: str | None = None,
) -> StoredArtifact:
    """Render ``report`` to ``kind`` (pdf|docx), store it, and return download metadata."""
    data = render_report(report, kind)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    stem = _slug(stem_hint or report.title)
    filename = f"{stem}_{stamp}_{uuid.uuid4().hex[:8]}.{kind}"
    store = s3_store(settings)
    uri = store.build_uri(f"{artifact_prefix(department)}{subfolder}/{filename}")
    store.put_bytes(uri, data)
    return StoredArtifact(
        filename=filename,
        content_type=CONTENT_TYPES[kind],
        s3_path=uri,
        download_url=download_url_for(department, uri),
    )


def artifact_belongs_to(department: str, s3_path: str, settings: Settings) -> bool:
    """True when the URI is in this department's artifact namespace in the default bucket."""
    try:
        parsed = parse_s3_uri(s3_path)
    except ValueError:
        return False
    return parsed.bucket == settings.mock_s3_bucket and parsed.key.startswith(
        artifact_prefix(department)
    )


def content_type_for(filename: str) -> str:
    suffix = Path(filename).suffix.lstrip(".").lower()
    return CONTENT_TYPES.get(suffix, "application/octet-stream")
