"""Knowledge Search / Ask APIs — retrieval first; LLM optional for Ask."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.deps import (
    CurrentUser,
    DbSession,
    get_app_settings,
    get_rag_service_dep,
    require_department,
)
from app.auth import department_service, rbac_service
from app.core.config import Settings
from app.integrations.llm.ollama import OllamaError
from app.integrations.mock_s3 import parse_s3_uri
from app.models.user import User
from app.rag.artifacts import (
    artifact_belongs_to,
    content_type_for,
    s3_store,
    store_narrative,
)
from app.rag.output_intent import infer_output_kind
from app.rag.report_export import NarrativeCitation, NarrativeReport
from app.rag.scope import OutOfScopeQueryError
from app.rag.service import AskLlm, RAGService
from app.schemas.agent import AgentQueryResponse, AskArtifactOut, Citation

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

RAGServiceDep = Annotated[RAGService, Depends(get_rag_service_dep)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]

DepartmentPath = Annotated[
    str,
    Path(
        description=(
            "Department knowledge namespace (active DB department with rag_enabled). "
            "Must match the authenticated user's department."
        ),
        examples=["hr"],
    ),
]


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(
        ...,
        min_length=1,
        description=(
            "Natural-language search question about this department's documents. "
            "Must stay in-scope (no general trivia; no other-department topics)."
        ),
        examples=["How many annual leave days do employees get?"],
    )
    top_k: int = Field(
        default=5,
        ge=1,
        le=50,
        description="Maximum number of passages to return after ranking.",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "query": "How many annual leave days do employees get?",
                    "top_k": 5,
                },
                {
                    "query": "Where is the early termination clause?",
                    "top_k": 3,
                },
            ]
        }
    )


class KnowledgeSearchHitOut(BaseModel):
    document_id: str = Field(description="Stable id for the source document.")
    chunk_id: str = Field(description="Stable id for this passage/chunk.")
    filename: str = Field(description="Original Knowledge-folder filename.")
    content: str = Field(description="Retrieved passage text.")
    score: float = Field(description="Ranking score (hybrid retrieval / fusion).")
    department_id: str = Field(description="Department that owns this chunk.")
    page: int | None = Field(
        default=None,
        description="Optional page number when available from the source file.",
    )
    section: str | None = Field(
        default=None,
        description="Optional section label when available from the source file.",
    )


class KnowledgeSearchResponse(BaseModel):
    query: str = Field(description="Echo of the submitted query.")
    results: list[KnowledgeSearchHitOut] = Field(
        description="Ranked passages. Empty if nothing relevant was found in-scope.",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "query": "How many annual leave days do employees get?",
                    "results": [
                        {
                            "document_id": "doc-uuid",
                            "chunk_id": "chunk-uuid",
                            "filename": "leave_policy.md",
                            "content": "Employees receive 20 days of annual leave...",
                            "score": 0.42,
                            "department_id": "hr",
                            "page": None,
                            "section": None,
                        }
                    ],
                }
            ]
        }
    )


class KnowledgeAskRequest(BaseModel):
    query: str = Field(
        ...,
        min_length=1,
        description=(
            "Question for Ask Mode. Retrieval runs first; the chosen LLM only sees "
            "in-scope company passages. Off-topic questions are refused without an LLM call."
        ),
        examples=["Summarise our leave policy for new hires."],
    )
    top_k: int = Field(
        default=8,
        ge=1,
        le=50,
        description="Max passages to retrieve before synthesis (when grounded).",
    )
    llm: Literal["ollama", "claude"] = Field(
        default="ollama",
        description=(
            "Answer writer after retrieval. `ollama` (default) uses the local Ask model; "
            "`claude` uses the configured Claude client (mock or live)."
        ),
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"query": "Summarise our leave policy for new hires.", "top_k": 8, "llm": "ollama"},
                {
                    "query": "Can leave be carried over, and by how many days?",
                    "top_k": 8,
                    "llm": "claude",
                },
            ]
        }
    )


def _enforce_rag_department(department: str, user: CurrentUser, db: DbSession) -> list[str]:
    """404 unless `department` is an active RAG department; 403 unless the user is in it
    with `{department}.read`. Returns the user's permission keys for retrieval."""
    dept = department_service.get_active_department_by_key(db, department)
    if dept is None or not dept.rag_enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Knowledge search is not enabled for department: {department}",
        )
    require_department(department, user)
    permission_key = f"{department}.read"
    if not rbac_service.role_has_permission(db, user.role_id, permission_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing permission: {permission_key}",
        )
    return rbac_service.list_permission_keys_for_role(db, user.role_id)


