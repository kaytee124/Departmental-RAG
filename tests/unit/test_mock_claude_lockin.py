"""Phase 1 lock-in: MockClaudeClient payload shape must stay stable."""

from app.integrations.claude.client import MockClaudeClient


def test_mock_claude_lockin_shape() -> None:
    client = MockClaudeClient()
    response = client.generate("sys", "lockin query", department="finance")
    assert response.id == "msg_mock_phase1"
    assert response.model == "claude-mock-phase1"
    assert response.stop_reason == "end_turn"
    assert response.role == "assistant"
    assert response.type == "message"
    assert response.usage.input_tokens == 42
    assert response.usage.output_tokens == 24
    assert response.text() == ("Phase 1 mock response from finance agent for query: lockin query.")
