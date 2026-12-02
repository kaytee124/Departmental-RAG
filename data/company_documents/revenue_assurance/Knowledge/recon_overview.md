# Revenue Assurance Knowledge

## Cashout reconciliation

Interpay is the master ledger. Counterparties are matched daily; unmatched rows become BAT exceptions.

## Report cadence

CASHOUT RECON workbooks are generated after Interpay and available counterparties are staged for the business date.

Each run produces exactly one workbook chosen at trigger time: CASHOUT RECON, Merchant & OVA **Summary** (midnight through generation time), or Merchant & OVA **Status update** (full business day). Matching and flags always run; Sheet1 carries the same exceptions. Both Summary and Status-update group by Merchant Name (OVA fixed at 32–41 / 33–42). BP mini-block uses template BLUPAY SUMIFS; the BP sheet stays headers-only until BluPay is staged. Opening balances are analyst inputs.

## Ask / Explain grounding

Run Ask free-form questions use a bounded tool-calling agent (Claude or Ollama) with tools for flag filters (including amount), workbook scans (customer name, identical groups, min amount), and RA policy search — citations come from tool results (`Sheet1!A12`, policy filenames). “Which/list flags…” still returns a Layer-1 table with no model. Explain remains a one-shot policy write-up. No fraud/risk scores.

Department Knowledge Ask (“What are the key policies I should know?”) lists indexed Knowledge titles via a catalog path, then answers specific policy questions from retrieved passages only.
