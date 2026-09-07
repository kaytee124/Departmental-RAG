# Phase 3 & related changes

Inventory of what shipped for **Phase 3** (RA cashout reconciliation engine) and what was added **outside / after** that plan. For setup, API usage, and matching-rule detail, see [README.md](README.md). The design brief is [project plan md files/cursor phase 3.md](project%20plan%20md%20files/cursor%20phase%203.md).

**Roadmap context:** Phase 1 = department router + stub agents + mock Claude. Phase 2 = local login + thin JWT + live DB RBAC. Phase 3 = deterministic cashout recon (no LLM in matching/flagging). Live Claude was resequenced behind recon.

---

## 1. Phase 3 — RA cashout reconciliation engine

Deterministic daily reconciliation of Interpay (master ledger) against six cashout counterparties: Interpush, EP Remit, GHIPSS, TCS, AR (AirtelTigo), EP Voda-cashout. **ACCESS is excluded.** No Claude/LLM in the matching or flagging path.

### Ingestion

| Path | What it does |
|------|----------------|
| [`app/revenue_assurance/ingestion/source_detector.py`](app/revenue_assurance/ingestion/source_detector.py) | Filename → source key + business date (`RECON_FILENAME_PATTERNS`) |
| [`app/revenue_assurance/ingestion/watcher.py`](app/revenue_assurance/ingestion/watcher.py) | Incoming-folder watch; auto-run when Interpay is staged and the settle window expires (partial dumps allowed) |

### Parsers

| Path | Source |
|------|--------|
| [`app/revenue_assurance/parsers/base.py`](app/revenue_assurance/parsers/base.py) | Shared xlsx/xls/csv read + header helpers |
| [`parsers/interpay.py`](app/revenue_assurance/parsers/interpay.py) | Master ledger |
| [`parsers/interpush.py`](app/revenue_assurance/parsers/interpush.py) | Join via unnamed col C / External id |
| [`parsers/ep_remit.py`](app/revenue_assurance/parsers/ep_remit.py) | Misspelled `ternal id` preserved as-is |
| [`parsers/ghipss.py`](app/revenue_assurance/parsers/ghipss.py) | Presence-only |
| [`parsers/tcs.py`](app/revenue_assurance/parsers/tcs.py) | `Final Action Code` status |
| [`parsers/ar_airteltigo.py`](app/revenue_assurance/parsers/ar_airteltigo.py) | `EXT_TXN_NUMBER` ↔ Interpay Ref Number |
| [`parsers/ep_voda.py`](app/revenue_assurance/parsers/ep_voda.py) | EP Voda-cashout / Telecel |

### Matching, flags, control totals

| Path | What it does |
|------|----------------|
| [`matching/join_keys.py`](app/revenue_assurance/matching/join_keys.py) | Per-source join specs + comparison capabilities |
| [`matching/internal_transfer_rules.py`](app/revenue_assurance/matching/internal_transfer_rules.py) | Exclude Interpush / EP Voda internal rows before matching |
| [`matching/status_rules.py`](app/revenue_assurance/matching/status_rules.py) | TCS / AR / generic status normalization |
| [`matching/engine.py`](app/revenue_assurance/matching/engine.py) | Forward/reverse match + flag production |
| [`flags.py`](app/revenue_assurance/flags.py) | Flag types + `FlagRecord` |
| [`recon_lines.py`](app/revenue_assurance/recon_lines.py) | Engine-computed Reconciliation totals keyed by template cells (`C5`, `E8`, … `C40`) |
| [`schemas.py`](app/revenue_assurance/schemas.py) | `SourceKey`, row types, API DTOs; flags sheet name = `Sheet1` |

**Flags:** `STATUS_MISMATCH`, `AMOUNT_MISMATCH`, `MISSING_IN_INTERPAY`, `MISSING_IN_COUNTERPARTY`, `DUPLICATE`, `CONTROL_TOTAL_MISMATCH`. GHIPSS never emits status/amount mismatches (presence-only).

### Report, runner, API, DB

| Path | What it does |
|------|----------------|
| [`report_builder.py`](app/revenue_assurance/report_builder.py) | Output workbook: Interpay + per-source sheets with live XLOOKUP/SUMIFS, Reconciliation sheet, Sheet1 |
| [`runner.py`](app/revenue_assurance/runner.py) | Parse → match → lines → report → persist |
| [`api/v1/revenue_assurance.py`](app/api/v1/revenue_assurance.py) | Ops API: `POST .../run`, `GET .../runs`, `GET .../runs/{id}`, `GET .../runs/{id}/report` |
| [`models/reconciliation.py`](app/models/reconciliation.py) | `ReconciliationRun` + `ReconciliationFile` |
| [`migrations/versions/0004_create_reconciliation_tables.py`](app/migrations/versions/0004_create_reconciliation_tables.py) | Creates those tables |
| [`scripts/run_recon_folder.py`](scripts/run_recon_folder.py) | Folder recon without API/DB |

RBAC reuses Phase 2 keys: `revenue_assurance.read` / `.analyze` for run/list; `.generate_reports` for workbook download.

