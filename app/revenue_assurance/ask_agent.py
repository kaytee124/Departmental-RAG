"""Bounded tool-calling Run Ask agent (Claude or Ollama)."""

from __future__ import annotations

import json
from pathlib import Path

from app.integrations.llm.tools import AssistantTurn, ChatMessage, ToolCapableLlm
from app.models.reconciliation import ReconciliationRun
from app.rag.schemas import SourceRef
from app.rag.service import AskLlm, RAGService
from app.revenue_assurance.ask_tools import (
    TOOL_SPECS,
    build_tool_dispatcher,
    tool_sources_from_result,
)
from app.revenue_assurance.explain import RA_DEPARTMENT, ExplanationResult

_MAX_TOOL_ROUNDS = 4

ASK_AGENT_SYSTEM = (
    "You are the Revenue Assurance Run Ask assistant. "
    "A deterministic reconciliation engine (Layer 1) already matched Interpay to "
    "counterparties and raised flags for THIS run. "
    "Use the provided tools to fetch facts: run summary, flag filters (including "
    "amount thresholds), workbook scans (customer name, identical groups, "
    "min_amount), and RA policy search. "
    "After enough evidence, answer the analyst with clear citations: policy by "
    "filename/section, workbook cells as sheet!ref (e.g. Sheet1!A12). "
    "Never invent workbook rows or policy text. Never estimate fraud probability "
    "or risk scores. If tools return no matches, say so plainly."
)


def _select_llm(rag: RAGService, llm: AskLlm | None) -> tuple[ToolCapableLlm, str, bool]:
    choice: AskLlm = llm or rag.ask_llm_default
    if choice == "ollama":
        if rag.ollama is None:
            # Fall back to Claude if Ollama was not wired.
            return rag.claude, "claude", True
        return rag.ollama, "ollama", False
    return rag.claude, "claude", True


def answer_run_with_tools(
    rag: RAGService,
    run: ReconciliationRun,
    *,
    query: str,
    user_id: int,
    permissions: list[str],
    role_name: str | None,
    llm: AskLlm | None = None,
    output_root: str | Path | None = None,
    max_rounds: int = _MAX_TOOL_ROUNDS,
) -> ExplanationResult:
    """Tool loop for free-form Run Ask; returns ExplanationResult for the API layer."""
    writer, writer_kind, claude_side = _select_llm(rag, llm)
    dispatch = build_tool_dispatcher(
        run,
        rag=rag,
        user_id=user_id,
        permissions=permissions,
        role_name=role_name,
        output_root=output_root,
    )
    messages: list[ChatMessage] = [ChatMessage(role="user", content=query.strip())]
    collected: list[SourceRef] = []
    seen_sources: set[str] = set()
    last_turn: AssistantTurn | None = None
    model_name = ""

    for _ in range(max(1, max_rounds)):
        turn = writer.generate_with_tools(
            ASK_AGENT_SYSTEM,
            messages,
            TOOL_SPECS,
            department=RA_DEPARTMENT,
        )
        last_turn = turn
        model_name = turn.model or model_name
        if not turn.wants_tools:
            break

        messages.append(
            ChatMessage(
                role="assistant",
                content=turn.text,
                tool_calls=list(turn.tool_calls),
            )
        )
        for call in turn.tool_calls:
            try:
                result = dispatch(call.name, dict(call.input or {}))
            except Exception as exc:  # noqa: BLE001 — surface tool errors to the model
                result = {"error": str(exc)}
            for source in tool_sources_from_result(call.name, result):
                marker = f"{source.source}|{source.snippet[:80]}"
                if marker in seen_sources:
                    continue
                seen_sources.add(marker)
                collected.append(source)
            messages.append(
                ChatMessage(
                    role="tool",
                    name=call.name,
                    tool_call_id=call.id,
                    content=json.dumps(result, ensure_ascii=True, default=str)[:8000],
                )
            )
    else:
        # Hit max rounds still requesting tools — force a closing text turn without tools.
        if last_turn and last_turn.wants_tools:
            closing = writer.generate_with_tools(
                ASK_AGENT_SYSTEM
                + " Do not call tools. Answer now from the tool results already provided.",
                messages
                + [
                    ChatMessage(
                        role="user",
                        content="Stop calling tools and provide your final answer with citations.",
                    )
                ],
                [],
                department=RA_DEPARTMENT,
            )
            last_turn = closing
            model_name = closing.model or model_name

    answer = (last_turn.text if last_turn else "").strip()
    if not answer:
        answer = (
            "I gathered tool results for this run but could not produce a final narrative. "
            "Try a more specific question (flag type, amount threshold, or customer name)."
        )

    flag_types = sorted({str(k) for k, v in (run.flags_summary or {}).items() if v})
    policy_hits = sum(1 for s in collected if not str(s.source).startswith("workbook:"))
    return ExplanationResult(
        answer=answer,
        sources=collected,
        model=model_name or writer_kind,
        stop_reason=(last_turn.stop_reason if last_turn else "end_turn") or "end_turn",
        grounded=bool(collected) or bool(answer),
        policy_hits=policy_hits,
        flag_types=flag_types,
    )
