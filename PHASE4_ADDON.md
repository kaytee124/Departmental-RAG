# PHASE4_ADDON — Vector Store Migration: Qdrant → PostgreSQL (pgvector + FTS)

**Trigger:** production deployment moves to AWS, and the standing decision is to run on managed
Postgres (RDS/Aurora) rather than operate a separate Qdrant service. This addon swaps the RAG
subsystem's storage backend only. Nothing about the RAG service's public contract, the RBAC model,
the department registry, the chunker, or the Search/Ask APIs changes.

**Source of truth for what exists today:** `PHASE4_CHANGES.md` and `LOCAL_DOCUMENT_INTELLIGENCE.md`.
This addon references those file/module names directly — reconcile against the actual repo state
before starting, since paths may have shifted since those docs were written.

---

## 0. Why this is a simplification, not just a constraint

Worth stating plainly before the how: this isn't a compromise. The platform already runs
PostgreSQL 17 for identity, RBAC, and reconciliation-run data (Phase 2/Phase 3). Adding pgvector
to that same instance means **one fewer stateful service to run, back up, secure, and monitor** —
not a second database technology bolted on to satisfy AWS. Locally, this also means Qdrant drops
out of `docker-compose.local.yml` entirely — one less container for local dev.

---

## 1. Scope — What Changes vs. What Doesn't

| Stays exactly as-is | Changes in this addon |
|---|---|
| `RAGService.answer(...)` / `.search(...)` contract — application code never touches embed/search/rerank directly | `app/rag/store.py` — Qdrant client → PostgreSQL (pgvector + FTS) client |
| `POST /knowledge/{department}/search`, `POST /knowledge/{department}/ask`, `POST /agents/{department}/query` request/response shapes | The **sparse** half of hybrid retrieval in `retrieval/hybrid.py` — custom in-app sparse-TF scoring → PostgreSQL full-text search |
| RBAC model, department registry, `{dept}.read`/`.analyze` permissions | `ingestion/indexer.py` — writes chunks+embeddings to a Postgres table instead of a Qdrant upsert |
| `authz/filters.py`'s access-level semantics (`public`/`department`/`role`/`restricted`) — same guarantee, now expressed as SQL `WHERE` clauses instead of a Qdrant payload filter | New Alembic migration: `CREATE EXTENSION vector`, new `rag_chunks` table, indexes |
| The RRF (Reciprocal Rank Fusion) fusion **algorithm** itself | `docker-compose.local.yml` — Qdrant service removed; API's Postgres image swapped for one that ships the pgvector extension |
| The chunker, the embedding-provider abstraction (`EmbeddingProvider`, `LocalSentenceTransformerProvider`, `HashEmbedder`) | Config: `RAG_QDRANT_URL` retired — the RAG store now reuses the existing `DATABASE_URL` |
| Hallucination-control prompting, citation format, query scope guards | `scripts/index_rag_knowledge.py` — write path only |

**Not touched at all:** Finance RAG / Finance Deterministic Calculation Engine (still deferred),
the RA reconciliation engine (Phase 3), Entra SSO, live Anthropic wiring status.

---

## 2. Schema Design

### 2.1 Extension

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

**This requires a Postgres image/instance that ships the pgvector extension binary** — a plain
`postgres:17` image does not include it. Locally, switch to the official `pgvector/pgvector:pg17`
image in `docker-compose.local.yml`. On AWS, confirm the target RDS/Aurora PostgreSQL engine
version has pgvector available (RDS PostgreSQL 17 ships pgvector 0.8.x with HNSW) —
this is Open Question 9.1, confirm before building.

### 2.2 New table — `rag_chunks`

This replaces what Qdrant held. The existing `rag_documents` table (migration `0006`, document-level
hash registry for re-index skip logic) is untouched and stays the parent record; `rag_chunks` is new,
one row per chunk, with a foreign key back to it.

