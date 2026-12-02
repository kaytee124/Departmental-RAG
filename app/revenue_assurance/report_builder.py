"""Output workbook builder — mirrors the analyst CASHOUT RECON template, live.

Sheets, in the real file's order (ACCESS excluded, no SUMMARY sheet):
Interpay, Interpush, EP Remit, GHIPSS, TCS, AR, "EP Voda- cashout ",
"Reconciliation " (both trailing spaces are the template's own), then Sheet1
(stacked native source-row pastes with a REMARKS column).

Source sheets are written in the template's FIXED column order — not the raw
export order — so live formulas always sit on the letters the analyst file
uses (Interpay R/W/X, Interpush AX/E/F, Voda I/F, …). Raw exports that ship
an extra Sr# column, omit Interpush's unnamed col C, or omit Voda's Reference
column are mapped into those slots; Paid In (Voda) and MERCHPAY (AR) rows are
omitted from those sheets.

Check-column XLOOKUPs are written with explicit per-row references
(``=_xlfn.XLOOKUP(C2,...,NA(),0)``) instead of the template's whole-column
implicit intersection form. ``_xlfn.`` is required for openpyxl-written
XLOOKUP; ``NA()`` makes unmatched cells show #N/A (not 0) like the analyst
file. Unmatched check cells also get cached #N/A so the error is visible
before Excel recalculates.

Documented formula corrections vs the template:
- both Interpay interpush check columns use the System-Trans-ID join;
- E24 also counts TCS failed code 100;
- C20 (GHIPSS BAT unmatched) stays a static 0 — rows remain on GHIPSS/Sheet1;
- C28 also sums Vodafone check-column 0 (unmatched lookups that display as 0);
- E38 (Access BAT) stays a static 0.
"""

from __future__ import annotations

import os
import tempfile
import zipfile
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.styles.colors import Color
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.revenue_assurance.flags import FlagRecord, FlagType
from app.revenue_assurance.matching.engine import (
    all_interpay_ids,
    collect_ova_keys_by_source,
    sheet1_drop_missing_in_interpay,
    sheet1_skip_interpay_missing,
)
from app.revenue_assurance.matching.internal_transfer_rules import PAID_IN_REMARK
from app.revenue_assurance.matching.join_keys import INDEX_REF_NUMBER, JOIN_SPECS
from app.revenue_assurance.parsers import (
    ar_airteltigo,
    ep_voda,
    ghipss,
    interpay,
    interpush,
    tcs,
)
from app.revenue_assurance.parsers.base import (
    display_header,
    first_value,
    get_value,
    is_synthetic_header,
    synthetic_header,
    to_decimal,
)
from app.revenue_assurance.recon_lines import ReconLines
from app.revenue_assurance.schemas import (
    COUNTERPARTY_SOURCES,
    FLAGS_SHEET_NAME,
    INTERPAY_SHEET_NAME,
    RECONCILIATION_SHEET_NAME,
    SHEET_NAMES,
    CounterpartyRow,
    InterpayRow,
    SourceKey,
    SourceMatchOutcome,
)

_BOLD = Font(bold=True)
_FONT_SHEET1 = Font(name="Aptos Narrow", size=11)
_FONT_SHEET1_BOLD = Font(name="Aptos Narrow", size=11, bold=True)
_SHEET1_REMARKS = "REMARKS "
_SHEET1_COL_WIDTHS: dict[str, float] = {
    "A": 17.0,
    "B": 17.36328125,
    "C": 18.1796875,
    "D": 21.1796875,
    "E": 15.81640625,
    "F": 15.36328125,
    "G": 8.81640625,
    "H": 6.453125,
    "I": 21.90625,
    "J": 12.36328125,
    "K": 29.08984375,
    "L": 14.81640625,
    "M": 18.453125,
}
_SHEET1_BLOCK_ORDER: tuple[SourceKey, ...] = (
    SourceKey.EP_VODA,
    SourceKey.INTERPUSH,
    SourceKey.EP_REMIT,
    SourceKey.GHIPSS,
    SourceKey.TCS,
    SourceKey.AR_AIRTELTIGO,
)
_FLAG_REMARK_LABEL: dict[FlagType, str] = {
    FlagType.DUPLICATE: "Duplicates",
    FlagType.CONFLICT_AT_GATEWAY: "Conflict at gateway in IP",
}

# (display header, raw lookup keys). Amount header is tagged in _SHEET1_AMOUNT_HEADER.
_SHEET1_VODA_COLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Receipt No.", ("Receipt No.",)),
    ("Completion Time", ("Completion Time",)),
    ("Initiation Time", ("Initiation Time",)),
    ("Details", ("Details",)),
    ("Reference", ("Reference",)),
    ("Transaction Status", ("Transaction Status",)),
    ("Currency", ("Currency",)),
    ("Paid In", ("Paid In",)),
    ("Withdrawn", ("Withdrawn",)),
)
_SHEET1_TRANSFER_COLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Id", ("Id",)),
    ("External id", ("External id",)),
    ("Date", ("Date",)),
    ("Status", ("Status",)),
    ("Type", ("Type",)),
    ("From", ("From", "From name")),
    ("To account", ("To name", "To account")),
    ("Amount", ("Amount",)),
    ("Currency", ("Currency",)),
)
_SHEET1_INTERPAY_COLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Transaction ID", ("Transaction ID",)),
    ("Interpay Ref Number", ("Interpay Ref Number",)),
    ("System Trans ID", ("System Trans ID",)),
    ("Transaction Date", ("Transaction Date",)),
    ("Net To Customer", ("Net To Customer",)),
    ("Recipient Name", ("Recipient Name",)),
    ("Status", ("Status",)),
    ("Merchant Name", ("Merchant Name",)),
    ("OVA Name", ("OVA Name",)),
)
_SHEET1_AMOUNT_HEADER: dict[SourceKey | None, str] = {
    SourceKey.EP_VODA: "Withdrawn",
    SourceKey.INTERPUSH: "Amount",
    SourceKey.EP_REMIT: "Amount",
    SourceKey.GHIPSS: "Transaction Amount",
    SourceKey.TCS: "Amount",
    SourceKey.AR_AIRTELTIGO: "approved_value",
    None: "Net To Customer",  # Interpay reverse-check block
}

# Reconciliation print-form styling (matches 05.08 / 10.08 analyst files).
_FONT_BOOK = "Book Antiqua"
_FONT_SIGN = "Times New Roman"
_RECON_PT = 48
_RECON_ACCOUNTING = '_(* #,##0.00_);_(* \\(#,##0.00\\);_(* "-"??_);_(@_)'
_RECON_SPACER_NF = "mm-dd-yy"
_RECON_TAB_COLOR = "FFFFFF00"
_BORDER_COLOR = Color(indexed=64)
_THIN = Side(style="thin", color=_BORDER_COLOR)
_MEDIUM = Side(style="medium", color=_BORDER_COLOR)
_DOUBLE = Side(style="double", color=_BORDER_COLOR)

