# Phase 5 — Revenue Assurance Layer 2 + narrative Ask reports

**Status:** In progress  
**Intent:** Complete the PRD’s **two-layer Revenue Assurance** design (deterministic recon → policy-grounded Claude explanation) and give every RAG department an **Ask** that can return either plain text or a **narrative PDF / DOCX** report when the user asks for one.  
**Finance:** Finance Agent, Finance Deterministic Calculation Engine, and `POST /finance/calculate` remain **deferred** to a later Finance phase. Finance Knowledge Ask (RAG) is included only because it shares the generic Ask path.

Authority: [Nextphase/Reviewed_PRD_Enterprise_AI_Platform.pdf](Nextphase/Reviewed_PRD_Enterprise_AI_Platform.pdf) (Reviewed v1.1 — §10.3–10.4 Layer 2 + RA Knowledge, §7/§19 Anthropic, §14 RA workflow, §15 deferred ML).  
Shipped baselines: [Nextphase/PHASE3_CHANGES.md](Nextphase/PHASE3_CHANGES.md), [PHASE4_CHANGES.md](PHASE4_CHANGES.md), [PHASE4_ADDON.md](PHASE4_ADDON.md), [LOCAL_DOCUMENT_INTELLIGENCE.md](LOCAL_DOCUMENT_INTELLIGENCE.md).

---

## 1. Locked decisions

| Decision | Choice |
|---|---|
| Output format selection on Ask | **Inferred from the user’s wording** (“write this as a PDF report” → PDF; “Word document” / “docx” → DOCX; otherwise plain text). No explicit `output_format` field. |
| RA “report” from Ask | **Narrative** PDF/DOCX of Claude’s policy-grounded explanation. The **Excel cashout workbook stays on Generate** (`POST /departments/revenue_assurance/generate` → `GET /revenue-assurance/reconciliation/runs/{id}/report`). |
| Who gets PDF/DOCX Ask | **All `rag_enabled` departments** — hr, bd, compliance, audit, finance (Knowledge Ask only), revenue_assurance. |
| Layer 2 grounding | RA policy documents live in the **Knowledge folder → pgvector**; Ask retrieves the passages the prompt needs **before** Claude is called. |
| Claude’s role | Explains Layer 1 facts against policy. Never re-matches, never scores fraud, never reads raw ledgers. |

---

## 2. Why Phase 5 is RA Layer 2

| Layer | Role | Repo status |
|---|---|---|
| **Layer 1** | Deterministic cashout reconciliation — matching, flags, workbook | **Shipped (Phase 3)** |
| **Layer 2** | Claude explains those flags against RA policy via RAG | **This phase** |
| ML scoring | Probabilistic fraud score between Layer 1 and Claude | **Deferred (PRD §15)** |

PRD principle: *deterministic systems produce facts; Claude produces explanation.*

```mermaid
flowchart LR
  Gen["Generate (Excel workbook)"] --> Run["Completed run + structured flags"]
  Ask["Ask on run / Knowledge Ask"] --> Pol["RA policy RAG (pgvector)"]
  Run --> Claude["Claude narrative + citations"]
  Pol --> Claude
  Claude --> Out["Plain text OR narrative PDF/DOCX"]
```

---

## 3. Prerequisites already shipped

| Prerequisite | Where |
|---|---|
| RA cashout recon engine + ops/chat APIs + Excel report download | Phase 3 |
| Hybrid RAG (parse/chunk/embed/retrieve) + Search/Ask | Phase 4 |
| Postgres **pgvector + FTS** store (`RAG_VECTOR_BACKEND=postgres`) | PHASE4_ADDON |
| `rag_enabled` for **all** seeded departments + Knowledge trees | Post–Phase 4 follow-on |
| Department Generate facade | Post–Phase 4 follow-on |
| Mock Claude client (`CLAUDE_CLIENT_MODE=mock`) | Phase 1 |
| Mock S3 artifact store + download pattern | Phase 3 chat stubs |

---

## 4. Phase 5 scope

### 4.1 Live Anthropic / Claude

- `LiveClaudeClient` implemented behind the existing `ClaudeClient` abstraction (Anthropic Messages API).
- `CLAUDE_CLIENT_MODE=mock` stays the default for local/CI. `live` requires `ANTHROPIC_API_KEY`; model and max tokens via `CLAUDE_MODEL` / `CLAUDE_MAX_TOKENS`.
- The mock module never imports HTTP/Anthropic libraries (lock-in test preserved).
- Layer 1 recon still never calls Claude.

### 4.2 Revenue Assurance policy corpus (PRD §10.4)

RA Knowledge under `data/company_documents/revenue_assurance/Knowledge/` is expanded from a single overview to a policy set Layer 2 can cite:

- Reconciliation SOP (daily cashout recon procedure, source precedence, sign-off)
- Unmatched transaction handling (missing in Interpay / counterparty, escalation SLAs)
- Status and amount mismatch policy
- Duplicate and control-total policy
- Fraud / anomaly investigation guide
- Audit procedures and evidence retention
- Anonymized prior case write-ups

Index with `uv run python scripts/index_rag_knowledge.py --department revenue_assurance` (pgvector store; same authz filters as Phase 4).

### 4.3 Structured Layer 1 context for Ask

