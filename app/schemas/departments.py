"""Department admin request/response schemas."""

from pydantic import BaseModel, ConfigDict, Field


class DepartmentCreate(BaseModel):
    key: str = Field(
        min_length=2,
        max_length=64,
        description="Stable path slug (lowercase alphanumeric/underscore)",
        examples=["legal"],
    )
    display_name: str = Field(min_length=1, max_length=128, examples=["Legal"])
    description: str | None = None
    rag_enabled: bool = Field(
        default=True,
        description="When true, Knowledge Search/Ask and RAG agent routes are enabled",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "key": "legal",
                    "display_name": "Legal",
                    "description": "Legal department",
                    "rag_enabled": True,
                }
            ]
        }
    )


class DepartmentUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    description: str | None = None
    is_active: bool | None = None
    rag_enabled: bool | None = None

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"display_name": "Legal Affairs", "is_active": True, "rag_enabled": True}]
        }
    )


class DepartmentOut(BaseModel):
    id: int
    key: str
    display_name: str
    description: str | None
    is_active: bool
    rag_enabled: bool

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "id": 7,
                    "key": "legal",
                    "display_name": "Legal",
                    "description": "Legal department",
                    "is_active": True,
                    "rag_enabled": True,
                }
            ]
        },
    )
