# Fraud and Anomaly Investigation Guide

## 1. When to open a case

Open a fraud investigation case when any of the following occur:

- A MISSING_IN_INTERPAY item remains unresolved after 5 business days.
- A STATUS_MISMATCH shows Interpay failed with counterparty success (potential leakage).
- The same counterparty shows repeated unexplained amount differences across three or more consecutive business days.
- A pattern of duplicates in Interpay cannot be explained by Engineering.

## 2. Case steps

1. Record the case with the run ID, flag type, transaction key, and amounts from the reconciliation workbook.
2. Preserve evidence: the staged source files, the generated workbook, and any counterparty correspondence.
3. Request transaction traces from the counterparty in writing.
4. Review the customer and merchant history for the affected references.
5. Document findings and recommend one of: close as operational error, recover funds, or escalate to Compliance.

## 3. Communication rules

- All external communication to counterparties is drafted by the analyst and approved by the RA Manager before sending.
- The platform may draft communications but never sends them automatically.
- Customer-facing communication is handled by Customer Care, not Revenue Assurance.

## 4. What the platform does not do

The platform does not assign a fraud probability or risk score. Every flag is a deterministic rule outcome, and the explanation layer only interprets flags against this guide and the reconciliation policies.
