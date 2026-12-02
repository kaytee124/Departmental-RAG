"""Integration: /assistant conversations — ownership, replies, failed reply + retry."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from app.api.deps import get_rag_service_dep
from app.core.config import get_settings
from app.main import create_app
from app.models.reconciliation import ReconciliationRun
from app.rag.schemas import RAGAnswer, SearchHit, SearchResult, SourceRef
from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.conftest import auth_header, login

CONVS = "/assistant/conversations"


class FakeRAG:
    """Deterministic stand-in for RAGService: counts model calls, can be told to fail."""

    def __init__(self) -> None:
        self.answer_calls = 0
        self.generate_calls = 0
        self.fail_with: Exception | None = None
        self.claude = self  # explain_run uses rag.claude.generate(...)
        self.last_query: str | None = None

    # Knowledge Ask path -------------------------------------------------
    def answer(self, **kwargs) -> RAGAnswer:
        self.answer_calls += 1
        self.last_query = kwargs["query"]
        if self.fail_with is not None:
            raise self.fail_with
        return RAGAnswer(
            answer=f"Answer to: {kwargs['query']}",
            sources=[SourceRef(source="leave_policy.md", snippet="20 days of annual leave")],
            model="fake-model",
            stop_reason="end_turn",
        )

    # Run explain path ---------------------------------------------------
    def search(self, **kwargs) -> SearchResult:
        return SearchResult(
            query=kwargs["query"],
            results=[
                SearchHit(
                    document_id="d1",
                    chunk_id="c1",
                    filename="unmatched_transaction_handling.md",
                    content="Section 2.1: confirm late posting within 1 business day.",
                    score=0.9,
                    department_id="revenue_assurance",
                )
            ],
        )

    def generate(self, system_prompt, user_message, *, department=None):
        self.generate_calls += 1
        if self.fail_with is not None:
            raise self.fail_with
        return SimpleNamespace(
            text=lambda: "Policy explanation.", model="fake-model", stop_reason="end_turn"
        )


@pytest.fixture
def assistant_client(tmp_path, monkeypatch, db):
    def _wipe():
        db.execute(text("DELETE FROM assistant_messages"))
        db.execute(text("DELETE FROM assistant_conversations"))
        db.execute(text("DELETE FROM reconciliation_files"))
        db.execute(text("DELETE FROM reconciliation_runs"))
        db.commit()

    _wipe()
    monkeypatch.setenv("MOCK_S3_ROOT", str(tmp_path / "s3"))
    get_settings.cache_clear()
    app = create_app()
    fake = FakeRAG()
    app.dependency_overrides[get_rag_service_dep] = lambda: fake
    client = TestClient(app)
    yield client, fake
    _wipe()
    get_settings.cache_clear()


def _seed_completed_run(db) -> int:
    run = ReconciliationRun(
        run_date=date(2026, 8, 10),
        status="completed",
        trigger="manual",
        flags_summary={"DUPLICATE": 1},
        flags=[
            {
                "flag": "DUPLICATE",
                "detail": "Key 9010 appears 2 times (rows 4, 5)",
                "source": "tcs",
                "key": "9010",
                "row_number": 4,
                "amount": "-10.00",
            }
        ],
        totals={"reconciliation": {}},
        completed_at=datetime.now(UTC),
    )
    db.add(run)
    db.commit()
    return run.id


def _headers(client, user) -> dict[str, str]:
    return auth_header(login(client, user.email)["access_token"])


# --------------------------------------------------------------------------- CRUD / scoping


def test_requires_auth(assistant_client):
    client, _ = assistant_client
    assert client.get(CONVS).status_code == 401
    assert client.post(CONVS, json={}).status_code == 401


def test_create_list_get_delete_scoped_to_owner(assistant_client, hr_user, ra_user):
    client, _ = assistant_client
    hr = _headers(client, hr_user)
    ra = _headers(client, ra_user)

    created = client.post(CONVS, json={}, headers=hr)
    assert created.status_code == 201, created.text
    conv = created.json()
    assert conv["title"] == "New conversation"
    assert conv["department"] == "hr"
    assert conv["context"] is None
    assert conv["message_count"] == 0

    listed = client.get(CONVS, headers=hr).json()
    assert [c["id"] for c in listed] == [conv["id"]]
    assert client.get(CONVS, headers=ra).json() == []  # other user sees nothing

    assert client.get(f"{CONVS}/{conv['id']}", headers=ra).status_code == 404
    assert client.delete(f"{CONVS}/{conv['id']}", headers=ra).status_code == 404

    detail = client.get(f"{CONVS}/{conv['id']}", headers=hr)
    assert detail.status_code == 200
    assert detail.json()["messages"] == []

    assert client.delete(f"{CONVS}/{conv['id']}", headers=hr).status_code == 204
    assert client.get(f"{CONVS}/{conv['id']}", headers=hr).status_code == 404


def test_run_context_requires_ra_and_existing_run(assistant_client, hr_user, ra_user, db):
    client, _ = assistant_client
    run_id = _seed_completed_run(db)

    denied = client.post(
        CONVS,
        json={"context": {"type": "run", "run_id": run_id}},
        headers=_headers(client, hr_user),
    )
    assert denied.status_code == 403

    ra = _headers(client, ra_user)
    missing = client.post(CONVS, json={"context": {"type": "run", "run_id": 999999}}, headers=ra)
    assert missing.status_code == 404

    ok = client.post(CONVS, json={"context": {"type": "run", "run_id": run_id}}, headers=ra)
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["title"] == f"Reconciliation run #{run_id}"
    assert body["department"] == "revenue_assurance"
    assert body["context"] == {
        "type": "run",
        "run_id": run_id,
        "run_date": "2026-08-10",
        "name": None,
        "title": None,
    }


def test_context_validation(assistant_client, hr_user):
    client, _ = assistant_client
    hr = _headers(client, hr_user)
    assert client.post(CONVS, json={"context": {"type": "run"}}, headers=hr).status_code == 422
    assert client.post(CONVS, json={"context": {"type": "doc"}}, headers=hr).status_code == 422


def test_patch_title_and_clear_context(assistant_client, ra_user, db):
    client, _ = assistant_client
    ra = _headers(client, ra_user)
    run_id = _seed_completed_run(db)
    conv = client.post(
        CONVS, json={"context": {"type": "run", "run_id": run_id}}, headers=ra
    ).json()

    patched = client.patch(
        f"{CONVS}/{conv['id']}",
        json={"title": "Dupes on 10 Aug", "clear_context": True},
        headers=ra,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["title"] == "Dupes on 10 Aug"
    assert patched.json()["context"] is None
    assert patched.json()["department"] == "revenue_assurance"


# --------------------------------------------------------------------------- messages


def test_knowledge_message_round_trip_and_title(assistant_client, hr_user):
    client, fake = assistant_client
    hr = _headers(client, hr_user)
    conv = client.post(CONVS, json={}, headers=hr).json()

    question = "How many annual leave days do employees get each year, including carry over?"
    sent = client.post(f"{CONVS}/{conv['id']}/messages", json={"query": question}, headers=hr)
    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["user_message"]["role"] == "user"
    assert body["user_message"]["content"] == question
    assert body["user_message"]["request"]["query"] == question
    reply = body["assistant_message"]
    assert reply["role"] == "assistant"
    assert reply["status"] == "completed"
    assert reply["reply_to_id"] == body["user_message"]["id"]
    assert reply["content"] == f"Answer to: {question}"
    assert reply["response"]["citations"] == [
        {"source": "leave_policy.md", "snippet": "20 days of annual leave"}
    ]
    assert reply["response"]["answer_kind"] == "policy"
    assert reply["response"]["output_kind"] == "text"
    assert fake.answer_calls == 1

    # Title set from the first question (48-char rule) and preview on the list.
    assert body["conversation"]["title"] == question[:45] + "…"
    assert body["conversation"]["message_count"] == 2
    listed = client.get(CONVS, headers=hr).json()[0]
    assert listed["last_message"]["id"] == reply["id"]

    # Second question keeps the title.
    client.post(f"{CONVS}/{conv['id']}/messages", json={"query": "And sick leave?"}, headers=hr)
    detail = client.get(f"{CONVS}/{conv['id']}", headers=hr).json()
    assert detail["title"] == question[:45] + "…"
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant", "user", "assistant"]


def test_doc_context_prefixes_the_query(assistant_client, hr_user):
    client, fake = assistant_client
    hr = _headers(client, hr_user)
    conv = client.post(
        CONVS,
        json={"context": {"type": "doc", "name": "leave_policy.md", "title": "Leave policy"}},
        headers=hr,
    ).json()
    assert conv["title"] == "About: Leave policy"
    client.post(f"{CONVS}/{conv['id']}/messages", json={"query": "Summarise it"}, headers=hr)
    assert fake.last_query == 'Regarding "Leave policy": Summarise it'


def test_run_messages_ask_data_and_explain(assistant_client, ra_user, db):
    client, fake = assistant_client
    ra = _headers(client, ra_user)
    run_id = _seed_completed_run(db)
    conv = client.post(
        CONVS, json={"context": {"type": "run", "run_id": run_id}}, headers=ra
    ).json()
    url = f"{CONVS}/{conv['id']}/messages"

    # Data question: answered from the run's flag records, no model call.
    data = client.post(
        url, json={"query": "Which transactions showed up as duplicated?"}, headers=ra
    )
    assert data.status_code == 200, data.text
    reply = data.json()["assistant_message"]
    assert reply["status"] == "completed"
    assert reply["response"]["answer_kind"] == "data"
    assert reply["response"]["run_id"] == run_id
    assert "9010" in reply["content"]
    assert fake.generate_calls == 0

    # Policy question goes through retrieval + model.
    policy = client.post(url, json={"query": "What does policy say about duplicates?"}, headers=ra)
    assert policy.json()["assistant_message"]["response"]["policy_hits"] == 1
    assert fake.generate_calls == 1

    # Explain mode: full write-up, synthesized user message text.
    explained = client.post(url, json={"mode": "explain"}, headers=ra)
    assert explained.status_code == 200, explained.text
    assert explained.json()["user_message"]["content"] == f"Explain all flags in run #{run_id}"
    assert explained.json()["assistant_message"]["response"]["flag_types"] == ["DUPLICATE"]
    assert fake.generate_calls == 2

    # explain outside a run conversation is rejected.
    general = client.post(CONVS, json={}, headers=ra).json()
    bad = client.post(f"{CONVS}/{general['id']}/messages", json={"mode": "explain"}, headers=ra)
    assert bad.status_code == 400

    # ask without a query is a validation error.
    assert client.post(url, json={}, headers=ra).status_code == 422


def test_run_not_completed_rejected_before_storing(assistant_client, ra_user, db):
    client, _ = assistant_client
    ra = _headers(client, ra_user)
    run = ReconciliationRun(run_date=date(2026, 8, 10), status="running", trigger="manual")
    db.add(run)
    db.commit()
    conv = client.post(
        CONVS, json={"context": {"type": "run", "run_id": run.id}}, headers=ra
    ).json()

    response = client.post(f"{CONVS}/{conv['id']}/messages", json={"query": "Why?"}, headers=ra)
    assert response.status_code == 409
    assert client.get(f"{CONVS}/{conv['id']}", headers=ra).json()["messages"] == []


# --------------------------------------------------------------------------- failure + retry


def test_failed_reply_is_stored_and_retry_recovers(assistant_client, hr_user):
    client, fake = assistant_client
    hr = _headers(client, hr_user)
    conv = client.post(CONVS, json={}, headers=hr).json()
    url = f"{CONVS}/{conv['id']}/messages"

    fake.fail_with = ConnectionError("anthropic unreachable")
    sent = client.post(url, json={"query": "How much leave do I get?"}, headers=hr)
    assert sent.status_code == 200, sent.text  # pipeline failure is not an HTTP error
    failed = sent.json()["assistant_message"]
    user_id = sent.json()["user_message"]["id"]
    assert failed["status"] == "failed"
    assert failed["error"] == "anthropic unreachable"
    assert failed["content"] == ""
    assert failed["reply_to_id"] == user_id

    detail = client.get(f"{CONVS}/{conv['id']}", headers=hr).json()
    assert [m["status"] for m in detail["messages"]] == ["completed", "failed"]

    # Retry while still broken -> a fresh failed reply replaces the old one.
    retried = client.post(f"{url}/{user_id}/retry", headers=hr)
    assert retried.status_code == 200
    assert retried.json()["assistant_message"]["status"] == "failed"
    assert retried.json()["assistant_message"]["id"] != failed["id"]
    assert len(client.get(f"{CONVS}/{conv['id']}", headers=hr).json()["messages"]) == 2

    # Network back -> retry replays the stored request without retyping.
    fake.fail_with = None
    recovered = client.post(f"{url}/{user_id}/retry", headers=hr)
    assert recovered.status_code == 200, recovered.text
    reply = recovered.json()["assistant_message"]
    assert reply["status"] == "completed"
    assert reply["content"] == "Answer to: How much leave do I get?"
    assert recovered.json()["user_message"]["id"] == user_id
    assert fake.answer_calls == 3

    messages = client.get(f"{CONVS}/{conv['id']}", headers=hr).json()["messages"]
    assert [m["status"] for m in messages] == ["completed", "completed"]


def test_retry_is_idempotent_for_completed_reply(assistant_client, hr_user):
    client, fake = assistant_client
    hr = _headers(client, hr_user)
    conv = client.post(CONVS, json={}, headers=hr).json()
    url = f"{CONVS}/{conv['id']}/messages"

    sent = client.post(url, json={"query": "How much leave do I get?"}, headers=hr).json()
    assert fake.answer_calls == 1
    reply_id = sent["assistant_message"]["id"]

    # Client lost the response and retries: same reply, no second model call.
    again = client.post(f"{url}/{sent['user_message']['id']}/retry", headers=hr)
    assert again.status_code == 200
    assert again.json()["assistant_message"]["id"] == reply_id
    assert fake.answer_calls == 1
    assert len(client.get(f"{CONVS}/{conv['id']}", headers=hr).json()["messages"]) == 2


def test_retry_unknown_or_assistant_message_404(assistant_client, hr_user, ra_user):
    client, _ = assistant_client
    hr = _headers(client, hr_user)
    conv = client.post(CONVS, json={}, headers=hr).json()
    url = f"{CONVS}/{conv['id']}/messages"
    sent = client.post(
        url, json={"query": "Hi there, what is the leave policy?"}, headers=hr
    ).json()

    assert client.post(f"{url}/999999/retry", headers=hr).status_code == 404
    # Retrying by the assistant message id is not allowed (must be the user message).
    assert (
        client.post(f"{url}/{sent['assistant_message']['id']}/retry", headers=hr).status_code == 404
    )
    # Another user cannot retry into someone else's conversation.
    assert (
        client.post(
            f"{url}/{sent['user_message']['id']}/retry", headers=_headers(client, ra_user)
        ).status_code
        == 404
    )
