"""Ask-mode answer writers (Ollama local, Claude mock/live). Embeddings stay separate."""

from app.integrations.llm.ollama import OllamaClient, OllamaError, get_ollama_client

__all__ = ["OllamaClient", "OllamaError", "get_ollama_client"]
