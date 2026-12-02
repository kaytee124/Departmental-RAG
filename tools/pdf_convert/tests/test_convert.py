"""Cache manifest, resume, escalation and failed-page reporting, with a fake engine."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from fakes import BLANK, SCAN, TEXT, FakeEngine, make_pdf, page_text
from pdf_convert.cache import (
    STATUS_EMPTY,
    STATUS_ESCALATED,
    STATUS_FAILED,
    STATUS_OK,
    Manifest,
    PageCache,
    PageRecord,
    sha256_file,
)
from pdf_convert.convert import ConvertOptions, convert_pdf
from pdf_convert.engines import EngineError, EngineUnavailable


def options(tmp_path: Path, **overrides) -> ConvertOptions:
    return ConvertOptions(cache_root=tmp_path / "cache", **{"batch_size": 4, **overrides})


def load_manifest(result) -> dict:
    return json.loads((result.cache_dir / "manifest.json").read_text(encoding="utf-8"))


# ---- manifest ---------------------------------------------------------------------


def test_manifest_round_trip(tmp_path: Path) -> None:
    cache = PageCache(tmp_path, "abc123", "marker-fast")
    manifest = Manifest(
        source={"sha256": "abc123", "filename": "a.pdf", "size_bytes": 10, "page_count": 4},
        engine={"id": "marker-fast", "primary": "marker-fast", "vlm": None, "versions": {"x": "1"}},
        gate={"min_chars": 30},
    )
    manifest.pages[1] = PageRecord(STATUS_OK, "marker-fast", 0.5, 120)
    manifest.pages[2] = PageRecord(
        STATUS_ESCALATED, "ollama-qwen2.5vl-3b", 3.25, 80, gate="no_text"
    )
    manifest.pages[3] = PageRecord(STATUS_FAILED, "marker-fast", 0.1, 0, error="boom")
    manifest.runs.append({"started_at": "t0", "finished_at": None, "pages_done": 3})
    cache.write_page(1, "# Title\r\n\r\nBody\r\n")
    cache.save(manifest)

    loaded = cache.load()
    assert loaded is not None
    assert loaded.pages == manifest.pages
    assert loaded.source == manifest.source
    assert loaded.engine == manifest.engine
    assert loaded.runs == manifest.runs
    assert loaded.complete is False
    assert loaded.pending_pages() == [4]
    assert loaded.pending_pages(retry_failed=True) == [3, 4]
    assert loaded.totals() == {"ok": 1, "escalated": 1, "failed": 1, "empty": 0, "pending": 1}
    # Page files use the documented name and "\n" line endings.
    assert (tmp_path / "abc123" / "marker-fast" / "pages" / "000001.md").read_bytes() == (
        b"# Title\n\nBody\n"
    )


def test_manifest_rejects_unknown_schema(tmp_path: Path) -> None:
    cache = PageCache(tmp_path, "abc", "e")
    cache.pages_dir.mkdir(parents=True)
    cache.manifest_path.write_text(json.dumps({"schema": 99}), encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported manifest schema"):
        cache.load()


def test_convert_writes_pages_and_manifest(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 10)
    engine = FakeEngine("fake")

    result = convert_pdf(pdf, engine, None, options(tmp_path))

    assert engine.calls == [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10]]
    assert result.attempted == 10
    assert result.cache_dir == tmp_path / "cache" / sha256_file(pdf) / "fake"
    data = load_manifest(result)
    assert data["complete"] is True
    assert data["source"]["page_count"] == 10
    assert data["source"]["filename"] == "doc.pdf"
    assert data["engine"]["id"] == "fake"
    assert data["engine"]["versions"]["fake-engine"] == "1.0"
    assert data["totals"] == {"ok": 10, "escalated": 0, "failed": 0, "empty": 0, "pending": 0}
    assert data["pages"]["7"]["status"] == "ok"
    assert data["pages"]["7"]["engine"] == "fake"
    assert data["pages"]["7"]["chars"] == len(page_text(7)) + 1
    assert (result.cache_dir / "pages" / "000007.md").read_text(encoding="utf-8") == (
        page_text(7) + "\n"
    )
    assert len(data["runs"]) == 1
    assert data["runs"][0]["pages_done"] == 10
    assert data["runs"][0]["finished_at"] is not None


def test_engine_notes_are_kept_in_the_manifest(tmp_path: Path) -> None:
    """Marker says which pages it had to OCR; the manifest records that per page."""
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT, SCAN, SCAN])
    primary = FakeEngine("marker-fast", outputs={3: ""}, notes={2: "ocr:surya", 3: "ocr:surya"})
    vlm = FakeEngine("vlm")

    result = convert_pdf(pdf, primary, vlm, options(tmp_path))

    pages = load_manifest(result)["pages"]
    assert "note" not in pages["1"] or pages["1"]["note"] is None
    assert (pages["2"]["status"], pages["2"]["note"]) == ("ok", "ocr:surya")
    assert (pages["3"]["status"], pages["3"]["note"]) == ("escalated", "ocr:surya")


def test_engine_settings_are_recorded_and_must_match_on_resume(tmp_path: Path) -> None:
    """One cache entry never mixes pages converted under different engine settings."""
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 4)
    first = FakeEngine("marker-fast")
    first.settings = {"positional_margins": False}

    result = convert_pdf(pdf, first, None, options(tmp_path, pages=[1, 2]))

    assert load_manifest(result)["engine"]["settings"] == {"positional_margins": False}

    changed = FakeEngine("marker-fast")
    changed.settings = {"positional_margins": True}
    with pytest.raises(EngineError, match="engine settings"):
        convert_pdf(pdf, changed, None, options(tmp_path))
    assert changed.calls == []

    same = FakeEngine("marker-fast")
    same.settings = {"positional_margins": False}
    assert convert_pdf(pdf, same, None, options(tmp_path)).attempted == 2

    # A finished entry is not passed off as the output of other settings either.
    with pytest.raises(EngineError, match="engine settings"):
        convert_pdf(pdf, changed, None, options(tmp_path))

    forced = convert_pdf(pdf, changed, None, options(tmp_path, force=True))
    assert forced.attempted == 4
    assert load_manifest(forced)["engine"]["settings"] == {"positional_margins": True}


def test_vlm_settings_are_recorded_with_a_prefix(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT, SCAN])
    primary = FakeEngine("marker-fast", outputs={2: ""})
    vlm = FakeEngine("vlm")
    vlm.settings = {"dpi": 150}

    result = convert_pdf(pdf, primary, vlm, options(tmp_path))

    assert load_manifest(result)["engine"]["settings"] == {"vlm.dpi": 150}


def test_second_run_does_nothing(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 5)
    convert_pdf(pdf, FakeEngine(), None, options(tmp_path))

    again = FakeEngine()
    result = convert_pdf(pdf, again, None, options(tmp_path))

    assert again.calls == []
    assert again.preflights == 0  # models are not even loaded when the cache is complete
    assert result.attempted == 0
    assert len(result.manifest.runs) == 1


# ---- resume -----------------------------------------------------------------------


def test_resume_after_interruption(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 10)

    first = FakeEngine(interrupt_on=6)  # Ctrl+C while the second batch is running
    result = convert_pdf(pdf, first, None, options(tmp_path))

    assert result.interrupted is True
    assert sorted(result.manifest.pages) == [1, 2, 3, 4]  # only the finished batch is recorded
    assert result.manifest.complete is False
    assert result.manifest.runs[0]["interrupted"] is True

    second = FakeEngine()
    resumed = convert_pdf(pdf, second, None, options(tmp_path))

    assert second.calls == [[5, 6, 7, 8], [9, 10]]  # starts at the first unfinished page
    assert resumed.manifest.complete is True
    assert [run["first_page"] for run in resumed.manifest.runs] == [1, 5]
    assert [run["pages_done"] for run in resumed.manifest.runs] == [4, 6]

    # Same content as a run that was never interrupted.
    clean = convert_pdf(pdf, FakeEngine(), None, options(tmp_path / "clean"))
    for page in range(1, 11):
        name = f"{page:06d}.md"
        assert (resumed.cache_dir / "pages" / name).read_bytes() == (
            clean.cache_dir / "pages" / name
        ).read_bytes()


KILL_SCRIPT = """
import sys
from pathlib import Path
from fakes import FakeEngine
from pdf_convert.convert import ConvertOptions, convert_pdf

