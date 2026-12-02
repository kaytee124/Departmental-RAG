# Status and Amount Mismatch Policy

## 1. Status mismatch (STATUS_MISMATCH)

A status mismatch occurs when a transaction exists in both Interpay and a counterparty statement but the normalized statuses disagree (for example Interpay = success, counterparty = failed).

- Section 1.1: Interpay success / counterparty failed — the customer may have been debited without receiving funds. Raise with the counterparty within 1 business day and record the customer impact.
- Section 1.2: Interpay failed / counterparty success — potential leakage: funds paid out without a successful Interpay record. Escalate to the RA Manager the same day.
- Section 1.3: Status mismatches are never auto-closed. The analyst must document which system is correct and the corrective action.

## 2. Amount mismatch (AMOUNT_MISMATCH)

An amount mismatch occurs when a matched transaction has different amounts across the two sources.

- Section 2.1: Differences equal to a known fee or charge pattern may be annotated "fee difference" and closed after the fee schedule is confirmed.
- Section 2.2: Any other difference is treated as a discrepancy. Request the counterparty's transaction detail within 2 business days.
- Section 2.3: Cumulative unexplained amount differences above GHS 1,000 in a single run must be reported to the RA Manager before sign-off.

## 3. Date handling

Transaction date is not a comparison field. Date differences alone never create a flag; they are expected because counterparties post on different cut-offs.