### Tests (Phase 3 core)

- **Unit:** `test_source_detection`, `test_join_keys`, `test_internal_transfer_rules`, `test_flag_taxonomy`
- **Integration:** `test_ingestion_watcher`, `test_reconciliation_run_endpoint`, `test_golden_real_file` (vs real `CASHOUT RECON 10.08.2026.xlsx` when present)

### Intentional deviations from the Phase 3 plan

These differ from [cursor phase 3.md](project%20plan%20md%20files/cursor%20phase%203.md) by product decision or verified template corrections:

| Plan expectation | What shipped |
|------------------|--------------|
| Optional static computed values in the report | **Live Excel formulas** (recalculated on open) + cached values for golden checks |
| `balances.py` + SUMMARY sheet OVA opening/closing/variance | **Removed** — no SUMMARY sheet, no OVA balance tracking |
| Interpush dual lookup (System Trans ID + Ref Number) | **System Trans ID only** (template Ref-Number check matched zero rows) |
| TCS failed codes as documented in formulas | **E24 also counts TCS code `100`** |
| Autorun when all 6 sources staged | Autorun when **Interpay is staged** + settle window; missing counterparties reconcile as 0 |
| `BALANCE_VARIANCE` flag | Not implemented (no OVA balances) |

---

## 2. Outside / after Phase 3

Work that is **not** part of the original Phase 3 definition of done. It builds on the engine for analyst fidelity and frontend parallel development.

### Sheet1 analyst layout

Sheet1 is the flags paste sheet (`FLAGS_SHEET_NAME = "Sheet1"`), not a Flag/Source/Join-key table.

- Stacked **native source-row blocks** with source-specific columns, Aptos Narrow styling, and **REMARKS** derived from flag types
- Implemented in [`report_builder.py`](app/revenue_assurance/report_builder.py) (`_write_flags_sheet`, `_write_sheet1_block`, …)
- Covered by [`tests/unit/test_report_layout.py`](tests/unit/test_report_layout.py)

### Sheet1 cross-OVA suppression

Before pasting “missing in Interpay” rows onto Sheet1, the engine checks Transaction ID / System Trans ID / Interpay Ref Number across **all** OVA files for that run.

- If the ID exists on another OVA, the row is **omitted from Sheet1 only**
- Matching flags and G-line / Reconciliation logic are **unchanged** (still OVA-routed)
- Helpers in [`matching/engine.py`](app/revenue_assurance/matching/engine.py): `interpay_id_set`, `collect_ova_keys_by_source`, `sheet1_skip_interpay_missing`, `sheet1_drop_missing_in_interpay`
- Tests: [`tests/unit/test_sheet1_cross_ova.py`](tests/unit/test_sheet1_cross_ova.py)

### Frontend platform stubs (recon chat + mock S3 + OpenAPI)

Local stubs so the UI can exercise chat → upload → generate → download without AWS or live Claude. Generate-report still calls the **real** `execute_run` recon path.

| Path | What it does |
|------|----------------|
| [`app/integrations/mock_s3.py`](app/integrations/mock_s3.py) | Local filesystem store behind `s3://bucket/key` URIs |
| [`app/revenue_assurance/chat_store.py`](app/revenue_assurance/chat_store.py) | JSON chat sessions under the mock-S3 root (no Alembic) |
| [`app/api/v1/recon_chat.py`](app/api/v1/recon_chat.py) | Chat APIs under `/revenue-assurance` |
| [`app/schemas/recon_chat.py`](app/schemas/recon_chat.py) | Request/response models + OpenAPI examples |
| [`app/openapi_meta.py`](app/openapi_meta.py) | Swagger description + tags distinguishing ops recon vs platform/chat |

**Chat endpoints:** `POST /chats`, `GET /chats/{id}`, `POST .../files`, `POST .../upload`, `POST .../generate-report`, `GET .../artifact`, `GET /artifacts/download`.

**Tests:** `test_mock_s3`, `test_recon_chat_flow`, `test_openapi_docs`, `test_recon_chat_stubs` (HTTP smoke; needs Postgres for integration).

### Still out of scope

Unchanged from the Phase 3 plan / platform roadmap:

- Claude/LLM in matching or flagging
- Natural-language Q&A over a completed run
- SUMMARY / OVA opening–closing balance reconciliation
- ACCESS counterparty
- Approval-workflow enforcement around the sign-off block
- Live Anthropic, Entra SSO, Redis permission cache, K8s/cloud deploy

---

## 3. Quick file map

```
app/revenue_assurance/          # Phase 3 engine (+ Sheet1 helpers, chat_store)
app/api/v1/revenue_assurance.py # Ops recon API
app/api/v1/recon_chat.py        # Post–Phase 3 chat stubs
app/integrations/mock_s3.py     # Post–Phase 3 local S3
app/openapi_meta.py             # Post–Phase 3 Swagger enrichment
scripts/run_recon_folder.py     # CLI recon without API
tests/unit/test_*recon*         # Unit coverage
tests/integration/test_*recon*  # Integration + golden + chat stubs
```
