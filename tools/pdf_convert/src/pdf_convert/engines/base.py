"""Engine interface and the factory that maps a CLI spec to an engine."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


class EngineError(RuntimeError):
    """An engine could not convert a page or a batch."""


class EngineUnavailable(EngineError):
    """The engine cannot run at all (missing model, server down). Aborts the run."""


@dataclass(frozen=True)
class PageOutput:
    """Result for one page. ``error`` set means the engine produced nothing usable."""

    markdown: str = ""
    error: str | None = None
    seconds: float = 0.0
    note: str | None = None
    # Counts of what a vision model was asked about the page (see ``cache.PageRecord``).
    figures: dict[str, Any] | None = None
    tables: dict[str, Any] | None = None


@runtime_checkable
class Engine(Protocol):
    engine_id: str

    def preflight(self) -> None:
        """Fail fast with ``EngineUnavailable`` before any page is converted."""

    def versions(self) -> dict[str, str]:
        """Package and model versions recorded in the manifest."""

    def convert_pages(self, pdf_path: Path, pages: Sequence[int]) -> dict[int, PageOutput]:
        """Convert 1-based ``pages``. May raise; the caller isolates bad pages."""

    def close(self) -> None:
        """Release models and connections."""


def package_versions(*names: str) -> dict[str, str]:
    versions: dict[str, str] = {}
    for name in names:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    return versions


def parse_engine_spec(spec: str) -> tuple[str, str | None]:
    """Split ``name[:argument]``: ``"ollama:qwen2.5vl:3b"`` -> ``("ollama", "qwen2.5vl:3b")``."""
    name, _, argument = spec.strip().partition(":")
    return name.lower(), (argument or None)


def _ollama_model(spec: str | None, what: str) -> str | None:
    """The model of an ``ollama:<model>`` spec; ``None`` when no spec was given."""
    if not spec:
        return None
    name, argument = parse_engine_spec(spec)
    if name != "ollama" or not argument:
        raise EngineUnavailable(
            f"{what} needs ollama:<model>, e.g. ollama:qwen2.5vl:7b; got {spec!r}"
        )
    return argument


def build_engine(spec: str, **options: Any) -> Engine:
    """Create an engine from ``marker``, ``pymupdf`` or ``ollama:<model>``.

    Options: ``mode``, ``pdftext_workers`` and ``positional_margins`` (marker);
    ``figures`` and ``tables`` (marker: ``ollama:<model>`` that describes figures
    or checks tables), ``figure_dpi``, ``tables_when`` (``split`` or ``always``);
    ``ollama_url``, ``vlm_dpi``, ``vlm_concurrency``, ``vlm_timeout`` (ollama).
    Engine packages are imported lazily so one engine never needs another
    engine's dependencies.
    """
    name, argument = parse_engine_spec(spec)
    endpoint = options.get("ollama_url") or "http://127.0.0.1:11434"
    figure_model = _ollama_model(options.get("figures"), "--figures")
    table_model = _ollama_model(options.get("tables"), "--tables")
    if (figure_model or table_model) and name != "marker":
        raise EngineUnavailable("--figures and --tables work with the marker engine only")
    if name == "marker":
        from pdf_convert.engines.marker_engine import MarkerEngine

        figures = None
        if figure_model:
            from pdf_convert.figure_pass import FigureReader

            figures = FigureReader(
                figure_model,
                endpoint,
                dpi=int(options.get("figure_dpi") or 170),
                timeout=float(options.get("vlm_timeout") or 300.0),
            )
        return MarkerEngine(
            mode=argument or options.get("mode") or "fast",
            pdftext_workers=options.get("pdftext_workers"),
            positional_margins=bool(options.get("positional_margins")),
            figures=figures,
            table_model=table_model,
            tables_when=options.get("tables_when") or "split",
            ollama_url=endpoint,
            vlm_timeout=float(options.get("vlm_timeout") or 300.0),
        )
    if name == "pymupdf":
        from pdf_convert.engines.pymupdf_engine import PyMuPDFEngine

        return PyMuPDFEngine()
    if name == "ollama":
        from pdf_convert.engines.ollama_engine import OllamaEngine

        if not argument:
            raise EngineUnavailable("the ollama engine needs a model, e.g. ollama:qwen2.5vl:3b")
        return OllamaEngine(
            model=argument,
            endpoint=options.get("ollama_url") or "http://127.0.0.1:11434",
            dpi=int(options.get("vlm_dpi") or 150),
            concurrency=int(options.get("vlm_concurrency") or 2),
            timeout=float(options.get("vlm_timeout") or 300.0),
        )
    raise EngineUnavailable(f"unknown engine {spec!r}; expected marker, pymupdf or ollama:<model>")
