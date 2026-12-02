"""Async trigger (202 + queued executor), POST /runs/{id}/cancel and orphan recovery."""

from __future__ import annotations

import threading
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from app.core.config import get_settings
from app.models.reconciliation import ReconciliationFile, ReconciliationRun
from app.revenue_assurance import runner
from app.revenue_assurance.executor import RunExecutor
from app.revenue_assurance.runner import (
    TERMINAL_RUN_STATUSES,
    DbCancelCheck,
    RunCancelledError,
    RunHeartbeat,
    claim_run,
    next_queued_run,
    perform_run_by_id,
    reap_stale_runs,
)
from app.revenue_assurance.schemas import SourceKey
from sqlalchemy import select
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from tests.conftest import auth_header, login
from tests.fixtures.reconciliation.builders import write_fixture_set
from tests.integration.test_reconciliation_run_endpoint import (
    RUN_URL,
    RUNS_URL,
    recon_client,  # noqa: F401  (fixture re-export)
)


def _seed_run(
    db,
    *,
    status: str,
    heartbeat_age: timedelta | None = None,
    created_age: timedelta | None = None,
) -> ReconciliationRun:
    now = datetime.now(UTC)
    run = ReconciliationRun(
        run_date=date(2026, 8, 10),
        run_type="daily",
        status=status,
        trigger="manual",
        completed_at=None if status in ("queued", "running") else now,
        heartbeat_at=(now - heartbeat_age) if heartbeat_age is not None else None,
    )
    if created_age is not None:
        run.created_at = now - created_age
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _wait_settled(client, run_id: int, headers: dict, *, timeout: float = 60.0) -> dict:
    """Poll GET /runs/{id} like a client until the executor thread finishes the run."""
    deadline = time.monotonic() + timeout
    while True:
        response = client.get(f"{RUNS_URL}/{run_id}", headers=headers)
        assert response.status_code == 200, response.text
        body = response.json()
        if body["status"] in TERMINAL_RUN_STATUSES:
            return body
        assert time.monotonic() < deadline, f"run {run_id} never settled: {body}"
        time.sleep(0.2)


def test_trigger_run_defaults_to_async_202(recon_client, ra_user):  # noqa: F811
    client, incoming = recon_client
    write_fixture_set(incoming)
    headers = auth_header(login(client, ra_user.email)["access_token"])

    response = client.post(RUN_URL, json={"run_date": "2026-08-10"}, headers=headers)
    assert response.status_code == 202, response.text
    accepted = response.json()
    # The response is snapshotted before the executor is handed the run, so the
    # client always sees it queued regardless of how fast the worker thread starts.
    assert accepted["status"] == "queued"
    assert accepted["cancel_requested"] is False
    assert accepted["report_available"] is False
    assert len(accepted["files"]) == 7  # staged files are recorded up front

    body = _wait_settled(client, accepted["id"], headers)
    assert body["status"] == "completed"
    assert body["report_available"] is True
    assert body["totals"]["reconciliation"]
    assert body["completed_at"] is not None


def test_trigger_run_rejects_when_backlog_is_full(recon_client, ra_user, db, monkeypatch):  # noqa: F811
    client, incoming = recon_client
    write_fixture_set(incoming)
    monkeypatch.setenv("RECON_MAX_QUEUED_RUNS", "1")
    get_settings.cache_clear()
    _seed_run(db, status="running", heartbeat_age=timedelta(seconds=1))  # live, counts
    headers = auth_header(login(client, ra_user.email)["access_token"])

    response = client.post(RUN_URL, json={"run_date": "2026-08-10"}, headers=headers)
    assert response.status_code == 429, response.text
    assert response.headers["Retry-After"] == "30"
    assert "1 queued or running" in response.json()["detail"]

    # Terminal runs do not count; a stale "running" one is reaped first and so stops counting.
    db.execute(
        ReconciliationRun.__table__.update().values(
            heartbeat_at=datetime.now(UTC) - timedelta(hours=1)
        )
    )
    db.commit()
    response = client.post(RUN_URL, json={"run_date": "2026-08-10"}, headers=headers)
    assert response.status_code == 202, response.text
    _wait_settled(client, response.json()["id"], headers)