def enforce_rag_department(department: str, user: User, db: Session) -> list[str]:
    """Public entry point for other routers (e.g. `/assistant`); same checks as Ask."""
    return _enforce_rag_department(department, user, db)


@router.post(
    "/{department}/search",
    response_model=KnowledgeSearchResponse,
    summary="Search Mode — semantic document retrieval (no LLM)",
    description=(
        "### Frontend: wire the **Search** button here\n\n"
        "1. Embed the query locally (Sentence Transformers by default).\n"
        "2. Hybrid-retrieve permission-filtered chunks for `{department}` only.\n"
        "3. Return ranked passages — **Claude is never called**.\n\n"
        "**Auth:** JWT department must equal `{department}`; need `{department}.read`.\n\n"
        "**Scope guards:** off-topic or cross-department questions "
        "(e.g. HR asking about BD products, or “what time is it in Ohio”) "
        "return **400** with `detail` explaining the rejection.\n\n"
        "**Empty `results`:** query was in-scope but no sufficiently relevant "
        "company passage was found — do not invent content in the UI.\n\n"
        "Re-index Knowledge folders after changing `RAG_EMBEDDER_MODE`."
    ),
    responses={
        200: {"description": "Ranked passages for an in-scope query."},
        400: {
            "description": (
                "Out-of-scope query (general knowledge or another department). "
                'Example detail: "This assistant only answers HR questions…"'
            )
        },
        401: {"description": "Missing or invalid bearer token."},
        403: {"description": "Department mismatch or missing `{department}.read`."},
        404: {"description": "Department is not a Knowledge RAG department."},
    },
)
def search_knowledge(
    department: DepartmentPath,
    body: KnowledgeSearchRequest,
    request: Request,
    user: CurrentUser,
    db: DbSession,
    rag: RAGServiceDep,
) -> KnowledgeSearchResponse:
    permissions = _enforce_rag_department(department, user, db)
    request.state.permission_checked = f"{department}.read"
    request.state.department = department
    role_name = user.role.name if user.role else None
    try:
        found = rag.search(
            user_id=user.id,
            department_id=department,
            query=body.query,
            permissions=permissions,
            role_name=role_name,
            top_k=body.top_k,
        )
    except OutOfScopeQueryError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=exc.message,
        ) from exc
    return KnowledgeSearchResponse(
        query=found.query,
        results=[
            KnowledgeSearchHitOut(
                document_id=h.document_id,
                chunk_id=h.chunk_id,
                filename=h.filename,
                content=h.content,
                score=h.score,
                department_id=h.department_id,
                page=h.page,
                section=h.section,
            )
            for h in found.results
        ],
    )


@router.post(
    "/{department}/ask",
    response_model=AgentQueryResponse,
    summary="Ask Mode — retrieve then synthesize with optional LLM",
    description=(
        "### Frontend: wire the **Ask** button here\n\n"
        "1. Same scope checks and retrieval as Search Mode.\n"
        "2. If passages exist, Claude synthesizes a grounded answer with citations.\n"
        "3. If the query is off-topic / cross-department, returns HTTP **200** with a "
        "refuse message in `response` and **does not call Claude** "
        "(check message text; agent path uses `stop_reason=out_of_scope` internally).\n"
        "4. If in-scope but no documents match, refuses rather than inventing policy.\n\n"
        "**Auth:** same as Search (`{department}` + `{department}.read`).\n\n"
        "**Plain text or file (Phase 5):** the output format is inferred from the "
        "wording. Default is plain text in `response`. If the prompt asks for a report "
        'or document (e.g. *"write this up as a PDF report"*, *"give me a Word '
        'document"*), the grounded answer is also rendered to a narrative **PDF** or '
        "**DOCX**: `output_kind` becomes `pdf`/`docx` and `artifact.download_url` points "
        "at `GET /knowledge/{department}/artifacts/download`. Refusals never produce a "
        "file.\n\n"
        "Uses `RAGService` for every `rag_enabled` department (including finance "
        "and revenue_assurance). Specialized agents remain on "
        "`POST /agents/{department}/query`."
    ),
    responses={
        200: {
            "description": (
                "Grounded answer + citations (plus `artifact` when a PDF/DOCX was "
                "requested), or a refuse message for out-of-scope / no-context "
                "questions (Claude not always invoked)."
            )
        },
        401: {"description": "Missing or invalid bearer token."},
        403: {"description": "Department mismatch or missing `{department}.read`."},
        404: {"description": "Department is not a Knowledge RAG department."},
    },
)
def ask_knowledge(
    department: DepartmentPath,
    body: KnowledgeAskRequest,
    request: Request,
    user: CurrentUser,
    db: DbSession,
    rag: RAGServiceDep,
    settings: AppSettings,
) -> AgentQueryResponse:
    permissions = _enforce_rag_department(department, user, db)
    request.state.permission_checked = f"{department}.read"
    request.state.department = department
    request.state.claude_mocked = (
        settings.claude_client_mode == "mock" if body.llm == "claude" else False
    )
    return answer_knowledge_question(
        rag,
        settings,
        department=department,
        query=body.query,
        top_k=body.top_k,
        user=user,
        permissions=permissions,
        llm=body.llm,
    )


