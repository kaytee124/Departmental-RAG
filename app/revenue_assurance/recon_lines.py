"""Template-faithful Reconciliation line items.

Recomputes the real workbook's "Reconciliation " sheet numbers from RAW source
columns plus our own matching — never trusting the workbook's derived check
columns (its ``interpush`` check column joined the wrong Interpay column, Ref
Number, and matched zero rows). Cell coordinates in comments refer to the
template layout that report_builder writes back out.

All text filters are case-insensitive against raw cell text: the data carries
CASHIN / SUCCESS / Paid while the template formulas say "cashin" / "success" /
"paid".

Corrections vs the template's own formulas (kept deliberately):
- E24 counts TCS failed codes 100 AND 999 (template wrote only 999; equal
  results on the inspected day).
- C9 / C28 skip internal transfers — an OVA-to-OVA movement is not expected in
  Interpay, so counting it as "missing in IP" would replicate a template bug.
- C20 (GHIPSS BAT unmatched) is always 0. Analyst files omit those rows from
  the GHIPSS sheet so the template SUMIF returns 0; we keep the rows (and
  Sheet1 flags) but do not roll BAT into the Interpay column.
- E38 (Access BAT) renders as a label with 0 — ACCESS is out of scope and the
  template's own formula there is structurally broken.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.revenue_assurance.flags import FlagRecord, FlagType
from app.revenue_assurance.matching.engine import map_ova_to_source
from app.revenue_assurance.matching.status_rules import STATUS_FAILED, STATUS_SUCCESS
from app.revenue_assurance.parsers import ar_airteltigo, ep_remit, interpay, interpush
from app.revenue_assurance.parsers.base import get_value
from app.revenue_assurance.schemas import (
    InterpayRow,
    SourceKey,
    SourceMatchOutcome,
)

ZERO = Decimal("0")
CONTROL_TOLERANCE = Decimal("0.005")

# Raw Interpay status text used by the template's own filter criteria.
IP_STATUS_SUCCESS = "success"
IP_STATUS_CONFLICT = "conflict at gateway"
# Interpay exports have shipped both spellings of the conflict status.
IP_STATUS_CONFLICT_ALIASES: tuple[str, ...] = (IP_STATUS_CONFLICT, "conflictatgw")
IP_PAID = "paid"
IP_UNPAID = "un-paid"


def _lower(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().lower()


def is_ip_conflict(status_raw: Any) -> bool:
    return _lower(status_raw) in IP_STATUS_CONFLICT_ALIASES


@dataclass
class ReconLines:
    """One value per wired template cell (see cell comments)."""

    interpay_total: Decimal  # C5  Total transaction on Interpay
    interpush_total: Decimal  # E8  Total successful transactions on Interpush
    interpush_missing_in_ip: Decimal  # C9  present in Interpush but n/a IP
    ip_missing_in_interpush: Decimal  # G10 in IP but n/a in Interpush (computed)
    ep_remit_total: Decimal  # E13 Total transactions on EP Remit
    ep_remit_missing_in_ip: Decimal  # C14 in EP Remit but N/A in IP
    ghipss_total: Decimal  # E17 Total Successful transactions on GHIPSS
    ip_missing_in_ghipss: Decimal  # G18 in IP but n/a in GHIPSS (computed)
    ghipss_missing_in_ip: Decimal  # C20 BAT in GHIPSS but n/a in IP
    tcs_success_total: Decimal  # E23 Total successful transactions at TCS
    tcs_failed_ip_success: Decimal  # E24 failed in TCS but success in Interpay
    ep_voda_total: Decimal  # E27 Total successful transactions on EP vodafone
    ep_voda_missing_in_ip: Decimal  # C28 in EP vodafone but n/a in IP
    ip_missing_in_ep_voda: Decimal  # G30 in IP vodafone but n/a in EP (computed)
    ep_voda_duplicates: Decimal  # G31 Duplicates in EP vodafone (computed)
    ar_total: Decimal  # E34 Total successful transactions on Ep Airteltigo
    access_bat: Decimal  # E38 Access BAT — always 0, ACCESS excluded

    @property
    def interpay_column_total(self) -> Decimal:  # C39 = SUM(C5:C38)
        return (
            self.interpay_total
            + self.interpush_missing_in_ip
            + self.ep_remit_missing_in_ip
            + self.ghipss_missing_in_ip
            + self.ep_voda_missing_in_ip
        )

    @property
    def ova_column_total(self) -> Decimal:  # E39 = SUM(E5:E38)
        return (
            self.interpush_total
            + self.ep_remit_total
            + self.ghipss_total
            + self.tcs_success_total
            + self.tcs_failed_ip_success
            + self.ep_voda_total
            + self.ar_total
            + self.access_bat
        )

    @property
    def difference(self) -> Decimal:  # C40 (E40 mirrors it with the sign flipped)
        return self.interpay_column_total - self.ova_column_total

    def cells(self) -> dict[str, Decimal]:
        """Template-cell view — the keys are the workbook coordinates."""
        return {
            "C5": self.interpay_total,
            "E8": self.interpush_total,
            "C9": self.interpush_missing_in_ip,
            "G10": self.ip_missing_in_interpush,
            "E13": self.ep_remit_total,
            "C14": self.ep_remit_missing_in_ip,
            "E17": self.ghipss_total,
            "G18": self.ip_missing_in_ghipss,
            "C20": self.ghipss_missing_in_ip,
            "E23": self.tcs_success_total,
            "E24": self.tcs_failed_ip_success,
            "E27": self.ep_voda_total,
            "C28": self.ep_voda_missing_in_ip,
            "G30": self.ip_missing_in_ep_voda,
            "G31": self.ep_voda_duplicates,
            "E34": self.ar_total,
            "E38": self.access_bat,
            "C39": self.interpay_column_total,
            "E39": self.ova_column_total,
            "C40": self.difference,
            "E40": -self.difference,
        }


def _interpay_total(
    interpay_rows: list[InterpayRow],
    ova_map: dict[str, list[str]] | None = None,
    *,
    weekly: bool = False,
) -> Decimal:
    """C5: Paid+SUCCESS plus Un-Paid+CONFLICT AT GATEWAY (template's two SUMIFS).

    Weekly rule: conflict rows routed to GHIPSS (by OVA Name) are excluded —
    the weekly recon only looks at GHIPSS success on both sides.
    """
    total = ZERO
    for row in interpay_rows:
        if row.net_to_customer is None:
            continue
        is_paid = _lower(get_value(row.raw, interpay.IS_PAID_HEADER))
        status = _lower(row.status_raw)
        paid_success = is_paid == IP_PAID and status == IP_STATUS_SUCCESS
        unpaid_conflict = is_paid == IP_UNPAID and is_ip_conflict(status)
        if (
            unpaid_conflict
            and weekly
            and ova_map is not None
            and map_ova_to_source(row.ova_name, ova_map) is SourceKey.GHIPSS
        ):
            continue
        if paid_success or unpaid_conflict:
            total += row.net_to_customer
    return total


def _negative_transfer_totals(
    outcome: SourceMatchOutcome, type_header: str
) -> tuple[Decimal, Decimal]:
    """Interpush/EP Remit pattern: successful Transfer rows with negative Amount.

    Returns (total, missing_in_ip). The negatives-only filter matches the
    template's SUMIFS("<0") — the only non-negative rows in the real file are
    the internal OVA top-ups, which the internal rule excludes anyway.
    """
    total = ZERO
    missing = ZERO
    for row in outcome.rows:
        if _lower(row.status_raw) != "successful":
            continue
        if _lower(get_value(row.raw, type_header)) != "transfer":
            continue
        if row.amount is None or row.amount >= 0:
            continue
        total += -row.amount
        if not row.internal and row.row_number not in outcome.row_matches:
            missing += -row.amount
    return total, missing


def _ghipss_totals(
    outcome: SourceMatchOutcome, *, weekly: bool = False
) -> tuple[Decimal, Decimal, list[FlagRecord]]:
    """E17: matched SUCCESS (+ CONFLICT AT GATEWAY on daily runs). C20 is always 0.

    Weekly runs count success only; each matched conflict row gets a
    CONFLICT_AT_GATEWAY flag (and a Sheet1 line) instead of being totalled.
    Unmatched GHIPSS BAT (settlement/fund movement) stays on the GHIPSS sheet
    and Sheet1; it is not added to the Interpay column.
    """
    total = ZERO
    conflicts: list[FlagRecord] = []
    for row in outcome.rows:
        if row.amount is None:
            continue
        matched_ip = outcome.row_matches.get(row.row_number)
        if matched_ip is None:
            continue
        ip_status = _lower(matched_ip.status_raw)
        if ip_status == IP_STATUS_SUCCESS:
            total += row.amount
        elif is_ip_conflict(ip_status):
            if not weekly:
                total += row.amount
                continue
            conflicts.append(
                FlagRecord(
                    flag=FlagType.CONFLICT_AT_GATEWAY,
                    detail=(
                        f"GHIPSS {row.key} is {matched_ip.status_raw} in Interpay "
                        f"(row {matched_ip.row_number}); excluded from the weekly totals"
                    ),
                    source=SourceKey.GHIPSS.value,
                    key=row.key,
                    row_number=row.row_number,
                    amount=str(row.amount),
                )
            )
            outcome.row_flags.setdefault(row.row_number, []).append(FlagType.CONFLICT_AT_GATEWAY)
    return total, ZERO, conflicts


def _tcs_totals(outcome: SourceMatchOutcome) -> tuple[Decimal, Decimal]:
    """E23: code 0 (success) + success in IP; E24: failed code but success in IP."""
    success_total = ZERO
    failed_ip_success = ZERO
    for row in outcome.rows:
        if row.amount is None:
            continue
        matched_ip = outcome.row_matches.get(row.row_number)
        if matched_ip is None or _lower(matched_ip.status_raw) != IP_STATUS_SUCCESS:
            continue
        if row.status == STATUS_SUCCESS:
            success_total += row.amount
        elif row.status == STATUS_FAILED:
            failed_ip_success += row.amount
    return success_total, failed_ip_success


def _ep_voda_totals(outcome: SourceMatchOutcome) -> tuple[Decimal, Decimal, Decimal]:
    """E27 completed negatives; C28 the unmatched ones; G31 duplicate extras."""
    total = ZERO
    missing = ZERO
    duplicates = ZERO
    keyed: dict[str, int] = {}
    for row in outcome.rows:
        if row.internal:
            continue
        if row.key:
            seen = keyed.get(row.key, 0)
            if seen and row.amount is not None:
                duplicates += abs(row.amount)
            keyed[row.key] = seen + 1
        if _lower(row.status_raw) != "completed":
            continue
        if row.amount is None or row.amount >= 0:
            continue
        total += -row.amount
        if row.row_number not in outcome.row_matches:
            missing += -row.amount
    return total, missing, duplicates


def _ar_total(outcome: SourceMatchOutcome) -> Decimal:
    """E34: service_type=cashin AND transfer_Status=TS (case-insensitive).

    Other AR types (ROLLBACK, CCPREQ) stay on the AR sheet for matching but
    are not part of this recon total — same as the analyst SUMIFS.
    """
    total = ZERO
    for row in outcome.rows:
        if row.amount is None:
            continue
        service = ar_airteltigo.service_type(row.raw)
        if service != ar_airteltigo.SERVICE_CASHIN or _lower(row.status_raw) != "ts":
            continue
        total += row.amount
    return total


def _reverse_totals(
    interpay_rows: list[InterpayRow],
    outcomes: dict[SourceKey, SourceMatchOutcome],
    ova_map: dict[str, list[str]],
) -> dict[SourceKey, Decimal]:
    """G-column: successful Interpay amounts absent from their counterparty file.

    Mirrors missing_in_counterparty_flags — the template labels these rows but
    never wired amounts into them.
    """
    totals = {
        SourceKey.INTERPUSH: ZERO,
        SourceKey.GHIPSS: ZERO,
        SourceKey.EP_VODA: ZERO,
    }
    for row in interpay_rows:
        if row.status != STATUS_SUCCESS or row.net_to_customer is None:
            continue
        source = map_ova_to_source(row.ova_name, ova_map)
        if source not in totals or source not in outcomes:
            continue
        if row.row_number in outcomes[source].matched_interpay_rows:
            continue
        totals[source] += row.net_to_customer
    return totals


def compute_recon_lines(
    interpay_rows: list[InterpayRow],
    outcomes: dict[SourceKey, SourceMatchOutcome],
    ova_map: dict[str, list[str]],
    *,
    weekly: bool = False,
) -> tuple[ReconLines, list[FlagRecord]]:
    interpush_total, interpush_missing = _negative_transfer_totals(
        outcomes[SourceKey.INTERPUSH], interpush.TYPE_HEADER
    )
    ep_remit_total, ep_remit_missing = _negative_transfer_totals(
        outcomes[SourceKey.EP_REMIT], ep_remit.TYPE_HEADER
    )
    ghipss_total, ghipss_missing, conflict_flags = _ghipss_totals(
        outcomes[SourceKey.GHIPSS], weekly=weekly
    )
    tcs_success_total, tcs_failed_ip_success = _tcs_totals(outcomes[SourceKey.TCS])
    voda_total, voda_missing, voda_duplicates = _ep_voda_totals(outcomes[SourceKey.EP_VODA])
    reverse = _reverse_totals(interpay_rows, outcomes, ova_map)

    lines = ReconLines(
        interpay_total=_interpay_total(interpay_rows, ova_map, weekly=weekly),
        interpush_total=interpush_total,
        interpush_missing_in_ip=interpush_missing,
        ip_missing_in_interpush=reverse[SourceKey.INTERPUSH],
        ep_remit_total=ep_remit_total,
        ep_remit_missing_in_ip=ep_remit_missing,
        ghipss_total=ghipss_total,
        ip_missing_in_ghipss=reverse[SourceKey.GHIPSS],
        ghipss_missing_in_ip=ghipss_missing,
        tcs_success_total=tcs_success_total,
        tcs_failed_ip_success=tcs_failed_ip_success,
        ep_voda_total=voda_total,
        ep_voda_missing_in_ip=voda_missing,
        ip_missing_in_ep_voda=reverse[SourceKey.EP_VODA],
        ep_voda_duplicates=voda_duplicates,
        ar_total=_ar_total(outcomes[SourceKey.AR_AIRTELTIGO]),
        access_bat=ZERO,
    )

    flags: list[FlagRecord] = list(conflict_flags)
    if abs(lines.difference) > CONTROL_TOLERANCE:
        flags.append(
            FlagRecord(
                flag=FlagType.CONTROL_TOTAL_MISMATCH,
                detail=(
                    f"Reconciliation totals differ: Interpay column {lines.interpay_column_total} "
                    f"vs OVA column {lines.ova_column_total} "
                    f"(difference {lines.difference})"
                ),
            )
        )
    return lines, flags
