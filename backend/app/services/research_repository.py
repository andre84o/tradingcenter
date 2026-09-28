from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row


class ResearchRepositoryError(RuntimeError):
    pass


class PostgresResearchRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for research learning"
            )
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(
        self,
    ) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url,
            row_factory=dict_row,
        )
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def create_upload_source(
        self,
        *,
        source_id: UUID,
        owner_user_id: UUID,
        original_filename: str,
        mime_type: str | None,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_sources (
                            id, owner_user_id, source_type,
                            original_filename, mime_type,
                            status
                        )
                        values (
                            %s, %s, 'upload',
                            %s, %s, 'ingesting'
                        )
                        returning *
                        """,
                        (
                            source_id,
                            owner_user_id,
                            original_filename,
                            mime_type,
                        ),
                    )
                    source = dict(await cur.fetchone())
                    await cur.execute(
                        """
                        insert into public.research_jobs (
                            source_id, owner_user_id,
                            status, stage, progress_pct
                        )
                        values (
                            %s, %s,
                            'queued', 'ingest', 0
                        )
                        returning *
                        """,
                        (source_id, owner_user_id),
                    )
                    job = dict(await cur.fetchone())
            return {"source": source, "job": job}
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research upload source creation failed: {exc}"
            ) from exc

    async def complete_upload(
        self,
        *,
        source_id: UUID,
        storage_key: str,
        content_sha256: str,
        size_bytes: int,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_sources
                           set storage_key = %s,
                               content_sha256 = %s,
                               size_bytes = %s,
                               status = 'ready_for_analysis',
                               updated_at = now()
                         where id = %s
                        returning *
                        """,
                        (
                            storage_key,
                            content_sha256,
                            size_bytes,
                            source_id,
                        ),
                    )
                    source = await cur.fetchone()
                    if source is None:
                        raise ResearchRepositoryError(
                            "Research source disappeared during upload"
                        )
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = 'transcribe',
                               progress_pct = 10,
                               started_at = coalesce(started_at, now()),
                               updated_at = now(),
                               error = null
                         where source_id = %s
                        returning *
                        """,
                        (source_id,),
                    )
                    job = await cur.fetchone()
                    if job is None:
                        raise ResearchRepositoryError(
                            "Research job disappeared during upload"
                        )
            return {
                "source": dict(source),
                "job": dict(job),
            }
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research upload completion failed: {exc}"
            ) from exc

    async def create_url_source(
        self,
        *,
        owner_user_id: UUID,
        source_url: str,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_sources (
                            owner_user_id, source_type,
                            source_url, status
                        )
                        values (
                            %s, 'youtube',
                            %s, 'queued'
                        )
                        returning *
                        """,
                        (owner_user_id, source_url),
                    )
                    source = dict(await cur.fetchone())
                    await cur.execute(
                        """
                        insert into public.research_jobs (
                            source_id, owner_user_id,
                            status, stage, progress_pct
                        )
                        values (
                            %s, %s,
                            'queued', 'ingest', 0
                        )
                        returning *
                        """,
                        (source["id"], owner_user_id),
                    )
                    job = dict(await cur.fetchone())
            return {"source": source, "job": job}
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research URL source creation failed: {exc}"
            ) from exc

    async def list_jobs(
        self,
        *,
        owner_user_id: UUID,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            j.id,
                            j.source_id,
                            j.status,
                            j.stage,
                            j.progress_pct,
                            j.attempt_count,
                            j.max_attempts,
                            j.error,
                            j.created_at,
                            j.started_at,
                            j.completed_at,
                            j.updated_at,
                            s.source_type,
                            s.source_url,
                            s.original_filename,
                            s.title,
                            s.mime_type,
                            s.size_bytes,
                            s.duration_seconds,
                            s.retention_mode,
                            s.source_deleted_at
                        from public.research_jobs j
                        join public.research_sources s
                          on s.id = j.source_id
                        where j.owner_user_id = %s
                        order by j.created_at desc
                        limit %s
                        """,
                        (owner_user_id, limit),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research job list failed: {exc}"
            ) from exc

    async def get_job(
        self,
        *,
        owner_user_id: UUID,
        job_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            j.*,
                            s.source_type,
                            s.source_url,
                            s.original_filename,
                            s.title,
                            s.mime_type,
                            s.storage_key,
                            s.size_bytes,
                            s.duration_seconds,
                            s.retention_mode,
                            s.source_deleted_at
                        from public.research_jobs j
                        join public.research_sources s
                          on s.id = j.source_id
                        where j.id = %s
                          and j.owner_user_id = %s
                        """,
                        (job_id, owner_user_id),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row else None
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research job read failed: {exc}"
            ) from exc

    async def claim_ingest_job(
        self,
        *,
        worker_id: str,
        lease_minutes: int = 120,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        with candidate as (
                            select j.id
                            from public.research_jobs j
                            join public.research_sources s
                              on s.id = j.source_id
                            where j.status = 'queued'
                              and j.stage = 'ingest'
                              and s.source_type = 'youtube'
                              and j.available_at <= now()
                              and j.attempt_count < j.max_attempts
                            order by j.created_at
                            for update of j skip locked
                            limit 1
                        )
                        update public.research_jobs j
                           set status = 'downloading',
                               progress_pct = 2,
                               attempt_count = j.attempt_count + 1,
                               claimed_at = now(),
                               lease_until = now() + (%s * interval '1 minute'),
                               worker_id = %s,
                               started_at = coalesce(j.started_at, now()),
                               updated_at = now(),
                               error = null
                          from candidate
                         where j.id = candidate.id
                        returning j.*
                        """,
                        (lease_minutes, worker_id),
                    )
                    job = await cur.fetchone()
                    if job is None:
                        return None

                    await cur.execute(
                        """
                        select *
                        from public.research_sources
                        where id = %s
                        """,
                        (job["source_id"],),
                    )
                    source = await cur.fetchone()
                    if source is None:
                        raise ResearchRepositoryError(
                            "Claimed research source is missing"
                        )
                    return {
                        "job": dict(job),
                        "source": dict(source),
                    }
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research job claim failed: {exc}"
            ) from exc

    async def complete_download(
        self,
        *,
        job_id: UUID,
        source_id: UUID,
        storage_key: str,
        content_sha256: str,
        size_bytes: int,
        title: str | None,
        duration_seconds: float | None,
        mime_type: str | None,
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_sources
                           set storage_key = %s,
                               content_sha256 = %s,
                               size_bytes = %s,
                               title = %s,
                               duration_seconds = %s,
                               mime_type = %s,
                               status = 'ready_for_analysis',
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            storage_key,
                            content_sha256,
                            size_bytes,
                            title,
                            duration_seconds,
                            mime_type,
                            source_id,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = 'transcribe',
                               progress_pct = 10,
                               lease_until = null,
                               worker_id = null,
                               updated_at = now(),
                               error = null
                         where id = %s
                        """,
                        (job_id,),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research download completion failed: {exc}"
            ) from exc

    async def fail_or_retry_job(
        self,
        *,
        job_id: UUID,
        source_id: UUID,
        error: str,
        retry_delay_seconds: int,
    ) -> str:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select attempt_count, max_attempts
                        from public.research_jobs
                        where id = %s
                        for update
                        """,
                        (job_id,),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise ResearchRepositoryError(
                            "Research job is missing"
                        )

                    exhausted = (
                        int(row["attempt_count"])
                        >= int(row["max_attempts"])
                    )
                    if exhausted:
                        status = "failed"
                        await cur.execute(
                            """
                            update public.research_jobs
                               set status = 'failed',
                                   error = %s,
                                   lease_until = null,
                                   worker_id = null,
                                   updated_at = now()
                             where id = %s
                            """,
                            (error[:2000], job_id),
                        )
                        await cur.execute(
                            """
                            update public.research_sources
                               set status = 'failed',
                                   updated_at = now()
                             where id = %s
                            """,
                            (source_id,),
                        )
                    else:
                        status = "queued"
                        await cur.execute(
                            """
                            update public.research_jobs
                               set status = 'queued',
                                   error = %s,
                                   available_at = now()
                                     + (%s * interval '1 second'),
                                   lease_until = null,
                                   worker_id = null,
                                   updated_at = now()
                             where id = %s
                            """,
                            (
                                error[:2000],
                                retry_delay_seconds,
                                job_id,
                            ),
                        )
            return status
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research retry update failed: {exc}"
            ) from exc

    async def mark_upload_failed(
        self,
        *,
        source_id: UUID,
        error: str,
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_sources
                           set status = 'failed',
                               updated_at = now()
                         where id = %s
                        """,
                        (source_id,),
                    )
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'failed',
                               error = %s,
                               updated_at = now()
                         where source_id = %s
                        """,
                        (error[:2000], source_id),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research upload failure update failed: {exc}"
            ) from exc

    async def get_sources_due_cleanup(
        self,
        *,
        failed_before: datetime,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select s.*
                        from public.research_sources s
                        where s.storage_key is not null
                          and s.source_deleted_at is null
                          and s.retention_mode <> 'keep_source'
                          and (
                            (
                              s.status = 'completed'
                              and s.retention_mode = 'delete_after_processing'
                            )
                            or (
                              s.status = 'completed'
                              and s.retention_mode = 'keep_24h'
                              and s.updated_at <= now() - interval '24 hours'
                            )
                            or (
                              s.status = 'failed'
                              and s.updated_at <= %s
                            )
                          )
                        order by s.updated_at
                        limit %s
                        """,
                        (failed_before, limit),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research cleanup read failed: {exc}"
            ) from exc

    async def mark_source_deleted(
        self,
        *,
        source_id: UUID,
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_sources
                           set storage_key = null,
                               source_deleted_at = now(),
                               updated_at = now()
                         where id = %s
                        """,
                        (source_id,),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research cleanup update failed: {exc}"
            ) from exc

    async def release_expired_leases(self) -> int:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'queued',
                               available_at = now(),
                               lease_until = null,
                               worker_id = null,
                               updated_at = now(),
                               error = coalesce(
                                 error,
                                 'worker lease expired'
                               )
                         where status = 'downloading'
                           and lease_until is not null
                           and lease_until < now()
                        returning id
                        """
                    )
                    return len(await cur.fetchall())
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research lease recovery failed: {exc}"
            ) from exc


def failed_cleanup_cutoff(hours: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)
