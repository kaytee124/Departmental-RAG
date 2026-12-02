"""Merchant & OVA workbooks (summary as-of, status-update full day).

Source-tab column letters follow ``NEw templte`` so summary-sheet SUMIFS keep
those letters. Sheet1 (last tab) reuses the cashout flag pastes.

Documented formula corrections vs the templates:
- BP sheet is headers-only until BluPay is staged; the BP OVA mini-block
  still carries the template BLUPAY SUMIFS (I8/I9/I12) with I7 opening = 0.
- Opening and Interpush/Telecel/Epremit closing balances are 0 placeholders
  for the analyst; they are not invented from bank statements.
- Both Summary and Status-update group the merchant block by Merchant Name
  (templates' pivot row field); OVA Name is only the count caption.
- Check-column XLOOKUPs use per-row refs + ``NA()`` like cashout recon
  (the templates use whole-column implicit intersection).
- GHIPSS column B is ``TEXT(A{row},"0")`` so the ``4*****`` / ``1***``
  SUMIFS wildcards still match.
- Telecel includes Paid In rows (cashout recon drops them); TRANSFER IN
  sums unmatched COMPLETED Paid In.
- Sheet8 is hidden (Status-update template).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.revenue_assurance.flags import FlagRecord
from app.revenue_assurance.matching.status_rules import STATUS_SUCCESS, normalize_generic
from app.revenue_assurance.parsers.base import (
    display_header,
    first_value,
    get_value,
    synthetic_header,
    to_decimal,
    to_text,
)
from app.revenue_assurance.recon_lines import ReconLines
from app.revenue_assurance.report_builder import (
    INTERPAY_TEMPLATE_HEADERS,
    REMARKS_COLUMN,
    TCS_TEMPLATE_HEADERS,
    VODA_TEMPLATE_HEADERS,
    CancelCheck,
    _as_formula_number,
    _bold_header_row,
    _coerce_cell,
    _col,
    _mapped_values,
    _no_cancel,
    _polish_source_sheet,
    _row_check,
    _sheet_ref,
    _template_value,
    _transfer_layout,
    _write_flags_sheet,
    _xlookup,
)
from app.revenue_assurance.schemas import (
    COUNTERPARTY_SOURCES,
    REPORT_KIND_SUMMARY,
    CounterpartyRow,
    InterpayRow,
    SourceKey,
    SourceMatchOutcome,
)
from app.revenue_assurance.time_window import (
    filter_rows,
    missing_timestamp_warning,
    status_update_bounds,
    summary_bounds,
)

OvaKind = Literal["summary", "status_update"]

_APTOS = "Aptos Narrow"
_BOLD = Font(name=_APTOS, size=11, bold=True)
_TITLE_FONT = Font(name=_APTOS, size=11, bold=True)
_BODY_FONT = Font(name=_APTOS, size=11)
_ACCOUNTING = '_(* #,##0.00_);_(* \\(#,##0.00\\);_(* "-"??_);_(@_)'
_INT_FORMAT = "#,##0"
# Pivot rows B7:D29 + Grand Total ≤ 30. Summary OVA at 32–41; Status at 33–42.
_SUMMARY_MERCHANT_MAX = 23
_SUMMARY_OVA_HEADER_ROW = 32
_STATUS_OVA_HEADER_ROW = 33

# Template sheet names (case-sensitive; summary SUMIFS use these).
SHEET_SUMMARY = "summary"
SHEET_INTERPAY = "interpay"
SHEET_SHEET8 = "Sheet8"
SHEET_EPREMIT = "epremit"
SHEET_INTERPUSH = "interpush"
SHEET_TELECEL = "telecel"
SHEET_AT = "AT"
SHEET_GHIPSS = "ghipss"
SHEET_TCS = "tcs"
SHEET_BP = "BP"
SHEET_SETTLEMENT = "settlement"

OVA_SHEET_ORDER: tuple[str, ...] = (
    SHEET_SUMMARY,
    SHEET_INTERPAY,
    SHEET_SHEET8,
    SHEET_EPREMIT,
    SHEET_INTERPUSH,
    SHEET_TELECEL,
    SHEET_AT,
    SHEET_GHIPSS,
    SHEET_TCS,
    SHEET_BP,
    SHEET_SETTLEMENT,
)

_SOURCE_SHEET: dict[SourceKey, str] = {
    SourceKey.INTERPUSH: SHEET_INTERPUSH,
    SourceKey.EP_REMIT: SHEET_EPREMIT,
    SourceKey.EP_VODA: SHEET_TELECEL,
    SourceKey.AR_AIRTELTIGO: SHEET_AT,
    SourceKey.GHIPSS: SHEET_GHIPSS,
    SourceKey.TCS: SHEET_TCS,
}

# Interpay check columns AI–AM (template XLOOKUP result columns).
_INTERPAY_OVA_CHECKS: tuple[tuple[str, str, str, str], ...] = (
    ("INTERPUSH", SHEET_INTERPUSH, "C", "E"),
    ("TELECEL", SHEET_TELECEL, "E", "F"),
    ("GHIPSS", SHEET_GHIPSS, "A", "I"),
    ("TCS", SHEET_TCS, "A", "H"),
    ("EPREMIT", SHEET_EPREMIT, "C", "E"),
)

GHIPSS_OVA_HEADERS: tuple[str, ...] = (
    "Reference",
    "text",
    "FI Code",
    "FI Name",
    "Txn Type",
    "Src Account Number",
    "Dest Account Number",
    "Action Code",
    "Action Code Desc",
    "AMOUNT",
    "Transaction Date",
)

_GHIPSS_OVA_ALIASES: dict[str, tuple[str, ...]] = {
    "FI Code": ("FI Code", "Institution Code"),
    "FI Name": ("FI Name", "Institution Name"),
    "AMOUNT": ("AMOUNT", "Amount", "Transaction Amount"),
}

AT_OVA_HEADERS: tuple[str, ...] = (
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
    "Payer Previous Balance (GHC.)",
    "Payer Post Balance (GHC.) ",
    "Payee Pre Balance (GHC.) ",
    "Payee Post Balance (GHC.) ",
    "Commision Earned (GHC)",
    "PAYER FROZEN AMOUNT",
    "PAYEE FROZEN AMOUNT",
)

_AT_OVA_ALIASES: dict[str, tuple[str, ...]] = {
    "Transaction Id": ("Transaction Id", "reference_number"),
    "Reference Number": ("Reference Number", "EXT_TXN_NUMBER"),
    "Transaction Date & Time": ("Transaction Date & Time", "TRANSFER_DATE"),
    "Source Name": ("Source Name",),
    "Source Mobile Number": ("Source Mobile Number", "account_id"),
    "Destination Name": ("Destination Name", "ATTR_1_NAME"),
    "Destination Mobile Number": ("Destination Mobile Number", "SECOND_PARTY_ACCOUNT_ID"),
    "Destination Category": ("Destination Category",),
    "Transaction Type": ("Transaction Type", "service_type"),
    "Transaction Status": ("Transaction Status", "transfer_Status"),
    "Transaction Amount (GHC.)": ("Transaction Amount (GHC.)", "approved_value"),
    "E-levy Charge": ("E-levy Charge",),
}

BP_HEADERS: tuple[str, ...] = (
    "Id",
    "External id",
    "Date",
    "Status",
    "Type",
    "Provider category",
    "From",
    "From account",
    "From name",
    "From handler name",
    "To",
    "To account",
    "To name",
    "To handler name",
)

SETTLEMENT_HEADERS: tuple[str, ...] = (
    "TRANSACTION_DATE",
    "TRANSACTION_ID",
    "AMOUNT",
    "NARRATION",
    "LINKED_TRANSACTION_ID",
    "SOURCE_BANK_ACCT_NO",
    "SOURCE_BANK_ACCT_TITLE",
    "DESTINATION_BANK_ACCT_NO",
    "DESTINATION_BANK_ACCT_TITLE",
    "DEST_SORT_CODE",
    "DEST_BANK_BRANCH_CODE",
)

_AMOUNT_FCY_INDEX = INTERPAY_TEMPLATE_HEADERS.index("Amount Fcy")  # column O


def ova_summary_filename(run_date: date, run_id: int) -> str:
    return f"MERCHANT_OVA_SUMMARY_{run_date:%d_%m_%Y}_run{run_id}.xlsx"


def ova_status_filename(run_date: date, run_id: int) -> str:
    return f"MERCHANT_OVA_STATUS_{run_date:%d_%m_%Y}_run{run_id}.xlsx"


def _clock_label(as_of: datetime) -> str:
    hour = as_of.hour % 12 or 12
    suffix = "AM" if as_of.hour < 12 else "PM"
    return f"{hour}{suffix}"


def report_title(kind: OvaKind, run_date: date, as_of: datetime) -> str:
    if kind == REPORT_KIND_SUMMARY:
        return f"MERCHANT & OVA REPORT AS AT {_clock_label(as_of)} ({run_date:%d.%m.%Y})"
    return f"MERCHANT & OVA REPORT AS AT {run_date:%d.%m.%Y}"


def _ip_status_lookup(key_letter: str, row_idx: int, *, ip_key: str = "C") -> str:
    ip = _sheet_ref(SHEET_INTERPAY)
    return _xlookup(
        f"{key_letter}{row_idx}",
        _col(ip, ip_key),
        _col(ip, "X"),
    )


def _interpay_ova_check_formulas(row_idx: int) -> list[str]:
    formulas: list[str] = []
    for _, sheet_name, lookup_letter, result_letter in _INTERPAY_OVA_CHECKS:
        ref = _sheet_ref(sheet_name)
        formulas.append(
            _xlookup(
                f"C{row_idx}",
                _col(ref, lookup_letter),
                _col(ref, result_letter),
            )
        )
    return formulas


def _filter_all(
    interpay_rows: list[InterpayRow],
    outcomes: dict[SourceKey, SourceMatchOutcome],
    start: datetime,
    end: datetime,
) -> tuple[list[InterpayRow], dict[SourceKey, SourceMatchOutcome], list[str]]:
    warnings: list[str] = []
    kept_ip, missing_ip = filter_rows(SourceKey.INTERPAY, interpay_rows, start, end)
    note = missing_timestamp_warning(SourceKey.INTERPAY, missing_ip)
    if note:
        warnings.append(note)

    filtered: dict[SourceKey, SourceMatchOutcome] = {}
    for source in COUNTERPARTY_SOURCES:
        outcome = outcomes.get(source)
        if outcome is None:
            continue
        kept, missing = filter_rows(source, outcome.rows, start, end)
        filtered[source] = replace(outcome, rows=kept)
        note = missing_timestamp_warning(source, missing)
        if note:
            warnings.append(note)
    return kept_ip, filtered, warnings


def _pivot_label(row: InterpayRow, *, by_merchant: bool) -> str:
    if by_merchant:
        return to_text(first_value(row.raw, ("Merchant Name",))) or "(blank)"
    return to_text(first_value(row.raw, ("OVA Name",))) or row.ova_name or "(blank)"


def _merchant_pivot(
    interpay_rows: list[InterpayRow],
    *,
    by_merchant: bool = False,
    max_rows: int | None = None,
) -> list[tuple[str, int, Decimal]]:
    """Aggregate SUCCESS Interpay rows by Merchant Name (or OVA Name when asked)."""
    counts: dict[str, int] = defaultdict(int)
    totals: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    for row in interpay_rows:
        if row.status != STATUS_SUCCESS and normalize_generic(row.status_raw) != STATUS_SUCCESS:
            continue
        label = _pivot_label(row, by_merchant=by_merchant)
        amount = to_decimal(first_value(row.raw, ("Amount Fcy",))) or Decimal("0")
        counts[label] += 1
        totals[label] += amount
    ranked = sorted(counts, key=lambda name: (-totals[name], name.lower()))
    if max_rows is not None:
        ranked = ranked[:max_rows]
    return [(name, counts[name], totals[name]) for name in ranked]


def build_merchant_ova_report(
    path: Path,
    *,
    kind: OvaKind,
    run_date: date,
    as_of: datetime,
    interpay_rows: list[InterpayRow],
    outcomes: dict[SourceKey, SourceMatchOutcome],
    flags: list[FlagRecord] | None = None,
    lines: ReconLines | None = None,
    check_cancel: CancelCheck | None = None,
) -> list[str]:
    """Write one Merchant & OVA workbook. Returns missing-timestamp warnings.

    Source tabs are time-windowed. Sheet1 uses the full (unfiltered) match set
    so exception pastes match cashout for the same staged files.
    """
    check = check_cancel or _no_cancel
    if kind == REPORT_KIND_SUMMARY:
        start, end = summary_bounds(run_date, as_of)
    else:
        start, end = status_update_bounds(run_date)

    kept_ip, kept_outcomes, warnings = _filter_all(interpay_rows, outcomes, start, end)

    workbook = Workbook()
    default_sheet = workbook.active
    if default_sheet is not None:
        workbook.remove(default_sheet)
    workbook.calculation.fullCalcOnLoad = True

    check()
    _write_summary_sheet(workbook, kind=kind, run_date=run_date, as_of=as_of, interpay_rows=kept_ip)
    check()
    _write_interpay_sheet(workbook, kept_ip, check, sheet_name=SHEET_INTERPAY)
    check()
    _write_sheet8(workbook)
    check()
    _write_transfer_sheet(
        workbook, SourceKey.EP_REMIT, kept_outcomes.get(SourceKey.EP_REMIT), check
    )
    check()
    _write_transfer_sheet(
        workbook, SourceKey.INTERPUSH, kept_outcomes.get(SourceKey.INTERPUSH), check
    )
    check()
    _write_telecel_sheet(workbook, kept_outcomes.get(SourceKey.EP_VODA), check)
    check()
    _write_at_sheet(workbook, kept_outcomes.get(SourceKey.AR_AIRTELTIGO), check)
    check()
    _write_ghipss_sheet(workbook, kept_outcomes.get(SourceKey.GHIPSS), check)
    check()
    _write_tcs_sheet(workbook, kept_outcomes.get(SourceKey.TCS), check)
    check()
    _write_headers_only(workbook, SHEET_BP, BP_HEADERS)
    check()
    _write_headers_only(workbook, SHEET_SETTLEMENT, SETTLEMENT_HEADERS)
    check()
    # Full match set — same flags cashout would raise for these files.
    _write_flags_sheet(
        workbook,
        lines=lines,  # type: ignore[arg-type]
        flags=flags or [],
        interpay_rows=interpay_rows,
        outcomes=outcomes,
        check=check,
    )

    workbook.active = 0

    check()
    path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(path)
    return warnings


def _write_headers_only(workbook: Workbook, name: str, headers: tuple[str, ...]) -> None:
    sheet = workbook.create_sheet(name)
    sheet.append(list(headers))
    _bold_header_row(sheet)


def _write_sheet8(workbook: Workbook) -> None:
    """Auxiliary Interpay paste — headers only; hidden like the Status-update template."""
    sheet = workbook.create_sheet(SHEET_SHEET8)
    sheet.append([*INTERPAY_TEMPLATE_HEADERS, "interpush", "telecel", "ghipss", "tcs"])
    _bold_header_row(sheet)
    sheet.sheet_state = "hidden"


def _write_interpay_sheet(
    workbook: Workbook,
    interpay_rows: list[InterpayRow],
    check: CancelCheck,
    *,
    sheet_name: str,
) -> None:
    sheet = workbook.create_sheet(sheet_name)
    check_headers = [header for header, *_ in _INTERPAY_OVA_CHECKS]
    sheet.append([*INTERPAY_TEMPLATE_HEADERS, *check_headers])
    _bold_header_row(sheet)
    for offset, row in enumerate(interpay_rows):
        row_idx = offset + 2
        _row_check(check, row_idx)
        values = _mapped_values(INTERPAY_TEMPLATE_HEADERS, row.raw)
        values[_AMOUNT_FCY_INDEX] = _as_formula_number(values[_AMOUNT_FCY_INDEX])
        sheet.append([*values, *_interpay_ova_check_formulas(row_idx)])
    _polish_source_sheet(sheet)


def _write_transfer_sheet(
    workbook: Workbook,
    source: SourceKey,
    outcome: SourceMatchOutcome | None,
    check: CancelCheck,
) -> None:
    sheet = workbook.create_sheet(_SOURCE_SHEET[source])
    rows = outcome.rows if outcome else []
    data_headers = _transfer_layout(source, rows)
    display = [display_header(h) for h in data_headers]
    # Status-update template: interpush AZ header is "IP"; epremit AZ is blank.
    check_header = "IP" if source is SourceKey.INTERPUSH else None
    sheet.append([*display, check_header])
    _bold_header_row(sheet)
    if not rows:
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
                values.append(_as_formula_number(raw_val if raw_val not in (None, "") else row.key))
            else:
                values.append(_coerce_transfer_cell(header, row))
        sheet.append([*values, _ip_status_lookup("C", row_idx)])
    _polish_source_sheet(sheet, source)


def _coerce_transfer_cell(header: str, row: CounterpartyRow) -> Any:
    return _coerce_cell(header, get_value(row.raw, header))


def _write_telecel_sheet(
    workbook: Workbook, outcome: SourceMatchOutcome | None, check: CancelCheck
) -> None:
    """EP Voda layout with Reference at E and IP check at M. Paid In rows kept."""
    sheet = workbook.create_sheet(SHEET_TELECEL)
    sheet.append([*VODA_TEMPLATE_HEADERS, "IP"])
    _bold_header_row(sheet)
    rows = outcome.rows if outcome else []
    for offset, row in enumerate(rows):
        row_idx = offset + 2
        _row_check(check, row_idx)
        values = []
        for header in VODA_TEMPLATE_HEADERS:
            if header == "Reference":
                raw_val = get_value(row.raw, header)
                values.append(_as_formula_number(raw_val if raw_val not in (None, "") else row.key))
            else:
                values.append(_template_value(SourceKey.EP_VODA, header, row.raw))
        sheet.append([*values, _ip_status_lookup("E", row_idx)])
    _polish_source_sheet(sheet, SourceKey.EP_VODA)


def _write_at_sheet(
    workbook: Workbook, outcome: SourceMatchOutcome | None, check: CancelCheck
) -> None:
    sheet = workbook.create_sheet(SHEET_AT)
    sheet.append([*AT_OVA_HEADERS, "REMARKS"])
    _bold_header_row(sheet)
    rows = outcome.rows if outcome else []
    for offset, row in enumerate(rows):
        row_idx = offset + 2
        _row_check(check, row_idx)
        values = [_at_value(header, row.raw) for header in AT_OVA_HEADERS]
        # Join is Interpay Ref Number (B) vs AT Reference Number (B).
        sheet.append([*values, _ip_status_lookup("B", row_idx, ip_key="B")])


def _at_value(header: str, raw: dict[str, Any]) -> Any:
    aliases = _AT_OVA_ALIASES.get(header, (header,))
    value = first_value(raw, aliases)
    if header == "Transaction Amount (GHC.)":
        return _as_formula_number(value)
    return value


def _write_ghipss_sheet(
    workbook: Workbook, outcome: SourceMatchOutcome | None, check: CancelCheck
) -> None:
    sheet = workbook.create_sheet(SHEET_GHIPSS)
    sheet.append([*GHIPSS_OVA_HEADERS, "interpay"])
    _bold_header_row(sheet)
    rows = outcome.rows if outcome else []
    for offset, row in enumerate(rows):
        row_idx = offset + 2
        _row_check(check, row_idx)
        values: list[Any] = []
        for header in GHIPSS_OVA_HEADERS:
            if header == "text":
                values.append(f'=TEXT(A{row_idx},"0")')
                continue
            aliases = _GHIPSS_OVA_ALIASES.get(header, (header,))
            value = first_value(row.raw, aliases)
            if header == "AMOUNT":
                value = _as_formula_number(value)
            values.append(value)
        sheet.append([*values, _ip_status_lookup("A", row_idx)])
    # Autofilter + accounting on J (AMOUNT). Do not use cashout GHIPSS polish (F).
    if sheet.max_row >= 1 and sheet.max_column >= 1:
        last_col = get_column_letter(sheet.max_column)
        sheet.auto_filter.ref = f"A1:{last_col}{sheet.max_row}"
    for row_idx in range(2, sheet.max_row + 1):
        sheet[f"J{row_idx}"].number_format = _ACCOUNTING


def _write_tcs_sheet(
    workbook: Workbook, outcome: SourceMatchOutcome | None, check: CancelCheck
) -> None:
    """TCS A–J data; K blank (IP XLOOKUP); L = REMARKS flag types (cashout style)."""
    sheet = workbook.create_sheet(SHEET_TCS)
    sheet.append([*TCS_TEMPLATE_HEADERS, None, REMARKS_COLUMN])
    _bold_header_row(sheet)
    rows = outcome.rows if outcome else []
    for offset, row in enumerate(rows):
        row_idx = offset + 2
        _row_check(check, row_idx)
        values = [
            _template_value(SourceKey.TCS, header, row.raw) for header in TCS_TEMPLATE_HEADERS
        ]
        remark = ""
        if outcome is not None:
            remark = ", ".join(f.value for f in outcome.row_flags.get(row.row_number, []))
        sheet.append([*values, _ip_status_lookup("A", row_idx), remark])
    _polish_source_sheet(sheet, SourceKey.TCS)


def _write_summary_sheet(
    workbook: Workbook,
    *,
    kind: OvaKind,
    run_date: date,
    as_of: datetime,
    interpay_rows: list[InterpayRow],
) -> None:
    sheet = workbook.create_sheet(SHEET_SUMMARY)
    is_summary = kind == REPORT_KIND_SUMMARY
    sheet["B3"] = report_title(kind, run_date, as_of)
    sheet["B3"].font = _TITLE_FONT
    sheet.merge_cells("B3:H3")
    sheet["B4"] = "Status"
    sheet["B4"].font = _BODY_FONT
    sheet["C4"] = "SUCCESS"
    sheet["C4"].font = _BODY_FONT
    sheet["B6"] = "Row Labels"
    sheet["C6"] = "Count of OVA Name"
    sheet["D6"] = "Sum of Amount Fcy"
    for cell in ("B6", "C6", "D6"):
        sheet[cell].font = _BOLD
    sheet.sheet_view.showGridLines = False

    pivot = _merchant_pivot(
        interpay_rows,
        by_merchant=True,
        max_rows=_SUMMARY_MERCHANT_MAX,
    )
    data_start = 7
    grand_count = 0
    grand_sum = Decimal("0")
    for offset, (name, count, total) in enumerate(pivot):
        row_idx = data_start + offset
        sheet[f"B{row_idx}"] = name
        sheet[f"B{row_idx}"].font = _BODY_FONT
        sheet[f"C{row_idx}"] = count
        sheet[f"C{row_idx}"].number_format = _INT_FORMAT
        sheet[f"D{row_idx}"] = float(total)
        sheet[f"D{row_idx}"].number_format = _ACCOUNTING
        grand_count += count
        grand_sum += total
    total_row = data_start + len(pivot)
    sheet[f"B{total_row}"] = "Grand Total"
    sheet[f"C{total_row}"] = grand_count
    sheet[f"C{total_row}"].number_format = _INT_FORMAT
    sheet[f"D{total_row}"] = float(grand_sum)
    sheet[f"D{total_row}"].number_format = _ACCOUNTING
    sheet[f"B{total_row}"].font = _BOLD

    # BP OVA mini-block: template SUMIFS; BP sheet stays headers-only until BluPay staged.
    sheet["H6"] = "Description"
    sheet["I6"] = "BP OVA"
    sheet["H6"].font = _BOLD
    sheet["I6"].font = _BOLD
    sheet["H7"] = "OPENING BALANCE"
    sheet["I7"] = 0
    sheet["I7"].number_format = _ACCOUNTING
    sheet["H8"] = "TRANSFER IN "
    sheet["I8"] = (
        '=SUMIFS(BP!AW:AW,BP!E:E,"DEBIT",BP!D:D,"SUCCESSFUL")'
        '+SUMIFS(BP!AW:AW,BP!E:E,"TRANSFER",BP!D:D,"SUCCESSFUL",BP!M:M,"BLUPAY",BP!AW:AW,">0")'
        '+SUMIFS(BP!AW:AW,BP!E:E,"Payment",BP!D:D,"SUCCESSFUL",BP!M:M,"BLUPAY",BP!AW:AW,">0")'
    )
    sheet["H9"] = "TRANSFER OUT "
    sheet["I9"] = (
        '=SUMIFS(BP!AW:AW,BP!E:E,"TRANSFER",BP!D:D,"SUCCESSFUL",BP!I:I,"BLUPAY",BP!AW:AW,"<0")'
    )
    sheet["H10"] = "CLOSING"
    sheet["I10"] = "=I7+I8+I9-I12"
    sheet["I10"].number_format = _ACCOUNTING
    sheet["H12"] = "Fees"
    sheet["I12"] = "=SUM(BP!Y:Y)"

    # Summary CURRENT: OVA at 32–41. Status-update: OVA at 33–42 (Merchant Name pivot).
    ova_header = _SUMMARY_OVA_HEADER_ROW if is_summary else _STATUS_OVA_HEADER_ROW
    _write_ova_block(sheet, ova_header)


def _write_ova_block(sheet: Worksheet, header_row: int) -> None:
    """Port Status-update rows 33–42 onto ``header_row`` … ``header_row+9``."""
    open_row = header_row + 1
    in_row = header_row + 2
    out_row = header_row + 3
    settle_row = header_row + 4
    ova_row = header_row + 5
    close_row = header_row + 6
    usage_row = header_row + 8
    var_row = header_row + 9

    sheet[f"D{header_row}"] = "Airteltigo"
    sheet[f"E{header_row}"] = "Ghipss"
    sheet[f"F{header_row}"] = "Interpush"
    sheet[f"G{header_row}"] = "Telecel"
    sheet[f"H{header_row}"] = "Epremit"
    sheet[f"I{header_row}"] = "Total"
    for letter in "DEFGHI":
        sheet[f"{letter}{header_row}"].font = _BOLD

    sheet[f"B{open_row}"] = "OPENING BALANCE"
    for letter in "DEFGH":
        sheet[f"{letter}{open_row}"] = 0

    sheet[f"B{in_row}"] = "TRANSFER IN"
    sheet[f"F{in_row}"] = '=SUMIF(interpush!O:O,"Interpush ova",interpush!AX:AX)'
    sheet[f"G{in_row}"] = '=SUMIFS(telecel!H:H,telecel!M:M,"#N/A",telecel!F:F,"COMPLETED")'
    sheet[f"H{in_row}"] = '=SUMIF(epremit!O:O,"EMERGENT REMITTANCE",epremit!AX:AX)'
    sheet[f"I{in_row}"] = f"=SUM(D{in_row}:H{in_row})"

    sheet[f"B{out_row}"] = "TRANSFER OUT"
    sheet.merge_cells(start_row=out_row, start_column=2, end_row=ova_row, end_column=2)
    sheet[f"C{out_row}"] = "Interpay Transactions"
    sheet[f"D{out_row}"] = f"=D{usage_row}"
    sheet[f"E{out_row}"] = (
        '=SUMIFS(ghipss!J:J,ghipss!I:I,"approved",ghipss!L:L,"success")'
        '+SUMIFS(tcs!F:F,tcs!H:H,"000",tcs!K:K,"SUCCESS")'
    )
    sheet[f"F{out_row}"] = (
        '=-SUMIFS(interpush!AX:AX,interpush!E:E,"Successful",'
        'interpush!F:F,"transfer",interpush!AZ:AZ,"success")'
    )
    sheet[f"G{out_row}"] = '=-SUMIFS(telecel!I:I,telecel!F:F,"completed",telecel!M:M,"success")'
    sheet[f"H{out_row}"] = (
        '=-SUMIFS(epremit!AX:AX,epremit!E:E,"Successful",'
        'epremit!F:F,"transfer",epremit!AZ:AZ,"success")'
    )
    sheet[f"I{out_row}"] = f"=SUM(D{out_row}:H{out_row})"

    sheet[f"C{settle_row}"] = "Settlement"
    sheet[f"D{settle_row}"] = 0
    sheet[f"E{settle_row}"] = (
        '=SUMIFS(ghipss!J:J,ghipss!L:L,"#N/A",ghipss!I:I,"Approved",ghipss!B:B,"4*****")'
    )
    for letter in "FGH":
        sheet[f"{letter}{settle_row}"] = 0
    sheet[f"I{settle_row}"] = f"=SUM(D{settle_row}:H{settle_row})"

    sheet[f"C{ova_row}"] = "OVA to OVA movement"
    sheet[f"D{ova_row}"] = (
        '=SUMIFS(AT!K:K,AT!I:I,"DEALLOCATE",AT!J:J,"ts",AT!T:T,"#n/a")'
        '+SUMIFS(AT!K:K,AT!I:I,"OPTW",AT!J:J,"ts")'
    )
    sheet[f"E{ova_row}"] = 0
    sheet[f"F{ova_row}"] = (
        '=SUMIFS(interpush!AX:AX,interpush!AZ:AZ,"#N/A",interpush!AX:AX,"<0",'
        'interpush!K:K,"Interpush OVA",interpush!B:B,"<>br***")'
    )
    sheet[f"G{ova_row}"] = 0
    sheet[f"H{ova_row}"] = (
        '=SUMIFS(epremit!AX:AX,epremit!F:F,"TRANSFER",epremit!AZ:AZ,"#N/A",'
        'epremit!J:J,"EMERGENT REMITTANCE",epremit!AX:AX,"<0")'
    )
    sheet[f"I{ova_row}"] = f"=SUM(D{ova_row}:H{ova_row})"

    sheet[f"B{close_row}"] = "CLOSING BALANCE"
    sheet[f"D{close_row}"] = f"=D{open_row}-D{usage_row}"
    for letter in "FGH":
        sheet[f"{letter}{close_row}"] = 0

    sheet[f"B{usage_row}"] = "TOTAL USAGE"
    sheet[f"D{usage_row}"] = (
        '=SUMIFS(interpay!O:O,interpay!AA:AA,"Airtel",interpay!X:X,"SUCCESS",interpay!AK:AK,"#N/A")'
    )
    sheet[f"E{usage_row}"] = f"=E{out_row}+E{settle_row}+E{ova_row}"
    sheet[f"F{usage_row}"] = f"=F{open_row}+F{in_row}+(F{settle_row}+F{ova_row})-F{close_row}"
    sheet[f"G{usage_row}"] = f"=G{open_row}+G{in_row}+(G{settle_row}+G{ova_row})-G{close_row}"
    sheet[f"H{usage_row}"] = f"=H{open_row}+H{in_row}+H{ova_row}-H{close_row}"
    sheet[f"I{usage_row}"] = f"=SUM(D{usage_row}:H{usage_row})"

    sheet[f"B{var_row}"] = "VARIANCE"
    sheet[f"D{var_row}"] = f"=D{usage_row}-D{out_row}"
    sheet[f"E{var_row}"] = '=SUMIFS(ghipss!J:J,ghipss!I:I,"Approved",ghipss!B:B,"1***")'
    sheet[f"F{var_row}"] = f"=F{usage_row}-F{out_row}"
    sheet[f"G{var_row}"] = f"=G{usage_row}-G{out_row}"
    sheet[f"H{var_row}"] = f"=H{out_row}-H{usage_row}"
    sheet[f"I{var_row}"] = f"=SUM(D{var_row}:H{var_row})"
    # Column I in this block is Total (SUM of OVAs). BP OVA formulas live in I6–I12.
    for row_idx in (open_row, in_row, out_row, settle_row, ova_row, close_row, usage_row, var_row):
        for letter in "DEFGHI":
            cell = sheet[f"{letter}{row_idx}"]
            if cell.value is None:
                continue
            cell.number_format = _ACCOUNTING
            if not (cell.font and cell.font.bold):
                cell.font = _BODY_FONT
    for letter in "DEFGHI":
        sheet[f"{letter}{header_row}"].font = _BOLD
    for label_cell in (
        f"B{open_row}",
        f"B{in_row}",
        f"B{out_row}",
        f"B{close_row}",
        f"B{usage_row}",
        f"B{var_row}",
        f"C{out_row}",
        f"C{settle_row}",
        f"C{ova_row}",
    ):
        sheet[label_cell].font = _BODY_FONT if not sheet[label_cell].font.bold else _BOLD
