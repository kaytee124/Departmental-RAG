"""Test doubles: a scriptable engine and a tiny PDF builder."""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Iterable, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from pdf_convert.engines import EngineUnavailable, PageOutput

TEXT = "text"  # a page with a text layer
BLANK = "blank"  # nothing on the page
SCAN = "scan"  # visible ink but no text layer


def page_text(page: int) -> str:
    return f"# Page {page}\n\nThis is the body text of page {page}, long enough to pass the gate."


def make_pdf(path: Path, kinds: Sequence[str]) -> Path:
    """Write a PDF whose pages are TEXT, BLANK or SCAN (ink without a text layer)."""
    import pymupdf

    doc = pymupdf.open()
    for number, kind in enumerate(kinds, start=1):
        page = doc.new_page(width=595, height=842)
        if kind == TEXT:
            page.insert_text((72, 100), f"Page {number} body text for the fixture file.")
        elif kind == SCAN:
            # Filled bars look like lines of text to the ink check, but carry no text layer.
            for row in range(12):
                top = 100 + row * 40
                page.draw_rect(
                    pymupdf.Rect(72, top, 520, top + 14), color=(0, 0, 0), fill=(0, 0, 0)
                )
    doc.save(str(path))
    doc.close()
    return path


class FakeEngine:
    """An engine whose behaviour is scripted per page."""

    def __init__(
        self,
        engine_id: str = "fake",
        *,
        outputs: dict[int, str] | None = None,
        raise_on: Iterable[int] = (),
        error_on: Iterable[int] = (),
        interrupt_on: int | None = None,
        unavailable: str | None = None,
        unavailable_on: int | None = None,
        delay: float = 0.0,
        notes: dict[int, str] | None = None,
        figures: dict[int, dict] | None = None,
    ) -> None:
        self.engine_id = engine_id
        self.outputs = outputs or {}
        self.notes = notes or {}
        self.figures = figures or {}  # per page: what a vision model was asked about it
        self.raise_on = set(raise_on)
        self.error_on = set(error_on)
        self.interrupt_on = interrupt_on
        self.unavailable = unavailable
        self.unavailable_on = unavailable_on
        self.delay = delay
        self.calls: list[list[int]] = []
        self.preflights = 0
        self.closed = False

    @property
    def pages_seen(self) -> list[int]:
        return [page for call in self.calls for page in call]

    def preflight(self) -> None:
        self.preflights += 1
        if self.unavailable:
            raise EngineUnavailable(self.unavailable)

    def versions(self) -> dict[str, str]:
        return {"fake-engine": "1.0"}

    def convert_pages(self, pdf_path: Path, pages: Sequence[int]) -> dict[int, PageOutput]:
        self.calls.append(list(pages))
        if self.delay:
            time.sleep(self.delay)
        if self.interrupt_on is not None and self.interrupt_on in pages:
            raise KeyboardInterrupt
        if self.unavailable_on is not None and self.unavailable_on in pages:
            raise EngineUnavailable("server went away")
        bad = [page for page in pages if page in self.raise_on]
        if bad:
            raise RuntimeError(f"boom on page {bad[0]}")
        result: dict[int, PageOutput] = {}
        for page in pages:
            if page in self.error_on:
                result[page] = PageOutput(error=f"model error on page {page}", seconds=0.01)
            else:
                result[page] = PageOutput(
                    markdown=self.outputs.get(page, page_text(page)),
                    seconds=0.01,
                    note=self.notes.get(page),
                    figures=self.figures.get(page),
                )
        return result

    def close(self) -> None:
        self.closed = True


class FakeOllama:
    """A scriptable stand-in for the Ollama HTTP API.

    A request with ``"stream": true`` gets its reply the way Ollama writes one: a line
    of JSON per word, ``piece_delay`` seconds apart, and a closing line. ``cut_off``
    counts the replies whose reader hung up before the closing line.
    """

    def __init__(self, models: list[str], replies: list[tuple[int, dict]] | None = None) -> None:
        self.models = models
        self.replies = list(replies or [])
        self.delay = 0.0
        self.piece_delay = 0.0
        self.requests: list[dict] = []
        self.in_flight = 0
        self.max_in_flight = 0
        self.cut_off = 0
        self.pieces_sent = 0
        self._lock = threading.Lock()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                return None

            def _send(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _stream(self, reply: dict) -> None:
                content = str((reply.get("message") or {}).get("content") or "")
                lines = [
                    {"message": {"content": piece}, "done": False}
                    for piece in re.findall(r"\S+\s*|\s+", content)
                ]
                lines.append(
                    {
                        "message": {"content": ""},
                        "done": True,
                        "done_reason": reply.get("done_reason", "stop"),
                    }
                )
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()  # no length: the reply ends when the connection closes
                try:
                    for line in lines:
                        self.wfile.write(json.dumps(line).encode("utf-8") + b"\n")
                        self.wfile.flush()
                        with owner._lock:
                            owner.pieces_sent += 1
                        time.sleep(owner.piece_delay)
                except ConnectionError:
                    with owner._lock:
                        owner.cut_off += 1

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/api/tags":
                    models = [{"name": name, "digest": "abcdef0123456789"} for name in owner.models]
                    self._send(200, {"models": models})
                elif self.path == "/api/version":
                    self._send(200, {"version": "0.0.test"})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length))
                with owner._lock:
                    owner.requests.append(body)
                    owner.in_flight += 1
                    owner.max_in_flight = max(owner.max_in_flight, owner.in_flight)
                    status, reply = (
                        owner.replies.pop(0)
                        if owner.replies
                        else (200, {"message": {"content": "# Transcribed\n\nPage text."}})
                    )
                time.sleep(owner.delay)
                with owner._lock:
                    owner.in_flight -= 1
                if status == 200 and body.get("stream"):
                    self._stream(reply)
                else:
                    self._send(status, reply)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
