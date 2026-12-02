# Prior Case Write-ups (Anonymized)

## Case A — Late-posted Interpay transactions

Flag: MISSING_IN_INTERPAY (14 items, one counterparty, single business day).  
Finding: The counterparty posted on the business date while Interpay posted the same transactions at 00:30 the following day. All items matched on T+1.  
Outcome: Closed as timing difference. Policy reference: Unmatched Transaction Handling Section 2.1. Recommendation adopted: re-run reconciliation for the prior date when a large MISSING_IN_INTERPAY cluster appears for a single counterparty.

## Case B — Fee-related amount differences

Flag: AMOUNT_MISMATCH (recurring GHS 0.50 differences on one counterparty).  
Finding: The counterparty statement reported amounts net of a GHS 0.50 processing fee.  
Outcome: Closed as fee difference under Status and Amount Mismatch Policy Section 2.1. The fee schedule was added to the counterparty file.

## Case C — Counterparty double posting

Flag: DUPLICATE (6 items in a counterparty statement).  
Finding: The counterparty exported the same batch twice.  
Outcome: Corrected statement received; duplicates excluded from the control total under Duplicate and Control Total Policy Section 1.1.

## Case D — Leakage escalation

Flag: STATUS_MISMATCH (Interpay failed, counterparty success, 2 items).  
Finding: Payout executed by the counterparty on transactions Interpay had marked failed after a timeout.  
Outcome: Escalated same day to the RA Manager under Status and Amount Mismatch Policy Section 1.2; funds recovered from the counterparty; Engineering fixed the timeout handling. A fraud case was opened and closed as operational error.