_RECON_COL_WIDTHS: dict[str, float] = {
    "A": 115.453125,
    "B": 255.36328125,
    "C": 137.81640625,
    "D": 94.1796875,
    "E": 97.36328125,
}
_RECON_ROW_HEIGHTS: dict[int, float] = {
    2: 61.5,
    3: 62.0,
    4: 93.65,
    38: 63.0,
    39: 62.0,
    40: 63.0,
}
_RECON_SIGNATURE_ROWS = range(43, 50)

RECON_SIGNOFF: dict[str, str] = {
    "B43": "PREPARED BY: SAMUEL ARTHUR",
    "C43": "CHECKED BY: PRINCE LARSH OTOO",
    "E43": "APPROVED BY: STEPHEN KWADWO NTIRI",
}

_RECON_BOLD_LABEL_CELLS = frozenset({"B5", "B39"})

_SOURCE_AMOUNT_COLS: dict[SourceKey, tuple[str, ...]] = {
    SourceKey.INTERPUSH: ("AX", "BA", "BB"),
    SourceKey.EP_REMIT: ("AX", "BA", "BB"),
    SourceKey.GHIPSS: ("F",),
    SourceKey.TCS: ("F",),
    SourceKey.AR_AIRTELTIGO: ("C",),
    SourceKey.EP_VODA: ("I", "N", "O"),
}

_SOURCE_HIDDEN_COL_RANGES: dict[SourceKey, tuple[str, str]] = {
    SourceKey.INTERPUSH: ("P", "AV"),
    SourceKey.EP_REMIT: ("P", "AT"),
}

_INTERPAY_AMOUNT_COLS = ("R",)

_SHEET_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_SHEET_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_XML_C = f"{{{_SHEET_MAIN_NS}}}c"
_XML_F = f"{{{_SHEET_MAIN_NS}}}f"
_XML_V = f"{{{_SHEET_MAIN_NS}}}v"

REMARKS_COLUMN = "REMARKS"
EMPTY_SOURCE_NOTE = "No transactions for this source on the run date"

# Cancellation hook: called before each sheet and every CANCEL_CHECK_ROWS data
# rows. Raising from it aborts the build (the runner removes the partial file).
CancelCheck = Callable[[], None]
CANCEL_CHECK_ROWS = 2000


def _no_cancel() -> None:
    return None


def _row_check(check: CancelCheck, row_idx: int) -> None:
    if row_idx % CANCEL_CHECK_ROWS == 0:
        check()


INTERPAY_CHECK_COLUMNS: tuple[tuple[str, SourceKey], ...] = (
    ("check 2-interpush", SourceKey.INTERPUSH),
    ("interpush", SourceKey.INTERPUSH),
    ("ep remit", SourceKey.EP_REMIT),
    ("ep voda", SourceKey.EP_VODA),
    ("GHIPSS", SourceKey.GHIPSS),
    ("TCS", SourceKey.TCS),
    ("AR", SourceKey.AR_AIRTELTIGO),
)

_AMOUNT_TRIO = ("amt in IP", "DIF")

CHECK_HEADERS: dict[SourceKey, tuple[str, ...]] = {
    SourceKey.INTERPUSH: ("INTERPAY", *_AMOUNT_TRIO),
    SourceKey.EP_REMIT: ("INTERPAY", *_AMOUNT_TRIO),
    SourceKey.EP_VODA: ("check 2", *_AMOUNT_TRIO),
    SourceKey.GHIPSS: ("STATUS IN IP ",),
    SourceKey.TCS: ("status in IP",),
    SourceKey.AR_AIRTELTIGO: ("status in IP",),
}

# Template data columns (A→) before the check columns. Positions are what the
# Reconciliation SUMIFS and the check-column XLOOKUPs hard-code.
INTERPAY_TEMPLATE_HEADERS: tuple[str, ...] = (
    "Transaction ID",
    "Interpay Ref Number",
    "System Trans ID",
    "Transaction Date",
    "Batch No",
    "Value Date",
    "Transaction Code",
    "Remittance Type Desc",
    "Pay Out Type",
    "Pay Out Type Value",
    "Payee Name",
    "Payee Email",
    "Payee Mobile",
    "Currency Symbol",
    "Amount Fcy",
    "Commission Amount",
    "Tax Amount",
    "Net To Customer",
    "Recipient Name",
    "Recipient Email",
    "Recipient Mobile",
    "Payment Date",
    "Is Paid",
    "Status",
    "Merchant Name",
    "Network Code",
    "OVA Name",
    "Taxable Amount",
    "Elevy Tax Amount",
    "Elevy Id",
    "Merchant Reference",
    "Account Title",
    "Acct No",
    "Remarks",
)

GHIPSS_TEMPLATE_HEADERS: tuple[str, ...] = (
    "Reference",
    "Institution Code",
    "Institution Name",
    "Src Account Number",
    "Dest Account Number",
    "Transaction Amount",
    "Transaction Date",
    "Business Date",
)

# Template header -> raw-export aliases, per source. The template column names
# (and therefore the formula letters) stay fixed while exports rename columns.
TEMPLATE_HEADER_ALIASES: dict[SourceKey, dict[str, tuple[str, ...]]] = {
    SourceKey.GHIPSS: ghipss.HEADER_ALIASES,
    SourceKey.AR_AIRTELTIGO: ar_airteltigo.HEADER_ALIASES,
}


def _template_keys(source: SourceKey, header: str) -> tuple[str, ...]:
    return TEMPLATE_HEADER_ALIASES.get(source, {}).get(header, (header,))


def _template_value(source: SourceKey, header: str, raw: dict[str, Any]) -> Any:
    """Cell value for a template-named column, resolving header aliases.

    AR ``service_type`` is written as the normalised token in the analyst
    file's upper-case style (``CASHIN`` / ``MERCHPAY`` / ``ROLLBACK``) so the
    E34 SUMIFS criteria match both export spellings ("CASHIN" and "Cash in").
    """
    if source is SourceKey.AR_AIRTELTIGO and header == ar_airteltigo.SERVICE_TYPE_HEADER:
        token = ar_airteltigo.service_type(raw)
        return token.upper() if token else token
    return _coerce_cell(header, first_value(raw, _template_keys(source, header)))


def _template_raw(
    source: SourceKey, headers: tuple[str, ...], raw: dict[str, Any]
) -> dict[str, Any]:
    """Re-key a raw export row onto the template headers (for Sheet1 pastes)."""
    return {header: _template_value(source, header, raw) for header in headers}


TCS_TEMPLATE_HEADERS: tuple[str, ...] = (
    "Reference Number",
    "Sender Institution",
    "Sender Account Number",
    "Receiver Instituion",
    "Receiver Account Number",
    "Amount",
    "Original Action Code",
    "Final Action Code",
    "Date/Time",
    "Check Status",
)

