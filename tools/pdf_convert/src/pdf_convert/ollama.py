"""A small client for a local Ollama server, shared by everything that asks a model.

Every failure is raised, never turned into an empty answer: ``EngineUnavailable``
when the server cannot be reached or the model is not pulled (the run should
stop), ``EngineError`` for one request that went wrong (HTTP error, timeout, an
empty reply, an answer cut off at the token limit).
"""

from __future__ import annotations

import base64
import http.client
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from pdf_convert.engines.base import EngineError, EngineUnavailable

DEFAULT_ENDPOINT = "http://127.0.0.1:11434"


class OllamaClient:
    def __init__(self, endpoint: str = DEFAULT_ENDPOINT) -> None:
        self.endpoint = endpoint.rstrip("/")

    @contextmanager
    def _open(self, path: str, payload: dict[str, Any] | None, timeout: float) -> Iterator[Any]:
        """The open HTTP response for ``path``, with every failure turned into our errors."""
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            f"{self.endpoint}{path}",
            data=data,
            headers={"Content-Type": "application/json"} if data is not None else {},
            method="POST" if data is not None else "GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
                yield response
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace").strip()[:300]
            raise EngineError(f"Ollama returned HTTP {exc.code} for {path}: {body}") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise EngineError(f"Ollama timed out after {timeout:.0f}s on {path}") from exc
            raise EngineUnavailable(
                f"cannot reach Ollama at {self.endpoint}: {exc.reason}"
            ) from exc
        except TimeoutError as exc:
            raise EngineError(f"Ollama timed out after {timeout:.0f}s on {path}") from exc
        except json.JSONDecodeError as exc:
            raise EngineError(f"Ollama sent invalid JSON for {path}: {exc}") from exc
        except (http.client.HTTPException, ConnectionError) as exc:
            # The server was reached and then the answer broke off.
            raise EngineError(
                f"the connection to Ollama broke off on {path}: {type(exc).__name__}: {exc}"
            ) from exc

    def request(self, path: str, payload: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
        with self._open(path, payload, timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def _read_while_written(
        self, payload: dict[str, Any], timeout: float, stop_when: Callable[[str], bool]
    ) -> tuple[str, str | None]:
        """A chat answer read piece by piece: ``(text, why it ended)``.

        Reading stops as soon as ``stop_when(text so far)`` is true. Closing the
        connection makes the server stop writing, so the rest of the answer costs
        nothing. ``timeout`` then bounds each wait for a piece and the answer as a
        whole.
        """
        started = time.monotonic()
        text = ""
        with self._open("/api/chat", {**payload, "stream": True}, timeout) as response:
            for raw in response:
                if not raw.strip():
                    continue
                piece = json.loads(raw.decode("utf-8"))
                if piece.get("error"):
                    raise EngineError(f"Ollama reported: {str(piece['error'])[:300]}")
                text += str((piece.get("message") or {}).get("content") or "")
                if piece.get("done"):
                    return text, piece.get("done_reason")
                if stop_when(text):
                    return text, "stopped"
                if time.monotonic() - started > timeout:
                    raise EngineError(f"Ollama timed out after {timeout:.0f}s on /api/chat")
        raise EngineError("Ollama's answer broke off before its last line")

    def check_model(self, model: str) -> tuple[str, str]:
        """Make sure the server is up and ``model`` is pulled.

        Returns the first twelve characters of the model's digest and the server
        version (empty when the server does not tell).
        """
        tags = self.request("/api/tags", None, timeout=10.0)
        names = {str(m.get("name", "")): str(m.get("digest", "")) for m in tags.get("models", [])}
        wanted = model if ":" in model else f"{model}:latest"
        if wanted not in names:
            available = ", ".join(sorted(names)) or "none"
            raise EngineUnavailable(
                f"Ollama model {model!r} is not pulled (run: ollama pull {model}). "
                f"Models on this server: {available}"
            )
        try:
            version = str(self.request("/api/version", None, timeout=10.0).get("version", ""))
        except EngineError:
            version = ""
        return names[wanted][:12], version

    def ask_about_image(
        self,
        model: str,
        prompt: str,
        png: bytes,
        *,
        timeout: float,
        num_ctx: int,
        num_predict: int,
        keep_alive: str = "30m",
        stop_when: Callable[[str], bool] | None = None,
    ) -> str:
        """One question about one picture; returns the model's answer as written.

        With ``stop_when`` the answer is read while it is written and cut off as
        soon as ``stop_when(answer so far)`` is true: for a caller that knows from
        the first line that it has no use for the rest.

        Raises ``EngineError`` when the answer is empty or was cut off at
        ``num_predict`` tokens, which is usually a model repeating itself.
        """
        payload = {
            "model": model,
            "stream": False,
            "keep_alive": keep_alive,
            "messages": [
                {
                    "role": "user",
                    "content": prompt,
                    "images": [base64.b64encode(png).decode("ascii")],
                }
            ],
            "options": {"temperature": 0, "num_ctx": num_ctx, "num_predict": num_predict},
        }
        if stop_when is None:
            data = self.request("/api/chat", payload, timeout=timeout)
            content = str((data.get("message") or {}).get("content") or "")
            ended = data.get("done_reason")
        else:
            content, ended = self._read_while_written(payload, timeout, stop_when)
        if ended == "length":
            raise EngineError(
                f"output hit the {num_predict}-token limit (usually a repetition loop)"
            )
        if not content.strip():
            raise EngineError("model returned an empty response")
        return content
