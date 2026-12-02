"""Standalone PDF -> per-page Markdown converter for the RAG page cache.

This package must not import from ``app`` and ``app`` must not import from it:
the only contract between the two is the on-disk cache layout in ``cache.py``.
"""

__version__ = "0.1.0"
