---
name: RA Cashout Reconciliation Engine
overview: A deterministic reconciliation engine for Revenue Assurance's daily cashout
  reconciliation — watches a folder for per-source transaction exports, matches every
  counterparty transaction against Interpay (the master ledger), replicates the exact
  comparison logic currently encoded as Excel formulas, flags discrepancies BEFORE any
  output file is written, reconciles three OVA balances, and produces one consolidated
  workbook mirroring the business's existing report shape. No Claude/LLM involvement in
  the matching or flagging logic — this is pure deterministic business logic per the PRD's
  separation-of-concerns principle.
grounding: Built entirely from CASHOUT_RECON_10_08_2026.xlsx (the real file), not the
  earlier template. Every rule below is traced to a specific formula, status code, or
  confirmed example found in that file, or to something you told me explicitly. Anything
  neither evidenced in the file nor stated by you is called out as an open question rather
  than assumed.
isProject: false
---

# Cursor Next Phase — RA Cashout Reconciliation Engine (Build Plan)

> **Roadmap note, stated once and then set aside:** per the PRD's roadmap (§23), this work
> maps to the **Reconciliation Engine** (§9.1), which the PRD sequences later than RAG.
> You're building it now instead, ahead of RAG, because you have a working template and
> concrete rules for it today. That's a defensible resequencing — a good architect
> supports building what's ready over rigidly following a document's original order — so
> I'm not blocking on it. I just don't want the PRD's own phase numbering to quietly drift
> without a record of why. Nothing further needed from you on this point.

---

## 0. Rules of Engagement

