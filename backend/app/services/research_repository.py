from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.research_direction import (
    SHORT_SIDE_FEATURE,
    SHORT_SIDE_GAP_CODE,
    SHORT_SIDE_GAP_DOMAIN,
    SHORT_SIDE_GAP_RESOLVER_VERSION,
    SHORT_SIDE_GAP_STATUS,
    parked_short_side_sql,
    short_side_capability_ir,
    short_side_gap_resolution,
)
from app.services.strategy_names import name_strategy_best_effort


# SQL guard: a candidate parked for short-side execution
# (docs/research-document-books.md, "Direction").
_PARKED_C = parked_short_side_sql("c")

# Records the short-side capability gap of one parked candidate. Only a
# candidate that is still parked (needs_feature + short_side_execution)
# gets a row; the Feature Builder never writes this key.
_SHORT_SIDE_GAP_UPSERT_SQL = f"""
insert into public.research_feature_gaps (
    candidate_id,
    research_source_id,
    feature_key,
    normalized_feature_key,
    status,
    resolver_version,
    registry_version,
    resolution,
    source_evidence,
    gap_domain,
    gap_code,
    capability_ir,
    capability_classifier_version
)
select
    c.id,
    c.research_source_id,
    '{SHORT_SIDE_FEATURE}',
    '{SHORT_SIDE_FEATURE}',
    '{SHORT_SIDE_GAP_STATUS}',
    '{SHORT_SIDE_GAP_RESOLVER_VERSION}',
    '{SHORT_SIDE_GAP_RESOLVER_VERSION}',
    %(resolution)s,
    '[]'::jsonb,
    '{SHORT_SIDE_GAP_DOMAIN}',
    '{SHORT_SIDE_GAP_CODE}',
    %(capability_ir)s,
    '{SHORT_SIDE_GAP_RESOLVER_VERSION}'
from public.strategy_candidates c
where c.id = %(candidate_id)s
  and c.status = 'needs_feature'
  and {_PARKED_C}
on conflict (candidate_id, normalized_feature_key)
do update
   set status = excluded.status,
       resolver_version = excluded.resolver_version,
       registry_version = excluded.registry_version,
       resolution = excluded.resolution,
       gap_domain = excluded.gap_domain,
       gap_code = excluded.gap_code,
       capability_ir = excluded.capability_ir,
       capability_classifier_version =
         excluded.capability_classifier_version,
       resolved_at = null,
       last_seen_at = now()
"""


def _short_side_gap_params(
    candidate_id: Any,
    validation_summary: dict[str, Any] | None,
) -> dict[str, Any] | None:
    summary = (
        validation_summary
        if isinstance(validation_summary, dict)
        else {}
    )
    gap = (
        summary.get("feature_gap")
        if isinstance(summary.get("feature_gap"), dict)
        else {}
    )
    if gap.get("feature") != SHORT_SIDE_FEATURE:
        return None
    direction = gap.get("observed_value")
    ambiguous = gap.get("direction_ambiguous")
    return {
        "candidate_id": candidate_id,
        "resolution": Jsonb(
            short_side_gap_resolution(
                direction=direction, ambiguous=ambiguous
            )
        ),
        "capability_ir": Jsonb(
            short_side_capability_ir(
                direction=direction, ambiguous=ambiguous
            )
        ),
    }


class ResearchRepositoryError(RuntimeError):
    pass


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _json_safe(item)
            for key, item in value.items()
        }
    return value


