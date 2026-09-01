"""Seed starter User/Manager roles per department (Phase 2 §4.4b).

Revision ID: 0003
Revises: 0002
Create Date: 2026-07-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STARTER = [
    ("finance", "User", ["finance.read"]),
    (
        "finance",
        "Manager",
        [
            "finance.read",
            "finance.analyze",
            "finance.generate_reports",
            "finance.send_email",
        ],
    ),
    ("revenue_assurance", "User", ["revenue_assurance.read"]),
    (
        "revenue_assurance",
        "Manager",
        [
            "revenue_assurance.read",
            "revenue_assurance.analyze",
            "revenue_assurance.generate_reports",
            "revenue_assurance.send_email",
        ],
    ),
    ("hr", "User", ["hr.read"]),
    ("hr", "Manager", ["hr.read", "hr.draft_documents"]),
]


def upgrade() -> None:
    conn = op.get_bind()
    roles = sa.table(
        "roles",
        sa.column("id", sa.Integer),
        sa.column("name", sa.String),
        sa.column("department", sa.String),
        sa.column("description", sa.Text),
    )
    role_permissions = sa.table(
        "role_permissions",
        sa.column("role_id", sa.Integer),
        sa.column("permission_id", sa.Integer),
    )
    permissions = sa.table(
        "permissions",
        sa.column("id", sa.Integer),
        sa.column("key", sa.String),
    )

    for department, role_name, keys in STARTER:
        result = conn.execute(
            sa.insert(roles)
            .values(
                name=role_name,
                department=department,
                description=f"Seeded {role_name} role for {department}",
            )
            .returning(roles.c.id)
        )
        role_id = result.scalar_one()
        for key in keys:
            perm_id = conn.execute(
                sa.select(permissions.c.id).where(permissions.c.key == key)
            ).scalar_one()
            conn.execute(
                sa.insert(role_permissions).values(
                    role_id=role_id,
                    permission_id=perm_id,
                )
            )


def downgrade() -> None:
    conn = op.get_bind()
    for department, role_name, _ in STARTER:
        conn.execute(
            sa.text(
                "DELETE FROM role_permissions WHERE role_id IN "
                "(SELECT id FROM roles WHERE name = :name AND department = :dept)"
            ),
            {"name": role_name, "dept": department},
        )
        conn.execute(
            sa.text("DELETE FROM roles WHERE name = :name AND department = :dept"),
            {"name": role_name, "dept": department},
        )
