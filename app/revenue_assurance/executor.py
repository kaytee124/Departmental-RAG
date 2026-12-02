"""Bounded executor for background reconciliation runs.

Runs used to be ``BackgroundTasks`` on the request thread pool, so N clicks
meant N CPU-bound runs competing with every login and listing for the same 40
threads (and a DB connection each). Now each worker process owns a small
``ThreadPoolExecutor`` (``RECON_MAX_CONCURRENT_RUNS``); surplus runs wait with
status ``queued`` until a slot frees. The backlog cap (``RECON_MAX_QUEUED_RUNS``)
is enforced by the API against the database so it spans all workers.

The database is the queue, not the worker that answered the trigger: whenever a
worker has a free slot (after a run finishes, and every
``RECON_QUEUE_POLL_SECONDS``) it picks up the oldest ``queued`` run regardless
of who accepted it. ``claim_run``'s compare-and-set guarantees a run executes
once even when two workers go for it. Without this, four triggers landing on
one gunicorn worker ran two at a time while the other worker sat idle.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.core.config import Settings, get_settings
from app.revenue_assurance.runner import next_queued_run, perform_run_by_id
from app.revenue_assurance.schemas import SourceKey

logger = logging.getLogger("app.revenue_assurance.executor")

RunFn = Callable[..., None]
# (ids this worker already holds) -> (run_id, files) of a queued run to pick up, or None
PickupFn = Callable[[set[int]], tuple[int, dict[SourceKey, Path]] | None]


class RunExecutor:
    def __init__(
        self,
        max_workers: int,
        *,
        run_fn: RunFn = perform_run_by_id,
        pickup_fn: PickupFn | None = None,
        poll_seconds: float | None = None,
    ) -> None:
        self.max_workers = max_workers
        self._run_fn = run_fn
        self._pickup_fn = pickup_fn
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="recon-run")
        self._pending: set[int] = set()
        self._active = 0
        self._lock = threading.Lock()
        self._closed = False
        self._stop = threading.Event()
        self._poller: threading.Thread | None = None
        if pickup_fn is not None and poll_seconds:
            self._poller = threading.Thread(
                target=self._poll_loop, args=(poll_seconds,), name="recon-queue-poll", daemon=True
            )
            self._poller.start()

    @property
    def pending_ids(self) -> list[int]:
        """Runs accepted but not yet started (still ``queued`` in the database)."""
        with self._lock:
            return sorted(self._pending)

    @property
    def free_slots(self) -> int:
        with self._lock:
            return self.max_workers - self._active - len(self._pending)

    def submit(self, run_id: int, *, files: dict[SourceKey, Path], settings: Settings) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("run executor is shut down")
            self._pending.add(run_id)

        def task() -> None:
            with self._lock:
                self._pending.discard(run_id)
                self._active += 1
            try:
                self._run_fn(run_id, files=files, settings=settings)
            finally:
                with self._lock:
                    self._active -= 1
                self.pick_up_queued()

        try:
            self._pool.submit(task)
        except RuntimeError:
            with self._lock:
                self._pending.discard(run_id)
            raise

    def pick_up_queued(self) -> list[int]:
        """Take queued runs from the database while this worker has free slots.

        Runs this worker already holds are excluded; ``claim_run`` inside the run
        function settles any race with another worker picking the same run.
        """
        picked: list[int] = []
        if self._pickup_fn is None:
            return picked
        while True:
            with self._lock:
                if self._closed:
                    return picked
                free = self.max_workers - self._active - len(self._pending)
                exclude = set(self._pending) | set(picked)
            if free <= 0:
                return picked
            found = self._pickup_fn(exclude)
            if found is None:
                return picked
            run_id, files = found
            try:
                self.submit(run_id, files=files, settings=get_settings())
            except RuntimeError:
                return picked
            picked.append(run_id)
            logger.info("reconciliation run picked up from queue", extra={"run_id": run_id})

    def _poll_loop(self, poll_seconds: float) -> None:
        while not self._stop.wait(poll_seconds):
            try:
                self.pick_up_queued()
            except Exception:  # noqa: BLE001 — the poller must survive anything
                logger.warning("queued run pickup failed", exc_info=True)

    def shutdown(self) -> list[int]:
        """Stop accepting work and release runs that never started here.

        Released runs stay ``queued`` in the database, so a surviving worker (or
        the restarted process) picks them up; the stale-run reaper fails any that
        nobody gets to within ``RECON_QUEUED_STALE_SECONDS``. Runs already
        executing keep going on their thread (the process exit waits for them up
        to the server's graceful timeout; beyond that the reaper catches them by
        their missing heartbeat).
        """
        self._stop.set()
        with self._lock:
            self._closed = True
        self._pool.shutdown(wait=False, cancel_futures=True)
        with self._lock:
            released = sorted(self._pending)
            self._pending.clear()
        if released:
            logger.info(
                "queued reconciliation runs released at shutdown for another worker",
                extra={"run_ids": released},
            )
        return released


_executor: RunExecutor | None = None
_executor_lock = threading.Lock()


def get_run_executor() -> RunExecutor:
    """Process-wide executor sized from settings (FastAPI dependency-friendly)."""
    global _executor
    with _executor_lock:
        if _executor is None:
            settings = get_settings()
            _executor = RunExecutor(
                settings.recon_max_concurrent_runs,
                pickup_fn=next_queued_run,
                poll_seconds=settings.recon_queue_poll_seconds,
            )
        return _executor


def shutdown_run_executor() -> list[int]:
    global _executor
    with _executor_lock:
        executor, _executor = _executor, None
    return executor.shutdown() if executor is not None else []
