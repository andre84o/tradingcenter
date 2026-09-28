from pathlib import Path

import pytest

from app.config import Settings
from app.services.research_ingestion import (
    ResearchIngestionError,
    resolve_storage_key,
    validate_youtube_url,
)


def test_youtube_url_validation_accepts_supported_hosts() -> None:
    assert validate_youtube_url(
        "https://www.youtube.com/watch?v=abc123"
    ).startswith("https://www.youtube.com/")
    assert validate_youtube_url(
        "https://youtu.be/abc123"
    ) == "https://youtu.be/abc123"


@pytest.mark.parametrize(
    "url",
    [
        "http://youtube.com/watch?v=abc",
        "https://youtube.com.evil.test/watch?v=abc",
        "https://127.0.0.1/video.mp4",
        "https://example.com/video.mp4",
    ],
)
def test_youtube_url_validation_rejects_unsafe_or_unsupported_urls(
    url: str,
) -> None:
    with pytest.raises(ResearchIngestionError):
        validate_youtube_url(url)


def test_storage_key_cannot_escape_research_root(
    tmp_path: Path,
) -> None:
    with pytest.raises(
        ResearchIngestionError,
        match="Invalid research storage key",
    ):
        resolve_storage_key(
            str(tmp_path),
            "../outside/video.mp4",
        )


def test_research_feature_requires_database_url() -> None:
    with pytest.raises(
        ValueError,
        match="DATABASE_URL is required",
    ):
        Settings(
            research_learning_enabled=True,
            database_url="",
        )


def test_research_schema_extends_existing_learning_engine() -> None:
    migration = Path(
        "postgres/migrations/003_research_learning.sql"
    ).read_text(encoding="utf-8").lower()

    assert "create table public.research_sources" in migration
    assert "create table public.research_jobs" in migration
    assert "create table public.research_segments" in migration
    assert "create table public.strategy_candidates" in migration
    assert "alter table public.ai_usage" in migration
    assert "research_job_id" in migration


def test_youtube_downloader_uses_configured_size_limit() -> None:
    source = Path(
        "app/services/research_ingestion.py"
    ).read_text(encoding="utf-8")

    assert '"max_filesize": max_bytes' in source
    assert "path.stat().st_size > max_bytes" in source
