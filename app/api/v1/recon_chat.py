"""Stub platform chat APIs: mock S3 paths → recon → artifact download."""

from __future__ import annotations

import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse

from app.api.deps import DbSession, get_app_settings, require_any_permission, require_permission
from app.core.config import Settings
from app.integrations.claude.client import get_claude_client
from app.integrations.mock_s3 import MockS3Store, parse_s3_uri
from app.models.user import User
from app.revenue_assurance.chat_store import ChatArtifact, ChatFileRef, ChatSession, ChatStore
from app.revenue_assurance.runner import execute_run
from app.revenue_assurance.schemas import SourceKey
from app.schemas.recon_chat import (
    ChatArtifactOut,
    ChatCreateResponse,
    ChatFileOut,
    ChatFilesRegisterRequest,
    ChatOut,
    ChatUploadResponse,
    GenerateReportRequest,
    GenerateReportResponse,
)

router = APIRouter(prefix="/revenue-assurance", tags=["recon-chat"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

ReconReadUser = Annotated[
    User,
    Depends(require_any_permission("revenue_assurance.read", "revenue_assurance.analyze")),
]
ReconReportUser = Annotated[User, Depends(require_permission("revenue_assurance.generate_reports"))]
AppSettings = Annotated[Settings, Depends(get_app_settings)]

_VALID_SOURCES = {item.value for item in SourceKey}


def _s3(settings: Settings) -> MockS3Store:
    return MockS3Store(Path(settings.mock_s3_root), default_bucket=settings.mock_s3_bucket)


def _chats(settings: Settings) -> ChatStore:
    return ChatStore(Path(settings.mock_s3_root))


def _download_url(s3_path: str) -> str:
    return f"/revenue-assurance/artifacts/download?path={quote(s3_path, safe='')}"


def _artifact_out(artifact: ChatArtifact | None) -> ChatArtifactOut | None:
    if artifact is None:
        return None
    return ChatArtifactOut(
        s3_path=artifact.s3_path,
        download_url=artifact.download_url,
        filename=artifact.filename,
        run_id=artifact.run_id,
        created_at=artifact.created_at,
    )


def _chat_out(chat: ChatSession) -> ChatOut:
    return ChatOut(
        chat_id=chat.chat_id,
        created_at=chat.created_at,
        files=[
            ChatFileOut(
                source_key=item.source_key,
                s3_path=item.s3_path,
                original_filename=item.original_filename,
            )
            for item in chat.files
        ],
        last_prompt=chat.last_prompt,
        last_assistant_message=chat.last_assistant_message,
        artifact=_artifact_out(chat.artifact),
    )


def _require_chat(store: ChatStore, chat_id: str) -> ChatSession:
    chat = store.get(chat_id)
    if chat is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Chat {chat_id} not found",
        )
    return chat


def _validate_source(source_key: str) -> SourceKey:
    if source_key not in _VALID_SOURCES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown source_key: {source_key}",
        )
    return SourceKey(source_key)


@router.post(
    "/chats",
    response_model=ChatCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a recon chat session",
    description=(
        "Starts a platform chat that will hold mock-S3 file paths for one recon.\n\n"
        '**Sample response:** `{"chat_id":"…","created_at":"2026-08-10T12:00:00Z"}`'
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Missing revenue_assurance.read/analyze"},
    },
)
def create_chat(settings: AppSettings, user: ReconReadUser) -> ChatCreateResponse:
    chat = _chats(settings).create(user_id=user.id)
    return ChatCreateResponse(chat_id=chat.chat_id, created_at=chat.created_at)


@router.get(
    "/chats/{chat_id}",
    response_model=ChatOut,
    summary="Get chat metadata, files, and latest artifact",
    description=(
        "**Sample response:** chat with `files[]`, optional `last_prompt` / "
        "`last_assistant_message`, and `artifact` when a report has been generated."
    ),
    responses={404: {"description": "Chat not found"}},
)
def get_chat(chat_id: str, settings: AppSettings, _user: ReconReadUser) -> ChatOut:
    return _chat_out(_require_chat(_chats(settings), chat_id))


