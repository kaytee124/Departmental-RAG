"""RBAC gating + happy path for the reconciliation endpoints (brief §8, §9)."""

from __future__ import annotations

import pytest
from app.core.config import get_settings
from app.main import create_app
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.conftest import auth_header, login
from tests.fixtures.reconciliation.builders import (
    EXPECTED_FLAGS_SUMMARY,
    EXPECTED_RECON_CELLS,
    write_fixture_set,
)

RUN_URL = "/revenue-assurance/reconciliation/run"
RUNS_URL = "/revenue-assurance/reconciliation/runs"


@pytest.fixture
def recon_client(tmp_path, monkeypatch, db):
    def _wipe():
        db.execute(text("DELETE FROM reconciliation_files"))
        db.execute(text("DELETE FROM reconciliation_runs"))
        db.commit()

    _wipe()
    incoming = tmp_path / "incoming"
    output = tmp_path / "output"
    incoming.mkdir()
    output.mkdir()
    monkeypatch.setenv("RECON_INCOMING_DIR", str(incoming))
    monkeypatch.setenv("RECON_OUTPUT_DIR", str(output))
    get_settings.cache_clear()
    client = TestClient(create_app())
    yield client, incoming
    _wipe()
    get_settings.cache_clear()


def test_trigger_run_requires_auth(recon_client):
    client, _ = recon_client
    response = client.post(RUN_URL, json={})
    assert response.status_code == 401


def test_trigger_run_forbidden_without_ra_permission(recon_client, hr_user):
    client, _ = recon_client
    tokens = login(client, hr_user.email)
    response = client.post(RUN_URL, json={}, headers=auth_header(tokens["access_token"]))
    assert response.status_code == 403
    assert "revenue_assurance.read" in response.json()["detail"]


def test_trigger_run_conflict_when_nothing_staged(recon_client, ra_user):
    client, _ = recon_client
    tokens = login(client, ra_user.email)
    response = client.post(RUN_URL, json={}, headers=auth_header(tokens["access_token"]))
    assert response.status_code == 409


def test_get_unknown_run_returns_404(recon_client, ra_user):
    client, _ = recon_client
    tokens = login(client, ra_user.email)
    response = client.get(f"{RUNS_URL}/999999", headers=auth_header(tokens["access_token"]))
    assert response.status_code == 404


def test_manual_run_happy_path_and_report_rbac(recon_client, ra_user, ra_manager):
    client, incoming = recon_client
    write_fixture_set(incoming)

    user_tokens = login(client, ra_user.email)
    user_headers = auth_header(user_tokens["access_token"])

    response = client.post(
        RUN_URL,
        json={"run_date": "2026-08-10"},
        headers=user_headers,
    )
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["status"] == "completed"
    assert run["trigger"] == "manual"
    assert run["run_date"] == "2026-08-10"
    assert run["flags_summary"] == EXPECTED_FLAGS_SUMMARY
    assert run["report_available"] is True
    assert len(run["files"]) == 7
    # Totals mirror the template's Reconciliation cells exactly.
    assert run["totals"]["reconciliation"] == EXPECTED_RECON_CELLS

    listed = client.get(RUNS_URL, headers=user_headers)
    assert listed.status_code == 200
    assert [entry["id"] for entry in listed.json()] == [run["id"]]

    detail = client.get(f"{RUNS_URL}/{run['id']}", headers=user_headers)
    assert detail.status_code == 200

    # RA User holds only revenue_assurance.read -> report download denied.
    denied = client.get(f"{RUNS_URL}/{run['id']}/report", headers=user_headers)
    assert denied.status_code == 403
    assert "revenue_assurance.generate_reports" in denied.json()["detail"]

    # RA Manager holds generate_reports -> workbook downloads.
    manager_tokens = login(client, ra_manager.email)
    report = client.get(
        f"{RUNS_URL}/{run['id']}/report", headers=auth_header(manager_tokens["access_token"])
    )
    assert report.status_code == 200
    assert report.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert report.content[:2] == b"PK"  # xlsx zip container
