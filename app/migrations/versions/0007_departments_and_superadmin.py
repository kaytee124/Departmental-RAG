"""Departments table, department_id FKs, Superadmin permission, Admin rename.

Revision ID: 0007
Revises: 0006
Create Date: 2026-09-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEED_DEPARTMENTS = (
    ("finance", "Finance", False),
    ("revenue_assurance", "Revenue Assurance", False),
    ("hr", "Human Resources", True),
    ("bd", "Business Development", True),
    ("compliance", "Compliance", True),
    ("audit", "Audit", True),
)


def upgrade() -> None:
    op.create_table(
        "departments",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("rag_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key"),
    )
    op.create_index("ix_departments_key", "departments", ["key"])

    conn = op.get_bind()
    for key, display_name, rag_enabled in SEED_DEPARTMENTS:
        conn.execute(
            sa.text(
                "INSERT INTO departments (key, display_name, rag_enabled, is_active) "
                "VALUES (:key, :display_name, :rag, true)"
            ),
            {"key": key, "display_name": display_name, "rag": rag_enabled},
        )

    op.add_column("roles", sa.Column("department_id", sa.Integer(), nullable=True))
    op.create_index("ix_roles_department_id", "roles", ["department_id"])
    op.create_foreign_key(
        "fk_roles_department_id",
        "roles",
        "departments",
        ["department_id"],
        ["id"],
    )
    conn.execute(
        sa.text(
            "UPDATE roles SET department_id = ("
            "SELECT id FROM departments WHERE departments.key = roles.department"
            ") WHERE department IS NOT NULL"
        )
    )
    op.drop_constraint("uq_roles_name_department", "roles", type_="unique")
    op.drop_index("ix_roles_department", table_name="roles")
    op.drop_column("roles", "department")
    op.create_unique_constraint(
        "uq_roles_name_department_id",
        "roles",
        ["name", "department_id"],
    )

    op.add_column("users", sa.Column("department_id", sa.Integer(), nullable=True))
    op.create_index("ix_users_department_id", "users", ["department_id"])
    op.create_foreign_key(
        "fk_users_department_id",
        "users",
        "departments",
        ["department_id"],
        ["id"],
    )
    conn.execute(
        sa.text(
            "UPDATE users SET department_id = ("
            "SELECT id FROM departments WHERE departments.key = users.department"
            ")"
        )
    )
    op.drop_index("ix_users_department", table_name="users")
    op.drop_column("users", "department")

    conn.execute(
        sa.text(
            "INSERT INTO permissions (key, description) "
            "SELECT CAST(:key AS VARCHAR), CAST(:description AS VARCHAR) "
            "WHERE NOT EXISTS (SELECT 1 FROM permissions WHERE key = :key)"
        ),
        {
            "key": "admin.departments.manage",
            "description": "Create and update platform departments",
        },
    )

    # Rename legacy Admin → Superadmin and ensure departments.manage grant.
    conn.execute(
        sa.text(
            "UPDATE roles SET name = 'Superadmin', "
            "description = 'Global department-less platform administrator' "
            "WHERE name = 'Admin' AND department_id IS NULL"
        )
    )
    conn.execute(
        sa.text(
            "INSERT INTO role_permissions (role_id, permission_id) "
            "SELECT r.id, p.id FROM roles r "
            "CROSS JOIN permissions p "
            "WHERE r.name = 'Superadmin' AND r.department_id IS NULL "
            "AND p.key = 'admin.departments.manage' "
            "AND NOT EXISTS ("
            "  SELECT 1 FROM role_permissions rp "
            "  WHERE rp.role_id = r.id AND rp.permission_id = p.id"
            ")"
        )
    )


def downgrade() -> None:
    conn = op.get_bind()

    op.add_column("users", sa.Column("department", sa.String(length=64), nullable=True))
    conn.execute(
        sa.text(
            "UPDATE users SET department = ("
            "SELECT key FROM departments WHERE departments.id = users.department_id"
            ")"
        )
    )
    conn.execute(sa.text("UPDATE users SET department = 'finance' WHERE department IS NULL"))
    op.alter_column("users", "department", nullable=False)
    op.drop_constraint("fk_users_department_id", "users", type_="foreignkey")
    op.drop_index("ix_users_department_id", table_name="users")
    op.drop_column("users", "department_id")
    op.create_index("ix_users_department", "users", ["department"])

    op.add_column("roles", sa.Column("department", sa.String(length=64), nullable=True))
    conn.execute(
        sa.text(
            "UPDATE roles SET department = ("
            "SELECT key FROM departments WHERE departments.id = roles.department_id"
            ")"
        )
    )
    op.drop_constraint("uq_roles_name_department_id", "roles", type_="unique")
    op.drop_constraint("fk_roles_department_id", "roles", type_="foreignkey")
    op.drop_index("ix_roles_department_id", table_name="roles")
    op.drop_column("roles", "department_id")
    op.create_index("ix_roles_department", "roles", ["department"])
    op.create_unique_constraint(
        "uq_roles_name_department",
        "roles",
        ["name", "department"],
    )

    conn.execute(
        sa.text(
            "UPDATE roles SET name = 'Admin', "
            "description = 'Global administrator role (bootstrap)' "
            "WHERE name = 'Superadmin' AND department IS NULL"
        )
    )
    conn.execute(
        sa.text(
            "DELETE FROM role_permissions WHERE permission_id IN "
            "(SELECT id FROM permissions WHERE key = 'admin.departments.manage')"
        )
    )
    conn.execute(sa.text("DELETE FROM permissions WHERE key = 'admin.departments.manage'"))

    op.drop_index("ix_departments_key", table_name="departments")
    op.drop_table("departments")