AR_TEMPLATE_HEADERS: tuple[str, ...] = (
    "account_id",
    "TRANSFER_DATE",
    "approved_value",
    "service_type",
    "previous_balance",
    "post_balance",
    "rollback_transfer_id",
    "user_type",
    "entry_type",
    "SECOND_PARTY_ACCOUNT_ID",
    "transfer_Status",
    "reference_number",
    "EXT_TXN_NUMBER",
    "ATTR_1_NAME",
    "TOTAL_DEBITED_VALUE",
)

VODA_TEMPLATE_HEADERS: tuple[str, ...] = (
    "Receipt No.",
    "Completion Time",
    "Initiation Time",
    "Details",
    "Reference",
    "Transaction Status",
    "Currency",
    "Paid In",
    "Withdrawn",
    "Balance",
    "Reason Type",
    "Opposite Party",
)

TRANSFER_SHEET_WIDTH = 51  # A–AY so Amount is AX and checks start at AZ
AMOUNT_COL_INDEX = 50  # 1-based AX

_INTERPAY_LETTERS: dict[str, str] = {
    "sys_id": "C",
    "ref": "B",
    "net": "R",
    "is_paid": "W",
    "status": "X",
}

_SOURCE_LETTERS: dict[SourceKey, dict[str, str]] = {
    SourceKey.INTERPUSH: {
        "key": "C",
        "status": "E",
        "type": "F",
        "amount": "AX",
        "check_status_in_ip": "AZ",
        "check_amt_in_ip": "BA",
        "check_dif": "BB",
    },
    SourceKey.EP_REMIT: {
        "key": "C",
        "status": "E",
        "type": "F",
        "amount": "AX",
        "check_status_in_ip": "AZ",
        "check_amt_in_ip": "BA",
        "check_dif": "BB",
    },
    SourceKey.GHIPSS: {
        "key": "A",
        "amount": "F",
        "inst_code": "B",
        "check_status_in_ip": "I",
    },
    SourceKey.TCS: {
        "key": "A",
        "amount": "F",
        "code": "H",
        "check_status_in_ip": "K",
    },
    SourceKey.AR_AIRTELTIGO: {
        "key": "M",
        "amount": "C",
        "service": "D",
        "status": "K",
        "check_status_in_ip": "P",
    },
    SourceKey.EP_VODA: {
        "key": "E",
        "status": "F",
        "amount": "I",
        "check_status_in_ip": "M",
        "check_amt_in_ip": "N",
        "check_dif": "O",
    },
}

_NUMERIC_HEADERS: frozenset[str] = frozenset(
    {
        interpay.SYSTEM_TRANS_ID_HEADER,
        interpay.REF_NUMBER_HEADER,
        interpay.AMOUNT_HEADER,
        interpush.AMOUNT_HEADER,
        "Amount",
        ghipss.AMOUNT_HEADER,
        tcs.AMOUNT_HEADER,
        ar_airteltigo.AMOUNT_HEADER,
        ep_voda.AMOUNT_HEADER,
        *(spec.counterparty_key_header for spec in JOIN_SPECS.values()),
        "Reference",
        synthetic_header(interpush.KEY_COLUMN_POSITION),
    }
)

# C20 (GHIPSS BAT) and E38 (Access BAT) stay static engine values.
STATIC_RECON_CELLS: frozenset[str] = frozenset({"C20", "E38"})

RECON_TITLE_PREFIX = "SUMMARY FOR RECONCILIATION (GHIPSS, MTN, AIRTELTIGO AND TELECEL)"
RECON_WEEKLY_TITLE_PREFIX = "WEEKLY " + RECON_TITLE_PREFIX
RECON_LABELS: dict[str, str] = {
    "B5": "Total transaction on Interpay ",
    "B7": "INTERPUSH",
    "B8": "Total successful transactions on Interpush",
    "B9": "Transaction amount present in Interpush but n/a IP",
    "B10": "Transaction amount in IP but n/a in Interpush",
    "B12": "EP REMIT",
    "B13": "Total transactions on EP Remit",
    "B14": "Transaction amount in EP Remit but N/A in IP",
    "B16": "GHIPSS",
    "B17": "Total Successful transactions on GHIPSS",
    "B18": "Transaction amount present in IP but n/a in GHIPSS",
    "B19": "Transaction amount present in GHIPSS but n/a in IP",
    "B20": "BAT in GHIPSS but n/a in IP (Settlement & Fund movement)",
    "B22": "TCS",
    "B23": "Total successful transactions at TCS",
    "B24": "Transactions failed in tcs but success in interpay",
    "B26": "EP VODAFONE ",
    "B27": "Total successful transactions on EP vodafone ",
    "B28": "Transaction amount present in EP vodafone  but n/a in IP",
    "B29": "Transaction amount appearing twice in EP voda but once in IP",
    "B30": "Transaction amount present in IP vodafone but n/a in EP",
    "B31": "Duplicates in EP vodafone",
    "B33": "Airtel TIGO",
    "B34": "Total successful transactions on Ep Airteltigo",
    "B36": "OTHERS",
    "B37": "Test transactions on Interpay  both but n/a in ghipss",
    "B38": "Access BAT ",
    "B39": "TOTAL",
}
_SECTION_LABELS = ("B7", "B12", "B16", "B22", "B26", "B33", "B36")
_RECON_SECTION_CELLS = frozenset(_SECTION_LABELS)


def _as_formula_number(value: Any) -> Any:
    """Coerce a key/amount cell to a real number so Excel formulas can see it."""
    if value is None or value == "":
        return value
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else value
    decimal_value = to_decimal(value)
    if decimal_value is None:
        return value
    if decimal_value == decimal_value.to_integral_value():
        return int(decimal_value)
    return float(decimal_value)


def _coerce_cell(header: str | None, value: Any) -> Any:
    if header and header in _NUMERIC_HEADERS:
        return _as_formula_number(value)
    if header and is_synthetic_header(header):
        return _as_formula_number(value)
    return value


def _sheet_ref(name: str) -> str:
    return f"'{name}'" if " " in name else name


def _col(sheet_ref: str, letter: str) -> str:
    return f"{sheet_ref}!{letter}:{letter}"


def _xlookup(value_ref: str, lookup: str, result: str) -> str:
    """Exact XLOOKUP that returns #N/A when the key is missing (not 0)."""
    return f"=_xlfn.XLOOKUP({value_ref},{lookup},{result},NA(),0)"


def _interpay_index_letter(source: SourceKey) -> str:
    if JOIN_SPECS[source].interpay_indexes[0] == INDEX_REF_NUMBER:
        return _INTERPAY_LETTERS["ref"]
    return _INTERPAY_LETTERS["sys_id"]


