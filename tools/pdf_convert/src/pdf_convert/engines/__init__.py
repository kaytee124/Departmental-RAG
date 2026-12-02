"""Conversion engines. Each turns a set of PDF pages into per-page Markdown."""

from __future__ import annotations

from pdf_convert.engines.base import (
    Engine,
    EngineError,
    EngineUnavailable,
    PageOutput,
    build_engine,
    parse_engine_spec,
)

__all__ = [
    "Engine",
    "EngineError",
    "EngineUnavailable",
    "PageOutput",
    "build_engine",
    "parse_engine_spec",
]
