"""OpenAPI document smoke tests (no database required)."""

from __future__ import annotations

from app.main import create_app
from fastapi.testclient import TestClient


def test_openapi_tags_and_login_example() -> None:
    client = TestClient(create_app())
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    assert spec["info"]["version"] == "0.4.0"
    tag_names = {tag["name"] for tag in spec["tags"]}
    assert "recon-chat" in tag_names
    assert "revenue-assurance" in tag_names
    assert any(tag.get("description") for tag in spec["tags"] if tag["name"] == "recon-chat")
    assert "mock S3" in spec["info"]["description"] or "S3" in spec["info"]["description"]
    paths = spec["paths"]
    assert "/revenue-assurance/chats" in paths
    assert "/revenue-assurance/chats/{chat_id}/generate-report" in paths
    assert "/revenue-assurance/artifacts/download" in paths
    login = spec["components"]["schemas"]["LoginRequest"]
    assert "ra.user@example.com" in str(login) or "examples" in login
