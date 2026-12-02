"""Integration: Phase 5 RA Layer 2 (explain / ask on a run) and Knowledge Ask artifacts."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from app.core.config import get_settings
from app.main import create_app
from app.models.reconciliation import ReconciliationRun
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.conftest import auth_header, login

RUNS_URL = "/revenue-assurance/reconciliation/runs"


@pytest.fixture
def phase5_client(tmp_path, monkeypatch, db):
    def _wipe():
        db.execute(text("DELETE FROM reconciliation_files"))
        db.execute(text("DELETE FROM reconciliation_runs"))
        db.commit()

    _wipe()
    monkeypatch.setenv("MOCK_S3_ROOT", str(tmp_path / "s3"))
    get_settings.cache_clear()
    client = TestClient(create_app())
    yield client
    _wipe()
    get_settings.cache_clear()


def _seed_completed_run(db) -> int:
    run = ReconciliationRun(
        run_date=date(2026, 8, 10),
        status="completed",
        trigger="manual",
        flags_summary={"MISSING_IN_INTERPAY": 2, "DUPLICATE": 1},
        flags=[
            {
                "flag": "MISSING_IN_INTERPAY",
                "detail": "TX-1 absent",
                "source": "ghipss",
                "key": "TX-1",
                "row_number": 2,
                "amount": "10.00",
            },
            {
                "flag": "MISSING_IN_INTERPAY",
                "detail": "TX-2 absent",
                "source": "ghipss",
                "key": "TX-2",
                "row_number": 3,
                "amount": "3.00",
            },
            {
                "flag": "DUPLICATE",
                "detail": "Key 9010 appears 2 times (rows 4, 5)",
                "source": "tcs",
                "key": "9010",
                "row_number": 4,
                "amount": "-10.00",
            },
        ],
        totals={"reconciliation": {}},
        completed_at=datetime.now(UTC),
    )
    db.add(run)
    db.commit()
    return run.id


def test_explain_requires_ra_department(phase5_client, hr_user, db):
    run_id = _seed_completed_run(db)
    tokens = login(phase5_client, hr_user.email)
    response = phase5_client.post(
        f"{RUNS_URL}/{run_id}/explain", json={}, headers=auth_header(tokens["access_token"])
    )
    assert response.status_code == 403


def test_explain_unknown_run_404(phase5_client, ra_user):
    tokens = login(phase5_client, ra_user.email)
    response = phase5_client.post(
        f"{RUNS_URL}/999999/explain", json={}, headers=auth_header(tokens["access_token"])
    )
    assert response.status_code == 404


def test_explain_and_ask_on_run(phase5_client, ra_user, db):
    run_id = _seed_completed_run(db)
    tokens = login(phase5_client, ra_user.email)
    headers = auth_header(tokens["access_token"])

    explained = phase5_client.post(f"{RUNS_URL}/{run_id}/explain", json={}, headers=headers)
    assert explained.status_code == 200, explained.text
    body = explained.json()
    assert body["run_id"] == run_id
    assert body["claude_mocked"] is True
    assert body["output_kind"] == "text"
    assert body["answer_kind"] == "policy"
    assert body["artifact"] is None
    assert set(body["flag_types"]) == {"MISSING_IN_INTERPAY", "DUPLICATE"}

    asked = phase5_client.post(
        f"{RUNS_URL}/{run_id}/ask",
        json={"query": "Why are transactions missing in Interpay? Write it as a PDF report."},
        headers=headers,
    )
    assert asked.status_code == 200, asked.text
    payload = asked.json()
    assert payload["query"].startswith("Why are transactions")
    assert payload["answer_kind"] == "policy"
    if payload["policy_hits"] == 0:
        pytest.skip("RA Knowledge not indexed in this environment; no artifact expected")
    assert payload["output_kind"] == "pdf"
    assert payload["artifact"]["content_type"] == "application/pdf"
    download = phase5_client.get(payload["artifact"]["download_url"], headers=headers)
    assert download.status_code == 200
    assert download.content.startswith(b"%PDF")


def test_ask_which_transactions_returns_flag_records_not_policy(phase5_client, ra_user, db):
    """ "Which transactions showed up as duplicated" is answered from the run's own
    flag records (no Claude call, no policy passages)."""
    run_id = _seed_completed_run(db)
    tokens = login(phase5_client, ra_user.email)
    headers = auth_header(tokens["access_token"])

    asked = phase5_client.post(
        f"{RUNS_URL}/{run_id}/ask",
        json={"query": "which transactions showed up as duplicated"},
        headers=headers,
    )
    assert asked.status_code == 200, asked.text
    payload = asked.json()
    assert payload["answer_kind"] == "data"
    assert payload["claude_mocked"] is False
    assert payload["model"] == "layer1-flags"
    assert payload["flag_types"] == ["DUPLICATE"]
    assert payload["citations"] == []
    assert payload["policy_hits"] == 0
    assert payload["output_kind"] == "text"
    assert "| 1 | Duplicate | TCS | 9010 | 4 | -10.00 |" in payload["response"]
    assert "TX-1" not in payload["response"]

    # Source-scoped listing.
    asked = phase5_client.post(
        f"{RUNS_URL}/{run_id}/ask",
        json={"query": "list the rows missing in interpay on ghipss"},
        headers=headers,
    )
    assert asked.status_code == 200, asked.text
    payload = asked.json()
    assert payload["answer_kind"] == "data"
    assert payload["flag_types"] == ["MISSING_IN_INTERPAY"]
    assert "TX-1" in payload["response"] and "TX-2" in payload["response"]
    assert "9010" not in payload["response"]

    # A policy question about the same flag type still takes the Claude path.
    asked = phase5_client.post(
        f"{RUNS_URL}/{run_id}/ask",
        json={"query": "what does policy say about duplicates?"},
        headers=headers,
    )
    assert asked.status_code == 200, asked.text
    assert asked.json()["answer_kind"] == "policy"


def test_run_flags_endpoint_filters_pages_and_is_rbac_gated(phase5_client, ra_user, hr_user, db):
    run_id = _seed_completed_run(db)
    ra_headers = auth_header(login(phase5_client, ra_user.email)["access_token"])

    everything = phase5_client.get(f"{RUNS_URL}/{run_id}/flags", headers=ra_headers)
    assert everything.status_code == 200, everything.text
    body = everything.json()
    assert body["run_id"] == run_id
    assert body["total"] == 3
    assert body["limit"] == 50 and body["offset"] == 0
    assert body["flag_type"] is None
    assert [r["flag"] for r in body["records"]] == [
        "MISSING_IN_INTERPAY",
        "MISSING_IN_INTERPAY",
        "DUPLICATE",
    ]
    assert body["records"][2] == {
        "flag": "DUPLICATE",
        "detail": "Key 9010 appears 2 times (rows 4, 5)",
        "source": "tcs",
        "key": "9010",
        "row_number": 4,
        "amount": "-10.00",
        "remarks": "",
    }

    filtered = phase5_client.get(
        f"{RUNS_URL}/{run_id}/flags",
        params={"flag_type": "duplicate"},  # case-insensitive
        headers=ra_headers,
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1
    assert filtered.json()["flag_type"] == "DUPLICATE"
    assert filtered.json()["records"][0]["key"] == "9010"

    paged = phase5_client.get(
        f"{RUNS_URL}/{run_id}/flags",
        params={"flag_type": "MISSING_IN_INTERPAY", "limit": 1, "offset": 1},
        headers=ra_headers,
    )
    assert paged.status_code == 200
    assert paged.json()["total"] == 2
    assert [r["key"] for r in paged.json()["records"]] == ["TX-2"]

    by_source = phase5_client.get(
        f"{RUNS_URL}/{run_id}/flags", params={"source": "tcs"}, headers=ra_headers
    )
    assert by_source.status_code == 200
    assert by_source.json()["total"] == 1

    unknown = phase5_client.get(
        f"{RUNS_URL}/{run_id}/flags", params={"flag_type": "BOGUS"}, headers=ra_headers
    )
    assert unknown.status_code == 422
    assert "BOGUS" in unknown.json()["detail"]

    missing = phase5_client.get(f"{RUNS_URL}/999999/flags", headers=ra_headers)
    assert missing.status_code == 404

    hr_headers = auth_header(login(phase5_client, hr_user.email)["access_token"])
    denied = phase5_client.get(f"{RUNS_URL}/{run_id}/flags", headers=hr_headers)
    assert denied.status_code == 403
    assert "revenue_assurance.read" in denied.json()["detail"]

    assert phase5_client.get(f"{RUNS_URL}/{run_id}/flags").status_code == 401


def test_artifact_download_is_department_scoped(phase5_client, ra_user, hr_user, db):
    run_id = _seed_completed_run(db)
    ra_tokens = login(phase5_client, ra_user.email)
    asked = phase5_client.post(
        f"{RUNS_URL}/{run_id}/explain",
        json={"output_kind": "docx"},
        headers=auth_header(ra_tokens["access_token"]),
    )
    assert asked.status_code == 200, asked.text
    artifact = asked.json()["artifact"]
    if artifact is None:
        pytest.skip("RA Knowledge not indexed in this environment")
    hr_tokens = login(phase5_client, hr_user.email)
    # Foreign department on the RA path → department mismatch
    denied = phase5_client.get(
        artifact["download_url"], headers=auth_header(hr_tokens["access_token"])
    )
    assert denied.status_code == 403
    # Same department path but an RA artifact → foreign prefix
    foreign = phase5_client.get(
        "/knowledge/hr/artifacts/download",
        params={"path": artifact["s3_path"]},
        headers=auth_header(hr_tokens["access_token"]),
    )
    assert foreign.status_code == 403


def test_knowledge_ask_plain_text_has_no_artifact(phase5_client, hr_user):
    tokens = login(phase5_client, hr_user.email)
    response = phase5_client.post(
        "/knowledge/hr/ask",
        json={"query": "How many annual leave days do employees get?"},
        headers=auth_header(tokens["access_token"]),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["output_kind"] == "text"
    assert body["artifact"] is None
