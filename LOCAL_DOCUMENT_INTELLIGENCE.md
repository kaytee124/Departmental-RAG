# Local Document Intelligence & Retrieval

A privacy-first document retrieval and optional RAG system for this self-hosted Enterprise AI Platform.

**Principle:** Your documents are the source of truth. The LLM is optional.

The platform can operate entirely without an LLM for semantic document search, while providing an optional generative layer when users need synthesized answers, summaries, comparisons, or reasoning over retrieved documents.

This document is the **architecture and implementation README** for the knowledge layer. Code paths and APIs below match what is built in this repo.

---

## 1. What this system does

The organization ingests internal documents and makes them searchable with semantic understanding, not keyword matching alone.

Example queries:

- "Find the contract mentioning early termination."
- "Where is our enterprise refund policy?"
- "Show me documents related to customer onboarding."
- "Find the section discussing data retention."
- "What documents mention our 30-day cancellation policy?"

Pipeline:

```text
Documents
    ↓
Document Processing
    ↓
Chunking
    ↓
Local Embedding Model
    ↓
Vector Database
    ↓
Semantic Retrieval
    ↓
Relevant Documents / Passages
```

No LLM is required for this process.

**In this repo:** Knowledge folders live under `data/company_documents/{department}/Knowledge/`.
Departments are database-backed; Superadmin can add new ones (`POST /auth/admin/departments`),
which seeds `{key}.read` / `{key}.write`, starter roles, and Knowledge/Working/Temporary folders
when `rag_enabled` is true. Seeded RAG departments: `hr`, `bd`, `compliance`, `audit`. Index with:

```bash
uv run python scripts/index_rag_knowledge.py
```

---

## 2. RAG vs retrieval

**RAG** = Retrieval-Augmented Generation: retrieve context, then generate an answer with an LLM.

Retrieval is valuable **by itself**. This platform separates two layers:

```text
                 KNOWLEDGE LAYER
                       │
Documents → Embeddings → Vector Store → Retriever
                                         │
                         ┌───────────────┴───────────────┐
                         ↓                               ↓
                  Search Mode                       Ask Mode
                  No LLM required                  LLM optional
```

The retrieval system remains useful even when no generative model is installed.

---

## 3. Search Mode

Search Mode does **not** require an LLM.

The user submits a query; the system embeds it, searches the vector store, ranks chunks, and returns passages with sources.

**Advantages:** low latency, no generation cost, fully local embeddings, auditable provenance, works on modest hardware.

Search Mode is a **first-class product feature**, not a fallback when no LLM is available.

### Implementation (this repo)

| UI button | Endpoint | LLM? |
|-----------|----------|------|
| **Search** | `POST /knowledge/{department}/search` | No |

```bash
curl -s -X POST http://localhost:8001/knowledge/hr/search \
  -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"query":"annual leave days","top_k":5}'
```

Response shape: `{ "query", "results": [ { document_id, chunk_id, filename, content, score, department_id, page?, section? } ] }`.

**Out of scope:** HTTP **400** (e.g. HR asking “what time is it in Ohio” or “what is BD working on”).

---

## 4. Ask Mode

Ask Mode adds an optional LLM on top of the same retriever.

```text
User Question
      ↓
Query Embedding
      ↓
Retriever
      ↓
Relevant Document Chunks
      ↓
Context Assembly
      ↓
Optional LLM
      ↓
Answer + Citations
```

The LLM interprets retrieved company context. It is **not** the company’s database.

### Implementation (this repo)

| UI button | Endpoint | LLM? |
|-----------|----------|------|
| **Ask** | `POST /knowledge/{department}/ask` | Optional (Claude mock/live) |

Also available: `POST /agents/{department}/query` (same grounding; prefer `/knowledge/.../ask` for new UI).

**Out of scope:** HTTP **200** with a refuse message; Claude is **not** called.

**No matching docs:** refuses rather than inventing policy.

---

## 5. Documents are the source of truth