1. **Every rule in this document is sourced.** Each one is tagged either **[FORMULA]** (an
   actual Excel formula in the file computes this), **[DATA]** (confirmed by inspecting
   real rows/values), or **[YOU]** (something you told me directly, not independently
   verifiable in this particular day's data). Nothing is tagged **[ASSUMED]** without also
   being flagged in Section 11 as needing your confirmation.
2. **No Claude/LLM in the matching or flagging path.** This is 100% deterministic Python,
   per the PRD's principle of separating AI reasoning from deterministic business rules.
   A natural later enhancement — letting the RA department agent answer questions *about*
   a completed reconciliation run in natural language — is noted in Section 12 as
   explicitly out of scope for this build.
3. **Ask before assuming.** Section 11 lists everything genuinely open. Cursor should
   raise these with you before writing the corresponding code, not guess.
4. **Reuse Phase 2's RBAC, don't rebuild auth.** Every endpoint in this feature sits behind
   the existing `require_permission()` dependency using the `revenue_assurance.*` keys
   already seeded in Phase 2 (Section 8).

---

## 1. What Was Actually Inspected

Sheets in `CASHOUT_RECON_10_08_2026.xlsx`, and how each is used in this plan:

| Sheet | Rows | Used for |
|---|---|---|
| Interpay | 36,732 | Master reference ledger |
| Interpush | 304 | Counterparty — status + amount comparison |
| EP Remit | 16 | Counterparty — status + amount comparison (zero real transactions this particular day, see 11.6) |
| GHIPSS | 9,030 | Counterparty — presence-only comparison (routes MTN/AirtelTigo/Telecel mobile-money traffic — see 2.6) |
| TCS | 24 | Counterparty — status comparison only |
| AR | 16 | Counterparty — status comparison only (this is AirtelTigo's own cash-in data, not a generic label — see 2.6) |
| EP Voda- cashout | 4,599 | Counterparty — status + amount comparison |
| ACCESS | 34 | **Excluded from scope** — see 2.7 |
| Reconciliation | 63 | Source for the control-total / aggregate reconciliation structure (Section 4.2) |
| SUMMARY | 37 | Source for the OVA balance reconciliation structure (Section 2.8) |
| Sheet1 | 26 | Real historical examples of flagged issues — used to confirm the flag taxonomy (Section 3) |
| Sheet2 | 7 | **Ignored entirely, per your instruction.** Not used anywhere below. |
| Sheet3 | empty | Nothing to extract |

---

## 2. Business Domain Model

### 2.1 The master ledger and matching keys — **[FORMULA]**

Interpay is the single source of truth every counterparty is checked against. The join key
is **not the same column for every counterparty** — this is easy to get wrong and matters:

| Counterparty | Interpay-side join key | Counterparty-side join key | Note |
|---|---|---|---|
| Interpush | System Trans ID (`C`) — tried first; Interpay Ref Number (`B`) — tried as a fallback | External id (`C`) | Two separate lookups exist in the real file (`check 2-interpush` and `interpush` columns) — replicate both; a match on **either** key counts as found. |
| EP Remit | System Trans ID (`C`) | `ternal id` (`C`) | (Header is misspelled in the source file — literally `ternal id`, not `external id`. Reproduce as-is when reading, don't "fix" it.) |
| EP Voda-cashout | System Trans ID (`C`) | Reference (`E`) | |
| GHIPSS | System Trans ID (`C`) | Reference (`A`) | |
| TCS | System Trans ID (`C`) | Reference Number (`A`) | |
| AR (AirtelTigo) | **Interpay Ref Number (`B`) — not System Trans ID** | `EXT_TXN_NUMBER` (`M`) | The one counterparty that keys off a different Interpay column than everything else. Getting this wrong silently breaks AirtelTigo matching. |

### 2.2 What's actually compared per counterparty — **[FORMULA]**

Not every counterparty supports the same kind of comparison. This table reflects what the
real formulas do, not a uniform assumption:

| Counterparty | Has independent status? | Has amount cross-check? | Supported flags |
|---|---|---|---|
| Interpush | Yes (`Status`, e.g. `Successful`) | Yes (`Amount` vs Interpay `Net To Customer`) | Status mismatch, amount mismatch, missing-in-Interpay, missing-in-counterparty, duplicate |
| EP Remit | Yes | Yes | Same four |
| EP Voda-cashout | Yes (`Transaction Status`, e.g. `Completed`) | Yes (`Withdrawn` vs Interpay `Net To Customer`) | Same four |
| TCS | Yes (`Final Action Code`, decoded — see 2.5) | **No** — no amount cross-check formula exists anywhere in the file | Status mismatch, missing-in-Interpay, missing-in-counterparty, duplicate |
| AR (AirtelTigo) | Yes (`transfer_Status`, TS/TF — see 2.5) | **No** | Same three (no amount) |
| GHIPSS | **No independent status at all** — GHIPSS's own "status" *is* Interpay's status, pulled onto GHIPSS's sheet via lookup. There is nothing independent to disagree with. | No | **Presence-only**: missing-in-Interpay, missing-in-counterparty. Never a status-mismatch or amount-mismatch, because there's only one status value in play (Interpay's), not two to compare. |

This is the single most important table in this document for getting the engine's logic
right per counterparty — GHIPSS in particular behaves differently from every other source.

### 2.3 Interpush internal transfers — **[DATA]**, reasoning below

You said internal Interpush transfers show up with `To name` = `Interpush OVA` or `Blupay`.
Confirmed, with one important correction to how it must be implemented:

- **`From name` = `Interpush OVA` is the *normal* case for a real customer payout** — 299
  of 303 rows in this file have exactly that, because Interpush OVA is the float account
  every legitimate cashout is funded from. It is **not** a signal of anything unusual and
  must not be used to detect internal transfers — doing so would flag ~99% of all real
  transactions as internal.
- **`To name` = `Interpush OVA` is the real signal.** Exactly 4 rows in this file have
  that (rows 59, 79, 99, 145) — each one is money moving *into* the float account itself
  (a top-up, a settlement, a transfer from `BluPay`), not a customer payout. None of these
  four has a corresponding Interpay transaction, which is expected — they were never
  customer-facing to begin with.
- Row 79 is the one place `BluPay` appears in this file, and it appears as `From name`
  (`BluPay` → `Interpush OVA`) — already caught by the `To name` rule above, so no
  separate `From name` check is needed for it.
- Sheet1's examples add one more confirmed internal-party name: **`EMERGENT REMITTANCE`**
  appeared as an Interpush `To name` in a historical flagged example, annotated "OVA
  transfer" by an RA reviewer — an inter-OVA settlement to EP Remit's own float account.

**Rule to implement:** an Interpush row is internal (excluded from Interpay matching
entirely, not even attempted) when `To name` matches a known internal/float-account name.
Build this as a **small, admin-editable list** (`Interpush OVA`, `Blupay`, `Emergent
Remittance`, case-insensitive), not a hardcoded two-value check — the data itself shows
this list isn't closed (three distinct names already, from one day's data plus one
historical example).

### 2.4 EP Voda-cashout internal transfers — **[YOU] + [DATA]**

You said EP Voda uses the `Reason Type` column, with three possible values, and that you
weren't certain of the exact wording for two of them. Here's what the file actually shows:

- **`Organisation Payment to Customer Via API`** — **[DATA]**, confirmed: all 71 populated
  `Reason Type` values in this file's main data are exactly this, and it's the one genuine
  external, Interpay-matched category.
- **`Payment to Merchant Via API`** — **[FORMULA]**, found in the SUMMARY sheet's own
  category list (0 matching rows today, but the label is a real, live formula criterion,
  not something I'm inventing). A second external/customer-facing category — merchant
  payouts alongside customer payouts.
- **The internal "funds to" category — [DATA] from Sheet1, not from your guess.** Sheet1
  (your confirmed example of real flagged issues) contains a row with `Details` = *"Funds
  Transfer from Working Account to Utility Account"*, `Reference` = the literal string
  `"Account"` (not a real transaction ID — it never had one to match against), remarked
  `"OVA transfer"` by an RA reviewer. This is almost certainly what you were describing as
  "funds to." **Recommended rule:** exclude an EP Voda row when `Reason Type` (not
  `Details` — you specifically said to check Reason Type) contains `"funds transfer"`
  (case-insensitive). Flagged in Section 11 for your confirmation since this pattern
  hasn't appeared in the `Reason Type` column of this file's main data — only in Sheet1's
  `Details` column of a historical example.
- **One thing found in the formulas and deliberately excluded:** SUMMARY row 31 has a
  category literally labeled `"Business Transfer from M-Pesa Account to Utility Account"`
  — an M-Pesa-worded category sitting in the formula. You told me explicitly there is no
  M-Pesa reason in this file, and the data backs you up: zero rows anywhere in EP Voda's
  `Reason Type` or `Details` columns ever contain "M-Pesa," "revers," or "fund" apart from
  the one Sheet1 example above. This looks like a vestigial row (plausibly copied from a
  Kenya-market template) that was never cleaned up. **Not implemented, per your explicit
  instruction** — noted here so the omission is a decision, not an oversight.
- **The "reversal" category** — mentioned by you, not found anywhere in this file (main
  data or Sheet1). Not implemented. Flagged in Section 11.

### 2.5 Decoded status codes — **[YOU], and independently corroborated by the data**

- **TCS `Final Action Code`**: `100` or `999` = definitively failed. Every one of TCS's 23
  rows in this file has one of these two codes (20× `100`, 3× `999`) — your rule accounts
  for 100% of the real data. The file's own formula (`Reconciliation!E24`) only wrote out
  the `999` case explicitly; this plan extends the check to `100` as well, symmetrically,
  because you confirmed both codes mean the same thing. That's applying your stated rule
  completely, not inventing a new one.
- **AR `transfer_Status`**: `TS` = Transfer Successful, `TF` = Transfer Failed. Only `TS`
  appears in this particular day's data (3 rows), but both codes are implemented since you
  stated the mapping directly.

### 2.6 Resolving "Airtel" — **[DATA]**, this was worth checking carefully

Two separate things both use the word "Airtel," and they are not the same thing:

- **Interpay's own `OVA Name` column** occasionally contains the literal value `"Airtel"`
  (4 rows in this file). This is exactly the "labeling quirk" you described — it does
  **not** point to a separate file or sheet called "Airtel." Those transactions' actual
  counterparty data lives in **GHIPSS**, where `Institution Name` = `"AIRTEL GHANA"` (127
  rows). GHIPSS is the shared interbank switch that MTN, AirtelTigo, and Telecel traffic
  all route through together — confirmed by the Reconciliation sheet's own header:
  *"SUMMARY FOR RECONCILIATION (GHIPSS, MTN, AIRTELTIGO AND TELECEL)"*. **No separate
  Airtel file or matching column is needed — GHIPSS already covers it.**
- **The `AR` sheet is AirtelTigo's own data source** — a separate thing entirely, confirmed
  by the Reconciliation sheet's own section header ("Airtel TIGO") sitting directly above
  the formula that sums `AR!C` filtered to `service_type = "cashin"` and `transfer_Status =
  "TS"`. So `AR` isn't a generic abbreviation — it's specifically AirtelTigo's cash-in
  transaction feed, distinct from and additional to whatever AirtelTigo volume also flows
  through GHIPSS. Both are real, both stay in scope, and they are not duplicates of each
  other (GHIPSS carries cashout-side switch traffic; AR carries AirtelTigo's own cash-in
  records specifically).

### 2.7 ACCESS sheet — recommend excluding, flagged for your confirmation

`ACCESS` contains almost no real data in this file (one populated formula cell out of 34
rows), and its one formula is structurally broken: `SUMIF(ACCESS!H:H, ACCESS!H2, ...)` uses
`H2` itself as the match criterion, and `H2` evaluates to `#N/A` — so the formula can never
match anything, and its Reconciliation-sheet rollup (`Access BAT`) is permanently 0.
**Recommendation: exclude ACCESS from this build entirely.** Building deterministic logic
around a check that was never actually functional risks encoding something the business
never relied on. Flagged in Section 11 — say the word if ACCESS should be included anyway
and I'll revisit with a real ACCESS export to work from.

### 2.8 OVA balance reconciliation — **[FORMULA]**, structure fully confirmed

Three OVAs get a daily balance reconciliation in the `SUMMARY` sheet — and only these
three; GHIPSS, TCS, AR, and ACCESS have no balance/float concept anywhere in this file:

**Interpush OVA and EPREMIT OVA** share one structure (Debit / Credit / Total columns):

```
Opening Balance                              (manually entered number)
+ Transfer      (Debit = sum of negative Amount where Type="transfer";
                  Credit = sum of positive Amount where Type="transfer")
+ Adjustment    (same Debit/Credit split, Type="adjustment")
+ Reversal      (same split, Type="reversal")
+ Partial reversal   (same split, Type="Partial reversal" — a real category in the
                       formula; zero rows match it in this file, but it's not invented)
= Total
Closing Balance                              (manually entered number)
Variance = Closing Balance − Total           (should be ~0; nonzero = flag)
```

EP Remit additionally has one extra, source-specific category: `MTN remittance charge`
(filtered on `Status=Successful`, `Type="transfer to any bank account"`, `Provider
category="impsp_provider"`).

**Epvodafone** uses a different, single-column structure keyed by `Reason Type` directly
(not Debit/Credit):

```
Opening Balance
+ Organisation Payment to Customer Via API   (sum where Reason Type = this label)
+ Payment to Merchant Via API                (same pattern)
= Total
Closing Balance
Variance = Closing Balance − Total
```

Replicate both structures exactly as their own distinct shapes — don't normalize
Epvodafone into the Debit/Credit layout the other two use; the source file deliberately
doesn't.

**Genuinely open, not guessed at:** how Opening/Closing Balance get *entered* each day
(manual typed input each morning, auto-carried from yesterday's Closing, or something
else) isn't determinable from a single day's file — both cells are just hardcoded numbers
in this snapshot. This is Open Question 11.1.

---

## 3. Flag Taxonomy

Seven flag types, each traced to a real formula or a real confirmed example — nothing
invented beyond what's evidenced:

| Flag | Meaning | Applies to | Source |
|---|---|---|---|
| `STATUS_MISMATCH` | Matched transaction; Interpay's status disagrees with the counterparty's own independent status | Interpush, EP Remit, EP Voda, TCS, AR | **[FORMULA]** e.g. `Reconciliation!E24`: TCS says failed (999), Interpay says success |
| `AMOUNT_MISMATCH` | Matched transaction; amounts disagree (via the `From-amount + Interpay-amount ≠ 0` diff pattern) | Interpush, EP Remit, EP Voda only | **[FORMULA]** the `BB`/`N`-column diff pattern in the real file |
| `MISSING_IN_INTERPAY` | Present in a counterparty file (and not an internal transfer), no matching Interpay record at all | All six active counterparties | **[FORMULA]** the `#N/A`-on-lookup pattern, e.g. `Reconciliation!C9` |
| `MISSING_IN_COUNTERPARTY` | Interpay routed a transaction to this OVA/counterparty, but it's absent from that counterparty's file | All six | **[FORMULA]**, anticipated but never wired up in the source file (row labels like `Reconciliation!B10`, `B18` exist with no formula). Recommend implementing — see 11.2. |
| `DUPLICATE` | Same reference/transaction ID appears more than once within one counterparty's own file | All six | **[DATA]** confirmed real example, Sheet1 rows 2–3 (same `Reference`, same amount, twice), remarked "Duplicates" by an RA reviewer |
| `BALANCE_VARIANCE` | For the 3 OVAs: Closing Balance ≠ Opening Balance + movement total | Interpush OVA, EPREMIT OVA, Epvodafone | **[FORMULA]** `SUMMARY!E12`, `E23`, `C36` |
| `CONTROL_TOTAL_MISMATCH` | Aggregate: sum of all Interpay-side totals ≠ sum of all counterparty-side totals | Whole run | **[FORMULA]** `Reconciliation!C40`/`E40` |

**Deliberately not implemented — date is not a comparison field.** Your original
description mentioned "same date" as part of what triggers a flag, but no formula in the
real file ever compares dates between Interpay and a counterparty — transaction ID alone
is the join key everywhere, with no date qualifier in any lookup criterion. Per "if it
isn't in the file, don't include it," date is used only as the natural scope of a single
day's run (why transaction IDs are trustworthy as a unique key *within* one day), not as
its own flaggable field. Said plainly here so it's a decision, not a silent drop.

**Sheet1 also surfaced a real recurring pattern this taxonomy deliberately does *not*
auto-classify:** several examples were remarked "Overnight transfer" / "Next day
transaction" / "Featured in previous day transaction" — cases where an unmatched
transaction later turned out to just be a timing gap across the midnight boundary, not a
genuine discrepancy. These remarks look like something an RA reviewer added by hand after
the fact, not something a formula computed. **Recommendation:** the engine raises
`MISSING_IN_INTERPAY` uniformly and provides a free-text `remarks` field per flagged row
for RA staff to annotate (matching the exact pattern seen in Sheet1) — it does not attempt
to auto-detect "this is probably just an overnight timing gap." Flagged in Section 11 in
case you'd rather the engine attempt that classification automatically.

---

## 4. Output Report Structure

### 4.1 Per-source sheets

One sheet per active counterparty (Interpush, EP Remit, GHIPSS, TCS, AR, EP Voda-cashout),
same columns as the source export, plus a `flag` column and a `remarks` column per matched
row (mirroring the real file's own `REMARKS`/`Remark` columns seen throughout).

### 4.2 Reconciliation summary sheet — control totals

Replicates the `Reconciliation` sheet's structure exactly: per-source "Interpay-side total"
vs "counterparty-side total" rows, a grand `TOTAL` row, and a `DIFFERENCE` row that should
net to zero. A nonzero grand-total difference is itself the top-level, first-thing-you-see
signal that something is wrong with the day's reconciliation as a whole.

### 4.3 SUMMARY sheet — OVA balances

Replicates Section 2.8's structure exactly, per OVA, ending in each OVA's `Variance` row.

### 4.4 Sign-off block

The real file ends with `PREPARED BY / CHECKED BY / APPROVED BY` + `SIGNATURE` rows — a
manual sign-off step already part of the business process, matching the platform's
"human-in-the-loop approvals where necessary" principle. **This build reproduces those
labeled fields in the output** (static, for someone to fill in by hand or, later, via a
proper approval workflow) but does **not** build any workflow/approval *enforcement* —
that belongs to the PRD's dedicated Workflow Orchestration phase. Noted here so the field
exists and isn't lost, without scope-creeping into building approval routing now.

### 4.5 Live formulas vs. computed values — recommendation, flagged for confirmation

**Recommended: static computed values, not live recalculating Excel formulas**, in the
generated output. Reasoning:

- You were explicit that flagging must happen deterministically in Python *before* the
  file is even generated — the output is a report of already-computed results, not a
  live spreadsheet users edit and expect to recalculate.
- Some of these sheets are large (GHIPSS: 9,000+ rows, Interpay: 36,000+ rows). Whole-column
  `XLOOKUP` formulas across sheets this size are already sluggish in Excel itself; writing
  that same pattern into a freshly generated file compounds the fragility for no benefit,
  since the values were already correctly computed once in Python.
- The output still **visually mirrors** the template's exact sheet names and columns, so
  it's immediately familiar to RA staff — only the mechanism (Python-computed vs.
  Excel-recalculated) changes, not the shape.

If you'd rather the output contain live, editable formulas instead (e.g., so RA staff can
manually adjust a value and watch dependent cells update), say so — it's a real
architectural fork, not a detail, and Section 11.4 tracks it as open.

---

## 5. File Ingestion Architecture

### 5.1 What actually gets uploaded, day to day

The file inspected in this plan is the *combined, already-cross-referenced* workbook — it
represents the shape of the **output**, not the raw inputs. In production, RA staff drop
**separate per-source export files** into a folder (an Interpay extract, a GHIPSS extract,
etc.), and the system combines + reconciles them into one workbook shaped like this sample.

### 5.2 Watch pattern

Adapting the same watch-folder pattern used elsewhere in this project (initial scan on
startup, then continuous watching — `watchdog` in Python):

```
App starts
   │
   ▼
Scan the incoming folder once
   │
   ▼
For today's date, which of the 6 expected sources are present?
   │
   ▼
Start continuous file watcher (new file created / modified)
   │
   ▼
On each new/changed file: identify its source, stage it
   │
   ▼
Once all 6 expected sources for a date are staged (or a manual
"run now" trigger fires — see 5.4): run the reconciliation engine
   │
   ▼
Generate the output workbook; mark input files as processed
```

### 5.3 Identifying which source a dropped file is — open question

Filename substring matching (`"interpay"` in the filename → Interpay, etc.) is the obvious
first idea, but `"ar"` alone is far too short/fragile a pattern to match filenames safely.
**Recommendation:** an explicit, admin-editable mapping of filename patterns → source key
(e.g. a small config table), not hardcoded substring guesses — confirm actual filename
conventions RA staff currently use before hardcoding anything. Section 11.5.

### 5.4 Auto-run vs. manual trigger — recommendation

Hybrid: auto-run once all 6 expected sources for a date are staged (matches your original
"it should detect the new files and reconcile" description), **plus** an explicit
`POST /revenue-assurance/reconciliation/run` endpoint (RBAC-gated) so RA staff can force a
run on a partial set, or re-run after a correction, without waiting on file-detection
timing. Treat a source with zero files for a date as "0 transactions from that source" for
that day's run rather than blocking the whole reconciliation — matches what was observed
with EP Remit in this file (genuinely zero rows some days, and the file still reconciles).

---

## 6. Repo Structure — Additions

```
app/
├── revenue_assurance/
│   ├── ingestion/
│   │   ├── watcher.py           # folder watcher (watchdog), initial scan + continuous
│   │   ├── source_detector.py   # filename-pattern -> source-key mapping (config-driven)
│   │   └── parsers/
│   │       ├── interpay.py      # per-source column mapping + type coercion
│   │       ├── interpush.py
│   │       ├── ep_remit.py
│   │       ├── ghipss.py
│   │       ├── tcs.py
│   │       ├── ar_airteltigo.py
│   │       └── ep_voda.py
│   ├── matching/
│   │   ├── join_keys.py         # Section 2.1's table, as code
│   │   ├── internal_transfer_rules.py  # Section 2.3 / 2.4 exclusion lists
│   │   └── engine.py            # core matcher: per counterparty, produce match/no-match + flags
│   ├── flags.py                 # the 7 flag types (Section 3) as an enum + flag records
│   ├── balances.py              # Section 2.8 OVA balance reconciliation
│   ├── report_builder.py        # writes the output workbook (Section 4)
│   └── schemas.py                # Pydantic models: RunResult, FlaggedTransaction, etc.
├── api/v1/
│   └── revenue_assurance.py     # POST .../run, GET .../runs/{id}, GET .../runs/{id}/report
tests/
├── unit/
│   ├── test_join_keys.py
│   ├── test_internal_transfer_rules.py
│   ├── test_flag_taxonomy.py         # one test per flag type, using real-file-derived fixtures
│   └── test_balance_reconciliation.py
└── integration/
    ├── test_ingestion_watcher.py
    └── test_reconciliation_run_endpoint.py
```

---

## 7. Component Build Notes

- **Date parsing needs real normalization work.** The six sources use at least four
  different date formats in this file alone: Interpay (`25/02/2026 11:59:47PM`, DD/MM/YYYY
  12-hour), GHIPSS/TCS (`2026-08-10 23:59:53.0`, ISO-ish), AR (native Excel datetime), EP
  Voda (`10/08/2026 23:50:01`, DD/MM/YYYY 24-hour). Build one shared parser per source, not
  a single "smart" parser that guesses format — guessing across four different real formats
  is exactly the kind of thing that silently mis-parses a date eventually.
- **Every parser should be defensive about the header quirks already found**: EP Remit's
  `ternal id` typo, Interpay's blank-named column `U`, ACCESS's unlabeled join column `D`.
  Reproduce these as data facts, don't "fix" the source files' own header names.
- **The internal-transfer exclusion lists (2.3, 2.4) and the TCS/AR status-code maps (2.5)
  should be simple, reviewable config**, not buried in matching logic — they're the parts
  of this system most likely to need a small addition later (a new internal float-account
  name, a new EP Voda Reason Type) without touching the matching engine itself.

---

## 8. RBAC Integration (Reusing Phase 2, Not Rebuilding Auth)

| Action | Permission required |
|---|---|
| Trigger a reconciliation run, view run status/results | `revenue_assurance.read` or `revenue_assurance.analyze` |
| Download/generate the output workbook | `revenue_assurance.generate_reports` |
| Any future email distribution of the report | `revenue_assurance.send_email` |

These three keys already exist in the Phase 2 permission catalog and are already granted to
the seeded "Revenue Assurance Manager" starter role — no new permission catalog entries or
migrations needed for this feature.

---

## 9. Testing Requirements

- **Unit**: each join-key rule (2.1); each internal-transfer exclusion rule (2.3, 2.4),
  using the exact real rows found in this file as fixtures (row 79's BluPay→Interpush OVA
  transfer, the four `To name = Interpush OVA` rows, the confirmed EP Voda "Funds
  Transfer" example from Sheet1); TCS 100/999 → FAILED; AR TS/TF; GHIPSS's presence-only
  behavior (assert it never produces a `STATUS_MISMATCH`); each of the 7 flag types,
  produced from a small synthetic dataset built to trigger it deliberately.
- **Integration**: a full run against a small multi-source fixture set (built from this
  real file's actual rows, trimmed down) produces the exact same control-total numbers the
  real `Reconciliation` and `SUMMARY` sheets show for this date — this is the strongest
  possible correctness check, since it's asserting against real, known-correct numbers
  rather than invented expected values.
- **Edge cases explicitly tested**: a source with zero files for a run (EP Remit's
  real-world case), a duplicate reference within one source, a transaction present in a
  counterparty but excluded as an internal transfer (must never become a
  `MISSING_IN_INTERPAY` flag).

---

## 10. Definition of Done

- [ ] Folder watcher detects new source files, identifies which source each belongs to,
      and triggers a run once all 6 active sources are staged for a date (or on manual
      trigger).
- [ ] All 6 active counterparties matched against Interpay using the correct per-source
      join key from Section 2.1 (AR's Ref-Number-not-System-Trans-ID key specifically
      verified).
- [ ] GHIPSS never produces a `STATUS_MISMATCH` or `AMOUNT_MISMATCH` (presence-only,
      per 2.2).
- [ ] Interpush/EP Remit/EP Voda internal transfers correctly excluded via the confirmed
      `To name` / `Reason Type` rules (2.3, 2.4) before any Interpay matching is attempted.
- [ ] TCS 100/999 and AR TS/TF decoded correctly (2.5).
- [ ] All 7 flag types (Section 3) implemented and unit-tested against real-file-derived
      fixtures.
- [ ] Output workbook mirrors the template's sheet names/structure (4.1–4.4), including
      the sign-off block.
- [ ] A test run against real, trimmed fixture data reproduces the actual
      `Reconciliation`/`SUMMARY` sheet totals from this file.
- [ ] Every endpoint gated by the correct `revenue_assurance.*` permission (Section 8).
- [ ] ACCESS sheet excluded from processing entirely, per 2.7 (pending your confirmation).

---

## 11. Open Questions — Ask Before Building

1. **OVA Opening/Closing balance entry mechanics.** Manually typed in each day by an
   admin/RA staff member, auto-carried from yesterday's Closing, or something else? Not
   determinable from a single day's snapshot (Section 2.8).
2. **Should `MISSING_IN_COUNTERPARTY` (the reverse-direction check) actually be built?**
   The source file's own row labels (`Reconciliation!B10`, `B18`, `B19`) anticipate it but
   never wired up a formula. Recommend building it (it's a natural, low-risk complement to
   the existing checks), but flagging since it goes beyond a literally-working formula.
3. **Should `DUPLICATE` detection within EP Voda extend to duplicate *Interpay references*
   appearing across multiple EP Voda rows** (`Reconciliation!B29`'s anticipated-but-never-
   implemented check), in addition to duplicate rows within EP Voda itself (which Sheet1
   directly confirms as real)?
4. **Live Excel formulas vs. static computed values in the output** (Section 4.5) — this
   plan recommends static values; confirm or override.
5. **Filename → source-key mapping convention** (Section 5.3) — what do RA staff's actual
   export filenames look like today? Needed before hardcoding any pattern.
6. **Does EP Remit have its own internal-transfer pattern**, structurally identical to
   Interpush (same `From name`/`To name` columns)? Can't confirm from this file — EP Remit
   has zero real rows this particular day.
7. **Should "test transactions"** (`Reconciliation!B37`: *"Test transactions on Interpay
   both but n/a in ghipss"*) **be excluded from reconciliation entirely?** The row label
   exists in the file; nothing defines *how* a test transaction is identified (no `is_test`
   field, no naming convention found anywhere). Genuinely can't implement this without more
   information — needs a real answer, not a guess.
8. **Should the engine attempt automatic "overnight/cross-day timing gap" detection** for
   unmatched transactions near the midnight boundary (Section 3's closing note), or should
   `MISSING_IN_INTERPAY` always be raised uniformly with RA staff annotating by hand, as
   Sheet1's examples suggest currently happens?
9. **ACCESS sheet** (Section 2.7) — confirmed excluded, or should it be revisited with a
   real, non-broken ACCESS export?

---

## 12. Explicitly Out of Scope

- Any Claude/LLM involvement in matching or flagging (Rule 2, this stays pure deterministic
  logic).
- A natural later enhancement — the RA department agent answering natural-language
  questions about a completed run ("why was transaction X flagged?") — is a good fit for
  once real Claude API access + RAG land, but isn't part of this build.
- Approval-workflow *enforcement* around the sign-off block (Section 4.4) — the fields
  exist in the output; routing/enforcement belongs to the Workflow Orchestration phase.
- Finance and HR reconciliation/agent work — this plan is Revenue Assurance only, per your
  stated starting point.

---

## 13. Reference

- `CASHOUT_RECON_10_08_2026.xlsx` — the sole source of truth for every rule in this
  document (formulas, status codes, sheet structure, and the Sheet1/SUMMARY examples).
- PRD §5 (separation of AI reasoning from deterministic business logic), §9.1
  (Reconciliation Engine), §16 (audit logging — every flagged discrepancy should be logged
  the same way other business events are), §7.3 (RBAC enforcement points, reused as-is
  from Phase 2 per Section 8 of this document).
