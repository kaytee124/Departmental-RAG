"""Parser registry — one parser per source (brief §7)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from app.revenue_assurance.parsers import (
    ar_airteltigo,
    ep_remit,
    ep_voda,
    ghipss,
    interpay,
    interpush,
    tcs,
)
from app.revenue_assurance.schemas import CounterpartyRow, InterpayRow, SourceKey

COUNTERPARTY_PARSERS: dict[SourceKey, Callable[[Path], list[CounterpartyRow]]] = {
    SourceKey.INTERPUSH: interpush.parse,
    SourceKey.EP_REMIT: ep_remit.parse,
    SourceKey.GHIPSS: ghipss.parse,
    SourceKey.TCS: tcs.parse,
    SourceKey.AR_AIRTELTIGO: ar_airteltigo.parse,
    SourceKey.EP_VODA: ep_voda.parse,
}


def parse_interpay(path: Path) -> list[InterpayRow]:
    return interpay.parse(path)


def parse_counterparty_source(source: SourceKey, path: Path) -> list[CounterpartyRow]:
    return COUNTERPARTY_PARSERS[source](path)