def _interpay_check_formulas(row_idx: int) -> list[str]:
    formulas: list[str] = []
    for _, source in INTERPAY_CHECK_COLUMNS:
        cp = _SOURCE_LETTERS[source]
        ref = _sheet_ref(SHEET_NAMES[source])
        ip_letter = _interpay_index_letter(source)
        if source is SourceKey.GHIPSS:
            result = _col(ref, cp["inst_code"])
        elif source is SourceKey.TCS:
            result = _col(ref, cp["code"])
        else:
            result = _col(ref, cp["status"])
        formulas.append(_xlookup(f"{ip_letter}{row_idx}", _col(ref, cp["key"]), result))
    return formulas


def _source_check_formulas(source: SourceKey, row_idx: int) -> list[str]:
    cp = _SOURCE_LETTERS[source]
    ip = _INTERPAY_LETTERS
    ip_ref = _sheet_ref(INTERPAY_SHEET_NAME)
    ip_key = _col(ip_ref, _interpay_index_letter(source))
    value_ref = f"{cp['key']}{row_idx}"
    status = _xlookup(value_ref, ip_key, _col(ip_ref, ip["status"]))
    if len(CHECK_HEADERS[source]) == 1:
        return [status]
    amt_in_ip = _xlookup(value_ref, ip_key, _col(ip_ref, ip["net"]))
    dif = f"={cp['amount']}{row_idx}+{cp['check_amt_in_ip']}{row_idx}"
    return [status, amt_in_ip, dif]


def _check_cache_letters(source: SourceKey) -> tuple[str, ...]:
    cp = _SOURCE_LETTERS[source]
    letters = [cp["check_status_in_ip"]]
    if "check_amt_in_ip" in cp:
        letters.append(cp["check_amt_in_ip"])
    if "check_dif" in cp:
        letters.append(cp["check_dif"])
    return tuple(letters)


def _recon_formulas(*, weekly: bool = False) -> dict[str, str]:
    """Template-letter SUMIFS/SUM texts, verbatim except documented extras.

    Extras: C5 also accepts the ``CONFLICTATGW`` spelling Interpay now emits.
    Weekly: Interpay conflict rows labelled GHIPSS (OVA Name, column AA) drop
    out of C5 and E17 counts GHIPSS success only.
    """
    conflict_scope = ',Interpay!AA:AA,"<>GHIPSS"' if weekly else ""
    formulas = {
        "C5": (
            '=SUMIFS(Interpay!R:R,Interpay!W:W,"paid",Interpay!X:X,"success")'
            '+SUMIFS(Interpay!R:R,Interpay!W:W,"un-paid",Interpay!X:X,"conflict at gateway"'
            f"{conflict_scope})"
            '+SUMIFS(Interpay!R:R,Interpay!W:W,"un-paid",Interpay!X:X,"conflictatgw"'
            f"{conflict_scope})"
        ),
        "E8": (
            '=-1*SUMIFS(Interpush!AX:AX,Interpush!E:E,"successful",'
            'Interpush!F:F,"transfer",Interpush!AX:AX,"<0")'
        ),
        "C9": (
            '=-1*SUMIFS(Interpush!AX:AX,Interpush!E:E,"Successful",'
            'Interpush!F:F,"transfer",Interpush!AX:AX,"<0",Interpush!AZ:AZ,"#N/A")'
        ),
        "E13": (
            "=-1*SUMIFS('EP Remit'!AX:AX,'EP Remit'!E:E,\"successful\","
            "'EP Remit'!F:F,\"transfer\",'EP Remit'!AX:AX,\"<0\")"
        ),
        "C14": (
            "=-1*SUMIFS('EP Remit'!AX:AX,'EP Remit'!E:E,\"Successful\","
            "'EP Remit'!F:F,\"transfer\",'EP Remit'!AX:AX,\"<0\",'EP Remit'!AZ:AZ,\"#N/A\")"
        ),
        "E17": (
            '=SUMIFS(GHIPSS!F:F,GHIPSS!I:I,"success")'
            '+SUMIF(GHIPSS!I:I,"CONFLICT AT GATEWAY",GHIPSS!F:F)'
        ),
        "E23": '=SUMIFS(TCS!F:F,TCS!H:H,"0",TCS!K:K,"SUCCESS")',
        "E24": (
            '=SUMIFS(TCS!F:F,TCS!K:K,"success",TCS!H:H,"999")'
            '+SUMIFS(TCS!F:F,TCS!K:K,"success",TCS!H:H,"100")'
        ),
        "E27": (
            "=-1*SUMIFS('EP Voda- cashout '!I:I,'EP Voda- cashout '!F:F,"
            '"completed",\'EP Voda- cashout \'!I:I,"<0")'
        ),
        "C28": (
            "=-1*SUMIFS('EP Voda- cashout '!I:I,'EP Voda- cashout '!F:F,"
            '"completed",\'EP Voda- cashout \'!M:M,"#n/a",'
            "'EP Voda- cashout '!I:I,\"<0\")"
            "-1*SUMIFS('EP Voda- cashout '!I:I,'EP Voda- cashout '!F:F,"
            "\"completed\",'EP Voda- cashout '!M:M,0,"
            "'EP Voda- cashout '!I:I,\"<0\")"
        ),
        "E34": '=SUMIFS(AR!C:C,AR!D:D,"cashin",AR!K:K,"TS")',
        "C39": "=SUM(C5:C38)",
        "E39": "=SUM(E5:E38)",
        "C40": "=C39-E39",
        "E40": "=E39-C39",
    }
    if weekly:
        formulas["E17"] = '=SUMIFS(GHIPSS!F:F,GHIPSS!I:I,"success")'
    return formulas


def _visible_rows(source: SourceKey, rows: list[CounterpartyRow]) -> list[CounterpartyRow]:
    """Drop Paid In (Voda) and MERCHPAY (AR) from the output sheet."""
    if source is SourceKey.EP_VODA:
        return [row for row in rows if row.internal_reason != PAID_IN_REMARK]
    if source is SourceKey.AR_AIRTELTIGO:
        return [row for row in rows if not row.internal]
    return rows


def _has_blank_col_c(headers: list[str]) -> bool:
    return len(headers) >= 3 and is_synthetic_header(headers[2])


_TRANSFER_LEAD_HEADERS = ("Date", "Status", "Type")  # template columns D, E, F


def _find_header(headers: list[str], name: str) -> str | None:
    wanted = name.strip().lower()
    return next(
        (h for h in headers if (display_header(h) or "").strip().lower() == wanted),
        None,
    )


