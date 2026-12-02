"""Assistant conversations — server-side chat history with retry.

The stateless Ask endpoints (`/knowledge/{d}/ask`, `/runs/{id}/ask`) stay as
they are; this router stores the exchange so any frontend can list past
conversations and **retry** a reply that failed (model/RAG error, dropped
connection) without the user retyping the question.

Ownership: a conversation is visible only to the user who created it (others
get 404). Department scoping and permissions are exactly those of the Ask
endpoints the conversation maps onto.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession, get_app_settings, get_rag_service_dep
from app.api.v1.knowledge import answer_knowledge_question, enforce_rag_department
from app.api.v1.revenue_assurance import (
    answer_run_question,
    explain_run_flags_for,
    load_run_for_user,
)
from app.core.config import Settings
from app.models.assistant import (
    CONTEXT_DOC,
    CONTEXT_RUN,
    MESSAGE_COMPLETED,
    MESSAGE_FAILED,
    ROLE_ASSISTANT,
    ROLE_USER,
    AssistantConversation,
    AssistantMessage,
)
from app.models.reconciliation import ReconciliationRun
from app.models.user import User
from app.rag.service import RAGService
from app.revenue_assurance.explain import RA_DEPARTMENT
from app.schemas.assistant import (
    ConversationContext,
    ConversationCreate,
    ConversationDetailOut,
    ConversationOut,
    ConversationUpdate,
    MessageCreate,
    MessageExchangeOut,
    MessageOut,
    title_from,
)

logger = logging.getLogger("app.assistant")

router = APIRouter(prefix="/assistant", tags=["assistant"])

RAGServiceDep = Annotated[RAGService, Depends(get_rag_service_dep)]
AppSettings = Annotated[Settings, Depends(get_app_settings)]

DEFAULT_TITLE = "New conversation"
MAX_LIST = 100


# --------------------------------------------------------------------------- helpers


def _context_of(conv: AssistantConversation) -> ConversationContext | None:
    if not conv.context_type:
        return None
    return ConversationContext.model_validate({"type": conv.context_type, **(conv.context or {})})


def _message_out(msg: AssistantMessage) -> MessageOut:
    return MessageOut.model_validate(msg)


def _conversation_out(conv: AssistantConversation) -> ConversationOut:
    messages = conv.messages
    return ConversationOut(
        id=conv.id,
        title=conv.title,
        department=conv.department,
        context=_context_of(conv),
        message_count=len(messages),
        last_message=_message_out(messages[-1]) if messages else None,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


def _conversation_detail(conv: AssistantConversation) -> ConversationDetailOut:
    base = _conversation_out(conv)
    return ConversationDetailOut(
        **base.model_dump(), messages=[_message_out(m) for m in conv.messages]
    )


def _owned_conversation(db: DbSession, conversation_id: int, user: User) -> AssistantConversation:
    conv = db.scalar(
        select(AssistantConversation)
        .options(selectinload(AssistantConversation.messages))
        .where(AssistantConversation.id == conversation_id)
    )
    if conv is None or conv.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Conversation {conversation_id} not found",
        )
    return conv


def _default_title(context: ConversationContext | None) -> str:
    if context is None:
        return DEFAULT_TITLE
    if context.type == CONTEXT_RUN:
        return f"Reconciliation run #{context.run_id}"
    return f"About: {context.title or context.name}"


class _Scope:
    """Resolved authorisation for a conversation: department, permissions, run."""

    def __init__(
        self, department: str, permissions: list[str], run: ReconciliationRun | None
    ) -> None:
        self.department = department
        self.permissions = permissions
        self.run = run


def _authorize(
    db: DbSession,
    user: User,
    context: ConversationContext | None,
    *,
    require_completed_run: bool,
) -> _Scope:
    """Same checks as the Ask endpoints: 403 wrong department / permission, 404 unknown
    department or run, 409 run not completed (only when a reply is about to be made)."""
    if context is not None and context.type == CONTEXT_RUN:
        run, permissions = load_run_for_user(
            db, int(context.run_id), user, require_completed=require_completed_run
        )
        return _Scope(RA_DEPARTMENT, permissions, run)

    department = user.department_key
    if not department:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Assistant conversations require a department; Superadmin has none",
        )
    permissions = enforce_rag_department(department, user, db)
    return _Scope(department, permissions, None)


def _touch(conv: AssistantConversation) -> None:
    conv.updated_at = datetime.now(UTC)


def _user_content(body: MessageCreate | dict[str, Any], scope: _Scope) -> str:
    data = body.model_dump() if isinstance(body, MessageCreate) else body
    if data.get("mode") == "explain":
        kind = data.get("output_kind", "text")
        suffix = {"pdf": " as a PDF report", "docx": " as a Word document"}.get(kind, "")
        run_id = scope.run.id if scope.run is not None else "?"
        return f"Explain all flags in run #{run_id}{suffix}"
    return (data.get("query") or "").strip()


def _produce_reply(
    db: DbSession,
    *,
    conv: AssistantConversation,
    user_message: AssistantMessage,
    scope: _Scope,
    user: User,
    rag: RAGService,
    settings: Settings,
) -> AssistantMessage:
    """Run the Ask pipeline for ``user_message.request`` and store the reply.

    Pipeline failures (model, retrieval, artifact rendering, network) become a
    ``failed`` assistant message rather than an HTTP error, so the client can
    show the user message and a Retry button.
    """
    req = dict(user_message.request or {})
    reply = AssistantMessage(
        conversation_id=conv.id,
        role=ROLE_ASSISTANT,
        reply_to_id=user_message.id,
        status=MESSAGE_COMPLETED,
        content="",
    )
    try:
        if scope.run is not None:
            if req.get("mode") == "explain":
                out = explain_run_flags_for(
                    rag,
                    settings,
                    run=scope.run,
                    user=user,
                    permissions=scope.permissions,
                    sample_per_type=int(req.get("sample_per_type", 5)),
                    output_kind=str(req.get("output_kind", "text")),
                )
            else:
                out = answer_run_question(
                    rag,
                    settings,
                    run=scope.run,
                    query=str(req.get("query", "")),
                    sample_per_type=int(req.get("sample_per_type", 5)),
                    user=user,
                    permissions=scope.permissions,
                    llm=req.get("llm") or settings.ask_llm_default,
                )
            response = out.model_dump(mode="json", exclude={"response", "query"})
        else:
            query = str(req.get("query", ""))
            context = _context_of(conv)
            if context is not None and context.type == CONTEXT_DOC:
                query = f'Regarding "{context.title or context.name}": {query}'
            out = answer_knowledge_question(
                rag,
                settings,
                department=scope.department,
                query=query,
                top_k=int(req.get("top_k", 8)),
                user=user,
                permissions=scope.permissions,
                llm=req.get("llm") or settings.ask_llm_default,
            )
            response = out.model_dump(mode="json", exclude={"response", "query"})
            response["answer_kind"] = "policy"
        reply.content = out.response
        reply.response = response
    except Exception as exc:  # noqa: BLE001 — stored for retry, never swallowed silently
        logger.exception(
            "assistant reply failed",
            extra={
                "conversation_id": conv.id,
                "user_message_id": user_message.id,
                "department": scope.department,
            },
        )
        reply.status = MESSAGE_FAILED
        reply.error = str(exc) or exc.__class__.__name__
        reply.content = ""
        reply.response = None

    db.add(reply)
    _touch(conv)
    db.commit()
    db.refresh(reply)
    db.refresh(conv)
    return reply


def _exchange(
    conv: AssistantConversation, user_message: AssistantMessage, reply: AssistantMessage
) -> MessageExchangeOut:
    return MessageExchangeOut(
        conversation=_conversation_out(conv),
        user_message=_message_out(user_message),
        assistant_message=_message_out(reply),
    )


# --------------------------------------------------------------------------- conversations


@router.post(
    "/conversations",
    response_model=ConversationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Start a conversation",
    description=(
        "Creates an empty conversation for the signed-in user.\n\n"
        "- **No context**: general questions over the user's own department documents "
        "(same scope as `POST /knowledge/{department}/ask`).\n"
        "- **`context.type: doc`**: questions about one Knowledge file; the filename/title "
        "is prefixed to each question.\n"
        "- **`context.type: run`**: questions about a reconciliation run — Revenue Assurance "
        "users with `revenue_assurance.read`/`analyze` only; the run must exist. "
        "Replies additionally require the run to be `completed`.\n\n"
        "The title defaults from the context, otherwise from the first question."
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Department mismatch / missing permission / no department"},
        404: {"description": "Department not RAG-enabled, or run not found"},
    },
)
def create_conversation(
    body: ConversationCreate, request: Request, db: DbSession, user: CurrentUser
) -> ConversationOut:
    scope = _authorize(db, user, body.context, require_completed_run=False)
    request.state.department = scope.department

    context_json: dict[str, Any] | None = None
    if body.context is not None:
        context_json = body.context.model_dump(mode="json", exclude={"type"}, exclude_none=True)
        if body.context.type == CONTEXT_RUN and scope.run is not None:
            context_json.setdefault("run_date", scope.run.run_date.isoformat())
        if body.context.type == CONTEXT_DOC:
            context_json.setdefault("title", body.context.name)

    conv = AssistantConversation(
        user_id=user.id,
        department=scope.department,
        title=(body.title or "").strip() or _default_title(body.context),
        context_type=body.context.type if body.context else None,
        context=context_json,
    )
    db.add(conv)
    db.commit()
    conv = _owned_conversation(db, conv.id, user)
    return _conversation_out(conv)


@router.get(
    "/conversations",
    response_model=list[ConversationOut],
    summary="List my conversations (newest first)",
    description=(
        "The signed-in user's conversations, most recently updated first, each with "
        "`message_count` and `last_message` for previews. At most 100."
    ),
    responses={401: {"description": "Not authenticated"}},
)
def list_conversations(db: DbSession, user: CurrentUser) -> list[ConversationOut]:
    rows = db.scalars(
        select(AssistantConversation)
        .options(selectinload(AssistantConversation.messages))
        .where(AssistantConversation.user_id == user.id)
        .order_by(AssistantConversation.updated_at.desc(), AssistantConversation.id.desc())
        .limit(MAX_LIST)
    ).all()
    return [_conversation_out(c) for c in rows]


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailOut,
    summary="Get a conversation with all its messages",
    description=(
        "Messages oldest first. An assistant message with `status: failed` has no "
        "`content`; offer **Retry** → `POST .../messages/{reply_to_id}/retry`."
    ),
    responses={
        401: {"description": "Not authenticated"},
        404: {"description": "Not found (or belongs to another user)"},
    },
)
def get_conversation(
    conversation_id: int, db: DbSession, user: CurrentUser
) -> ConversationDetailOut:
    return _conversation_detail(_owned_conversation(db, conversation_id, user))


@router.patch(
    "/conversations/{conversation_id}",
    response_model=ConversationOut,
    summary="Rename a conversation or detach its run/document context",
    responses={
        401: {"description": "Not authenticated"},
        404: {"description": "Not found (or belongs to another user)"},
    },
)
def update_conversation(
    conversation_id: int, body: ConversationUpdate, db: DbSession, user: CurrentUser
) -> ConversationOut:
    conv = _owned_conversation(db, conversation_id, user)
    if body.title is not None:
        conv.title = body.title.strip()
    if body.clear_context and conv.context_type is not None:
        conv.context_type = None
        conv.context = None
        # A run conversation falls back to the user's own department documents.
        conv.department = user.department_key or conv.department
    _touch(conv)
    db.commit()
    return _conversation_out(_owned_conversation(db, conv.id, user))


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a conversation and its messages",
    responses={
        401: {"description": "Not authenticated"},
        404: {"description": "Not found (or belongs to another user)"},
    },
)
def delete_conversation(conversation_id: int, db: DbSession, user: CurrentUser) -> Response:
    conv = _owned_conversation(db, conversation_id, user)
    db.delete(conv)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------- messages


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=MessageExchangeOut,
    summary="Ask in this conversation (stores question + reply)",
    description=(
        "Stores the user message, answers it with the same pipeline as the stateless Ask "
        "endpoints, stores the reply and returns both.\n\n"
        "- No/doc context → `POST /knowledge/{department}/ask` semantics "
        "(scope refusals come back as a normal reply with `stop_reason` "
        "`out_of_scope`/`no_context`).\n"
        "- Run context → `POST /runs/{id}/ask` semantics (`answer_kind: data` listings for "
        '"which transactions…" questions). `mode: explain` gives the full write-up of all '
        "flags (`output_kind` picks text/PDF/DOCX).\n\n"
        "**Failures are not HTTP errors.** If the model/retrieval/network fails, the reply "
        "is stored with `status: failed` + `error` and returned with **200**; the client "
        "shows Retry → `POST .../messages/{user_message.id}/retry`. Authorisation problems "
        "are rejected *before* anything is stored.\n\n"
        "Artifacts (PDF/DOCX) are downloaded via "
        "`GET /knowledge/{department}/artifacts/download?path=<artifact.s3_path>`."
    ),
    responses={
        400: {"description": "`mode: explain` outside a run conversation"},
        401: {"description": "Not authenticated"},
        403: {"description": "Department mismatch / missing permission"},
        404: {"description": "Conversation (or its run) not found"},
        409: {"description": "Run conversation whose run is not completed"},
    },
)
def post_message(
    conversation_id: int,
    body: MessageCreate,
    request: Request,
    db: DbSession,
    user: CurrentUser,
    rag: RAGServiceDep,
    settings: AppSettings,
) -> MessageExchangeOut:
    conv = _owned_conversation(db, conversation_id, user)
    context = _context_of(conv)
    if body.mode == "explain" and (context is None or context.type != CONTEXT_RUN):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="mode 'explain' is only available in a reconciliation-run conversation",
        )
    scope = _authorize(db, user, context, require_completed_run=True)
    request.state.department = scope.department
    request.state.claude_mocked = settings.claude_client_mode == "mock"

    req = body.model_dump(mode="json")
    content = _user_content(body, scope)
    user_message = AssistantMessage(
        conversation_id=conv.id,
        role=ROLE_USER,
        content=content,
        status=MESSAGE_COMPLETED,
        request=req,
    )
    if not conv.messages and conv.context_type is None and conv.title == DEFAULT_TITLE:
        conv.title = title_from(content)
    db.add(user_message)
    _touch(conv)
    db.commit()
    db.refresh(user_message)

    reply = _produce_reply(
        db,
        conv=conv,
        user_message=user_message,
        scope=scope,
        user=user,
        rag=rag,
        settings=settings,
    )
    conv = _owned_conversation(db, conv.id, user)
    return _exchange(conv, user_message, reply)


@router.post(
    "/conversations/{conversation_id}/messages/{message_id}/retry",
    response_model=MessageExchangeOut,
    summary="Retry the reply to a user message (idempotent)",
    description=(
        "`message_id` is the **user** message. If a `completed` reply already exists it is "
        "returned unchanged and the model is **not** called again — safe to call after a "
        "dropped connection. Otherwise any `failed` reply is removed and the original "
        "request (`query`, `mode`, `top_k`, …) is replayed; the new reply is stored and "
        "returned (it may itself be `failed`)."
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Department mismatch / missing permission"},
        404: {"description": "Conversation or user message not found"},
        409: {"description": "Run conversation whose run is not completed"},
    },
)
def retry_message(
    conversation_id: int,
    message_id: int,
    request: Request,
    db: DbSession,
    user: CurrentUser,
    rag: RAGServiceDep,
    settings: AppSettings,
) -> MessageExchangeOut:
    conv = _owned_conversation(db, conversation_id, user)
    user_message = next(
        (m for m in conv.messages if m.id == message_id and m.role == ROLE_USER), None
    )
    if user_message is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"User message {message_id} not found in conversation {conversation_id}",
        )

    replies = [m for m in conv.messages if m.reply_to_id == user_message.id]
    completed = next((m for m in replies if m.status == MESSAGE_COMPLETED), None)
    if completed is not None:
        request.state.department = conv.department
        return _exchange(conv, user_message, completed)

    scope = _authorize(db, user, _context_of(conv), require_completed_run=True)
    request.state.department = scope.department
    request.state.claude_mocked = settings.claude_client_mode == "mock"

    for failed in replies:
        db.delete(failed)
    db.commit()

    reply = _produce_reply(
        db,
        conv=conv,
        user_message=user_message,
        scope=scope,
        user=user,
        rag=rag,
        settings=settings,
    )
    conv = _owned_conversation(db, conv.id, user)
    return _exchange(conv, user_message, reply)
