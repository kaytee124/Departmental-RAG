"""Role ORM — one role belongs to at most one department (Admin may be global)."""

from datetime import datetime

from sqlalchemy import DateTime, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (UniqueConstraint("name", "department", name="uq_roles_name_department"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    # NULL = global (Admin). Otherwise Phase 1 path key: finance | revenue_assurance | hr
    department: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    users: Mapped[list["User"]] = relationship(back_populates="role")  # noqa: F821
    permission_links: Mapped[list["RolePermission"]] = relationship(  # noqa: F821
        back_populates="role",
        cascade="all, delete-orphan",
    )
