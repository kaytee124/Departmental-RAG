"""Knowledge folder watcher — sync index on add/update/remove (and after downtime)."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from app.core.config import Settings
from app.core.constants import SEED_RAG_DEPARTMENT_KEYS
from app.db.session import SessionLocal
from app.rag.ingestion.page_source import SUPPORTED_SUFFIXES

logger = logging.getLogger("app.rag.watcher")

_sync_lock = threading.Lock()


def department_from_path(documents_root: Path, path: Path) -> str | None:
    """``{root}/{dept}/Knowledge/...`` → department key; else None."""
    try:
        rel = path.resolve().relative_to(Path(documents_root).resolve())
    except ValueError:
        return None
    parts = rel.parts
    if len(parts) >= 2 and parts[1].lower() == "knowledge":
        return parts[0]
    return None


def _is_knowledge_file(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_SUFFIXES


def sync_departments(
    settings: Settings,
    departments: set[str] | None = None,
    *,
    force: bool = False,
) -> dict[str, dict[str, int]]:
    """Reconcile Knowledge folders with Postgres for the given (or all RAG) departments."""
    from app.auth import department_service
    from app.rag.service import get_rag_service

    results: dict[str, dict[str, int]] = {}
    with _sync_lock:
        db = SessionLocal()
        try:
            if departments is None:
                try:
                    departments = department_service.list_rag_enabled_department_keys(db)
                except Exception:  # noqa: BLE001 — migrations may still be applying
                    departments = set(SEED_RAG_DEPARTMENT_KEYS)
            if not departments:
                departments = set(SEED_RAG_DEPARTMENT_KEYS)
            rag = get_rag_service()
            for dept in sorted(departments):
                try:
                    results[dept] = rag.sync_department(dept, db=db, force=force)
                except Exception:  # noqa: BLE001 — one dept must not stop the rest
                    logger.exception("knowledge sync failed", extra={"department_id": dept})
                    results[dept] = {"failed": 1}
        finally:
            db.close()
    return results


@dataclass
class KnowledgeWatcher:
    """Observer + debounce/poll thread for Knowledge folder sync."""

    observer: Observer
    poll_thread: threading.Thread
    stop_event: threading.Event
    pending: dict[str, float] = field(default_factory=dict)
    pending_lock: threading.Lock = field(default_factory=threading.Lock)

    def stop(self) -> None:
        self.stop_event.set()
        self.observer.stop()

    def join(self, timeout: float = 5) -> None:
        self.observer.join(timeout=timeout)
        self.poll_thread.join(timeout=timeout)

    def schedule_department(self, department_id: str, settle_seconds: float) -> None:
        fire_at = time.time() + max(settle_seconds, 0.0)
        with self.pending_lock:
            # Extend the settle window if more events arrive for the same dept.
            prev = self.pending.get(department_id)
            self.pending[department_id] = max(prev or 0.0, fire_at)

    def drain_ready(self) -> set[str]:
        now = time.time()
        ready: set[str] = set()
        with self.pending_lock:
            for dept, fire_at in list(self.pending.items()):
                if fire_at <= now:
                    ready.add(dept)
                    del self.pending[dept]
        return ready


class KnowledgeFolderHandler(FileSystemEventHandler):
    def __init__(self, settings: Settings, watcher: KnowledgeWatcher) -> None:
        self._settings = settings
        self._watcher = watcher
        self._root = Path(settings.rag_documents_root)

    def on_created(self, event: FileSystemEvent) -> None:
        self._changed(event)

    def on_modified(self, event: FileSystemEvent) -> None:
        self._changed(event)

    def on_deleted(self, event: FileSystemEvent) -> None:
        self._changed(event)

    def on_moved(self, event: FileSystemEvent) -> None:
        self._changed(event)
        dest = getattr(event, "dest_path", None)
        if dest:
            self._note_path(Path(str(dest)))

    def _changed(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            # Directory delete/move may remove many files; sync all depts under root.
            self._watcher.schedule_department("*", self._settings.rag_scan_settle_seconds)
            return
        self._note_path(Path(str(event.src_path)))

    def _note_path(self, path: Path) -> None:
        dept = department_from_path(self._root, path)
        if dept is None:
            return
        if path.suffix and not _is_knowledge_file(path):
            return
        self._watcher.schedule_department(dept, self._settings.rag_scan_settle_seconds)


def start_knowledge_watcher(settings: Settings) -> KnowledgeWatcher:
    root = Path(settings.rag_documents_root)
    root.mkdir(parents=True, exist_ok=True)

    # Boot reconcile: files added/changed while the API was down.
    try:
        stats = sync_departments(settings)
        logger.info("knowledge startup sync complete", extra={"departments": stats})
    except Exception:  # noqa: BLE001
        logger.warning("knowledge startup sync failed", exc_info=True)

    stop_event = threading.Event()
    # Placeholder thread replaced after Observer is ready.
    watcher = KnowledgeWatcher(
        observer=Observer(),
        poll_thread=threading.Thread(target=lambda: None, daemon=True),
        stop_event=stop_event,
    )
    handler = KnowledgeFolderHandler(settings, watcher)
    watcher.observer.schedule(handler, str(root), recursive=True)
    watcher.observer.daemon = True
    watcher.observer.start()

    settle = max(settings.rag_scan_settle_seconds, 0.0)
    poll_seconds = max(settings.rag_scan_poll_seconds, 1)

    def _loop() -> None:
        next_full = time.time() + poll_seconds
        while not stop_event.is_set():
            stop_event.wait(1.0)
            if stop_event.is_set():
                break
            ready = watcher.drain_ready()
            if "*" in ready:
                try:
                    sync_departments(settings)
                except Exception:
                    logger.exception("knowledge watcher full sync failed")
            elif ready:
                try:
                    sync_departments(settings, ready)
                except Exception:
                    logger.exception("knowledge watcher sync failed")
            if time.time() >= next_full:
                next_full = time.time() + poll_seconds
                try:
                    sync_departments(settings)
                except Exception:
                    logger.exception("knowledge watcher poll sync failed")

    poll_thread = threading.Thread(target=_loop, name="rag-knowledge-poll", daemon=True)
    watcher.poll_thread = poll_thread
    poll_thread.start()

    logger.info(
        "knowledge watcher started",
        extra={
            "path": str(root),
            "settle_seconds": settle,
            "poll_seconds": poll_seconds,
        },
    )
    return watcher
