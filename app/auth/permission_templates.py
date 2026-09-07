"""Code-defined permission templates — expand to fixed catalog keys only.

Not admin-creatable. Downstream tool/RAG/workflow code must never depend on
template names; only atomic permission keys matter at enforcement time.
"""

from __future__ import annotations

from typing import TypedDict


class PermissionTemplate(TypedDict):
    department: str
    permissions: list[str]


PERMISSION_TEMPLATES: dict[str, PermissionTemplate] = {
    "finance_fullaccess": {
        "department": "finance",
        "permissions": [
            "finance.read",
            "finance.analyze",
            "finance.generate_reports",
            "finance.send_email",
        ],
    },
    "revenue_assurance_fullaccess": {
        "department": "revenue_assurance",
        "permissions": [
            "revenue_assurance.read",
            "revenue_assurance.analyze",
            "revenue_assurance.generate_reports",
            "revenue_assurance.send_email",
        ],
    },
    "hr_fullaccess": {
        "department": "hr",
        "permissions": [
            "hr.read",
            "hr.draft_documents",
        ],
    },
    "bd_fullaccess": {
        "department": "bd",
        "permissions": [
            "bd.read",
            "bd.analyze",
        ],
    },
    "compliance_fullaccess": {
        "department": "compliance",
        "permissions": [
            "compliance.read",
            "compliance.analyze",
        ],
    },
    "audit_fullaccess": {
        "department": "audit",
        "permissions": [
            "audit.read",
            "audit.analyze",
        ],
    },
}


def get_template(name: str) -> PermissionTemplate | None:
    return PERMISSION_TEMPLATES.get(name)


def list_template_names() -> list[str]:
    return sorted(PERMISSION_TEMPLATES.keys())