class CandidateValidationFrozen(ResearchRepositoryError):
    """The candidate is a Challenger, promoted or has a strategy version:
    a new run may not rewrite the validation it was promoted on."""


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
        source_type: str = "upload",
        job_type: str = "video_learning",
        manual_text: str = "",
    ) -> dict[str, Any]:
        if source_type not in {"upload", "image", "text"}:
            raise ValueError(
                "Unsupported direct research source type"
            )
        if job_type not in {
            "video_learning",
            "multimodal_learning",
        }:
            raise ValueError(
                "Unsupported research job type"
            )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_sources (
                            id, owner_user_id, source_type,
                            original_filename, mime_type,
                            status, metadata
                        )
                        values (
                            %s, %s, %s,
                            %s, %s, 'ingesting', %s
                        )
                        returning *
                        """,
                        (
                            source_id,
                            owner_user_id,
                            source_type,
                            original_filename,
                            mime_type,
                            Jsonb(
                                {
                                    "input": {
                                        "content_kind": (
                                            "video"
                                            if source_type == "upload"
                                            else source_type
                                        ),
                                        "manual_text": manual_text,
                                        "manual_text_chars": len(
                                            manual_text
                                        ),
                                    }
                                }
                            ),
                        ),
                    )
                    source = dict(await cur.fetchone())
                    await cur.execute(
                        """
                        insert into public.research_jobs (
                            source_id, owner_user_id,
                            job_type, status, stage, progress_pct
                        )
                        values (
                            %s, %s,
                            %s, 'queued', 'ingest', 0
                        )
                        returning *
                        """,
                        (
                            source_id,
                            owner_user_id,
                            job_type,
                        ),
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
                               attempt_count = 0,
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

    async def complete_image_upload(
        self,
        *,
        source_id: UUID,
        storage_key: str,
        content_sha256: str,
        size_bytes: int,
        manual_text: str,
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
                            "Research image source disappeared during upload"
                        )

                    await cur.execute(
                        """
                        select id
                        from public.research_jobs
                        where source_id = %s
                        """,
                        (source_id,),
                    )
                    job_row = await cur.fetchone()
                    if job_row is None:
                        raise ResearchRepositoryError(
                            "Research image job disappeared during upload"
                        )
                    job_id = job_row["id"]

                    await cur.execute(
                        """
                        delete from public.research_segments
                        where source_id = %s
                        """,
                        (source_id,),
                    )
                    await cur.execute(
                        """
                        insert into public.research_segments (
                            source_id, job_id, segment_index,
                            start_seconds, end_seconds,
                            transcript, metadata
                        )
                        values (
                            %s, %s, 0,
                            0, 0,
                            %s, %s
                        )
                        """,
                        (
                            source_id,
                            job_id,
                            manual_text or None,
                            Jsonb(
                                {
                                    "source_kind": "image",
                                    "manual_text": bool(
                                        manual_text
                                    ),
                                }
                            ),
                        ),
                    )
                    await cur.execute(
                        """
                        delete from public.research_frames
                        where job_id = %s
                        """,
                        (job_id,),
                    )
                    await cur.execute(
                        """
                        insert into public.research_frames (
                            source_id,
                            job_id,
                            frame_kind,
                            frame_index,
                            timestamp_seconds,
                            storage_key,
                            trigger_terms,
                            metadata
                        )
                        values (
                            %s, %s,
                            'source_image', 0, 0,
                            %s, '[]'::jsonb,
                            %s
                        )
                        """,
                        (
                            source_id,
                            job_id,
                            storage_key,
                            Jsonb(
                                {
                                    "source_kind": "image"
                                }
                            ),
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = 'analyze_visuals',
                               progress_pct = 55,
                               attempt_count = 0,
                               started_at = coalesce(started_at, now()),
                               updated_at = now(),
                               error = null
                         where id = %s
                        returning *
                        """,
                        (job_id,),
                    )
                    job = await cur.fetchone()
                    if job is None:
                        raise ResearchRepositoryError(
                            "Research image job disappeared during upload"
                        )
            return {
                "source": dict(source),
                "job": dict(job),
            }
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research image upload completion failed: {exc}"
            ) from exc

    async def complete_text_source(
        self,
        *,
        source_id: UUID,
        manual_text: str,
        content_sha256: str,
        size_bytes: int,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_sources
                           set content_sha256 = %s,
                               size_bytes = %s,
                               status = 'ready_for_analysis',
                               updated_at = now()
                         where id = %s
                        returning *
                        """,
                        (
                            content_sha256,
                            size_bytes,
                            source_id,
                        ),
                    )
                    source = await cur.fetchone()
                    if source is None:
                        raise ResearchRepositoryError(
                            "Research text source disappeared during creation"
                        )

                    await cur.execute(
                        """
                        select id
                        from public.research_jobs
                        where source_id = %s
                        """,
                        (source_id,),
                    )
                    job_row = await cur.fetchone()
                    if job_row is None:
                        raise ResearchRepositoryError(
                            "Research text job disappeared during creation"
                        )
                    job_id = job_row["id"]

                    await cur.execute(
                        """
                        delete from public.research_segments
                        where source_id = %s
                        """,
                        (source_id,),
                    )
                    await cur.execute(
                        """
                        insert into public.research_segments (
                            source_id, job_id, segment_index,
                            start_seconds, end_seconds,
                            transcript, metadata
                        )
                        values (
                            %s, %s, 0,
                            0, 0,
                            %s, %s
                        )
                        """,
                        (
                            source_id,
                            job_id,
                            manual_text,
                            Jsonb(
                                {
                                    "source_kind": "text",
                                    "manual_text": True,
                                }
                            ),
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = 'extract_rules',
                               progress_pct = 70,
                               attempt_count = 0,
                               started_at = coalesce(started_at, now()),
                               updated_at = now(),
                               error = null
                         where id = %s
                        returning *
                        """,
                        (job_id,),
                    )
                    job = await cur.fetchone()
                    if job is None:
                        raise ResearchRepositoryError(
                            "Research text job disappeared during creation"
                        )
            return {
                "source": dict(source),
                "job": dict(job),
            }
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research text source completion failed: {exc}"
            ) from exc

    # ------------------------------------------------ document sources
    # docs/research-document-books.md: a PDF/EPUB book is one `document`
    # source with stored original, sections and document_image frames.

    _DUPLICATE_SOURCE_SQL = """
        select s.*
        from public.research_sources s
        where s.owner_user_id = %s
          and s.content_sha256 = %s
          and s.status <> 'failed'
        order by s.created_at, s.id
        limit 1
    """

    async def _source_with_job(
        self, cur, source: dict[str, Any]
    ) -> dict[str, Any]:
        await cur.execute(
            """
            select *
            from public.research_jobs
            where source_id = %s
            order by created_at
            limit 1
            """,
            (source["id"],),
        )
        job = await cur.fetchone()
        return {
            "source": dict(source),
            "job": dict(job) if job is not None else None,
        }

    async def find_duplicate_source(
        self,
        *,
        owner_user_id: UUID,
        content_sha256: str,
    ) -> dict[str, Any] | None:
        """The owner's existing non-failed source with the same file."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        self._DUPLICATE_SOURCE_SQL,
                        (owner_user_id, content_sha256),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None
                    return await self._source_with_job(cur, row)
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research duplicate check failed: {exc}"
            ) from exc

    async def create_document_source(
        self,
        *,
        source_id: UUID,
        owner_user_id: UUID,
        original_filename: str,
        mime_type: str,
        content_sha256: str,
        manual_text: str = "",
    ) -> dict[str, Any]:
        """Insert the document source + queued job, or return the existing
        duplicate (with ``duplicate_of``) under a per-owner/file lock so
        two concurrent uploads of one file create one source."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (f"research_document:{owner_user_id}:{content_sha256}",),
                    )
                    await cur.execute(
                        self._DUPLICATE_SOURCE_SQL,
                        (owner_user_id, content_sha256),
                    )
                    existing = await cur.fetchone()
                    if existing is not None:
                        payload = await self._source_with_job(cur, existing)
                        payload["duplicate_of"] = str(existing["id"])
                        return payload
                    await cur.execute(
                        """
                        insert into public.research_sources (
                            id, owner_user_id, source_type,
                            original_filename, mime_type, content_sha256,
                            retention_mode, status, metadata
                        )
                        values (
                            %s, %s, 'document',
                            %s, %s, %s,
                            'keep_source', 'ingesting', %s
                        )
                        returning *
                        """,
                        (
                            source_id,
                            owner_user_id,
                            original_filename,
                            mime_type,
                            content_sha256,
                            Jsonb(
                                {
                                    "input": {
                                        "content_kind": "document",
                                        "manual_text": manual_text,
                                        "manual_text_chars": len(
                                            manual_text
                                        ),
                                    }
                                }
                            ),
                        ),
                    )
                    source = dict(await cur.fetchone())
                    await cur.execute(
                        """
                        insert into public.research_jobs (
                            source_id, owner_user_id,
                            job_type, status, stage, progress_pct
                        )
                        values (
                            %s, %s,
                            'multimodal_learning', 'queued', 'ingest', 0
                        )
                        returning *
                        """,
                        (source_id, owner_user_id),
                    )
                    job = dict(await cur.fetchone())
            return {"source": source, "job": job}
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document source creation failed: {exc}"
            ) from exc

    async def complete_document_source(
        self,
        *,
        source_id: UUID,
        storage_key: str,
        content_sha256: str,
        size_bytes: int,
        mime_type: str,
        title: str | None,
        document_metadata: dict[str, Any],
        sections: list[dict[str, Any]],
        figures: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """One transaction: source, every section, every figure, job stage.

        ``sections``: ``{segment_index, transcript, metadata}``;
        ``figures``: ``{frame_index, storage_key, metadata}`` with
        ``metadata.segment_index``. The job goes to ``analyze_visuals``
        when figures exist, otherwise straight to ``extract_rules``.
        """
        if not sections:
            raise ResearchRepositoryError(
                "Research document has no sections"
            )
        stage, progress = (
            ("analyze_visuals", 55) if figures else ("extract_rules", 70)
        )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_sources
                           set storage_key = %s,
                               content_sha256 = %s,
                               size_bytes = %s,
                               mime_type = %s,
                               title = coalesce(title, %s),
                               retention_mode = 'keep_source',
                               metadata = coalesce(metadata, '{}'::jsonb)
                                 || jsonb_build_object('document', %s::jsonb),
                               status = 'ready_for_analysis',
                               updated_at = now()
                         where id = %s
                           and source_type = 'document'
                        returning *
                        """,
                        (
                            storage_key,
                            content_sha256,
                            size_bytes,
                            mime_type,
                            title,
                            Jsonb(_json_safe(document_metadata)),
                            source_id,
                        ),
                    )
                    source = await cur.fetchone()
                    if source is None:
                        raise ResearchRepositoryError(
                            "Research document source disappeared during upload"
                        )
                    await cur.execute(
                        "select id from public.research_jobs where source_id = %s",
                        (source_id,),
                    )
                    job_row = await cur.fetchone()
                    if job_row is None:
                        raise ResearchRepositoryError(
                            "Research document job disappeared during upload"
                        )
                    job_id = job_row["id"]
                    await cur.execute(
                        "delete from public.research_segments where source_id = %s",
                        (source_id,),
                    )
                    await cur.executemany(
                        """
                        insert into public.research_segments (
                            source_id, job_id, segment_index,
                            start_seconds, end_seconds,
                            transcript, metadata
                        )
                        values (%s, %s, %s, 0, 0, %s, %s)
                        """,
                        [
                            (
                                source_id,
                                job_id,
                                int(section["segment_index"]),
                                section["transcript"],
                                Jsonb(_json_safe(section["metadata"])),
                            )
                            for section in sections
                        ],
                    )
                    await cur.execute(
                        "delete from public.research_frames where job_id = %s",
                        (job_id,),
                    )
                    if figures:
                        await cur.executemany(
                            """
                            insert into public.research_frames (
                                source_id, job_id, frame_kind,
                                frame_index, timestamp_seconds,
                                storage_key, trigger_terms, metadata
                            )
                            values (
                                %s, %s, 'document_image',
                                %s, 0,
                                %s, '[]'::jsonb, %s
                            )
                            """,
                            [
                                (
                                    source_id,
                                    job_id,
                                    int(figure["frame_index"]),
                                    figure["storage_key"],
                                    Jsonb(_json_safe(figure["metadata"])),
                                )
                                for figure in figures
                            ],
                        )
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = %s,
                               progress_pct = %s,
                               attempt_count = 0,
                               started_at = coalesce(started_at, now()),
                               updated_at = now(),
                               error = null
                         where id = %s
                        returning *
                        """,
                        (stage, progress, job_id),
                    )
                    job = await cur.fetchone()
                    if job is None:
                        raise ResearchRepositoryError(
                            "Research document job disappeared during upload"
                        )
            return {"source": dict(source), "job": dict(job)}
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document completion failed: {exc}"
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
                            j.progress_detail,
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
                            s.source_deleted_at,
                            s.content_sha256,
                            case
                              when s.source_type = 'document'
                              then s.metadata -> 'document'
                            end as document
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
                            s.source_deleted_at,
                            s.content_sha256,
                            case
                              when s.source_type = 'document'
                              then s.metadata -> 'document'
                            end as document
                        from public.research_jobs j
                        join public.research_sources s
                          on s.id = j.source_id
                        where j.id = %s
                          and j.owner_user_id = %s
                        """,
                        (job_id, owner_user_id),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None

                    job = dict(row)
                    await cur.execute(
                        """
                        select
                            id,
                            status,
                            strategy_type,
                            genome,
                            validation_summary,
                            created_at,
                            updated_at
                        from public.strategy_candidates
                        where research_source_id = %s
                        order by created_at, id
                        """,
                        (job["source_id"],),
                    )
                    job["candidates"] = [
                        dict(candidate)
                        for candidate in await cur.fetchall()
                    ]
                    return job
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
                               attempt_count = 0,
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

    async def _claim_analysis_stage(
        self,
        *,
        worker_id: str,
        lease_minutes: int,
        stage: str,
        running_status: str,
        progress_pct: int,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        with candidate as (
                            select j.id
                            from public.research_jobs j
                            where j.status = 'ready_for_analysis'
                              and j.stage = %s
                              and j.available_at <= now()
                              and j.attempt_count < j.max_attempts
                            order by j.created_at
                            for update of j skip locked
                            limit 1
                        )
                        update public.research_jobs j
                           set status = %s,
                               progress_pct = %s,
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
                        (
                            stage,
                            running_status,
                            progress_pct,
                            lease_minutes,
                            worker_id,
                        ),
                    )
                    job = await cur.fetchone()
                    if job is None:
                        return None

                    await cur.execute(
                        """
                        update public.research_sources
                           set status = 'processing',
                               updated_at = now()
                         where id = %s
                        returning *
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
                f"Research stage claim failed: {exc}"
            ) from exc

    async def claim_transcription_job(
        self,
        *,
        worker_id: str,
        lease_minutes: int,
    ) -> dict[str, Any] | None:
        return await self._claim_analysis_stage(
            worker_id=worker_id,
            lease_minutes=lease_minutes,
            stage="transcribe",
            running_status="transcribing",
            progress_pct=12,
        )

    async def claim_scene_job(
        self,
        *,
        worker_id: str,
        lease_minutes: int,
    ) -> dict[str, Any] | None:
        return await self._claim_analysis_stage(
            worker_id=worker_id,
            lease_minutes=lease_minutes,
            stage="detect_scenes",
            running_status="detecting_scenes",
            progress_pct=38,
        )

    async def claim_vision_job(
        self,
        *,
        worker_id: str,
        lease_minutes: int,
    ) -> dict[str, Any] | None:
        return await self._claim_analysis_stage(
            worker_id=worker_id,
            lease_minutes=lease_minutes,
            stage="analyze_visuals",
            running_status="analyzing_visuals",
            progress_pct=58,
        )

    async def claim_rule_extraction_job(
        self,
        *,
        worker_id: str,
        lease_minutes: int,
    ) -> dict[str, Any] | None:
        return await self._claim_analysis_stage(
            worker_id=worker_id,
            lease_minutes=lease_minutes,
            stage="extract_rules",
            running_status="extracting_rules",
            progress_pct=72,
        )

    async def save_transcription(
        self,
        *,
        job_id: UUID,
        source_id: UUID,
        segments: list[dict[str, Any]],
        duration_seconds: float,
        language: str | None,
        provider: str,
        model: str,
        cost_usd: Any,
        chunk_count: int,
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        delete from public.research_segments
                        where source_id = %s
                        """,
                        (source_id,),
                    )
                    if segments:
                        await cur.executemany(
                            """
                            insert into public.research_segments (
                                source_id, job_id, segment_index,
                                start_seconds, end_seconds,
                                transcript, metadata
                            )
                            values (
                                %(source_id)s, %(job_id)s,
                                %(segment_index)s,
                                %(start_seconds)s, %(end_seconds)s,
                                %(transcript)s, %(metadata)s
                            )
                            """,
                            [
                                {
                                    **segment,
                                    "source_id": source_id,
                                    "job_id": job_id,
                                    "metadata": Jsonb(
                                        segment.get("metadata") or {}
                                    ),
                                }
                                for segment in segments
                            ],
                        )

                    await cur.execute(
                        """
                        update public.research_sources
                           set duration_seconds = %s,
                               status = 'ready_for_analysis',
                               metadata = metadata || %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            duration_seconds,
                            Jsonb(
                                {
                                    "transcription": {
                                        "provider": provider,
                                        "model": model,
                                        "language": language,
                                        "segment_count": len(segments),
                                        "chunk_count": chunk_count,
                                    }
                                }
                            ),
                            source_id,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = 'detect_scenes',
                               progress_pct = 35,
                               attempt_count = 0,
                               lease_until = null,
                               worker_id = null,
                               available_at = now(),
                               updated_at = now(),
                               error = null
                         where id = %s
                        """,
                        (job_id,),
                    )
                    await cur.execute(
                        """
                        insert into public.ai_usage (
                            research_job_id,
                            provider,
                            model,
                            input_tokens,
                            output_tokens,
                            cached_tokens,
                            cost_usd,
                            purpose
                        )
                        values (
                            %s, %s, %s,
                            0, 0, 0,
                            %s,
                            'research_transcription'
                        )
                        """,
                        (
                            job_id,
                            provider,
                            model,
                            cost_usd,
                        ),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research transcription save failed: {exc}"
            ) from exc

    async def get_transcript_segments(
        self,
        *,
        job_id: UUID,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            segment_index,
                            start_seconds,
                            end_seconds,
                            transcript,
                            visual_summary,
                            concepts,
                            metadata
                        from public.research_segments
                        where job_id = %s
                        order by segment_index
                        """,
                        (job_id,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research transcript read failed: {exc}"
            ) from exc

    async def save_frames(
        self,
        *,
        job_id: UUID,
        source_id: UUID,
        frames: list[dict[str, Any]],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        delete from public.research_frames
                        where job_id = %s
                        """,
                        (job_id,),
                    )
                    if frames:
                        await cur.executemany(
                            """
                            insert into public.research_frames (
                                source_id,
                                job_id,
                                frame_kind,
                                frame_index,
                                timestamp_seconds,
                                storage_key,
                                trigger_terms,
                                scene_score,
                                metadata
                            )
                            values (
                                %(source_id)s,
                                %(job_id)s,
                                %(frame_kind)s,
                                %(frame_index)s,
                                %(timestamp_seconds)s,
                                %(storage_key)s,
                                %(trigger_terms)s,
                                %(scene_score)s,
                                %(metadata)s
                            )
                            """,
                            [
                                {
                                    **frame,
                                    "source_id": source_id,
                                    "job_id": job_id,
                                    "trigger_terms": Jsonb(
                                        frame.get("trigger_terms") or []
                                    ),
                                    "metadata": Jsonb(
                                        frame.get("metadata") or {}
                                    ),
                                }
                                for frame in frames
                            ],
                        )

                    counts: dict[str, int] = {}
                    for frame in frames:
                        kind = str(frame["frame_kind"])
                        counts[kind] = (
                            counts.get(kind, 0) + 1
                        )

                    await cur.execute(
                        """
                        update public.research_sources
                           set status = 'ready_for_analysis',
                               metadata = metadata || %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    "keyframes": {
                                        "counts": counts,
                                        "total": len(frames),
                                    }
                                }
                            ),
                            source_id,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = 'analyze_visuals',
                               progress_pct = 55,
                               attempt_count = 0,
                               lease_until = null,
                               worker_id = null,
                               available_at = now(),
                               updated_at = now(),
                               error = null
                         where id = %s
                        """,
                        (job_id,),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research frame save failed: {exc}"
            ) from exc

    async def get_vision_frames(
        self,
        *,
        job_id: UUID,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            id,
                            source_id,
                            job_id,
                            frame_kind,
                            frame_index,
                            timestamp_seconds,
                            storage_key,
                            trigger_terms,
                            scene_score,
                            analyzed_at,
                            metadata
                        from public.research_frames
                        where job_id = %s
                        order by timestamp_seconds, id
                        """,
                        (job_id,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research vision frame read failed: {exc}"
            ) from exc

    async def mark_vision_selection(
        self,
        *,
        job_id: UUID,
        decisions: list[dict[str, Any]],
    ) -> None:
        if not decisions:
            return
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.executemany(
                        """
                        update public.research_frames
                           set metadata = metadata || %(selection)s,
                               analyzed_at = case
                                 when %(selected)s
                                   then analyzed_at
                                 else coalesce(analyzed_at, now())
                               end
                         where job_id = %(job_id)s
                           and id = %(frame_id)s
                        """,
                        [
                            {
                                "job_id": job_id,
                                "frame_id": int(
                                    decision["frame_id"]
                                ),
                                "selected": bool(
                                    decision["selected"]
                                ),
                                "selection": Jsonb(
                                    {
                                        "vision_selection": {
                                            "selected": bool(
                                                decision["selected"]
                                            ),
                                            "reason": str(
                                                decision.get("reason")
                                                or ""
                                            ),
                                            "content_sha256": (
                                                decision.get(
                                                    "content_sha256"
                                                )
                                            ),
                                        }
                                    }
                                ),
                            }
                            for decision in decisions
                        ],
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research vision selection save failed: {exc}"
            ) from exc

    async def save_vision_batch(
        self,
        *,
        job_id: UUID,
        analyses: list[dict[str, Any]],
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int,
        cost_usd: Any,
    ) -> None:
        if not analyses:
            return
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.executemany(
                        """
                        update public.research_frames
                           set metadata = metadata
                                 || %(vision)s
                                 || jsonb_build_object(
                                      'vision_processing',
                                      %(processing)s::jsonb
                                        || jsonb_build_object(
                                             'processed_at', now()
                                           )
                                    ),
                               analyzed_at = now()
                         where job_id = %(job_id)s
                           and id = %(frame_id)s
                        """,
                        [
                            {
                                "job_id": job_id,
                                "frame_id": int(
                                    analysis["frame_id"]
                                ),
                                "vision": Jsonb(
                                    {
                                        "vision": {
                                            key: value
                                            for key, value
                                            in analysis.items()
                                            if key != "frame_id"
                                        }
                                    }
                                ),
                                "processing": Jsonb(
                                    {
                                        "status": "analyzed",
                                        "terminal": True,
                                        "provider": provider,
                                        "model": model,
                                        "visual_evidence_available": True,
                                    }
                                ),
                            }
                            for analysis in analyses
                        ],
                    )
                    await cur.execute(
                        """
                        insert into public.ai_usage (
                            research_job_id,
                            provider,
                            model,
                            input_tokens,
                            output_tokens,
                            cached_tokens,
                            cost_usd,
                            purpose
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s,
                            'research_vision'
                        )
                        """,
                        (
                            job_id,
                            provider,
                            model,
                            input_tokens,
                            output_tokens,
                            cached_tokens,
                            cost_usd,
                        ),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research vision batch save failed: {exc}"
            ) from exc

    async def mark_vision_content_filtered(
        self,
        *,
        job_id: UUID,
        frame_id: int,
        provider: str,
        model: str | None,
        status_code: int | None,
        provider_message: str,
    ) -> bool:
        """Persist a selected frame as terminally provider_content_filtered.

        The provider refused this exact frame through its content filter, so
        no visual model evidence exists for it and it must not be sent again.
        analyzed_at is set because vision processing of the frame is terminal;
        metadata.vision is not written. No ai_usage row is written because a
        refused request reports no usage and token counts are never invented.
        Returns False when the frame was already terminal.
        """

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_frames
                           set metadata = metadata
                                 || jsonb_build_object(
                                      'vision_processing',
                                      %s::jsonb
                                        || jsonb_build_object(
                                             'processed_at', now()
                                           )
                                    ),
                               analyzed_at = now()
                         where job_id = %s
                           and id = %s
                           and analyzed_at is null
                        returning id
                        """,
                        (
                            Jsonb(
                                {
                                    "status": "provider_content_filtered",
                                    "terminal": True,
                                    "reason": "provider_content_filter",
                                    "provider": provider,
                                    "model": model,
                                    "http_status": status_code,
                                    "provider_message": str(
                                        provider_message or ""
                                    )[:500],
                                    "visual_evidence_available": False,
                                }
                            ),
                            job_id,
                            int(frame_id),
                        ),
                    )
                    return await cur.fetchone() is not None
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research vision content-filter save failed: {exc}"
            ) from exc

    async def complete_vision(
        self,
        *,
        job_id: UUID,
        source_id: UUID,
        segment_summaries: list[dict[str, Any]],
        selected_count: int,
        analyzed_count: int,
        skipped_count: int,
        model: str,
        content_filtered_count: int = 0,
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select count(*) as pending
                        from public.research_frames
                        where job_id = %s
                          and metadata
                              -> 'vision_selection'
                              ->> 'selected' = 'true'
                          and analyzed_at is null
                          and coalesce(
                                metadata
                                  -> 'vision_processing'
                                  ->> 'status',
                                ''
                              ) <> 'provider_content_filtered'
                        """,
                        (job_id,),
                    )
                    row = await cur.fetchone()
                    if row and int(row["pending"]) > 0:
                        raise ResearchRepositoryError(
                            "Research vision still has pending selected frames"
                        )

                    if segment_summaries:
                        await cur.executemany(
                            """
                            update public.research_segments
                               set visual_summary = %(visual_summary)s,
                                   metadata = metadata || %(metadata)s
                             where job_id = %(job_id)s
                               and segment_index = %(segment_index)s
                            """,
                            [
                                {
                                    "job_id": job_id,
                                    "segment_index": int(
                                        item["segment_index"]
                                    ),
                                    "visual_summary": str(
                                        item["visual_summary"]
                                    ),
                                    "metadata": Jsonb(
                                        {
                                            "vision_frame_ids": item.get(
                                                "vision_frame_ids"
                                            )
                                            or []
                                        }
                                    ),
                                }
                                for item in segment_summaries
                            ],
                        )

                    await cur.execute(
                        """
                        update public.research_sources
                           set status = 'ready_for_analysis',
                               metadata = metadata || %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    "vision": {
                                        "model": model,
                                        "selected_frames": selected_count,
                                        "analyzed_frames": analyzed_count,
                                        "content_filtered_frames": (
                                            content_filtered_count
                                        ),
                                        "skipped_frames": skipped_count,
                                        "segments_with_visuals": len(
                                            segment_summaries
                                        ),
                                        "visual_evidence": (
                                            "transcript_only"
                                            if analyzed_count == 0
                                            else (
                                                "partial"
                                                if content_filtered_count
                                                else "complete"
                                            )
                                        ),
                                    }
                                }
                            ),
                            source_id,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = 'extract_rules',
                               progress_pct = 70,
                               attempt_count = 0,
                               lease_until = null,
                               worker_id = null,
                               available_at = now(),
                               updated_at = now(),
                               error = null
                         where id = %s
                        """,
                        (job_id,),
                    )
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research vision completion failed: {exc}"
            ) from exc

    async def save_rule_provider_output(
        self,
        *,
        job_id: UUID,
        source_id: UUID,
        metadata_key: str,
        payload: dict[str, Any],
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int,
        cost_usd: Any,
        purpose: str,
    ) -> None:
        if metadata_key not in {
            "rule_extraction_deepseek",
            "rule_extraction_critic",
            "rule_extraction_kimi",  # legacy persisted metadata
        }:
            raise ValueError(
                "Unsupported research rule metadata key"
            )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_sources
                           set metadata = metadata || %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    metadata_key: payload
                                }
                            ),
                            source_id,
                        ),
                    )
                    await cur.execute(
                        """
                        insert into public.ai_usage (
                            research_job_id,
                            provider,
                            model,
                            input_tokens,
                            output_tokens,
                            cached_tokens,
                            cost_usd,
                            purpose
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            job_id,
                            provider,
                            model,
                            input_tokens,
                            output_tokens,
                            cached_tokens,
                            cost_usd,
                            purpose,
                        ),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research rule provider output save failed: {exc}"
            ) from exc

    async def save_segment_concepts(
        self,
        *,
        job_id: UUID,
        concepts_by_segment: dict[int, list[dict[str, Any]]],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_segments
                           set concepts = '[]'::jsonb
                         where job_id = %s
                        """,
                        (job_id,),
                    )
                    if concepts_by_segment:
                        await cur.executemany(
                            """
                            update public.research_segments
                               set concepts = %(concepts)s
                             where job_id = %(job_id)s
                               and segment_index = %(segment_index)s
                            """,
                            [
                                {
                                    "job_id": job_id,
                                    "segment_index": int(
                                        segment_index
                                    ),
                                    "concepts": Jsonb(
                                        concepts
                                    ),
                                }
                                for (
                                    segment_index,
                                    concepts,
                                ) in concepts_by_segment.items()
                            ],
                        )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research segment concept save failed: {exc}"
            ) from exc

    async def save_strategy_candidates(
        self,
        *,
        source_id: UUID,
        candidates: list[dict[str, Any]],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        delete from public.strategy_candidates
                         where research_source_id = %s
                           and origin_type = 'research_source'
                           and status = 'draft'
                        """,
                        (source_id,),
                    )
                    if not candidates:
                        return

                    await cur.executemany(
                        """
                        insert into public.strategy_candidates (
                            id,
                            origin_type,
                            research_source_id,
                            extraction_schema_version,
                            title,
                            strategy_type,
                            lineage,
                            hypothesis,
                            genome,
                            evidence,
                            status,
                            validation_summary
                        )
                        values (
                            %(id)s,
                            'research_source',
                            %(source_id)s,
                            %(extraction_schema_version)s,
                            %(title)s,
                            %(strategy_type)s,
                            %(lineage)s,
                            %(hypothesis)s,
                            %(genome)s,
                            %(evidence)s,
                            %(status)s,
                            %(validation_summary)s
                        )
                        on conflict (id) do update
                           set extraction_schema_version =
                                 excluded.extraction_schema_version,
                               title = excluded.title,
                               strategy_type = excluded.strategy_type,
                               lineage = excluded.lineage,
                               hypothesis = excluded.hypothesis,
                               genome = excluded.genome,
                               evidence = excluded.evidence,
                               updated_at = now()
                         where public.strategy_candidates.status = 'draft'
                        """,
                        [
                            {
                                **candidate,
                                "source_id": source_id,
                                "extraction_schema_version": (
                                    candidate.get(
                                        "extraction_schema_version"
                                    )
                                ),
                                "hypothesis": Jsonb(
                                    candidate.get(
                                        "hypothesis"
                                    )
                                    or {}
                                ),
                                "genome": Jsonb(
                                    candidate.get(
                                        "genome"
                                    )
                                    or {}
                                ),
                                "evidence": Jsonb(
                                    candidate.get(
                                        "evidence"
                                    )
                                    or {}
                                ),
                                "validation_summary": Jsonb(
                                    candidate.get(
                                        "validation_summary"
                                    )
                                    or {}
                                ),
                            }
                            for candidate in candidates
                        ],
                    )
                    # Short/ambiguous candidates are parked at creation;
                    # record their known capability gap.
                    gap_rows = [
                        params
                        for params in (
                            _short_side_gap_params(
                                candidate["id"],
                                candidate.get("validation_summary"),
                            )
                            for candidate in candidates
                            if candidate.get("status") == "needs_feature"
                        )
                        if params is not None
                    ]
                    if gap_rows:
                        await cur.executemany(
                            _SHORT_SIDE_GAP_UPSERT_SQL,
                            gap_rows,
                        )
                for candidate in candidates:
                    await name_strategy_best_effort(conn, candidate["id"])
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research strategy candidate save failed: {exc}"
            ) from exc

    async def complete_rule_extraction(
        self,
        *,
        job_id: UUID,
        source_id: UUID,
        candidate_count: int,
        adapter_eligible_count: int,
        concept_count: int,
        review_status: str,
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_sources
                           set status = 'ready_for_analysis',
                               metadata = metadata || %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    "rule_extraction": {
                                        "candidate_count": candidate_count,
                                        "adapter_eligible_count": (
                                            adapter_eligible_count
                                        ),
                                        "concept_count": concept_count,
                                        "candidate_status": "draft",
                                        "next_stage": (
                                            "rule_adapter_backtest"
                                        ),
                                    },
                                    "rule_review_state": {
                                        "status": review_status,
                                        "attempt_count": 0,
                                    },
                                }
                            ),
                            source_id,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = 'backtest_candidates',
                               progress_pct = 80,
                               attempt_count = 0,
                               lease_until = null,
                               worker_id = null,
                               available_at = now(),
                               updated_at = now(),
                               error = null
                         where id = %s
                        """,
                        (job_id,),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research rule extraction completion failed: {exc}"
            ) from exc

    async def claim_candidate_validation_job(
        self,
        *,
        worker_id: str,
        lease_minutes: int,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        with candidate as (
                            select id
                            from public.research_jobs
                            where status = 'ready_for_analysis'
                              and stage = 'backtest_candidates'
                              and available_at <= now()
                              and attempt_count < max_attempts
                            order by created_at
                            for update skip locked
                            limit 1
                        )
                        update public.research_jobs j
                           set status = 'backtesting',
                               progress_pct = 82,
                               progress_detail = '{}'::jsonb,
                               attempt_count = j.attempt_count + 1,
                               claimed_at = now(),
                               lease_until = now()
                                 + (%s * interval '1 minute'),
                               worker_id = %s,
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
                        update public.strategy_candidates
                           set status = 'queued_backtest',
                               updated_at = now()
                         where research_source_id = %s
                           and status in (
                               'draft',
                               'queued_backtest',
                               'backtesting',
                               'walk_forward'
                           )
                           -- Document hypotheses and document rules whose
                           -- stated parameters are missing stay draft: they
                           -- are research ideas, never rule-adapter input.
                           and not (
                               coalesce(
                                 evidence
                                   -> 'deterministic_testability'
                                   -> 'adapter_blockers',
                                 '[]'::jsonb
                               ) ?| array[
                                 'document_hypothesis_without_source_citation',
                                 'document_parameters_missing'
                               ]
                           )
                        """,
                        (job["source_id"],),
                    )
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
                            "Candidate validation source is missing"
                        )
                    return {
                        "job": dict(job),
                        "source": dict(source),
                    }
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research candidate validation claim failed: {exc}"
            ) from exc

    async def get_strategy_candidates(
        self,
        *,
        source_id: UUID,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.strategy_candidates
                        where research_source_id = %s
                        order by created_at, id
                        """,
                        (source_id,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research candidate list failed: {exc}"
            ) from exc

    async def update_strategy_candidate_validation(
        self,
        *,
        candidate_id: UUID,
        status: str,
        validation_summary: dict[str, Any],
    ) -> None:
        allowed = {
            "queued_backtest",
            "backtesting",
            "walk_forward",
            "validated",
            "needs_feature",
            "rejected",
        }
        if status not in allowed:
            raise ValueError(
                f"Unsupported candidate validation status: {status}"
            )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    # A promoted strategy keeps the validation it was
                    # promoted on: a later, shorter or holdout run never
                    # rewrites a Challenger, a promoted candidate or one with
                    # a strategy version (docs/architecture.md, "Candidate
                    # validation is frozen once promoted").
                    await cur.execute(
                        """
                        update public.strategy_candidates c
                           set status = %s,
                               validation_summary = %s,
                               updated_at = now()
                         where c.id = %s
                           and c.status not in ('challenger', 'promoted')
                           and not exists (
                             select 1 from public.challengers h
                              where h.source_candidate_id = c.id
                           )
                           and not exists (
                             select 1 from public.strategy_versions sv
                              where sv.source_candidate_id = c.id
                           )
                        """,
                        (
                            status,
                            Jsonb(validation_summary),
                            candidate_id,
                        ),
                    )
                    if cur.rowcount == 0:
                        await cur.execute(
                            "select status from public.strategy_candidates"
                            " where id = %s",
                            (candidate_id,),
                        )
                        if await cur.fetchone() is not None:
                            raise CandidateValidationFrozen(
                                f"Candidate {candidate_id} is promoted "
                                "(Challenger or strategy version); its "
                                "validation is frozen"
                            )
                    gap_params = (
                        _short_side_gap_params(
                            candidate_id, validation_summary
                        )
                        if status == "needs_feature"
                        else None
                    )
                    if gap_params is not None:
                        # Validation safety net parked a non-long candidate.
                        await cur.execute(
                            _SHORT_SIDE_GAP_UPSERT_SQL,
                            gap_params,
                        )
        except CandidateValidationFrozen:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research candidate validation save failed: {exc}"
            ) from exc

    async def list_feature_registry(
        self,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            feature_key,
                            feature_version,
                            feature_kind,
                            status,
                            spec,
                            verification,
                            fingerprint,
                            verified_at,
                            updated_at
                        from public.research_feature_registry
                        order by feature_key, feature_version
                        """
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research feature registry read failed: {exc}"
            ) from exc

    async def list_historical_capability_coverage(
        self,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            exchange,
                            symbol,
                            interval_minutes,
                            min(open_time) as start_at,
                            max(open_time) as end_at,
                            count(*)::bigint as candle_count,
                            array_agg(
                              distinct source
                              order by source
                            ) as sources
                        from public.historical_candles
                        group by
                            exchange,
                            symbol,
                            interval_minutes
                        order by
                            exchange,
                            symbol,
                            interval_minutes
                        """
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Historical capability coverage read failed: {exc}"
            ) from exc

    async def sync_capability_registry(
        self,
        *,
        snapshot: dict[str, Any],
    ) -> None:
        capabilities = [
            item
            for item in snapshot.get("capabilities") or []
            if isinstance(item, dict)
        ]
        registry_fingerprint = str(
            snapshot.get("registry_fingerprint") or ""
        )
        if not registry_fingerprint:
            raise ValueError(
                "Capability registry snapshot requires fingerprint"
            )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    if capabilities:
                        await cur.executemany(
                            """
                            insert into public.research_capability_registry (
                                capability_key,
                                capability_version,
                                capability_type,
                                lifecycle,
                                definition,
                                availability,
                                provenance,
                                verification,
                                definition_fingerprint,
                                availability_fingerprint,
                                fingerprint,
                                last_seen_registry_fingerprint
                            )
                            values (
                                %(capability_key)s,
                                %(capability_version)s,
                                %(capability_type)s,
                                %(lifecycle)s,
                                %(definition)s,
                                %(availability)s,
                                %(provenance)s,
                                %(verification)s,
                                %(definition_fingerprint)s,
                                %(availability_fingerprint)s,
                                %(fingerprint)s,
                                %(registry_fingerprint)s
                            )
                            on conflict (
                                capability_key,
                                capability_version
                            )
                            do update
                               set capability_type = excluded.capability_type,
                                   lifecycle = excluded.lifecycle,
                                   definition = excluded.definition,
                                   availability = excluded.availability,
                                   provenance = excluded.provenance,
                                   verification = excluded.verification,
                                   definition_fingerprint =
                                     excluded.definition_fingerprint,
                                   availability_fingerprint =
                                     excluded.availability_fingerprint,
                                   fingerprint = excluded.fingerprint,
                                   last_seen_at = now(),
                                   last_seen_registry_fingerprint =
                                     excluded.last_seen_registry_fingerprint
                            """,
                            [
                                {
                                    **item,
                                    "definition": Jsonb(
                                        item.get("definition") or {}
                                    ),
                                    "availability": Jsonb(
                                        item.get("availability") or {}
                                    ),
                                    "provenance": Jsonb(
                                        item.get("provenance") or {}
                                    ),
                                    "verification": Jsonb(
                                        item.get("verification") or {}
                                    ),
                                    "registry_fingerprint": (
                                        registry_fingerprint
                                    ),
                                }
                                for item in capabilities
                            ],
                        )

                    await cur.execute(
                        """
                        insert into
                          public.research_capability_registry_snapshots (
                            registry_fingerprint,
                            registry_version,
                            schema_version,
                            capability_count,
                            capability_fingerprints,
                            authority,
                            freshness
                          )
                        values (%s, %s, %s, %s, %s, %s, %s)
                        on conflict (registry_fingerprint)
                        do nothing
                        """,
                        (
                            registry_fingerprint,
                            str(snapshot.get("registry_version") or ""),
                            str(snapshot.get("schema_version") or ""),
                            int(snapshot.get("capability_count") or 0),
                            Jsonb(
                                snapshot.get(
                                    "capability_fingerprints"
                                )
                                or {}
                            ),
                            Jsonb(snapshot.get("authority") or {}),
                            Jsonb(snapshot.get("freshness") or {}),
                        ),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Capability registry sync failed: {exc}"
            ) from exc

    async def sync_feature_registry(
        self,
        *,
        entries: list[dict[str, Any]],
    ) -> None:
        if not entries:
            return
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.executemany(
                        """
                        insert into public.research_feature_registry (
                            feature_key,
                            feature_version,
                            feature_kind,
                            status,
                            spec,
                            verification,
                            fingerprint,
                            verified_at
                        )
                        values (
                            %(feature_key)s,
                            %(feature_version)s,
                            %(feature_kind)s,
                            %(status)s,
                            %(spec)s,
                            %(verification)s,
                            %(fingerprint)s,
                            case
                              when %(status)s = 'verified'
                              then now()
                              else null
                            end
                        )
                        on conflict (
                            feature_key,
                            feature_version
                        )
                        do update
                           set feature_kind = excluded.feature_kind,
                               status = excluded.status,
                               spec = excluded.spec,
                               verification = excluded.verification,
                               fingerprint = excluded.fingerprint,
                               verified_at = case
                                 when excluded.status = 'verified'
                                 then coalesce(
                                   public.research_feature_registry.verified_at,
                                   now()
                                 )
                                 else null
                               end,
                               updated_at = now()
                        """,
                        [
                            {
                                **entry,
                                "spec": Jsonb(
                                    entry.get("spec")
                                    or {}
                                ),
                                "verification": Jsonb(
                                    entry.get(
                                        "verification"
                                    )
                                    or {}
                                ),
                            }
                            for entry in entries
                        ],
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research feature registry sync failed: {exc}"
            ) from exc

    async def list_verified_feature_registry(
        self,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            feature_key,
                            feature_version,
                            feature_kind,
                            status,
                            spec,
                            verification,
                            fingerprint,
                            verified_at,
                            updated_at
                        from public.research_feature_registry
                        where status = 'verified'
                        order by feature_key, feature_version
                        """
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research feature registry read failed: {exc}"
            ) from exc

    async def sync_feature_gaps(
        self,
        *,
        candidate_id: UUID,
        source_id: UUID | None,
        resolver_version: str,
        registry_version: str,
        resolutions: list[dict[str, Any]],
    ) -> None:
        if not resolutions:
            return
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.executemany(
                        """
                        insert into public.research_feature_gaps (
                            candidate_id,
                            research_source_id,
                            feature_key,
                            normalized_feature_key,
                            status,
                            resolver_version,
                            registry_version,
                            resolution,
                            source_evidence,
                            resolved_at
                        )
                        values (
                            %(candidate_id)s,
                            %(source_id)s,
                            %(feature_key)s,
                            %(normalized_feature_key)s,
                            %(status)s,
                            %(resolver_version)s,
                            %(registry_version)s,
                            %(resolution)s,
                            %(source_evidence)s,
                            case
                              when %(status)s in (
                                'resolved_existing',
                                'resolved_derived',
                                'informational'
                              )
                              then now()
                              else null
                            end
                        )
                        on conflict (
                            candidate_id,
                            normalized_feature_key
                        )
                        do update
                           set research_source_id = excluded.research_source_id,
                               feature_key = excluded.feature_key,
                               status = excluded.status,
                               resolver_version = excluded.resolver_version,
                               registry_version = excluded.registry_version,
                               resolution = excluded.resolution,
                               source_evidence = excluded.source_evidence,
                               last_seen_at = now(),
                               resolved_at = case
                                 when excluded.status in (
                                   'resolved_existing',
                                   'resolved_derived',
                                   'informational'
                                 )
                                 then coalesce(
                                   public.research_feature_gaps.resolved_at,
                                   now()
                                 )
                                 else null
                               end
                        """,
                        [
                            {
                                "candidate_id": candidate_id,
                                "source_id": source_id,
                                "feature_key": str(
                                    resolution.get(
                                        "original_feature"
                                    )
                                    or resolution.get(
                                        "feature_key"
                                    )
                                    or ""
                                ),
                                "normalized_feature_key": str(
                                    resolution.get(
                                        "feature_key"
                                    )
                                    or ""
                                ),
                                "status": str(
                                    resolution.get(
                                        "status"
                                    )
                                    or "pending"
                                ),
                                "resolver_version": resolver_version,
                                "registry_version": registry_version,
                                "resolution": Jsonb(
                                    {
                                        key: value
                                        for key, value
                                        in resolution.items()
                                        if key
                                        != "source_evidence"
                                    }
                                ),
                                "source_evidence": Jsonb(
                                    resolution.get(
                                        "source_evidence"
                                    )
                                    or []
                                ),
                            }
                            for resolution in resolutions
                            if str(
                                resolution.get(
                                    "feature_key"
                                )
                                or ""
                            )
                        ],
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research feature-gap sync failed: {exc}"
            ) from exc

    async def sync_capability_gap_observations(
        self,
        *,
        observations: list[dict[str, Any]],
    ) -> None:
        if not observations:
            return
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.executemany(
                        """
                        update public.research_feature_gaps
                           set gap_domain = %(gap_domain)s,
                               gap_code = %(gap_code)s,
                               capability_ir = %(capability_ir)s,
                               capability_registry_fingerprint =
                                 %(registry_fingerprint)s,
                               capability_classifier_version =
                                 %(classifier_version)s,
                               capability_observation_fingerprint =
                                 %(observation_fingerprint)s,
                               last_seen_at = now()
                         where candidate_id = %(candidate_id)s
                           and normalized_feature_key = %(feature_key)s
                        """,
                        [
                            {
                                **observation,
                                "capability_ir": Jsonb(
                                    observation.get("capability_ir") or {}
                                ),
                            }
                            for observation in observations
                        ],
                    )

                    await cur.executemany(
                        """
                        insert into public.research_capability_gap_events (
                          event_fingerprint,
                          candidate_id,
                          research_source_id,
                          normalized_feature_key,
                          event_type,
                          gap_domain,
                          gap_code,
                          capability_ir,
                          registry_fingerprint,
                          resolver_version,
                          classifier_version,
                          provenance
                        )
                        values (
                          %(observation_fingerprint)s,
                          %(candidate_id)s,
                          %(source_id)s,
                          %(feature_key)s,
                          %(event_type)s,
                          %(gap_domain)s,
                          %(gap_code)s,
                          %(capability_ir)s,
                          %(registry_fingerprint)s,
                          %(resolver_version)s,
                          %(classifier_version)s,
                          %(provenance)s
                        )
                        on conflict (event_fingerprint)
                        do nothing
                        """,
                        [
                            {
                                **observation,
                                "capability_ir": Jsonb(
                                    observation.get("capability_ir") or {}
                                ),
                                "resolver_version": str(
                                    (
                                        observation.get("capability_ir")
                                        if isinstance(
                                            observation.get("capability_ir"),
                                            dict,
                                        )
                                        else {}
                                    ).get("resolver_version") or ""
                                ),
                                "provenance": Jsonb(
                                    {
                                        "observation_policy_version": (
                                            observation.get(
                                                "observation_policy_version"
                                            )
                                        ),
                                        "authority": (
                                            observation.get("authority")
                                            or {}
                                        ),
                                    }
                                ),
                            }
                            for observation in observations
                        ],
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Capability gap observation sync failed: {exc}"
            ) from exc

    async def list_capability_gap_observation_rows(
        self,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          candidate_id,
                          research_source_id,
                          normalized_feature_key,
                          gap_domain,
                          gap_code,
                          capability_ir,
                          capability_registry_fingerprint,
                          capability_classifier_version,
                          capability_observation_fingerprint,
                          first_seen_at,
                          last_seen_at
                        from public.research_feature_gaps
                        where capability_ir is not null
                          -- The short-side gap has no B1/B2/B3 path.
                          and not (resolver_version = 'short-side-park-v1')
                        order by first_seen_at, candidate_id,
                                 normalized_feature_key
                        """
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Capability gap observation read failed: {exc}"
            ) from exc

    async def save_capability_operationalization_decisions(
        self,
        *,
        decisions: list[dict[str, Any]],
    ) -> None:
        if not decisions:
            return
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.executemany(
                        """
                        insert into public.research_capability_operationalization_decisions (
                          decision_fingerprint,
                          decision_version,
                          policy_version,
                          candidate_id,
                          research_source_id,
                          normalized_feature_key,
                          gap_domain,
                          gap_code,
                          build_disposition,
                          next_action,
                          dependency_class,
                          approval_class,
                          auto_build_eligible,
                          operator_required,
                          observation_fingerprint,
                          registry_fingerprint,
                          capability_ir,
                          rationale,
                          authority
                        )
                        values (
                          %(decision_fingerprint)s,
                          %(decision_version)s,
                          %(policy_version)s,
                          %(candidate_id)s,
                          %(source_id)s,
                          %(feature_key)s,
                          %(gap_domain)s,
                          %(gap_code)s,
                          %(build_disposition)s,
                          %(next_action)s,
                          %(dependency_class)s,
                          %(approval_class)s,
                          %(auto_build_eligible)s,
                          %(operator_required)s,
                          %(observation_fingerprint)s,
                          %(registry_fingerprint)s,
                          %(capability_ir)s,
                          %(rationale)s,
                          %(authority)s
                        )
                        on conflict (decision_fingerprint)
                        do nothing
                        """,
                        [
                            {
                                **decision,
                                "capability_ir": Jsonb(
                                    decision.get("capability_ir") or {}
                                ),
                                "rationale": Jsonb(
                                    decision.get("rationale") or {}
                                ),
                                "authority": Jsonb(
                                    decision.get("authority") or {}
                                ),
                            }
                            for decision in decisions
                        ],
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                "Capability operationalization decision save failed: "
                f"{exc}"
            ) from exc

    async def list_capability_operationalization_decisions(
        self,
        *,
        policy_version: str | None = None,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select distinct on (
                          candidate_id,
                          normalized_feature_key
                        )
                          id,
                          decision_fingerprint,
                          decision_version,
                          policy_version,
                          candidate_id,
                          research_source_id,
                          normalized_feature_key,
                          gap_domain,
                          gap_code,
                          build_disposition,
                          next_action,
                          dependency_class,
                          approval_class,
                          auto_build_eligible,
                          operator_required,
                          observation_fingerprint,
                          registry_fingerprint,
                          capability_ir,
                          rationale,
                          authority,
                          created_at
                        from public.research_capability_operationalization_decisions
                        where (%s::text is null or policy_version = %s::text)
                        order by
                          candidate_id,
                          normalized_feature_key,
                          created_at desc,
                          id desc
                        """,
                        (
                            policy_version,
                            policy_version,
                        ),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                "Capability operationalization decision read failed: "
                f"{exc}"
            ) from exc

    async def save_capability_approval_requests(
        self,
        *,
        requests: list[dict[str, Any]],
    ) -> None:
        if not requests:
            return
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.executemany(
                        """
                        insert into public.research_capability_approval_requests (
                          request_fingerprint,
                          request_version,
                          gate_version,
                          decision_fingerprint,
                          candidate_id,
                          research_source_id,
                          normalized_feature_key,
                          build_disposition,
                          requested_action,
                          approval_class,
                          approval_mode,
                          status,
                          operator_required,
                          next_stage_authorized,
                          generator_eligible,
                          gate_reason,
                          decision_snapshot,
                          authority
                        )
                        values (
                          %(request_fingerprint)s,
                          %(request_version)s,
                          %(gate_version)s,
                          %(decision_fingerprint)s,
                          %(candidate_id)s,
                          %(source_id)s,
                          %(feature_key)s,
                          %(build_disposition)s,
                          %(requested_action)s,
                          %(approval_class)s,
                          %(approval_mode)s,
                          %(status)s,
                          %(operator_required)s,
                          %(next_stage_authorized)s,
                          %(generator_eligible)s,
                          %(gate_reason)s,
                          %(decision_snapshot)s,
                          %(authority)s
                        )
                        on conflict (request_fingerprint)
                        do nothing
                        """,
                        [
                            {
                                **request,
                                "decision_snapshot": Jsonb(
                                    _json_safe(
                                        request.get("decision_snapshot")
                                        or {}
                                    )
                                ),
                                "authority": Jsonb(
                                    _json_safe(
                                        request.get("authority") or {}
                                    )
                                ),
                            }
                            for request in requests
                        ],
                    )
                    await cur.executemany(
                        """
                        insert into public.research_capability_approval_events (
                          event_fingerprint,
                          request_fingerprint,
                          decision_fingerprint,
                          candidate_id,
                          normalized_feature_key,
                          event_type,
                          status,
                          actor,
                          reason,
                          payload
                        )
                        values (
                          %(event_fingerprint)s,
                          %(request_fingerprint)s,
                          %(decision_fingerprint)s,
                          %(candidate_id)s,
                          %(feature_key)s,
                          %(event_type)s,
                          %(status)s,
                          %(actor)s,
                          %(reason)s,
                          %(payload)s
                        )
                        on conflict (event_fingerprint)
                        do nothing
                        """,
                        [
                            {
                                **dict(request.get("initial_event") or {}),
                                "payload": Jsonb(
                                    _json_safe(
                                        (
                                            request.get("initial_event")
                                            or {}
                                        ).get("payload")
                                        or {}
                                    )
                                ),
                            }
                            for request in requests
                        ],
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                "Capability approval request save failed: "
                f"{exc}"
            ) from exc

    async def list_capability_approval_requests(
        self,
        *,
        gate_version: str | None = None,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          *
                        from public.research_capability_approval_requests
                        where (%s::text is null or gate_version = %s::text)
                        order by created_at, id
                        """,
                        (
                            gate_version,
                            gate_version,
                        ),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                "Capability approval request read failed: "
                f"{exc}"
            ) from exc

    async def list_capability_dashboard_rows(
        self,
        *,
        owner_user_id: UUID,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """One row per capability gap with the evidence the Capability
        Center diagnoses: the latest B1 decision, B2 request, remediation
        event, B3 generation, schema re-extraction, the source's research
        job and the current Research Feature Registry entry. One query,
        read-only."""
        if not 1 <= limit <= 200:
            raise ValueError("limit must be between 1 and 200")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          now() as observed_at,
                          g.candidate_id,
                          sc.title as candidate_title,
                          sc.status as candidate_status,
                          sc.validation_summary ->> 'rejection_reason'
                            as candidate_rejection_reason,
                          sc.validation_summary #>> '{feature_gap,feature}'
                            as candidate_parked_feature,
                          coalesce(
                            g.research_source_id,
                            sc.research_source_id
                          ) as research_source_id,
                          rs.source_type,
                          rs.title as source_title,
                          rs.original_filename,
                          rs.source_url,
                          g.feature_key,
                          g.normalized_feature_key,
                          g.status as gap_status,
                          g.gap_domain,
                          g.gap_code,
                          g.first_seen_at,
                          g.last_seen_at,
                          g.resolved_at,
                          g.resolution ->> 'reason' as resolution_reason,
                          g.capability_ir -> 'target' as ir_target,
                          (
                            select coalesce(jsonb_agg(jsonb_build_object(
                              'key', m ->> 'requirement_key',
                              'type', m ->> 'requirement_type',
                              'role', m ->> 'role',
                              'reason', m #>> '{resolution,reason}'
                            )), '[]'::jsonb)
                            from jsonb_array_elements(
                              coalesce(
                                g.capability_ir -> 'missing_requirements',
                                '[]'::jsonb
                              )
                            ) m
                          ) as missing_requirements,
                          g.capability_registry_fingerprint,
                          g.capability_classifier_version,
                          g.capability_observation_fingerprint,
                          snap.registry_fingerprint
                            as current_registry_fingerprint,
                          fr.status as registry_status,
                          fr.feature_kind as registry_kind,
                          fr.updated_at as registry_updated_at,
                          fr.verified_at as registry_verified_at,
                          d.decision_fingerprint,
                          d.build_disposition,
                          d.next_action,
                          d.dependency_class,
                          d.approval_class,
                          d.auto_build_eligible,
                          d.operator_required,
                          d.rationale -> 'reason_codes' as decision_reason_codes,
                          d.created_at as decision_created_at,
                          r.request_fingerprint,
                          r.decision_fingerprint as approval_decision_fingerprint,
                          r.status as approval_status,
                          r.approval_mode,
                          r.requested_action,
                          r.gate_reason,
                          r.reviewed_at,
                          r.review_reason,
                          r.created_at as approval_created_at,
                          rem.event_type as remediation_event_type,
                          rem.status as remediation_status,
                          rem.reason as remediation_reason,
                          rem.created_at as remediation_at,
                          gen.status as generation_status,
                          gen.created_at as generation_created_at,
                          rx.id as reextraction_id,
                          rx.status as reextraction_status,
                          rx.reason as reextraction_reason,
                          rx.attempt_number as reextraction_attempt,
                          left(rx.error, 500) as reextraction_error,
                          rx.created_at as reextraction_created_at,
                          rx.completed_at as reextraction_completed_at,
                          j.id as job_id,
                          j.status as job_status,
                          j.stage as job_stage,
                          j.attempt_count as job_attempt_count,
                          j.max_attempts as job_max_attempts,
                          j.lease_until as job_lease_until,
                          j.worker_id as job_worker_id,
                          left(j.error, 500) as job_error,
                          j.updated_at as job_updated_at
                        from public.research_feature_gaps g
                        join public.strategy_candidates sc
                          on sc.id = g.candidate_id
                        join public.research_sources rs
                          on rs.id = coalesce(
                            g.research_source_id,
                            sc.research_source_id
                          )
                        left join lateral (
                          select s1.registry_fingerprint
                          from public.research_capability_registry_snapshots s1
                          order by s1.created_at desc
                          limit 1
                        ) snap on true
                        left join lateral (
                          select f1.status, f1.feature_kind,
                                 f1.updated_at, f1.verified_at
                          from public.research_feature_registry f1
                          where f1.feature_key = g.normalized_feature_key
                          order by f1.updated_at desc
                          limit 1
                        ) fr on true
                        left join lateral (
                          select
                            d1.decision_fingerprint,
                            d1.build_disposition,
                            d1.next_action,
                            d1.dependency_class,
                            d1.approval_class,
                            d1.auto_build_eligible,
                            d1.operator_required,
                            d1.rationale,
                            d1.created_at
                          from public.research_capability_operationalization_decisions d1
                          where d1.candidate_id = g.candidate_id
                            and d1.normalized_feature_key =
                                g.normalized_feature_key
                          order by d1.created_at desc, d1.id desc
                          limit 1
                        ) d on true
                        left join lateral (
                          select
                            r1.request_fingerprint,
                            r1.decision_fingerprint,
                            r1.status,
                            r1.approval_mode,
                            r1.requested_action,
                            r1.gate_reason,
                            r1.reviewed_at,
                            r1.review_reason,
                            r1.created_at
                          from public.research_capability_approval_requests r1
                          where r1.candidate_id = g.candidate_id
                            and r1.normalized_feature_key =
                                g.normalized_feature_key
                          order by r1.created_at desc, r1.id desc
                          limit 1
                        ) r on true
                        left join lateral (
                          select e1.event_type, e1.status,
                                 e1.reason, e1.created_at
                          from public.research_capability_approval_events e1
                          where e1.request_fingerprint = r.request_fingerprint
                            and e1.event_type in (
                              'remediation_queued',
                              'remediation_blocked',
                              'remediation_noop'
                            )
                          order by e1.created_at desc, e1.id desc
                          limit 1
                        ) rem on true
                        left join lateral (
                          select
                            gen1.status,
                            gen1.created_at
                          from public.research_capability_feature_generations gen1
                          where gen1.candidate_id = g.candidate_id
                            and gen1.feature_key =
                                g.normalized_feature_key
                          order by gen1.created_at desc, gen1.id desc
                          limit 1
                        ) gen on true
                        left join lateral (
                          select x1.id, x1.status, x1.reason,
                                 x1.attempt_number, x1.error,
                                 x1.created_at, x1.completed_at
                          from public.research_source_reextractions x1
                          where x1.trigger_candidate_id = g.candidate_id
                          order by x1.created_at desc, x1.id desc
                          limit 1
                        ) rx on true
                        left join lateral (
                          select j1.id, j1.status, j1.stage,
                                 j1.attempt_count, j1.max_attempts,
                                 j1.lease_until, j1.worker_id,
                                 j1.error, j1.updated_at
                          from public.research_jobs j1
                          where j1.source_id = rs.id
                          order by j1.updated_at desc
                          limit 1
                        ) j on true
                        where rs.owner_user_id = %s
                          and g.capability_ir is not null
                        order by coalesce(
                          rem.created_at,
                          gen.created_at,
                          r.created_at,
                          d.created_at,
                          g.last_seen_at
                        ) desc
                        limit %s
                        """,
                        (
                            owner_user_id,
                            limit,
                        ),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                "Capability dashboard read failed: "
                f"{exc}"
            ) from exc

    async def list_generator_eligible_capability_approval_requests(
        self,
        *,
        gate_version: str,
    ) -> list[dict[str, Any]]:
        if not str(gate_version or "").strip():
            raise ValueError("gate_version is required")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          *
                        from public.research_capability_approval_requests
                        where gate_version = %s
                          and status = 'AUTO_APPROVED'
                          and approval_mode = 'AUTO_POLICY'
                          and generator_eligible = true
                          and next_stage_authorized = true
                          and requested_action =
                              'GENERATE_RESEARCH_FEATURE'
                        order by created_at, id
                        """,
                        (gate_version,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                "Generator-eligible capability approval read failed: "
                f"{exc}"
            ) from exc

    async def save_generated_research_features(
        self,
        *,
        generations: list[dict[str, Any]],
    ) -> None:
        if not generations:
            return
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    for generation in generations:
                        entry = (
                            generation.get("registry_entry")
                            if isinstance(
                                generation.get("registry_entry"),
                                dict,
                            )
                            else {}
                        )
                        feature_key = str(
                            generation.get("feature_key") or ""
                        )
                        feature_version = str(
                            generation.get("feature_version") or ""
                        )
                        expected_source = str(
                            generation.get(
                                "source_registry_fingerprint"
                            )
                            or ""
                        )
                        generated_fingerprint = str(
                            generation.get(
                                "generated_registry_fingerprint"
                            )
                            or ""
                        )
                        if (
                            not feature_key
                            or not feature_version
                            or not expected_source
                            or not generated_fingerprint
                            or not entry
                        ):
                            raise ResearchRepositoryError(
                                "Generated research feature is incomplete"
                            )

                        await cur.execute(
                            """
                            select
                              feature_key,
                              feature_version,
                              status,
                              fingerprint
                            from public.research_feature_registry
                            where feature_key = %s
                              and feature_version = %s
                            for update
                            """,
                            (
                                feature_key,
                                feature_version,
                            ),
                        )
                        current = await cur.fetchone()
                        if current is None:
                            raise ResearchRepositoryError(
                                "Generated research feature source registry "
                                "entry is missing"
                            )
                        current_fingerprint = str(
                            current.get("fingerprint") or ""
                        )
                        if current_fingerprint not in {
                            expected_source,
                            generated_fingerprint,
                        }:
                            raise ResearchRepositoryError(
                                "Generated research feature has stale "
                                "source registry fingerprint"
                            )
                        if (
                            str(current.get("status") or "") == "verified"
                            and current_fingerprint
                            != generated_fingerprint
                        ):
                            raise ResearchRepositoryError(
                                "Generated research feature conflicts with "
                                "existing verified registry entry"
                            )

                        await cur.execute(
                            """
                            insert into
                              public.research_capability_feature_generations (
                                generation_fingerprint,
                                generator_version,
                                artifact_version,
                                request_fingerprint,
                                decision_fingerprint,
                                candidate_id,
                                research_source_id,
                                feature_key,
                                feature_version,
                                feature_kind,
                                status,
                                source_registry_fingerprint,
                                generated_registry_fingerprint,
                                implementation_spec,
                                verification,
                                provenance,
                                authority,
                                research_only,
                                execution_authority
                              )
                            values (
                              %(generation_fingerprint)s,
                              %(generator_version)s,
                              %(artifact_version)s,
                              %(request_fingerprint)s,
                              %(decision_fingerprint)s,
                              %(candidate_id)s,
                              %(source_id)s,
                              %(feature_key)s,
                              %(feature_version)s,
                              %(feature_kind)s,
                              %(status)s,
                              %(source_registry_fingerprint)s,
                              %(generated_registry_fingerprint)s,
                              %(implementation_spec)s,
                              %(verification)s,
                              %(provenance)s,
                              %(authority)s,
                              true,
                              false
                            )
                            on conflict (generation_fingerprint)
                            do nothing
                            """,
                            {
                                **generation,
                                "implementation_spec": Jsonb(
                                    _json_safe(
                                        generation.get(
                                            "implementation_spec"
                                        )
                                        or {}
                                    )
                                ),
                                "verification": Jsonb(
                                    _json_safe(
                                        generation.get("verification")
                                        or {}
                                    )
                                ),
                                "provenance": Jsonb(
                                    _json_safe(
                                        generation.get("provenance")
                                        or {}
                                    )
                                ),
                                "authority": Jsonb(
                                    _json_safe(
                                        generation.get("authority")
                                        or {}
                                    )
                                ),
                            },
                        )

                        await cur.execute(
                            """
                            insert into public.research_feature_registry (
                              feature_key,
                              feature_version,
                              feature_kind,
                              status,
                              spec,
                              verification,
                              fingerprint,
                              verified_at
                            )
                            values (
                              %(feature_key)s,
                              %(feature_version)s,
                              %(feature_kind)s,
                              %(status)s,
                              %(spec)s,
                              %(verification)s,
                              %(fingerprint)s,
                              now()
                            )
                            on conflict (
                              feature_key,
                              feature_version
                            )
                            do update
                               set feature_kind = excluded.feature_kind,
                                   status = excluded.status,
                                   spec = excluded.spec,
                                   verification = excluded.verification,
                                   fingerprint = excluded.fingerprint,
                                   verified_at = coalesce(
                                     public.research_feature_registry.verified_at,
                                     now()
                                   ),
                                   updated_at = now()
                            """,
                            {
                                **entry,
                                "spec": Jsonb(
                                    _json_safe(
                                        entry.get("spec") or {}
                                    )
                                ),
                                "verification": Jsonb(
                                    _json_safe(
                                        entry.get("verification")
                                        or {}
                                    )
                                ),
                            },
                        )
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                "Generated research feature persistence failed: "
                f"{exc}"
            ) from exc

    async def get_capability_feature_generation(
        self,
        *,
        generation_fingerprint: str,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          *
                        from public.research_capability_feature_generations
                        where generation_fingerprint = %s
                        """,
                        (generation_fingerprint,),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise ResearchRepositoryError(
                "Generated research feature lookup failed: "
                f"{exc}"
            ) from exc

    async def get_capability_approval_request(
        self,
        *,
        request_fingerprint: str,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          *
                        from public.research_capability_approval_requests
                        where request_fingerprint = %s
                        """,
                        (request_fingerprint,),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise ResearchRepositoryError(
                "Capability approval request lookup failed: "
                f"{exc}"
            ) from exc

    async def get_next_operator_approved_capability_remediation(
        self,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          ar.*,
                          c.research_source_id as candidate_source_id,
                          c.status as candidate_status,
                          c.validation_summary as candidate_validation_summary,
                          c.extraction_schema_version as
                            candidate_extraction_schema_version
                        from public.research_capability_approval_requests ar
                        join public.strategy_candidates c
                          on c.id = ar.candidate_id
                        where ar.status = 'OPERATOR_APPROVED'
                          and ar.approval_mode = 'OPERATOR'
                          and ar.next_stage_authorized = true
                          and ar.generator_eligible = false
                          and ar.requested_action = 'REVIEW_FEATURE_SPEC'
                          and ar.research_source_id is not null
                          and not exists (
                            select 1
                            from public.research_capability_approval_events e
                            where e.request_fingerprint =
                                  ar.request_fingerprint
                              and e.event_type in (
                                'remediation_queued',
                                'remediation_blocked',
                                'remediation_noop'
                              )
                          )
                        order by
                          ar.reviewed_at nulls last,
                          ar.updated_at,
                          ar.id
                        limit 1
                        """
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise ResearchRepositoryError(
                "Capability remediation queue read failed: "
                f"{exc}"
            ) from exc

    async def append_capability_remediation_event(
        self,
        *,
        event: dict[str, Any],
    ) -> bool:
        required = (
            "event_fingerprint",
            "request_fingerprint",
            "decision_fingerprint",
            "candidate_id",
            "feature_key",
            "event_type",
            "status",
            "actor",
        )
        if any(not str(event.get(key) or "").strip() for key in required):
            raise ValueError(
                "Capability remediation event is incomplete"
            )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_capability_approval_events (
                          event_fingerprint,
                          request_fingerprint,
                          decision_fingerprint,
                          candidate_id,
                          normalized_feature_key,
                          event_type,
                          status,
                          actor,
                          reason,
                          payload
                        )
                        values (
                          %(event_fingerprint)s,
                          %(request_fingerprint)s,
                          %(decision_fingerprint)s,
                          %(candidate_id)s,
                          %(feature_key)s,
                          %(event_type)s,
                          %(status)s,
                          %(actor)s,
                          %(reason)s,
                          %(payload)s
                        )
                        on conflict (event_fingerprint)
                        do nothing
                        """,
                        {
                            **event,
                            "payload": Jsonb(
                                _json_safe(event.get("payload") or {})
                            ),
                        },
                    )
                    return bool(cur.rowcount)
        except Exception as exc:
            raise ResearchRepositoryError(
                "Capability remediation event save failed: "
                f"{exc}"
            ) from exc

    async def apply_capability_approval_review(
        self,
        *,
        reviewed: dict[str, Any],
    ) -> dict[str, Any]:
        request_fingerprint = str(
            reviewed.get("request_fingerprint") or ""
        )
        target_status = str(reviewed.get("status") or "")
        review = (
            reviewed.get("review")
            if isinstance(reviewed.get("review"), dict)
            else {}
        )
        operator = str(review.get("operator") or "")
        reason = str(review.get("reason") or "") or None
        event = (
            reviewed.get("review_event")
            if isinstance(
                reviewed.get("review_event"),
                dict,
            )
            else {}
        )
        if not request_fingerprint or not event:
            raise ValueError(
                "Capability approval review is incomplete"
            )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          *
                        from public.research_capability_approval_requests
                        where request_fingerprint = %s
                        for update
                        """,
                        (request_fingerprint,),
                    )
                    current = await cur.fetchone()
                    if current is None:
                        raise ResearchRepositoryError(
                            "Capability approval request does not exist"
                        )
                    current_row = dict(current)
                    current_status = str(
                        current_row.get("status") or ""
                    )
                    if current_status == target_status:
                        return current_row
                    if current_status != "PENDING_OPERATOR_APPROVAL":
                        raise ResearchRepositoryError(
                            "Capability approval request is not pending "
                            "operator review"
                        )

                    await cur.execute(
                        """
                        update public.research_capability_approval_requests
                           set status = %s,
                               next_stage_authorized = %s,
                               generator_eligible = %s,
                               authority = %s,
                               reviewed_by = %s,
                               review_reason = %s,
                               reviewed_at = now(),
                               updated_at = now()
                         where request_fingerprint = %s
                        """,
                        (
                            target_status,
                            bool(
                                reviewed.get(
                                    "next_stage_authorized"
                                )
                            ),
                            bool(
                                reviewed.get("generator_eligible")
                            ),
                            Jsonb(
                                _json_safe(
                                    reviewed.get("authority") or {}
                                )
                            ),
                            operator,
                            reason,
                            request_fingerprint,
                        ),
                    )
                    await cur.execute(
                        """
                        insert into public.research_capability_approval_events (
                          event_fingerprint,
                          request_fingerprint,
                          decision_fingerprint,
                          candidate_id,
                          normalized_feature_key,
                          event_type,
                          status,
                          actor,
                          reason,
                          payload
                        )
                        values (
                          %(event_fingerprint)s,
                          %(request_fingerprint)s,
                          %(decision_fingerprint)s,
                          %(candidate_id)s,
                          %(feature_key)s,
                          %(event_type)s,
                          %(status)s,
                          %(actor)s,
                          %(reason)s,
                          %(payload)s
                        )
                        on conflict (event_fingerprint)
                        do nothing
                        """,
                        {
                            **event,
                            "payload": Jsonb(
                                _json_safe(
                                    event.get("payload") or {}
                                )
                            ),
                        },
                    )
                    await cur.execute(
                        """
                        select
                          *
                        from public.research_capability_approval_requests
                        where request_fingerprint = %s
                        """,
                        (request_fingerprint,),
                    )
                    updated = await cur.fetchone()
                    return dict(updated)
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                "Capability approval review failed: "
                f"{exc}"
            ) from exc

    async def list_feature_gaps_for_capability_observation(
        self,
        *,
        registry_fingerprint: str,
    ) -> list[dict[str, Any]]:
        if not registry_fingerprint:
            raise ValueError(
                "Capability gap observation requires registry fingerprint"
            )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          candidate_id,
                          research_source_id,
                          feature_key,
                          normalized_feature_key,
                          status,
                          resolution,
                          source_evidence,
                          capability_registry_fingerprint,
                          first_seen_at,
                          last_seen_at
                        from public.research_feature_gaps
                        where coalesce(
                                capability_registry_fingerprint,
                                ''
                              ) <> %s
                          -- Never re-classified from a Feature Builder
                          -- resolution: it is not one.
                          and not (resolver_version = 'short-side-park-v1')
                        order by first_seen_at,
                                 candidate_id,
                                 normalized_feature_key
                        """,
                        (registry_fingerprint,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                "Capability gap backfill read failed: "
                f"{exc}"
            ) from exc

    async def save_feature_builder_resolution(
        self,
        *,
        candidate_id: UUID,
        genome: dict[str, Any],
        evidence: dict[str, Any],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.strategy_candidates
                           set genome = %s,
                               evidence = %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            Jsonb(genome),
                            Jsonb(evidence),
                            candidate_id,
                        ),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research feature builder save failed: {exc}"
            ) from exc

    async def get_next_needs_feature_candidate(
        self,
        *,
        registry_fingerprint: str,
        builder_version: str,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        f"""
                        select c.*
                        from public.strategy_candidates c
                        where c.origin_type = 'research_source'
                          and c.status = 'needs_feature'
                          and c.research_source_id is not null
                          -- Parked for short-side execution: no Feature
                          -- Builder work until short execution exists.
                          and not ({_PARKED_C})
                          and (
                            coalesce(
                              c.evidence
                                #>> '{{feature_builder,registry_fingerprint}}',
                              ''
                            ) <> %s
                            or coalesce(
                              c.evidence
                                #>> '{{feature_builder,builder_version}}',
                              ''
                            ) <> %s
                            or (
                              select count(*)
                              from public.research_source_reextractions r
                              where r.research_source_id =
                                    c.research_source_id
                                and r.target_extraction_schema_version =
                                    coalesce(
                                      c.extraction_schema_version,
                                      ''
                                    )
                                and r.reason = 'feature_spec_reextract'
                                and r.status = 'completed'
                            ) > coalesce(
                              nullif(
                                c.evidence #>>
                                  '{{feature_builder,completed_feature_reextract_attempts_seen}}',
                                ''
                              )::integer,
                              0
                            )
                          )
                        order by c.updated_at, c.created_at
                        limit 1
                        """,
                        (
                            registry_fingerprint,
                            builder_version,
                        ),
                    )
                    row = await cur.fetchone()
                    return (
                        dict(row)
                        if row is not None
                        else None
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research feature builder queue read failed: {exc}"
            ) from exc

    async def get_next_legacy_spec_ready_candidate(
        self,
        *,
        current_schema_version: str,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          c.*,
                          coalesce(
                            (
                              select count(*)
                              from public.research_source_reextractions r
                              where r.research_source_id =
                                    c.research_source_id
                                and r.target_extraction_schema_version = %s
                                and r.reason = 'legacy_schema_detected'
                            ),
                            0
                          ) as schema_reextraction_attempts
                        from public.strategy_candidates c
                        where c.origin_type = 'research_source'
                          and c.status = 'needs_feature'
                          and c.research_source_id is not null
                          and not (coalesce(c.validation_summary #>> '{feature_gap,feature}', '') = 'short_side_execution')
                          and coalesce(
                                c.extraction_schema_version,
                                ''
                              ) <> %s
                          and exists (
                            select 1
                            from public.research_feature_gaps fg
                            where fg.candidate_id = c.id
                              and fg.status = 'spec_ready'
                          )
                        order by c.updated_at, c.created_at, c.id
                        limit 1
                        """,
                        (
                            current_schema_version,
                            current_schema_version,
                        ),
                    )
                    row = await cur.fetchone()
                    return (
                        dict(row)
                        if row is not None
                        else None
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                "Legacy schema candidate queue read failed: "
                f"{exc}"
            ) from exc

    async def get_queued_schema_reextraction(
        self,
        *,
        source_id: UUID,
        target_schema_version: str,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.research_source_reextractions
                        where research_source_id = %s
                          and target_extraction_schema_version = %s
                          and status = 'queued'
                        order by created_at desc, id desc
                        limit 1
                        """,
                        (source_id, target_schema_version),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Queued schema re-extraction read failed: {exc}"
            ) from exc

    async def count_completed_schema_reextractions(
        self,
        *,
        source_id: UUID,
        target_schema_version: str,
        reason: str,
    ) -> int:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select count(*) as attempts
                        from public.research_source_reextractions
                        where research_source_id = %s
                          and target_extraction_schema_version = %s
                          and reason = %s
                          and status = 'completed'
                        """,
                        (
                            source_id,
                            target_schema_version,
                            reason,
                        ),
                    )
                    row = await cur.fetchone()
                    return int(row["attempts"] or 0)
        except Exception as exc:
            raise ResearchRepositoryError(
                "Completed schema re-extraction count failed: "
                f"{exc}"
            ) from exc

    async def queue_schema_reextraction(
        self,
        *,
        candidate_id: UUID,
        target_schema_version: str,
        reason: str,
        max_attempts: int,
        allow_same_schema: bool = False,
        capability_approval_request_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        target = str(target_schema_version or "").strip()
        if not target:
            raise ValueError("target_schema_version is required")

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.strategy_candidates
                        where id = %s
                        for update
                        """,
                        (candidate_id,),
                    )
                    candidate = await cur.fetchone()
                    if candidate is None:
                        return {"queued": False, "reason": "candidate_missing"}

                    source_id = candidate["research_source_id"]
                    if source_id is None:
                        return {
                            "queued": False,
                            "reason": "candidate_missing_source",
                        }

                    approval_fingerprint = str(
                        capability_approval_request_fingerprint or ""
                    ).strip()
                    approval: dict[str, Any] | None = None
                    lifecycle_reopened = False
                    previous_validation_summary = (
                        candidate["validation_summary"]
                        if isinstance(
                            candidate["validation_summary"],
                            dict,
                        )
                        else {}
                    )

                    if approval_fingerprint:
                        await cur.execute(
                            """
                            select *
                            from public.research_capability_approval_requests
                            where request_fingerprint = %s
                            for update
                            """,
                            (approval_fingerprint,),
                        )
                        approval_row = await cur.fetchone()
                        if approval_row is None:
                            return {
                                "queued": False,
                                "reason": "capability_approval_missing",
                            }
                        approval = dict(approval_row)
                        authority = (
                            approval.get("authority")
                            if isinstance(
                                approval.get("authority"),
                                dict,
                            )
                            else {}
                        )
                        approval_safe = (
                            str(approval.get("status") or "")
                            == "OPERATOR_APPROVED"
                            and str(
                                approval.get("approval_mode") or ""
                            )
                            == "OPERATOR"
                            and bool(
                                approval.get("next_stage_authorized")
                            )
                            and not bool(
                                approval.get("generator_eligible")
                            )
                            and str(
                                approval.get("requested_action") or ""
                            )
                            == "REVIEW_FEATURE_SPEC"
                            and not any(
                                bool(authority.get(key))
                                for key in (
                                    "capability_building",
                                    "strategy_mutation",
                                    "risk_guard_mutation",
                                    "paper",
                                    "live",
                                )
                            )
                            and bool(
                                str(
                                    approval.get("reviewed_by") or ""
                                ).strip()
                            )
                        )
                        if not approval_safe:
                            return {
                                "queued": False,
                                "reason": (
                                    "capability_approval_not_remediation_safe"
                                ),
                            }
                        if str(approval.get("candidate_id")) != str(
                            candidate_id
                        ):
                            return {
                                "queued": False,
                                "reason": (
                                    "capability_approval_candidate_mismatch"
                                ),
                            }
                        if str(
                            approval.get("research_source_id") or ""
                        ) != str(source_id):
                            return {
                                "queued": False,
                                "reason": (
                                    "capability_approval_source_mismatch"
                                ),
                            }

                        await cur.execute(
                            """
                            select id, status
                            from public.research_source_reextractions
                            where provenance #>>
                                  '{capability_approval_request_fingerprint}'
                                  = %s
                            order by id desc
                            limit 1
                            """,
                            (approval_fingerprint,),
                        )
                        consumed = await cur.fetchone()
                        if consumed is not None:
                            return {
                                "queued": False,
                                "reason": "approval_already_consumed",
                                "reextraction_id": int(consumed["id"]),
                                "reextraction_status": consumed["status"],
                            }

                        candidate_status = str(
                            candidate["status"] or ""
                        )
                        if candidate_status == "rejected":
                            if str(
                                previous_validation_summary.get(
                                    "rejection_reason"
                                )
                                or ""
                            ) != "insufficient_source_evidence":
                                return {
                                    "queued": False,
                                    "reason": (
                                        "rejected_candidate_not_remediable"
                                    ),
                                }
                            lifecycle_reopened = True
                        elif candidate_status != "needs_feature":
                            return {
                                "queued": False,
                                "reason": (
                                    "candidate_lifecycle_not_remediable"
                                ),
                            }
                    elif candidate["status"] != "needs_feature":
                        return {
                            "queued": False,
                            "reason": "candidate_not_needs_feature",
                        }

                    original_schema = str(
                        candidate["extraction_schema_version"] or ""
                    ).strip() or None
                    if original_schema == target and not allow_same_schema:
                        return {
                            "queued": False,
                            "reason": "schema_already_current",
                        }

                    await cur.execute(
                        """
                        select id, attempt_number
                        from public.research_source_reextractions
                        where research_source_id = %s
                          and target_extraction_schema_version = %s
                          and reason = %s
                          and status = 'queued'
                        order by attempt_number desc, id desc
                        limit 1
                        """,
                        (source_id, target, reason),
                    )
                    queued = await cur.fetchone()
                    if queued is not None:
                        if lifecycle_reopened:
                            await cur.execute(
                                """
                                update public.strategy_candidates
                                   set status = 'needs_feature',
                                       validation_summary =
                                         coalesce(
                                           validation_summary,
                                           '{}'::jsonb
                                         )
                                         || %s,
                                       updated_at = now()
                                 where id = %s
                                   and status = 'rejected'
                                """,
                                (
                                    Jsonb(
                                        {
                                            "final_status": "needs_feature",
                                            "rejection_reason": None,
                                            "stage": (
                                                "capability_remediation_reopened"
                                            ),
                                            "capability_remediation": {
                                                "policy_version": (
                                                    "capability-remediation-v1"
                                                ),
                                                "request_fingerprint": (
                                                    approval_fingerprint
                                                ),
                                                "reviewed_by": (
                                                    approval.get("reviewed_by")
                                                    if approval
                                                    else None
                                                ),
                                                "previous_status": "rejected",
                                                "previous_rejection_reason": (
                                                    previous_validation_summary.get(
                                                        "rejection_reason"
                                                    )
                                                ),
                                                "reused_existing_reextraction": True,
                                                "execution_authority": False,
                                                "paper": False,
                                                "live": False,
                                            },
                                            "paper_promotion_allowed": False,
                                        }
                                    ),
                                    candidate_id,
                                ),
                            )
                            if not cur.rowcount:
                                raise ResearchRepositoryError(
                                    "Capability remediation lost rejected "
                                    "candidate lifecycle state"
                                )
                        return {
                            "queued": False,
                            "reason": "already_queued",
                            "attempt_number": int(
                                queued["attempt_number"]
                            ),
                            "lifecycle_reopened": lifecycle_reopened,
                        }

                    await cur.execute(
                        """
                        select count(*) as attempts
                        from public.research_source_reextractions
                        where research_source_id = %s
                          and target_extraction_schema_version = %s
                          and reason = %s
                        """,
                        (source_id, target, reason),
                    )
                    attempts = int(
                        (await cur.fetchone())["attempts"]
                        or 0
                    )
                    if attempts >= max_attempts:
                        await cur.execute(
                            """
                            update public.strategy_candidates
                               set status = 'rejected',
                                   validation_summary =
                                     coalesce(
                                       validation_summary,
                                       '{}'::jsonb
                                     )
                                     || %s,
                                   updated_at = now()
                             where research_source_id = %s
                               and origin_type = 'research_source'
                               and status = 'needs_feature'
                               and not (coalesce(validation_summary #>> '{feature_gap,feature}', '') = 'short_side_execution')
                            """,
                            (
                                Jsonb(
                                    {
                                        "final_status": "rejected",
                                        "rejection_reason": (
                                            "insufficient_source_evidence"
                                            if reason == "feature_spec_reextract"
                                            else (
                                                "schema_reextraction_"
                                                "attempts_exhausted"
                                            )
                                        ),
                                        "source_evidence_status": (
                                            "insufficient_source_evidence"
                                        ),
                                        "schema_reextraction": {
                                            "target_schema_version": target,
                                            "attempt_count": attempts,
                                            "max_attempts": max_attempts,
                                            "reason": reason,
                                        },
                                        "challenger_eligibility": {
                                            "eligible": False,
                                            "paper_promotion_allowed": False,
                                            "reason": (
                                                "insufficient_source_evidence"
                                            ),
                                        },
                                        "paper_promotion_allowed": False,
                                    }
                                ),
                                source_id,
                            ),
                        )
                        terminalized = int(cur.rowcount or 0)
                        return {
                            "queued": False,
                            "reason": "attempts_exhausted",
                            "attempt_number": attempts,
                            "terminalized_candidate_count": terminalized,
                            "source_id": source_id,
                        }

                    attempt_number = attempts + 1

                    if lifecycle_reopened:
                        await cur.execute(
                            """
                            update public.strategy_candidates
                               set status = 'needs_feature',
                                   validation_summary = %s,
                                   updated_at = now()
                             where id = %s
                               and status = 'rejected'
                            """,
                            (
                                Jsonb(
                                    {
                                        **previous_validation_summary,
                                        "final_status": "needs_feature",
                                        "rejection_reason": None,
                                        "stage": (
                                            "capability_remediation_reopened"
                                        ),
                                        "capability_remediation": {
                                            "policy_version": (
                                                "capability-remediation-v1"
                                            ),
                                            "request_fingerprint": (
                                                approval_fingerprint
                                            ),
                                            "reviewed_by": (
                                                approval.get("reviewed_by")
                                                if approval
                                                else None
                                            ),
                                            "previous_status": "rejected",
                                            "previous_rejection_reason": (
                                                previous_validation_summary.get(
                                                    "rejection_reason"
                                                )
                                            ),
                                            "execution_authority": False,
                                            "paper": False,
                                            "live": False,
                                        },
                                        "paper_promotion_allowed": False,
                                    }
                                ),
                                candidate_id,
                            ),
                        )
                        if not cur.rowcount:
                            raise ResearchRepositoryError(
                                "Capability remediation lost rejected "
                                "candidate lifecycle state"
                            )

                    await cur.execute(
                        """
                        insert into public.research_source_reextractions (
                          research_source_id,
                          trigger_candidate_id,
                          original_extraction_schema_version,
                          target_extraction_schema_version,
                          reason,
                          attempt_number,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s, %s, %s)
                        returning id
                        """,
                        (
                            source_id,
                            candidate_id,
                            original_schema,
                            target,
                            reason,
                            attempt_number,
                            Jsonb(
                                {
                                    "automatic": True,
                                    "execution_authority": False,
                                    "paper_promotion_allowed": False,
                                    "allow_same_schema": allow_same_schema,
                                    "capability_approval_request_fingerprint": (
                                        approval_fingerprint or None
                                    ),
                                    "operator_approved_remediation": bool(
                                        approval_fingerprint
                                    ),
                                    "reviewed_by": (
                                        approval.get("reviewed_by")
                                        if approval
                                        else None
                                    ),
                                    "lifecycle_reopened": lifecycle_reopened,
                                }
                            ),
                        ),
                    )
                    reextraction_id = int(
                        (await cur.fetchone())["id"]
                    )

                    await cur.execute(
                        """
                        update public.strategy_candidates
                           set status = 'draft',
                               validation_summary = %s,
                               updated_at = now()
                         where research_source_id = %s
                           and origin_type = 'research_source'
                           and status = 'needs_feature'
                           -- Parked short/ambiguous candidates stay parked.
                           and not (coalesce(validation_summary #>> '{feature_gap,feature}', '') = 'short_side_execution')
                        """,
                        (
                            Jsonb(
                                {
                                    "validation_version": (
                                        "research-validation-v1"
                                    ),
                                    "stage": (
                                        "schema_reextraction"
                                    ),
                                    "schema_reextraction": {
                                        "reextraction_id": reextraction_id,
                                        "original_schema_version": (
                                            original_schema
                                        ),
                                        "target_schema_version": target,
                                        "attempt_number": attempt_number,
                                        "max_attempts": max_attempts,
                                        "reason": reason,
                                    },
                                    "capability_remediation": (
                                        {
                                            "policy_version": (
                                                "capability-remediation-v1"
                                            ),
                                            "request_fingerprint": (
                                                approval_fingerprint
                                            ),
                                            "reviewed_by": (
                                                approval.get("reviewed_by")
                                                if approval
                                                else None
                                            ),
                                            "lifecycle_reopened": (
                                                lifecycle_reopened
                                            ),
                                            "previous_status": (
                                                "rejected"
                                                if lifecycle_reopened
                                                else "needs_feature"
                                            ),
                                            "previous_rejection_reason": (
                                                previous_validation_summary.get(
                                                    "rejection_reason"
                                                )
                                            ),
                                            "execution_authority": False,
                                            "paper": False,
                                            "live": False,
                                        }
                                        if approval_fingerprint
                                        else None
                                    ),
                                    "paper_promotion_allowed": False,
                                }
                            ),
                            source_id,
                        ),
                    )
                    if not cur.rowcount:
                        raise ResearchRepositoryError(
                            "Schema re-extraction lost candidate state"
                        )

                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = 'extract_rules',
                               progress_pct = 70,
                               progress_detail = %s,
                               attempt_count = 0,
                               available_at = now(),
                               claimed_at = null,
                               lease_until = null,
                               worker_id = null,
                               error = null,
                               completed_at = null,
                               updated_at = now()
                         where source_id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    "phase": "schema_reextraction",
                                    "candidate_id": str(candidate_id),
                                    "reextraction_id": reextraction_id,
                                    "attempt_number": attempt_number,
                                    "target_schema_version": target,
                                    "reason": reason,
                                    "automatic_reextract": True,
                                    "force_provider_extraction": allow_same_schema,
                                }
                            ),
                            source_id,
                        ),
                    )
                    if not cur.rowcount:
                        raise ResearchRepositoryError(
                            "Schema re-extraction job is missing"
                        )

                    await cur.execute(
                        """
                        update public.research_sources
                           set status = 'ready_for_analysis',
                               updated_at = now()
                         where id = %s
                        """,
                        (source_id,),
                    )
                    return {
                        "queued": True,
                        "reason": reason,
                        "reextraction_id": reextraction_id,
                        "source_id": source_id,
                        "attempt_number": attempt_number,
                        "original_schema_version": original_schema,
                        "target_schema_version": target,
                        "force_provider_extraction": allow_same_schema,
                        "capability_approval_request_fingerprint": (
                            approval_fingerprint or None
                        ),
                        "lifecycle_reopened": lifecycle_reopened,
                    }
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Schema re-extraction queue failed: {exc}"
            ) from exc

    async def complete_schema_reextraction(
        self,
        *,
        source_id: UUID,
        target_schema_version: str,
    ) -> int:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_source_reextractions
                           set status = 'completed',
                               completed_at = now()
                         where id = (
                           select id
                           from public.research_source_reextractions
                           where research_source_id = %s
                             and target_extraction_schema_version = %s
                             and status = 'queued'
                           order by attempt_number desc, id desc
                           limit 1
                         )
                        """,
                        (source_id, target_schema_version),
                    )
                    return int(cur.rowcount or 0)
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Schema re-extraction completion failed: {exc}"
            ) from exc

    async def fail_schema_reextraction(
        self,
        *,
        source_id: UUID,
        target_schema_version: str,
        error: str,
    ) -> int:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_source_reextractions
                           set status = 'failed',
                               error = %s,
                               completed_at = now()
                         where id = (
                           select id
                           from public.research_source_reextractions
                           where research_source_id = %s
                             and target_extraction_schema_version = %s
                             and status = 'queued'
                           order by attempt_number desc, id desc
                           limit 1
                         )
                        """,
                        (
                            error[:4000],
                            source_id,
                            target_schema_version,
                        ),
                    )
                    return int(cur.rowcount or 0)
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Schema re-extraction failure save failed: {exc}"
            ) from exc

    async def mark_candidate_insufficient_source_evidence(
        self,
        *,
        candidate_id: UUID,
        builder_summary: dict[str, Any],
        extraction_schema_version: str,
    ) -> bool:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.strategy_candidates
                           set status = 'rejected',
                               validation_summary = %s,
                               updated_at = now()
                         where id = %s
                           and status = 'needs_feature'
                        """,
                        (
                            Jsonb(
                                {
                                    "validation_version": (
                                        "research-validation-v1"
                                    ),
                                    "final_status": "rejected",
                                    "rejection_reason": (
                                        "insufficient_source_evidence"
                                    ),
                                    "source_evidence_status": (
                                        "insufficient_source_evidence"
                                    ),
                                    "extraction_schema_version": (
                                        extraction_schema_version
                                    ),
                                    "feature_builder": builder_summary,
                                    "challenger_eligibility": {
                                        "eligible": False,
                                        "paper_promotion_allowed": False,
                                        "reason": (
                                            "insufficient_source_evidence"
                                        ),
                                    },
                                    "paper_promotion_allowed": False,
                                }
                            ),
                            candidate_id,
                        ),
                    )
                    return bool(cur.rowcount)
        except Exception as exc:
            raise ResearchRepositoryError(
                "Insufficient source evidence save failed: "
                f"{exc}"
            ) from exc

    async def requeue_feature_resolved_candidate(
        self,
        *,
        candidate_id: UUID,
        source_id: UUID,
        genome: dict[str, Any],
        evidence: dict[str, Any],
        builder_summary: dict[str, Any],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.strategy_candidates
                           set genome = %s,
                               evidence = %s,
                               status = 'queued_backtest',
                               validation_summary = %s,
                               updated_at = now()
                         where id = %s
                           and status = 'needs_feature'
                        """,
                        (
                            Jsonb(genome),
                            Jsonb(evidence),
                            Jsonb(
                                {
                                    "validation_version": (
                                        "research-validation-v1"
                                    ),
                                    "stage": (
                                        "feature_builder_resolved"
                                    ),
                                    "feature_builder": (
                                        builder_summary
                                    ),
                                    "paper_promotion_allowed": False,
                                }
                            ),
                            candidate_id,
                        ),
                    )
                    if not cur.rowcount:
                        return

                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = 'backtest_candidates',
                               progress_pct = 80,
                               progress_detail = %s,
                               attempt_count = 0,
                               available_at = now(),
                               claimed_at = null,
                               lease_until = null,
                               worker_id = null,
                               error = null,
                               completed_at = null,
                               updated_at = now()
                         where source_id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    "phase": (
                                        "feature_builder_resolved"
                                    ),
                                    "candidate_id": str(
                                        candidate_id
                                    ),
                                    "automatic_revalidation": True,
                                }
                            ),
                            source_id,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_sources
                           set status = 'ready_for_analysis',
                               updated_at = now()
                         where id = %s
                        """,
                        (source_id,),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research feature builder requeue failed: {exc}"
            ) from exc

    async def prune_validation_checkpoints(
        self,
        *,
        candidate_id: UUID,
        validation_fingerprint: str,
        symbols: list[str] | None = None,
    ) -> int:
        """Delete the candidate's checkpoints from other fingerprints.

        With ``symbols`` only rows of those symbols are deleted, so a
        validation of one symbol never removes another symbol's completed
        windows (they stay reusable and reportable).
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    if symbols is None:
                        await cur.execute(
                            """
                            delete from public.research_validation_checkpoints
                            where candidate_id = %s
                              and validation_fingerprint <> %s
                            """,
                            (
                                candidate_id,
                                validation_fingerprint,
                            ),
                        )
                    else:
                        await cur.execute(
                            """
                            delete from public.research_validation_checkpoints
                            where candidate_id = %s
                              and validation_fingerprint <> %s
                              and symbol = any(%s)
                            """,
                            (
                                candidate_id,
                                validation_fingerprint,
                                list(symbols),
                            ),
                        )
                    return int(cur.rowcount or 0)
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research validation checkpoint prune failed: {exc}"
            ) from exc

    async def get_validation_checkpoints(
        self,
        *,
        candidate_id: UUID,
        validation_fingerprint: str,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            symbol,
                            checkpoint_kind,
                            window_index,
                            payload,
                            created_at,
                            updated_at
                        from public.research_validation_checkpoints
                        where candidate_id = %s
                          and validation_fingerprint = %s
                        order by
                            symbol,
                            checkpoint_kind,
                            window_index
                        """,
                        (
                            candidate_id,
                            validation_fingerprint,
                        ),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research validation checkpoint read failed: {exc}"
            ) from exc

    async def get_strategy_candidate(
        self,
        *,
        candidate_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.strategy_candidates
                        where id = %s
                        """,
                        (candidate_id,),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research candidate read failed: {exc}"
            ) from exc

    async def save_candidate_failure_diagnosis(
        self,
        *,
        candidate_id: UUID,
        validation_fingerprint: str,
        summary: dict[str, Any],
        recommendations: list[dict[str, Any]],
    ) -> UUID:
        diagnosis_version = str(
            summary.get("diagnosis_version") or ""
        )
        if not diagnosis_version:
            raise ValueError(
                "Candidate diagnosis requires diagnosis_version"
            )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_candidate_diagnoses (
                            candidate_id,
                            diagnosis_version,
                            validation_fingerprint,
                            status,
                            summary
                        )
                        values (%s, %s, %s, 'completed', %s)
                        on conflict (
                            candidate_id,
                            diagnosis_version,
                            validation_fingerprint
                        )
                        do update
                           set status = 'completed',
                               summary = excluded.summary,
                               updated_at = now()
                        returning id
                        """,
                        (
                            candidate_id,
                            diagnosis_version,
                            validation_fingerprint,
                            Jsonb(summary),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise ResearchRepositoryError(
                            "Candidate diagnosis upsert returned no row"
                        )
                    diagnosis_id = UUID(str(row["id"]))

                    await cur.execute(
                        """
                        delete from
                          public.research_counterfactual_recommendations
                        where diagnosis_id = %s
                        """,
                        (diagnosis_id,),
                    )

                    if recommendations:
                        await cur.executemany(
                            """
                            insert into
                              public.research_counterfactual_recommendations (
                                diagnosis_id,
                                candidate_id,
                                recommendation_key,
                                priority,
                                priority_score,
                                hypothesis,
                                baseline_rule,
                                proposed_test,
                                association_evidence_strength,
                                causal_evidence_strength,
                                evidence,
                                estimated_test_cost,
                                test_design,
                                status,
                                execution_authority
                              )
                            values (
                                %(diagnosis_id)s,
                                %(candidate_id)s,
                                %(recommendation_key)s,
                                %(priority)s,
                                %(priority_score)s,
                                %(hypothesis)s,
                                %(baseline_rule)s,
                                %(proposed_test)s,
                                %(association_evidence_strength)s,
                                %(causal_evidence_strength)s,
                                %(evidence)s,
                                %(estimated_test_cost)s,
                                %(test_design)s,
                                %(status)s,
                                false
                            )
                            """,
                            [
                                {
                                    "diagnosis_id": diagnosis_id,
                                    "candidate_id": candidate_id,
                                    "recommendation_key": item[
                                        "recommendation_key"
                                    ],
                                    "priority": int(
                                        item["priority"]
                                    ),
                                    "priority_score": item[
                                        "priority_score"
                                    ],
                                    "hypothesis": item[
                                        "hypothesis"
                                    ],
                                    "baseline_rule": Jsonb(
                                        item["baseline_rule"]
                                    ),
                                    "proposed_test": Jsonb(
                                        item["proposed_test"]
                                    ),
                                    "association_evidence_strength": (
                                        item[
                                            "association_evidence_strength"
                                        ]
                                    ),
                                    "causal_evidence_strength": (
                                        item[
                                            "causal_evidence_strength"
                                        ]
                                    ),
                                    "evidence": Jsonb(
                                        {
                                            key: value
                                            for key, value in item.items()
                                            if key
                                            not in {
                                                "recommendation_key",
                                                "priority",
                                                "priority_score",
                                                "hypothesis",
                                                "baseline_rule",
                                                "proposed_test",
                                                "association_evidence_strength",
                                                "causal_evidence_strength",
                                                "estimated_test_cost",
                                                "test_design",
                                                "status",
                                                "execution_authority",
                                            }
                                        }
                                    ),
                                    "estimated_test_cost": item[
                                        "estimated_test_cost"
                                    ],
                                    "test_design": item[
                                        "test_design"
                                    ],
                                    "status": item["status"],
                                }
                                for item in recommendations
                            ],
                        )

                    return diagnosis_id
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research candidate diagnosis save failed: {exc}"
            ) from exc

    async def get_candidate_failure_diagnosis(
        self,
        *,
        candidate_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.research_candidate_diagnoses
                        where candidate_id = %s
                        order by updated_at desc, id
                        limit 1
                        """,
                        (candidate_id,),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None
                    diagnosis = dict(row)
                    await cur.execute(
                        """
                        select *
                        from
                          public.research_counterfactual_recommendations
                        where diagnosis_id = %s
                        order by priority, recommendation_key
                        """,
                        (diagnosis["id"],),
                    )
                    diagnosis["recommendations"] = [
                        dict(item)
                        for item in await cur.fetchall()
                    ]
                    return diagnosis
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research candidate diagnosis read failed: {exc}"
            ) from exc

    async def save_entry_context_backfill(
        self,
        *,
        result: dict[str, Any],
    ) -> UUID:
        run = result.get("run") or {}
        summary = result.get("summary") or {}
        contexts = result.get("trade_contexts") or []
        coverage = result.get(
            "failure_family_coverage"
        ) or []
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_entry_backfill_runs (
                            candidate_id,
                            validation_fingerprint,
                            backfill_version,
                            analyzer_version,
                            feature_engine_version,
                            market_structure_version,
                            source,
                            request_fingerprint,
                            input_fingerprint,
                            status,
                            minimum_family_coverage,
                            coverage_policy_version,
                            summary
                        )
                        values (
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, 'completed',
                            %s, %s, %s
                        )
                        on conflict (
                            candidate_id,
                            validation_fingerprint,
                            backfill_version,
                            input_fingerprint
                        )
                        do update
                           set analyzer_version = excluded.analyzer_version,
                               feature_engine_version =
                                 excluded.feature_engine_version,
                               market_structure_version =
                                 excluded.market_structure_version,
                               source = excluded.source,
                               request_fingerprint =
                                 excluded.request_fingerprint,
                               status = 'completed',
                               minimum_family_coverage =
                                 excluded.minimum_family_coverage,
                               coverage_policy_version =
                                 excluded.coverage_policy_version,
                               summary = excluded.summary,
                               updated_at = now()
                        returning id
                        """,
                        (
                            run["candidate_id"],
                            run["validation_fingerprint"],
                            run["backfill_version"],
                            run["analyzer_version"],
                            run["feature_engine_version"],
                            run["market_structure_version"],
                            run["source"],
                            run["request_fingerprint"],
                            run["input_fingerprint"],
                            run["minimum_family_coverage"],
                            run["coverage_policy_version"],
                            Jsonb(summary),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise ResearchRepositoryError(
                            "Entry backfill upsert returned no row"
                        )
                    run_id = UUID(str(row["id"]))

                    await cur.execute(
                        """
                        delete from public.research_entry_trade_contexts
                        where backfill_run_id = %s
                        """,
                        (run_id,),
                    )
                    await cur.execute(
                        """
                        delete from
                          public.research_entry_failure_family_coverage
                        where backfill_run_id = %s
                        """,
                        (run_id,),
                    )

                    feature_rows: list[dict[str, Any]] = []
                    for context in contexts:
                        await cur.execute(
                            """
                            insert into
                              public.research_entry_trade_contexts (
                                backfill_run_id,
                                trade_key,
                                symbol,
                                window_index,
                                entry_at,
                                source_start_at,
                                source_cutoff_at,
                                context_fingerprint,
                                point_in_time_verified,
                                lookahead_check_passed,
                                reconstruction_status,
                                context
                              )
                            values (
                                %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s
                            )
                            returning id
                            """,
                            (
                                run_id,
                                context["trade_key"],
                                context["symbol"],
                                context["window_index"],
                                context["entry_at"],
                                context["source_start_at"],
                                context["source_cutoff_at"],
                                context["context_fingerprint"],
                                context["point_in_time_verified"],
                                context["lookahead_check_passed"],
                                context["reconstruction_status"],
                                Jsonb(context["context"]),
                            ),
                        )
                        context_row = await cur.fetchone()
                        if context_row is None:
                            raise ResearchRepositoryError(
                                "Entry trade context insert returned no row"
                            )
                        context_id = UUID(
                            str(context_row["id"])
                        )
                        for feature in context.get(
                            "features"
                        ) or []:
                            feature_rows.append(
                                {
                                    **feature,
                                    "trade_context_id": (
                                        context_id
                                    ),
                                    "value": Jsonb(
                                        feature.get("value")
                                    ),
                                }
                            )

                    if feature_rows:
                        await cur.executemany(
                            """
                            insert into
                              public.research_entry_feature_reconstructions (
                                trade_context_id,
                                feature_name,
                                value,
                                source,
                                algorithm_version,
                                point_in_time_verified,
                                lookahead_check_passed,
                                reconstruction_status,
                                unavailable_reason
                              )
                            values (
                                %(trade_context_id)s,
                                %(feature_name)s,
                                %(value)s,
                                %(source)s,
                                %(algorithm_version)s,
                                %(point_in_time_verified)s,
                                %(lookahead_check_passed)s,
                                %(reconstruction_status)s,
                                %(unavailable_reason)s
                            )
                            """,
                            feature_rows,
                        )

                    if coverage:
                        await cur.executemany(
                            """
                            insert into
                              public.research_entry_failure_family_coverage (
                                backfill_run_id,
                                failure_family,
                                eligible_trades,
                                covered_trades,
                                tagged_trades,
                                coverage_rate,
                                coverage_gate_passed,
                                hypothesis_eligible,
                                policy_version
                              )
                            values (
                                %(backfill_run_id)s,
                                %(failure_family)s,
                                %(eligible_trades)s,
                                %(covered_trades)s,
                                %(tagged_trades)s,
                                %(coverage_rate)s,
                                %(coverage_gate_passed)s,
                                %(hypothesis_eligible)s,
                                %(policy_version)s
                            )
                            """,
                            [
                                {
                                    **item,
                                    "backfill_run_id": run_id,
                                }
                                for item in coverage
                            ],
                        )
                    return run_id
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research entry context backfill save failed: {exc}"
            ) from exc

    async def get_entry_context_backfill(
        self,
        *,
        candidate_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.research_entry_backfill_runs
                        where candidate_id = %s
                        order by updated_at desc, id
                        limit 1
                        """,
                        (candidate_id,),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None
                    run = dict(row)
                    await cur.execute(
                        """
                        select *
                        from
                          public.research_entry_failure_family_coverage
                        where backfill_run_id = %s
                        order by failure_family
                        """,
                        (run["id"],),
                    )
                    run["failure_family_coverage"] = [
                        dict(item)
                        for item in await cur.fetchall()
                    ]
                    await cur.execute(
                        """
                        select
                          id,
                          trade_key,
                          symbol,
                          window_index,
                          entry_at,
                          reconstruction_status,
                          context
                        from public.research_entry_trade_contexts
                        where backfill_run_id = %s
                        order by symbol, window_index, entry_at, trade_key
                        """,
                        (run["id"],),
                    )
                    run["trade_contexts"] = [
                        dict(item)
                        for item in await cur.fetchall()
                    ]
                    return run
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research entry context backfill read failed: {exc}"
            ) from exc

    async def save_entry_failure_hypothesis_ranking(
        self,
        *,
        result: dict[str, Any],
    ) -> UUID:
        run = result.get("run") or {}
        summary = result.get("summary") or {}
        rankings = result.get("rankings") or []
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_entry_hypothesis_rankings (
                            candidate_id,
                            backfill_run_id,
                            source_input_fingerprint,
                            ranking_version,
                            policy_version,
                            result_fingerprint,
                            status,
                            selected_failure_family,
                            summary
                        )
                        values (
                            %s, %s, %s, %s, %s, %s,
                            'completed', %s, %s
                        )
                        on conflict (
                            backfill_run_id,
                            ranking_version,
                            source_input_fingerprint
                        )
                        do update
                           set policy_version = excluded.policy_version,
                               result_fingerprint =
                                 excluded.result_fingerprint,
                               status = 'completed',
                               selected_failure_family =
                                 excluded.selected_failure_family,
                               summary = excluded.summary,
                               updated_at = now()
                        returning id
                        """,
                        (
                            run["candidate_id"],
                            run["backfill_run_id"],
                            run["source_input_fingerprint"],
                            run["ranking_version"],
                            run["policy_version"],
                            run["result_fingerprint"],
                            run.get("selected_failure_family"),
                            Jsonb(summary),
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise ResearchRepositoryError(
                            "Entry hypothesis ranking upsert returned no row"
                        )
                    ranking_run_id = UUID(str(row["id"]))

                    await cur.execute(
                        """
                        delete from
                          public.research_entry_hypothesis_ranking_items
                        where ranking_run_id = %s
                        """,
                        (ranking_run_id,),
                    )
                    if rankings:
                        await cur.executemany(
                            """
                            insert into
                              public.research_entry_hypothesis_ranking_items (
                                ranking_run_id,
                                failure_family,
                                rank,
                                hypothesis_eligible,
                                coverage_gate_passed,
                                eligible_trades,
                                covered_trades,
                                tagged_trades,
                                primary_trades,
                                coverage_rate,
                                tag_rate,
                                primary_rate,
                                symbol_replication_rate,
                                window_replication_rate,
                                cross_symbol_replicated,
                                hypothesis,
                                proposed_test,
                                replication
                              )
                            values (
                                %(ranking_run_id)s,
                                %(failure_family)s,
                                %(rank)s,
                                %(hypothesis_eligible)s,
                                %(coverage_gate_passed)s,
                                %(eligible_trades)s,
                                %(covered_trades)s,
                                %(tagged_trades)s,
                                %(primary_trades)s,
                                %(coverage_rate)s,
                                %(tag_rate)s,
                                %(primary_rate)s,
                                %(symbol_replication_rate)s,
                                %(window_replication_rate)s,
                                %(cross_symbol_replicated)s,
                                %(hypothesis)s,
                                %(proposed_test)s,
                                %(replication)s
                            )
                            """,
                            [
                                {
                                    **item,
                                    "ranking_run_id": ranking_run_id,
                                    "proposed_test": Jsonb(
                                        item.get("proposed_test") or {}
                                    ),
                                    "replication": Jsonb(
                                        item.get("replication") or {}
                                    ),
                                }
                                for item in rankings
                            ],
                        )
                    return ranking_run_id
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Entry hypothesis ranking save failed: {exc}"
            ) from exc

    async def get_entry_failure_hypothesis_ranking(
        self,
        *,
        candidate_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.research_entry_hypothesis_rankings
                        where candidate_id = %s
                        order by updated_at desc, id
                        limit 1
                        """,
                        (candidate_id,),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None
                    run = dict(row)
                    await cur.execute(
                        """
                        select *
                        from
                          public.research_entry_hypothesis_ranking_items
                        where ranking_run_id = %s
                        order by rank nulls last, failure_family
                        """,
                        (run["id"],),
                    )
                    run["rankings"] = [
                        dict(item)
                        for item in await cur.fetchall()
                    ]
                    return run
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Entry hypothesis ranking read failed: {exc}"
            ) from exc

    async def save_validation_checkpoint(
        self,
        *,
        candidate_id: UUID,
        validation_fingerprint: str,
        symbol: str,
        checkpoint_kind: str,
        window_index: int,
        payload: dict[str, Any],
    ) -> None:
        if checkpoint_kind not in {
            "preflight",
            "walk_forward",
        }:
            raise ValueError(
                "Unsupported validation checkpoint kind"
            )
        if window_index < 0:
            raise ValueError(
                "Validation checkpoint window index must be non-negative"
            )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_validation_checkpoints (
                            candidate_id,
                            validation_fingerprint,
                            symbol,
                            checkpoint_kind,
                            window_index,
                            payload
                        )
                        values (%s, %s, %s, %s, %s, %s)
                        on conflict (
                            candidate_id,
                            validation_fingerprint,
                            symbol,
                            checkpoint_kind,
                            window_index
                        )
                        do update
                           set payload = excluded.payload,
                               updated_at = now()
                        """,
                        (
                            candidate_id,
                            validation_fingerprint,
                            symbol,
                            checkpoint_kind,
                            window_index,
                            Jsonb(_json_safe(payload)),
                        ),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research validation checkpoint save failed: {exc}"
            ) from exc

    async def update_validation_job_progress(
        self,
        *,
        job_id: UUID,
        status: str,
        progress_pct: int,
        progress_detail: dict[str, Any] | None = None,
    ) -> None:
        if status not in {"backtesting", "validating"}:
            raise ValueError(
                "Validation job status must be backtesting or validating"
            )
        detail = (
            progress_detail
            if isinstance(progress_detail, dict)
            else {}
        )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = %s,
                               progress_pct = %s,
                               progress_detail = %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            status,
                            max(0, min(100, progress_pct)),
                            Jsonb(detail),
                            job_id,
                        ),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research validation progress save failed: {exc}"
            ) from exc

    async def complete_candidate_validation(
        self,
        *,
        job_id: UUID,
        source_id: UUID,
        summary: dict[str, Any],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_sources
                           set status = 'completed',
                               metadata = metadata || %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    "candidate_validation": summary
                                }
                            ),
                            source_id,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'completed',
                               stage = 'candidate_validation',
                               progress_pct = 100,
                               progress_detail = %s,
                               attempt_count = 0,
                               lease_until = null,
                               worker_id = null,
                               error = null,
                               completed_at = now(),
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    "phase": "complete",
                                    "candidate_count": summary.get(
                                        "candidate_count", 0
                                    ),
                                    "validated": summary.get(
                                        "validated", 0
                                    ),
                                    "needs_feature": summary.get(
                                        "needs_feature", 0
                                    ),
                                    "rejected": summary.get(
                                        "rejected", 0
                                    ),
                                }
                            ),
                            job_id,
                        ),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research candidate validation completion failed: {exc}"
            ) from exc

    async def claim_rule_review_job(
        self,
        *,
        worker_id: str,
        lease_minutes: int,
        max_attempts: int = 3,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            s.*,
                            j.id as review_job_id
                        from public.research_sources s
                        join public.research_jobs j
                          on j.source_id = s.id
                        where s.metadata ? 'rule_extraction_deepseek'
                          and coalesce(
                                s.metadata
                                  -> 'rule_review_state'
                                  ->> 'status',
                                'pending'
                              ) in ('pending', 'retry', 'running')
                          and coalesce(
                                (
                                  s.metadata
                                    -> 'rule_review_state'
                                    ->> 'attempt_count'
                                )::integer,
                                0
                              ) < %s
                          and (
                                coalesce(
                                  s.metadata
                                    -> 'rule_review_state'
                                    ->> 'status',
                                  'pending'
                                ) <> 'running'
                                or coalesce(
                                  (
                                    s.metadata
                                      -> 'rule_review_state'
                                      ->> 'lease_until'
                                  )::timestamptz,
                                  'epoch'::timestamptz
                                ) < now()
                              )
                          and coalesce(
                                (
                                  s.metadata
                                    -> 'rule_review_state'
                                    ->> 'available_at'
                                )::timestamptz,
                                now()
                              ) <= now()
                        order by s.created_at
                        for update of s skip locked
                        limit 1
                        """,
                        (max_attempts,),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None

                    source = dict(row)
                    job_id = source.pop("review_job_id")
                    metadata = (
                        source.get("metadata")
                        if isinstance(
                            source.get("metadata"),
                            dict,
                        )
                        else {}
                    )
                    state = (
                        metadata.get("rule_review_state")
                        if isinstance(
                            metadata.get(
                                "rule_review_state"
                            ),
                            dict,
                        )
                        else {}
                    )
                    attempt_count = (
                        int(
                            state.get(
                                "attempt_count",
                                0,
                            )
                        )
                        + 1
                    )
                    now = datetime.now(timezone.utc)
                    lease_until = now + timedelta(
                        minutes=lease_minutes
                    )
                    review_state = {
                        "status": "running",
                        "attempt_count": attempt_count,
                        "claimed_at": now.isoformat(),
                        "lease_until": (
                            lease_until.isoformat()
                        ),
                        "worker_id": worker_id,
                        "error": None,
                    }
                    await cur.execute(
                        """
                        update public.research_sources
                           set metadata = metadata || %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    "rule_review_state": (
                                        review_state
                                    )
                                }
                            ),
                            source["id"],
                        ),
                    )
                    source["metadata"] = {
                        **metadata,
                        "rule_review_state": review_state,
                    }
                    return {
                        "job_id": job_id,
                        "source": source,
                        "attempt_count": attempt_count,
                    }
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research rule review claim failed: {exc}"
            ) from exc

    async def save_candidate_reviews(
        self,
        *,
        candidates: list[dict[str, Any]],
    ) -> None:
        if not candidates:
            return
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.executemany(
                        """
                        update public.strategy_candidates
                           set evidence = jsonb_set(
                                 evidence,
                                 '{review}',
                                 %(review)s,
                                 true
                               ),
                               updated_at = now()
                         where id = %(id)s
                        """,
                        [
                            {
                                "id": candidate["id"],
                                "review": Jsonb(
                                    (
                                        candidate.get(
                                            "evidence"
                                        )
                                        or {}
                                    ).get(
                                        "review"
                                    )
                                    or {}
                                ),
                            }
                            for candidate in candidates
                        ],
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research candidate review save failed: {exc}"
            ) from exc

    async def complete_rule_review(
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
                           set metadata = metadata || %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    "rule_review_state": {
                                        "status": "completed",
                                        "completed_at": (
                                            datetime.now(
                                                timezone.utc
                                            ).isoformat()
                                        ),
                                        "error": None,
                                    }
                                }
                            ),
                            source_id,
                        ),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research rule review completion failed: {exc}"
            ) from exc

    async def fail_rule_review(
        self,
        *,
        source_id: UUID,
        error: str,
        retry_delay_seconds: int,
        max_attempts: int = 3,
    ) -> str:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select metadata
                        from public.research_sources
                        where id = %s
                        for update
                        """,
                        (source_id,),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise ResearchRepositoryError(
                            "Research source is missing"
                        )
                    metadata = (
                        row.get("metadata")
                        if isinstance(
                            row.get("metadata"),
                            dict,
                        )
                        else {}
                    )
                    state = (
                        metadata.get("rule_review_state")
                        if isinstance(
                            metadata.get(
                                "rule_review_state"
                            ),
                            dict,
                        )
                        else {}
                    )
                    attempt_count = int(
                        state.get(
                            "attempt_count",
                            0,
                        )
                    )
                    exhausted = (
                        attempt_count >= max_attempts
                    )
                    status = (
                        "failed"
                        if exhausted
                        else "retry"
                    )
                    available_at = (
                        datetime.now(timezone.utc)
                        + timedelta(
                            seconds=retry_delay_seconds
                        )
                    )
                    await cur.execute(
                        """
                        update public.research_sources
                           set metadata = metadata || %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    "rule_review_state": {
                                        "status": status,
                                        "attempt_count": (
                                            attempt_count
                                        ),
                                        "available_at": (
                                            available_at.isoformat()
                                        ),
                                        "lease_until": None,
                                        "worker_id": None,
                                        "error": error[:2000],
                                    }
                                }
                            ),
                            source_id,
                        ),
                    )
                    return status
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research rule review failure save failed: {exc}"
            ) from exc

    async def fail_or_retry_job(
        self,
        *,
        job_id: UUID,
        source_id: UUID,
        error: str,
        retry_delay_seconds: int,
        retry_status: str = "queued",
    ) -> str:
        if retry_status not in {
            "queued",
            "ready_for_analysis",
        }:
            raise ValueError(
                "Unsupported research retry status"
            )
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
                        status = retry_status
                        await cur.execute(
                            """
                            update public.research_jobs
                               set status = %s,
                                   error = %s,
                                   available_at = now()
                                     + (%s * interval '1 second'),
                                   lease_until = null,
                                   worker_id = null,
                                   updated_at = now()
                             where id = %s
                            """,
                            (
                                retry_status,
                                error[:2000],
                                retry_delay_seconds,
                                job_id,
                            ),
                        )
                        await cur.execute(
                            """
                            update public.research_sources
                               set status = %s,
                                   updated_at = now()
                             where id = %s
                            """,
                            (
                                (
                                    "queued"
                                    if retry_status == "queued"
                                    else "ready_for_analysis"
                                ),
                                source_id,
                            ),
                        )
            return status
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research retry update failed: {exc}"
            ) from exc

    async def get_vision_recovery_state(
        self,
        *,
        job_id: UUID,
    ) -> dict[str, Any] | None:
        """Read-only snapshot used to decide a single-job vision recovery."""

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.research_jobs
                        where id = %s
                        """,
                        (job_id,),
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
                    await cur.execute(
                        """
                        select count(*) as segment_count
                        from public.research_segments
                        where job_id = %s
                        """,
                        (job_id,),
                    )
                    segment_row = await cur.fetchone()
            frames = await self.get_vision_frames(job_id=job_id)
            return {
                "job": dict(job),
                "source": (
                    dict(source)
                    if source is not None
                    else None
                ),
                "segment_count": int(
                    segment_row["segment_count"]
                    if segment_row
                    else 0
                ),
                "frames": frames,
            }
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research vision recovery read failed: {exc}"
            ) from exc

    async def requeue_failed_vision_job(
        self,
        *,
        job_id: UUID,
        recovery: dict[str, Any],
    ) -> dict[str, Any]:
        """Requeue exactly one FAILED analyze_visuals job.

        Only the job lease/attempt/status and the source status change.
        Media, transcript segments, extracted frames and every terminal
        vision result (analyzed or provider_content_filtered) are kept, so the
        worker resumes at analyze_visuals with only the pending frames. The
        guarded update re-checks the state under a row lock and refuses a job
        that is not FAILED at analyze_visuals or whose media was cleaned up.
        """

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select j.id, j.status, j.stage, j.error,
                               j.attempt_count, j.max_attempts,
                               s.id as source_id,
                               s.status as source_status,
                               s.source_deleted_at
                        from public.research_jobs j
                        join public.research_sources s
                          on s.id = j.source_id
                        where j.id = %s
                        for update of j, s
                        """,
                        (job_id,),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise ResearchRepositoryError(
                            "Research job is missing"
                        )
                    if row["status"] != "failed":
                        raise ResearchRepositoryError(
                            "Research job is not failed: "
                            f"status={row['status']}"
                        )
                    if row["stage"] != "analyze_visuals":
                        raise ResearchRepositoryError(
                            "Research job did not fail at analyze_visuals: "
                            f"stage={row['stage']}"
                        )
                    if row["source_status"] != "failed":
                        raise ResearchRepositoryError(
                            "Research source is not failed: "
                            f"status={row['source_status']}"
                        )
                    if row["source_deleted_at"] is not None:
                        raise ResearchRepositoryError(
                            "Research source media was already cleaned up"
                        )

                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               progress_pct = 55,
                               attempt_count = 0,
                               lease_until = null,
                               worker_id = null,
                               available_at = now(),
                               updated_at = now(),
                               error = null
                         where id = %s
                           and status = 'failed'
                           and stage = 'analyze_visuals'
                        returning *
                        """,
                        (job_id,),
                    )
                    job = await cur.fetchone()
                    if job is None:
                        raise ResearchRepositoryError(
                            "Research job changed during recovery"
                        )
                    await cur.execute(
                        """
                        update public.research_sources
                           set status = 'ready_for_analysis',
                               metadata = metadata || jsonb_build_object(
                                 'vision_recovery',
                                 %s::jsonb || jsonb_build_object(
                                   'recovered_at', now()
                                 )
                               ),
                               updated_at = now()
                         where id = %s
                           and source_deleted_at is null
                        returning id
                        """,
                        (
                            Jsonb(
                                {
                                    **recovery,
                                    "job_id": str(job_id),
                                    "previous_error": row["error"],
                                    "previous_attempt_count": int(
                                        row["attempt_count"]
                                    ),
                                    "previous_source_status": row[
                                        "source_status"
                                    ],
                                    "resumed_stage": "analyze_visuals",
                                }
                            ),
                            row["source_id"],
                        ),
                    )
                    if await cur.fetchone() is None:
                        raise ResearchRepositoryError(
                            "Research source changed during recovery"
                        )
                    return dict(job)
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research vision recovery failed: {exc}"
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
                          -- Never delete a source with unresolved research
                          -- (docs/research-document-books.md, Retention).
                          and not exists (
                            select 1
                            from public.research_feature_gaps g
                            left join public.strategy_candidates gc
                              on gc.id = g.candidate_id
                            where (
                                g.research_source_id = s.id
                                or gc.research_source_id = s.id
                              )
                              and g.resolved_at is null
                              and g.status not in (
                                'resolved_existing',
                                'resolved_derived',
                                'informational'
                              )
                              and g.resolver_version <> 'short-side-park-v1'
                          )
                          and not exists (
                            select 1
                            from public.research_source_reextractions r
                            where r.research_source_id = s.id
                              and r.status = 'queued'
                          )
                          and not exists (
                            select 1
                            from public.strategy_candidates c
                            where c.research_source_id = s.id
                              and c.status = 'needs_feature'
                              and not (coalesce(c.validation_summary #>> '{feature_gap,feature}', '') = 'short_side_execution')
                          )
                          and not (
                            s.source_type = 'document'
                            and exists (
                              select 1
                              from public.research_jobs dj
                              where dj.source_id = s.id
                                and dj.status <> 'completed'
                            )
                          )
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

    async def release_worker_leases(
        self,
        *,
        worker_id: str,
    ) -> int:
        """Recover in-flight jobs left by a stopped worker instance.

        The Research Learning system currently runs one systemd worker per
        host. A normal systemd restart stops the old process before starting
        the replacement, so any active lease owned by this host-level worker
        identity is orphaned and can be reclaimed immediately instead of
        waiting for the long media/backtest lease to expire.
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = case
                                 when status = 'downloading'
                                   then 'queued'
                                 else 'ready_for_analysis'
                               end,
                               available_at = now(),
                               attempt_count = greatest(
                                 attempt_count - 1,
                                 0
                               ),
                               lease_until = null,
                               worker_id = null,
                               updated_at = now(),
                               error = coalesce(
                                 error,
                                 'worker restarted during active job'
                               )
                         where worker_id = %s
                           and status in (
                                 'downloading',
                                 'transcribing',
                                 'detecting_scenes',
                                 'analyzing_visuals',
                                 'extracting_rules',
                                 'backtesting',
                                 'validating'
                               )
                        returning id, source_id, status, stage
                        """,
                        (worker_id,),
                    )
                    rows = await cur.fetchall()
                    for row in rows:
                        recovered_source_status = (
                            "queued"
                            if row["status"] == "queued"
                            else "ready_for_analysis"
                        )
                        await cur.execute(
                            """
                            update public.research_sources
                               set status = %s,
                                   updated_at = now()
                             where id = %s
                            """,
                            (
                                recovered_source_status,
                                row["source_id"],
                            ),
                        )
                        if row["stage"] == "backtest_candidates":
                            await cur.execute(
                                """
                                update public.strategy_candidates
                                   set status = 'queued_backtest',
                                       updated_at = now()
                                 where research_source_id = %s
                                   and status in (
                                       'backtesting',
                                       'walk_forward'
                                   )
                                """,
                                (row["source_id"],),
                            )
                    return len(rows)
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research worker restart recovery failed: {exc}"
            ) from exc

    async def release_expired_leases(self) -> int:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = case
                                 when status = 'downloading'
                                   then 'queued'
                                 else 'ready_for_analysis'
                               end,
                               available_at = now(),
                               lease_until = null,
                               worker_id = null,
                               updated_at = now(),
                               error = coalesce(
                                 error,
                                 'worker lease expired'
                               )
                         where status in (
                                 'downloading',
                                 'transcribing',
                                 'detecting_scenes',
                                 'analyzing_visuals',
                                 'extracting_rules',
                                 'backtesting',
                                 'validating'
                               )
                           and lease_until is not null
                           and lease_until < now()
                        returning id, source_id, status
                        """
                    )
                    rows = await cur.fetchall()
                    for row in rows:
                        await cur.execute(
                            """
                            update public.research_sources
                               set status = %s,
                                   updated_at = now()
                             where id = %s
                            """,
                            (
                                (
                                    "queued"
                                    if row["status"] == "queued"
                                    else "ready_for_analysis"
                                ),
                                row["source_id"],
                            ),
                        )
                    return len(rows)
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research lease recovery failed: {exc}"
            ) from exc

    # ------------------------------------------------------------------
    # Research documents: section analyses and AI cost reservation
    # (docs/research-document-books.md, migration 098). One row per
    # (source, section, analysis kind, fingerprint) in
    # research_document_section_analyses. A completed row is reused on
    # resume; every provider call first reserves its conservative maximum
    # cost under advisory lock 'research_document_ai_budget'.
    # ------------------------------------------------------------------

    _DOCUMENT_SECTION_COLUMNS = """
        id, source_id, segment_index, analysis_kind, analysis_fingerprint,
        status, attempt_count, reserved_cost_usd, unsettled_cost_usd,
        cost_usd, result, error, created_at, updated_at, completed_at
    """

    async def list_document_section_analyses(
        self,
        *,
        source_id: UUID,
        analysis_kind: str,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        f"""
                        select {self._DOCUMENT_SECTION_COLUMNS}
                        from public.research_document_section_analyses
                        where source_id = %s
                          and analysis_kind = %s
                        order by segment_index, created_at, id
                        """,
                        (source_id, analysis_kind),
                    )
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document section list failed: {exc}"
            ) from exc

    async def get_or_create_document_section_analysis(
        self,
        *,
        source_id: UUID,
        segment_index: int,
        analysis_kind: str,
        analysis_fingerprint: str,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_document_section_analyses (
                            source_id,
                            segment_index,
                            analysis_kind,
                            analysis_fingerprint
                        )
                        values (%s, %s, %s, %s)
                        on conflict (
                            source_id,
                            segment_index,
                            analysis_kind,
                            analysis_fingerprint
                        ) do nothing
                        """,
                        (
                            source_id,
                            segment_index,
                            analysis_kind,
                            analysis_fingerprint,
                        ),
                    )
                    await cur.execute(
                        f"""
                        select {self._DOCUMENT_SECTION_COLUMNS}
                        from public.research_document_section_analyses
                        where source_id = %s
                          and segment_index = %s
                          and analysis_kind = %s
                          and analysis_fingerprint = %s
                        """,
                        (
                            source_id,
                            segment_index,
                            analysis_kind,
                            analysis_fingerprint,
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise ResearchRepositoryError(
                            "Research document section row is missing"
                        )
                    return dict(row)
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document section create failed: {exc}"
            ) from exc

    async def settle_stale_document_reservations(
        self,
        *,
        source_id: UUID,
        analysis_kind: str,
    ) -> int:
        """Turn reservations left by an interrupted call into unsettled cost.

        Called by the worker that holds this source's job lease, before it
        analyses any section: no other call of this source can be in flight,
        so an open reservation belongs to a call whose outcome is unknown.
        It keeps counting as spent, exactly once."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock("
                        "hashtextextended('research_document_ai_budget', 0))"
                    )
                    await cur.execute(
                        """
                        update public.research_document_section_analyses
                           set unsettled_cost_usd =
                                 unsettled_cost_usd + reserved_cost_usd,
                               reserved_cost_usd = 0,
                               status = case
                                 when status = 'reserved' then 'failed'
                                 else status
                               end,
                               error = coalesce(
                                 error,
                                 'call interrupted; outcome unknown'
                               ),
                               updated_at = now()
                         where source_id = %s
                           and analysis_kind = %s
                           and reserved_cost_usd > 0
                        returning id
                        """,
                        (source_id, analysis_kind),
                    )
                    return len(await cur.fetchall())
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document stale reservation settle failed: {exc}"
            ) from exc

    @staticmethod
    async def _document_budget_used(
        cur: Any,
        *,
        source_id: UUID,
    ) -> dict[str, Decimal]:
        await cur.execute(
            """
            select
              (select coalesce(sum(cost_usd), 0)
                 from public.ai_usage
                where purpose like 'research_document_%%'
                  and created_at >= date_trunc('day', now() at time zone 'UTC')
                                    at time zone 'UTC')
              +
              (select coalesce(sum(reserved_cost_usd), 0)
                 from public.research_document_section_analyses
                where reserved_cost_usd > 0)
              +
              (select coalesce(sum(unsettled_cost_usd), 0)
                 from public.research_document_section_analyses
                where unsettled_cost_usd > 0
                  and updated_at >= date_trunc('day', now() at time zone 'UTC')
                                    at time zone 'UTC')
              as daily_used,
              (select coalesce(
                        sum(cost_usd + reserved_cost_usd + unsettled_cost_usd),
                        0
                      )
                 from public.research_document_section_analyses
                where source_id = %s)
              as source_used
            """,
            (source_id,),
        )
        row = await cur.fetchone()
        return {
            "daily_used": Decimal(str(row["daily_used"] or 0)),
            "source_used": Decimal(str(row["source_used"] or 0)),
        }

    async def reserve_document_section_cost(
        self,
        *,
        analysis_id: UUID,
        source_id: UUID,
        amount: Decimal,
        daily_limit: Decimal,
        source_limit: Decimal,
    ) -> dict[str, Any]:
        """Atomically reserve one call's maximum cost.

        Under advisory lock 'research_document_ai_budget' and in one
        transaction: the UTC day's document spend (ai_usage purpose
        research_document_%, open reservations, unsettled amounts) plus
        ``amount`` must fit ``daily_limit``, and this source's lifetime spend
        (recorded + reserved + unsettled) plus ``amount`` must fit
        ``source_limit``. Returns {reserved, reason, daily_used, source_used}."""
        amount = Decimal(str(amount))
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock("
                        "hashtextextended('research_document_ai_budget', 0))"
                    )
                    used = await self._document_budget_used(
                        cur, source_id=source_id
                    )
                    outcome = {
                        "reserved": False,
                        "reason": None,
                        "amount": amount,
                        "daily_used": used["daily_used"],
                        "daily_limit": Decimal(str(daily_limit)),
                        "source_used": used["source_used"],
                        "source_limit": Decimal(str(source_limit)),
                    }
                    if used["source_used"] + amount > Decimal(str(source_limit)):
                        outcome["reason"] = "source_cost_cap"
                        return outcome
                    if used["daily_used"] + amount > Decimal(str(daily_limit)):
                        outcome["reason"] = "daily_cost_cap"
                        return outcome
                    await cur.execute(
                        """
                        update public.research_document_section_analyses
                           set status = 'reserved',
                               reserved_cost_usd = reserved_cost_usd + %s,
                               attempt_count = attempt_count + 1,
                               error = null,
                               updated_at = now()
                         where id = %s
                           and source_id = %s
                           and status <> 'completed'
                        returning id
                        """,
                        (amount, analysis_id, source_id),
                    )
                    if await cur.fetchone() is None:
                        outcome["reason"] = "section_not_reservable"
                        return outcome
                    outcome["reserved"] = True
                    return outcome
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document cost reservation failed: {exc}"
            ) from exc

    async def complete_document_section(
        self,
        *,
        analysis_id: UUID,
        job_id: UUID,
        result: dict[str, Any],
        reserved_amount: Decimal,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int,
        cost_usd: Any,
        purpose: str = "research_document_rules",
    ) -> None:
        """Store the section result and real cost, record ai_usage and
        release the reservation in one transaction."""
        if not purpose.startswith("research_document_"):
            raise ValueError(
                "Document AI usage purpose must start with research_document_"
            )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.ai_usage (
                            research_job_id, provider, model, input_tokens,
                            output_tokens, cached_tokens, cost_usd, purpose
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            job_id,
                            provider,
                            model,
                            input_tokens,
                            output_tokens,
                            cached_tokens,
                            cost_usd,
                            purpose,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_document_section_analyses
                           set status = 'completed',
                               result = %s,
                               cost_usd = cost_usd + %s,
                               reserved_cost_usd = greatest(
                                 reserved_cost_usd - %s, 0
                               ),
                               error = null,
                               completed_at = now(),
                               updated_at = now()
                         where id = %s
                        returning id
                        """,
                        (
                            Jsonb(_json_safe(result)),
                            Decimal(str(cost_usd or 0)),
                            Decimal(str(reserved_amount)),
                            analysis_id,
                        ),
                    )
                    if await cur.fetchone() is None:
                        raise ResearchRepositoryError(
                            "Research document section row is missing"
                        )
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document section completion failed: {exc}"
            ) from exc

    async def record_document_section_call(
        self,
        *,
        analysis_id: UUID,
        job_id: UUID,
        reserved_amount: Decimal,
        usage: dict[str, Any],
        purpose: str = "research_document_rules",
    ) -> None:
        """Record one finished call of a section that is analysed in parts
        (or whose answer hit the output limit): ai_usage row, real cost on
        the row and release of that call's reservation, in one transaction.
        The section stays open ('pending') until it is finished."""
        if not purpose.startswith("research_document_"):
            raise ValueError(
                "Document AI usage purpose must start with research_document_"
            )
        cost = Decimal(str(usage.get("cost_usd") or 0))
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.ai_usage (
                            research_job_id, provider, model, input_tokens,
                            output_tokens, cached_tokens, cost_usd, purpose
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            job_id,
                            usage.get("provider"),
                            usage.get("model"),
                            int(usage.get("input_tokens") or 0),
                            int(usage.get("output_tokens") or 0),
                            int(usage.get("cached_tokens") or 0),
                            cost,
                            purpose,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_document_section_analyses
                           set status = 'pending',
                               cost_usd = cost_usd + %s,
                               reserved_cost_usd = greatest(
                                 reserved_cost_usd - %s, 0
                               ),
                               updated_at = now()
                         where id = %s
                           and status <> 'completed'
                        returning id
                        """,
                        (cost, Decimal(str(reserved_amount)), analysis_id),
                    )
                    if await cur.fetchone() is None:
                        raise ResearchRepositoryError(
                            "Research document section row is missing"
                        )
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document section call save failed: {exc}"
            ) from exc

    async def finish_document_section(
        self,
        *,
        analysis_id: UUID,
        status: str,
        result: dict[str, Any],
        error: str | None = None,
    ) -> None:
        """Close a section whose calls were all recorded with
        record_document_section_call: 'completed', or 'skipped' when even the
        smallest part exceeded the output limit (terminal for this
        fingerprint; the book is then reported as incomplete)."""
        if status not in ("completed", "skipped"):
            raise ValueError("Document section can only finish as completed or skipped")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_document_section_analyses
                           set status = %s,
                               result = %s,
                               error = %s,
                               completed_at = now(),
                               updated_at = now()
                         where id = %s
                           and reserved_cost_usd = 0
                        returning id
                        """,
                        (
                            status,
                            Jsonb(_json_safe(result)),
                            None if error is None else str(error)[:2000],
                            analysis_id,
                        ),
                    )
                    if await cur.fetchone() is None:
                        raise ResearchRepositoryError(
                            "Research document section cannot finish: row "
                            "missing or a reservation is still open"
                        )
        except ResearchRepositoryError:
            raise
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document section finish failed: {exc}"
            ) from exc

    async def fail_document_section(
        self,
        *,
        analysis_id: UUID,
        reserved_amount: Decimal,
        unsettled: bool,
        error: str,
        job_id: UUID | None = None,
        usage: dict[str, Any] | None = None,
        purpose: str = "research_document_rules",
    ) -> None:
        """Release a reservation after a failed section.

        ``unsettled``: the call may have been charged without a known cost,
        so the reserved amount keeps counting as spent. ``usage``: the call
        finished (cost known) but its answer was unusable; the real cost is
        recorded in ai_usage and on the row."""
        amount = Decimal(str(reserved_amount))
        cost = Decimal(str((usage or {}).get("cost_usd") or 0))
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    if usage is not None:
                        await cur.execute(
                            """
                            insert into public.ai_usage (
                                research_job_id, provider, model,
                                input_tokens, output_tokens, cached_tokens,
                                cost_usd, purpose
                            )
                            values (%s, %s, %s, %s, %s, %s, %s, %s)
                            """,
                            (
                                job_id,
                                usage.get("provider"),
                                usage.get("model"),
                                int(usage.get("input_tokens") or 0),
                                int(usage.get("output_tokens") or 0),
                                int(usage.get("cached_tokens") or 0),
                                cost,
                                purpose,
                            ),
                        )
                    await cur.execute(
                        """
                        update public.research_document_section_analyses
                           set status = 'failed',
                               unsettled_cost_usd = unsettled_cost_usd
                                 + case when %s
                                     then least(%s, reserved_cost_usd)
                                     else 0 end,
                               reserved_cost_usd = greatest(
                                 reserved_cost_usd - %s, 0
                               ),
                               cost_usd = cost_usd + %s,
                               error = %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            unsettled,
                            amount,
                            amount,
                            cost,
                            str(error)[:2000],
                            analysis_id,
                        ),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document section failure save failed: {exc}"
            ) from exc

    async def get_document_section_progress(
        self,
        *,
        source_id: UUID,
        analysis_kind: str,
    ) -> dict[str, Any]:
        """Counts per status and this source's document AI cost so far
        (recorded, plus reserved + unsettled), all fingerprints."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          count(*) filter (where status = 'completed')
                            as completed,
                          count(*) filter (where status = 'failed') as failed,
                          count(*) filter (where status = 'reserved')
                            as reserved,
                          count(*) filter (where status = 'pending') as pending,
                          coalesce(sum(cost_usd), 0) as cost_usd,
                          coalesce(
                            sum(reserved_cost_usd + unsettled_cost_usd), 0
                          ) as open_cost_usd
                        from public.research_document_section_analyses
                        where source_id = %s
                          and analysis_kind = %s
                        """,
                        (source_id, analysis_kind),
                    )
                    row = dict(await cur.fetchone() or {})
                    return {
                        "completed": int(row.get("completed") or 0),
                        "failed": int(row.get("failed") or 0),
                        "reserved": int(row.get("reserved") or 0),
                        "pending": int(row.get("pending") or 0),
                        "cost_usd": Decimal(str(row.get("cost_usd") or 0)),
                        "open_cost_usd": Decimal(
                            str(row.get("open_cost_usd") or 0)
                        ),
                    }
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document progress read failed: {exc}"
            ) from exc

    async def heartbeat_document_job(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        lease_minutes: int,
        progress_pct: int,
        progress_detail: dict[str, Any],
    ) -> bool:
        """Renew this worker's lease on a document job and store progress.

        Returns False when the job is no longer owned by ``worker_id`` (the
        lease expired and was recovered): the caller must stop."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_jobs
                           set lease_until = now()
                                 + (%s * interval '1 minute'),
                               progress_pct = %s,
                               progress_detail =
                                 coalesce(progress_detail, '{}'::jsonb) || %s,
                               updated_at = now()
                         where id = %s
                           and worker_id = %s
                           and status = 'extracting_rules'
                        returning id
                        """,
                        (
                            lease_minutes,
                            max(0, min(100, int(progress_pct))),
                            Jsonb(_json_safe(progress_detail)),
                            job_id,
                            worker_id,
                        ),
                    )
                    return await cur.fetchone() is not None
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document heartbeat failed: {exc}"
            ) from exc

    async def pause_document_job_for_budget(
        self,
        *,
        job_id: UUID,
        source_id: UUID,
        available_at: datetime,
        progress_detail: dict[str, Any],
    ) -> None:
        """Daily document budget reached: back to ready_for_analysis at the
        same stage, resumable at ``available_at``. The pause does not use up
        an attempt (the claim's attempt is given back)."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'ready_for_analysis',
                               stage = 'extract_rules',
                               attempt_count = greatest(attempt_count - 1, 0),
                               available_at = %s,
                               lease_until = null,
                               worker_id = null,
                               progress_detail =
                                 coalesce(progress_detail, '{}'::jsonb) || %s,
                               error = null,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            available_at,
                            Jsonb(_json_safe(progress_detail)),
                            job_id,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.research_sources
                           set status = 'ready_for_analysis',
                               updated_at = now()
                         where id = %s
                        """,
                        (source_id,),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document budget pause failed: {exc}"
            ) from exc

    async def fail_document_job(
        self,
        *,
        job_id: UUID,
        source_id: UUID,
        error: str,
        progress_detail: dict[str, Any],
    ) -> None:
        """Terminal document failure (per-source cost cap): job and source
        failed with a clear error; finished sections stay stored."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_jobs
                           set status = 'failed',
                               error = %s,
                               lease_until = null,
                               worker_id = null,
                               progress_detail =
                                 coalesce(progress_detail, '{}'::jsonb) || %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            str(error)[:2000],
                            Jsonb(_json_safe(progress_detail)),
                            job_id,
                        ),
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
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document job failure save failed: {exc}"
            ) from exc

    async def save_document_rule_extraction(
        self,
        *,
        source_id: UUID,
        payload: dict[str, Any],
    ) -> None:
        """Store the merged book extraction as metadata.rule_extraction_deepseek
        (what the critic reviews) without a second ai_usage row: the cost is
        already recorded per section."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_sources
                           set metadata = metadata || %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            Jsonb(
                                {
                                    "rule_extraction_deepseek": _json_safe(
                                        payload
                                    )
                                }
                            ),
                            source_id,
                        ),
                    )
        except Exception as exc:
            raise ResearchRepositoryError(
                f"Research document extraction save failed: {exc}"
            ) from exc


def failed_cleanup_cutoff(hours: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)
