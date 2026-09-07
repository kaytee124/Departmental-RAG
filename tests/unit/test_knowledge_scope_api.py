"""Unit tests that Search Mode maps out-of-scope queries to HTTP 400."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from app.api.v1 import knowledge as knowledge_api
from app.rag.scope import OutOfScopeQueryError
from fastapi import HTTPException


def test_search_knowledge_maps_out_of_scope_to_400(monkeypatch: pytest.MonkeyPatch) -> None:
    rag = MagicMock()
    rag.search.side_effect = OutOfScopeQueryError(
        "general_knowledge",
        "That question is outside HR knowledge.",
    )
    monkeypatch.setattr(
        knowledge_api,
        "_enforce_rag_department",
        lambda department, user, db: ["hr.read"],
    )
    user = MagicMock()
    user.id = 1
    user.role = MagicMock(name="User")
    user.role.name = "User"
    request = MagicMock()
    request.state = MagicMock()
    body = knowledge_api.KnowledgeSearchRequest(query="what time is it in ohio", top_k=5)

    with pytest.raises(HTTPException) as exc:
        knowledge_api.search_knowledge(
            department="hr",
            body=body,
            request=request,
            user=user,
            db=MagicMock(),
            rag=rag,
        )
    assert exc.value.status_code == 400
    assert "HR" in str(exc.value.detail)
