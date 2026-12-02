"""Command line: arguments, exit codes and the failed-page report."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from fakes import SCAN, TEXT, FakeEngine, make_pdf
from pdf_convert import cli


def install_engines(monkeypatch: pytest.MonkeyPatch, **engines: FakeEngine) -> list[str]:
    """Make ``build_engine`` return the given fakes, keyed by the spec's first word."""
    built: list[str] = []

    def fake_build(spec: str, **options: object) -> FakeEngine:
        built.append(spec)
        return engines[spec.split(":")[0]]

    monkeypatch.setattr(cli, "build_engine", fake_build)
    return built


def test_parse_pages() -> None:
    assert cli.parse_pages("1-3,7") == [1, 2, 3, 7]
    assert cli.parse_pages("5") == [5]
    with pytest.raises(argparse.ArgumentTypeError):
        cli.parse_pages("3-1")


def test_run_converts_and_reports(tmp_path: Path, monkeypatch, capsys) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 3)
    engine = FakeEngine("marker-fast")
    built = install_engines(monkeypatch, marker=engine)

    code = cli.run([str(pdf), "--cache", str(tmp_path / "cache"), "--json"])

    assert code == cli.EXIT_OK
    assert built == ["marker"]
    assert engine.closed is True
    payload = json.loads(capsys.readouterr().out)
    assert payload["exit_code"] == 0
    summary = payload["files"][0]
    assert summary["engine_id"] == "marker-fast"
    assert summary["complete"] is True
    assert summary["totals"]["ok"] == 3
    assert summary["this_run"]["pages"] == 3


def test_json_summary_is_the_only_thing_on_stdout(tmp_path: Path, monkeypatch, capsys) -> None:
    """Libraries print notices while converting; they must not corrupt the JSON."""
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 2)

    class NoisyEngine(FakeEngine):
        def convert_pages(self, pdf_path, pages):
            print("=== Document parser messages ===")
            return super().convert_pages(pdf_path, pages)

    install_engines(monkeypatch, marker=NoisyEngine("marker-fast"))

    code = cli.run([str(pdf), "--cache", str(tmp_path / "cache"), "--json", "--quiet"])

    captured = capsys.readouterr()
    assert code == cli.EXIT_OK
    assert json.loads(captured.out)["files"][0]["totals"]["ok"] == 2
    assert "Document parser messages" in captured.err
    print("stdout works again after the run")
    assert "works again" in capsys.readouterr().out


def test_marker_positional_margins_flag_reaches_the_engine(tmp_path: Path, monkeypatch) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT])
    seen: dict[str, object] = {}

    def fake_build(spec: str, **options: object) -> FakeEngine:
        seen.update(options)
        return FakeEngine("marker-fast")

    monkeypatch.setattr(cli, "build_engine", fake_build)

    assert cli.run([str(pdf), "--cache", str(tmp_path / "a"), "--quiet"]) == cli.EXIT_OK
    assert seen["positional_margins"] is False

    arguments = [str(pdf), "--cache", str(tmp_path / "b"), "--quiet", "--marker-positional-margins"]
    assert cli.run(arguments) == cli.EXIT_OK
    assert seen["positional_margins"] is True


def test_run_reports_failed_pages_with_exit_code_2(tmp_path: Path, monkeypatch, capsys) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT, SCAN, SCAN])
    primary = FakeEngine("marker-fast", outputs={2: "", 3: ""})
    vlm = FakeEngine("ollama-qwen2.5vl-3b", error_on={3})
    built = install_engines(monkeypatch, marker=primary, ollama=vlm)

    code = cli.run([str(pdf), "--vlm", "ollama:qwen2.5vl:3b", "--cache", str(tmp_path / "cache")])

    assert code == cli.EXIT_FAILED_PAGES
    assert built == ["marker", "ollama:qwen2.5vl:3b"]
    out = capsys.readouterr().out
    assert "engine marker-fast+ollama-qwen2.5vl-3b" in out
    assert "ok 1, escalated 1, empty 0, failed 1, pending 0" in out
    assert "FAILED page 3 [ollama-qwen2.5vl-3b]: escalation failed: model error on page 3" in out


def test_run_exits_1_when_the_engine_cannot_start(tmp_path: Path, monkeypatch, capsys) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT])
    install_engines(
        monkeypatch,
        marker=FakeEngine("marker-fast"),
        ollama=FakeEngine("vlm", unavailable="Ollama model 'qwen2.5-vl:3b' is not pulled"),
    )

    code = cli.run([str(pdf), "--vlm", "ollama:qwen2.5-vl:3b", "--cache", str(tmp_path / "cache")])

    assert code == cli.EXIT_FATAL
    assert "is not pulled" in capsys.readouterr().err
    assert not (tmp_path / "cache").exists()


def test_run_is_interruptible_and_resumable(tmp_path: Path, monkeypatch, capsys) -> None:
    pdf = make_pdf(tmp_path / "doc.pdf", [TEXT] * 6)
    arguments = [str(pdf), "--cache", str(tmp_path / "cache"), "--batch-size", "2", "--json"]

    install_engines(monkeypatch, marker=FakeEngine("marker-fast", interrupt_on=3))
    assert cli.run(arguments) == cli.EXIT_INTERRUPTED
    first = json.loads(capsys.readouterr().out)["files"][0]
    assert first["totals"]["pending"] == 4

    install_engines(monkeypatch, marker=FakeEngine("marker-fast"))
    assert cli.run(arguments) == cli.EXIT_OK
    second = json.loads(capsys.readouterr().out)["files"][0]
    assert second["this_run"]["pages"] == 4
    assert second["complete"] is True


def test_missing_file_is_a_usage_error(tmp_path: Path, capsys) -> None:
    assert cli.run([str(tmp_path / "nope.pdf")]) == cli.EXIT_FATAL
    assert "no such PDF" in capsys.readouterr().err


def test_folders_are_expanded(tmp_path: Path, monkeypatch, capsys) -> None:
    folder = tmp_path / "docs"
    (folder / "sub").mkdir(parents=True)
    make_pdf(folder / "a.pdf", [TEXT])
    make_pdf(folder / "sub" / "b.pdf", [TEXT, TEXT])
    install_engines(monkeypatch, marker=FakeEngine("marker-fast"))

    code = cli.run([str(folder), "--cache", str(tmp_path / "cache"), "--json", "--quiet"])

    assert code == cli.EXIT_OK
    files = json.loads(capsys.readouterr().out)["files"]
    assert [item["file"] for item in files] == ["a.pdf", "b.pdf"]
