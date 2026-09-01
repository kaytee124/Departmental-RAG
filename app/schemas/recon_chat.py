"""Request/response models for stub recon-chat + mock S3 flow."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field


class ChatCreateResponse(BaseModel):
    chat_id: str
    created_at: str

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "chat_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
                    "created_at": "2026-08-10T12:00:00Z",
                }
            ]
        }
    )


class ChatFileIn(BaseModel):
    source_key: str = Field(
        description=(
            "Counterparty key: interpay, interpush, ghipss, tcs, ar_airteltigo, ep_voda, ep_remit"
        )
    )
    s3_path: str = Field(description="Mock S3 URI already holding the file bytes")
    original_filename: str | None = Field(
        default=None, description="Display name; defaults to the URI basename"
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "source_key": "interpay",
                    "s3_path": (
                        "s3://ep-ai-recon/3fa85f64-5717-4562-b3fc-2c963f66afa6/"
                        "incoming/Interpay_10.08.2026.xlsx"
                    ),
                    "original_filename": "Interpay_10.08.2026.xlsx",
                }
            ]
        }
    )


class ChatFilesRegisterRequest(BaseModel):
    files: list[ChatFileIn] = Field(min_length=1)

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "files": [
                        {
                            "source_key": "interpay",
                            "s3_path": ("s3://ep-ai-recon/chat-1/incoming/Interpay.xlsx"),
                            "original_filename": "Interpay.xlsx",
                        },
                        {
                            "source_key": "ghipss",
                            "s3_path": "s3://ep-ai-recon/chat-1/incoming/GHIPSS.xlsx",
                            "original_filename": "GHIPSS.xlsx",
                        },
                    ]
                }
            ]
        }
    )


class ChatFileOut(BaseModel):
    source_key: str
    s3_path: str
    original_filename: str


class ChatArtifactOut(BaseModel):
    s3_path: str
    download_url: str
    filename: str
    run_id: int | None = None
    created_at: str | None = None

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "s3_path": (
                        "s3://ep-ai-recon/chat-1/outgoing/GENERATED_CASHOUT_RECON_10.08.2026.xlsx"
                    ),
                    "download_url": (
                        "/revenue-assurance/artifacts/download?path="
                        "s3%3A%2F%2Fep-ai-recon%2Fchat-1%2Foutgoing%2F"
                        "GENERATED_CASHOUT_RECON_10.08.2026.xlsx"
                    ),
                    "filename": "GENERATED_CASHOUT_RECON_10.08.2026.xlsx",
                    "run_id": 42,
                    "created_at": "2026-08-10T12:05:00Z",
                }
            ]
        }
    )


class ChatOut(BaseModel):
    chat_id: str
    created_at: str
    files: list[ChatFileOut] = Field(default_factory=list)
    last_prompt: str | None = None
    last_assistant_message: str | None = None
    artifact: ChatArtifactOut | None = None

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "chat_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
                    "created_at": "2026-08-10T12:00:00Z",
                    "files": [
                        {
                            "source_key": "interpay",
                            "s3_path": "s3://ep-ai-recon/chat-1/incoming/Interpay.xlsx",
                            "original_filename": "Interpay.xlsx",
                        }
                    ],
                    "last_prompt": None,
                    "last_assistant_message": None,
                    "artifact": None,
                }
            ]
        }
    )


class ChatUploadResponse(BaseModel):
    source_key: str
    s3_path: str
    original_filename: str
    chat: ChatOut


class GenerateReportRequest(BaseModel):
    prompt: str = Field(
        default="Generate the cashout reconciliation report for the uploaded files.",
        min_length=1,
        description="Natural-language instruction shown to mock Claude and stored on the chat",
    )
    run_date: date | None = Field(
        default=None,
        description="Business date for the workbook title; defaults to today (UTC)",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "prompt": "Generate the cashout recon for 10 August and flag GHIPSS misses",
                    "run_date": "2026-08-10",
                }
            ]
        }
    )


class GenerateReportResponse(BaseModel):
    chat_id: str
    run_id: int
    assistant_message: str
    claude_mocked: bool = True
    artifact: ChatArtifactOut
    flags_summary: dict[str, int] | None = None
    totals: dict | None = None

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "chat_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
                    "run_id": 42,
                    "assistant_message": (
                        "I'll generate the cashout reconciliation workbook from the "
                        "files registered on this chat and attach it as an artifact."
                    ),
                    "claude_mocked": True,
                    "artifact": {
                        "s3_path": (
                            "s3://ep-ai-recon/chat-1/outgoing/"
                            "GENERATED_CASHOUT_RECON_10.08.2026.xlsx"
                        ),
                        "download_url": (
                            "/revenue-assurance/artifacts/download?path="
                            "s3%3A%2F%2Fep-ai-recon%2Fchat-1%2Foutgoing%2Freport.xlsx"
                        ),
                        "filename": "GENERATED_CASHOUT_RECON_10.08.2026.xlsx",
                        "run_id": 42,
                        "created_at": "2026-08-10T12:05:00Z",
                    },
                    "flags_summary": {"MISSING_IN_INTERPAY": 3},
                    "totals": {"reconciliation": {"C40": 90.0}},
                }
            ]
        }
    )
