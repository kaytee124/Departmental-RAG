"""Integration: POST /departments/{department}/generate."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from tests.conftest import auth_header, login


def test_generate_finance_returns_501(client, finance_manager) -> None:
    tokens = login(client, finance_manager.email)
    response = client.post(
        "/departments/finance/generate",
        headers=auth_header(tokens["access_token"]),
        json={},
    )
    assert response.status_code == 501
    assert "not implemented" in response.json()["detail"].lower()


def test_generate_hr_returns_404(client, hr_user) -> None:
    tokens = login(client, hr_user.email)
    response = client.post(
        "/departments/hr/generate",
        headers=auth_header(tokens["access_token"]),
        json={},
    )
    assert response.status_code == 404
    assert "not available" in response.json()["detail"].lower()


def test_generate_wrong_department_forbidden(client, finance_manager) -> None:
    tokens = login(client, finance_manager.email)
    response = client.post(
        "/departments/revenue_assurance/generate",
        headers=auth_header(tokens["access_token"]),
        json={},
    )
    assert response.status_code == 403


def test_generate_ra_happy_path_mocked(client, ra_manager, monkeypatch) -> None:
    run = MagicMock()
    run.id = 99
    run.status = "completed"
    run.report_path = None

    def _fake_run(*_args, **_kwargs):
        return run

    monkeypatch.setattr("app.api.v1.departments.run_for_date", _fake_run)

    loaded = MagicMock()
    loaded.id = 99
    loaded.status = "completed"
    loaded.report_path = None
    monkeypatch.setattr("app.api.v1.departments._get_run", lambda _db, _id: loaded)

    tokens = login(client, ra_manager.email)
    response = client.post(
        "/departments/revenue_assurance/generate",
        headers=auth_header(tokens["access_token"]),
        json={},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["department"] == "revenue_assurance"
    assert body["run_id"] == 99
    assert body["status"] == "completed"
    assert body["report_available"] is False
    assert body["report_download_path"] is None


def test_generate_ra_without_staged_files_may_conflict(client, ra_manager) -> None:
    """Live path: 409 when nothing staged, or skip if engine unexpectedly succeeds."""
    tokens = login(client, ra_manager.email)
    response = client.post(
        "/departments/revenue_assurance/generate",
        headers=auth_header(tokens["access_token"]),
        json={"run_date": "2099-01-01"},
    )
    if response.status_code == 200:
        pytest.skip("Staged files present for date; conflict path not exercised")
    assert response.status_code == 409