def test_async_run_honours_cancel_flag(recon_client, ra_user, monkeypatch):  # noqa: F811
    """Background path: a raised checkpoint ends the run as cancelled, no workbook."""
    client, incoming = recon_client
    write_fixture_set(incoming)
    headers = auth_header(login(client, ra_user.email)["access_token"])

    class CancelImmediately:
        def __init__(self, run_id: int, **_: object) -> None:
            self.run_id = run_id

        def __call__(self) -> None:
            raise RunCancelledError("Cancelled on request")

    # perform_run_by_id looks the class up on the runner module at call time.
    monkeypatch.setattr(runner, "DbCancelCheck", CancelImmediately)

    response = client.post(RUN_URL, json={"run_date": "2026-08-10"}, headers=headers)
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]

    detail = _wait_settled(client, run_id, headers)
    assert detail["status"] == "cancelled"
    assert detail["error"] == "Cancelled on request"
    assert detail["report_available"] is False
    assert detail["completed_at"] is not None

    report = client.get(f"{RUNS_URL}/{run_id}/report", headers=headers)
    assert report.status_code == 404


def test_cancel_running_run_sets_flag_and_reason(recon_client, ra_manager, db):  # noqa: F811
    client, _ = recon_client
    run = _seed_run(db, status="running")
    headers = auth_header(login(client, ra_manager.email)["access_token"])

    response = client.post(f"{RUNS_URL}/{run.id}/cancel", headers=headers)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["id"] == run.id
    assert body["status"] == "running"  # the worker flips it to cancelled at a checkpoint
    assert body["cancel_requested"] is True
    assert body["error"] == f"Cancelled by {ra_manager.email}"

    # The engine's DB-backed checkpoint now raises for this run — and stamps the
    # heartbeat in the same round trip.
    with pytest.raises(RunCancelledError):
        DbCancelCheck(run.id, interval=0)()
    db.refresh(run)
    assert run.heartbeat_at is not None
    assert datetime.now(UTC) - run.heartbeat_at < timedelta(seconds=30)

    # Idempotent while still running.
    again = client.post(f"{RUNS_URL}/{run.id}/cancel", headers=headers)
    assert again.status_code == 202
    assert again.json()["cancel_requested"] is True


def test_cancel_queued_run_is_immediate_and_executor_skips_it(recon_client, ra_user, db):  # noqa: F811
    client, _ = recon_client
    run = _seed_run(db, status="queued")
    headers = auth_header(login(client, ra_user.email)["access_token"])

    response = client.post(f"{RUNS_URL}/{run.id}/cancel", headers=headers)
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "cancelled"
    assert body["cancel_requested"] is True
    assert body["error"] == f"Cancelled by {ra_user.email}"
    assert body["completed_at"] is not None

    # When the executor reaches the run it finds nothing to claim.
    assert claim_run(db, run.id) is False
    db.refresh(run)
    assert run.status == "cancelled"


def test_cancel_check_survives_a_database_hiccup(db, monkeypatch):
    """Pool exhaustion during a login burst failed run 221 in the load test."""
    run = _seed_run(db, status="running")

    def no_connection():
        raise PoolTimeoutError("QueuePool limit of size 10 overflow 20 reached")

    monkeypatch.setattr(runner, "SessionLocal", no_connection)
    DbCancelCheck(run.id, interval=0)()  # swallowed: the run keeps going

    monkeypatch.undo()
    run.cancel_requested = True
    db.commit()
    with pytest.raises(RunCancelledError):
        DbCancelCheck(run.id, interval=0)()  # the next checkpoint still honours the flag


def test_run_heartbeat_thread_stamps_running_rows_only(db):
    running = _seed_run(db, status="running")
    done = _seed_run(db, status="completed")
    assert running.heartbeat_at is None

    with RunHeartbeat(running.id, interval=0.05):
        time.sleep(0.4)
    with RunHeartbeat(done.id, interval=0.05):
        time.sleep(0.2)

    db.refresh(running)
    db.refresh(done)
    assert running.heartbeat_at is not None
    assert datetime.now(UTC) - running.heartbeat_at < timedelta(seconds=10)
    assert done.heartbeat_at is None  # a finished run is never revived


def test_claim_run_moves_queued_to_running_once(db):
    run = _seed_run(db, status="queued")
    assert claim_run(db, run.id) is True
    db.refresh(run)
    assert run.status == "running"
    assert run.heartbeat_at is not None
    # Exactly one claimant: a second worker going for the same run must lose.
    assert claim_run(db, run.id) is False
    done = _seed_run(db, status="completed")
    assert claim_run(db, done.id) is False