```text
Company Documents
       ↓
   Source of Truth
       ↓
   Retrieval Layer
       ↓
Optional LLM
```

If company documents say one thing and the model’s general knowledge says another, **retrieved documents win**. Answers must be grounded and cite sources when possible.

---

## 6. Local-first architecture

Designed to run inside the organization’s infrastructure (local server or company cloud). Embeddings and the vector store do not require a cloud embedding API.

```text
                    COMPANY AWS / LOCAL SERVER
┌────────────────────────────────────────────────────┐
│  Documents → Process → Chunk → Local Embeddings    │
│       → Vector DB → Retriever                      │
│            ├─→ Search Results                      │
│            └─→ Optional LLM → Answer               │
└────────────────────────────────────────────────────┘
```

**This repo defaults:**

- Embeddings: local Sentence Transformers (`RAG_EMBEDDER_MODE=sentence_transformers`)
- Vector store: Postgres **pgvector + FTS** (`RAG_VECTOR_BACKEND=postgres`, shared `DATABASE_URL`)
  or in-memory for unit tests (`RAG_VECTOR_BACKEND=memory`). See [PHASE4_ADDON.md](PHASE4_ADDON.md).
- Ask LLM today: Claude client (`CLAUDE_CLIENT_MODE=mock|live`) — optional; Search never uses it
- OpenAI **embeddings are not used**

---

## 7. Recommended architecture (components)

```text
Documents → Document Processor → Chunker → Embedding Provider
    → Vector Store → Retriever → Search Mode | Ask Mode
```

Each piece has a clear interface so implementations can change without rewriting the app.

| Component | This repo |
|-----------|-----------|
| Processor / parse | [`app/rag/ingestion/parser.py`](app/rag/ingestion/parser.py) |
| Chunker | [`app/rag/ingestion/chunker.py`](app/rag/ingestion/chunker.py) |
| Embedding provider | [`app/rag/ingestion/embedder.py`](app/rag/ingestion/embedder.py) |
| Indexer | [`app/rag/ingestion/indexer.py`](app/rag/ingestion/indexer.py) |
| Vector store | [`app/rag/store.py`](app/rag/store.py) |
| Retriever (hybrid) | [`app/rag/retrieval/hybrid.py`](app/rag/retrieval/hybrid.py) |
| Authz / metadata filters | [`app/rag/authz/filters.py`](app/rag/authz/filters.py) |
| Query scope guards | [`app/rag/scope.py`](app/rag/scope.py) |
| `search` / `answer` | [`app/rag/service.py`](app/rag/service.py) |
| HTTP | [`app/api/v1/knowledge.py`](app/api/v1/knowledge.py) |

---

## 8–10. Embedding provider (local Sentence Transformers)

The embedding provider turns text into vectors used for similarity search.

```text
EmbeddingProvider
│
├── LocalSentenceTransformerProvider   ← default
└── HashEmbedder                       ← CI / offline only
```

Config:

```bash
RAG_EMBEDDER_MODE=sentence_transformers
RAG_ST_MODEL=sentence-transformers/all-MiniLM-L6-v2
# CI only:
# RAG_EMBEDDER_MODE=hash
```

**Why local embeddings:** offline operation, privacy, no per-token embedding API charges, predictable latency, private-network deployability.

**Re-index required** after changing mode or model — vectors are incompatible across providers.

---

## 11–13. Vector store, retrieval, metadata & permissions

Chunks store text + embedding + metadata (`document_id`, `chunk_id`, `filename`, `department_id`, `access_level`, optional `page` / `section`).

Retrieval:

```text
Query → Embedding → Vector search → Top-K → Filter / rerank → Final context
```

This platform is **single-organization, multi-department** (not multi-tenant SaaS). Isolation uses `department_id` + RBAC (`{department}.read`) + access levels (`public` | `department` | `role` | `restricted`). Filtering happens **before** results reach the client or LLM.

Query scope guards also block off-topic and cross-department questions before retrieval.

---

## 14–15. Search & Ask APIs (as implemented)