def _transfer_layout(source: SourceKey, rows: list[CounterpartyRow]) -> list[str]:
    """Template transfer-sheet layout, built by header NAME rather than raw position.

    A=Id, B=External id, C=join key (Interpush: the unnamed raw column C when the
    export has one, else a blank column filled from the derived key), D=Date,
    E=Status, F=Type, then the remaining named raw columns in export order, with
    Amount pinned at AX and Currency at AY so the Reconciliation SUMIFS and the
    check-column formulas keep their template letters.

    Exports drift: the 17.08 Interpush CSV had no unnamed column, the 06.11 one has
    two (C = trans id, D = empty). Positional handling put Status/Type one column
    right and the SUMIFS summed nothing; naming the lead columns makes both shapes
    land on the template.
    """
    key_name = None if source is SourceKey.INTERPUSH else JOIN_SPECS[source].counterparty_key_header
    if not rows:
        headers = [synthetic_header(i) for i in range(1, TRANSFER_SHEET_WIDTH + 1)]
        headers[0] = "Id"
        headers[1] = "External id"
        headers[2] = key_name if key_name else synthetic_header(3)
        headers[3], headers[4], headers[5] = _TRANSFER_LEAD_HEADERS
        headers[AMOUNT_COL_INDEX - 1] = "Amount"
        return headers

    raw_headers = list(rows[0].raw.keys())
    lead: list[str] = [
        _find_header(raw_headers, "Id") or synthetic_header(1),
        _find_header(raw_headers, "External id") or synthetic_header(2),
    ]
    if source is SourceKey.INTERPUSH:
        lead.append(raw_headers[2] if _has_blank_col_c(raw_headers) else synthetic_header(3))
    else:
        lead.append(_find_header(raw_headers, key_name or "") or synthetic_header(3))
    for name in _TRANSFER_LEAD_HEADERS:
        lead.append(_find_header(raw_headers, name) or synthetic_header(len(lead) + 1))

    used = set(lead)
    amount_header = _find_header(raw_headers, "Amount")
    currency_header: str | None = None
    if amount_header is not None:
        amount_at = raw_headers.index(amount_header)
        if amount_at + 1 < len(raw_headers) and (
            (display_header(raw_headers[amount_at + 1]) or "").strip().lower() == "currency"
        ):
            currency_header = raw_headers[amount_at + 1]
    used.update(h for h in (amount_header, currency_header) if h is not None)

    # Remaining named columns in export order; other blank-header columns are dropped.
    rest = [h for h in raw_headers if h not in used and display_header(h) is not None]
    if amount_header is None:
        return [*lead, *rest]

    before = [*lead, *rest]
    while len(before) < AMOUNT_COL_INDEX - 1:
        before.append(synthetic_header(len(before) + 1))
    before = before[: AMOUNT_COL_INDEX - 1]
    layout = [*before, amount_header]
    layout.append(
        currency_header if currency_header is not None else synthetic_header(TRANSFER_SHEET_WIDTH)
    )
    return layout[:TRANSFER_SHEET_WIDTH]


def _mapped_values(headers: list[str] | tuple[str, ...], raw: dict[str, Any]) -> list[Any]:
    return [_coerce_cell(header, get_value(raw, header) if header else None) for header in headers]


def _bold_header_row(sheet: Worksheet) -> None:
    for cell in sheet[1]:
        cell.font = _BOLD


def _recon_font(*, bold: bool = False, underline: str | None = None) -> Font:
    return Font(name=_FONT_BOOK, size=_RECON_PT, bold=bold, underline=underline)


def _signoff_font() -> Font:
    return Font(name=_FONT_SIGN, size=_RECON_PT, bold=True)


def _recon_cell_border(row: int, col: int) -> Border:
    """Border for the B4:E40 reconciliation table."""
    left_col, right_col = 2, 5
    if row == 40:
        if col in (3, 5):
            return Border(bottom=_DOUBLE)
        return Border()
    if row == 39:
        if col == left_col:
            return Border(left=_MEDIUM, bottom=_MEDIUM)
        if col == 3:
            return Border(left=_MEDIUM, right=_MEDIUM, top=_MEDIUM, bottom=_MEDIUM)
        if col == 4:
            return Border(bottom=_MEDIUM)
        if col == right_col:
            return Border(left=_MEDIUM, right=_MEDIUM, top=_MEDIUM, bottom=_MEDIUM)
        return Border()
    if row < 4 or row > 39 or col < left_col or col > right_col:
        return Border()

    top = _MEDIUM if row == 4 else _THIN
    bottom = _THIN
    left = _MEDIUM if col == left_col else _THIN
    right = _MEDIUM if col == right_col else _THIN
    if row == 4 and col == 4:
        return Border(top=top)
    return Border(left=left, right=right, top=top, bottom=bottom)


def _style_reconciliation_cell(sheet: Worksheet, coordinate: str) -> None:
    cell = sheet[coordinate]
    row = cell.row
    col = cell.column
    col_letter = get_column_letter(col)

    if coordinate == "B2":
        cell.font = _recon_font(bold=True, underline="single")
        cell.alignment = Alignment(horizontal="center")
        return

    if coordinate in ("B4", "C4", "E4"):
        underline = "singleAccounting" if col_letter in ("C", "E") else "single"
        cell.font = _recon_font(bold=True, underline=underline)
        cell.alignment = Alignment(horizontal="center")
        if col_letter in ("C", "E"):
            cell.number_format = _RECON_ACCOUNTING
        cell.border = _recon_cell_border(row, col)
        return

    if col_letter == "B" and coordinate in RECON_LABELS:
        if coordinate in _RECON_BOLD_LABEL_CELLS:
            cell.font = _recon_font(bold=True)
        elif coordinate in _RECON_SECTION_CELLS:
            cell.font = _recon_font(bold=True, underline="single")
        else:
            cell.font = _recon_font()
        cell.border = _recon_cell_border(row, col)
        return

    if col_letter in ("C", "E") and 5 <= row <= 40:
        cell.font = _recon_font(bold=True)
        cell.number_format = _RECON_ACCOUNTING
        cell.border = _recon_cell_border(row, col)
        if coordinate == "C9":
            cell.alignment = Alignment(horizontal="right")
        elif coordinate == "E13":
            cell.alignment = Alignment(horizontal="center")
        return

    if col_letter == "D" and 4 <= row <= 40:
        cell.font = _recon_font(bold=True)
        cell.number_format = _RECON_SPACER_NF
        cell.border = _recon_cell_border(row, col)
        return

    if coordinate in RECON_SIGNOFF or coordinate in ("B45", "C45", "E45"):
        cell.font = _signoff_font()
        if coordinate in RECON_SIGNOFF:
            cell.number_format = _RECON_ACCOUNTING
        return

    # Spacer rows in column B (empty labels but still boxed).
    if col_letter == "B" and 5 <= row <= 38 and cell.value is None:
        cell.font = _recon_font(bold=row in (6, 11, 15, 21, 25, 32, 35))
        cell.border = _recon_cell_border(row, col)


