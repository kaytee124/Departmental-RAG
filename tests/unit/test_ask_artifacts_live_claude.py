"""Phase 5 unit tests: artifact storage + department scoping, live Claude guard."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.core.config import Settings
from app.integrations.claude.client import MockClaudeClient, get_claude_client
from app.integrations.claude.live import LiveClaudeClient, LiveClaudeConfigError
from app.rag.artifacts import (
    artifact_belongs_to,
    content_type_for,
    download_url_for,
    s3_store,
    store_narrative,
)
from app.rag.report_export import NarrativeReport


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        mock_s3_root=str(tmp_path / "s3"),
        mock_s3_bucket="ep-ai-recon",
        jwt_secret="test-secret-phase2-must-be-32bytes!!",
        bootstrap_admin_password="ChangeMeAdmin123!",
        database_url="postgresql+psycopg://x:y@localhost:5432/z",
        _env_file=None,
    )


def test_store_narrative_writes_under_department_prefix(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    report = NarrativeReport(
        title="BD Knowledge Report", department="bd", question="q", body="Partnership playbook."
    )
    stored = store_narrative(settings, department="bd", report=report, kind="pdf")
    assert stored.filename.endswith(".pdf")
    assert stored.content_type == "application/pdf"
    assert stored.s3_path.startswith("s3://ep-ai-recon/knowledge/bd/ask/")
    assert stored.download_url.startswith("/knowledge/bd/artifacts/download?path=")
    assert s3_store(settings).local_path(stored.s3_path).read_bytes().startswith(b"%PDF")

    assert artifact_belongs_to("bd", stored.s3_path, settings)
    assert not artifact_belongs_to("hr", stored.s3_path, settings)
    assert not artifact_belongs_to("bd", "s3://other-bucket/knowledge/bd/x.pdf", settings)
    assert not artifact_belongs_to("bd", "not-a-uri", settings)


def test_download_url_and_content_type_helpers() -> None:
    url = download_url_for("hr", "s3://ep-ai-recon/knowledge/hr/ask/a b.docx")
    expected = (
        "/knowledge/hr/artifacts/download?path="
        "s3%3A%2F%2Fep-ai-recon%2Fknowledge%2Fhr%2Fask%2Fa%20b.docx"
    )
    assert url == expected
    assert content_type_for("x.pdf") == "application/pdf"
    assert content_type_for("x.DOCX").endswith("wordprocessingml.document")
    assert content_type_for("x.bin") == "application/octet-stream"


def test_mock_factory_unchanged() -> None:
    assert isinstance(get_claude_client("mock"), MockClaudeClient)


def test_live_client_requires_api_key() -> None:
    with pytest.raises(LiveClaudeConfigError, match="ANTHROPIC_API_KEY"):
        LiveClaudeClient(api_key=None, model="claude-sonnet-4-5")
    with pytest.raises(LiveClaudeConfigError):
        LiveClaudeClient(api_key="   ", model="claude-sonnet-4-5")


def test_live_client_maps_anthropic_message(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Block:
        type = "text"
        text = "Grounded answer."

    class _Usage:
        input_tokens = 10
        output_tokens = 5

    class _Message:
        id = "msg_live_1"
        model = "claude-sonnet-4-5"
        stop_reason = "end_turn"
        stop_sequence = None
        content = [_Block()]
        usage = _Usage()

    class _Messages:
        def create(self, **kwargs):
            assert kwargs["system"].startswith("sys")
            assert kwargs["messages"][0]["content"] == "hello"
            return _Message()

    class _SDK:
        messages = _Messages()

    client = LiveClaudeClient(api_key="k", model="claude-sonnet-4-5")
    monkeypatch.setattr(client, "_sdk", lambda: _SDK())
    response = client.generate("sys prompt", "hello", department="hr")
    assert response.text() == "Grounded answer."
    assert response.model == "claude-sonnet-4-5"
    assert response.usage.input_tokens == 10
