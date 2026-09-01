"""JSON-backed chat session store for recon-chat stubs (no Alembic)."""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass
class ChatFileRef:
    source_key: str
    s3_path: str
    original_filename: str


@dataclass
class ChatArtifact:
    s3_path: str
    download_url: str
    filename: str
    run_id: int | None = None
    created_at: str = field(default_factory=_now)


@dataclass
class ChatSession:
    chat_id: str
    created_at: str
    created_by_user_id: int | None = None
    files: list[ChatFileRef] = field(default_factory=list)
    last_prompt: str | None = None
    last_assistant_message: str | None = None
    artifact: ChatArtifact | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChatSession:
        files = [ChatFileRef(**item) for item in data.get("files") or []]
        artifact_raw = data.get("artifact")
        artifact = ChatArtifact(**artifact_raw) if artifact_raw else None
        return cls(
            chat_id=data["chat_id"],
            created_at=data["created_at"],
            created_by_user_id=data.get("created_by_user_id"),
            files=files,
            last_prompt=data.get("last_prompt"),
            last_assistant_message=data.get("last_assistant_message"),
            artifact=artifact,
        )


class ChatStore:
    """One JSON file per chat under ``root/_chats``."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root) / "_chats"
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _path(self, chat_id: str) -> Path:
        return self.root / f"{chat_id}.json"

    def create(self, *, user_id: int | None) -> ChatSession:
        chat = ChatSession(
            chat_id=str(uuid.uuid4()),
            created_at=_now(),
            created_by_user_id=user_id,
        )
        self.save(chat)
        return chat

    def get(self, chat_id: str) -> ChatSession | None:
        path = self._path(chat_id)
        if not path.is_file():
            return None
        with self._lock:
            return ChatSession.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def save(self, chat: ChatSession) -> None:
        path = self._path(chat.chat_id)
        with self._lock:
            path.write_text(json.dumps(chat.to_dict(), indent=2), encoding="utf-8")

    def upsert_file(self, chat: ChatSession, ref: ChatFileRef) -> ChatSession:
        remaining = [item for item in chat.files if item.source_key != ref.source_key]
        remaining.append(ref)
        chat.files = sorted(remaining, key=lambda item: item.source_key)
        self.save(chat)
        return chat