def _style_reconciliation_sheet(sheet: Worksheet) -> None:
    sheet.merge_cells("B2:E2")
    for row in range(2, 41):
        for col in range(2, 6):
            _style_reconciliation_cell(sheet, f"{get_column_letter(col)}{row}")
    for coordinate in (*RECON_SIGNOFF, "B45", "C45", "E45"):
        _style_reconciliation_cell(sheet, coordinate)

    sheet.sheet_format.defaultColWidth = 64.08984375
    sheet.sheet_format.defaultRowHeight = 46.0
    for letter, width in _RECON_COL_WIDTHS.items():
        sheet.column_dimensions[letter].width = width
    for row_idx, height in _RECON_ROW_HEIGHTS.items():
        sheet.row_dimensions[row_idx].height = height
    for row_idx in range(5, 38):
        if row_idx not in _RECON_ROW_HEIGHTS:
            sheet.row_dimensions[row_idx].height = (
                62.5 if row_idx not in (6, 11, 15, 21, 25, 32, 35) else 61.5
            )
    for row_idx in _RECON_SIGNATURE_ROWS:
        sheet.row_dimensions[row_idx].height = 91.75

    sheet.sheet_view.zoomScale = 10
    sheet.sheet_view.showGridLines = False
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.scale = 10
    sheet.page_setup.fitToPage = True
    sheet.page_setup.fitToHeight = 0
    sheet.page_margins.left = 0.25
    sheet.page_margins.right = 0.25
    sheet.page_margins.top = 0.75
    sheet.page_margins.bottom = 0.75
    sheet.sheet_properties.tabColor = _RECON_TAB_COLOR


def _hide_column_range(sheet: Worksheet, start: str, end: str) -> None:
    for idx in range(column_index_from_string(start), column_index_from_string(end) + 1):
        sheet.column_dimensions[get_column_letter(idx)].hidden = True


def _apply_accounting_column(sheet: Worksheet, letter: str) -> None:
    for row_idx in range(2, sheet.max_row + 1):
        sheet[f"{letter}{row_idx}"].number_format = _RECON_ACCOUNTING


def _polish_source_sheet(sheet: Worksheet, source: SourceKey | None = None) -> None:
    if sheet.max_row >= 1 and sheet.max_column >= 1:
        last_col = get_column_letter(sheet.max_column)
        sheet.auto_filter.ref = f"A1:{last_col}{sheet.max_row}"

    if source is None:
        for letter in _INTERPAY_AMOUNT_COLS:
            _apply_accounting_column(sheet, letter)
        return

    for letter in _SOURCE_AMOUNT_COLS.get(source, ()):
        _apply_accounting_column(sheet, letter)

    hidden = _SOURCE_HIDDEN_COL_RANGES.get(source)
    if hidden is not None:
        _hide_column_range(sheet, hidden[0], hidden[1])


