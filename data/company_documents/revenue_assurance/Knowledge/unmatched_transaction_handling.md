# Unmatched Transaction Handling Policy

## 1. Scope

Applies to the flags MISSING_IN_INTERPAY and MISSING_IN_COUNTERPARTY raised by the reconciliation engine.

## 2. Missing in Interpay (counterparty has the transaction, Interpay does not)

- Treat as a potential unrecorded cashout. This is the highest-priority unmatched case because funds may have left a counterparty without a corresponding Interpay entry.
- Section 2.1: Within 1 business day, confirm with Operations whether the Interpay transaction was late-posted.
- Section 2.2: If not late-posted within 2 business days, escalate to the counterparty with the transaction reference and amount and request a trace.
- Section 2.3: If unresolved after 5 business days, open a fraud investigation case (see Fraud Investigation Guide).

## 3. Missing in Counterparty (Interpay has the transaction, counterparty does not)

- Section 3.1: Confirm the transaction status in Interpay. A failed or reversed Interpay transaction legitimately has no counterparty record and may be closed with the remark "reversed/failed in Interpay".
- Section 3.2: For successful Interpay transactions absent from the counterparty statement, request the counterparty's next-day statement; counterparties may post on T+1.
- Section 3.3: Escalate to the counterparty within 2 business days if the transaction remains absent.

## 4. Recording

Every unmatched item retained past sign-off must carry a Remarks annotation containing the action taken, the owner, and the due date.

## 5. Tolerance

There is no amount tolerance for unmatched items: a transaction is either present in both sources or it is unmatched.
