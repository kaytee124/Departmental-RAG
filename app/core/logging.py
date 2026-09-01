"""Structured JSON logging setup and request-id middleware helpers."""

from __future__ import annotations

import json
import logging
import sys
import time
import uuid
from collections.abc import Callable
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response


class JsonFormatter(logging.Formatter):
    """Emit one JSON object per log line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in (
            "request_id",
            "department",
            "latency_ms",
            "claude_mocked",
            "path",
            "method",
            "status_code",
            "user_id",
            "user_department",
            "user_role",
            "permission_key",
            "permission_checked",
            "role_id",
            "granted",
            "reason",
            "email",
            "admin_user_id",
            "created_user_id",
            "updated_user_id",
            "role_name",
            "permission_keys",
            "expected_department",
            "is_active",
            "run_id",
            "run_date",
            "trigger",
            "flag",
            "count",
            "source",
            "sources",
            "report_path",
        ):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    root.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level.upper())


class RequestIdLoggingMiddleware(BaseHTTPMiddleware):
    """Assign a request id and emit a structured access log per request."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        request.state.request_id = request_id
        start = time.perf_counter()
        response = await call_next(request)
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers["X-Request-Id"] = request_id

        logger = logging.getLogger("app.access")
        logger.info(
            "request completed",
            extra={
                "request_id": request_id,
                "path": request.url.path,
                "method": request.method,
                "status_code": response.status_code,
                "latency_ms": latency_ms,
                "claude_mocked": getattr(request.state, "claude_mocked", None),
                "department": getattr(request.state, "department", None),
                "user_id": getattr(request.state, "user_id", None),
                "user_department": getattr(request.state, "user_department", None),
                "user_role": getattr(request.state, "user_role", None),
                "permission_checked": getattr(request.state, "permission_checked", None),
            },
        )
        return response
