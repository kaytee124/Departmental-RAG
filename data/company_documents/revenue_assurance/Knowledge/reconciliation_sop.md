# Reconciliation SOP — Daily Cashout Reconciliation

## 1. Purpose

This SOP governs the daily reconciliation of cashout transactions between the Interpay master ledger and each counterparty (OVA) statement. The deterministic reconciliation engine applies these rules; analysts interpret its flags against this document.

## 2. Source precedence

- Interpay is the master ledger. Where Interpay and a counterparty disagree, Interpay's record is the reference and the counterparty record is the item under review.
- Counterparty sources in scope: Interpush, EP Remit, GHIPSS, TCS, AR (AirtelTigo), EP Voda.
- GHIPSS is presence-only: it carries no independent status field, so GHIPSS rows are matched on presence and amount, never on status.

## 3. Daily procedure

1. Counterparty statements for the business date are staged in the incoming folder by 10:00.
2. The reconciliation engine runs (manual trigger or auto-run once the folder settles).
3. Internal transfers (Interpush OVA, Blupay, Emergent Remittance; EP Voda "funds transfer" reasons) are excluded before matching.
4. Transactions are matched on system transaction ID first, then on reference number.
5. Exactly one workbook is generated per run (Cashout recon, Summary as-of, or Status update full day). Matching and flags always run; Sheet1 carries the same exception pastes. BP/BluPay cells stay blank on OVA reports.
6. The RA analyst reviews every flag on the flags sheet the same business day.
7. The RA Manager signs off the workbook by 17:00 or records the reason for deferral.

## 4. Sign-off rules

- A run may be signed off with open flags only if each open flag has an annotation in the Remarks column.
- Control-total mismatches must be resolved or formally escalated before sign-off.
- Signed-off workbooks are retained for seven years (see Audit Procedures).

## 5. Rule versioning

Matching and flag rules are versioned. A rule change produces a new version; historical runs are never recomputed under a new version.
