"""Targeted Ask workbook grounding: parse query, extract cited Sheet1/source rows."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.core.config import Settings
from app.integrations.claude.client import MockClaudeClient
from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.retrieval.hybrid import HybridRetriever
from app.rag.service import RAGService
from app.rag.store import InMemoryVectorStore
from app.revenue_assurance.explain import RA_DEPARTMENT, build_run_context, explain_run
from app.revenue_assurance.report_builder import build_report
from app.revenue_assurance.runner import reconcile_files
from app.revenue_assurance.schemas import SourceKey
from app.revenue_assurance.workbook_grounding import (
    extract_flag_evidence,
    parse_evidence_query,
    resolve_run_workbook,
)

from tests.fixtures.reconciliation.builders import write_fixture_set

_RA_DOCS = Path("data/company_documents/revenue_assurance/Knowledge")
RUN_DATE = date(2026, 8, 10)


def _run(**paths: object) -> SimpleNamespace:
    return SimpleNamespace(
        id=7,
        run_date=RUN_DATE,
        status="completed",
        report_kind=paths.pop("report_kind", "cashout"),  # type: ignore[arg-type]
        report_path=paths.get("report_path"),
        summary_report_path=paths.get("summary_report_path"),
        status_report_path=paths.get("status_report_path"),
        flags_summary=paths.get("flags_summary") or {"DUPLICATE": 1},
        flags=paths.get("flags")
        or [
            {
                "flag": "DUPLICATE",
                "detail": "Key 9010 appears 2 times",
                "source": "interpush",
                "key": "9010",
                "row_number": 5,
                "amount": "-10.00",
            }
        ],
        totals={"reconciliation": {}},
        files=[],
    )


def _build_cashout_workbook(tmp_path: Path) -> tuple[Path, list[dict]]:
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
    flags = [
        {
            "flag": f.flag.value,
            "detail": f.detail,
            "source": f.source,
            "key": f.key,
            "row_number": f.row_number,
            "amount": f.amount,
        }
        for f in result.flags
    ]
    return path, flags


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


def test_parse_evidence_query_airtel_row() -> None:
    parsed = parse_evidence_query("why was airtel tigo row 45 flagged?")
    assert parsed.source == "ar_airteltigo"
    assert parsed.row_number == 45


def test_parse_evidence_query_interpush_key() -> None:
    parsed = parse_evidence_query("explain interpush key 9010 duplicate")
    assert parsed.source == "interpush"
    assert parsed.key == "9010"


def test_parse_evidence_query_customer_party_name() -> None:
    parsed = parse_evidence_query(
        'for this customer, "Alpha Merchant", check their transactions against RA policy'
    )
    assert parsed.party_name == "Alpha Merchant"
    assert parsed.key is None


def test_resolve_run_workbook_rejects_path_outside_output(tmp_path: Path) -> None:
    root = tmp_path / "output"
    root.mkdir()
    outside = tmp_path / "escape.xlsx"
    outside.write_bytes(b"PK")
    run = _run(report_kind="cashout", report_path=str(outside))
    assert resolve_run_workbook(run, output_root=root) is None


def test_extract_flag_evidence_finds_sheet1_and_interpush(tmp_path: Path) -> None:
    workbook, flags = _build_cashout_workbook(tmp_path)
    run = _run(
        report_path=str(workbook),
        flags=flags,
        flags_summary={"DUPLICATE": 1},
    )
    evidence = extract_flag_evidence(
        run,
        query="why was interpush key 9010 flagged?",
        output_root=tmp_path / "output",
    )
    assert evidence.implemented is True
    assert evidence.workbook_path == workbook.resolve()
    assert evidence.citations
    assert any(c.startswith("Sheet1!") for c in evidence.citations) or any(
        c.lower().startswith("interpush!") for c in evidence.citations
    )
    assert any("9010" in json.dumps(row.get("cells") or {}) for row in evidence.rows)


def test_extract_flag_evidence_by_merchant_party_name(tmp_path: Path) -> None:
    workbook, flags = _build_cashout_workbook(tmp_path)
    run = _run(report_path=str(workbook), flags=flags)
    evidence = extract_flag_evidence(
        run,
        query='for this customer, "Alpha Merchant", any suspicion vs policy?',
        output_root=tmp_path / "output",
    )
    assert evidence.implemented is True
    assert evidence.rows
    blob = json.dumps(evidence.rows, ensure_ascii=True)
    assert "Alpha Merchant" in blob
    assert any(c.startswith("Sheet1!") or c.startswith("Interpay!") for c in evidence.citations)


def test_extract_flag_evidence_empty_when_workbook_missing(tmp_path: Path) -> None:
    run = _run(report_path=None)
    evidence = extract_flag_evidence(run, query="interpush 9010", output_root=tmp_path)
    assert evidence.implemented is True
    assert evidence.rows == []
    assert evidence.citations == []


def test_explain_run_injects_workbook_evidence_into_prompt(tmp_path: Path) -> None:
    workbook, flags = _build_cashout_workbook(tmp_path)
    claude = MagicMock(wraps=MockClaudeClient())
    rag = _rag(tmp_path, claude)
    run = _run(
        report_path=str(workbook),
        flags=flags,
        flags_summary={"DUPLICATE": sum(1 for f in flags if f["flag"] == "DUPLICATE")},
    )
    # Attach files attribute expected by build_run_context
    run.files = []
    result = explain_run(
        rag,
        run,  # type: ignore[arg-type]
        user_id=1,
        permissions=["revenue_assurance.read"],
        role_name="User",
        prompt="why was interpush key 9010 flagged as duplicate?",
        output_root=tmp_path / "output",
    )
    assert result.grounded is True
    claude.generate.assert_called_once()
    _system, user_message = claude.generate.call_args.args[:2]
    assert "Workbook evidence" in user_message
    assert "Sheet1!" in user_message or "Interpush!" in user_message
    assert "PK" not in user_message
    assert any(s.source.startswith("workbook:") for s in result.sources)


def test_explain_run_customer_party_name_in_prompt(tmp_path: Path) -> None:
    workbook, flags = _build_cashout_workbook(tmp_path)
    claude = MagicMock(wraps=MockClaudeClient())
    rag = _rag(tmp_path, claude)
    run = _run(report_path=str(workbook), flags=flags, flags_summary={"DUPLICATE": 1})
    run.files = []
    result = explain_run(
        rag,
        run,  # type: ignore[arg-type]
        user_id=1,
        permissions=["revenue_assurance.read"],
        role_name="User",
        prompt=(
            'for this customer, "Alpha Merchant", they did a few transactions — '
            "check the file for suspicion vs RA policy"
        ),
        output_root=tmp_path / "output",
    )
    assert result.grounded is True
    _system, user_message = claude.generate.call_args.args[:2]
    assert "Workbook evidence" in user_message
    assert "Alpha Merchant" in user_message
    assert "customer or merchant name" in _system or "merchant name" in _system.lower()


def test_run_context_prompt_json_still_has_no_xlsx_bytes() -> None:
    run = _run(report_path=r"C:\secret\ledger.xlsx")
    payload = json.loads(build_run_context(run).to_prompt_json())  # type: ignore[arg-type]
    blob = json.dumps(payload)
    assert "ledger.xlsx" not in blob
    assert "sample_flags" in payload
