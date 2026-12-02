"""Fixtures shared by the tool tests."""

from __future__ import annotations

import pytest

from fakes import FakeOllama


@pytest.fixture
def ollama():
    """A fake Ollama server that has the model ``qwen2.5vl:3b``."""
    server = FakeOllama(models=["qwen2.5vl:3b"])
    yield server
    server.stop()