@pytest.mark.parametrize("status", ["completed", "failed", "cancelled"])
def test_cancel_settled_run_conflicts(recon_client, ra_user, db, status):  # noqa: F811
    client, _ = recon_client
    run = _seed_run(db, status=status)
    headers = auth_header(login(client, ra_user.email)["access_token"])

    response = client.post(f"{RUNS_URL}/{run.id}/cancel", headers=headers)
    assert response.status_code == 409
    assert status in response.json()["detail"]


def test_cancel_requires_ra_permission_and_known_run(recon_client, hr_user, ra_user, db):  # noqa: F811
    client, _ = recon_client
    run = _seed_run(db, status="running")

    denied = client.post(
        f"{RUNS_URL}/{run.id}/cancel",
        headers=auth_header(login(client, hr_user.email)["access_token"]),
    )
    assert denied.status_code == 403

    missing = client.post(
        f"{RUNS_URL}/999999/cancel",
        headers=auth_header(login(client, ra_user.email)["access_token"]),
    )
    assert missing.status_code == 404

    unauthenticated = client.post(f"{RUNS_URL}/{run.id}/cancel")
    assert unauthenticated.status_code == 401


# --- orphan recovery -------------------------------------------------------------


def test_reap_stale_runs_fails_orphans_and_keeps_live_runs(db):
    settings = get_settings()
    stale_running = _seed_run(
        db, status="running", heartbeat_age=timedelta(seconds=settings.recon_run_stale_seconds + 5)
    )
    never_beat = _seed_run(db, status="running", created_age=timedelta(hours=2))  # heartbeat NULL
    live_running = _seed_run(db, status="running", heartbeat_age=timedelta(seconds=1))
    stale_queued = _seed_run(
        db, status="queued", created_age=timedelta(seconds=settings.recon_queued_stale_seconds + 5)
    )
    fresh_queued = _seed_run(db, status="queued")
    completed = _seed_run(db, status="completed", created_age=timedelta(days=3))

    reaped = reap_stale_runs(db, settings)
    assert reaped == sorted([stale_running.id, never_beat.id, stale_queued.id])

    for run in (stale_running, never_beat, live_running, stale_queued, fresh_queued, completed):
        db.refresh(run)
    assert stale_running.status == "failed"
    assert stale_running.error.startswith("Worker lost")
    assert stale_running.completed_at is not None
    assert never_beat.status == "failed"
    assert stale_queued.status == "failed"
    assert stale_queued.error.startswith("Never started")
    assert live_running.status == "running"
    assert fresh_queued.status == "queued"
    assert completed.status == "completed"

    # Idempotent.
    assert reap_stale_runs(db, settings) == []


