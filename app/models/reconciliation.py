"""Reconciliation run + input-file ORM models (Phase 3, RA cashout recon)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class ReconciliationRun(Base):
    __tablename__ = "reconciliation_runs"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    # "queued" | "running" | "completed" | "failed" | "cancelled"
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    # Set by POST /runs/{id}/cancel; the engine polls it between work units and
    # finishes with status "cancelled" when it sees the flag.
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # Touched by the engine at every cancel checkpoint while the run executes. A
    # "running" row with a stale heartbeat has lost its worker (see reap_stale_runs).
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)  # "manual" | "auto"
    # "daily" | "weekly" — weekly applies the GHIPSS success-only rule.
    run_type: Mapped[str] = mapped_column(
        String(8), nullable=False, default="daily", server_default="daily"
    )
    # "cashout" | "summary" | "status_update" — exactly one workbook per run.
    report_kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="cashout", server_default="cashout"
    )
    triggered_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    flags_summary: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # Individual FlagRecord dicts (Phase 5) — structured Layer 1 output for Claude Layer 2.
    flags: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    totals: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    report_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # Merchant & OVA workbooks (midnight→as_of summary, full-day status). Only one
    # of report_path / summary_report_path / status_report_path is set per run.
    summary_report_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    status_report_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    files: Mapped[list[ReconciliationFile]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class ReconciliationFile(Base):
    __tablename__ = "reconciliation_files"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("reconciliation_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_key: Mapped[str] = mapped_column(String(32), nullable=False)
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    business_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    staged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    run: Mapped[ReconciliationRun] = relationship(back_populates="files")