- Each completed run now persists its **individual flag records** (`flags` JSON on `reconciliation_runs`, migration `0010`) in addition to the count-only `flags_summary`.
- An RA explanation service builds a compact structured context: run metadata, flag counts, totals, and a bounded sample of flag rows per type. **No raw ledger rows** reach the prompt.

### 4.4 RA ask / explain on a completed run (PRD §10.3)

| Endpoint | Purpose | Permission |
|---|---|---|
| `POST /revenue-assurance/reconciliation/runs/{run_id}/explain` | Batch explanation of the run’s flags, grounded in retrieved RA policy | `revenue_assurance.read` or `.analyze` |
| `POST /revenue-assurance/reconciliation/runs/{run_id}/ask` | Analyst question about this run (a flag, counterparty, policy provision); may request a PDF/DOCX in the wording | `revenue_assurance.read` or `.analyze` |

Flow: load run → build structured context → retrieve RA policy passages (query derived from the prompt or from the flag types present) → Claude → text or narrative file + citations.

### 4.5 Cross-department Ask: text or narrative PDF/DOCX

`POST /knowledge/{department}/ask` (every `rag_enabled` department):

1. Existing scope guards + retrieval + Claude synthesis (unchanged grounding).
2. Deterministic **output-intent inference** from the wording (`text` / `pdf` / `docx`). No extra LLM call.
3. `text` → current `response` + `citations`.
4. `pdf` / `docx` → Claude’s answer and its citations are rendered into a narrative document, stored in mock S3 under `knowledge/{department}/ask/…`, and returned as `artifact { filename, content_type, s3_path, download_url }` with `output_kind` set accordingly.
5. Refusals (out-of-scope / no context) never produce a file.

Download: `GET /knowledge/{department}/artifacts/download?path=…` — JWT department must match and hold `{department}.read`; path must live under that department’s prefix (no cross-department artifact access).

**Search Mode** stays passages-only.

### 4.6 Future-ML hook (lightweight)

Flag records persisted per run give a stable place to attach analyst accept/override decisions later (PRD §15.2) without changing Layer 1/2 contracts. Full ML scoring remains deferred.

---

## 5. Out of scope (not Phase 5)

| Item | Notes |
|---|---|
| **Finance** Agent / calc engine / `POST /finance/calculate` | Explicitly postponed |
| Microsoft **Entra SSO** | Later; local auth remains |
| **ML fraud / anomaly scoring** | PRD §15 deferred |
| Email send / full tool layer + approval product | Draft text only |
| Full **workflow orchestration** (async queue, notify, approval checkpoints) | PRD §14 — later |
| Changing Layer 1 matching rules or Excel workbook layout | Phase 3 remains source of truth |
| Live OpenAI embeddings / formal RAG eval harness / K8s | Ops hardening later |

---

## 6. PRD roadmap vs repo phase numbers

| Concern | PRD §24 label (approx.) | This repo |
|---|---|---|
| Foundation + mock Claude | Phase 1 | Phase 1 |
| Auth / RBAC | Phase 2 | Phase 2 (RBAC yes; **Entra not built**) |
| Indexing & RAG | Phase 3 | **Phase 4** (+ ADDON pgvector) |
| Finance Agent / calc | Phases 4 & 6 | **Deferred** |
| Reconciliation Layer 1 | Phase 5 | **Phase 3** |
| RA Claude Layer 2 + narrative Ask | Implied by §10 | **Phase 5 (this doc)** |
| HR Agent depth | Phase 7 | Partial via Phase 4 RAG |

---

## 7. Success criteria

- [ ] `CLAUDE_CLIENT_MODE=live` calls Anthropic with a real key; mock mode still passes CI and never imports Anthropic/HTTP libs.
- [ ] RA policy corpus exists under `data/company_documents/revenue_assurance/Knowledge/` and indexes into pgvector.
- [ ] Completed runs persist individual flag records; `explain` returns policy-cited narrative without raw ledger rows in the prompt.
- [ ] `ask` on a `run_id` retrieves RA policy for the prompt and answers with citations; wording like “as a PDF report” yields a downloadable PDF.
- [ ] Knowledge Ask for every `rag_enabled` department returns plain text by default, or a PDF/DOCX artifact when requested in the wording.
- [ ] Artifact download is department-scoped (wrong department → 403; foreign prefix → 403).
- [ ] Excel workbook generation is unchanged and still behind Generate.
- [ ] OpenAPI documents Ask dual output and RA explain/ask-on-run.
- [ ] Unit tests cover intent inference, PDF/DOCX rendering, RA context assembly, live-client config guard; integration tests cover authz + happy paths.
- [ ] Finance calc surfaces remain untouched.

---

## 8. Related documents

| Doc | Role |
|---|---|
| [Nextphase/Reviewed_PRD_Enterprise_AI_Platform.pdf](Nextphase/Reviewed_PRD_Enterprise_AI_Platform.pdf) | Product authority |
| [Nextphase/PHASE3_CHANGES.md](Nextphase/PHASE3_CHANGES.md) | Layer 1 inventory |
| [PHASE4_CHANGES.md](PHASE4_CHANGES.md) | RAG platform inventory |
| [PHASE4_ADDON.md](PHASE4_ADDON.md) | pgvector + FTS store |
| [LOCAL_DOCUMENT_INTELLIGENCE.md](LOCAL_DOCUMENT_INTELLIGENCE.md) | Local embeddings + Search/Ask behavior |
| [README.md](README.md) | Deferred list |
