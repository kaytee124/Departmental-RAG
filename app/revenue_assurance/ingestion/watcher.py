"""Folder watcher (brief §5): initial scan + watchdog events + settle-window poll.

An automatic run fires for a business date once:

- an Interpay file is staged for that date (the master ledger is the only
  hard requirement — missing counterparties reconcile as 0 transactions, so a
  partial folder dump still produces the single report), and
- no file for that date has changed within RECON_AUTORUN_SETTLE_SECONDS (the
  dump has "settled" — nothing is still being copied in), and
- no non-failed run already exists for that date.

File events alone can't observe "nothing arrived for a while", so a light
poll loop (RECON_WATCH_POLL_SECONDS) re-checks staged dates between events.
Failed runs do not block a retry — a parse failure on a half-copied file heals
on the next pass. Manual API runs are always allowed regardless of auto-run
history.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from app.core.config import Settings
from app.db.session import SessionLocal
from app.models.reconciliation import ReconciliationRun
from app.revenue_assurance.ingestion.source_detector import scan_incoming
from app.revenue_assurance.runner import RUN_STATUS_FAILED, execute_run
from app.revenue_assurance.schemas import SourceKey

logger = logging.getLogger("app.revenue_assurance.watcher")

_scan_lock = threading.Lock()


def autorun_ready(files: dict[SourceKey, Path], settings: Settings, now: float) -> bool:
    """Interpay staged + no file for the date modified within the settle window."""
    if SourceKey.INTERPAY not in files:
        return False
    try:
        newest_mtime = max(path.stat().st_mtime for path in files.values())
    except OSError:
        return False  # a staged file vanished mid-check; the next pass re-scans
    return (now - newest_mtime) >= settings.recon_autorun_settle_seconds


def maybe_autorun(settings: Settings) -> list[int]:
    """Scan the incoming folder and auto-run any settled, not-yet-run date."""
    run_ids: list[int] = []
    with _scan_lock:
        staged = scan_incoming(
            Path(settings.recon_incoming_dir), settings.recon_filename_pattern_map()
        )
        now = time.time()
        for run_date, files in sorted(staged.items()):
            if not autorun_ready(files, settings, now):
                continue
            db = SessionLocal()
            try:
                existing = db.scalar(
                    select(ReconciliationRun.id)
                    .where(
                        ReconciliationRun.run_date == run_date,
                        ReconciliationRun.status != RUN_STATUS_FAILED,
                    )
                    .limit(1)
                )
                if existing is not None:
                    continue
                run = execute_run(
                    db,
                    files=files,
                    run_date=run_date,
                    trigger="auto",
                    triggered_by_user_id=None,
                    settings=settings,
                )
                run_ids.append(run.id)
            except Exception:
                logger.exception(
                    "auto reconciliation run failed", extra={"run_date": str(run_date)}
                )
            finally:
                db.close()
    return run_ids


class IncomingFolderHandler(FileSystemEventHandler):
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def on_created(self, event: FileSystemEvent) -> None:
        self._changed(event)

    def on_moved(self, event: FileSystemEvent) -> None:
        self._changed(event)

    def on_modified(self, event: FileSystemEvent) -> None:
        self._changed(event)

    def _changed(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        try:
            maybe_autorun(self._settings)
        except Exception:
            logger.exception("watcher scan failed")


@dataclass
class ReconciliationWatcher:
    """Observer + poll-thread pair with a single stop/join lifecycle."""

    observer: Observer
    poll_thread: threading.Thread
    stop_event: threading.Event

    def stop(self) -> None:
        self.stop_event.set()
        self.observer.stop()

    def join(self, timeout: float = 5) -> None:
        self.observer.join(timeout=timeout)
        self.poll_thread.join(timeout=timeout)


def start_watcher(settings: Settings) -> ReconciliationWatcher:
    incoming = Path(settings.recon_incoming_dir)
    incoming.mkdir(parents=True, exist_ok=True)
    # Initial scan catches files dropped while the app was down (brief §5.2).
    try:
        maybe_autorun(settings)
    except Exception:
        logger.exception("initial reconciliation scan failed")

    observer = Observer()
    # recursive: exports are usually staged in a per-date batch folder (incoming/06.11.2026/).
    observer.schedule(IncomingFolderHandler(settings), str(incoming), recursive=True)
    observer.daemon = True
    observer.start()

    stop_event = threading.Event()
    poll_seconds = max(settings.recon_watch_poll_seconds, 1)

    def _poll_loop() -> None:
        while not stop_event.wait(poll_seconds):
            try:
                maybe_autorun(settings)
            except Exception:
                logger.exception("watcher poll scan failed")

    poll_thread = threading.Thread(target=_poll_loop, name="recon-watch-poll", daemon=True)
    poll_thread.start()

    logger.info(
        "reconciliation watcher started",
        extra={
            "path": str(incoming),
            "settle_seconds": settings.recon_autorun_settle_seconds,
            "poll_seconds": poll_seconds,
        },
    )
    return ReconciliationWatcher(observer=observer, poll_thread=poll_thread, stop_event=stop_event)
