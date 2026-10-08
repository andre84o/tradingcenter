import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.research_repository import (
    PostgresResearchRepository,
    ResearchRepositoryError,
)
from app.services.research_vision import vision_frame_outcome


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def _analysis(frame_id: int) -> dict:
    return {
        "frame_id": frame_id,
        "relevant": True,
        "chart_visible": True,
        "confidence": 0.7,
        "summary": f"support retest frame {frame_id}",
        "timeframe_text": "1h",
        "symbol_text": "BTC/USD",
        "market_state": "trend_up",
        "visible_concepts": ["support"],
        "indicators": [],
        "annotations": [],
        "visible_text": ["BTC/USD"],
        "cautions": [],
    }


async def _video_job_at_vision(
    repository: PostgresResearchRepository,
) -> tuple:
    source_id = uuid4()
    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=uuid4(),
        original_filename="lesson.mp4",
        mime_type="video/mp4",
    )
    async with repository._connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                update public.research_jobs
                   set status = 'ready_for_analysis',
                       stage = 'analyze_visuals',
                       progress_pct = 55
                 where source_id = %s
                returning id
                """,
                (source_id,),
            )
            job_id = (await cur.fetchone())["id"]
            await cur.execute(
                """
                insert into public.research_segments (
                    source_id, job_id, segment_index,
                    start_seconds, end_seconds, transcript
                )
                values (%s, %s, 0, 0, 60, 'Buy the retest of support.')
                """,
                (source_id, job_id),
            )
    await repository.save_frames(
        job_id=job_id,
        source_id=source_id,
        frames=[
            {
                "frame_kind": "periodic",
                "frame_index": index,
                "timestamp_seconds": index * 10,
                "storage_key": f"frames/{source_id}/{index}.jpg",
                "scene_score": None,
                "metadata": {},
            }
            for index in range(4)
        ],
    )
    frames = await repository.get_vision_frames(job_id=job_id)
    await repository.mark_vision_selection(
        job_id=job_id,
        decisions=[
            {
                "frame_id": int(frame["id"]),
                "selected": True,
                "reason": "selected",
                "content_sha256": None,
            }
            for frame in frames
        ],
    )
    return source_id, job_id, [int(frame["id"]) for frame in frames]


async def _delete_source(repository, source_id) -> None:
    async with repository._connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "delete from public.research_sources where id = %s",
                (source_id,),
            )


async def _usage_rows(repository, job_id) -> list[dict]:
    async with repository._connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select provider, input_tokens, purpose
                from public.ai_usage
                where research_job_id = %s
                """,
                (job_id,),
            )
            return [dict(row) for row in await cur.fetchall()]


def test_mixed_analyzed_and_filtered_frames_complete_vision() -> None:
    asyncio.run(_exercise_mixed_completion())


