import asyncio
from pathlib import Path

import pytest

from app.config import Settings
from app.services.research_ingestion import (
    ResearchIngestionError,
    resolve_storage_key,
    validate_youtube_url,
)
from app.services.research_media import (
    AudioChunk,
    _transcribe_chunk,
    expected_periodic_count,
    parse_scene_timestamps,
    transcript_trigger_points,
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


def test_scene_timestamp_parser_reads_ffmpeg_showinfo() -> None:
    stderr = (
        "[Parsed_showinfo_1] n:0 pts:100 pts_time:4.250 pos:0\n"
        "[Parsed_showinfo_1] n:1 pts:200 pts_time:9.875 pos:0\n"
    )

    assert parse_scene_timestamps(stderr) == [4.25, 9.875]


def test_transcript_trigger_points_find_trading_terms() -> None:
    points = transcript_trigger_points(
        [
            {
                "start_seconds": "10",
                "end_seconds": "14",
                "transcript": "We wait for a liquidity sweep into support.",
            },
            {
                "start_seconds": "30",
                "end_seconds": "34",
                "transcript": "The entry comes after the retest.",
            },
        ],
        max_frames=10,
    )

    assert points[0][0] == 12.0
    assert "liquidity" in points[0][1]
    assert "support" in points[0][1]
    assert points[1][0] == 32.0
    assert "entry" in points[1][1]
    assert "retest" in points[1][1]


def test_periodic_frame_count_is_bounded() -> None:
    assert expected_periodic_count(
        duration_seconds=95,
        every_seconds=10,
        max_frames=1200,
    ) == 10
    assert expected_periodic_count(
        duration_seconds=20000,
        every_seconds=10,
        max_frames=1200,
    ) == 1200


def test_research_media_schema_exists() -> None:
    migration = Path(
        "postgres/migrations/004_research_media.sql"
    ).read_text(encoding="utf-8").lower()

    assert "create table public.research_frames" in migration
    assert "transcript_trigger" in migration


def test_timestamp_transcription_is_explicitly_configured() -> None:
    settings = Settings(
        research_transcription_model="whisper-1",
    )

    assert settings.research_transcription_model == "whisper-1"
    assert settings.research_audio_chunk_seconds == 900


def test_transcription_runs_sync_multipart_in_thread(
    tmp_path: Path,
    monkeypatch,
) -> None:
    audio_path = tmp_path / "chunk.mp3"
    audio_path.write_bytes(b"fake-audio")
    captured = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "language": "en",
                "segments": [
                    {
                        "start": 0.0,
                        "end": 1.0,
                        "text": "test",
                    }
                ],
            }

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(
            self,
            exc_type,
            exc,
            traceback,
        ):
            return False

        def post(
            self,
            url,
            *,
            headers,
            data,
            files,
        ):
            captured["file_payload"] = files["file"][1].read()
            captured["data"] = data
            return FakeResponse()

    monkeypatch.setattr(
        "app.services.research_media.httpx.Client",
        FakeClient,
    )

    result = asyncio.run(
        _transcribe_chunk(
            chunk=AudioChunk(
                index=0,
                path=audio_path,
                start_seconds=0.0,
                duration_seconds=1.0,
            ),
            api_key="test-key",
            model="whisper-1",
            timeout_seconds=60,
        )
    )

    assert captured["file_payload"] == b"fake-audio"
    assert captured["data"]["timestamp_granularities[]"] == "segment"
    assert result["segments"][0]["text"] == "test"
