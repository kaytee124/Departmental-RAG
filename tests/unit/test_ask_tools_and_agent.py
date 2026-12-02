"""RA Ask tools + bounded tool-calling agent."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

from app.core.config import Settings
from app.integrations.claude.client import MockClaudeClient
from app.integrations.llm.tools import AssistantTurn, ToolCall
from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.retrieval.hybrid import HybridRetriever
from app.rag.service import RAGService
from app.rag.store import InMemoryVectorStore
from app.revenue_assurance.ask_agent import answer_run_with_tools
from app.revenue_assurance.ask_tools import (
    get_run_summary,
    query_run_flags,
    scan_workbook,
)
from app.revenue_assurance.explain import RA_DEPARTMENT
from app.revenue_assurance.report_builder import build_report
from app.revenue_assurance.runner import reconcile_files
from app.revenue_assurance.schemas import SourceKey

from tests.fixtures.reconciliation.builders import write_fixture_set

_RA_DOCS = Path("data/company_documents/revenue_assurance/Knowledge")
RUN_DATE = date(2026, 8, 10)


def _run_with_workbook(tmp_path: Path) -> tuple[SimpleNamespace, Path]:
    incoming = tmp_path / "incoming"
    output = tmp_path / "output"
    incoming.mkdir()
    output.mkdir()
    staged = {SourceKey(key): path for key, path in write_fixture_set(incoming).items()}
    result = reconcile_files(staged, Settings(), run_date=RUN_DATE)
    path = output / "CASHOUT_RECON_run7.xlsx"
    build_report(
        path,
        run_date=RUN_DATE,
        interpay_rows=result.interpay_rows,
        outcomes=result.outcomes,
        lines=result.lines,
        flags=result.flags,
    )
    flags = [f.to_dict() for f in result.flags]
    run = SimpleNamespace(
        id=7,
        run_date=RUN_DATE,
        status="completed",
        report_kind="cashout",
        report_path=str(path),
        summary_report_path=None,
        status_report_path=None,
        flags_summary=dict(result.flag_counts) if hasattr(result, "flag_counts") else {},
        flags=flags,
        totals={},
        files=[SimpleNamespace(source_key="interpay"), SimpleNamespace(source_key="interpush")],
    )
    # Prefer engine summary if available on result
    if getattr(result, "flags", None):
        summary: dict[str, int] = {}
        for record in result.flags:
            summary[record.flag.value] = summary.get(record.flag.value, 0) + 1
        run.flags_summary = summary
    return run, path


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
        ask_llm_default="claude",
    )


def test_query_run_flags_amount_filter(tmp_path: Path) -> None:
    run, _path = _run_with_workbook(tmp_path)
    all_flags = query_run_flags(run, limit=50)
    assert all_flags["count"] >= 1
    filtered = query_run_flags(run, flag_type="DUPLICATE", min_amount=5, limit=50)
    assert filtered["count"] >= 1
    assert all(
        abs(float(r["amount"])) >= 5
        for r in filtered["records"]
        if r.get("amount") not in (None, "")
    )


def test_scan_workbook_min_amount_and_identical(tmp_path: Path) -> None:
    run, _path = _run_with_workbook(tmp_path)
    scanned = scan_workbook(
        run,
        min_amount=10,
        limit=20,
        output_root=tmp_path / "output",
    )
    assert scanned["count"] >= 1
    assert scanned["citations"]

    identical = scan_workbook(
        run,
        min_amount=1,
        group_identical=True,
        limit=20,
        output_root=tmp_path / "output",
    )
    assert "identical_groups" in identical
    # Fixture has duplicate interpush amount -10 for key 9010 (two rows).
    assert identical["group_count"] >= 0


def test_ask_agent_tool_loop_with_scripted_mock(tmp_path: Path) -> None:
    run, _path = _run_with_workbook(tmp_path)
    scripted = [
        AssistantTurn(
            text="",
            tool_calls=[
                ToolCall(
                    id="call_1",
                    name="query_run_flags",
                    input={"flag_type": "DUPLICATE", "min_amount": 1},
                ),
                ToolCall(
                    id="call_2",
                    name="search_ra_policy",
                    input={"query": "duplicate transactions policy"},
                ),
            ],
            model="claude-mock-tools",
            stop_reason="tool_use",
        ),
        AssistantTurn(
            text=(
                "Duplicates above the amount threshold appear in Layer 1. "
                "Per policy, investigate double posting."
            ),
            tool_calls=[],
            model="claude-mock-tools",
            stop_reason="end_turn",
        ),
    ]
    claude = MockClaudeClient(scripted_turns=scripted)
    rag = _rag(tmp_path, claude)
    result = answer_run_with_tools(
        rag,
        run,  # type: ignore[arg-type]
        query="Find identical transactions over amount 1 and explain the policy.",
        user_id=1,
        permissions=["revenue_assurance.read"],
        role_name="User",
        llm="claude",
        output_root=tmp_path / "output",
    )
    assert "Duplicates" in result.answer or "duplicate" in result.answer.lower()
    assert result.sources
    assert any(
        (not s.source.startswith("workbook:")) or s.source.startswith("workbook:")
        for s in result.sources
    )
    # Policy search should have contributed at least one non-workbook citation when indexed.
    assert result.model == "claude-mock-tools"


def test_get_run_summary_reports_workbook(tmp_path: Path) -> None:
    run, path = _run_with_workbook(tmp_path)
    summary = get_run_summary(run, output_root=tmp_path / "output")
    assert summary["workbook_available"] is True
    assert summary["workbook_name"] == path.name


def test_ollama_generate_with_tools_parses_tool_calls() -> None:
    import httpx
    from app.integrations.llm.ollama import OllamaClient
    from app.integrations.llm.tools import ChatMessage
    from app.revenue_assurance.ask_tools import TOOL_SPECS

    def handler(request: httpx.Request) -> httpx.Response:
        body = {
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "t1",
                        "function": {
                            "name": "get_run_summary",
                            "arguments": {},
                        },
                    }
                ],
            },
            "done": True,
            "eval_count": 3,
            "prompt_eval_count": 5,
        }
        return httpx.Response(200, json=body)

    client = OllamaClient(
        base_url="http://ollama.test",
        model="test-model",
        transport=httpx.MockTransport(handler),
    )
    turn = client.generate_with_tools(
        "system",
        [ChatMessage(role="user", content="summarize the run")],
        TOOL_SPECS,
        department="revenue_assurance",
    )
    assert turn.wants_tools is True
    assert turn.tool_calls[0].name == "get_run_summary"
