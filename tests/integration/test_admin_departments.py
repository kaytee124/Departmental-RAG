"""Integration: Superadmin department CRUD + dynamic RAG routing."""

from app.models.permission import Permission
from sqlalchemy import select, text

from tests.conftest import auth_header, login
from tests.iam_helpers import department_by_key


def _cleanup_dept(db, dept_id: int, key: str) -> None:
    db.execute(text("DELETE FROM users WHERE department_id = :id"), {"id": dept_id})
    db.execute(
        text(
            "DELETE FROM role_permissions WHERE role_id IN "
            "(SELECT id FROM roles WHERE department_id = :id)"
        ),
        {"id": dept_id},
    )
    db.execute(text("DELETE FROM roles WHERE department_id = :id"), {"id": dept_id})
    db.execute(text("DELETE FROM permissions WHERE key LIKE :pat"), {"pat": f"{key}.%"})
    db.execute(text("DELETE FROM departments WHERE id = :id"), {"id": dept_id})
    db.commit()


def test_superadmin_lists_and_creates_department(client, admin_user, db, tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_DOCUMENTS_ROOT", str(tmp_path))
    from app.core.config import get_settings

    get_settings.cache_clear()

    tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    headers = auth_header(tokens["access_token"])

    listed = client.get("/auth/admin/departments", headers=headers)
    assert listed.status_code == 200
    keys = {d["key"] for d in listed.json()}
    assert {"finance", "hr", "bd", "compliance", "audit", "revenue_assurance"} <= keys

    created = client.post(
        "/auth/admin/departments",
        headers=headers,
        json={
            "key": "legal",
            "display_name": "Legal",
            "description": "Legal dept",
            "rag_enabled": True,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["key"] == "legal"
    assert body["rag_enabled"] is True

    perm = db.scalar(select(Permission).where(Permission.key == "legal.read"))
    assert perm is not None
    assert (tmp_path / "legal" / "Knowledge").is_dir()

    patched = client.patch(
        f"/auth/admin/departments/{body['id']}",
        headers=headers,
        json={"is_active": False},
    )
    assert patched.status_code == 200
    assert patched.json()["is_active"] is False

    _cleanup_dept(db, body["id"], "legal")


def test_dynamic_department_agent_route(client, admin_user, db, tmp_path, monkeypatch):
    monkeypatch.setenv("RAG_DOCUMENTS_ROOT", str(tmp_path))
    from app.core.config import get_settings

    get_settings.cache_clear()

    tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    headers = auth_header(tokens["access_token"])

    created = client.post(
        "/auth/admin/departments",
        headers=headers,
        json={"key": "ops", "display_name": "Operations", "rag_enabled": True},
    )
    assert created.status_code == 201, created.text
    dept_id = created.json()["id"]

    roles = client.get("/auth/admin/roles", headers=headers, params={"department": "ops"})
    assert roles.status_code == 200
    user_role = next(r for r in roles.json() if r["name"] == "User")
    grant = client.post(
        f"/auth/admin/roles/{user_role['id']}/permissions",
        headers=headers,
        json={"permission_keys": ["ops.read"]},
    )
    assert grant.status_code == 200, grant.text

    user_resp = client.post(
        "/auth/admin/users",
        headers=headers,
        json={
            "email": "ops.user@example.com",
            "full_name": "Ops User",
            "password": "Password123!",
            "department_id": dept_id,
            "role_id": user_role["id"],
        },
    )
    assert user_resp.status_code == 201, user_resp.text

    ops_tokens = login(client, "ops.user@example.com")
    ops_headers = auth_header(ops_tokens["access_token"])

    ask = client.post(
        "/agents/ops/query",
        headers=ops_headers,
        json={"query": "What is our ops escalation policy for leave?"},
    )
    assert ask.status_code == 200, ask.text
    assert ask.json()["department"] == "ops"

    search = client.post(
        "/knowledge/ops/search",
        headers=ops_headers,
        json={"query": "What is our ops escalation policy for leave?"},
    )
    # In-scope leave wording may pass scope; empty results or 200 OK
    assert search.status_code in (200, 400), search.text

    _cleanup_dept(db, dept_id, "ops")


def test_finance_knowledge_enabled(client, finance_user) -> None:
    tokens = login(client, "fin.user@example.com")
    response = client.post(
        "/knowledge/finance/search",
        headers=auth_header(tokens["access_token"]),
        json={"query": "What is our budget process?"},
    )
    assert response.status_code == 200, response.text
    assert "results" in response.json()


def test_seed_departments_present(db) -> None:
    assert department_by_key(db, "hr").rag_enabled is True
    assert department_by_key(db, "finance").rag_enabled is True
    assert department_by_key(db, "revenue_assurance").rag_enabled is True