async def _exercise_mixed_completion() -> None:
    repository = PostgresResearchRepository(database_url=DATABASE_URL)
    source_id, job_id, frame_ids = await _video_job_at_vision(repository)
    blocked = frame_ids[2]
    try:
        await repository.save_vision_batch(
            job_id=job_id,
            analyses=[_analysis(frame_ids[0]), _analysis(frame_ids[1])],
            provider="gemini",
            model="gemini-test",
            input_tokens=200,
            output_tokens=20,
            cached_tokens=0,
            cost_usd=Decimal("0.002"),
        )
        assert await repository.mark_vision_content_filtered(
            job_id=job_id,
            frame_id=blocked,
            provider="gemini",
            model="gemini-test",
            status_code=400,
            provider_message="copyright/recitation content",
        )
        # Terminal: a second mark is a no-op and nothing is overwritten.
        assert not await repository.mark_vision_content_filtered(
            job_id=job_id,
            frame_id=blocked,
            provider="gemini",
            model="gemini-test",
            status_code=400,
            provider_message="again",
        )

        with pytest.raises(ResearchRepositoryError, match="pending"):
            await repository.complete_vision(
                job_id=job_id,
                source_id=source_id,
                segment_summaries=[],
                selected_count=4,
                analyzed_count=2,
                content_filtered_count=1,
                skipped_count=0,
                model="gemini-test",
            )

        await repository.save_vision_batch(
            job_id=job_id,
            analyses=[_analysis(frame_ids[3])],
            provider="gemini",
            model="gemini-test",
            input_tokens=100,
            output_tokens=10,
            cached_tokens=0,
            cost_usd=Decimal("0.001"),
        )

        frames = {
            int(frame["id"]): frame
            for frame in await repository.get_vision_frames(job_id=job_id)
        }
        filtered = frames[blocked]
        assert vision_frame_outcome(filtered) == "provider_content_filtered"
        assert "vision" not in filtered["metadata"]
        processing = filtered["metadata"]["vision_processing"]
        assert processing["status"] == "provider_content_filtered"
        assert processing["reason"] == "provider_content_filter"
        assert processing["provider"] == "gemini"
        assert processing["model"] == "gemini-test"
        assert processing["http_status"] == 400
        assert processing["visual_evidence_available"] is False
        assert processing["provider_message"] == (
            "copyright/recitation content"
        )
        assert processing["processed_at"]
        analyzed = frames[frame_ids[0]]
        assert vision_frame_outcome(analyzed) == "analyzed"
        assert analyzed["metadata"]["vision_processing"]["status"] == (
            "analyzed"
        )
        assert analyzed["metadata"]["vision"]["summary"]

        # Only the real successful calls are in ai_usage.
        usage = await _usage_rows(repository, job_id)
        assert sorted(row["input_tokens"] for row in usage) == [100, 200]
        assert {row["purpose"] for row in usage} == {"research_vision"}

        await repository.complete_vision(
            job_id=job_id,
            source_id=source_id,
            segment_summaries=[],
            selected_count=4,
            analyzed_count=3,
            content_filtered_count=1,
            skipped_count=0,
            model="gemini-test",
        )
        state = await repository.get_vision_recovery_state(job_id=job_id)
        assert state["job"]["stage"] == "extract_rules"
        vision = state["source"]["metadata"]["vision"]
        assert vision["content_filtered_frames"] == 1
        assert vision["analyzed_frames"] == 3
        assert vision["visual_evidence"] == "partial"
    finally:
        await _delete_source(repository, source_id)


def test_all_filtered_frames_complete_as_transcript_only() -> None:
    asyncio.run(_exercise_transcript_only())


async def _exercise_transcript_only() -> None:
    repository = PostgresResearchRepository(database_url=DATABASE_URL)
    source_id, job_id, frame_ids = await _video_job_at_vision(repository)
    try:
        for frame_id in frame_ids:
            await repository.mark_vision_content_filtered(
                job_id=job_id,
                frame_id=frame_id,
                provider="gemini",
                model="gemini-test",
                status_code=400,
                provider_message="copyright/recitation content",
            )
        await repository.complete_vision(
            job_id=job_id,
            source_id=source_id,
            segment_summaries=[],
            selected_count=4,
            analyzed_count=0,
            content_filtered_count=4,
            skipped_count=0,
            model="gemini-test",
        )
        state = await repository.get_vision_recovery_state(job_id=job_id)
        assert state["job"]["stage"] == "extract_rules"
        assert state["job"]["status"] == "ready_for_analysis"
        assert state["source"]["metadata"]["vision"]["visual_evidence"] == (
            "transcript_only"
        )
        assert await _usage_rows(repository, job_id) == []
        segments = await repository.get_transcript_segments(job_id=job_id)
        assert segments[0]["transcript"] == "Buy the retest of support."
        assert not segments[0].get("visual_summary")
    finally:
        await _delete_source(repository, source_id)


def test_failed_vision_job_recovery_is_guarded_and_preserving() -> None:
    asyncio.run(_exercise_recovery())


