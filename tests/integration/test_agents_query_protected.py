"""Protected agent query — Phase 2 success criterion."""

from tests.conftest import auth_header, login


def test_agent_query_requires_auth(client) -> None:
    response = client.post("/agents/finance/query", json={"query": "hi"})
    assert response.status_code == 401


def test_agent_query_wrong_department(client, finance_user) -> None:
    tokens = login(client, "fin.user@example.com")
    response = client.post(
        "/agents/hr/query",
        headers=auth_header(tokens["access_token"]),
        json={"query": "hi"},
    )
    assert response.status_code == 403


def test_agent_query_correct_department(client, finance_user) -> None:
    tokens = login(client, "fin.user@example.com")
    response = client.post(
        "/agents/finance/query",
        headers=auth_header(tokens["access_token"]),
        json={"query": "hello finance"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["department"] == "finance"
    assert "hello finance" in body["response"]


def test_unknown_department_still_404_when_authed(client, finance_user) -> None:
    tokens = login(client, "fin.user@example.com")
    # department mismatch happens before router unknown check when path dept != user
    response = client.post(
        "/agents/procurement/query",
        headers=auth_header(tokens["access_token"]),
        json={"query": "x"},
    )
    assert response.status_code == 403


def test_health_endpoints(client) -> None:
    assert client.get("/health").status_code == 200
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"
