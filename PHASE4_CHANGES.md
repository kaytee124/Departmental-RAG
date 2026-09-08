# Phase 4 changes — RAG platform (HR / BD / Compliance / Audit)

Inventory of what shipped for **Phase 4**: internal RAG subsystem (Core + Hybrid + Department Security) and four first-class departments. Finance RAG / Finance calc engine remain deferred. Phase 3 RA recon is unchanged.

Architecture authority: `Nextphase/Internal RAG Subsystem Architecture — Multi-Department Enterprise Application.md`.

## Departments & RBAC

| Department | Agent | Permissions | Knowledge folder |
|---|---|---|---|
| `hr` | RAG-backed (upgraded from stub) | existing `hr.read`, `hr.draft_documents` | `data/company_documents/hr/Knowledge/` |
| `bd` | new RAG agent | `bd.read`, `bd.analyze` | `.../bd/Knowledge/` |
| `compliance` | new RAG agent | `compliance.read`, `compliance.analyze` | `.../compliance/Knowledge/` |
| `audit` | new RAG agent | `audit.read`, `audit.analyze` | `.../audit/Knowledge/` |

- Migration [`0005_seed_phase4_departments.py`](app/migrations/versions/0005_seed_phase4_departments.py) seeds permissions + User/Manager roles
- Templates: `bd_fullaccess`, `compliance_fullaccess`, `audit_fullaccess`
- `finance` / `revenue_assurance` stub agents remain registered; Finance Knowledge is **not** indexed

## RAG subsystem (`app/rag/`)

Application code calls only `RAGService.answer(...)` — never embed/search/rerank/LLM directly.

| Area | Implementation |
|---|---|
| Parse | TXT/MD/PDF/DOCX (`ingestion/parser.py`) |
| Chunk | Paragraph-aware packing (`ingestion/chunker.py`) |
| Embed | Deterministic `HashEmbedder` for local/CI (`RAG_EMBEDDER_MODE=hash`) |
| Index | Knowledge-folder indexer + hash skip (`ingestion/indexer.py`) |
| Store | Postgres pgvector + FTS (`RAG_VECTOR_BACKEND=postgres`) or in-memory (`memory`) |
| Hybrid | Dense + sparse TF + RRF fusion + lexical rerank (`retrieval/hybrid.py`) |
| Security | Payload filters: `public` / `department` / `role` / `restricted` (`authz/filters.py`) |
| DB registry | `rag_documents` table (migration `0006`) |
| Search API | `POST /knowledge/{department}/search` — no LLM |
| Ask API | `POST /knowledge/{department}/ask` + agent query |
| CLI | `uv run python scripts/index_rag_knowledge.py [--department hr]` |

**Embeddings:** default `RAG_EMBEDDER_MODE=sentence_transformers`
(`all-MiniLM-L6-v2`). CI uses `hash`. Re-index after switching modes.
See [LOCAL_DOCUMENT_INTELLIGENCE.md](LOCAL_DOCUMENT_INTELLIGENCE.md).

## Agent / API wiring

- RAG agents: HR, BD, Compliance, Audit via [`app/agents/rag_agent.py`](app/agents/rag_agent.py)
- `POST /agents/{department}/query` now requires `{department}.read` and passes user permissions into retrieval
- Compose: Postgres 17 + pgvector (`pgvector/pgvector:pg17`) + `RAG_*` env on API ([`docker-compose.local.yml`](deployment/docker/docker-compose.local.yml)); see [PHASE4_ADDON.md](PHASE4_ADDON.md)

## Out of scope (still)

- Finance RAG + Finance Deterministic Calculation Engine
- RA Claude explanation layer over recon flags
- Full async job queue / production metrics / formal RAG eval harness
- Live OpenAI embeddings (hash embedder is the Phase 4 default)