Conceptual `/api/search` and `/api/ask` map here to **department-scoped** routes (JWT department must match):

**Search**

`POST /knowledge/{department}/search`

```json
{ "query": "What is our leave policy?", "top_k": 5 }
```

**Ask**

`POST /knowledge/{department}/ask`

```json
{ "query": "Summarise our leave policy for new hires.", "top_k": 5 }
```

Swagger: http://localhost:8001/docs — tag **knowledge**.

---

## 16–19. Optional LLM & when to use Search vs Ask

```text
LLMProvider (conceptual)
│
├── ClaudeClient (mock / live)   ← Ask Mode today
└── Future LocalLLMProvider      ← optional later
```

**Use Search** when the user wants the original source (“Where does the handbook mention leave?”).

**Use Ask** when the user wants synthesis (“Summarise leave carry-over rules.”).

Without an LLM the platform still provides semantic search, passage retrieval, citations, and filtering.

---

## 20. Hallucination control

Ask Mode prompts instruct the model to:

- Answer only from retrieved context
- Not invent company policy
- Say when documents are insufficient
- Cite sources; never fabricate citations

Fallback:

> I couldn't find enough information in the available company documents to answer this confidently.

---

## 21–23. Ingestion, chunking, retrieval quality

Ingestion:

```text
Files in Knowledge/ → Parse → Normalize → Chunk → Embed → Vector store → Index complete
```

Chunking prefers paragraph / structure boundaries ([`chunker.py`](app/rag/ingestion/chunker.py)).

Initial retrieval is hybrid dense + sparse + RRF + lightweight rerank. Further improvements (parent-document retrieval, stronger cross-encoders, richer page/section extraction) can land without changing Search/Ask contracts.

---

## 24. Development phases (mapped to this repo)

| Architecture phase | Status here |
|--------------------|-------------|
| Document search (local embeddings, vector store) | Done |
| Provenance (ids, filenames, access control) | Done (page/section optional until PDF metadata improves) |
| Hybrid / filters / rerank / scope guards | Done (baseline) |
| Ask Mode (optional LLM) | Done via Claude mock/live |
| Advanced RAG (memory, agents, tools) | Later |

---

## 25–26. Core design & provider abstraction

```text
USER → API → SEARCH | ASK → Retriever → Vector Store ← Embeddings ← Documents
```

Do not hard-code a single embedding or LLM vendor into core retrieval. Swap `EmbeddingProvider` / Claude client via config.

---

## 27. Privacy model

```text
Company Data → Company Infrastructure → Local Embeddings → Private Vector Store
    → Private Retrieval → Optional LLM
```

Search Mode keeps generation off the path. If Ask uses `CLAUDE_CLIENT_MODE=live`, that is an explicit external (or configured) LLM choice; mock mode stays local for development.

---

## 28–29. Performance & retrieval before generation

Prefer a simple stack: Python + Sentence Transformers + vector DB + FastAPI + optional LLM.

If answers are wrong, improve **chunking, embeddings, retrieval, and metadata** before scaling the LLM.

---

## 30–31. Summary

This is **not** “an LLM with documents.”

It is a **private document intelligence and retrieval system** with an optional generative layer:

```text
Documents → Chunking → Local Embeddings → Vector Store → Retrieval
                                                              ↓
                                                    Search (sources)
                                                              ↓
                                                    Ask (optional LLM + citations)
```

Benefits: local-first, privacy-focused, no mandatory embedding API, no mandatory LLM, replaceable providers, strong provenance, clear separation of knowledge and generation.

---

## Quick ops checklist

1. Place files in `data/company_documents/{hr|bd|compliance|audit}/Knowledge/`
2. `uv sync` (first ST run may download model weights)
3. `uv run python scripts/index_rag_knowledge.py`
4. Login → Swagger **knowledge** → Search / Ask with a matching department user
5. See also [README.md](README.md) and [PHASE4_CHANGES.md](PHASE4_CHANGES.md)