@router.post(
    "/chats/{chat_id}/files",
    response_model=ChatOut,
    summary="Register mock-S3 paths on a chat",
    description=(
        "Associates Interpay/OVA object URIs with the chat. Objects must already exist "
        "in mock S3 (use `/upload` first, or seed the store in tests).\n\n"
        "**Sample request:** see `ChatFilesRegisterRequest` example "
        "(interpay + ghipss paths).\n\n"
        "**Sample response:** updated `ChatOut` with `files[]`."
    ),
    responses={
        400: {"description": "Unknown source or object missing"},
        404: {"description": "Chat not found"},
    },
)
def register_files(
    chat_id: str,
    body: ChatFilesRegisterRequest,
    settings: AppSettings,
    _user: ReconReadUser,
) -> ChatOut:
    store = _chats(settings)
    s3 = _s3(settings)
    chat = _require_chat(store, chat_id)
    for item in body.files:
        _validate_source(item.source_key)
        try:
            parse_s3_uri(item.s3_path)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if not s3.exists(item.s3_path):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Object not found in mock S3: {item.s3_path}",
            )
        filename = item.original_filename or Path(parse_s3_uri(item.s3_path).key).name
        store.upsert_file(
            chat,
            ChatFileRef(
                source_key=item.source_key,
                s3_path=item.s3_path,
                original_filename=filename,
            ),
        )
        chat = _require_chat(store, chat_id)
    return _chat_out(chat)


@router.post(
    "/chats/{chat_id}/upload",
    response_model=ChatUploadResponse,
    summary="Upload a source file into mock S3 and register it",
    description=(
        "Multipart form: `source_key` + `file`. Writes bytes to "
        "`s3://{bucket}/{chat_id}/incoming/{filename}` and registers the path.\n\n"
        "**Sample form fields:** `source_key=interpay`, `file=@Interpay.xlsx`\n\n"
        "**Sample response:** `s3_path` plus updated `chat`."
    ),
    responses={400: {"description": "Unknown source_key"}, 404: {"description": "Chat not found"}},
)
async def upload_file(
    chat_id: str,
    settings: AppSettings,
    _user: ReconReadUser,
    source_key: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
) -> ChatUploadResponse:
    source = _validate_source(source_key)
    store = _chats(settings)
    s3 = _s3(settings)
    chat = _require_chat(store, chat_id)
    filename = file.filename or f"{source.value}.bin"
    key = f"{chat_id}/incoming/{filename}"
    uri = s3.build_uri(key)
    data = await file.read()
    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty upload")
    s3.put_bytes(uri, data)
    store.upsert_file(
        chat,
        ChatFileRef(source_key=source.value, s3_path=uri, original_filename=filename),
    )
    chat = _require_chat(store, chat_id)
    return ChatUploadResponse(
        source_key=source.value,
        s3_path=uri,
        original_filename=filename,
        chat=_chat_out(chat),
    )


