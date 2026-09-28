from __future__ import annotations

import argparse
import asyncio
import socket
from pathlib import Path
from uuid import UUID

from app.config import get_settings
from app.services.research_ingestion import (
    delete_source_workdir,
    delete_stored_source,
    download_youtube_video,
    resolve_storage_key,
)
from app.services.research_media import (
    ResearchMediaError,
    expected_periodic_count,
    extract_audio_chunks,
    extract_periodic_frames,
    extract_scene_frames,
    extract_trigger_frames,
    transcript_trigger_points,
    transcribe_chunks,
)
from app.services.research_repository import (
    PostgresResearchRepository,
    ResearchRepositoryError,
    failed_cleanup_cutoff,
)


def _retry_delay(attempt: int) -> int:
    return min(
        60 * (2 ** max(0, attempt - 1)),
        15 * 60,
    )


def _frame_payload(frame) -> dict:
    return {
        "frame_kind": frame.frame_kind,
        "frame_index": frame.frame_index,
        "timestamp_seconds": frame.timestamp_seconds,
        "storage_key": frame.storage_key,
        "trigger_terms": frame.trigger_terms,
        "scene_score": frame.scene_score,
        "metadata": {},
    }


async def _process_ingest(
    *,
    repository: PostgresResearchRepository,
    settings,
    worker_id: str,
) -> int:
    claimed = await repository.claim_ingest_job(
        worker_id=worker_id,
        lease_minutes=(
            settings.research_worker_lease_minutes
        ),
    )
    if claimed is None:
        return 0

    job = claimed["job"]
    source = claimed["source"]
    job_id = UUID(str(job["id"]))
    source_id = UUID(str(source["id"]))
    attempt = int(job["attempt_count"])

    try:
        stored = await asyncio.to_thread(
            download_youtube_video,
            source_url=str(source["source_url"]),
            data_dir=settings.research_data_dir,
            source_id=source_id,
            max_bytes=settings.research_max_upload_bytes,
        )
        await repository.complete_download(
            job_id=job_id,
            source_id=source_id,
            storage_key=stored.storage_key,
            content_sha256=stored.content_sha256,
            size_bytes=stored.size_bytes,
            title=stored.title,
            duration_seconds=stored.duration_seconds,
            mime_type=stored.mime_type,
        )
        print(
            "[research] downloaded "
            f"job_id={job_id} "
            f"bytes={stored.size_bytes}",
            flush=True,
        )
        return 1
    except Exception as exc:
        status = await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error=f"{type(exc).__name__}: {exc}",
            retry_delay_seconds=_retry_delay(attempt),
            retry_status="queued",
        )
        if status == "failed":
            await asyncio.to_thread(
                delete_source_workdir,
                data_dir=settings.research_data_dir,
                source_id=source_id,
                area="downloads",
            )
        print(
            "[research] ingest_error "
            f"job_id={job_id} "
            f"status={status} "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return 0


async def _process_transcription(
    *,
    repository: PostgresResearchRepository,
    settings,
    worker_id: str,
) -> int:
    claimed = await repository.claim_transcription_job(
        worker_id=worker_id,
        lease_minutes=(
            settings.research_worker_lease_minutes
        ),
    )
    if claimed is None:
        return 0

    job = claimed["job"]
    source = claimed["source"]
    job_id = UUID(str(job["id"]))
    source_id = UUID(str(source["id"]))
    attempt = int(job["attempt_count"])
    storage_key = str(
        source.get("storage_key") or ""
    )
    if not storage_key:
        await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error="Research source has no stored video",
            retry_delay_seconds=_retry_delay(attempt),
            retry_status="ready_for_analysis",
        )
        return 0

    video_path = resolve_storage_key(
        settings.research_data_dir,
        storage_key,
    )

    try:
        chunks = await asyncio.to_thread(
            extract_audio_chunks,
            video_path=video_path,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            chunk_seconds=(
                settings.research_audio_chunk_seconds
            ),
            timeout=settings.research_media_timeout_seconds,
        )
        result = await transcribe_chunks(
            chunks=chunks,
            api_key=settings.openai_api_key,
            model=settings.research_transcription_model,
            timeout_seconds=(
                settings.research_transcription_timeout_seconds
            ),
        )
        await repository.save_transcription(
            job_id=job_id,
            source_id=source_id,
            segments=[
                {
                    "segment_index": segment.segment_index,
                    "start_seconds": segment.start_seconds,
                    "end_seconds": segment.end_seconds,
                    "transcript": segment.transcript,
                    "metadata": segment.metadata,
                }
                for segment in result.segments
            ],
            duration_seconds=result.duration_seconds,
            language=result.language,
            provider="openai",
            model=settings.research_transcription_model,
            cost_usd=result.cost_usd,
            chunk_count=result.chunk_count,
        )
        print(
            "[research] transcribed "
            f"job_id={job_id} "
            f"segments={len(result.segments)} "
            f"chunks={result.chunk_count} "
            f"cost_usd={result.cost_usd}",
            flush=True,
        )
        return 1
    except Exception as exc:
        status = await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error=f"{type(exc).__name__}: {exc}",
            retry_delay_seconds=_retry_delay(attempt),
            retry_status="ready_for_analysis",
        )
        print(
            "[research] transcription_error "
            f"job_id={job_id} "
            f"status={status} "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return 0
    finally:
        await asyncio.to_thread(
            delete_source_workdir,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            area="audio",
        )


async def _process_frames(
    *,
    repository: PostgresResearchRepository,
    settings,
    worker_id: str,
) -> int:
    claimed = await repository.claim_scene_job(
        worker_id=worker_id,
        lease_minutes=(
            settings.research_worker_lease_minutes
        ),
    )
    if claimed is None:
        return 0

    job = claimed["job"]
    source = claimed["source"]
    job_id = UUID(str(job["id"]))
    source_id = UUID(str(source["id"]))
    attempt = int(job["attempt_count"])
    storage_key = str(
        source.get("storage_key") or ""
    )
    if not storage_key:
        await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error="Research source has no stored video",
            retry_delay_seconds=_retry_delay(attempt),
            retry_status="ready_for_analysis",
        )
        return 0

    video_path = resolve_storage_key(
        settings.research_data_dir,
        storage_key,
    )

    try:
        transcript_segments = (
            await repository.get_transcript_segments(
                job_id=job_id
            )
        )
        duration = float(
            source.get("duration_seconds") or 0
        )
        periodic_limit = (
            expected_periodic_count(
                duration_seconds=duration,
                every_seconds=(
                    settings.research_periodic_frame_seconds
                ),
                max_frames=(
                    settings.research_max_periodic_frames
                ),
            )
            if duration > 0
            else settings.research_max_periodic_frames
        )

        scene_frames = await asyncio.to_thread(
            extract_scene_frames,
            video_path=video_path,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            threshold=settings.research_scene_threshold,
            max_frames=settings.research_max_scene_frames,
            width=settings.research_frame_width,
            timeout=settings.research_media_timeout_seconds,
        )
        periodic_frames = await asyncio.to_thread(
            extract_periodic_frames,
            video_path=video_path,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            every_seconds=(
                settings.research_periodic_frame_seconds
            ),
            max_frames=periodic_limit,
            width=settings.research_frame_width,
            timeout=settings.research_media_timeout_seconds,
        )
        trigger_points = transcript_trigger_points(
            transcript_segments,
            max_frames=(
                settings.research_max_trigger_frames
            ),
        )
        trigger_frames = await asyncio.to_thread(
            extract_trigger_frames,
            video_path=video_path,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            points=trigger_points,
            width=settings.research_frame_width,
            timeout=settings.research_media_timeout_seconds,
        )

        frames = [
            *scene_frames,
            *periodic_frames,
            *trigger_frames,
        ]
        await repository.save_frames(
            job_id=job_id,
            source_id=source_id,
            frames=[
                _frame_payload(frame)
                for frame in frames
            ],
        )
        print(
            "[research] frames_ready "
            f"job_id={job_id} "
            f"scene={len(scene_frames)} "
            f"periodic={len(periodic_frames)} "
            f"trigger={len(trigger_frames)}",
            flush=True,
        )
        return 1
    except Exception as exc:
        await asyncio.to_thread(
            delete_source_workdir,
            data_dir=settings.research_data_dir,
            source_id=source_id,
            area="frames",
        )
        status = await repository.fail_or_retry_job(
            job_id=job_id,
            source_id=source_id,
            error=f"{type(exc).__name__}: {exc}",
            retry_delay_seconds=_retry_delay(attempt),
            retry_status="ready_for_analysis",
        )
        print(
            "[research] frame_error "
            f"job_id={job_id} "
            f"status={status} "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return 0


async def run_research_ingest_cycle() -> dict[str, int]:
    settings = get_settings()
    if not settings.research_learning_enabled:
        return {
            "ingested": 0,
            "transcribed": 0,
            "framed": 0,
            "cleaned": 0,
            "recovered": 0,
        }

    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    recovered = await repository.release_expired_leases()
    worker_id = (
        f"{socket.gethostname()}-research"
    )

    ingested = await _process_ingest(
        repository=repository,
        settings=settings,
        worker_id=worker_id,
    )
    transcribed = 0
    framed = 0

    if not ingested:
        transcribed = await _process_transcription(
            repository=repository,
            settings=settings,
            worker_id=worker_id,
        )
    if not ingested and not transcribed:
        framed = await _process_frames(
            repository=repository,
            settings=settings,
            worker_id=worker_id,
        )

    cleaned = 0
    cleanup_rows = await repository.get_sources_due_cleanup(
        failed_before=failed_cleanup_cutoff(
            settings.research_failed_retention_hours
        ),
    )
    for source in cleanup_rows:
        storage_key = source.get("storage_key")
        if not storage_key:
            continue
        source_id = UUID(str(source["id"]))
        try:
            await asyncio.to_thread(
                delete_stored_source,
                data_dir=settings.research_data_dir,
                storage_key=str(storage_key),
            )
            for area in (
                "audio",
                "frames",
                "tmp",
            ):
                await asyncio.to_thread(
                    delete_source_workdir,
                    data_dir=settings.research_data_dir,
                    source_id=source_id,
                    area=area,
                )
            await repository.mark_source_deleted(
                source_id=source_id
            )
            cleaned += 1
        except Exception as exc:
            print(
                "[research] cleanup_error "
                f"source_id={source_id} "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )

    return {
        "ingested": ingested,
        "transcribed": transcribed,
        "framed": framed,
        "cleaned": cleaned,
        "recovered": recovered,
    }


async def run_forever() -> None:
    settings = get_settings()
    print(
        "[research] started "
        f"enabled={settings.research_learning_enabled} "
        f"poll_seconds={settings.research_worker_poll_seconds} "
        f"data_dir={settings.research_data_dir} "
        f"transcription_model={settings.research_transcription_model}",
        flush=True,
    )

    while True:
        try:
            result = await run_research_ingest_cycle()
            if settings.research_learning_enabled:
                print(
                    "[research] cycle "
                    f"ingested={result['ingested']} "
                    f"transcribed={result['transcribed']} "
                    f"framed={result['framed']} "
                    f"cleaned={result['cleaned']} "
                    f"recovered={result['recovered']}",
                    flush=True,
                )
        except (
            ResearchRepositoryError,
            ResearchMediaError,
        ) as exc:
            print(
                f"[research] processing_error={exc}",
                flush=True,
            )
        except Exception as exc:
            print(
                f"[research] unexpected_error={exc}",
                flush=True,
            )

        await asyncio.sleep(
            settings.research_worker_poll_seconds
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one research processing cycle and exit",
    )
    args = parser.parse_args()

    if args.once:
        result = asyncio.run(
            run_research_ingest_cycle()
        )
        print(
            "[research] once "
            f"ingested={result['ingested']} "
            f"transcribed={result['transcribed']} "
            f"framed={result['framed']} "
            f"cleaned={result['cleaned']} "
            f"recovered={result['recovered']}",
            flush=True,
        )
        return

    asyncio.run(run_forever())


if __name__ == "__main__":
    main()
