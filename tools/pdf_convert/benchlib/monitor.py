"""Sample a process tree from outside: memory, CPU use, GPU memory, and the
conditions the measurement was taken under (mains or battery, other load)."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time

import psutil


def gpu_memory_used_mb() -> int | None:
    """Memory in use on the first NVIDIA GPU, or ``None`` without ``nvidia-smi``."""
    if not shutil.which("nvidia-smi"):
        return None
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout
        return int(out.strip().splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def on_battery() -> bool | None:
    """``True`` on battery, ``False`` on mains, ``None`` when there is no battery.

    A laptop on battery caps CPU and GPU power, so a throughput number measured
    there says little about the same machine on mains.
    """
    try:
        battery = psutil.sensors_battery()
    except (AttributeError, OSError, NotImplementedError):
        return None
    if battery is None or battery.power_plugged is None:
        return None
    return not battery.power_plugged


def machine_busy_seconds() -> float:
    """CPU seconds the whole machine has spent not idle, since boot."""
    times = psutil.cpu_times()
    if psutil.WINDOWS:  # `system` already contains interrupt and DPC time
        return float(times.user + times.system)
    return float(sum(times) - times.idle - getattr(times, "iowait", 0.0))


def tree_processes(pid: int) -> list[psutil.Process]:
    try:
        root = psutil.Process(pid)
        return [root, *root.children(recursive=True)]
    except psutil.Error:
        return []


def cpu_seconds(process: psutil.Process) -> float:
    """CPU time a process has used since it started."""
    times = process.cpu_times()
    return float(times.user + times.system)


def tree_rss_mb(pid: int) -> float:
    """Resident memory of a process and all of its descendants."""
    total = 0
    for process in tree_processes(pid):
        try:
            total += process.memory_info().rss
        except psutil.Error:
            continue
    return total / 2**20


def named_rss_mb(prefixes: str | tuple[str, ...]) -> float:
    """Resident memory of every process whose name starts with one of ``prefixes``."""
    total = 0
    for process in psutil.process_iter(["name", "memory_info"]):
        name = (process.info.get("name") or "").lower()
        info = process.info.get("memory_info")
        if name.startswith(prefixes) and info is not None:
            total += info.rss
    return total / 2**20


def kill_tree(pid: int) -> int:
    """Hard-kill a process and its descendants (no clean-up runs). Returns how many."""
    try:
        root = psutil.Process(pid)
        processes = [*root.children(recursive=True), root]
    except psutil.Error:
        return 0
    killed = 0
    for process in processes:
        try:
            process.kill()
            killed += 1
        except psutil.Error:
            continue
    psutil.wait_procs(processes, timeout=15)
    return killed


class Monitor:
    """Peak memory and measurement conditions while a child process runs.

    ``peak_rss_mb`` covers the child and its descendants. ``peak_helper_rss_mb``
    covers processes named like ``helper_prefix`` (the Ollama server runs outside
    the child's process tree). GPU memory is the whole card, so the baseline taken
    at start is reported next to the peak.

    Conditions: ``on_battery_share`` is the share of samples taken on battery
    (``None`` on a machine without one). ``converter_cpu_cores`` is the average
    number of cores the process tree kept busy, ``other_cpu_cores`` the same for
    everything else on the machine (for a VLM arm that includes the Ollama
    server). A run with much other load, or on battery, understates the engine.
    """

    def __init__(
        self,
        pid: int,
        *,
        interval: float = 0.5,
        helper_prefix: str | tuple[str, ...] | None = None,
    ):
        self.pid = pid
        self.interval = interval
        self.helper_prefix = helper_prefix
        self.peak_rss_mb = 0.0
        self.peak_helper_rss_mb = 0.0
        self.gpu_baseline_mb = gpu_memory_used_mb()
        self.gpu_peak_mb = self.gpu_baseline_mb
        self.samples = 0
        self.battery_samples = 0
        self.has_battery = on_battery() is not None
        # CPU time is cumulative per process: what a process had used before the
        # monitor started does not count. A process that appears later counts in full.
        self._cpu_before: dict[int, float] = {}
        for process in tree_processes(pid):
            try:
                self._cpu_before[process.pid] = cpu_seconds(process)
            except psutil.Error:
                continue
        self._cpu_by_pid: dict[int, float] = dict(self._cpu_before)
        self._busy_at_start = machine_busy_seconds()
        self._busy_at_end = self._busy_at_start
        self._started = time.perf_counter()
        self._wall = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> Monitor:
        self._thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self._stop.set()
        self._thread.join(timeout=15)
        self._busy_at_end = machine_busy_seconds()
        self._wall = time.perf_counter() - self._started

    def _sample_tree(self) -> None:
        rss = 0
        for process in tree_processes(self.pid):
            try:
                rss += process.memory_info().rss
                used = cpu_seconds(process)
            except psutil.Error:
                continue
            # A process that has exited keeps its last reading.
            self._cpu_by_pid[process.pid] = max(self._cpu_by_pid.get(process.pid, 0.0), used)
        self.peak_rss_mb = max(self.peak_rss_mb, rss / 2**20)

    def _run(self) -> None:
        last_gpu = 0.0
        while not self._stop.is_set():
            self._sample_tree()
            if self.helper_prefix:
                self.peak_helper_rss_mb = max(
                    self.peak_helper_rss_mb, named_rss_mb(self.helper_prefix)
                )
            self.samples += 1
            if on_battery():
                self.battery_samples += 1
            now = time.monotonic()
            if self.gpu_baseline_mb is not None and now - last_gpu >= 1.0:
                used = gpu_memory_used_mb()
                if used is not None:
                    self.gpu_peak_mb = max(self.gpu_peak_mb or 0, used)
                last_gpu = now
            self._stop.wait(self.interval)

    def to_json(self) -> dict:
        wall = self._wall or (time.perf_counter() - self._started)
        tree_cpu = sum(
            used - self._cpu_before.get(pid, 0.0) for pid, used in self._cpu_by_pid.items()
        )
        machine_cpu = self._busy_at_end - self._busy_at_start
        on_battery_share = None
        if self.has_battery and self.samples:
            on_battery_share = round(self.battery_samples / self.samples, 3)
        return {
            "peak_rss_mb": round(self.peak_rss_mb),
            "peak_helper_rss_mb": round(self.peak_helper_rss_mb) if self.helper_prefix else None,
            "gpu_baseline_mb": self.gpu_baseline_mb,
            "gpu_peak_mb": self.gpu_peak_mb,
            "on_battery_share": on_battery_share,
            "converter_cpu_cores": round(tree_cpu / wall, 2) if wall > 0 else None,
            "other_cpu_cores": round(max(0.0, machine_cpu - tree_cpu) / wall, 2)
            if wall > 0
            else None,
        }