```sql
CREATE TABLE rag_chunks (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id     INTEGER NOT NULL REFERENCES rag_documents(id) ON DELETE CASCADE,
    chunk_id        TEXT NOT NULL,          -- stable id within the document
    document_key    TEXT NOT NULL,          -- uuid5 of relative path (API document_id)
    department_id   TEXT NOT NULL,          -- denormalized from rag_documents for filter push-down
    access_level    TEXT NOT NULL,          -- 'public' | 'department' | 'role' | 'restricted'
    allowed_roles   TEXT[],                 -- populated only when access_level = 'role'
    filename        TEXT NOT NULL,
    page            INTEGER,
    section         TEXT,
    content         TEXT NOT NULL,
    content_tsv     TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    embedding       VECTOR(384) NOT NULL,   -- 384 = all-MiniLM-L6-v2's output dimension — see 2.4
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX rag_chunks_tsv_idx ON rag_chunks USING GIN (content_tsv);
CREATE INDEX rag_chunks_dept_access_idx ON rag_chunks (department_id, access_level);
```

`content_tsv` as a `GENERATED ... STORED` column (Postgres 12+) means it's automatically
maintained on insert/update — no trigger to write or forget to write.

Denormalizing `department_id`/`access_level`/`allowed_roles` onto the chunk row (rather than
joining `rag_documents` on every query) is deliberate — it's exactly what a Qdrant payload filter
was doing, just expressed as columns now, and it's what lets a single query both rank by vector
distance *and* filter by permission in one pass (see 3.1).

### 2.3 Vector index — start with none, add later if needed

At your current scale, plain pgvector similarity search **without an ANN index** (an exact
sequential scan ordered by distance) is likely fast enough — this repo's corpora are internal
policy documents for four departments, not a web-scale collection. Don't add `HNSW` up front;
add it only once real query latency justifies it:

```sql
-- Add later, if/when needed — not part of this addon's initial build:
CREATE INDEX rag_chunks_embedding_hnsw ON rag_chunks
  USING hnsw (embedding vector_cosine_ops);
```

If you do add it later, use `vector_cosine_ops` (not L2 or inner-product) — Sentence-Transformers
models including `all-MiniLM-L6-v2` are trained for cosine similarity, and the retrieval query in
3.1 already uses the `<=>` cosine-distance operator to match. HNSW requires pgvector ≥ 0.5.0;
confirm the version available on your target AWS engine before relying on it (Open Question 9.1).

### 2.4 Embedding dimension — pin it, and check both embedders agree

`VECTOR(384)` is fixed at table-creation time and must match whatever the configured embedder
actually produces. `all-MiniLM-L6-v2` (the default `RAG_ST_MODEL`) outputs 384-dimension vectors.
**Before building, confirm `HashEmbedder` (the CI/offline embedder) also emits 384-dimension
vectors.** If it currently emits a different size, standardize its output dimension to 384 rather
than trying to make the column dimension environment-dependent — a fixed schema is much simpler
than a variable one, and CI should be exercising the same schema as production.

Changing the embedding model later requires either an `ALTER TABLE ... ALTER COLUMN embedding TYPE
vector(N)` migration plus a full re-index, or a new table — same operational reality as the
existing "re-index required after changing embedder mode/model" rule already documented in
`LOCAL_DOCUMENT_INTELLIGENCE.md`.

---

## 3. Retrieval Query Patterns

The RRF fusion logic itself (`score = Σ 1/(k + rank_i)` across the dense and sparse ranked lists)
does not change. Only how each ranked list is produced changes — both now query `rag_chunks`
directly, with the permission filter applied as a `WHERE` clause on both:

### 3.1 Dense (vector similarity) leg

```sql
SELECT id, document_id, chunk_id, filename, page, section, content
FROM rag_chunks
WHERE department_id = :department_id
  AND (access_level = 'public'
       OR access_level = 'department'
       OR (access_level = 'role' AND :user_role = ANY(allowed_roles))
       -- 'restricted' rows only included if the caller's permission set explicitly grants it —
       -- keep this condition identical to whatever authz/filters.py already encodes.
      )
ORDER BY embedding <=> :query_embedding
LIMIT :k;
```

