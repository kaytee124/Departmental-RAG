"""Deterministic matching engine and row-level flag production (brief §2, §3).

Forward pass (per counterparty): internal rows are skipped entirely, duplicates
are detected within the counterparty's own file, then each remaining row is
looked up against Interpay using the source's join spec. Comparison depth is
capability-gated: GHIPSS is presence-only and can never emit STATUS_MISMATCH
or AMOUNT_MISMATCH.

Reverse pass: Interpay rows routed to a counterparty (via the config-driven
OVA Name map) that no counterparty row matched become MISSING_IN_COUNTERPARTY.
Sheet1 additionally suppresses those presence misses when the same Transaction
ID / System Trans ID / Interpay Ref Number already exists on any OVA file.
"""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal

from app.revenue_assurance.flags import FlagRecord, FlagType
from app.revenue_assurance.matching.join_keys import (
    INDEX_SYSTEM_TRANS_ID,
    JOIN_SPECS,
    JoinSpec,
)
from app.revenue_assurance.matching.status_rules import STATUS_SUCCESS
from app.revenue_assurance.parsers import interpay, interpush
from app.revenue_assurance.parsers.base import get_value, to_key, to_text
from app.revenue_assurance.schemas import (
    CounterpartyRow,
    InterpayRow,
    SourceKey,
    SourceMatchOutcome,
)

_LEADING_LETTERS = re.compile(r"^[A-Za-z]+")

AMOUNT_TOLERANCE = Decimal("0.005")


def _amount_text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def build_interpay_indexes(
    rows: list[InterpayRow],
) -> tuple[dict[str, list[InterpayRow]], dict[str, list[InterpayRow]]]:
    by_trans_id: dict[str, list[InterpayRow]] = defaultdict(list)
    by_ref: dict[str, list[InterpayRow]] = defaultdict(list)
    for row in rows:
        if row.system_trans_id:
            by_trans_id[row.system_trans_id].append(row)
        if row.ref_number:
            by_ref[row.ref_number].append(row)
    return dict(by_trans_id), dict(by_ref)


def _lookup(
    spec: JoinSpec,
    key: str,
    by_trans_id: dict[str, list[InterpayRow]],
    by_ref: dict[str, list[InterpayRow]],
) -> InterpayRow | None:
    """Try each configured Interpay index in order; a hit on any counts as found."""
    for index_name in spec.interpay_indexes:
        index = by_trans_id if index_name == INDEX_SYSTEM_TRANS_ID else by_ref
        hits = index.get(key)
        if hits:
            return hits[0]
    return None


def match_source(
    source: SourceKey,
    rows: list[CounterpartyRow],
    by_trans_id: dict[str, list[InterpayRow]],
    by_ref: dict[str, list[InterpayRow]],
) -> SourceMatchOutcome:
    spec = JOIN_SPECS[source]
    flags: list[FlagRecord] = []
    row_flags: dict[int, list[FlagType]] = defaultdict(list)
    matched_interpay: set[int] = set()
    row_matches: dict[int, InterpayRow] = {}

    active = [row for row in rows if not row.internal]

    # DUPLICATE — same key more than once within this source's own file.
    keyed: dict[str, list[CounterpartyRow]] = defaultdict(list)
    for row in active:
        if row.key:
            keyed[row.key].append(row)
    for key, group in keyed.items():
        if len(group) > 1:
            row_numbers = ", ".join(str(r.row_number) for r in group)
            flags.append(
                FlagRecord(
                    flag=FlagType.DUPLICATE,
                    detail=f"Key {key} appears {len(group)} times (rows {row_numbers})",
                    source=source.value,
                    key=key,
                    row_number=group[0].row_number,
                    amount=_amount_text(group[0].amount),
                )
            )
            for row in group:
                row_flags[row.row_number].append(FlagType.DUPLICATE)

    for row in active:
        interpay_row = _lookup(spec, row.key, by_trans_id, by_ref) if row.key else None
        if interpay_row is None:
            detail = (
                f"Key {row.key} not found in Interpay"
                if row.key
                else f"Row {row.row_number} has no join key"
            )
            flags.append(
                FlagRecord(
                    flag=FlagType.MISSING_IN_INTERPAY,
                    detail=detail,
                    source=source.value,
                    key=row.key,
                    row_number=row.row_number,
                    amount=_amount_text(row.amount),
                )
            )
            row_flags[row.row_number].append(FlagType.MISSING_IN_INTERPAY)
            continue

        matched_interpay.add(interpay_row.row_number)
        row_matches[row.row_number] = interpay_row

        if (
            spec.compare_status
            and row.status is not None
            and interpay_row.status is not None
            and row.status != interpay_row.status
        ):
            flags.append(
                FlagRecord(
                    flag=FlagType.STATUS_MISMATCH,
                    detail=(
                        f"{source.value} says {row.status_raw!r} but Interpay says "
                        f"{interpay_row.status_raw!r}"
                    ),
                    source=source.value,
                    key=row.key,
                    row_number=row.row_number,
                    amount=_amount_text(row.amount),
                )
            )
            row_flags[row.row_number].append(FlagType.STATUS_MISMATCH)

        if (
            spec.compare_amount
            and row.amount is not None
            and interpay_row.net_to_customer is not None
        ):
            # The real workbook's rule is sum-to-zero: counterparty amounts are
            # negative (money leaving the OVA), Interpay Net To Customer is
            # positive, and DIF = amount + amt-in-IP must be 0.
            residual = row.amount + interpay_row.net_to_customer
            if abs(residual) > AMOUNT_TOLERANCE:
                flags.append(
                    FlagRecord(
                        flag=FlagType.AMOUNT_MISMATCH,
                        detail=(
                            f"{source.value} amount {row.amount} + Interpay "
                            f"{interpay_row.net_to_customer} = {residual} (expected 0)"
                        ),
                        source=source.value,
                        key=row.key,
                        row_number=row.row_number,
                        amount=_amount_text(row.amount),
                    )
                )
                row_flags[row.row_number].append(FlagType.AMOUNT_MISMATCH)

    return SourceMatchOutcome(
        source=source,
        rows=rows,
        flags=flags,
        row_flags=dict(row_flags),
        matched_interpay_rows=matched_interpay,
        row_matches=row_matches,
    )


