"""Benchmark the converter arms on PDFs with known content.

    uv run --project tools/pdf_convert python tools/pdf_convert/bench.py corpus --pages 300
    uv run --project tools/pdf_convert python tools/pdf_convert/bench.py convert \\
        --corpus bench_300 --arm marker-fast --by-class
    uv run --project tools/pdf_convert python tools/pdf_convert/bench.py baseline --corpus bench_300
    uv run --project tools/pdf_convert python tools/pdf_convert/bench.py convert \\
        --corpus bench_10000 --arm marker-fast --kill-at 3000
    uv run --project tools/pdf_convert python tools/pdf_convert/bench.py convert \\
        --arm marker-fast --extra path/to/real.pdf path/to/folder
    uv run --project tools/pdf_convert python tools/pdf_convert/bench.py report

Everything is written under ``%TEMP%/eap_load/rag_bench`` (override with ``--out``):
``corpus/`` the generated PDFs and their ground truth, ``cache/`` the page cache
the arms fill, ``results/`` one JSON file per arm and corpus, ``report.md``.

Each arm runs ``python -m pdf_convert`` as a child process, so the numbers are
those of the real command line tool. Memory is sampled from outside the child.

Every result records the conditions it was measured under: the share of the run
spent on battery, and how many cores other programs kept busy. ``--mains-only``
waits for mains power, and stops and later resumes a run that drops to battery.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import psutil  # noqa: E402

from benchlib import corpus as corpus_module  # noqa: E402
from benchlib import score as scoring  # noqa: E402
from benchlib.monitor import Monitor, kill_tree, on_battery  # noqa: E402
from pdf_convert.cache import (  # noqa: E402
    MANIFEST_NAME,
    STATUS_ESCALATED,
    STATUS_FAILED,
    STATUS_OK,
    PageCache,
    engine_slug,
    sha256_file,
)
from pdf_convert.cli import parse_pages  # noqa: E402

DEFAULT_OUT = Path(os.environ.get("TEMP") or tempfile.gettempdir()) / "eap_load" / "rag_bench"
OLLAMA_URL = "http://127.0.0.1:11434"
# The command line under test (the tests swap in a slow stand-in).
TOOL_COMMAND = [sys.executable, "-m", "pdf_convert"]
MAINS_POLL_SECONDS = 15.0
MAINS_SETTLE_SECONDS = 5.0  # after mains returns, before the clock starts
# IBM's GGUF build of Granite Vision 4.1; it is not in the Ollama library.
GRANITE_VISION = "hf.co/ibm-granite/granite-vision-4.1-4b-GGUF:Q4_K_M"

# name -> (pdf-convert arguments, engine id the tool will report, where it runs)
ARMS: dict[str, tuple[list[str], str, str]] = {
    "marker-fast": (["--engine", "marker", "--mode", "fast"], "marker-fast", "cpu"),
    "pymupdf": (["--engine", "pymupdf"], "pymupdf", "cpu"),
    "marker-balanced": (["--engine", "marker", "--mode", "balanced"], "marker-balanced", "gpu"),
    "marker-fast+qwen2.5vl-3b": (
        ["--engine", "marker", "--mode", "fast", "--vlm", "ollama:qwen2.5vl:3b"],
        "marker-fast+ollama-qwen2.5vl-3b",
        "gpu",
    ),
    "marker-fast+qwen2.5vl-7b": (
        ["--engine", "marker", "--mode", "fast", "--vlm", "ollama:qwen2.5vl:7b"],
        "marker-fast+ollama-qwen2.5vl-7b",
        "gpu",
    ),
    "pymupdf+qwen2.5vl-3b": (
        ["--engine", "pymupdf", "--vlm", "ollama:qwen2.5vl:3b"],
        "pymupdf+ollama-qwen2.5vl-3b",
        "gpu",
    ),
    "pymupdf+qwen2.5vl-7b": (
        ["--engine", "pymupdf", "--vlm", "ollama:qwen2.5vl:7b"],
        "pymupdf+ollama-qwen2.5vl-7b",
        "gpu",
    ),
    # A vision model describes the figures (--figures) or checks the tables (--tables).
    "marker-fast+fig-qwen2.5vl-7b": (
        ["--engine", "marker", "--mode", "fast", "--figures", "ollama:qwen2.5vl:7b"],
        "marker-fast+fig-qwen2.5vl-7b",
        "gpu",
    ),
    "marker-fast+fig-granite-vision": (
        ["--engine", "marker", "--mode", "fast", "--figures", f"ollama:{GRANITE_VISION}"],
        f"marker-fast+fig-{engine_slug(GRANITE_VISION)}",
        "gpu",
    ),
    # Every table is shown to the model, as in the first comparison of the arms.
    "marker-fast+tab-qwen2.5vl-7b": (
        [
            "--engine",
            "marker",
            "--mode",
            "fast",
            "--tables",
            "ollama:qwen2.5vl:7b",
            "--tables-when",
            "always",
        ],  # fmt: skip
        "marker-fast+tab-qwen2.5vl-7b",
        "gpu",
    ),
    # Figures described, and the tables whose rows are split shown to the model.
    "marker-fast+fig+tab-qwen2.5vl-7b": (
        [
            "--engine",
            "marker",
            "--mode",
            "fast",
            "--figures",
            "ollama:qwen2.5vl:7b",
            "--tables",
            "ollama:qwen2.5vl:7b",
        ],  # fmt: skip
        "marker-fast+fig-qwen2.5vl-7b+tab-qwen2.5vl-7b",
        "gpu",
    ),
    # The vision model reads the whole page itself.
    "qwen2.5vl-7b": (["--engine", "ollama:qwen2.5vl:7b"], "ollama-qwen2.5vl-7b", "gpu"),
    "granite-vision": (
        ["--engine", f"ollama:{GRANITE_VISION}"],
        f"ollama-{engine_slug(GRANITE_VISION)}",
        "gpu",
    ),
}
BASELINE_ARM = "pypdf"


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def host_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        "platform": platform.platform(),
        "cpu": platform.processor(),
        "cores": psutil.cpu_count(logical=False),
        "threads": psutil.cpu_count(),
        "ram_gb": round(psutil.virtual_memory().total / 2**30, 1),
        "python": platform.python_version(),
    }
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        ).stdout.strip()
        info["gpu"] = out.splitlines()[0] if out else None
    except (OSError, subprocess.TimeoutExpired):
        info["gpu"] = None
    return info


def page_ranges(pages: list[int]) -> str:
    """``[1, 2, 3, 7]`` -> ``"1-3,7"``."""
    parts: list[str] = []
    start = previous = None
    for page in sorted(pages):
        if previous is not None and page == previous + 1:
            previous = page
            continue
        if start is not None:
            parts.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = page
    if start is not None:
        parts.append(str(start) if start == previous else f"{start}-{previous}")
    return ",".join(parts)


def read_manifest(manifest_path: Path) -> dict[str, Any] | None:
    for _ in range(5):
        try:
            return json.loads(manifest_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, json.JSONDecodeError):
            time.sleep(0.05)  # being replaced right now
    return None


def manifest_pages_done(manifest_path: Path) -> int:
    data = read_manifest(manifest_path)
    return len(data.get("pages", {})) if data else 0


def manifest_run_since(manifest_path: Path, started: datetime) -> dict[str, Any] | None:
    """The tool's own record of a run it began at or after ``started``.

    A killed run prints no summary, but the manifest was saved after each batch,
    so the pages it finished and the time they took are still on disk.
    """
    data = read_manifest(manifest_path)
    for entry in reversed(data.get("runs", []) if data else []):
        try:
            began = datetime.fromisoformat(entry["started_at"])
        except (KeyError, ValueError):
            continue
        return entry if began >= started else None
    return None


def wait_for_mains() -> float:
    """Block while the machine is on battery. Returns the seconds waited."""
    started = time.perf_counter()
    waiting = False
    while on_battery():
        if not waiting:
            log("  on battery: waiting for mains power before measuring")
            waiting = True
        time.sleep(MAINS_POLL_SECONDS)
    if waiting:
        time.sleep(MAINS_SETTLE_SECONDS)
        log(f"  mains power is back after {time.perf_counter() - started:.0f} s")
    return time.perf_counter() - started


def ollama_model(arm_args: list[str]) -> str | None:
    for flag in ("--vlm", "--engine", "--figures", "--tables"):
        if flag in arm_args:
            value = arm_args[arm_args.index(flag) + 1]
            if value.startswith("ollama:"):
                return value.split(":", 1)[1]
    return None


def ollama_call(path: str, payload: dict | None = None, timeout: float = 600.0) -> dict:
    request = urllib.request.Request(
        OLLAMA_URL + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return json.loads(response.read().decode("utf-8"))


def warm_ollama(model: str) -> dict[str, Any]:
    """Load the model before the clock starts, and record how Ollama placed it.

    The model is loaded with the context size the engine will ask for; with
    another size Ollama would reload it on the first page, inside the timed run.
    """
    from pdf_convert.engines.ollama_engine import OllamaEngine

    num_ctx = OllamaEngine(model).num_ctx
    started = time.perf_counter()
    ollama_call(
        "/api/generate", {"model": model, "keep_alive": "30m", "options": {"num_ctx": num_ctx}}
    )
    seconds = time.perf_counter() - started
    placement: dict[str, Any] = {
        "model": model,
        "load_seconds": round(seconds, 1),
        "num_ctx": num_ctx,
    }
    for item in ollama_call("/api/ps").get("models", []):
        if item.get("name") == model or item.get("model") == model:
            size, vram = item.get("size", 0), item.get("size_vram", 0)
            placement.update(
                size_mb=round(size / 2**20),
                vram_mb=round(vram / 2**20),
                gpu_share=round(vram / size, 3) if size else None,
                context_length=item.get("context_length"),
            )
    placement["version"] = ollama_call("/api/version").get("version")
    return placement


def run_tool(
    pdf: Path,
    arm_args: list[str],
    engine_id: str,
    cache: Path,
    log_path: Path,
    *,
    pages: list[int] | None = None,
    kill_at: int | None = None,
    extra_args: list[str] | None = None,
    mains_only: bool = False,
) -> dict[str, Any]:
    """Run ``python -m pdf_convert`` and measure it from the outside.

    With ``mains_only`` the run waits for mains power first, and a switch to
    battery part-way stops the tool (a hard kill) and resumes it when mains is
    back, so that every page is timed on mains. The parts are kept under
    ``segments``; pages and seconds are summed over them.
    """
    manifest_path = cache / sha256_file(pdf) / engine_id / MANIFEST_NAME
    extra = list(extra_args or [])
    segments: list[dict[str, Any]] = []
    while True:
        waited = wait_for_mains() if mains_only else 0.0
        segment = run_segment(
            pdf,
            arm_args,
            cache,
            log_path,
            manifest_path,
            pages=pages,
            kill_at=kill_at,
            extra_args=extra,
            stop_on_battery=mains_only,
        )
        if mains_only:
            segment["waited_for_mains_seconds"] = round(waited, 1)
        segments.append(segment)
        if not segment.get("stopped_on_battery"):
            break
        log(
            f"  switched to battery: stopped with {segment['pages_done_after_kill']} pages "
            "in the manifest, to be resumed on mains"
        )
        # Never discard what an earlier part converted.
        extra = [argument for argument in extra if argument != "--force"]
    return merge_segments(segments)


def run_segment(
    pdf: Path,
    arm_args: list[str],
    cache: Path,
    log_path: Path,
    manifest_path: Path,
    *,
    pages: list[int] | None,
    kill_at: int | None,
    extra_args: list[str],
    stop_on_battery: bool,
) -> dict[str, Any]:
    """One child process, from start to exit or kill."""
    command = [*TOOL_COMMAND, str(pdf), *arm_args, "--cache", str(cache), "--json", *extra_args]
    if pages is not None:
        command += ["--pages", page_ranges(pages)]
    env = dict(os.environ, PYTHONUTF8="1", PDF_CONVERT_CHILD="1")
    done_before = manifest_pages_done(manifest_path)
    # Ollama's server, and the llama-server process it starts to run the model.
    helper = ("ollama", "llama-server") if ollama_model(arm_args) else None

    killed_at: int | None = None
    stopped_on_battery = False
    began = datetime.now(UTC).replace(microsecond=0)
    with (
        tempfile.TemporaryFile("w+", encoding="utf-8") as stdout,
        log_path.open("a", encoding="utf-8") as stderr,
    ):
        stderr.write(f"\n$ {' '.join(command)}\n")
        stderr.flush()
        started = time.perf_counter()
        child = subprocess.Popen(command, stdout=stdout, stderr=stderr, env=env, cwd=HERE)
        with Monitor(child.pid, helper_prefix=helper) as monitor:
            while child.poll() is None:
                if stop_on_battery and on_battery():
                    kill_tree(child.pid)
                    stopped_on_battery = True
                    break
                if kill_at is not None:
                    done = manifest_pages_done(manifest_path)
                    if done >= kill_at:
                        kill_tree(child.pid)
                        killed_at = done
                        break
                time.sleep(0.5)
            child.wait()
        wall = time.perf_counter() - started
        stdout.seek(0)
        output = stdout.read()

    run: dict[str, Any] = {
        "command": " ".join(command[1:]),
        "wall_seconds": round(wall, 2),
        "exit_code": child.returncode,
        "pages_done_before": done_before,
        **monitor.to_json(),
    }
    if killed_at is not None or stopped_on_battery:
        if killed_at is not None:
            run["killed_when_manifest_had"] = killed_at
        if stopped_on_battery:
            run["stopped_on_battery"] = True
        run["pages_done_after_kill"] = manifest_pages_done(manifest_path)
        entry = manifest_run_since(manifest_path, began) or {}
        run["pages"] = int(entry.get("pages_done", 0))
        run["seconds"] = float(entry.get("seconds", 0.0))
        run["pages_per_second"] = rate(run["pages"], run["seconds"])
        run["manifest_run_finished_at"] = entry.get("finished_at")
        return run
    try:
        payload = json.loads(output)
    except json.JSONDecodeError:
        run["error"] = f"no JSON summary on stdout (see {log_path}): {output[:200]!r}"
        return run
    run["model_load_seconds"] = payload.get("model_load_seconds")
    if payload.get("files"):
        summary = payload["files"][0]
        run.update(
            engine_id=summary["engine_id"],
            pages=summary["this_run"]["pages"],
            seconds=summary["this_run"]["seconds"],
            pages_per_second=summary["this_run"]["pages_per_second"],
            fatal=summary["this_run"]["fatal"],
            totals=summary["totals"],
            complete=summary["complete"],
        )
    return run


def weighted_mean(runs: list[dict[str, Any]], key: str) -> float | None:
    """Mean of ``key`` over runs, weighted by how long each run took."""
    pairs = [(run[key], run["wall_seconds"]) for run in runs if run.get(key) is not None]
    total = sum(weight for _, weight in pairs)
    if not total:
        return None
    return round(sum(value * weight for value, weight in pairs) / total, 3)


def merge_segments(segments: list[dict[str, Any]]) -> dict[str, Any]:
    """Fold a run that was stopped on battery and resumed into one record."""
    if len(segments) == 1:
        return segments[0]
    merged = dict(segments[-1])
    merged.pop("stopped_on_battery", None)
    merged["pages_done_before"] = segments[0]["pages_done_before"]
    merged["pages"] = sum(segment.get("pages") or 0 for segment in segments)
    merged["seconds"] = round(sum(segment.get("seconds") or 0.0 for segment in segments), 3)
    merged["pages_per_second"] = rate(merged["pages"], merged["seconds"])
    merged["wall_seconds"] = round(sum(segment["wall_seconds"] for segment in segments), 2)
    merged["model_load_seconds"] = max(
        (segment.get("model_load_seconds") or 0.0 for segment in segments), default=0.0
    )
    for key in ("peak_rss_mb", "peak_helper_rss_mb", "gpu_peak_mb"):
        values = [segment[key] for segment in segments if segment.get(key) is not None]
        merged[key] = max(values) if values else None
    baselines = [s["gpu_baseline_mb"] for s in segments if s.get("gpu_baseline_mb") is not None]
    merged["gpu_baseline_mb"] = min(baselines) if baselines else None
    for key in ("on_battery_share", "converter_cpu_cores", "other_cpu_cores"):
        merged[key] = weighted_mean(segments, key)
    merged["power_stops"] = sum(1 for segment in segments if segment.get("stopped_on_battery"))
    merged["waited_for_mains_seconds"] = round(
        sum(segment.get("waited_for_mains_seconds") or 0.0 for segment in segments), 1
    )
    merged["segments"] = [
        {
            key: segment.get(key)
            for key in (
                "wall_seconds",
                "pages",
                "seconds",
                "exit_code",
                "stopped_on_battery",
                "killed_when_manifest_had",
                "pages_done_after_kill",
                "manifest_run_finished_at",
                "on_battery_share",
            )
        }
        for segment in segments
    ]
    return merged


def conditions(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """What the timings were measured under, over all runs of an arm."""
    return {
        "on_battery_share": weighted_mean(runs, "on_battery_share"),
        "converter_cpu_cores": weighted_mean(runs, "converter_cpu_cores"),
        "other_cpu_cores": weighted_mean(runs, "other_cpu_cores"),
        "power_stops": sum(run.get("power_stops", 0) for run in runs),
    }


def cache_reader(cache_root: Path, sha256: str, engine_id: str):
    """``read(page) -> (status, markdown | None)``, mirroring what the indexer reads."""
    cache = PageCache(cache_root, sha256, engine_id)
    manifest = cache.load()

    def read(page: int) -> tuple[str, str | None]:
        record = manifest.pages.get(page) if manifest is not None else None
        if record is None:
            return "pending", None
        if record.status in (STATUS_OK, STATUS_ESCALATED, STATUS_FAILED):
            try:
                return record.status, cache.read_page(page)
            except FileNotFoundError:
                return record.status, None
        return record.status, None

    return manifest, read


def manifest_facts(manifest) -> dict[str, Any]:
    if manifest is None:
        return {}
    failed = [
        {"page": page, "engine": record.engine, "gate": record.gate, "error": record.error}
        for page, record in sorted(manifest.pages.items())
        if record.status == STATUS_FAILED
    ]
    escalated = [page for page, r in sorted(manifest.pages.items()) if r.status == STATUS_ESCALATED]
    gates: dict[str, int] = {}
    notes: dict[str, int] = {}
    for record in manifest.pages.values():
        if record.gate:
            gates[record.gate] = gates.get(record.gate, 0) + 1
        if record.note:
            key = record.note.split(":")[0] if record.note.startswith("primary") else record.note
            notes[key] = notes.get(key, 0) + 1
    return {
        "totals": manifest.totals(),
        "complete": manifest.complete,
        "versions": manifest.engine.get("versions", {}),
        "settings": manifest.engine.get("settings", {}),
        "failed_pages": failed,
        "escalated_pages": len(escalated),
        "gate_reasons": gates,
        "notes": notes,
        "figures": manifest.request_totals("figures"),
        "tables": manifest.request_totals("tables"),
        "pages_with_failed_requests": manifest.pages_with_failed_requests(),
        "runs": manifest.runs,
    }


def corpus_paths(out: Path, name: str) -> tuple[Path, Path]:
    return out / "corpus" / f"{name}.pdf", out / "corpus" / f"{name}.truth.json"


def result_stem(corpus_name: str, arm: str, tag: str | None) -> str:
    return f"{corpus_name}.{arm.replace('+', '_')}" + (f".{tag}" if tag else "")


def save_result(out: Path, corpus_name: str, arm: str, result: dict[str, Any]) -> Path:
    path = out / "results" / f"{result_stem(corpus_name, arm, result.get('tag'))}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return path


def rate(pages: float, seconds: float) -> float | None:
    return round(pages / seconds, 3) if seconds and seconds > 0 else None


def print_scores(scores: dict[str, Any]) -> None:
    for name, block in {**scores["by_class"], "all": scores["overall"]}.items():
        line = (
            f"  {name:<11} pages {block['pages']:>5}  word recall {block['word_recall']:.3f}  "
            f"CER {block['cer']:.3f}"
        )
        if "facts_found" in block:
            line += f"  facts {block['facts_found']:.3f} of {block['facts']}"
        if "cell_structure_recall" in block:
            line += (
                f"  cells {block['cell_text_recall']:.3f} text / "
                f"{block['cell_structure_recall']:.3f} structure"
            )
        if "cell_header_recall" in block:
            line += (
                f"  chosen cells {block['cell_header_recall']:.3f} under their header "
                f"({block['cell_whole_row_recall']:.3f} in a whole row) / "
                f"{block['cell_value_recall']:.3f} on the page, of {block['cell_facts']}"
            )
        if "numbers_written" in block:
            line += (
                f"  numbers not on the page {block['numbers_not_on_page']} "
                f"of {block['numbers_written']}"
            )
        log(line + f"  {block['status']}")
    figures = scores.get("figures", {})
    groups = {
        "all figures": figures.get("all", {}),
        **figures.get("by_kind", {}),
        **figures.get("by_rendering", {}),
    }
    for name, block in groups.items():
        if not block.get("figures"):
            continue
        log(
            f"  {name:<11} figures {block['figures']:>3}  "
            f"described {block['figures_described']:>3}  "
            f"facts stated {fmt(block['fact_recall'])} of {block['facts']}  "
            f"numbers not printed in the figure {block['numbers_not_printed']} "
            f"of {block['numbers_stated']}  "
            f"arrows not in the figure {block['arrows_not_in_figure']} "
            f"of {block['arrows_stated']}"
        )


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------


def cmd_corpus(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    if args.profile == "policy":
        _pdf, truth_path = corpus_module.generate_policy(
            args.out / "corpus", args.name or "policy_generated", seed=args.seed, log=log
        )
    else:
        _pdf, truth_path = corpus_module.generate(
            args.out / "corpus",
            args.name or f"bench_{args.pages}",
            args.pages,
            seed=args.seed,
            questions=args.questions,
            log=log,
        )
    log(corpus_module.describe(corpus_module.load_truth(truth_path)))
    log(f"generated in {time.perf_counter() - started:.1f} s")
    return 0


def cmd_scan_copy(args: argparse.Namespace) -> int:
    """A real PDF with some pages turned into scans of themselves, plus its ground truth."""
    annotations = None
    if args.annotations:
        annotations = json.loads(args.annotations.read_text(encoding="utf-8"))
    _pdf, truth_path = corpus_module.scan_copy(
        args.source,
        args.out / "corpus",
        args.name,
        parse_pages(args.pages) if args.pages else [],
        seed=args.seed,
        header_band=args.header_band,
        footer_band=args.footer_band,
        annotations=annotations,
        log=log,
    )
    log(corpus_module.describe(corpus_module.load_truth(truth_path)))
    return 0


def cmd_convert(args: argparse.Namespace) -> int:
    if args.extra:
        return convert_extra(args)
    if not args.corpus:
        log("convert: give --corpus NAME or --extra PATH")
        return 1
    arm_args, engine_id, where = ARMS[args.arm]
    pdf, truth_path = corpus_paths(args.out, args.corpus)
    truth = corpus_module.load_truth(truth_path)
    cache = args.out / "cache"
    log_path = args.out / "results" / f"{result_stem(args.corpus, args.arm, args.tag)}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    extra = ["--force"] if args.force else []

    result: dict[str, Any] = {
        "arm": args.arm,
        "tag": args.tag,
        "runs_on": where,
        "corpus": args.corpus,
        "profile": truth.get("profile", "mixed"),
        "engine_id": engine_id,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "host": host_info(),
        "runs": [],
    }
    if on_battery() and not args.mains_only:
        log("WARNING: on battery; the timings will understate this machine (see --mains-only)")
    model = ollama_model(arm_args)
    if model:
        if args.mains_only:
            wait_for_mains()
        result["ollama"] = warm_ollama(model)
        log(f"ollama: {result['ollama']}")

    # The classes this file has, in the order the generator lists them.
    present = [name for name in corpus_module.ALL_CLASSES if name in truth["class_counts"]]
    if args.classes or args.sample:
        # Part of the file only: the scores then cover just the pages that were run.
        result["classes"] = list(args.classes or present)
        result["sample_per_class"] = args.sample
        result["pages_run"] = []
    if args.by_class or args.classes or args.sample:
        first = True
        for name in args.classes or present:
            pages = [p["page"] for p in truth["pages"] if p["page_class"] == name]
            if not pages:
                log(f"[{args.arm}] {name}: no such pages in {args.corpus}")
                continue
            if args.sample and args.sample < len(pages):
                step = len(pages) / args.sample  # evenly spread over the file
                pages = [pages[int(index * step)] for index in range(args.sample)]
            if "pages_run" in result:
                result["pages_run"] += pages
            log(f"[{args.arm}] {name}: {len(pages)} pages")
            run = run_tool(
                pdf,
                arm_args,
                engine_id,
                cache,
                log_path,
                pages=pages,
                extra_args=extra if first else None,
                mains_only=args.mains_only,
            )
            run["label"] = name
            result["runs"].append(run)
            first = False
            log(f"  {run.get('pages')} pages in {run.get('seconds')} s, exit {run['exit_code']}")
    else:
        if args.kill_at:
            log(f"[{args.arm}] whole file, to be killed at about {args.kill_at} pages")
            run = run_tool(
                pdf,
                arm_args,
                engine_id,
                cache,
                log_path,
                kill_at=args.kill_at,
                extra_args=extra,
                mains_only=args.mains_only,
            )
            run["label"] = "killed"
            result["runs"].append(run)
            log(
                f"  killed when the manifest had {run.get('killed_when_manifest_had')} pages "
                f"after {run['wall_seconds']} s"
            )
            extra = []
        log(f"[{args.arm}] whole file{' (resume)' if args.kill_at else ''}")
        run = run_tool(
            pdf, arm_args, engine_id, cache, log_path, extra_args=extra, mains_only=args.mains_only
        )
        run["label"] = "resume" if args.kill_at else "all"
        result["runs"].append(run)
        log(f"  {run.get('pages')} pages in {run.get('seconds')} s, exit {run['exit_code']}")

    finish_result(args.out, result, truth, cache)
    return 0


def finish_result(out: Path, result: dict[str, Any], truth: dict[str, Any], cache: Path) -> None:
    manifest, read = cache_reader(cache, truth["sha256"], result["engine_id"])
    result["cache"] = manifest_facts(manifest)
    only = set(result["pages_run"]) if result.get("pages_run") else None
    result["scores"] = scoring.score_pages(truth, read, only)
    finished = [run for run in result["runs"] if run.get("seconds")]
    pages = sum(run["pages"] for run in finished)
    seconds = sum(run["seconds"] for run in finished)
    result["throughput"] = {
        "pages": pages,
        "conversion_seconds": round(seconds, 1),
        "pages_per_second": rate(pages, seconds),
        "wall_seconds": round(sum(run["wall_seconds"] for run in result["runs"]), 1),
        "model_load_seconds": max(
            (run.get("model_load_seconds") or 0.0 for run in result["runs"]), default=0.0
        ),
        "by_class": {
            run["label"]: rate(run["pages"], run["seconds"])
            for run in finished
            if run["label"] in corpus_module.ALL_CLASSES
        },
        "peak_rss_mb": max((run["peak_rss_mb"] for run in result["runs"]), default=0),
        "peak_helper_rss_mb": max(
            (run.get("peak_helper_rss_mb") or 0 for run in result["runs"]), default=0
        ),
        "gpu_baseline_mb": min(
            (
                run["gpu_baseline_mb"]
                for run in result["runs"]
                if run["gpu_baseline_mb"] is not None
            ),
            default=None,
        ),
        "gpu_peak_mb": max(
            (run["gpu_peak_mb"] for run in result["runs"] if run["gpu_peak_mb"] is not None),
            default=None,
        ),
    }
    hard = [r for r in finished if r["label"] in ("scan", "table")]
    if hard:
        result["throughput"]["scan_and_table_pages_per_second"] = rate(
            sum(r["pages"] for r in hard), sum(r["seconds"] for r in hard)
        )
    result["throughput"]["conditions"] = conditions(result["runs"])
    # The tool's own record of every run on this cache entry, including killed
    # ones and runs from an earlier invocation of this script.
    tool_runs = result["cache"].get("runs", [])
    if tool_runs:
        tool_pages = sum(int(run.get("pages_done", 0)) for run in tool_runs)
        tool_seconds = sum(float(run.get("seconds", 0.0)) for run in tool_runs)
        result["throughput"]["tool_runs"] = {
            "runs": len(tool_runs),
            "runs_without_finish": sum(1 for run in tool_runs if not run.get("finished_at")),
            "pages": tool_pages,
            "conversion_seconds": round(tool_seconds, 1),
            "pages_per_second": rate(tool_pages, tool_seconds),
        }
    path = save_result(out, result["corpus"], result["arm"], result)
    log(f"[{result['arm']}] {result['throughput']}")
    print_scores(result["scores"])
    log(f"saved {path}")


def cmd_score(args: argparse.Namespace) -> int:
    """Re-score an arm from the cache without converting anything."""
    path = args.out / "results" / f"{result_stem(args.corpus, args.arm, args.tag)}.json"
    result = json.loads(path.read_text(encoding="utf-8"))
    _pdf, truth_path = corpus_paths(args.out, args.corpus)
    finish_result(args.out, result, corpus_module.load_truth(truth_path), args.out / "cache")
    return 0


def cmd_baseline(args: argparse.Namespace) -> int:
    """pypdf, the app's default PDF backend: one ``extract_text()`` per page."""
    from importlib.metadata import version

    from pypdf import PdfReader

    pdf, truth_path = corpus_paths(args.out, args.corpus)
    truth = corpus_module.load_truth(truth_path)
    texts: dict[int, tuple[str, str | None]] = {}
    with Monitor(os.getpid()) as monitor:
        started = time.perf_counter()
        reader = PdfReader(str(pdf))
        for number in range(1, len(reader.pages) + 1):
            try:
                text = reader.pages[number - 1].extract_text() or ""
            except Exception as exc:  # noqa: BLE001 - recorded, as the app does
                texts[number] = ("failed", None)
                log(f"  page {number}: {type(exc).__name__}: {exc}")
                continue
            texts[number] = ("ok", text) if text.strip() else ("empty", None)
        seconds = time.perf_counter() - started
    pages = len(texts)
    runs = [
        {
            "label": "all",
            "pages": pages,
            "seconds": round(seconds, 2),
            "wall_seconds": round(seconds, 2),
            **monitor.to_json(),
        }
    ]
    result: dict[str, Any] = {
        "arm": BASELINE_ARM,
        "runs_on": "cpu",
        "corpus": args.corpus,
        "engine_id": "pypdf",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "host": host_info(),
        "runs": runs,
        "cache": {
            "versions": {"pypdf": version("pypdf")},
            "totals": {
                status: sum(1 for s, _ in texts.values() if s == status)
                for status in ("ok", "empty", "failed")
            },
        },
        "scores": scoring.score_pages(truth, lambda page: texts.get(page, ("pending", None))),
        "throughput": {
            "pages": pages,
            "conversion_seconds": round(seconds, 1),
            "pages_per_second": rate(pages, seconds),
            "peak_rss_mb": round(monitor.peak_rss_mb),
            "conditions": conditions(runs),
            "note": "in-process; peak RSS includes this benchmark script and the ground truth",
        },
    }
    path = save_result(args.out, args.corpus, BASELINE_ARM, result)
    log(f"[pypdf] {result['throughput']}")
    print_scores(result["scores"])
    log(f"saved {path}")
    return 0


