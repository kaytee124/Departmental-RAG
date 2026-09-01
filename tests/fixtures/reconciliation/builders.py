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
- MISSING_IN_COUNTERPARTY: 2 (Interpay 9003 -> interpush; 9008 "Airtel" -> ghipss)
- DUPLICATE: 1            (Interpush key 9010 twice)
- CONTROL_TOTAL_MISMATCH: 1 (C40 = 90, deliberately unbalanced)

Reconciliation line items (template cells):
C5=420 E8=170 C9=0 G10=75 E13=0 C14=0 E17=15 G18=40 C20=0 E23=25 E24=15
E27=45 C28=0 G30=0 G31=0 E34=60 E38=0 C39=420 E39=330 C40=90 E40=-90
"""

from __future__ import annotations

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
    ["R1", 9001, _IP_DATE, "Paid", "SUCCESS", 100.00, "Interpush"],
    ["R2", 9002, _IP_DATE, "Paid", "SUCCESS", 50.00, "Interpush"],
    # No Interpush row for 9003 -> MISSING_IN_COUNTERPARTY + G10.
    ["R3", 9003, _IP_DATE, "Paid", "SUCCESS", 75.00, "Interpush"],
    # FAILED here vs Completed at Voda -> STATUS_MISMATCH (and excluded from C5).
    ["R4", 9004, _IP_DATE, "Paid", "FAILED", 20.00, "Ep Vodafone"],
    ["R5", 9005, _IP_DATE, "Paid", "SUCCESS", 30.00, "Ep Vodafone"],
    ["R6", 9006, _IP_DATE, "Paid", "SUCCESS", 10.00, "GHIPSS"],
    ["R7", 9007, _IP_DATE, "Paid", "SUCCESS", 15.00, "TCS"],
    # "Airtel" routes to GHIPSS via the OVA map; no GHIPSS row -> G18.
    ["R8", 9008, _IP_DATE, "Paid", "SUCCESS", 40.00, "Airtel"],
    ["R9", 9009, _IP_DATE, "Paid", "SUCCESS", 60.00, "AirtelTigo"],
    ["R10", 9010, _IP_DATE, "Paid", "SUCCESS", 10.00, "Interpush"],
    # Un-Paid + CONFLICT AT GATEWAY joins C5 via the template's second SUMIFS.
    ["R11", 9011, _IP_DATE, "Un-Paid", "CONFLICT AT GATEWAY", 5.00, "GHIPSS"],
    ["R12", 9012, _IP_DATE, "Paid", "SUCCESS", 25.00, "TCS"],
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
    [901, "cashout", 9004, "Completed", -20.00, "Organisation Payment to Customer Via API"],
    [902, "cashout", 9005, "Completed", -25.00, "Organisation Payment to Customer Via API"],
    # Internal working-account movement; Reference is literally "Account".
    [
        903,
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
    "G18": 40.0,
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

_FIXTURES: dict[str, tuple[str, list[Any], list[list[Any]]]] = {
    "interpay": (f"interpay_{BUSINESS_DATE_TOKEN}.xlsx", INTERPAY_HEADERS, INTERPAY_ROWS),
    "interpush": (f"interpush_{BUSINESS_DATE_TOKEN}.xlsx", INTERPUSH_HEADERS, INTERPUSH_ROWS),
    "ep_remit": (f"ep_remit_{BUSINESS_DATE_TOKEN}.xlsx", EP_REMIT_HEADERS, EP_REMIT_ROWS),
    "ghipss": (f"ghipss_{BUSINESS_DATE_TOKEN}.xlsx", GHIPSS_HEADERS, GHIPSS_ROWS),
    "tcs": (f"tcs_{BUSINESS_DATE_TOKEN}.xlsx", TCS_HEADERS, TCS_ROWS),
    "ar_airteltigo": (f"ar_export_{BUSINESS_DATE_TOKEN}.xlsx", AR_HEADERS, AR_ROWS),
    "ep_voda": (f"epvoda_{BUSINESS_DATE_TOKEN}.xlsx", EP_VODA_HEADERS, EP_VODA_ROWS),
}


def write_xlsx(path: Path, headers: list[Any], rows: list[list[Any]]) -> Path:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    return path


def write_fixture_set(incoming_dir: Path, *, omit: frozenset[str] = frozenset()) -> dict[str, Path]:
    """Write the synthetic export files into an incoming folder."""
    written: dict[str, Path] = {}
    for source_key, (filename, headers, rows) in _FIXTURES.items():
        if source_key in omit:
            continue
        written[source_key] = write_xlsx(incoming_dir / filename, headers, rows)
    return written
