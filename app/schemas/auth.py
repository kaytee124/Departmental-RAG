"""Auth request/response schemas (PRD §7.2 identity shape)."""

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class LoginRequest(BaseModel):
    email: EmailStr = Field(description="User email (case-insensitive lookup)")
    password: str = Field(min_length=1, description="Account password")

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "email": "ra.user@example.com",
                    "password": "Password123!",
                }
            ]
        }
    )


class IdentityPayload(BaseModel):
    """Informational snapshot for the client — never trusted for authorization."""

    user: str
    department: str | None = Field(
        description="Department path key; null for Superadmin (no department affiliation)"
    )
    role: str
    permissions: list[str]

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "user": "ra.user@example.com",
                    "department": "revenue_assurance",
                    "role": "User",
                    "permissions": [
                        "revenue_assurance.read",
                        "revenue_assurance.analyze",
                    ],
                }
            ]
        }
    )


class TokenResponse(BaseModel):
    access_token: str = Field(description="JWT access token (short-lived)")
    refresh_token: str = Field(description="JWT refresh token")
    token_type: str = "bearer"
    identity: IdentityPayload

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
                    "refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
                    "token_type": "bearer",
                    "identity": {
                        "user": "ra.user@example.com",
                        "department": "revenue_assurance",
                        "role": "User",
                        "permissions": ["revenue_assurance.read"],
                    },
                }
            ]
        }
    )


class RefreshRequest(BaseModel):
    refresh_token: str = Field(description="Refresh JWT from login")

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"refresh_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."}]
        }
    )


class AccessTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "access_token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
                    "token_type": "bearer",
                }
            ]
        }
    )


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=8)
    department_id: int = Field(description="Existing active department id")
    role_id: int = Field(description="Existing role id from GET /auth/admin/roles")

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "email": "new.ra@example.com",
                    "full_name": "New RA Analyst",
                    "password": "SecurePass1!",
                    "department_id": 2,
                    "role_id": 12,
                }
            ]
        }
    )


class UserOut(BaseModel):
    id: int
    email: EmailStr
    full_name: str
    department_id: int | None
    department: str | None = Field(
        default=None,
        description="Department path key derived from department_id",
    )
    role_id: int
    is_active: bool

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "examples": [
                {
                    "id": 7,
                    "email": "new.ra@example.com",
                    "full_name": "New RA Analyst",
                    "department_id": 2,
                    "department": "revenue_assurance",
                    "role_id": 12,
                    "is_active": True,
                }
            ]
        },
    )


class UserUpdate(BaseModel):
    is_active: bool | None = None
    role_id: int | None = None
    department_id: int | None = None

    model_config = ConfigDict(
        json_schema_extra={"examples": [{"is_active": False, "role_id": 13, "department_id": 1}]}
    )
