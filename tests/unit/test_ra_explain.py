"""Phase 5 unit tests: RA Layer 2 explanation service (structured context + policy RAG)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.integrations.claude.client import MockClaudeClient
from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.retrieval.hybrid import HybridRetriever
from app.rag.service import RAGService
from app.rag.store import InMemoryVectorStore
from app.revenue_assurance.explain import (
    RA_DEPARTMENT,
    build_run_context,
    explain_run,
    policy_queries_for,
)

_RA_DOCS = Path("data/company_documents/revenue_assurance/Knowledge")


def _fake_run(*, flags: list[dict] | None, summary: dict[str, int]) -> SimpleNamespace:
    return SimpleNamespace(
        id=42,
        run_date=date(2026, 8, 10),
        status="completed",
        flags_summary=summary,
        flags=flags,
        totals={"reconciliation": {"C10": 100.0}},
        files=[SimpleNamespace(source_key="interpay"), SimpleNamespace(source_key="ghipss")],
    )


def _rag(tmp_path: Path, claude) -> RAGService:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {RA_DEPARTMENT})
    target = root / RA_DEPARTMENT / "Knowledge"
    for src in _RA_DOCS.glob("*.md"):
        (target / src.name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=384)
    indexer = KnowledgeIndexer(store, embedder, chunk_size=300, chunk_overlap=30)
    indexer.index_department(root, RA_DEPARTMENT)
    retriever = HybridRetriever(store, embedder, dense_top_k=6, sparse_top_k=6, rerank_top_k=4)
    return RAGService(
        store=store,
        embedder=embedder,
        retriever=retriever,
        claude=claude,
        documents_root=root,
        indexer=indexer,
        min_relevance_score=0.0,
    )


def test_build_run_context_bounds_sample_and_orders_by_priority() -> None:
    flags = [{"flag": "DUPLICATE", "detail": f"dup {i}", "source": "tcs"} for i in range(8)]
    flags += [{"flag": "CONTROL_TOTAL_MISMATCH", "detail": "ctl", "source": None}]
    run = _fake_run(flags=flags, summary={"DUPLICATE": 8, "CONTROL_TOTAL_MISMATCH": 1})
    context = build_run_context(run, sample_per_type=3)
    assert list(context.sample_flags) == ["CONTROL_TOTAL_MISMATCH", "DUPLICATE"]
    assert len(context.sample_flags["DUPLICATE"]) == 3
    assert context.truncated is True
    payload = json.loads(context.to_prompt_json())
    assert payload["run_id"] == 42
    assert payload["sources_present"] == ["interpay", "ghipss"]
    assert "remarks" not in json.dumps(payload)  # only structured fields, no free annotations
    # Sample rows carry the engine's amount so Claude can cite it (None when not recorded).
    sample = payload["sample_flags"]["DUPLICATE"][0]
    assert set(sample) >= {"detail", "source", "amount"}
    assert sample["amount"] is None


def test_build_run_context_passes_flag_amounts() -> None:
    flags = [{"flag": "DUPLICATE", "detail": "dup", "source": "tcs", "key": "7", "amount": "12.50"}]
    context = build_run_context(_fake_run(flags=flags, summary={"DUPLICATE": 1}), sample_per_type=3)
    assert context.sample_flags["DUPLICATE"][0]["amount"] == "12.50"
    assert '"amount": "12.50"' in context.to_prompt_json()


def test_policy_queries_include_prompt_then_flag_topics() -> None:
    run = _fake_run(flags=[], summary={"MISSING_IN_INTERPAY": 2, "AMOUNT_MISMATCH": 1})
    context = build_run_context(run)
    queries = policy_queries_for(context, "why is money missing?")
    assert queries[0] == "why is money missing?"
    assert any("Interpay" in q for q in queries[1:])
    assert any("amount mismatch" in q for q in queries[1:])
    assert policy_queries_for(build_run_context(_fake_run(flags=[], summary={})), None)


def test_explain_run_grounds_claude_in_policy_and_structured_flags(tmp_path: Path) -> None:
    claude = MagicMock(wraps=MockClaudeClient())
    rag = _rag(tmp_path, claude)
    run = _fake_run(
        flags=[
            {
                "flag": "MISSING_IN_INTERPAY",
                "detail": "TX-1 absent",
                "source": "ghipss",
                "key": "TX-1",
            }
        ],
        summary={"MISSING_IN_INTERPAY": 1},
    )
    result = explain_run(
        rag, run, user_id=1, permissions=["revenue_assurance.read"], role_name="User"
    )
    assert result.grounded is True
    assert result.policy_hits > 0
    assert result.flag_types == ["MISSING_IN_INTERPAY"]
    assert any(s.source.endswith(".md") for s in result.sources)
    claude.generate.assert_called_once()
    _system, user_message = claude.generate.call_args.args[:2]
    assert "Structured reconciliation output" in user_message
    assert '"MISSING_IN_INTERPAY": 1' in user_message
    assert "Retrieved Revenue Assurance policy passages" in user_message
    assert "TX-1 absent" in user_message


def test_explain_run_without_policy_hits_refuses(tmp_path: Path) -> None:
    claude = MagicMock(spec=MockClaudeClient)
    root = tmp_path / "empty"
    ensure_knowledge_tree(root, {RA_DEPARTMENT})
    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=384)
    rag = RAGService(
        store=store,
        embedder=embedder,
        retriever=HybridRetriever(store, embedder, dense_top_k=4, sparse_top_k=4, rerank_top_k=4),
        claude=claude,
        documents_root=root,
        min_relevance_score=0.0,
    )
    run = _fake_run(flags=[], summary={"DUPLICATE": 1})
    result = explain_run(rag, run, user_id=1, permissions=[], role_name=None, prompt="hi")
    assert result.grounded is False
    assert result.stop_reason == "no_context"
    claude.generate.assert_not_called()