def answer_knowledge_question(
    rag: RAGService,
    settings: Settings,
    *,
    department: str,
    query: str,
    top_k: int,
    user: User,
    permissions: list[str],
    llm: AskLlm | None = None,
) -> AgentQueryResponse:
    """Ask Mode pipeline shared by `/knowledge/{d}/ask` and `/assistant` conversations.

    Scope/permission checks happen in the caller (``_enforce_rag_department``);
    this only retrieves, synthesises and renders an optional PDF/DOCX artifact.
    """
    role_name = user.role.name if user.role else None
    choice: AskLlm = llm or settings.ask_llm_default
    claude_mocked = settings.claude_client_mode == "mock" if choice == "claude" else False
    try:
        result = rag.answer(
            user_id=user.id,
            department_id=department,
            query=query,
            permissions=permissions,
            role_name=role_name,
            top_k=top_k,
            claude_mocked=claude_mocked,
            llm=choice,
        )
    except OllamaError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    citations = [
        Citation(source=s.source, snippet=s.snippet, page=s.page, section=s.section)
        for s in result.sources
    ]

    output_kind = infer_output_kind(query)
    artifact: AskArtifactOut | None = None
    grounded = result.stop_reason not in {"out_of_scope", "no_context"}
    if output_kind != "text" and grounded:
        stored = store_narrative(
            settings,
            department=department,
            report=NarrativeReport(
                title=f"{department.replace('_', ' ').title()} Knowledge Report",
                department=department,
                question=query,
                body=result.answer,
                citations=[
                    NarrativeCitation(source=s.source, snippet=s.snippet) for s in result.sources
                ],
                model=result.model,
            ),
            kind=output_kind,
            stem_hint=f"{department}_ask",
        )
        artifact = AskArtifactOut(
            filename=stored.filename,
            content_type=stored.content_type,
            s3_path=stored.s3_path,
            download_url=stored.download_url,
        )
    elif output_kind != "text":
        output_kind = "text"

    return AgentQueryResponse(
        department=department,
        query=query,
        response=result.answer,
        citations=citations,
        model=result.model,
        stop_reason=result.stop_reason,
        claude_mocked=claude_mocked,
        output_kind=output_kind,
        artifact=artifact,
    )


@router.get(
    "/{department}/artifacts/download",
    summary="Download a narrative Ask artifact (PDF / DOCX)",
    description=(
        "Streams a PDF or DOCX produced by **Ask** (or by RA ask/explain on a run). "
        "The JWT department must equal `{department}` and hold `{department}.read`; "
        "the path must belong to this department's artifact namespace."
    ),
    responses={
        200: {
            "content": {
                "application/pdf": {"schema": {"type": "string", "format": "binary"}},
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document": {
                    "schema": {"type": "string", "format": "binary"}
                },
            },
            "description": "Narrative report file",
        },
        400: {"description": "Malformed S3 path"},
        401: {"description": "Not authenticated"},
        403: {"description": "Department mismatch, missing permission, or foreign artifact"},
        404: {"description": "Artifact not found"},
    },
)
def download_knowledge_artifact(
    department: DepartmentPath,
    request: Request,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
    path: Annotated[str, Query(description="Full mock S3 URI returned in `artifact.s3_path`")],
) -> FileResponse:
    _enforce_rag_department(department, user, db)
    request.state.permission_checked = f"{department}.read"
    request.state.department = department
    try:
        parse_s3_uri(path)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not artifact_belongs_to(department, path, settings):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Artifact does not belong to this department",
        )
    try:
        local = s3_store(settings).local_path(path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return FileResponse(local, media_type=content_type_for(local.name), filename=local.name)
