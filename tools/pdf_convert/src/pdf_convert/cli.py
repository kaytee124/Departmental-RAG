"""``pdf-convert``: fill the RAG page cache for one or more PDFs.

    uv run --project tools/pdf_convert pdf-convert report.pdf \\
        --engine marker --mode fast --figures ollama:qwen2.5vl:7b --cache data/rag_cache

Exit codes: 0 every page converted, 2 some pages are recorded as failed or a
figure or table request on a page failed, 1 the run could not start or had to
stop (engine unavailable), 130 interrupted.
Re-running the same command continues where the previous run stopped.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TextIO

from pdf_convert.convert import ConvertOptions, ConvertResult, convert_pdf
from pdf_convert.engines import Engine, EngineError, EngineUnavailable, build_engine

EXIT_OK = 0
EXIT_FATAL = 1
EXIT_FAILED_PAGES = 2
EXIT_INTERRUPTED = 130


def parse_pages(spec: str) -> list[int]:
    """``"1-3,7"`` -> ``[1, 2, 3, 7]``."""
    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        first, dash, last = part.partition("-")
        start = int(first)
        end = int(last) if dash else start
        if start < 1 or end < start:
            raise argparse.ArgumentTypeError(f"bad page range {part!r}")
        pages.update(range(start, end + 1))
    return sorted(pages)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf-convert",
        description="Convert PDFs to per-page Markdown in the RAG page cache.",
    )
    parser.add_argument("paths", nargs="+", type=Path, help="PDF files or folders of PDFs")
    parser.add_argument(
        "--engine",
        default="marker",
        help="primary engine: marker, pymupdf or ollama:<model> (default: marker)",
    )
    parser.add_argument(
        "--mode",
        default="fast",
        choices=("fast", "balanced"),
        help="marker mode: fast runs on CPU, balanced adds Marker's VLM on a GPU",
    )
    parser.add_argument(
        "--vlm",
        default=None,
        help="escalation engine for pages that trip the quality gate, e.g. ollama:qwen2.5vl:3b",
    )
    parser.add_argument(
        "--figures",
        default=None,
        help="have a vision model describe charts and diagrams, e.g. ollama:qwen2.5vl:7b "
        "(marker engine). The descriptions go into the page text under a label that names "
        "the model; the cache entry is named after it too",
    )
    parser.add_argument(
        "--tables",
        default=None,
        help="have a vision model check marker's tables against the page image, "
        "e.g. ollama:qwen2.5vl:7b. A corrected table that has lost words is not taken",
    )
    parser.add_argument(
        "--tables-when",
        default="split",
        choices=("split", "always"),
        help="which tables --tables shows to the model: split (default) only those whose rows "
        "marker wrote line by line, which is what the check repairs; always every table, "
        "at about a minute each",
    )
    parser.add_argument(
        "--figure-dpi", type=int, default=170, help="render resolution of a figure for --figures"
    )
    parser.add_argument("--cache", type=Path, default=Path("data/rag_cache"), help="cache root")
    parser.add_argument("--batch-size", type=int, default=100, help="pages per batch")
    parser.add_argument("--pages", type=parse_pages, default=None, help="e.g. 1-50,75")
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="re-run pages recorded as failed, and pages on which a figure or table request failed",
    )
    parser.add_argument("--force", action="store_true", help="discard the cache entry first")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--vlm-dpi", type=int, default=150, help="render resolution for the VLM")
    parser.add_argument("--vlm-concurrency", type=int, default=2, help="VLM requests in flight")
    parser.add_argument("--vlm-timeout", type=float, default=300.0, help="seconds per VLM page")
    parser.add_argument("--pdftext-workers", type=int, default=None, help="marker text workers")
    parser.add_argument(
        "--marker-positional-margins",
        action="store_true",
        help="let marker also drop short text at the very top or bottom of a page by position "
        "alone (its default); off here because it removes short closing paragraphs",
    )
    parser.add_argument("--json", action="store_true", help="print a JSON summary on stdout")
    parser.add_argument("--quiet", action="store_true", help="no progress lines on stderr")
    return parser


def collect_pdfs(paths: Sequence[Path]) -> list[Path]:
    found: list[Path] = []
    for path in paths:
        if path.is_dir():
            found.extend(sorted(p for p in path.rglob("*.pdf") if p.is_file()))
        else:
            found.append(path)
    return found


def format_summary(summary: dict[str, Any]) -> str:
    totals = summary["totals"]
    run = summary["this_run"]
    lines = [
        f"{summary['file']}: {summary['page_count']} pages, engine {summary['engine_id']}",
        "  "
        + ", ".join(
            f"{name} {totals.get(name, 0)}"
            for name in ("ok", "escalated", "empty", "failed", "pending")
        ),
    ]
    if run["pages"]:
        rate = f" ({run['pages_per_second']} pages/s)" if run["pages_per_second"] else ""
        lines.append(f"  this run: {run['pages']} pages in {run['seconds']} s{rate}")
    else:
        lines.append("  this run: nothing to do, cache is up to date")
    if run["interrupted"]:
        lines.append("  interrupted: run the same command again to continue")
    if run["fatal"]:
        lines.append(f"  stopped: {run['fatal']}")
    failed = summary["failed_pages"]
    for item in failed[:20]:
        lines.append(f"  FAILED page {item['page']} [{item['engine']}]: {item['error']}")
    if len(failed) > 20:
        lines.append(f"  ... and {len(failed) - 20} more failed pages (see manifest.json)")
    figures = summary.get("figures")
    if figures:
        lines.append(
            f"  figures: {figures.get('regions', 0)} drawn regions, "
            f"{figures.get('described', 0)} described, {figures.get('none', 0)} not a figure, "
            f"{figures.get('table', 0)} table grids not asked about, "
            f"{figures.get('failed', 0)} failed"
        )
    tables = summary.get("tables")
    if tables:
        lines.append(
            f"  tables: {tables.get('checked', 0)} shown to the model, "
            f"{tables.get('corrected', 0)} corrected, "
            f"{tables.get('refused', 0)} corrections refused (they lost words), "
            f"{tables.get('failed', 0)} failed; not shown: "
            f"{tables.get('whole', 0)} with whole rows, "
            f"{tables.get('contents', 0)} tables of contents"
        )
    requests = summary.get("failed_requests", [])
    for item in requests[:20]:
        reason = item["errors"][0] if item["errors"] else "no reason recorded"
        lines.append(
            f"  FAILED {item['what']} request on page {item['page']} ({item['failed']}): {reason}"
        )
    if len(requests) > 20:
        lines.append(f"  ... and {len(requests) - 20} more (see manifest.json)")
    if requests:
        lines.append("  the text of those pages is in the cache; --retry-failed asks again")
    lines.append(f"  cache: {summary['cache_dir']}")
    return "\n".join(lines)


def run(argv: Sequence[str]) -> int:
    args = build_parser().parse_args(list(argv))
    if not args.json:
        return _run(args, sys.stdout)
    # With --json, stdout carries the summary and nothing else. Libraries that
    # print notices while converting (pymupdf4llm does) are sent to stderr.
    summary_out = sys.stdout
    sys.stdout = sys.stderr
    try:
        return _run(args, summary_out)
    finally:
        sys.stdout = summary_out


def _run(args: argparse.Namespace, summary_out: TextIO) -> int:
    def log(message: str) -> None:
        if not args.quiet:
            print(message, file=sys.stderr, flush=True)

    pdfs = collect_pdfs(args.paths)
    missing = [str(path) for path in pdfs if not path.is_file()]
    if missing or not pdfs:
        print(f"pdf-convert: no such PDF: {', '.join(missing) or args.paths}", file=sys.stderr)
        return EXIT_FATAL

    engine_options = {
        "mode": args.mode,
        "pdftext_workers": args.pdftext_workers,
        "positional_margins": args.marker_positional_margins,
        "ollama_url": args.ollama_url,
        "vlm_dpi": args.vlm_dpi,
        "vlm_concurrency": args.vlm_concurrency,
        "vlm_timeout": args.vlm_timeout,
        "figures": args.figures,
        "tables": args.tables,
        "tables_when": args.tables_when,
        "figure_dpi": args.figure_dpi,
    }
    primary: Engine | None = None
    vlm: Engine | None = None
    results: list[ConvertResult] = []
    exit_code = EXIT_OK
    try:
        primary = build_engine(args.engine, **engine_options)
        # Figures and tables are the primary engine's business, not the escalation engine's.
        escalation_options = {**engine_options, "figures": None, "tables": None}
        vlm = build_engine(args.vlm, **escalation_options) if args.vlm else None
        options = ConvertOptions(
            cache_root=args.cache,
            batch_size=args.batch_size,
            pages=args.pages,
            retry_failed=args.retry_failed,
            force=args.force,
            log=log,
        )
        for pdf in pdfs:
            log(
                f"converting {pdf.name} with {primary.engine_id}"
                + (f" + {vlm.engine_id}" if vlm else "")
            )
            result = convert_pdf(pdf, primary, vlm, options)
            results.append(result)
            if result.interrupted:
                exit_code = EXIT_INTERRUPTED
                break
            if result.fatal:
                exit_code = EXIT_FATAL
                break
            if result.failed_pages or result.pages_with_failed_requests:
                exit_code = EXIT_FAILED_PAGES
    except (EngineUnavailable, EngineError, FileNotFoundError) as exc:
        print(f"pdf-convert: {exc}", file=sys.stderr)
        exit_code = EXIT_FATAL
    finally:
        for engine in (primary, vlm):
            if engine is not None:
                engine.close()

    summaries = [result.summary() for result in results]
    if args.json:
        payload = {
            "exit_code": exit_code,
            "model_load_seconds": round(float(getattr(primary, "model_load_seconds", 0.0)), 3),
            "files": summaries,
        }
        print(json.dumps(payload, indent=1), file=summary_out, flush=True)
    else:
        for summary in summaries:
            print(format_summary(summary), file=summary_out)
    return exit_code


def main(argv: Sequence[str] | None = None) -> int:
    """Console entry point.

    On Windows the converter re-launches itself in Python's UTF-8 mode: Marker's
    OCR package reads its JSON metadata with the locale encoding, which fails on
    cp1252. UTF-8 mode can only be chosen at interpreter start-up.
    """
    arguments = list(sys.argv[1:] if argv is None else argv)
    if os.name == "nt" and not sys.flags.utf8_mode and not os.environ.get("PDF_CONVERT_CHILD"):
        env = dict(os.environ, PYTHONUTF8="1", PDF_CONVERT_CHILD="1")
        child = subprocess.Popen([sys.executable, "-m", "pdf_convert", *arguments], env=env)
        while True:
            try:
                return child.wait()
            except KeyboardInterrupt:
                # The child received the same Ctrl+C and is saving its manifest.
                continue
    return run(arguments)


if __name__ == "__main__":
    raise SystemExit(main())
