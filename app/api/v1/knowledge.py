"""Knowledge Search / Ask APIs — retrieval first; LLM optional for Ask."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import (
    CurrentUser,
    DbSession,
    get_app_settings,
    get_rag_service_dep,
    require_department,
)
from app.auth import department_service, rbac_service
from app.core.config import Settings
from app.rag.scope import OutOfScopeQueryError
from app.rag.service import RAGService
from app.schemas.agent import AgentQueryResponse, Citation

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
            "Question for Ask Mode. Retrieval runs first; Claude only sees "
            "in-scope company passages. Off-topic questions are refused without Claude."
        ),
        examples=["Summarise our leave policy for new hires."],
    )
    top_k: int = Field(
        default=5,
        ge=1,
        le=50,
        description="Max passages to retrieve before synthesis (when grounded).",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"query": "Summarise our leave policy for new hires.", "top_k": 5},
                {
                    "query": "Can leave be carried over, and by how many days?",
                    "top_k": 5,
                },
            ]
        }
    )


def _enforce_rag_department(department: str, user: CurrentUser, db: DbSession) -> list[str]:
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
        "Uses `RAGService` for every `rag_enabled` department (including finance "
        "and revenue_assurance). Specialized agents remain on "
        "`POST /agents/{department}/query`."
    ),
    responses={
        200: {
            "description": (
                "Grounded answer + citations, or a refuse message for out-of-scope / "
                "no-context questions (Claude not always invoked)."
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
    role_name = user.role.name if user.role else None
    claude_mocked = settings.claude_client_mode == "mock"
    result = rag.answer(
        user_id=user.id,
        department_id=department,
        query=body.query,
        permissions=permissions,
        role_name=role_name,
        top_k=body.top_k,
        claude_mocked=claude_mocked,
    )
    request.state.claude_mocked = claude_mocked
    return AgentQueryResponse(
        department=department,
        query=body.query,
        response=result.answer,
        citations=[Citation(source=s.source, snippet=s.snippet) for s in result.sources],
        model=result.model,
        stop_reason=result.stop_reason,
        claude_mocked=claude_mocked,
    )