def test_stale_running_run_self_heals_on_read_and_cancel(recon_client, ra_user, db):  # noqa: F811
    client, _ = recon_client
    orphan = _seed_run(db, status="running", heartbeat_age=timedelta(hours=1))
    headers = auth_header(login(client, ra_user.email)["access_token"])

    # A poller watching the orphan sees it settle instead of spinning forever.
    detail = client.get(f"{RUNS_URL}/{orphan.id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["status"] == "failed"
    assert "Worker lost" in detail.json()["error"]

    # Stop on an already-reaped run: nothing to cancel.
    cancel = client.post(f"{RUNS_URL}/{orphan.id}/cancel", headers=headers)
    assert cancel.status_code == 409
    assert "failed" in cancel.json()["detail"]

    # Listing reaps too.
    another = _seed_run(db, status="running", heartbeat_age=timedelta(hours=1))
    listed = client.get(RUNS_URL, headers=headers).json()
    assert {entry["id"]: entry["status"] for entry in listed}[another.id] == "failed"


def test_perform_run_by_id_fails_the_run_when_no_session_is_available(db, monkeypatch, tmp_path):
    """The load test left runs `running` forever when the pool timed out before start."""
    run = _seed_run(db, status="queued")
    real_session_local = runner.SessionLocal
    calls = {"n": 0}

    def flaky_session_local():
        calls["n"] += 1
        if calls["n"] == 1:
            raise PoolTimeoutError("QueuePool limit of size 5 overflow 10 reached")
        return real_session_local()

    monkeypatch.setattr(runner, "SessionLocal", flaky_session_local)
    monkeypatch.setenv("RECON_OUTPUT_DIR", str(tmp_path))
    get_settings.cache_clear()

    perform_run_by_id(run.id, files={}, settings=get_settings())  # must not raise

    db.refresh(run)
    assert run.status == "failed"
    assert run.error.startswith("Run could not start: ")
    assert "QueuePool" in run.error
    assert run.completed_at is not None


def test_executor_shutdown_releases_runs_that_never_started(db):
    """Queued runs stay queued through a restart so another worker picks them up."""
    started = threading.Event()
    release = threading.Event()
    seen: list[int] = []

    def blocking_run(run_id: int, *, files, settings) -> None:
        seen.append(run_id)
        started.set()
        release.wait(timeout=10)

    first = _seed_run(db, status="queued")
    second = _seed_run(db, status="queued")
    executor = RunExecutor(max_workers=1, run_fn=blocking_run)
    try:
        executor.submit(first.id, files={}, settings=get_settings())
        assert started.wait(timeout=5)
        executor.submit(second.id, files={}, settings=get_settings())
        assert executor.pending_ids == [second.id]
        assert executor.free_slots == -1  # one running, one waiting, one slot

        released = executor.shutdown()
    finally:
        release.set()

    assert released == [second.id]
    assert seen == [first.id]
    db.refresh(second)
    assert second.status == "queued"
    db.refresh(first)
    assert first.status == "queued"  # still owned by its (fake) thread, untouched

    with pytest.raises(RuntimeError):
        executor.submit(first.id, files={}, settings=get_settings())


def test_executor_picks_up_queued_runs_from_other_workers(db):
    """Weekly load test: four triggers on one worker ran two at a time while the
    other worker idled, because queued runs were pinned to the accepting worker."""
    other_workers_run = _seed_run(db, status="queued")
    mine = _seed_run(db, status="queued")
    ran: list[int] = []
    done = threading.Event()
    asked_with: list[set[int]] = []

    def quick_run(run_id: int, *, files, settings) -> None:
        ran.append(run_id)
        if len(ran) == 2:
            done.set()

    def pickup(exclude: set[int]):
        asked_with.append(set(exclude))
        if other_workers_run.id in exclude or other_workers_run.id in ran:
            return None
        return other_workers_run.id, {}

    executor = RunExecutor(max_workers=1, run_fn=quick_run, pickup_fn=pickup)
    try:
        executor.submit(mine.id, files={}, settings=get_settings())
        assert done.wait(timeout=5)
    finally:
        executor.shutdown()

    # The worker ran its own run, then took the other worker's queued run.
    assert ran == [mine.id, other_workers_run.id]
    # It never offered the pickup while its only slot was busy with a pending run.
    assert all(mine.id not in exclude or exclude == set() for exclude in asked_with)


def test_executor_poller_picks_up_when_idle(db):
    queued = _seed_run(db, status="queued")
    ran: list[int] = []
    done = threading.Event()

    def quick_run(run_id: int, *, files, settings) -> None:
        ran.append(run_id)
        done.set()

    def pickup(exclude: set[int]):
        return None if ran else (queued.id, {})

    executor = RunExecutor(max_workers=1, run_fn=quick_run, pickup_fn=pickup, poll_seconds=0.1)
    try:
        assert done.wait(timeout=5)
    finally:
        executor.shutdown()
    assert ran == [queued.id]


def test_next_queued_run_returns_oldest_with_its_files(db):
    # Other tests in this process may have left queued rows behind; keep them out.
    others = set(
        db.scalars(select(ReconciliationRun.id).where(ReconciliationRun.status == "queued"))
    )
    older = _seed_run(db, status="queued", created_age=timedelta(minutes=5))
    newer = _seed_run(db, status="queued", created_age=timedelta(minutes=1))
    db.add(
        ReconciliationFile(
            run_id=older.id,
            source_key="ghipss",
            path="/tmp/ghipss.xlsx",
            original_filename="ghipss.xlsx",
            business_date=older.run_date,
        )
    )
    db.commit()

    picked = next_queued_run(others)
    assert picked is not None
    run_id, files = picked
    assert run_id == older.id
    assert files == {SourceKey.GHIPSS: Path("/tmp/ghipss.xlsx")}

    assert next_queued_run(others | {older.id}) == (newer.id, {})
    assert next_queued_run(others | {older.id, newer.id}) is None


def test_perform_run_by_id_skips_a_run_another_worker_claimed(db, tmp_path, monkeypatch):
    run = _seed_run(db, status="queued")
    assert claim_run(db, run.id) is True  # "the other worker"
    monkeypatch.setenv("RECON_OUTPUT_DIR", str(tmp_path))
    get_settings.cache_clear()

    perform_run_by_id(run.id, files={}, settings=get_settings())

    db.refresh(run)
    assert run.status == "running"  # untouched: still the other worker's run
    assert run.completed_at is None
