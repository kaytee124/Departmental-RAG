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
    EXPECTED_WEEKLY_FLAGS_SUMMARY,
    EXPECTED_WEEKLY_RECON_CELLS,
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


def test_manual_run_happy_path_and_report_rbac(recon_client, ra_user, ra_manager, hr_user):
    client, incoming = recon_client
    write_fixture_set(incoming)

    user_tokens = login(client, ra_user.email)
    user_headers = auth_header(user_tokens["access_token"])

    # wait=true keeps the synchronous contract: 201 with the finished run.
    response = client.post(
        RUN_URL,
        json={"run_date": "2026-08-10", "wait": True},
        headers=user_headers,
    )
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["status"] == "completed"
    assert run["cancel_requested"] is False
    assert run["trigger"] == "manual"
    assert run["run_date"] == "2026-08-10"
    assert run["run_type"] == "daily"  # default when omitted
    assert run["report_kind"] == "cashout"
    assert run["flags_summary"] == EXPECTED_FLAGS_SUMMARY
    assert run["report_available"] is True
    assert run["summary_report_available"] is False
    assert run["status_report_available"] is False
    assert len(run["files"]) == 7
    # Totals mirror the template's Reconciliation cells exactly.
    assert run["totals"]["reconciliation"] == EXPECTED_RECON_CELLS

    listed = client.get(RUNS_URL, headers=user_headers)
    assert listed.status_code == 200
    assert [entry["id"] for entry in listed.json()] == [run["id"]]

    detail = client.get(f"{RUNS_URL}/{run['id']}", headers=user_headers)
    assert detail.status_code == 200

    # Outside RA (no revenue_assurance.* permission) -> report download denied.
    hr_tokens = login(client, hr_user.email)
    denied = client.get(
        f"{RUNS_URL}/{run['id']}/report", headers=auth_header(hr_tokens["access_token"])
    )
    assert denied.status_code == 403
    assert "revenue_assurance.read" in denied.json()["detail"]

    # Anyone who can run a reconciliation (RA User: read; RA Manager) gets the workbook.
    manager_tokens = login(client, ra_manager.email)
    for headers in (user_headers, auth_header(manager_tokens["access_token"])):
        report = client.get(f"{RUNS_URL}/{run['id']}/report", headers=headers)
        assert report.status_code == 200
        assert report.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        assert report.content[:2] == b"PK"  # xlsx zip container
        assert "CASHOUT_RECON_10_08_2026" in report.headers["content-disposition"]
        assert "WEEKLY" not in report.headers["content-disposition"]

        # Other kinds were not requested for this run.
        summary = client.get(f"{RUNS_URL}/{run['id']}/reports/summary", headers=headers)
        assert summary.status_code == 404
        status_missing = client.get(
            f"{RUNS_URL}/{run['id']}/reports/status-update", headers=headers
        )
        assert status_missing.status_code == 404


def test_status_update_report_kind_only(recon_client, ra_user, hr_user):
    client, incoming = recon_client
    write_fixture_set(incoming)
    headers = auth_header(login(client, ra_user.email)["access_token"])

    response = client.post(
        RUN_URL,
        json={"run_date": "2026-08-10", "report_kind": "status_update", "wait": True},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["report_kind"] == "status_update"
    assert run["report_available"] is False
    assert run["summary_report_available"] is False
    assert run["status_report_available"] is True
    assert run["flags_summary"] == EXPECTED_FLAGS_SUMMARY

    assert client.get(f"{RUNS_URL}/{run['id']}/report", headers=headers).status_code == 404
    assert client.get(f"{RUNS_URL}/{run['id']}/reports/summary", headers=headers).status_code == 404
    status_report = client.get(f"{RUNS_URL}/{run['id']}/reports/status-update", headers=headers)
    assert status_report.status_code == 200
    assert status_report.content[:2] == b"PK"
    assert "MERCHANT_OVA_STATUS_10_08_2026" in status_report.headers["content-disposition"]

    hr = auth_header(login(client, hr_user.email)["access_token"])
    denied = client.get(f"{RUNS_URL}/{run['id']}/reports/status-update", headers=hr)
    assert denied.status_code == 403


def test_summary_report_kind_only_and_rbac(recon_client, ra_user, hr_user):
    client, incoming = recon_client
    write_fixture_set(incoming)
    headers = auth_header(login(client, ra_user.email)["access_token"])

    response = client.post(
        RUN_URL,
        json={"run_date": "2026-08-10", "report_kind": "summary", "wait": True},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["report_kind"] == "summary"
    assert run["report_available"] is False
    assert run["summary_report_available"] is True
    assert run["status_report_available"] is False
    assert run["flags_summary"] == EXPECTED_FLAGS_SUMMARY

    assert client.get(f"{RUNS_URL}/{run['id']}/report", headers=headers).status_code == 404
    assert (
        client.get(f"{RUNS_URL}/{run['id']}/reports/status-update", headers=headers).status_code
        == 404
    )
    summary = client.get(f"{RUNS_URL}/{run['id']}/reports/summary", headers=headers)
    assert summary.status_code == 200
    assert summary.content[:2] == b"PK"
    assert "MERCHANT_OVA_SUMMARY_10_08_2026" in summary.headers["content-disposition"]

    hr = auth_header(login(client, hr_user.email)["access_token"])
    denied = client.get(f"{RUNS_URL}/{run['id']}/reports/summary", headers=hr)
    assert denied.status_code == 403


def test_weekly_run_type_is_applied_persisted_and_returned(recon_client, ra_user):
    client, incoming = recon_client
    write_fixture_set(incoming)
    headers = auth_header(login(client, ra_user.email)["access_token"])

    response = client.post(
        RUN_URL,
        json={"run_date": "2026-08-10", "run_type": "weekly", "wait": True},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["run_type"] == "weekly"
    assert run["flags_summary"] == EXPECTED_WEEKLY_FLAGS_SUMMARY
    assert run["totals"]["reconciliation"] == EXPECTED_WEEKLY_RECON_CELLS

    # Stored on the run: list + detail both report it.
    listed = client.get(RUNS_URL, headers=headers)
    assert listed.json()[0]["run_type"] == "weekly"
    detail = client.get(f"{RUNS_URL}/{run['id']}", headers=headers)
    assert detail.json()["run_type"] == "weekly"

    report = client.get(f"{RUNS_URL}/{run['id']}/report", headers=headers)
    assert report.status_code == 200
    assert "CASHOUT_RECON_WEEKLY_10_08_2026" in report.headers["content-disposition"]

    # The conflict-at-gateway GHIPSS row is listed as a flag record.
    flags = client.get(
        f"{RUNS_URL}/{run['id']}/flags",
        params={"flag_type": "CONFLICT_AT_GATEWAY"},
        headers=headers,
    )
    assert flags.status_code == 200
    assert flags.json()["total"] == 1
    record = flags.json()["records"][0]
    assert record["source"] == "ghipss"
    assert record["key"] == "9011"
    assert float(record["amount"]) == 5.0

    bad = client.post(
        RUN_URL, json={"run_date": "2026-08-10", "run_type": "monthly"}, headers=headers
    )
    assert bad.status_code == 422
