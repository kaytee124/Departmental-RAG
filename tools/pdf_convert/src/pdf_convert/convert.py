"""Convert a PDF into the page cache: batching, resume, quality gate, escalation."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pdf_convert import __version__
from pdf_convert.cache import (
    STATUS_EMPTY,
    STATUS_ESCALATED,
    STATUS_FAILED,
    STATUS_OK,
    Manifest,
    PageCache,
    PageRecord,
    now_iso,
    sha256_file,
)
from pdf_convert.engines.base import Engine, EngineError, EngineUnavailable, PageOutput
from pdf_convert.pdfio import PdfFile
from pdf_convert.quality import (
    GATE_GARBLED,
    GATE_LOW_TEXT,
    GATE_NO_TEXT,
    GateConfig,
    assess,
    visible_chars,
)

GATE_ENGINE_ERROR = "engine_error"

# A run is aborted, instead of recording every page as failed, when the primary
# engine errors on every page of its first batch and that batch is at least this big.
BROKEN_ENGINE_MIN_BATCH = 5


def _silent(_message: str) -> None:
    return None


@dataclass
class ConvertOptions:
    cache_root: Path
    batch_size: int = 100
    pages: Sequence[int] | None = None  # restrict the run to these 1-based pages
    retry_failed: bool = False
    force: bool = False
    gate: GateConfig = field(default_factory=GateConfig)
    log: Callable[[str], None] = _silent


@dataclass
class ConvertResult:
    cache_dir: Path
    manifest: Manifest
    attempted: int = 0  # pages processed in this run
    seconds: float = 0.0  # conversion time of this run, without model loading
    interrupted: bool = False
    fatal: str | None = None  # set when the run stopped on EngineUnavailable

    @property
    def failed_pages(self) -> list[int]:
        return self.manifest.pages_with_status(STATUS_FAILED)

    @property
    def pages_with_failed_requests(self) -> list[int]:
        """Pages whose text is there but on which a figure or table request failed."""
        return self.manifest.pages_with_failed_requests()

    def summary(self) -> dict[str, Any]:
        manifest = self.manifest
        failed = [
            {
                "page": page,
                "engine": manifest.pages[page].engine,
                "error": manifest.pages[page].error,
            }
            for page in self.failed_pages
        ]
        failed_requests = []
        for page in self.pages_with_failed_requests:
            record = manifest.pages[page]
            for part in ("figures", "tables"):
                counts = getattr(record, part) or {}
                if counts.get("failed"):
                    failed_requests.append(
                        {
                            "page": page,
                            "what": part,
                            "failed": counts["failed"],
                            "errors": counts.get("errors", []),
                        }
                    )
        summary = {
            "file": manifest.source["filename"],
            "sha256": manifest.source["sha256"],
            "page_count": manifest.page_count,
            "engine_id": manifest.engine["id"],
            "cache_dir": str(self.cache_dir),
            "complete": manifest.complete,
            "totals": manifest.totals(),
            "this_run": {
                "pages": self.attempted,
                "seconds": round(self.seconds, 3),
                "pages_per_second": round(self.attempted / self.seconds, 3)
                if self.seconds > 0
                else None,
                "interrupted": self.interrupted,
                "fatal": self.fatal,
            },
            "escalated_pages": manifest.pages_with_status(STATUS_ESCALATED),
            "failed_pages": failed,
        }
        for part in ("figures", "tables"):
            totals = manifest.request_totals(part)
            if totals:
                summary[part] = totals
        if failed_requests:
            summary["failed_requests"] = failed_requests
        return summary


def _run_isolating(engine: Engine, pdf_path: Path, pages: Sequence[int]) -> dict[int, PageOutput]:
    """Run a batch; when it raises, bisect so only the bad pages are lost."""
    pages = list(pages)
    started = time.perf_counter()
    try:
        outputs = engine.convert_pages(pdf_path, pages)
    except (KeyboardInterrupt, EngineUnavailable):
        raise
    except Exception as exc:  # noqa: BLE001 - any engine failure is isolated and recorded
        if len(pages) == 1:
            return {
                pages[0]: PageOutput(
                    error=f"{type(exc).__name__}: {exc}"[:500],
                    seconds=time.perf_counter() - started,
                )
            }
        middle = len(pages) // 2
        return {
            **_run_isolating(engine, pdf_path, pages[:middle]),
            **_run_isolating(engine, pdf_path, pages[middle:]),
        }
    return {page: outputs.get(page, PageOutput()) for page in pages}


def _convert_batch(
    *,
    pdf_path: Path,
    pdf: PdfFile,
    batch: Sequence[int],
    primary: Engine,
    vlm: Engine | None,
    cache: PageCache,
    gate: GateConfig,
    guard_broken_engine: bool,
) -> dict[int, PageRecord]:
    outputs = _run_isolating(primary, pdf_path, batch)

    errors = [outputs[page].error for page in batch if outputs[page].error]
    if guard_broken_engine and len(batch) >= BROKEN_ENGINE_MIN_BATCH and len(errors) == len(batch):
        raise EngineUnavailable(
            f"{primary.engine_id} failed on every page of the first batch; first error: {errors[0]}"
        )

    records: dict[int, PageRecord] = {}
    escalate: dict[int, tuple[str, PageOutput]] = {}

    for page in batch:
        output = outputs[page]
        if output.error:
            if vlm is not None:
                escalate[page] = (GATE_ENGINE_ERROR, output)
            else:
                cache.remove_page(page)
                records[page] = PageRecord(
                    status=STATUS_FAILED,
                    engine=primary.engine_id,
                    seconds=output.seconds,
                    gate=GATE_ENGINE_ERROR,
                    error=output.error,
                )
            continue

        asked = {"figures": output.figures, "tables": output.tables}
        reason = assess(output.markdown, gate)
        if reason is None:
            chars = cache.write_page(page, output.markdown)
            records[page] = PageRecord(
                STATUS_OK, primary.engine_id, output.seconds, chars, note=output.note, **asked
            )
            continue

        try:
            has_ink = pdf.has_ink(page, gate)
        except Exception:  # noqa: BLE001 - if the page cannot be rendered, assume it has content
            has_ink = True

        if not has_ink:
            # Nothing visible on the page: little or no text is the right answer.
            if reason == GATE_LOW_TEXT:
                chars = cache.write_page(page, output.markdown)
                records[page] = PageRecord(
                    STATUS_OK, primary.engine_id, output.seconds, chars, note=output.note, **asked
                )
            else:
                cache.remove_page(page)
                records[page] = PageRecord(
                    STATUS_EMPTY, primary.engine_id, output.seconds, note=output.note
                )
            continue

        if vlm is not None:
            escalate[page] = (reason, output)
        elif reason == GATE_LOW_TEXT:
            # Short but readable, and there is no higher tier to ask: keep it, flagged.
            chars = cache.write_page(page, output.markdown)
            records[page] = PageRecord(
                STATUS_OK,
                primary.engine_id,
                output.seconds,
                chars,
                gate=reason,
                note=output.note,
                **asked,
            )
        else:
            cache.remove_page(page)
            what = (
                "the engine returned no text"
                if reason == GATE_NO_TEXT
                else "the engine output is mostly garbled"
            )
            records[page] = PageRecord(
                status=STATUS_FAILED,
                engine=primary.engine_id,
                seconds=output.seconds,
                gate=reason,
                error=f"page has visible content but {what}; no VLM engine configured",
                note=output.note,
            )

    if escalate and vlm is not None:
        vlm_outputs = _run_isolating(vlm, pdf_path, sorted(escalate))
        for page, (reason, first) in escalate.items():
            second = vlm_outputs[page]
            seconds = first.seconds + second.seconds
            keep_first = reason == GATE_LOW_TEXT  # short but clean primary text is worth keeping
            note = f"primary error: {first.error}"[:300] if first.error else first.note

            if second.error:
                chars = cache.write_page(page, first.markdown) if keep_first else 0
                if not keep_first:
                    cache.remove_page(page)
                records[page] = PageRecord(
                    status=STATUS_FAILED,
                    engine=vlm.engine_id,
                    seconds=seconds,
                    chars=chars,
                    gate=reason,
                    error=f"escalation failed: {second.error}",
                    note=note,
                )
            elif visible_chars(second.markdown) == 0:
                # The VLM read the page and found no text.
                if keep_first:
                    chars = cache.write_page(page, first.markdown)
                    records[page] = PageRecord(
                        STATUS_OK,
                        primary.engine_id,
                        seconds,
                        chars,
                        gate=reason,
                        note="vlm_no_text",
                    )
                else:
                    cache.remove_page(page)
                    records[page] = PageRecord(
                        STATUS_EMPTY, vlm.engine_id, seconds, gate=reason, note="vlm_no_text"
                    )
            elif assess(second.markdown, gate) == GATE_GARBLED:
                cache.remove_page(page)
                records[page] = PageRecord(
                    status=STATUS_FAILED,
                    engine=vlm.engine_id,
                    seconds=seconds,
                    gate=reason,
                    error="escalation output is mostly garbled",
                    note=note,
                )
            else:
                chars = cache.write_page(page, second.markdown)
                records[page] = PageRecord(
                    STATUS_ESCALATED, vlm.engine_id, seconds, chars, gate=reason, note=note
                )
    return records


def _engine_settings(primary: Engine, vlm: Engine | None) -> dict[str, Any]:
    settings = dict(getattr(primary, "settings", None) or {})
    if vlm is not None:
        for key, value in (getattr(vlm, "settings", None) or {}).items():
            settings[f"vlm.{key}"] = value
    return settings


def _batches(pages: Sequence[int], size: int) -> list[list[int]]:
    size = max(1, size)
    return [list(pages[start : start + size]) for start in range(0, len(pages), size)]


def convert_pdf(
    pdf_path: Path,
    primary: Engine,
    vlm: Engine | None,
    options: ConvertOptions,
) -> ConvertResult:
    """Fill the page cache for ``pdf_path``. Safe to call again after a kill.

    Raises ``EngineUnavailable`` when an engine cannot start; in that case nothing
    is written. Once pages are being converted, an engine becoming unavailable
    stops the run with everything finished so far saved (``result.fatal``).
    """
    pdf_path = Path(pdf_path).resolve()
    if not pdf_path.is_file():
        raise FileNotFoundError(pdf_path)

    sha256 = sha256_file(pdf_path)
    engine_id = primary.engine_id + (f"+{vlm.engine_id}" if vlm is not None else "")
    cache = PageCache(options.cache_root, sha256, engine_id)
    if options.force:
        cache.clear()

    with PdfFile(pdf_path) as pdf:
        manifest = cache.load()
        if manifest is not None and manifest.page_count != pdf.page_count:
            raise EngineError(
                f"cache at {cache.dir} lists {manifest.page_count} pages but the PDF has "
                f"{pdf.page_count}; delete the cache entry or pass --force"
            )
        if manifest is None:
            manifest = Manifest(
                source={
                    "sha256": sha256,
                    "filename": pdf_path.name,
                    "size_bytes": pdf_path.stat().st_size,
                    "page_count": pdf.page_count,
                },
                engine={
                    "id": engine_id,
                    "primary": primary.engine_id,
                    "vlm": vlm.engine_id if vlm is not None else None,
                    "versions": {},
                },
                gate=options.gate.to_json(),
            )

        # Settings that change what an engine writes under the same engine id.
        # One cache entry must not mix pages converted under different settings,
        # and a finished entry must not pass for the output of other settings.
        settings = _engine_settings(primary, vlm)
        if manifest.pages and manifest.engine.get("settings", {}) != settings:
            raise EngineError(
                f"cache at {cache.dir} was written with engine settings "
                f"{manifest.engine.get('settings', {})}, this run uses {settings}; "
                "use the same options or pass --force"
            )

        pending = manifest.pending_pages(retry_failed=options.retry_failed)
        if options.pages is not None:
            wanted = set(options.pages)
            pending = [page for page in pending if page in wanted]
        result = ConvertResult(cache_dir=cache.dir, manifest=manifest)
        if not pending:
            return result

        primary.preflight()
        if vlm is not None:
            vlm.preflight()
        versions = {"pdf-convert": __version__, **primary.versions()}
        if vlm is not None:
            versions.update({f"vlm.{key}": value for key, value in vlm.versions().items()})
        manifest.engine["versions"] = versions
        manifest.engine["settings"] = settings

        # The run entry is saved before the first batch and updated after each
        # one, so a killed process leaves `finished_at: null` behind as evidence.
        run: dict[str, Any] = {
            "started_at": now_iso(),
            "finished_at": None,
            "first_page": pending[0],
            "pages_requested": len(pending),
            "pages_done": 0,
            "seconds": 0.0,
            "interrupted": False,
        }
        manifest.runs.append(run)
        cache.save(manifest)

        succeeded_before = False
        try:
            for batch in _batches(pending, options.batch_size):
                started = time.perf_counter()
                records = _convert_batch(
                    pdf_path=pdf_path,
                    pdf=pdf,
                    batch=batch,
                    primary=primary,
                    vlm=vlm,
                    cache=cache,
                    gate=options.gate,
                    guard_broken_engine=not succeeded_before,
                )
                elapsed = time.perf_counter() - started
                succeeded_before = True

                manifest.pages.update(records)
                result.attempted += len(records)
                result.seconds += elapsed
                run["pages_done"] = result.attempted
                run["last_page"] = batch[-1]
                run["seconds"] = round(result.seconds, 3)
                cache.save(manifest)

                counts: dict[str, int] = {}
                for record in records.values():
                    counts[record.status] = counts.get(record.status, 0) + 1
                detail = ", ".join(f"{name} {count}" for name, count in sorted(counts.items()))
                options.log(
                    f"pages {batch[0]}-{batch[-1]}: {detail} "
                    f"({len(batch) / elapsed:.2f} pages/s, "
                    f"{len(manifest.pages)}/{manifest.page_count} done)"
                )
        except KeyboardInterrupt:
            result.interrupted = True
            run["interrupted"] = True
        except EngineUnavailable as exc:
            result.fatal = str(exc)
            run["error"] = result.fatal
        finally:
            run["finished_at"] = now_iso()
            cache.save(manifest)
    return result
