# Audit Procedures and Evidence Retention

## 1. Evidence retained per run

For every reconciliation run the following are retained:

- The staged counterparty and Interpay source files (with file hashes).
- The generated workbook for the run (CASHOUT RECON, Merchant & OVA Summary, or Status update) including Sheet1 flags.
- The flag list with analyst remarks.
- The RA Manager sign-off record or deferral reason.

## 2. Retention period

Reconciliation evidence is retained for seven years in line with the company retention schedule.

## 3. Internal audit sampling

- Internal Audit samples at least five business days per quarter and re-performs the matching from source files.
- Any difference between the re-performed result and the stored workbook is an audit finding.
- Determinism requirement: the same input files and rule version must always produce the same output.

## 4. Analyst decisions

Analyst accept and override decisions on flags are recorded against each flag so that trends in override rates can be reviewed and so that labeled history exists if a future scoring model is ever considered.

## 5. Access

Reconciliation evidence is restricted to Revenue Assurance, Internal Audit, and Compliance. Other departments do not have access.
