"""OpenAPI smoke + recon-chat stub flow tests."""

from __future__ import annotations

import pytest
from app.core.config import get_settings
from app.main import create_app
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.conftest import auth_header, login
from tests.fixtures.reconciliation.builders import write_fixture_set


@pytest.fixture
def chat_client(tmp_path, monkeypatch, db):
    def _wipe():
        db.execute(text("DELETE FROM reconciliation_files"))
        db.execute(text("DELETE FROM reconciliation_runs"))
        db.commit()

    _wipe()
    incoming = tmp_path / "incoming"
    output = tmp_path / "output"
    mock_s3 = tmp_path / "mock_s3"
    incoming.mkdir()
    output.mkdir()
    mock_s3.mkdir()
    monkeypatch.setenv("RECON_INCOMING_DIR", str(incoming))
    monkeypatch.setenv("RECON_OUTPUT_DIR", str(output))
    monkeypatch.setenv("MOCK_S3_ROOT", str(mock_s3))
    get_settings.cache_clear()
    client = TestClient(create_app())
    yield client, incoming
    _wipe()
    get_settings.cache_clear()


def test_openapi_has_tags_and_examples(chat_client):
    client, _ = chat_client
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    tag_names = {tag["name"] for tag in spec["tags"]}
    assert {
        "health",
        "auth",
        "admin-users",
        "admin-rbac",
        "agents",
        "revenue-assurance",
        "recon-chat",
    } <= tag_names
    for tag in spec["tags"]:
        assert tag.get("description"), tag["name"]
    assert "Enterprise AI Platform" in spec["info"]["description"]

    schemas = spec["components"]["schemas"]
    assert "LoginRequest" in schemas
    assert "email" in schemas["LoginRequest"]["properties"]
    assert "GenerateReportRequest" in schemas
    assert "prompt" in schemas["GenerateReportRequest"]["properties"]
    # Examples from json_schema_extra appear on the schema or $defs
    login_dump = str(schemas["LoginRequest"])
    assert "ra.user@example.com" in login_dump or "examples" in schemas["LoginRequest"]


def test_generate_report_requires_auth(chat_client):
    client, _ = chat_client
    response = client.post(
        "/revenue-assurance/chats/00000000-0000-0000-0000-000000000000/generate-report",
        json={"prompt": "Generate recon"},
    )
    assert response.status_code == 401


def test_chat_upload_generate_artifact_flow(chat_client, ra_user, ra_manager):
    client, incoming = chat_client
    fixtures = write_fixture_set(incoming)

    tokens = login(client, ra_user.email)
    headers = auth_header(tokens["access_token"])

    created = client.post("/revenue-assurance/chats", headers=headers)
    assert created.status_code == 201, created.text
    chat_id = created.json()["chat_id"]

    for source_key, path in fixtures.items():
        with path.open("rb") as handle:
            upload = client.post(
                f"/revenue-assurance/chats/{chat_id}/upload",
                headers=headers,
                data={"source_key": source_key},
                files={"file": (path.name, handle, "application/vnd.ms-excel")},
            )
        assert upload.status_code == 200, upload.text
        body = upload.json()
        assert body["source_key"] == source_key
        assert body["s3_path"].startswith("s3://")

    detail = client.get(f"/revenue-assurance/chats/{chat_id}", headers=headers)
    assert detail.status_code == 200
    assert len(detail.json()["files"]) == len(fixtures)

    generated = client.post(
        f"/revenue-assurance/chats/{chat_id}/generate-report",
        headers=headers,
        json={
            "prompt": "Generate the cashout recon for 10 August",
            "run_date": "2026-08-10",
        },
    )
    assert generated.status_code == 200, generated.text
    payload = generated.json()
    assert payload["claude_mocked"] is True
    assert payload["run_id"] > 0
    assert "artifact" in payload["assistant_message"].lower()
    artifact = payload["artifact"]
    assert artifact["s3_path"].endswith(".xlsx")
    assert artifact["download_url"].startswith("/revenue-assurance/artifacts/download?")

    denied = client.get(artifact["download_url"], headers=headers)
    assert denied.status_code == 403

    manager_tokens = login(client, ra_manager.email)
    manager_headers = auth_header(manager_tokens["access_token"])
    downloaded = client.get(artifact["download_url"], headers=manager_headers)
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert downloaded.content[:2] == b"PK"

    latest = client.get(f"/revenue-assurance/chats/{chat_id}/artifact", headers=headers)
    assert latest.status_code == 200
    assert latest.json()["run_id"] == payload["run_id"]
