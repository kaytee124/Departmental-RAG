"""DB-free coverage of mock S3 chat → recon → artifact wiring."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from app.core.config import Settings
from app.integrations.mock_s3 import MockS3Store
from app.revenue_assurance.chat_store import ChatArtifact, ChatFileRef, ChatStore
from app.revenue_assurance.report_builder import build_report
from app.revenue_assurance.runner import reconcile_files
from app.revenue_assurance.schemas import SourceKey

from tests.fixtures.reconciliation.builders import write_fixture_set


def test_mock_s3_chat_recon_artifact_roundtrip(tmp_path: Path) -> None:
    mock_root = tmp_path / "mock_s3"
    s3 = MockS3Store(mock_root, default_bucket="ep-ai-recon")
    chats = ChatStore(mock_root)
    chat = chats.create(user_id=1)

    fixtures = write_fixture_set(tmp_path / "fixtures")
    for source_key, path in fixtures.items():
        uri = s3.build_uri(f"{chat.chat_id}/incoming/{path.name}")
        s3.put_file(uri, path)
        chats.upsert_file(
            chat,
            ChatFileRef(
                source_key=source_key,
                s3_path=uri,
                original_filename=path.name,
            ),
        )
        chat = chats.get(chat.chat_id)
        assert chat is not None

    assert chat is not None
    assert len(chat.files) == len(fixtures)

    staging = tmp_path / "staging"
    staged: dict[SourceKey, Path] = {}
    for ref in chat.files:
        dest = staging / ref.original_filename
        s3.materialise_to(ref.s3_path, dest)
        staged[SourceKey(ref.source_key)] = dest

    settings = Settings(
        mock_s3_root=str(mock_root),
        recon_output_dir=str(tmp_path / "output"),
    )
    result = reconcile_files(staged, settings)
    report = tmp_path / "output" / "report.xlsx"
    build_report(
        report,
        run_date=date(2026, 8, 10),
        interpay_rows=result.interpay_rows,
        outcomes=result.outcomes,
        lines=result.lines,
        flags=result.flags,
    )
    assert report.is_file()
    assert report.read_bytes()[:2] == b"PK"

    artifact_uri = s3.build_uri(f"{chat.chat_id}/outgoing/GENERATED_CASHOUT_RECON_10.08.2026.xlsx")
    s3.put_file(artifact_uri, report)
    chat.artifact = ChatArtifact(
        s3_path=artifact_uri,
        download_url=f"/revenue-assurance/artifacts/download?path={artifact_uri}",
        filename="GENERATED_CASHOUT_RECON_10.08.2026.xlsx",
        run_id=42,
    )
    chat.last_prompt = "Generate the cashout recon"
    chat.last_assistant_message = (
        "I'll generate the cashout reconciliation workbook from the files "
        "registered on this chat and attach it as an artifact."
    )
    chats.save(chat)

    reloaded = chats.get(chat.chat_id)
    assert reloaded is not None
    assert reloaded.artifact is not None
    assert reloaded.artifact.run_id == 42
    assert s3.get_bytes(artifact_uri)[:2] == b"PK"