convert_pdf(
    Path(sys.argv[1]),
    FakeEngine(delay=0.4),
    None,
    ConvertOptions(cache_root=Path(sys.argv[2]), batch_size=2),
)
"""


def test_resume_after_hard_kill(tmp_path: Path) -> None:
    """Kill the process mid-run: finished batches survive, the rest is redone."""
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 12)
    cache_root = tmp_path / "cache"
    manifest_path = cache_root / sha256_file(pdf) / "fake" / "manifest.json"
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).parent))

    process = subprocess.Popen(
        [sys.executable, "-c", KILL_SCRIPT, str(pdf), str(cache_root)], env=env
    )
    try:
        deadline = time.monotonic() + 60
        done = 0
        while time.monotonic() < deadline and done < 4:
            if manifest_path.is_file():
                try:
                    done = len(json.loads(manifest_path.read_text(encoding="utf-8"))["pages"])
                except (json.JSONDecodeError, PermissionError):
                    done = 0
            if process.poll() is not None:
                break
            time.sleep(0.05)
        assert process.poll() is None, "converter finished before it could be killed"
    finally:
        process.kill()
        process.wait()

    killed = json.loads(manifest_path.read_text(encoding="utf-8"))
    recorded = sorted(int(page) for page in killed["pages"])
    assert 4 <= len(recorded) < 12
    assert recorded == list(range(1, len(recorded) + 1))
    assert killed["complete"] is False
    assert killed["runs"][0]["finished_at"] is None  # the run never got to say goodbye

    engine = FakeEngine()
    resumed = convert_pdf(pdf, engine, None, ConvertOptions(cache_root=cache_root, batch_size=2))

    assert engine.pages_seen == list(range(len(recorded) + 1, 13))
    assert resumed.manifest.complete is True
    assert len(resumed.manifest.runs) == 2
    assert resumed.manifest.runs[1]["first_page"] == len(recorded) + 1
    assert all((resumed.cache_dir / "pages" / f"{page:06d}.md").is_file() for page in range(1, 13))


def test_changed_file_gets_a_new_cache_entry(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 2)
    first = convert_pdf(pdf, FakeEngine(), None, options(tmp_path))
    make_pdf(pdf, [TEXT] * 3)
    second = convert_pdf(pdf, FakeEngine(), None, options(tmp_path))

    assert first.cache_dir != second.cache_dir
    assert second.manifest.page_count == 3


def test_force_discards_the_cache_entry(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 3)
    convert_pdf(pdf, FakeEngine(), None, options(tmp_path))

    engine = FakeEngine(outputs={2: "A different transcription of page two, also long enough."})
    result = convert_pdf(pdf, engine, None, options(tmp_path, force=True))

    assert engine.pages_seen == [1, 2, 3]
    assert len(result.manifest.runs) == 1
    assert "different transcription" in (result.cache_dir / "pages" / "000002.md").read_text(
        encoding="utf-8"
    )


# ---- quality gate and escalation ----------------------------------------------------


def test_scan_page_is_escalated_to_the_vlm(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT, SCAN, TEXT, BLANK])
    primary = FakeEngine("primary", outputs={2: "", 4: ""})
    vlm = FakeEngine("vlm", outputs={2: "Text that only the vision model could read on this scan."})

    result = convert_pdf(pdf, primary, vlm, options(tmp_path))
    pages = result.manifest.pages

    assert vlm.calls == [[2]]  # the blank page is not sent to the VLM
    assert result.manifest.engine["id"] == "primary+vlm"
    assert pages[2].status == STATUS_ESCALATED
    assert pages[2].engine == "vlm"
    assert pages[2].gate == "no_text"
    assert pages[4].status == STATUS_EMPTY
    assert pages[1].status == pages[3].status == STATUS_OK
    assert "vision model" in (result.cache_dir / "pages" / "000002.md").read_text(encoding="utf-8")
    assert not (result.cache_dir / "pages" / "000004.md").exists()
    assert result.manifest.complete is True
    assert result.failed_pages == []


def test_garbled_and_short_output_are_escalated(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [SCAN, SCAN, SCAN])
    primary = FakeEngine(
        "primary",
        outputs={1: "\ufffd" * 200, 2: "Fig. 3", 3: "(cid:12)(cid:7)(cid:99)" * 30},
    )
    vlm = FakeEngine("vlm")

    result = convert_pdf(pdf, primary, vlm, options(tmp_path))

    assert vlm.calls == [[1, 2, 3]]
    assert [result.manifest.pages[p].gate for p in (1, 2, 3)] == ["garbled", "low_text", "garbled"]
    assert all(result.manifest.pages[p].status == STATUS_ESCALATED for p in (1, 2, 3))


def test_primary_error_is_escalated_and_noted(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 3)
    primary = FakeEngine("primary", error_on={2})
    vlm = FakeEngine("vlm")

    result = convert_pdf(pdf, primary, vlm, options(tmp_path))
    record = result.manifest.pages[2]

    assert record.status == STATUS_ESCALATED
    assert record.gate == "engine_error"
    assert "model error on page 2" in (record.note or "")


def test_vlm_finding_no_text_marks_the_page_empty(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [SCAN, SCAN])
    primary = FakeEngine("primary", outputs={1: "", 2: "Fig. 3"})
    vlm = FakeEngine("vlm", outputs={1: "", 2: ""})

    result = convert_pdf(pdf, primary, vlm, options(tmp_path))

    assert result.manifest.pages[1].status == STATUS_EMPTY
    assert result.manifest.pages[1].note == "vlm_no_text"
    # Short but clean primary text is kept when the VLM has nothing better.
    assert result.manifest.pages[2].status == STATUS_OK
    assert (result.cache_dir / "pages" / "000002.md").read_text(encoding="utf-8") == "Fig. 3\n"


# ---- failed pages -------------------------------------------------------------------


def test_scan_page_without_vlm_is_failed_not_dropped(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT, SCAN, TEXT])
    result = convert_pdf(pdf, FakeEngine(outputs={2: ""}), None, options(tmp_path))

    record = result.manifest.pages[2]
    assert record.status == STATUS_FAILED
    assert record.gate == "no_text"
    assert "visible content" in (record.error or "")
    assert result.failed_pages == [2]
    assert result.manifest.complete is True  # attempted, and reported as failed
    summary = result.summary()
    assert summary["totals"]["failed"] == 1
    assert summary["failed_pages"][0]["page"] == 2


def test_short_clean_text_without_vlm_is_kept_and_flagged(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [SCAN])
    result = convert_pdf(pdf, FakeEngine(outputs={1: "Annual Report"}), None, options(tmp_path))

    record = result.manifest.pages[1]
    assert record.status == STATUS_OK
    assert record.gate == "low_text"


def test_vlm_error_is_recorded_on_the_page(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [SCAN, SCAN])
    primary = FakeEngine("primary", outputs={1: "", 2: ""})
    vlm = FakeEngine("vlm", error_on={1})

    result = convert_pdf(pdf, primary, vlm, options(tmp_path))

    failed = result.manifest.pages[1]
    assert failed.status == STATUS_FAILED
    assert failed.engine == "vlm"
    assert failed.error == "escalation failed: model error on page 1"
    assert result.manifest.pages[2].status == STATUS_ESCALATED
    assert not (result.cache_dir / "pages" / "000001.md").exists()


def test_crashing_batch_is_bisected_to_the_bad_page(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 8)
    engine = FakeEngine(raise_on={6})

    result = convert_pdf(pdf, engine, None, options(tmp_path, batch_size=8))

    assert result.failed_pages == [6]
    assert "RuntimeError: boom on page 6" in (result.manifest.pages[6].error or "")
    assert result.manifest.pages[6].gate == "engine_error"
    assert all(result.manifest.pages[p].status == STATUS_OK for p in (1, 2, 3, 4, 5, 7, 8))


def test_retry_failed_reruns_only_failed_pages(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 6)
    convert_pdf(pdf, FakeEngine(raise_on={3}), None, options(tmp_path, batch_size=6))

    untouched = FakeEngine()
    convert_pdf(pdf, untouched, None, options(tmp_path))
    assert untouched.calls == []  # failed pages are finished unless a retry is asked for

    retry = FakeEngine()
    result = convert_pdf(pdf, retry, None, options(tmp_path, retry_failed=True))
    assert retry.calls == [[3]]
    assert result.failed_pages == []
    assert result.manifest.pages[3].status == STATUS_OK


def test_unavailable_engine_writes_nothing(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 3)
    vlm = FakeEngine("vlm", unavailable="Ollama model 'x' is not pulled")

    with pytest.raises(EngineUnavailable, match="not pulled"):
        convert_pdf(pdf, FakeEngine("primary"), vlm, options(tmp_path))

    assert not (tmp_path / "cache").exists()


def test_engine_going_away_stops_the_run_and_keeps_progress(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 10)
    result = convert_pdf(pdf, FakeEngine(unavailable_on=6), None, options(tmp_path))

    assert result.fatal == "server went away"
    assert sorted(result.manifest.pages) == [1, 2, 3, 4]
    assert result.manifest.pending_pages() == [5, 6, 7, 8, 9, 10]  # not marked failed


def test_engine_failing_on_every_page_aborts_instead_of_failing_the_file(tmp_path: Path) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 8)
    engine = FakeEngine(raise_on=set(range(1, 9)))

    result = convert_pdf(pdf, engine, None, options(tmp_path, batch_size=8))

    assert result.fatal is not None
    assert "failed on every page of the first batch" in result.fatal
    assert result.manifest.pages == {}