def _format_cache_value(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return str(value)


def _workbook_sheet_targets(path: Path) -> dict[str, str]:
    """Map workbook sheet name -> zip member path (xl/worksheets/sheetN.xml)."""
    wb_ns = {"main": _SHEET_MAIN_NS, "r": _SHEET_REL_NS}
    pkg_ns = {"rel": _PKG_REL_NS}
    targets: dict[str, str] = {}
    with zipfile.ZipFile(path, "r") as archive:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        rel_targets = {
            rel.get("Id"): rel.get("Target", "") for rel in rels.findall("rel:Relationship", pkg_ns)
        }
        for sheet in workbook.findall("main:sheets/main:sheet", wb_ns):
            name = sheet.get("name")
            rel_id = sheet.get(f"{{{_SHEET_REL_NS}}}id")
            target = rel_targets.get(rel_id, "")
            if not name or not target:
                continue
            if target.startswith("/"):
                targets[name] = target.lstrip("/")
            else:
                targets[name] = target if target.startswith("xl/") else f"xl/{target}"
    return targets


def _patch_numeric_caches(data: bytes, caches: dict[str, float]) -> bytes:
    root = ET.fromstring(data)
    for cell in root.iter(_XML_C):
        ref = cell.get("r")
        if ref not in caches or cell.find(_XML_F) is None:
            continue
        value_elem = cell.find(_XML_V)
        if value_elem is None:
            value_elem = ET.SubElement(cell, _XML_V)
        value_elem.text = _format_cache_value(caches[ref])
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _patch_error_caches(data: bytes, cells: set[str]) -> bytes:
    """Stamp cached #N/A onto unmatched check-column formula cells."""
    root = ET.fromstring(data)
    for cell in root.iter(_XML_C):
        ref = cell.get("r")
        if ref not in cells or cell.find(_XML_F) is None:
            continue
        cell.set("t", "e")
        value_elem = cell.find(_XML_V)
        if value_elem is None:
            value_elem = ET.SubElement(cell, _XML_V)
        value_elem.text = "#N/A"
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _unmatched_na_cells(
    outcomes: dict[SourceKey, SourceMatchOutcome],
) -> dict[str, set[str]]:
    """Sheet name -> unmatched check-column coords to cache as #N/A."""
    by_sheet: dict[str, set[str]] = {}
    for source, outcome in outcomes.items():
        letters = _check_cache_letters(source)
        if not letters:
            continue
        coords: set[str] = set()
        for offset, row in enumerate(_visible_rows(source, outcome.rows)):
            if row.row_number in outcome.row_matches:
                continue
            row_idx = offset + 2
            for letter in letters:
                coords.add(f"{letter}{row_idx}")
        if coords:
            by_sheet[SHEET_NAMES[source]] = coords
    return by_sheet


def _inject_formula_caches(
    path: Path,
    lines: ReconLines,
    outcomes: dict[SourceKey, SourceMatchOutcome],
) -> None:
    """Write cached results openpyxl omits: recon numbers and unmatched #N/A."""
    recon_caches = {
        coord: float(value)
        for coord, value in lines.cells().items()
        if not coord.startswith("G") and coord not in STATIC_RECON_CELLS
    }
    na_by_sheet = _unmatched_na_cells(outcomes)
    if not recon_caches and not na_by_sheet:
        return
    targets = _workbook_sheet_targets(path)
    entry_to_sheet = {entry: name for name, entry in targets.items()}

    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        with zipfile.ZipFile(path, "r") as zin, zipfile.ZipFile(tmp_path, "w") as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                sheet_name = entry_to_sheet.get(item.filename)
                if sheet_name == RECONCILIATION_SHEET_NAME and recon_caches:
                    data = _patch_numeric_caches(data, recon_caches)
                if sheet_name in na_by_sheet:
                    data = _patch_error_caches(data, na_by_sheet[sheet_name])
                zout.writestr(item, data)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _sheet1_cols_for(source: SourceKey | None) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if source is SourceKey.EP_VODA:
        return _SHEET1_VODA_COLS
    if source in (SourceKey.INTERPUSH, SourceKey.EP_REMIT):
        return _SHEET1_TRANSFER_COLS
    if source is None:
        return _SHEET1_INTERPAY_COLS
    templates = {
        SourceKey.GHIPSS: GHIPSS_TEMPLATE_HEADERS,
        SourceKey.TCS: TCS_TEMPLATE_HEADERS,
        SourceKey.AR_AIRTELTIGO: AR_TEMPLATE_HEADERS,
    }
    return tuple((header, _template_keys(source, header)) for header in templates[source])


def _sheet1_raw_value(raw: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = get_value(raw, key)
        if value not in (None, ""):
            return _coerce_cell(key, value)
    return None


def _sheet1_remarks(flag_types: list[FlagType], records: list[FlagRecord]) -> str:
    labels: list[str] = []
    seen: set[str] = set()
    for record in records:
        text = record.remarks.strip()
        if text and text not in seen:
            seen.add(text)
            labels.append(text)
    if labels:
        return ", ".join(labels)
    for flag in flag_types:
        text = _FLAG_REMARK_LABEL.get(flag, flag.value)
        if text and text not in seen:
            seen.add(text)
            labels.append(text)
    return ", ".join(labels)


def _group_interpay_flags(
    flags: list[FlagRecord],
) -> dict[int, list[FlagRecord]]:
    grouped: dict[int, list[FlagRecord]] = {}
    for record in flags:
        if record.flag is not FlagType.MISSING_IN_COUNTERPARTY:
            continue
        if record.row_number is None:
            continue
        grouped.setdefault(record.row_number, []).append(record)
    return grouped


def _style_sheet1_block(sheet: Worksheet, header_row: int, last_row: int, last_col: int) -> None:
    for row_idx in range(header_row, last_row + 1):
        for col_idx in range(1, last_col + 1):
            cell = sheet.cell(row_idx, col_idx)
            cell.font = _FONT_SHEET1_BOLD if row_idx == header_row else _FONT_SHEET1
            top = _MEDIUM if row_idx == header_row else _THIN
            bottom = _MEDIUM if row_idx == last_row else _THIN
            left = _MEDIUM if col_idx == 1 else _THIN
            right = _MEDIUM if col_idx == last_col else _THIN
            cell.border = Border(left=left, right=right, top=top, bottom=bottom)


def _write_sheet1_block(
    sheet: Worksheet,
    start_row: int,
    *,
    cols: tuple[tuple[str, tuple[str, ...]], ...],
    amount_header: str | None,
    items: list[tuple[dict[str, Any], str]],
    remarks_header: str = _SHEET1_REMARKS,
) -> int:
    """Write one pasted source block. Returns the next free row (after 2 blanks)."""
    displays = [display for display, _ in cols] + [remarks_header]
    last_col = len(displays)
    header_row = start_row
    for col_idx, header in enumerate(displays, start=1):
        sheet.cell(header_row, col_idx, header)
    amount_col = displays.index(amount_header) + 1 if amount_header in displays else None
    data_start = header_row + 1
    for offset, (raw, remarks) in enumerate(items):
        row_idx = data_start + offset
        for col_idx, (_, keys) in enumerate(cols, start=1):
            value = _sheet1_raw_value(raw, keys)
            cell = sheet.cell(row_idx, col_idx, value)
            if amount_col is not None and col_idx == amount_col:
                cell.number_format = _RECON_ACCOUNTING
        sheet.cell(row_idx, last_col, remarks)
    data_end = data_start + len(items) - 1
    last_row = data_end
    if amount_col is not None and items:
        last_row = data_end + 1
        letter = get_column_letter(amount_col)
        sum_formula = f"=SUM({letter}{data_start}:{letter}{data_end})"
        sum_cell = sheet.cell(last_row, amount_col, sum_formula)
        sum_cell.number_format = _RECON_ACCOUNTING
    _style_sheet1_block(sheet, header_row, last_row, last_col)
    return last_row + 3


def _write_flags_sheet(
    workbook: Workbook,
    *,
    lines: ReconLines,
    flags: list[FlagRecord],
    interpay_rows: list[InterpayRow],
    outcomes: dict[SourceKey, SourceMatchOutcome],
    check: CancelCheck = _no_cancel,
) -> None:
    """Analyst Sheet1: stacked native source-row pastes with a REMARKS column.

    Presence misses that already exist on another file (wrong Interpay OVA
    label, or a GHIPSS/TCS/AR key that matches Interpay Transaction ID / Ref
    Number) are omitted; recon G-lines and flag counts stay OVA-routed.
    """
    del lines  # C40 / control totals stay on Reconciliation, not Sheet1.
    sheet = workbook.create_sheet(FLAGS_SHEET_NAME)
    next_row = 1
    ova_keys = collect_ova_keys_by_source(outcomes)
    interpay_ids = all_interpay_ids(interpay_rows)
    records_by_source_row: dict[tuple[str, int], list[FlagRecord]] = {}
    for record in flags:
        if record.flag in (FlagType.CONTROL_TOTAL_MISMATCH, FlagType.MISSING_IN_COUNTERPARTY):
            continue
        if record.source is None or record.row_number is None:
            continue
        records_by_source_row.setdefault((record.source, record.row_number), []).append(record)

    for source in _SHEET1_BLOCK_ORDER:
        outcome = outcomes.get(source)
        if outcome is None or not outcome.row_flags:
            continue
        check()
        lookup = {row.row_number: row for row in outcome.rows}
        items: list[tuple[dict[str, Any], str]] = []
        for position, row_number in enumerate(sorted(outcome.row_flags)):
            _row_check(check, position + 1)
            row = lookup.get(row_number)
            flag_types = list(outcome.row_flags.get(row_number) or [])
            if row is None or not flag_types:
                continue
            records = list(records_by_source_row.get((source.value, row_number), []))
            if FlagType.MISSING_IN_INTERPAY in flag_types and sheet1_drop_missing_in_interpay(
                row, ova_keys=ova_keys, interpay_ids=interpay_ids
            ):
                flag_types = [
                    flag for flag in flag_types if flag is not FlagType.MISSING_IN_INTERPAY
                ]
                records = [
                    item for item in records if item.flag is not FlagType.MISSING_IN_INTERPAY
                ]
            if not flag_types:
                continue
            raw = row.raw
            if source is SourceKey.AR_AIRTELTIGO:
                raw = _template_raw(source, AR_TEMPLATE_HEADERS, raw)
            items.append((raw, _sheet1_remarks(flag_types, records)))
        if not items:
            continue
        next_row = _write_sheet1_block(
            sheet,
            next_row,
            cols=_sheet1_cols_for(source),
            amount_header=_SHEET1_AMOUNT_HEADER.get(source),
            items=items,
        )

    interpay_grouped = _group_interpay_flags(flags)
    if interpay_grouped:
        check()
        ip_lookup = {row.row_number: row for row in interpay_rows}
        items = []
        for row_number in sorted(interpay_grouped):
            row = ip_lookup.get(row_number)
            if row is None or sheet1_skip_interpay_missing(row, ova_keys):
                continue
            records = interpay_grouped[row_number]
            items.append((row.raw, _sheet1_remarks([record.flag for record in records], records)))
        if items:
            next_row = _write_sheet1_block(
                sheet,
                next_row,
                cols=_sheet1_cols_for(None),
                amount_header=_SHEET1_AMOUNT_HEADER[None],
                items=items,
                remarks_header="Remarks",
            )

    for letter, width in _SHEET1_COL_WIDTHS.items():
        sheet.column_dimensions[letter].width = width


def build_report(
    path: Path,
    *,
    run_date: date,
    interpay_rows: list[InterpayRow],
    outcomes: dict[SourceKey, SourceMatchOutcome],
    lines: ReconLines,
    flags: list[FlagRecord] | None = None,
    weekly: bool = False,
    check_cancel: CancelCheck | None = None,
) -> None:
    check = check_cancel or _no_cancel
    workbook = Workbook()
    default_sheet = workbook.active
    if default_sheet is not None:
        workbook.remove(default_sheet)
    workbook.calculation.fullCalcOnLoad = True

    check()
    _write_interpay_sheet(workbook, interpay_rows, check)
    for source in COUNTERPARTY_SOURCES:
        check()
        _write_source_sheet(workbook, source, outcomes.get(source), check)
    check()
    _write_reconciliation_sheet(workbook, run_date, lines, weekly=weekly)
    check()
    _write_flags_sheet(
        workbook,
        lines=lines,
        flags=flags or [],
        interpay_rows=interpay_rows,
        outcomes=outcomes,
        check=check,
    )

    recon_sheet = workbook[RECONCILIATION_SHEET_NAME]
    workbook.active = workbook.index(recon_sheet)

    check()
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    check()
    _inject_formula_caches(path, lines, outcomes)


def _write_interpay_sheet(
    workbook: Workbook, interpay_rows: list[InterpayRow], check: CancelCheck = _no_cancel
) -> None:
    sheet = workbook.create_sheet(INTERPAY_SHEET_NAME)
    check_headers = [header for header, _ in INTERPAY_CHECK_COLUMNS]
    sheet.append([*INTERPAY_TEMPLATE_HEADERS, *check_headers])
    _bold_header_row(sheet)
    if not interpay_rows:
        sheet.append([EMPTY_SOURCE_NOTE])
        _polish_source_sheet(sheet)
        return
    for offset, row in enumerate(interpay_rows):
        row_idx = offset + 2
        _row_check(check, row_idx)
        sheet.append(
            [
                *_mapped_values(INTERPAY_TEMPLATE_HEADERS, row.raw),
                *_interpay_check_formulas(row_idx),
            ]
        )
    _polish_source_sheet(sheet)


def _write_source_sheet(
    workbook: Workbook,
    source: SourceKey,
    outcome: SourceMatchOutcome | None,
    check: CancelCheck = _no_cancel,
) -> None:
    sheet = workbook.create_sheet(SHEET_NAMES[source])
    rows = _visible_rows(source, outcome.rows if outcome else [])
    check_headers = CHECK_HEADERS[source]
    extra_tail: tuple[str, ...] = (REMARKS_COLUMN,) if source is SourceKey.TCS else ()

    if source in (SourceKey.INTERPUSH, SourceKey.EP_REMIT):
        data_headers = _transfer_layout(source, rows)
        display = [display_header(h) for h in data_headers]
        sheet.append([*display, *check_headers, *extra_tail])
        _bold_header_row(sheet)
        if not rows or outcome is None:
            sheet.append([EMPTY_SOURCE_NOTE])
            _polish_source_sheet(sheet, source)
            return
        key_header = synthetic_header(3) if source is SourceKey.INTERPUSH else data_headers[2]
        for offset, row in enumerate(rows):
            row_idx = offset + 2
            _row_check(check, row_idx)
            values = []
            for header in data_headers:
                if header == key_header and source is SourceKey.INTERPUSH:
                    raw_val = get_value(row.raw, header)
                    values.append(
                        _as_formula_number(raw_val if raw_val not in (None, "") else row.key)
                    )
                else:
                    values.append(_coerce_cell(header, get_value(row.raw, header)))
            sheet.append([*values, *_source_check_formulas(source, row_idx)])
        _polish_source_sheet(sheet, source)
        return

    templates: dict[SourceKey, tuple[str, ...]] = {
        SourceKey.GHIPSS: GHIPSS_TEMPLATE_HEADERS,
        SourceKey.TCS: TCS_TEMPLATE_HEADERS,
        SourceKey.AR_AIRTELTIGO: AR_TEMPLATE_HEADERS,
        SourceKey.EP_VODA: VODA_TEMPLATE_HEADERS,
    }
    data_headers = templates[source]
    sheet.append([*data_headers, *check_headers, *extra_tail])
    _bold_header_row(sheet)
    if not rows or outcome is None:
        sheet.append([EMPTY_SOURCE_NOTE])
        _polish_source_sheet(sheet, source)
        return
    for offset, row in enumerate(rows):
        row_idx = offset + 2
        _row_check(check, row_idx)
        values = []
        for header in data_headers:
            if source is SourceKey.EP_VODA and header == "Reference":
                raw_val = get_value(row.raw, header)
                values.append(_as_formula_number(raw_val if raw_val not in (None, "") else row.key))
            else:
                values.append(_template_value(source, header, row.raw))
        checks = _source_check_formulas(source, row_idx)
        if extra_tail:
            remark = ", ".join(f.value for f in outcome.row_flags.get(row.row_number, []))
            sheet.append([*values, *checks, remark])
        else:
            sheet.append([*values, *checks])
    _polish_source_sheet(sheet, source)


def _write_reconciliation_sheet(
    workbook: Workbook, run_date: date, lines: ReconLines, *, weekly: bool = False
) -> None:
    sheet: Worksheet = workbook.create_sheet(RECONCILIATION_SHEET_NAME)

    title = RECON_WEEKLY_TITLE_PREFIX if weekly else RECON_TITLE_PREFIX
    sheet["B2"].value = f"{title} {run_date:%d.%m.%Y}"
    sheet["B4"].value = "DESCRIPTION"
    sheet["C4"].value = "AMOUNT in INTERPAY"
    sheet["E4"].value = "AMOUNT in OVA"

    for coordinate, label in RECON_LABELS.items():
        sheet[coordinate].value = label

    sheet["C20"].value = lines.ghipss_missing_in_ip
    sheet["E38"].value = lines.access_bat

    for coordinate, formula in _recon_formulas(weekly=weekly).items():
        sheet[coordinate].value = formula

    for coordinate, label in RECON_SIGNOFF.items():
        sheet[coordinate].value = label
    for coordinate in ("B45", "C45", "E45"):
        sheet[coordinate].value = "SIGNATURE"

    _style_reconciliation_sheet(sheet)
