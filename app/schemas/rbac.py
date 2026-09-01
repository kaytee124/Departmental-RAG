"""RBAC admin request/response schemas."""

from pydantic import BaseModel, ConfigDict, Field


class RoleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    department: str | None = Field(
        default=None,
        description="Phase 1 path key, or null for a global role",
    )
    description: str | None = None

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "name": "Analyst",
                    "department": "revenue_assurance",
                    "description": "Read and analyse recon runs",
                }
            ]
        }
    )


class RoleOut(BaseModel):
    id: int
    name: str
    department: str | None
    description: str | None
    permissions: list[str] = Field(default_factory=list)

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "id": 12,
                    "name": "User",
                    "department": "revenue_assurance",
                    "description": None,
                    "permissions": [
                        "revenue_assurance.read",
                        "revenue_assurance.analyze",
                    ],
                }
            ]
        },
    )


class PermissionOut(BaseModel):
    id: int
    key: str
    description: str | None

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "id": 21,
                    "key": "revenue_assurance.generate_reports",
                    "description": "Download recon workbooks",
                }
            ]
        },
    )


class GrantPermissionsRequest(BaseModel):
    permission_keys: list[str] = Field(min_length=1)

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "permission_keys": [
                        "revenue_assurance.read",
                        "revenue_assurance.generate_reports",
                    ]
                }
            ]
        }
    )


class ApplyTemplateRequest(BaseModel):
    template: str = Field(min_length=1, description="Named permission template key")

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"template": "revenue_assurance_manager"}]}
    )
