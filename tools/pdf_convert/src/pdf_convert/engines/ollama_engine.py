"""Ollama engine: a vision-language model transcribes a rendered page.

Used either as the escalation tier behind Marker (``--vlm ollama:<model>``) or
as a primary engine for comparison (``--engine ollama:<model>``).

Every failure is raised and ends up in the manifest: a missing model or an
unreachable server aborts the run before any page is touched, an HTTP error or a
timeout on one page marks that page ``failed`` with the reason. Nothing is turned
into an empty string.

Licence depends on the model, not on Ollama (MIT). Upstream, Qwen2.5-VL-7B is
Apache-2.0, while Qwen2.5-VL-3B is under the Qwen Research Licence (research and
evaluation only), whatever licence text the Ollama tag shows. Check the model
card before production use.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path

from pdf_convert.cache import engine_slug
from pdf_convert.engines.base import EngineError, EngineUnavailable, PageOutput
from pdf_convert.ollama import DEFAULT_ENDPOINT, OllamaClient
from pdf_convert.pdfio import PdfFile

NO_TEXT_SENTINEL = "[NO TEXT]"

PROMPT = (
    "Transcribe this document page to Markdown.\n"
    "- Output only the text that is on the page, in reading order. "
    "On a multi-column page read the left column first.\n"
    "- Use # headings for headings and Markdown pipe tables for tables.\n"
    "- Do not describe the page, do not add comments, do not wrap the answer in a code fence.\n"
    f"- If the page has no text at all, answer with exactly: {NO_TEXT_SENTINEL}"
)


def strip_code_fence(text: str) -> str:
    """Remove a single ```markdown ... ``` wrapper if the model added one anyway."""
    stripped = text.strip()
    if stripped.startswith("```") and stripped.endswith("```") and stripped.count("```") == 2:
        body = stripped[3:-3]
        first_line, _, rest = body.partition("\n")
        return rest.strip() if first_line.strip().isalpha() or not first_line.strip() else body
    return stripped


class OllamaEngine:
    def __init__(
        self,
        model: str,
        endpoint: str = DEFAULT_ENDPOINT,
        *,
        dpi: int = 150,
        concurrency: int = 2,
        timeout: float = 300.0,
        num_ctx: int = 8192,
        num_predict: int = 4096,
        keep_alive: str = "30m",
    ) -> None:
        self.model = model
        self.client = OllamaClient(endpoint)
        self.endpoint = self.client.endpoint
        self.engine_id = f"ollama-{engine_slug(model)}"
        self.dpi = dpi
        self.concurrency = max(1, concurrency)
        self.timeout = timeout
        self.num_ctx = num_ctx
        self.num_predict = num_predict
        self.keep_alive = keep_alive
        # Recorded in the manifest: these change what the same engine id writes.
        self.settings = {"dpi": dpi, "num_ctx": num_ctx, "num_predict": num_predict}
        self._pool: ThreadPoolExecutor | None = None
        self._server_version = ""
        self._model_digest = ""

    def preflight(self) -> None:
        """Check the server is up and the model is pulled, before converting anything."""
        self._model_digest, self._server_version = self.client.check_model(self.model)

    def versions(self) -> dict[str, str]:
        versions = {"model": self.model, "render_dpi": str(self.dpi)}
        if self._server_version:
            versions["ollama"] = self._server_version
        if self._model_digest:
            versions["model_digest"] = self._model_digest
        return versions

    # ---- transcription --------------------------------------------------------

    def _transcribe(self, png: bytes) -> PageOutput:
        started = time.perf_counter()
        content = self.client.ask_about_image(
            self.model,
            PROMPT,
            png,
            timeout=self.timeout,
            num_ctx=self.num_ctx,
            num_predict=self.num_predict,
            keep_alive=self.keep_alive,
        )
        seconds = time.perf_counter() - started
        text = strip_code_fence(content)
        if not text:
            raise EngineError("model returned an empty response")
        if text.strip() == NO_TEXT_SENTINEL:
            return PageOutput(markdown="", seconds=seconds, note="vlm_no_text")
        return PageOutput(markdown=text.replace(NO_TEXT_SENTINEL, "").strip(), seconds=seconds)

    def convert_pages(self, pdf_path: Path, pages: Sequence[int]) -> dict[int, PageOutput]:
        if self._pool is None:
            self._pool = ThreadPoolExecutor(
                max_workers=self.concurrency, thread_name_prefix="ollama"
            )
        results: dict[int, PageOutput] = {}
        in_flight: dict[Future[PageOutput], int] = {}

        def collect() -> None:
            done, _ = wait(in_flight, return_when=FIRST_COMPLETED)
            for future in done:
                page = in_flight.pop(future)
                try:
                    results[page] = future.result()
                except EngineUnavailable:
                    for other in in_flight:
                        other.cancel()
                    raise
                except EngineError as exc:
                    results[page] = PageOutput(error=str(exc))

        # PDFium is not thread-safe, so pages are rendered here and only the
        # HTTP calls run on the pool. At most `concurrency` requests are in flight.
        with PdfFile(pdf_path) as pdf:
            for page in pages:
                try:
                    png = pdf.render_png(page, dpi=self.dpi)
                except Exception as exc:  # noqa: BLE001 - a page that cannot render is a failed page
                    results[page] = PageOutput(error=f"render failed: {type(exc).__name__}: {exc}")
                    continue
                while len(in_flight) >= self.concurrency:
                    collect()
                in_flight[self._pool.submit(self._transcribe, png)] = page
            while in_flight:
                collect()
        return results

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None
