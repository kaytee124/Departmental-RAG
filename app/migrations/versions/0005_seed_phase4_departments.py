"""Seed Phase 4 department permissions and starter roles (bd/compliance/audit).

Revision ID: 0005
Revises: 0004
Create Date: 2026-09-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS = [
    ("bd.read", "Read BD agent content"),
    ("bd.analyze", "Run BD analysis"),
    ("compliance.read", "Read compliance agent content"),
    ("compliance.analyze", "Run compliance analysis"),
    ("audit.read", "Read audit agent content"),
    ("audit.analyze", "Run audit analysis"),
]

STARTER = [
    ("bd", "User", ["bd.read"]),
    ("bd", "Manager", ["bd.read", "bd.analyze"]),
    ("compliance", "User", ["compliance.read"]),
    ("compliance", "Manager", ["compliance.read", "compliance.analyze"]),
    ("audit", "User", ["audit.read"]),
    ("audit", "Manager", ["audit.read", "audit.analyze"]),
]


def upgrade() -> None:
    conn = op.get_bind()
    permissions = sa.table(
        "permissions",
        sa.column("id", sa.Integer),
        sa.column("key", sa.String),
        sa.column("description", sa.Text),
    )
    op.bulk_insert(
        permissions,
        [{"key": key, "description": desc} for key, desc in PERMISSIONS],
    )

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
    for key, _ in PERMISSIONS:
        conn.execute(sa.text("DELETE FROM permissions WHERE key = :key"), {"key": key})
