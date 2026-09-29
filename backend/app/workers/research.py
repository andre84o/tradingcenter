from __future__ import annotations

import argparse
import asyncio
import socket
from pathlib import Path
from uuid import UUID

from app.ai.catalog import get_model_spec
from app.ai.providers import AIProviderClient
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
from app.services.research_vision import (
    ResearchVisionError,
    analyze_vision_batch,
    build_segment_visual_summaries,
    select_vision_frames,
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


async def _process_vision(
    *,
    repository: PostgresResearchRepository,
    settings,
    worker_id: str,
) -> int:
    claimed = await repository.claim_vision_job(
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
        frames = await repository.get_vision_frames(
            job_id=job_id
        )
        if not frames:
            raise ResearchVisionError(
                "Research job has no extracted frames"
            )

        has_selection = all(
            isinstance(frame.get("metadata"), dict)
            and isinstance(
                frame["metadata"].get(
                    "vision_selection"
                ),
                dict,
            )
            for frame in frames
        )

        if not has_selection:
            selection = await asyncio.to_thread(
                select_vision_frames,
                frames,
                data_dir=settings.research_data_dir,
                max_frames=(
                    settings.research_vision_max_frames
                ),
                max_trigger_frames=(
                    settings.research_vision_max_trigger_frames
                ),
                max_scene_frames=(
                    settings.research_vision_max_scene_frames
                ),
                minimum_spacing_seconds=(
                    settings.research_vision_min_spacing_seconds
                ),
            )
            if not selection.selected:
                raise ResearchVisionError(
                    "No usable frames survived vision selection"
                )
            await repository.mark_vision_selection(
                job_id=job_id,
                decisions=selection.decisions,
            )
            frames = await repository.get_vision_frames(
                job_id=job_id
            )

        selected = [
            frame
            for frame in frames
            if isinstance(frame.get("metadata"), dict)
            and isinstance(
                frame["metadata"].get(
                    "vision_selection"
                ),
                dict,
            )
            and bool(
                frame["metadata"][
                    "vision_selection"
                ].get("selected")
            )
        ]
        pending = [
            frame
            for frame in selected
            if frame.get("analyzed_at") is None
        ]
        if not selected:
            raise ResearchVisionError(
                "Research vision selection contains no frames"
            )

        transcript_segments = (
            await repository.get_transcript_segments(
                job_id=job_id
            )
        )
        providers = AIProviderClient(settings)

        batch_size = (
            settings.research_vision_batch_size
        )
        for offset in range(
            0,
            len(pending),
            batch_size,
        ):
            batch = pending[
                offset:offset + batch_size
            ]
            analyses, result = (
                await analyze_vision_batch(
                    providers=providers,
                    frames=batch,
                    transcript_segments=(
                        transcript_segments
                    ),
                    data_dir=(
                        settings.research_data_dir
                    ),
                )
            )
            await repository.save_vision_batch(
                job_id=job_id,
                analyses=analyses,
                provider=result.provider,
                model=result.model,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cached_tokens=result.cached_tokens,
                cost_usd=(
                    result.estimated_cost_usd
                ),
            )
            print(
                "[research] vision_batch "
                f"job_id={job_id} "
                f"frames={len(batch)} "
                f"cost_usd={result.estimated_cost_usd}",
                flush=True,
            )

        finished_frames = (
            await repository.get_vision_frames(
                job_id=job_id
            )
        )
        analyzed_selected = [
            frame
            for frame in finished_frames
            if isinstance(frame.get("metadata"), dict)
            and isinstance(
                frame["metadata"].get(
                    "vision_selection"
                ),
                dict,
            )
            and bool(
                frame["metadata"][
                    "vision_selection"
                ].get("selected")
            )
            and frame.get("analyzed_at") is not None
        ]
        if len(analyzed_selected) != len(selected):
            raise ResearchVisionError(
                "Not all selected vision frames were analyzed"
            )

        summaries = (
            build_segment_visual_summaries(
                transcript_segments,
                analyzed_selected,
            )
        )
        model = get_model_spec("vision").model
        await repository.complete_vision(
            job_id=job_id,
            source_id=source_id,
            segment_summaries=summaries,
            selected_count=len(selected),
            analyzed_count=len(
                analyzed_selected
            ),
            skipped_count=(
                len(finished_frames)
                - len(selected)
            ),
            model=model,
        )
        print(
            "[research] vision_ready "
            f"job_id={job_id} "
            f"selected={len(selected)} "
            f"analyzed={len(analyzed_selected)} "
            f"segment_summaries={len(summaries)}",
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
            "[research] vision_error "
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
            "visualized": 0,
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
    visualized = 0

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
    if (
        not ingested
        and not transcribed
        and not framed
    ):
        visualized = await _process_vision(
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
        "visualized": visualized,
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
                    f"visualized={result['visualized']} "
                    f"cleaned={result['cleaned']} "
                    f"recovered={result['recovered']}",
                    flush=True,
                )
        except (
            ResearchRepositoryError,
            ResearchMediaError,
            ResearchVisionError,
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
            f"visualized={result['visualized']} "
            f"cleaned={result['cleaned']} "
            f"recovered={result['recovered']}",
            flush=True,
        )
        return

    asyncio.run(run_forever())


if __name__ == "__main__":
    main()
