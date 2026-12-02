"""Page and section travel from the index to the Ask context and the citations."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from app.integrations.claude.client import MockClaudeClient
from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.retrieval.hybrid import HybridRetriever
from app.rag.schemas import SourceRef
from app.rag.service import FIGURE_NOTE, RAGService, format_source_label
from app.rag.store import InMemoryVectorStore
from app.schemas.agent import AgentQueryResponse, Citation

from tests.fixtures.rag_page_cache import write_cache_entry, write_fake_pdf


def build_rag(root: Path, **indexer_options) -> tuple[RAGService, MagicMock]:
    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=384)
    indexer = KnowledgeIndexer(store, embedder, chunk_size=400, chunk_overlap=40, **indexer_options)
    claude = MagicMock(spec=MockClaudeClient)
    claude.generate.side_effect = MockClaudeClient().generate
    rag = RAGService(
        store=store,
        embedder=embedder,
        retriever=HybridRetriever(store, embedder, dense_top_k=5, sparse_top_k=5, rerank_top_k=3),
        claude=claude,
        documents_root=root,
        indexer=indexer,
        min_relevance_score=0.05,
    )
    return rag, claude


def test_source_label() -> None:
    assert format_source_label("leave.md", None, None) == "leave.md"
    assert format_source_label("a.pdf", 12, None) == "a.pdf, p. 12"
    assert format_source_label("a.md", None, "Leave") == 'a.md, section "Leave"'
    assert format_source_label("a.pdf", 3, "4. Tax > 4.2 VAT") == (
        'a.pdf, p. 3, section "4. Tax > 4.2 VAT"'
    )


def test_citation_json_is_unchanged_without_page_or_section() -> None:
    plain = Citation(source="leave.md", snippet="20 days")
    assert plain.model_dump() == {"source": "leave.md", "snippet": "20 days"}
    assert plain.model_dump(mode="json") == {"source": "leave.md", "snippet": "20 days"}

    paged = Citation(source="a.pdf", snippet="s", page=7, section="2. Scope")
    assert paged.model_dump(mode="json") == {
        "source": "a.pdf",
        "snippet": "s",
        "page": 7,
        "section": "2. Scope",
    }

    response = AgentQueryResponse(
        department="hr", query="q", response="r", citations=[plain, paged], model="m"
    )
    dumped = response.model_dump(mode="json")["citations"]
    assert dumped[0] == {"source": "leave.md", "snippet": "20 days"}
    assert dumped[1]["page"] == 7
    # Optional fields stay documented in the OpenAPI schema.
    assert {"page", "section"} <= set(Citation.model_json_schema()["properties"])


def test_source_ref_defaults_keep_old_call_sites_working() -> None:
    ref = SourceRef(source="leave.md", snippet="20 days")
    assert (ref.page, ref.section) == (None, None)


def test_plain_markdown_context_is_unchanged(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    (root / "hr" / "Knowledge" / "leave.md").write_text(
        "Employees receive 20 days of annual leave per year.", encoding="utf-8"
    )
    rag, claude = build_rag(root)
    rag.index_department("hr")

    answer = rag.answer(
        user_id=1, department_id="hr", query="annual leave days", permissions=["hr.read"]
    )

    assert [(s.source, s.page, s.section) for s in answer.sources] == [("leave.md", None, None)]
    user_message = claude.generate.call_args.args[1]
    assert "[1] Source: leave.md\nEmployees receive 20 days" in user_message


def test_pdf_page_and_section_reach_context_and_citations(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    cache = tmp_path / "cache"
    digest = write_fake_pdf(root / "hr" / "Knowledge" / "handbook.pdf")
    write_cache_entry(
        cache,
        digest,
        "marker-fast",
        {
            1: ("ok", "# Staff handbook\n\nThis handbook describes working conditions."),
            2: ("ok", "## 3. Leave\n\nEmployees receive 20 days of annual leave per year."),
        },
    )
    rag, claude = build_rag(
        root, pdf_backend="cache", page_cache_dir=cache, pdf_engine="marker-fast"
    )
    assert rag.index_department("hr")["indexed"] == 1

    answer = rag.answer(
        user_id=1, department_id="hr", query="annual leave days", permissions=["hr.read"]
    )

    top = answer.sources[0]
    assert (top.source, top.page, top.section) == ("handbook.pdf", 2, "Staff handbook > 3. Leave")
    user_message = claude.generate.call_args.args[1]
    assert '[1] Source: handbook.pdf, p. 2, section "Staff handbook > 3. Leave"\n' in user_message


FIGURE = (
    "Figure (described from the image by qwen2.5vl:7b): Kind: bar chart\n"
    "Title: Annual leave taken by site\nBokafu: 420\nMesola: 388"
)


def test_the_model_is_told_when_a_passage_is_a_machine_reading_of_a_figure(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    (root / "hr" / "Knowledge" / "leave.md").write_text(
        f"# Leave\n\nEmployees receive 20 days of annual leave per year.\n\n{FIGURE}\n",
        encoding="utf-8",
    )
    rag, claude = build_rag(root)
    rag.index_department("hr")

    rag.answer(
        user_id=1,
        department_id="hr",
        query="annual leave taken at Bokafu site",
        permissions=["hr.read"],
        system_prompt="You are the HR assistant.",
    )

    system_prompt, user_message = claude.generate.call_args.args[:2]
    assert "Figure (described from the image by qwen2.5vl:7b)" in user_message
    # The caller's own prompt stays, and the note follows it.
    assert system_prompt.startswith("You are the HR assistant. ")
    assert system_prompt.endswith(FIGURE_NOTE)
    assert "machine reading of the figure" in FIGURE_NOTE


def test_the_prompt_is_as_before_when_no_passage_is_a_figure_description(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    (root / "hr" / "Knowledge" / "leave.md").write_text(
        "Employees receive 20 days of annual leave per year.", encoding="utf-8"
    )
    rag, claude = build_rag(root)
    rag.index_department("hr")

    rag.answer(user_id=1, department_id="hr", query="annual leave days", permissions=["hr.read"])
    default_prompt = claude.generate.call_args.args[0]
    rag.answer(
        user_id=1,
        department_id="hr",
        query="annual leave days",
        permissions=["hr.read"],
        system_prompt="You are the HR assistant.",
    )

    assert "Figure" not in default_prompt
    assert "Cite every factual claim" in default_prompt
    assert claude.generate.call_args.args[0] == "You are the HR assistant."
