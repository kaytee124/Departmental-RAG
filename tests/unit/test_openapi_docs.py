"""OpenAPI document smoke tests (no database required)."""

from __future__ import annotations

from app.main import create_app
from fastapi.testclient import TestClient


def test_openapi_tags_and_login_example() -> None:
    client = TestClient(create_app())
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    assert spec["info"]["version"] == "0.5.0"
    tag_names = {tag["name"] for tag in spec["tags"]}
    assert "recon-chat" in tag_names
    assert "revenue-assurance" in tag_names
    assert "knowledge" in tag_names
    assert "departments" in tag_names
    assert "admin-departments" in tag_names
    assert "/knowledge/{department}/search" in spec["paths"]
    assert "/knowledge/{department}/ask" in spec["paths"]
    assert "/departments/{department}/generate" in spec["paths"]
    assert "/auth/admin/departments" in spec["paths"]
    desc = spec["info"]["description"]
    assert "Search / Ask" in desc or "Search vs Ask" in desc
    assert "Generate" in desc
    assert "leave" in desc.lower() or "Knowledge" in desc
    knowledge_tag = next(t for t in spec["tags"] if t["name"] == "knowledge")
    assert "Search" in knowledge_tag["description"] and "Ask" in knowledge_tag["description"]
    departments_tag = next(t for t in spec["tags"] if t["name"] == "departments")
    assert "Generate" in departments_tag["description"]
    search_op = spec["paths"]["/knowledge/{department}/search"]["post"]
    assert "400" in search_op.get("responses", {})
    assert "no LLM" in search_op.get("summary", "").lower() or "Search" in search_op.get(
        "summary", ""
    )
    ask_op = spec["paths"]["/knowledge/{department}/ask"]["post"]
    assert "Ask" in ask_op.get("summary", "")
    gen_op = spec["paths"]["/departments/{department}/generate"]["post"]
    assert "Generate" in gen_op.get("summary", "")
    assert "501" in gen_op.get("responses", {})
    assert any(tag.get("description") for tag in spec["tags"] if tag["name"] == "recon-chat")
    assert "mock S3" in spec["info"]["description"] or "S3" in spec["info"]["description"]
    paths = spec["paths"]
    assert "/revenue-assurance/chats" in paths
    assert "/revenue-assurance/chats/{chat_id}/generate-report" in paths
    assert "/revenue-assurance/artifacts/download" in paths
    login = spec["components"]["schemas"]["LoginRequest"]
    assert "ra.user@example.com" in str(login) or "examples" in login
