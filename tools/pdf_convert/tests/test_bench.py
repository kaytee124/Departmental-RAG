"""Benchmark harness: killing and resuming the tool, and the recorded conditions."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

import bench
from benchlib.monitor import Monitor
from fakes import TEXT, make_pdf
from pdf_convert.cache import MANIFEST_NAME, sha256_file

SLOW_TOOL = Path(__file__).resolve().parent / "slow_tool.py"
PAGES = 6


@pytest.fixture
def slow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    """A six-page PDF and the harness pointed at the slow stand-in tool."""
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * PAGES)
    cache = tmp_path / "cache"
    monkeypatch.setattr(bench, "TOOL_COMMAND", [sys.executable, str(SLOW_TOOL)])
    monkeypatch.setattr(bench, "MAINS_POLL_SECONDS", 0.05)
    monkeypatch.setattr(bench, "MAINS_SETTLE_SECONDS", 0.0)
    return {
        "pdf": pdf,
        "cache": cache,
        "log": tmp_path / "tool.log",
        "manifest": cache / sha256_file(pdf) / "slow" / MANIFEST_NAME,
    }


def run(slow: dict[str, Path], **options) -> dict:
    return bench.run_tool(slow["pdf"], [], "slow", slow["cache"], slow["log"], **options)


def test_a_complete_run_reports_pages_seconds_and_conditions(slow, monkeypatch) -> None:
    monkeypatch.setattr(bench, "on_battery", lambda: False)

    result = run(slow, mains_only=True)

    assert result["exit_code"] == 0
    assert result["pages"] == PAGES
    assert result["complete"] is True
    assert result["seconds"] >= PAGES * 0.4
    assert "segments" not in result
    assert result["waited_for_mains_seconds"] < 1
    for key in ("on_battery_share", "converter_cpu_cores", "other_cpu_cores"):
        assert key in result
    assert result["other_cpu_cores"] >= 0


def test_a_run_that_drops_to_battery_is_stopped_and_resumed_on_mains(slow, monkeypatch) -> None:
    power = {"dropped": False, "battery_polls_left": 0}

    def on_battery() -> bool:
        if power["battery_polls_left"]:  # still on battery while the harness waits
            power["battery_polls_left"] -= 1
            return True
        if not power["dropped"] and bench.manifest_pages_done(slow["manifest"]) >= 2:
            power["dropped"] = True
            power["battery_polls_left"] = 3
            return True
        return False

    monkeypatch.setattr(bench, "on_battery", on_battery)

    result = run(slow, mains_only=True, extra_args=["--force"])

    first, second = result["segments"]
    assert first["stopped_on_battery"] is True
    assert first["manifest_run_finished_at"] is None  # a hard kill leaves the run open
    assert 2 <= first["pages"] < PAGES
    assert first["seconds"] > 0
    # The second part resumed (it did not start over, although --force was given).
    assert second["pages"] == PAGES - first["pages"]
    assert result["power_stops"] == 1
    assert result["pages"] == PAGES
    assert result["complete"] is True
    assert result["totals"]["ok"] == PAGES
    assert result["seconds"] == pytest.approx(first["seconds"] + second["seconds"], abs=0.01)
    assert result["waited_for_mains_seconds"] > 0
    assert "stopped_on_battery" not in result


def test_without_mains_only_a_battery_run_is_measured_and_flagged(slow, monkeypatch) -> None:
    monkeypatch.setattr(bench, "on_battery", lambda: True)

    result = run(slow)

    assert result["pages"] == PAGES
    assert "segments" not in result
    assert "waited_for_mains_seconds" not in result


def test_kill_at_keeps_what_the_killed_run_finished(slow, monkeypatch) -> None:
    monkeypatch.setattr(bench, "on_battery", lambda: False)

    killed = run(slow, kill_at=3)

    assert killed["killed_when_manifest_had"] >= 3
    assert killed["pages_done_after_kill"] >= killed["killed_when_manifest_had"]
    assert killed["pages"] == killed["pages_done_after_kill"]
    assert killed["seconds"] > 0
    assert killed["manifest_run_finished_at"] is None
    assert killed["pages_done_after_kill"] < PAGES

    resumed = run(slow)

    assert resumed["pages_done_before"] == killed["pages_done_after_kill"]
    assert resumed["pages"] == PAGES - killed["pages_done_after_kill"]
    assert resumed["complete"] is True


def test_conditions_are_weighted_by_run_length() -> None:
    runs = [
        {"wall_seconds": 30.0, "on_battery_share": 0.0, "other_cpu_cores": 0.4},
        {"wall_seconds": 10.0, "on_battery_share": 1.0, "other_cpu_cores": 2.0, "power_stops": 1},
    ]

    found = bench.conditions(runs)

    assert found["on_battery_share"] == pytest.approx(0.25)
    assert found["other_cpu_cores"] == pytest.approx(0.8)
    assert found["converter_cpu_cores"] is None
    assert found["power_stops"] == 1


def test_conditions_are_described_in_words() -> None:
    assert bench.fmt_conditions(None) == "not recorded"
    assert bench.fmt_conditions({"on_battery_share": None}) == "no battery"
    assert (
        bench.fmt_conditions({"on_battery_share": 0.0, "other_cpu_cores": 0.42})
        == "mains, 0.4 cores of other load"
    )
    assert bench.fmt_conditions({"on_battery_share": 1.0}) == "battery"
    # The moment between the switch to battery and the stop is not "0% on battery".
    assert (
        bench.fmt_conditions({"on_battery_share": 0.002, "other_cpu_cores": 5.1, "power_stops": 1})
        == "mains, 5.1 cores of other load, 1 stop(s) for battery"
    )
    assert (
        bench.fmt_conditions({"on_battery_share": 0.3, "other_cpu_cores": 1.0, "power_stops": 2})
        == "battery 30% of the run, 1.0 cores of other load, 2 stop(s) for battery"
    )


def test_monitor_measures_cpu_use_of_the_process_tree() -> None:
    with Monitor(os.getpid(), interval=0.05) as monitor:
        deadline = time.perf_counter() + 20
        while monitor.samples < 10 and time.perf_counter() < deadline:  # keep one core busy
            sum(range(2000))
    found = monitor.to_json()

    assert found["peak_rss_mb"] > 0
    # Only what was used while the monitor ran counts, not the start-up before it.
    assert 0.3 < found["converter_cpu_cores"] < 2.5
    assert found["other_cpu_cores"] >= 0
    assert found["on_battery_share"] is None or 0 <= found["on_battery_share"] <= 1
