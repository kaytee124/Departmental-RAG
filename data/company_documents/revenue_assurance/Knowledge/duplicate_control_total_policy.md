# Duplicate and Control Total Policy

## 1. Duplicates (DUPLICATE)

A duplicate flag is raised when the same transaction key appears more than once within a single source.

- Section 1.1: Duplicates within a counterparty statement usually indicate a double posting by the counterparty. Request a corrected statement and do not count the duplicate toward the control total.
- Section 1.2: Duplicates within Interpay must be reported to Engineering the same day because they can indicate a retry defect.
- Section 1.3: A duplicate is closed only when the counterparty or Engineering confirms which record is authoritative.

## 2. Control totals (CONTROL_TOTAL_MISMATCH)

The Reconciliation sheet cross-checks aggregate totals per source against the Interpay totals.

- Section 2.1: A control-total mismatch means the per-transaction matching does not explain the aggregate difference. It is a blocking flag for sign-off.
- Section 2.2: First rule out internal transfers that were not excluded, then rule out partial file dumps (a missing counterparty file is treated as zero transactions).
- Section 2.3: If the mismatch persists, escalate to the RA Manager and attach the Reconciliation sheet to the escalation.

## 3. Prioritization

Analysts review flags in this order: CONTROL_TOTAL_MISMATCH, MISSING_IN_INTERPAY, STATUS_MISMATCH, AMOUNT_MISMATCH, MISSING_IN_COUNTERPARTY, DUPLICATE. Within a flag type, higher amounts are reviewed first. Prioritization is rule-based; no model score is used.
