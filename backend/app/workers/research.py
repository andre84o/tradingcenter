from __future__ import annotations

import argparse
import asyncio
import socket
from uuid import UUID

from app.config import get_settings
from app.services.research_ingestion import (
    delete_source_workdir,
    delete_stored_source,
    download_youtube_video,
)
from app.services.research_repository import (
    PostgresResearchRepository,
    ResearchRepositoryError,
    failed_cleanup_cutoff,
)


async def run_research_ingest_cycle() -> dict[str, int]:
    settings = get_settings()
    if not settings.research_learning_enabled:
        return {
            "ingested": 0,
            "failed": 0,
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
    claimed = await repository.claim_ingest_job(
        worker_id=worker_id,
        lease_minutes=(
            settings.research_worker_lease_minutes
        ),
    )

    ingested = 0
    failed = 0
    if claimed is not None:
        job = claimed["job"]
        source = claimed["source"]
        job_id = UUID(str(job["id"]))
        source_id = UUID(str(source["id"]))
        attempt = int(job["attempt_count"])

        stored = None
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
            ingested = 1
            print(
                "[research] downloaded "
                f"job_id={job_id} "
                f"bytes={stored.size_bytes}",
                flush=True,
            )
        except Exception as exc:
            delay = min(
                60 * (2 ** max(0, attempt - 1)),
                15 * 60,
            )
            status = await repository.fail_or_retry_job(
                job_id=job_id,
                source_id=source_id,
                error=f"{type(exc).__name__}: {exc}",
                retry_delay_seconds=delay,
            )
            failed = int(status == "failed")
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
        try:
            await asyncio.to_thread(
                delete_stored_source,
                data_dir=settings.research_data_dir,
                storage_key=str(storage_key),
            )
            await repository.mark_source_deleted(
                source_id=UUID(str(source["id"]))
            )
            cleaned += 1
        except Exception as exc:
            print(
                "[research] cleanup_error "
                f"source_id={source['id']} "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )

    return {
        "ingested": ingested,
        "failed": failed,
        "cleaned": cleaned,
        "recovered": recovered,
    }


async def run_forever() -> None:
    settings = get_settings()
    print(
        "[research] started "
        f"enabled={settings.research_learning_enabled} "
        f"poll_seconds={settings.research_worker_poll_seconds} "
        f"data_dir={settings.research_data_dir}",
        flush=True,
    )

    while True:
        try:
            result = await run_research_ingest_cycle()
            if settings.research_learning_enabled:
                print(
                    "[research] cycle "
                    f"ingested={result['ingested']} "
                    f"failed={result['failed']} "
                    f"cleaned={result['cleaned']} "
                    f"recovered={result['recovered']}",
                    flush=True,
                )
        except ResearchRepositoryError as exc:
            print(
                f"[research] repository_error={exc}",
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
        help="Run one research ingestion cycle and exit",
    )
    args = parser.parse_args()

    if args.once:
        result = asyncio.run(
            run_research_ingest_cycle()
        )
        print(
            "[research] once "
            f"ingested={result['ingested']} "
            f"failed={result['failed']} "
            f"cleaned={result['cleaned']} "
            f"recovered={result['recovered']}",
            flush=True,
        )
        return

    asyncio.run(run_forever())


if __name__ == "__main__":
    main()