async def _exercise_recovery() -> None:
    repository = PostgresResearchRepository(database_url=DATABASE_URL)
    source_id, job_id, frame_ids = await _video_job_at_vision(repository)
    try:
        # Not failed yet: refused.
        with pytest.raises(ResearchRepositoryError, match="not failed"):
            await repository.requeue_failed_vision_job(
                job_id=job_id,
                recovery={"reason": "test"},
            )

        await repository.save_vision_batch(
            job_id=job_id,
            analyses=[_analysis(frame_ids[0])],
            provider="gemini",
            model="gemini-test",
            input_tokens=100,
            output_tokens=10,
            cached_tokens=0,
            cost_usd=Decimal("0.001"),
        )
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_jobs
                       set status = 'failed',
                           attempt_count = max_attempts,
                           worker_id = 'host-research',
                           error = 'ProviderCallError: HTTP 400'
                     where id = %s
                    """,
                    (job_id,),
                )
                await cur.execute(
                    """
                    update public.research_sources
                       set status = 'failed',
                           storage_key = 'uploads/test/lesson.mp4'
                     where id = %s
                    """,
                    (source_id,),
                )

        before = await repository.get_vision_recovery_state(job_id=job_id)
        missing = uuid4()
        with pytest.raises(ResearchRepositoryError, match="missing"):
            await repository.requeue_failed_vision_job(
                job_id=missing,
                recovery={"reason": "test"},
            )

        job = await repository.requeue_failed_vision_job(
            job_id=job_id,
            recovery={"reason": "test"},
        )
        assert job["status"] == "ready_for_analysis"
        assert job["stage"] == "analyze_visuals"
        assert job["attempt_count"] == 0
        assert job["worker_id"] is None
        assert job["lease_until"] is None
        assert job["error"] is None

        after = await repository.get_vision_recovery_state(job_id=job_id)
        assert after["source"]["status"] == "ready_for_analysis"
        assert after["source"]["storage_key"] == "uploads/test/lesson.mp4"
        assert after["segment_count"] == before["segment_count"] == 1
        assert [
            (frame["id"], frame["analyzed_at"], frame["metadata"])
            for frame in after["frames"]
        ] == [
            (frame["id"], frame["analyzed_at"], frame["metadata"])
            for frame in before["frames"]
        ]
        recovery = after["source"]["metadata"]["vision_recovery"]
        assert recovery["previous_error"] == "ProviderCallError: HTTP 400"
        assert recovery["previous_attempt_count"] == 3
        assert recovery["recovered_at"]

        # Already requeued: a second recovery is refused.
        with pytest.raises(ResearchRepositoryError, match="not failed"):
            await repository.requeue_failed_vision_job(
                job_id=job_id,
                recovery={"reason": "test"},
            )

        # Source state changed after planning: fail closed under the same
        # row lock instead of reviving a source that is no longer FAILED.
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_jobs
                       set status = 'failed', stage = 'analyze_visuals'
                     where id = %s
                    """,
                    (job_id,),
                )
                await cur.execute(
                    """
                    update public.research_sources
                       set status = 'processing'
                     where id = %s
                    """,
                    (source_id,),
                )
        with pytest.raises(
            ResearchRepositoryError,
            match="source is not failed",
        ):
            await repository.requeue_failed_vision_job(
                job_id=job_id,
                recovery={"reason": "test"},
            )
        changed = await repository.get_vision_recovery_state(job_id=job_id)
        assert changed["job"]["status"] == "failed"
        assert changed["source"]["status"] == "processing"

        # Restore the source to FAILED for the remaining refusal cases.
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_sources
                       set status = 'failed'
                     where id = %s
                    """,
                    (source_id,),
                )

        # Failed at another stage: refused.
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_jobs
                       set status = 'failed', stage = 'extract_rules'
                     where id = %s
                    """,
                    (job_id,),
                )
        with pytest.raises(ResearchRepositoryError, match="analyze_visuals"):
            await repository.requeue_failed_vision_job(
                job_id=job_id,
                recovery={"reason": "test"},
            )

        # Media already cleaned up: refused.
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_jobs
                       set stage = 'analyze_visuals'
                     where id = %s
                    """,
                    (job_id,),
                )
                await cur.execute(
                    """
                    update public.research_sources
                       set source_deleted_at = now(), storage_key = null
                     where id = %s
                    """,
                    (source_id,),
                )
        with pytest.raises(ResearchRepositoryError, match="cleaned up"):
            await repository.requeue_failed_vision_job(
                job_id=job_id,
                recovery={"reason": "test"},
            )
    finally:
        await _delete_source(repository, source_id)


def _load_recovery_script():
    import importlib.util
    from pathlib import Path

    path = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "recover_research_vision_job.py"
    )
    spec = importlib.util.spec_from_file_location(
        "recover_research_vision_job",
        path,
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_recovery_script_dry_run_then_apply(tmp_path) -> None:
    asyncio.run(_exercise_recovery_script(tmp_path))


async def _exercise_recovery_script(tmp_path) -> None:
    from app.services.research_vision_recovery import (
        ResearchVisionRecoveryError,
    )

    script = _load_recovery_script()
    repository = PostgresResearchRepository(database_url=DATABASE_URL)
    source_id, job_id, frame_ids = await _video_job_at_vision(repository)
    try:
        await repository.save_vision_batch(
            job_id=job_id,
            analyses=[_analysis(frame_ids[0])],
            provider="gemini",
            model="gemini-test",
            input_tokens=100,
            output_tokens=10,
            cached_tokens=0,
            cost_usd=Decimal("0.001"),
        )
        await repository.mark_vision_content_filtered(
            job_id=job_id,
            frame_id=frame_ids[1],
            provider="gemini",
            model="gemini-test",
            status_code=400,
            provider_message="copyright/recitation content",
        )
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_jobs
                       set status = 'failed', attempt_count = max_attempts
                     where id = %s
                    """,
                    (job_id,),
                )
                await cur.execute(
                    """
                    update public.research_sources
                       set status = 'failed'
                     where id = %s
                    """,
                    (source_id,),
                )

        # Pending frame files are missing on disk: refused, nothing changes.
        with pytest.raises(ResearchVisionRecoveryError, match="missing"):
            await script.run(
                job_id=job_id,
                apply=True,
                data_dir=str(tmp_path),
                repository=repository,
            )
        state = await repository.get_vision_recovery_state(job_id=job_id)
        assert state["job"]["status"] == "failed"

        frame_dir = tmp_path / "frames" / str(source_id)
        frame_dir.mkdir(parents=True)
        for index in (2, 3):
            (frame_dir / f"{index}.jpg").write_bytes(b"jpeg")

        dry = await script.run(
            job_id=job_id,
            apply=False,
            data_dir=str(tmp_path),
            repository=repository,
        )
        assert dry["applied"] is False
        assert dry["plan"]["analyzed_frames"] == 1
        assert dry["plan"]["content_filtered_frames"] == 1
        assert dry["plan"]["pending_frames"] == 2
        state = await repository.get_vision_recovery_state(job_id=job_id)
        assert state["job"]["status"] == "failed"

        applied = await script.run(
            job_id=job_id,
            apply=True,
            data_dir=str(tmp_path),
            repository=repository,
        )
        assert applied["applied"] is True
        assert applied["job"]["status"] == "ready_for_analysis"
        assert applied["job"]["stage"] == "analyze_visuals"
        assert applied["job"]["attempt_count"] == 0
        recovery = (
            await repository.get_vision_recovery_state(job_id=job_id)
        )["source"]["metadata"]["vision_recovery"]
        assert recovery["pending_frames"] == 2
        assert recovery["content_filtered_frames"] == 1
    finally:
        await _delete_source(repository, source_id)