def convert_extra(args: argparse.Namespace) -> int:
    """Real PDFs: no ground truth, so report speed, page statuses and agreement
    with the PDF's own text layer (meaningful for digitally produced files)."""
    from pypdf import PdfReader

    arm_args, engine_id, where = ARMS[args.arm]
    cache = args.out / "cache"
    pdfs: list[Path] = []
    for path in args.extra:
        pdfs.extend(sorted(path.rglob("*.pdf")) if path.is_dir() else [path])
    if not pdfs:
        log("no PDF files found")
        return 1
    if on_battery() and not args.mains_only:
        log("WARNING: on battery; the timings will understate this machine (see --mains-only)")
    model = ollama_model(arm_args)
    if model and args.mains_only:
        wait_for_mains()
    placement = warm_ollama(model) if model else None
    for pdf in pdfs:
        name = "extra_" + "".join(c if c.isalnum() else "_" for c in pdf.stem)[:60]
        log_path = args.out / "results" / f"{name}.{args.arm.replace('+', '_')}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log(f"[{args.arm}] {pdf.name}")
        run = run_tool(
            pdf,
            arm_args,
            engine_id,
            cache,
            log_path,
            extra_args=["--force"] if args.force else [],
            mains_only=args.mains_only,
        )
        run["label"] = "all"
        manifest, read = cache_reader(cache, sha256_file(pdf), engine_id)
        agreement: list[float] = []
        text_pages = 0
        output_chars: list[int] = []
        reader = PdfReader(str(pdf))
        for number in range(1, len(reader.pages) + 1):
            _status, markdown = read(number)
            output_chars.append(len(markdown or ""))
            try:
                layer = scoring.tokens(reader.pages[number - 1].extract_text() or "")
            except Exception:  # noqa: BLE001
                continue
            if len(layer) >= 20:
                text_pages += 1
                agreement.append(scoring.word_recall(layer, scoring.tokens(markdown or "")))
        result = {
            "arm": args.arm,
            "runs_on": where,
            "corpus": name,
            "file": str(pdf),
            "engine_id": engine_id,
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "host": host_info(),
            "ollama": placement,
            "runs": [run],
            "cache": manifest_facts(manifest),
            "extra": {
                "pages": len(reader.pages),
                "pages_with_text_layer": text_pages,
                "text_layer_word_recall": round(mean(agreement), 4) if agreement else None,
                "mean_output_chars": round(mean(output_chars)) if output_chars else 0,
            },
            "throughput": {
                "pages": run.get("pages"),
                "conversion_seconds": run.get("seconds"),
                "pages_per_second": run.get("pages_per_second"),
                "model_load_seconds": run.get("model_load_seconds"),
                "peak_rss_mb": run["peak_rss_mb"],
                "peak_helper_rss_mb": run.get("peak_helper_rss_mb"),
                "gpu_baseline_mb": run["gpu_baseline_mb"],
                "gpu_peak_mb": run["gpu_peak_mb"],
                "conditions": conditions([run]),
            },
        }
        path = save_result(args.out, name, args.arm, result)
        log(f"  {result['throughput']}")
        log(f"  {result['cache'].get('totals')}  {result['extra']}")
        log(f"saved {path}")
    return 0


def fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def fmt_conditions(found: dict[str, Any] | None) -> str:
    """``"mains, 0.4 cores of other load"``: what a timing was measured under."""
    if not found:
        return "not recorded"
    share = found.get("on_battery_share")
    if share is None:
        power = "no battery"
    elif share < 0.005:
        # Zero, or the moment it took to notice the switch and stop the run.
        power = "mains"
    elif share >= 0.995:
        power = "battery"
    else:
        power = f"battery {share:.0%} of the run"
    other = found.get("other_cpu_cores")
    text = power if other is None else f"{power}, {other:.1f} cores of other load"
    stops = found.get("power_stops")
    return f"{text}, {stops} stop(s) for battery" if stops else text


def arm_label(result: dict[str, Any]) -> str:
    label = result["arm"] + (f" ({result['tag']})" if result.get("tag") else "")
    if result.get("pages_run"):
        part = f"{len(result['pages_run'])} {', '.join(result['classes'])} pages only"
        label += f" [{part}]"
    return label


def policy_table(corpus_name: str, rows: list[dict[str, Any]]) -> list[str]:
    """One table for a policy file or a real document: text, tables and figures per arm."""
    classes = [
        name
        for name in corpus_module.ALL_CLASSES
        if any(name in r["scores"]["by_class"] for r in rows)
    ]
    lines = [
        f"## {corpus_name}",
        "",
        "Word recall per page class. Facts: share of the facts on the pages whose evidence "
        "(the answer and what it belongs to) is in the page text. Cells under header: share "
        "of the chosen table cells that a reader can attach to their row and their own "
        "header; in a whole row: share of them that came back in one table row with their "
        "row label, nothing to piece together; cell text: share whose text is on the page "
        "at all. Figure facts: share of the data labels and arrows of the figures that the "
        "page text states. The three 'not ...' columns count what the output states and the "
        "page does not show.",
        "",
        "| Arm | Pages | "
        + " | ".join(classes)
        + " | Facts | Cells under header | In a whole row | Cell text | Figure facts "
        "| Numbers not in the figure | Arrows not in the figure | Numbers not on the page "
        "| Failed pages | Failed requests | Pages/s | Timed on |",
        "|---|---|" + "---|" * len(classes) + "---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        by_class = r["scores"]["by_class"]
        overall = r["scores"]["overall"]
        figure = r["scores"].get("figures", {}).get("all", {})
        only = r.get("classes")

        def recall(name: str, by_class=by_class, only=only) -> str:
            if only and name not in only:
                return "not run"
            block = by_class.get(name)
            return f"{block['word_recall']:.3f}" if block else "-"

        def of(part: Any, whole: Any) -> str:
            return "-" if whole is None or part is None else f"{part} of {whole}"

        stray = of(overall.get("numbers_not_on_page"), overall.get("numbers_written"))
        through = r["throughput"]
        lines.append(
            f"| {arm_label(r)} | {overall['pages']} | "
            + " | ".join(recall(name) for name in classes)
            + f" | {fmt(overall.get('facts_found'))} "
            f"| {fmt(overall.get('cell_header_recall'))} of {overall.get('cell_facts', 0)} "
            f"| {fmt(overall.get('cell_whole_row_recall'))} "
            f"| {fmt(overall.get('cell_value_recall'))} "
            f"| {fmt(figure.get('fact_recall'))} "
            f"| {of(figure.get('numbers_not_printed'), figure.get('numbers_stated'))} "
            f"| {of(figure.get('arrows_not_in_figure'), figure.get('arrows_stated'))} "
            f"| {stray} | {overall['status'].get('failed', 0)} "
            f"| {len(r['cache'].get('pages_with_failed_requests', []))} "
            f"| {fmt(through.get('pages_per_second'), 2)} "
            f"| {fmt_conditions(through.get('conditions'))} |"
        )
    lines.append("")
    return lines


def cmd_report(args: argparse.Namespace) -> int:
    results = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted((args.out / "results").glob("*.json"))
    ]
    lines: list[str] = ["# Converter benchmark", ""]
    if results:
        host = results[0]["host"]
        lines += [
            f"Host: {host.get('cpu')}, {host.get('cores')} cores / {host.get('threads')} threads, "
            f"{host.get('ram_gb')} GB RAM, GPU {host.get('gpu')}; {host.get('platform')}.",
            "",
        ]
    for corpus_name in sorted({r["corpus"] for r in results if "scores" in r}):
        rows = [r for r in results if r["corpus"] == corpus_name and "scores" in r]
        if rows[0].get("profile", "mixed") != "mixed":
            lines += policy_table(corpus_name, rows)
            continue
        lines += [
            f"## {corpus_name}",
            "",
            "Word recall / CER per page class; cells = table cells returned as cells.",
            "",
            "| Arm | Runs on | Pages/s | Prose | Two-column | Table | Table cells | Scan "
            "| Scan+table recall | Scan+table pages/s | Failed | Empty | Escalated "
            "| Peak RAM (MB) | GPU peak (MB) | Timed on |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for r in rows:
            by_class = r["scores"]["by_class"]
            only = r.get("classes")  # set when just some page classes were converted

            def pair(name: str, by_class=by_class, only=only) -> str:
                block = by_class.get(name)
                if only and name not in only:
                    return "not run"
                return f"{block['word_recall']:.3f} / {block['cer']:.3f}" if block else "-"

            status = r["scores"]["overall"]["status"]
            through = r["throughput"]
            ram = through.get("peak_rss_mb")
            helper = through.get("peak_helper_rss_mb")
            hard_run = not only or {"scan", "table"} <= set(only)
            table_run = not only or "table" in only
            # A CPU arm does not touch the GPU: what was in use then belongs to other programs.
            gpu_peak = through.get("gpu_peak_mb") if r["runs_on"] == "gpu" else None
            cells = by_class.get("table", {}).get("cell_structure_recall") if table_run else None
            hard_recall = r["scores"]["scan_and_table"].get("word_recall") if hard_run else None
            lines.append(
                f"| {arm_label(r)} | {r['runs_on']} | {fmt(through.get('pages_per_second'), 2)} "
                f"| {pair('prose')} | {pair('two_column')} | {pair('table')} "
                f"| {fmt(cells)} "
                f"| {pair('scan')} | {fmt(hard_recall)} "
                f"| {fmt(through.get('scan_and_table_pages_per_second') if hard_run else None, 2)} "
                f"| {status.get('failed', 0)} | {status.get('empty', 0)} "
                f"| {status.get('escalated', 0)} "
                f"| {ram}{f' + {helper} Ollama' if helper else ''} "
                f"| {fmt(gpu_peak)} "
                f"| {fmt_conditions(through.get('conditions'))} |"
            )
        lines.append("")
        timed = [r for r in rows if r["throughput"].get("by_class")]
        if timed:
            lines += [
                "Pages per second by page class (conversion time, model loading excluded):",
                "",
                "| Arm | Prose | Two-column | Table | Scan | Model load (s) |",
                "|---|---|---|---|---|---|",
            ]
            for r in timed:
                rates = r["throughput"]["by_class"]
                lines.append(
                    f"| {arm_label(r)} | {fmt(rates.get('prose'), 2)} "
                    f"| {fmt(rates.get('two_column'), 2)} | {fmt(rates.get('table'), 2)} "
                    f"| {fmt(rates.get('scan'), 2)} "
                    f"| {fmt(r['throughput'].get('model_load_seconds'), 1)} |"
                )
            lines.append("")
    extras = [r for r in results if "extra" in r]
    if extras:
        lines += [
            "## Real PDFs (no ground truth)",
            "",
            "| File | Arm | Pages | Pages/s | ok | escalated | empty | failed "
            "| Text-layer word recall | Peak RAM (MB) |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for r in extras:
            totals = r["cache"].get("totals", {})
            lines.append(
                f"| {Path(r['file']).name} | {r['arm']} | {r['extra']['pages']} "
                f"| {fmt(r['throughput'].get('pages_per_second'), 2)} | {totals.get('ok', 0)} "
                f"| {totals.get('escalated', 0)} | {totals.get('empty', 0)} "
                f"| {totals.get('failed', 0)} | {fmt(r['extra']['text_layer_word_recall'])} "
                f"| {r['throughput'].get('peak_rss_mb')} |"
            )
        lines.append("")
    text = "\n".join(lines)
    (args.out / "report.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="benchmark directory")
    commands = parser.add_subparsers(dest="command", required=True)

    corpus = commands.add_parser("corpus", help="generate a PDF and its ground truth")
    corpus.add_argument(
        "--profile",
        default="mixed",
        choices=("mixed", "policy"),
        help="mixed: prose, two-column, table and scan pages, as many as --pages says; "
        "policy: 50 pages of charts, diagrams, hard tables and hard scans",
    )
    corpus.add_argument("--pages", type=int, default=300, help="mixed profile only")
    corpus.add_argument("--name", default=None, help="default: bench_<pages> or policy_generated")
    corpus.add_argument("--seed", type=int, default=7)
    corpus.add_argument("--questions", type=int, default=200, help="mixed profile only")
    corpus.set_defaults(handler=cmd_corpus)

    scan_copy = commands.add_parser(
        "scan-copy",
        help="copy a real PDF with some pages replaced by scans of themselves; "
        "the truth is the original's text layer",
    )
    scan_copy.add_argument("--source", type=Path, required=True, help="the original PDF")
    scan_copy.add_argument("--name", required=True, help="corpus name of the copy")
    scan_copy.add_argument("--pages", default=None, help="pages to turn into scans, e.g. 5,12-14")
    scan_copy.add_argument("--seed", type=int, default=7)
    scan_copy.add_argument(
        "--header-band",
        type=float,
        default=60.0,
        help="text that ends above this many points from the top is the running header",
    )
    scan_copy.add_argument(
        "--footer-band",
        type=float,
        default=690.0,
        help="a page number that starts below this many points from the top is left out",
    )
    scan_copy.add_argument(
        "--annotations",
        type=Path,
        default=None,
        help="JSON with the class, figures and table cells of pages (see corpus.scan_copy)",
    )
    scan_copy.set_defaults(handler=cmd_scan_copy)

    convert = commands.add_parser(
        "convert", help="run one arm on a generated corpus, or on real PDFs with --extra"
    )
    convert.add_argument("--corpus", default=None, help="corpus name, e.g. bench_300")
    convert.add_argument(
        "--extra",
        nargs="+",
        type=Path,
        default=None,
        help="real PDF files or folders of PDFs to run instead of a generated corpus",
    )
    convert.add_argument("--arm", required=True, choices=sorted(ARMS))
    convert.add_argument(
        "--by-class",
        action="store_true",
        help="one run per page class, which gives pages per second for each class",
    )
    convert.add_argument(
        "--classes",
        nargs="+",
        choices=corpus_module.ALL_CLASSES,
        default=None,
        help="convert only these page classes (one run each); the others stay unconverted",
    )
    convert.add_argument(
        "--sample",
        type=int,
        default=None,
        help="convert this many pages of each class, evenly spread over the file",
    )
    convert.add_argument(
        "--kill-at",
        type=int,
        default=None,
        help="hard-kill the first run once this many pages are in the manifest, then resume",
    )
    convert.add_argument("--force", action="store_true", help="discard this arm's cache first")
    convert.add_argument(
        "--mains-only",
        action="store_true",
        help="wait for mains power; stop a run that drops to battery and resume it on mains",
    )
    convert.add_argument(
        "--tag",
        default=None,
        help="suffix for the result file, to keep a repeat run next to the earlier one",
    )
    convert.set_defaults(handler=cmd_convert)

    baseline = commands.add_parser("baseline", help="pypdf, the app's default backend")
    baseline.add_argument("--corpus", required=True)
    baseline.set_defaults(handler=cmd_baseline)

    score = commands.add_parser("score", help="re-score an arm from its cache")
    score.add_argument("--corpus", required=True)
    score.add_argument("--arm", required=True, choices=sorted(ARMS))
    score.add_argument("--tag", default=None)
    score.set_defaults(handler=cmd_score)

    report = commands.add_parser("report", help="write report.md from the saved results")
    report.set_defaults(handler=cmd_report)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
