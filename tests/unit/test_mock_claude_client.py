"""Unit tests for MockClaudeClient."""

import sys

from app.integrations.claude.client import MockClaudeClient


def test_mock_returns_deterministic_anthropic_shape() -> None:
    client = MockClaudeClient()
    response = client.generate(
        "system",
        "What is Q1 revenue?",
        department="finance",
    )
    assert response.id == MockClaudeClient.MOCK_ID
    assert response.model == MockClaudeClient.MOCK_MODEL
    assert response.stop_reason == "end_turn"
    assert response.role == "assistant"
    assert response.type == "message"
    assert response.usage.input_tokens == MockClaudeClient.MOCK_INPUT_TOKENS
    assert response.usage.output_tokens == MockClaudeClient.MOCK_OUTPUT_TOKENS
    assert response.text() == (
        "Phase 1 mock response from finance agent for query: What is Q1 revenue?."
    )


def test_mock_echoes_department_and_query() -> None:
    client = MockClaudeClient()
    response = client.generate("sys", "hello", department="hr")
    assert "hr" in response.text()
    assert "hello" in response.text()


def test_mock_module_does_not_import_http_clients() -> None:
    """Ensure the mock path never pulls in network HTTP libraries."""
    blocked = {"httpx", "aiohttp", "requests", "urllib3", "anthropic"}
    # Reload check: client module source must not reference these as imports
    import app.integrations.claude.client as client_mod

    with open(client_mod.__file__, encoding="utf-8") as handle:
        source = handle.read()
    for name in blocked:
        assert f"import {name}" not in source
        assert f"from {name}" not in source

    # Runtime: none of these should be required by MockClaudeClient.generate
    for name in blocked:
        sys.modules.pop(name, None)
    client = MockClaudeClient()
    client.generate("s", "q", department="finance")