def map_ova_to_source(ova_name: str | None, ova_map: dict[str, list[str]]) -> SourceKey | None:
    """Resolve an Interpay OVA Name to a counterparty via config substrings.

    Longest pattern wins so e.g. "Interpush OVA" matches "interpush" and a
    pattern such as "ep remit" beats a shorter overlapping one. Unmapped
    names are skipped — no reverse check for them.
    """
    if not ova_name:
        return None
    name = ova_name.strip().lower()
    best: tuple[int, str] | None = None
    for source_key, patterns in ova_map.items():
        for pattern in patterns:
            pattern_lower = pattern.strip().lower()
            found = pattern_lower and pattern_lower in name
            if found and (best is None or len(pattern_lower) > best[0]):
                best = (len(pattern_lower), source_key)
    if best is None:
        return None
    try:
        return SourceKey(best[1])
    except ValueError:
        return None


def missing_in_counterparty_flags(
    interpay_rows: list[InterpayRow],
    outcomes: dict[SourceKey, SourceMatchOutcome],
    ova_map: dict[str, list[str]],
) -> list[FlagRecord]:
    """Reverse check: successful Interpay rows absent from their counterparty file.

    Failed Interpay rows are skipped — a payout Interpay itself failed is not
    expected to appear on the counterparty side.
    """
    flags: list[FlagRecord] = []
    for row in interpay_rows:
        if row.status != STATUS_SUCCESS:
            continue
        source = map_ova_to_source(row.ova_name, ova_map)
        if source is None or source not in outcomes:
            continue
        if row.row_number not in outcomes[source].matched_interpay_rows:
            flags.append(
                FlagRecord(
                    flag=FlagType.MISSING_IN_COUNTERPARTY,
                    detail=(
                        f"Interpay row {row.row_number} (OVA {row.ova_name!r}) "
                        f"not found in {source.value}"
                    ),
                    source=source.value,
                    key=row.system_trans_id or row.ref_number,
                    row_number=row.row_number,
                    amount=_amount_text(row.net_to_customer),
                )
            )
    return flags


def _add_key(target: set[str], value: object) -> None:
    key = to_key(value)
    if key:
        target.add(key)


def interpay_id_set(row: InterpayRow) -> set[str]:
    """Transaction ID, System Trans ID, and Interpay Ref Number for one ledger row."""
    ids: set[str] = set()
    _add_key(ids, row.system_trans_id)
    _add_key(ids, row.ref_number)
    _add_key(ids, get_value(row.raw, interpay.TRANSACTION_ID_HEADER))
    return ids


def all_interpay_ids(rows: list[InterpayRow]) -> set[str]:
    ids: set[str] = set()
    for row in rows:
        ids.update(interpay_id_set(row))
    return ids


def _counterparty_keys(row: CounterpartyRow) -> set[str]:
    keys: set[str] = set()
    _add_key(keys, row.key)
    if row.source is SourceKey.INTERPUSH:
        external = to_text(get_value(row.raw, interpush.EXTERNAL_ID_HEADER))
        if external:
            _add_key(keys, _LEADING_LETTERS.sub("", external, count=1))
    return keys


def collect_ova_keys_by_source(
    outcomes: dict[SourceKey, SourceMatchOutcome],
) -> dict[SourceKey, set[str]]:
    """Non-internal join keys per OVA file (plus Interpush External id)."""
    by_source: dict[SourceKey, set[str]] = {}
    for source, outcome in outcomes.items():
        keys: set[str] = set()
        for row in outcome.rows:
            if row.internal:
                continue
            keys.update(_counterparty_keys(row))
        by_source[source] = keys
    return by_source


def ids_found_on_ovas(
    ids: set[str],
    ova_keys: dict[SourceKey, set[str]],
    *,
    exclude: SourceKey | None = None,
) -> bool:
    if not ids:
        return False
    for source, keys in ova_keys.items():
        if exclude is not None and source is exclude:
            continue
        if ids & keys:
            return True
    return False


def sheet1_skip_interpay_missing(
    row: InterpayRow,
    ova_keys: dict[SourceKey, set[str]],
) -> bool:
    """True when a reverse-check miss already sits on any OVA file."""
    return ids_found_on_ovas(interpay_id_set(row), ova_keys)


def sheet1_drop_missing_in_interpay(
    row: CounterpartyRow,
    *,
    ova_keys: dict[SourceKey, set[str]],
    interpay_ids: set[str],
) -> bool:
    """True when a forward-check miss is already on Interpay or another OVA."""
    keys = _counterparty_keys(row)
    if not keys:
        return False
    if keys & interpay_ids:
        return True
    return ids_found_on_ovas(keys, ova_keys, exclude=row.source)
