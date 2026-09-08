"""Role ORM — department-scoped or global (Superadmin)."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("name", "department_id", name="uq_roles_name_department_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    # NULL = global (Superadmin). Otherwise FK to departments.
    department_id: Mapped[int | None] = mapped_column(
        ForeignKey("departments.id"),
        nullable=True,
        index=True,
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    users: Mapped[list["User"]] = relationship(back_populates="role")  # noqa: F821
    department_rel: Mapped["Department | None"] = relationship(  # noqa: F821
        back_populates="roles"
    )
    permission_links: Mapped[list["RolePermission"]] = relationship(  # noqa: F821
        back_populates="role",
        cascade="all, delete-orphan",
    )

    @property
    def department_key(self) -> str | None:
        if self.department_rel is not None:
            return self.department_rel.key
        return None