### 3.2 Sparse (full-text) leg

```sql
SELECT id, document_id, chunk_id, filename, page, section, content,
       ts_rank_cd(content_tsv, websearch_to_tsquery('english', :query_text)) AS rank
FROM rag_chunks
WHERE department_id = :department_id
  AND content_tsv @@ websearch_to_tsquery('english', :query_text)
  AND ( /* same access-level condition as 3.1 */ )
ORDER BY rank DESC
LIMIT :k;
```

`websearch_to_tsquery` (not plain `to_tsquery`) is the right function here — it accepts natural,
user-typed queries (handles quoted phrases, `-exclude` terms, etc.) without the caller needing to
construct tsquery syntax by hand.

### 3.3 Fusion

Feed both ranked lists into the existing RRF implementation exactly as before — it doesn't care
where its two input lists came from. The lexical rerank step that currently runs after fusion
(per `PHASE4_CHANGES.md`'s "lexical rerank" mention) is unaffected — it operates on already-
retrieved chunk text and doesn't touch the store.

**Extract the shared permission `WHERE` clause into one function** used by both 3.1 and 3.2 (and
by any future direct-lookup query) — duplicating that condition in two places is exactly the kind
of thing that silently drifts when a permission rule changes later.

---

## 4. Infrastructure Changes

- `docker-compose.local.yml`: remove the `qdrant` service entirely. Swap the API's Postgres image
  from `postgres:16` to `pgvector/pgvector:pg17` (Postgres 17 + pgvector extension pre-installed).
- Config (`app/core/config.py` / `.env.example`): retire `RAG_QDRANT_URL`. The RAG store now uses
  the existing `DATABASE_URL` — no new connection string needed.
- `.github/workflows/ci.yml`: swap the CI Postgres service image the same way
  (`pgvector/pgvector:pg17`); no separate Qdrant service needed in CI anymore either — this is a
  net simplification of the CI pipeline, not just a swap.

---

## 5. Migration Plan for Existing Indexed Data

**Recommendation: don't migrate Qdrant's existing vectors — re-index from source.** This follows
directly from `LOCAL_DOCUMENT_INTELLIGENCE.md`'s own stated principle: *"documents are the source
of truth."* The Knowledge-folder documents on disk haven't gone anywhere; the simplest, least
error-prone path is:

1. Ship the new `rag_chunks` table (empty).
2. Point `app/rag/store.py` at Postgres.
3. Run `uv run python scripts/index_rag_knowledge.py` fresh against all four departments
   (`hr`, `bd`, `compliance`, `audit`).
4. Decommission the Qdrant service and any of its data/volumes.

No custom Qdrant → Postgres data-migration script is needed. If for some reason a document that's
been indexed no longer exists on disk (deleted since original indexing), it simply won't be
re-indexed here — matching the same "documents are the source of truth" logic; a chunk with no
backing document shouldn't exist in either system.

---

## 6. Code Changes Needed

| File | Change |
|---|---|
| `app/rag/store.py` | Replace the Qdrant client entirely with a Postgres-backed store implementing the same interface (`upsert_chunks`, `dense_search`, `sparse_search`, `delete_by_document_id`, etc. — match whatever methods currently exist on the Qdrant implementation so callers don't need to change). |
| `app/rag/retrieval/hybrid.py` | Swap the sparse-TF scoring call for a call to the store's new `sparse_search` (3.2). Dense call swaps similarly (3.1). RRF fusion function itself: no change. |
| `app/rag/ingestion/indexer.py` | Write path: batch-insert chunks (text, embedding, metadata) into `rag_chunks` instead of a Qdrant upsert. Keep the existing hash-based skip logic against `rag_documents` unchanged. |
| `app/rag/authz/filters.py` | Convert the existing access-level filter logic into the shared SQL `WHERE`-clause builder used by both 3.1 and 3.2 (see 3.3's note on not duplicating this). |
| `app/migrations/versions/000X_add_pgvector_rag_chunks.py` | New Alembic migration: `CREATE EXTENSION vector`, create `rag_chunks` (2.2), its indexes (2.2, 2.3 if added later). |
| `scripts/index_rag_knowledge.py` | Update to call the new store's write path; CLI usage/flags (`--department hr`) stay the same. |

---

## 7. Testing Requirements

- **Unit:** RRF fusion logic (unchanged — confirm existing tests still pass unmodified, since
  this is the strongest signal the swap didn't change ranking behavior); the shared permission
  `WHERE`-clause builder, tested against each `access_level` case independently.
- **Integration (against a real test Postgres with pgvector — this repo already provisions
  Postgres in CI, so this is an extension of existing infra, not new infra):**
  - Indexing a document produces the expected chunk rows with correctly populated
    `content_tsv` and `embedding`.
  - Dense search returns results ordered by cosine distance; sparse search returns results
    matching `websearch_to_tsquery` semantics (test phrase search, term exclusion).
  - Permission filtering: a `restricted` chunk is never returned to a caller without the
    matching permission, across **both** the dense and sparse legs independently (test each leg
    separately — a bug in only one leg's filter is the kind of thing that's easy to miss if only
    the fused/final result is tested).
  - Deleting a document cascades to delete its chunks (`ON DELETE CASCADE` — write a test that
    actually exercises this, don't just trust the constraint).
  - Re-running the indexer on an unchanged document is a no-op (existing hash-skip logic still
    works against the new store).
- **Explicitly re-run the existing Phase 4 test suite** (`test_mock_s3` is unrelated and stays
  green trivially; the RAG-specific tests in that suite are the ones that matter here) — a green
  re-run across the *existing* test names, without needing new test files beyond what's listed
  above, is itself good evidence the swap preserved behavior.

---

## 8. Definition of Done

- [ ] `docker-compose.local.yml` runs Postgres with pgvector, no Qdrant service.
- [ ] `rag_chunks` table exists via Alembic migration; `rag_documents` unchanged.
- [ ] `uv run python scripts/index_rag_knowledge.py` populates `rag_chunks` for all four
      departments from the existing Knowledge-folder documents.
- [ ] Dense and sparse retrieval both query Postgres directly (3.1, 3.2); RRF fusion unchanged.
- [ ] Permission filtering verified independently on both retrieval legs (Section 7).
- [ ] `POST /knowledge/{department}/search` and `.../ask` behave identically to the Qdrant-backed
      version from the caller's perspective — same request/response shapes, same citations.
- [ ] `RAG_QDRANT_URL` removed from config/`.env.example`; CI no longer starts a Qdrant service.
- [ ] `HashEmbedder`'s output dimension confirmed to match `VECTOR(384)`.
- [ ] README / `LOCAL_DOCUMENT_INTELLIGENCE.md` updated to describe Postgres as the vector store
      (this addon doc can be linked from there rather than duplicating content).

---

## 9. Open Questions — Ask Before Building

1. **pgvector version on the target AWS Postgres engine** — confirm RDS/Aurora PostgreSQL version
   and that pgvector (ideally ≥ 0.5.0, for HNSW headroom later) is available/enabled. If only an
   older pgvector is available, Section 2.3's "no index yet" default still works fine either way
   — this only matters for the *future* HNSW upgrade path, not for this addon's initial build.
2. **`HashEmbedder`'s current output dimension** — confirm it's already 384, or needs a small fix
   to match (Section 2.4).
3. **`websearch_to_tsquery('english', ...)`** — confirm English-only documents for now. If any
   department's Knowledge folder includes substantial non-English content, the FTS config
   (`'english'` vs `'simple'`) needs revisiting — flagging so it's a conscious choice, not a
   silent default that turns out wrong later.