@router.post(
    "/chats/{chat_id}/generate-report",
    response_model=GenerateReportResponse,
    summary="Run recon from chat paths and publish an artifact",
    description=(
        "Mock Claude acknowledges the prompt. Backend materialises registered mock-S3 "
        "objects to a temp folder, calls the existing reconciliation engine, writes the "
        "workbook back to mock S3, and returns an artifact `download_url` for the UI.\n\n"
        "**Sample request:** "
        '`{"prompt":"Generate the cashout recon for 10 Aug","run_date":"2026-08-10"}`\n\n'
        "**Sample response:** `run_id`, `assistant_message`, `claude_mocked: true`, "
        "`artifact`, optional `flags_summary` / `totals`."
    ),
    responses={
        400: {"description": "No files registered"},
        401: {"description": "Not authenticated"},
        403: {"description": "Missing permission"},
        404: {"description": "Chat not found"},
        500: {"description": "Reconciliation failed"},
    },
)
def generate_report(
    chat_id: str,
    body: GenerateReportRequest,
    db: DbSession,
    settings: AppSettings,
    user: ReconReadUser,
) -> GenerateReportResponse:
    store = _chats(settings)
    s3 = _s3(settings)
    chat = _require_chat(store, chat_id)
    if not chat.files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Register or upload at least one source file before generating a report",
        )

    claude = get_claude_client(settings.claude_client_mode)
    claude_response = claude.generate(
        system_prompt=(
            "You are the Revenue Assurance agent on the Enterprise AI Platform. "
            "When the user asks for a cashout reconciliation report, confirm you will "
            "build the workbook from the files attached to this chat and attach it as "
            "an artifact."
        ),
        user_message=body.prompt,
        department="revenue_assurance",
    )
    assistant_message = (
        claude_response.content[0].text
        if claude_response.content
        else ("I'll generate the cashout reconciliation workbook from the files on this chat.")
    )
    # Prefer a clear stub message when Claude is mocked so FE demos read naturally.
    if settings.claude_client_mode == "mock":
        assistant_message = (
            "I'll generate the cashout reconciliation workbook from the files "
            "registered on this chat and attach it as an artifact."
        )

    run_date = body.run_date or datetime.now(UTC).date()
    with tempfile.TemporaryDirectory(prefix=f"recon-chat-{chat_id}-") as tmp:
        tmp_dir = Path(tmp)
        staged: dict[SourceKey, Path] = {}
        for ref in chat.files:
            source = SourceKey(ref.source_key)
            dest = tmp_dir / "incoming" / ref.original_filename
            try:
                s3.materialise_to(ref.s3_path, dest)
            except FileNotFoundError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=str(exc),
                ) from exc
            staged[source] = dest

        try:
            run = execute_run(
                db,
                files=staged,
                run_date=run_date,
                trigger="chat",
                triggered_by_user_id=user.id,
                settings=settings,
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Reconciliation run failed: {exc}",
            ) from exc

        if run.status == "cancelled":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Reconciliation run {run.id} was cancelled before the workbook was written",
            )
        if not run.report_path or not Path(run.report_path).is_file():
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Run completed but no report workbook was written",
            )

        report_name = f"GENERATED_CASHOUT_RECON_{run_date:%d.%m.%Y}.xlsx"
        artifact_uri = s3.build_uri(f"{chat_id}/outgoing/{report_name}")
        s3.put_file(artifact_uri, Path(run.report_path))

    artifact = ChatArtifact(
        s3_path=artifact_uri,
        download_url=_download_url(artifact_uri),
        filename=report_name,
        run_id=run.id,
    )
    chat.last_prompt = body.prompt
    chat.last_assistant_message = assistant_message
    chat.artifact = artifact
    store.save(chat)

    artifact_out = ChatArtifactOut(
        s3_path=artifact.s3_path,
        download_url=artifact.download_url,
        filename=artifact.filename,
        run_id=artifact.run_id,
        created_at=artifact.created_at,
    )
    return GenerateReportResponse(
        chat_id=chat.chat_id,
        run_id=run.id,
        assistant_message=assistant_message,
        claude_mocked=settings.claude_client_mode == "mock",
        artifact=artifact_out,
        flags_summary=run.flags_summary,
        totals=run.totals,
    )


@router.get(
    "/chats/{chat_id}/artifact",
    response_model=ChatArtifactOut,
    summary="Get the latest report artifact for a chat",
    description=(
        "**Sample response:** `s3_path`, `download_url`, `filename`, optional `run_id`.\n\n"
        "**Errors:** `404` if no report has been generated yet."
    ),
    responses={404: {"description": "Chat or artifact not found"}},
)
def get_artifact(
    chat_id: str,
    settings: AppSettings,
    _user: ReconReadUser,
) -> ChatArtifactOut:
    chat = _require_chat(_chats(settings), chat_id)
    out = _artifact_out(chat.artifact)
    if out is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No artifact for chat {chat_id}",
        )
    return out


@router.get(
    "/artifacts/download",
    summary="Download a mock-S3 artifact by path",
    description=(
        "Frontend artifact picker: stream bytes from mock S3.\n\n"
        "**Sample query:** "
        "`?path=s3://ep-ai-recon/{chat_id}/outgoing/GENERATED_CASHOUT_RECON_10.08.2026.xlsx`\n\n"
        "**Sample response:** `.xlsx` binary. Requires `revenue_assurance.generate_reports`."
    ),
    responses={
        200: {"content": {XLSX_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}}},
        403: {"description": "Missing revenue_assurance.generate_reports"},
        404: {"description": "Object not found"},
    },
)
def download_artifact(
    settings: AppSettings,
    _user: ReconReportUser,
    path: Annotated[str, Query(description="Full mock S3 URI")],
) -> FileResponse:
    s3 = _s3(settings)
    try:
        parse_s3_uri(path)
        local = s3.local_path(path)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return FileResponse(
        local,
        media_type=XLSX_MEDIA_TYPE,
        filename=local.name,
    )
