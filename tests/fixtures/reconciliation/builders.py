"""Synthetic reconciliation fixtures shaped like the real exports.

Real-file shapes reproduced on purpose:
- Interpush's join key lives in an UNNAMED column C (None header) holding the
  bare id; ``External id`` carries the same id behind a ``br`` prefix.
- Counterparty amounts are NEGATIVE on Interpush / EP Remit / EP Voda
  (sum-to-zero rule against positive Interpay Net To Customer).
- GHIPSS amount header is ``Transaction Amount``; AR's is ``approved_value``.
- TCS Final Action Code ``0`` = success, ``100``/``999`` = failed.
- Interpay carries ``Is Paid`` (Paid / Un-Paid) and raw statuses SUCCESS /
  FAILED / CONFLICT AT GATEWAY; filenames use the real dot-date form.

Designed outcomes for the full set:
- STATUS_MISMATCH: 2      (EP Voda 9004 Completed vs Interpay FAILED; TCS 9007 code 999)
- AMOUNT_MISMATCH: 1      (EP Voda 9005: -25 + 30 = 5, not 0)
- MISSING_IN_INTERPAY: 3  (GHIPSS 7777; TCS 6666; AR ROLLBACK RB1 — MERCHPAY must NOT add one)
- MISSING_IN_COUNTERPARTY: 2 (Interpay 9003 -> interpush; 9008 "Airtel" -> ar_airteltigo)
- DUPLICATE: 1            (Interpush key 9010 twice)
- CONTROL_TOTAL_MISMATCH: 1 (C40 = 90, deliberately unbalanced)

Reconciliation line items (template cells):
C5=420 E8=170 C9=0 G10=75 E13=0 C14=0 E17=15 G18=0 C20=0 E23=25 E24=15
E27=45 C28=0 G30=0 G31=0 E34=60 E38=0 C39=420 E39=330 C40=90 E40=-90
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from openpyxl import Workbook

BUSINESS_DATE_TOKEN = "10.08.2026"  # real workbook dot-date form

INTERPAY_HEADERS: list[Any] = [
    "Interpay Ref Number",
    "System Trans ID",
    "Transaction Date",
    "Is Paid",
    "Status",
    "Net To Customer",
    "OVA Name",
    "Merchant Name",
    "Amount Fcy",
]
# None at position 3 = the real export's unnamed join-key column C.
INTERPUSH_HEADERS: list[Any] = [
    "Id",
    "External id",
    None,
    "Date",
    "Status",
    "Type",
    "From name",
    "To name",
    "Amount",
]
EP_REMIT_HEADERS: list[Any] = [
    "Id",
    "External id",
    "ternal id",  # literally misspelled in the source export
    "Date",
    "Status",
    "Type",
    "Provider category",
    "Amount",
]
GHIPSS_HEADERS: list[Any] = [
    "Reference",
    "Institution Code",
    "Institution Name",
    "Transaction Amount",
    "Transaction Date",
]
TCS_HEADERS: list[Any] = [
    "Reference Number",
    "Sender Institution",
    "Amount",
    "Final Action Code",
    "Date/Time",
]
AR_HEADERS: list[Any] = [
    "account_id",
    "TRANSFER_DATE",
    "approved_value",
    "service_type",
    "transfer_Status",
    "EXT_TXN_NUMBER",
]
EP_VODA_HEADERS: list[Any] = [
    "Receipt No.",
    "Completion Time",
    "Initiation Time",
    "Details",
    "Reference",
    "Transaction Status",
    "Withdrawn",
    "Reason Type",
]

_IP_DATE = "10/08/2026 11:59:47PM"
_PUSH_DATE = "10/08/2026 21:00:00"
_GHIPSS_DATE = "2026-08-10 23:59:53.0"
_VODA_DATE = "10/08/2026 23:50:01"

INTERPAY_ROWS: list[list[Any]] = [
    # Merchant Name differs from OVA Name so Merchant Name grouping is testable.
    ["R1", 9001, _IP_DATE, "Paid", "SUCCESS", 100.00, "Interpush", "Alpha Merchant", 100.00],
    ["R2", 9002, _IP_DATE, "Paid", "SUCCESS", 50.00, "Interpush", "Alpha Merchant", 50.00],
    # No Interpush row for 9003 -> MISSING_IN_COUNTERPARTY + G10.
    ["R3", 9003, _IP_DATE, "Paid", "SUCCESS", 75.00, "Interpush", "Beta Merchant", 75.00],
    # FAILED here vs Completed at Voda -> STATUS_MISMATCH (and excluded from C5).
    ["R4", 9004, _IP_DATE, "Paid", "FAILED", 20.00, "Ep Vodafone", "Voda Merchant", 20.00],
    ["R5", 9005, _IP_DATE, "Paid", "SUCCESS", 30.00, "Ep Vodafone", "Voda Merchant", 30.00],
    ["R6", 9006, _IP_DATE, "Paid", "SUCCESS", 10.00, "GHIPSS", "Bank Merchant", 10.00],
    ["R7", 9007, _IP_DATE, "Paid", "SUCCESS", 15.00, "TCS", "Bank Merchant", 15.00],
    # "Airtel" routes to AR via the OVA map; no AR row keyed R8 -> MISSING_IN_COUNTERPARTY
    # (AR has no G-line, so nothing lands in G18).
    ["R8", 9008, _IP_DATE, "Paid", "SUCCESS", 40.00, "Airtel", "Airtel Merchant", 40.00],
    ["R9", 9009, _IP_DATE, "Paid", "SUCCESS", 60.00, "AirtelTigo", "Airtel Merchant", 60.00],
    ["R10", 9010, _IP_DATE, "Paid", "SUCCESS", 10.00, "Interpush", "Alpha Merchant", 10.00],
    # Un-Paid + CONFLICT AT GATEWAY joins C5 via the template's second SUMIFS.
    [
        "R11",
        9011,
        _IP_DATE,
        "Un-Paid",
        "CONFLICT AT GATEWAY",
        5.00,
        "GHIPSS",
        "Bank Merchant",
        5.00,
    ],
    ["R12", 9012, _IP_DATE, "Paid", "SUCCESS", 25.00, "TCS", "Bank Merchant", 25.00],
]

INTERPUSH_ROWS: list[list[Any]] = [
    [1, "br9001", 9001, _PUSH_DATE, "Successful", "Transfer", "Interpush OVA", "JOHN DOE", -100.00],
    # Blank key column -> parser falls back to External id with "br" stripped.
    [2, "br9002", None, _PUSH_DATE, "Successful", "Transfer", "Interpush OVA", "JANE ROE", -50.00],
    # Internal float top-up (To name) — positive amount, excluded from matching.
    [3, "br8888", 8888, _PUSH_DATE, "Successful", "Transfer", "MERCHANT X", "Blupay", 999.00],
    # Same key twice -> DUPLICATE (both rows still match Interpay 9010).
    [4, "br9010", 9010, _PUSH_DATE, "Successful", "Transfer", "Interpush OVA", "ALICE", -10.00],
    [5, "br9010", 9010, _PUSH_DATE, "Successful", "Transfer", "Interpush OVA", "ALICE", -10.00],
]

EP_REMIT_ROWS: list[list[Any]] = []  # zero transactions on the inspected day

GHIPSS_ROWS: list[list[Any]] = [
    [9006, "300591", "MTN", 10.00, _GHIPSS_DATE],
    # Matched to the Un-Paid CONFLICT AT GATEWAY Interpay row -> still in E17.
    [9011, "300591", "MTN", 5.00, _GHIPSS_DATE],
    [7777, "300591", "MTN", 3.00, _GHIPSS_DATE],  # not in Interpay — sheet/Sheet1 only, not C20
]

TCS_ROWS: list[list[Any]] = [
    [9007, "GCB", 15.00, 999, _GHIPSS_DATE],  # failed code, success in IP -> E24
    [9012, "GCB", 25.00, 0, _GHIPSS_DATE],  # 0 = success -> E23
    [6666, "GCB", 8.00, 100, _GHIPSS_DATE],  # not in Interpay
]

AR_ROWS: list[list[Any]] = [
    # Uppercase CASHIN exercises the case-insensitive E34 filter; keys off R9.
    [555, _GHIPSS_DATE, 60.00, "CASHIN", "TS", "R9"],
    # Non-MERCHPAY types stay on the AR sheet; unmatched -> MISSING_IN_INTERPAY.
    [556, _GHIPSS_DATE, 6.00, "ROLLBACK", "TS", "RB1"],
    # MERCHPAY is excluded from the sheet and from matching.
    [557, _GHIPSS_DATE, 0, "MERCHPAY", "TS", "MP1"],
]

EP_VODA_ROWS: list[list[Any]] = [
    [
        901,
        _VODA_DATE,
        _VODA_DATE,
        "cashout",
        9004,
        "Completed",
        -20.00,
        "Organisation Payment to Customer Via API",
    ],
    [
        902,
        _VODA_DATE,
        _VODA_DATE,
        "cashout",
        9005,
        "Completed",
        -25.00,
        "Organisation Payment to Customer Via API",
    ],
    # Internal working-account movement; Reference is literally "Account".
    [
        903,
        _VODA_DATE,
        _VODA_DATE,
        "transfer",
        "Account",
        "Completed",
        -5.00,
        "Funds Transfer from Working Account to Utility",
    ],
]

EXPECTED_FLAGS_SUMMARY: dict[str, int] = {
    "STATUS_MISMATCH": 2,
    "AMOUNT_MISMATCH": 1,
    "MISSING_IN_INTERPAY": 3,
    "MISSING_IN_COUNTERPARTY": 2,
    "DUPLICATE": 1,
    "CONTROL_TOTAL_MISMATCH": 1,
    "CONFLICT_AT_GATEWAY": 0,  # weekly-only flag; the runner reports every type
}

# Template-cell values the synthetic set must reconcile to (see module docstring).
EXPECTED_RECON_CELLS: dict[str, float] = {
    "C5": 420.0,
    "E8": 170.0,
    "C9": 0.0,
    "G10": 75.0,
    "E13": 0.0,
    "C14": 0.0,
    "E17": 15.0,
    "G18": 0.0,
    "C20": 0.0,
    "E23": 25.0,
    "E24": 15.0,
    "E27": 45.0,
    "C28": 0.0,
    "G30": 0.0,
    "G31": 0.0,
    "E34": 60.0,
    "E38": 0.0,
    "C39": 420.0,
    "E39": 330.0,
    "C40": 90.0,
    "E40": -90.0,
}

# Weekly rule: GHIPSS counts success only. Interpay 9011 (Un-Paid / CONFLICT AT GATEWAY,
# OVA GHIPSS, 5.00) leaves C5 and GHIPSS 9011 leaves E17; the GHIPSS row is filed on
# Sheet1 as CONFLICT_AT_GATEWAY instead. Everything else is unchanged.
EXPECTED_WEEKLY_RECON_CELLS: dict[str, float] = {
    **EXPECTED_RECON_CELLS,
    "C5": 415.0,
    "E17": 10.0,
    "C39": 415.0,
    "E39": 325.0,
}
EXPECTED_WEEKLY_FLAGS_SUMMARY: dict[str, int] = {
    **EXPECTED_FLAGS_SUMMARY,
    "CONFLICT_AT_GATEWAY": 1,
}

_FIXTURES: dict[str, tuple[str, list[Any], list[list[Any]]]] = {
    "interpay": (f"interpay_{BUSINESS_DATE_TOKEN}.xlsx", INTERPAY_HEADERS, INTERPAY_ROWS),
    "interpush": (f"interpush_{BUSINESS_DATE_TOKEN}.xlsx", INTERPUSH_HEADERS, INTERPUSH_ROWS),
    "ep_remit": (f"ep_remit_{BUSINESS_DATE_TOKEN}.xlsx", EP_REMIT_HEADERS, EP_REMIT_ROWS),
    "ghipss": (f"ghipss_{BUSINESS_DATE_TOKEN}.xlsx", GHIPSS_HEADERS, GHIPSS_ROWS),
    "tcs": (f"tcs_{BUSINESS_DATE_TOKEN}.xlsx", TCS_HEADERS, TCS_ROWS),
    "ar_airteltigo": (f"ar_export_{BUSINESS_DATE_TOKEN}.xlsx", AR_HEADERS, AR_ROWS),
    "ep_voda": (f"epvoda_{BUSINESS_DATE_TOKEN}.xlsx", EP_VODA_HEADERS, EP_VODA_ROWS),
}


# --- November 2026 export shapes (same transactions, renamed/shifted columns) ---
# Interpush CSV gained a SECOND unnamed column (C = bare id, D = empty) ahead of Date,
# and dates dropped their seconds. GHIPSS renamed Institution Code/Name -> FI Code/Name,
# Transaction Amount -> Amount (text with thousands separators), and added
# Txn Type / Action Code / Action Code Desc. Same designed outcomes as the August set.
NOV_TOKEN = "20261105"
NOV_INTERPUSH_HEADERS: list[Any] = [
    "Id",
    "External id",
    None,
    None,
    "Date",
    "Status",
    "Type",
    "From name",
    "To name",
    "Amount",
    "Currency",
]
NOV_INTERPUSH_ROWS: list[list[Any]] = [
    [row[0], row[1], row[2], None, "05/11/2026 19:59", *row[4:], "GHS"] for row in INTERPUSH_ROWS
]
NOV_GHIPSS_HEADERS: list[Any] = [
    "Reference",
    "FI Code",
    "FI Name",
    "Txn Type",
    "Src Account Number",
    "Dest Account Number",
    "Action Code",
    "Action Code Desc",
    "Amount",
    "Transaction Date",
]
NOV_GHIPSS_ROWS: list[list[Any]] = [
    [
        f"{ref:012d}",
        code,
        name,
        "GIP",
        "0240222539911",
        "0531404180",
        "000",
        "Approved",
        f"{amount:,.2f}",
        "2026-11-05 20:00:58.0",
    ]
    for ref, code, name, amount, _ in GHIPSS_ROWS
]

# AR (AirtelTigo) CHANNEL_DOMAIN_TRANSACTION_REPORT: five preamble rows above the
# header, renamed columns, "Cash in" / "Merchant Payment" / "RollBack" type spellings.
# Same three transactions as AR_ROWS (Reference Number = EXT_TXN_NUMBER).
NOV_AR_PREAMBLE: list[list[Any]] = [
    ["CHANNEL_DOMAIN_TRANSACTION_REPORT"],
    ["Selection Criteria"],
    ["From Date", "2026-11-05 00:00:00"],
    ["To Date", "2026-11-05 23:59:59"],
    [],
]
NOV_AR_HEADERS: list[Any] = [
    "Record No",
    "Transaction Id",
    "Reference Number",
    "Transaction Date & Time",
    "Source Name",
    "Source Mobile Number",
    "Destination Name",
    "Destination Mobile Number",
    "Destination Category",
    "Transaction Type",
    "Transaction Status",
    "Transaction Amount (GHC.)",
    "E-levy Charge",
]
_NOV_AR_TYPES = {"CASHIN": "Cash in", "ROLLBACK": "RollBack", "MERCHPAY": "Merchant Payment"}
NOV_AR_ROWS: list[list[Any]] = [
    [
        idx + 1,
        f"TXN{account}",
        ext_ref,
        "2026-11-05 20:01:02",
        "EP CASHOUT",
        str(account),
        "CUSTOMER",
        "0241234567",
        "Subscriber",
        _NOV_AR_TYPES[service],
        status,
        amount,
        0,
    ]
    for idx, (account, _date, amount, service, status, ext_ref) in enumerate(AR_ROWS)
]

# (filename, headers, rows[, preamble rows written above the header])
_NOV_FIXTURES: dict[str, tuple[Any, ...]] = {
    **_FIXTURES,
    "interpush": ("Interpush 2026-11-05_2026-11-05.csv", NOV_INTERPUSH_HEADERS, NOV_INTERPUSH_ROWS),
    "ghipss": (f"GHIPPSS{NOV_TOKEN}_200253.xlsx", NOV_GHIPSS_HEADERS, NOV_GHIPSS_ROWS),
    "ar_airteltigo": (
        f"AR_EXPORT_{NOV_TOKEN}.xlsx",
        NOV_AR_HEADERS,
        NOV_AR_ROWS,
        NOV_AR_PREAMBLE,
    ),
}


def write_xlsx(
    path: Path,
    headers: list[Any],
    rows: list[list[Any]],
    *,
    preamble: list[list[Any]] | None = None,
) -> Path:
    workbook = Workbook()
    sheet = workbook.active
    for row in preamble or []:
        sheet.append(row)
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    return path


def write_csv(
    path: Path,
    headers: list[Any],
    rows: list[list[Any]],
    *,
    preamble: list[list[Any]] | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        for row in preamble or []:
            writer.writerow(["" if v is None else v for v in row])
        writer.writerow(["" if h is None else h for h in headers])
        for row in rows:
            writer.writerow(["" if v is None else v for v in row])
    return path


def _write_export(
    path: Path,
    headers: list[Any],
    rows: list[list[Any]],
    preamble: list[list[Any]] | None = None,
) -> Path:
    if path.suffix.lower() == ".csv":
        return write_csv(path, headers, rows, preamble=preamble)
    return write_xlsx(path, headers, rows, preamble=preamble)


def write_fixture_set(
    incoming_dir: Path,
    *,
    omit: frozenset[str] = frozenset(),
    layout: str = "2026-08",
) -> dict[str, Path]:
    """Write the synthetic export files into an incoming folder.

    ``layout="2026-11"`` writes the November export shapes (see NOV_* above).
    """
    fixtures = _NOV_FIXTURES if layout == "2026-11" else _FIXTURES
    written: dict[str, Path] = {}
    for source_key, spec in fixtures.items():
        if source_key in omit:
            continue
        filename, headers, rows = spec[0], spec[1], spec[2]
        preamble = spec[3] if len(spec) > 3 else None
        written[source_key] = _write_export(incoming_dir / filename, headers, rows, preamble)
    return written
