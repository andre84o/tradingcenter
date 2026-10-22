"""Repository side of document sources (docs/research-document-books.md).

The first tests capture the SQL against a fake cursor (no database); the
integration tests at the end need TEST_DATABASE_URL and skip otherwise.
"""

from __future__ import annotations

import asyncio
import os
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest

from app.services.research_repository import PostgresResearchRepository


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


class _FakeCursor:
    def __init__(self, rows: list[Any]) -> None:
        self.rows = list(rows)
        self.executed: list[tuple[str, Any]] = []
        self.many: list[tuple[str, list[Any]]] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, sql: str, params: Any = None) -> None:
        self.executed.append((" ".join(sql.split()), params))

    async def executemany(self, sql: str, params: list[Any]) -> None:
        self.many.append((" ".join(sql.split()), list(params)))

    async def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    async def fetchall(self):
        rows, self.rows = self.rows, []
        return rows


def _repository(rows: list[Any]) -> tuple[PostgresResearchRepository, _FakeCursor]:
    repository = PostgresResearchRepository(database_url="postgresql://fake")
    cursor = _FakeCursor(rows)

    class _Conn:
        def cursor(self):
            return cursor

    @asynccontextmanager
    async def connection():
        yield _Conn()

    repository._connection = connection  # type: ignore[method-assign]
    return repository, cursor


def test_cleanup_selection_protects_unresolved_research() -> None:
    repository, cursor = _repository([])
    asyncio.run(
        repository.get_sources_due_cleanup(
            failed_before=datetime.now(timezone.utc) - timedelta(hours=24)
        )
    )
    ((sql, _),) = cursor.executed
    assert "s.retention_mode <> 'keep_source'" in sql
    gaps = re.search(
        r"not exists \( select 1 from public\.research_feature_gaps g .*?\)\s+and not exists",
        sql,
    )
    assert gaps is not None
    assert "g.resolved_at is null" in gaps.group(0)
    assert (
        "g.status not in ( 'resolved_existing', 'resolved_derived', 'informational' )"
        in gaps.group(0)
    )
    assert "gc.research_source_id = s.id" in gaps.group(0)
    assert (
        "not exists ( select 1 from public.research_source_reextractions r "
        "where r.research_source_id = s.id and r.status = 'queued' )"
    ) in sql
    assert (
        "not exists ( select 1 from public.strategy_candidates c "
        "where c.research_source_id = s.id and c.status = 'needs_feature' "
        "and not (coalesce(c.validation_summary #>> '{feature_gap,feature}', '')"
        " = 'short_side_execution') )"
    ) in sql
    # A candidate parked for short-side execution keeps its rules in the
    # database; it does not pin the original file (as when it was rejected).
    assert "g.resolver_version <> 'short-side-park-v1'" in gaps.group(0)
    assert (
        "not ( s.source_type = 'document' and exists ( select 1 from "
        "public.research_jobs dj where dj.source_id = s.id and "
        "dj.status <> 'completed' ) )"
    ) in sql


def _sections(count: int) -> list[dict[str, Any]]:
    return [
        {
            "segment_index": index,
            "transcript": f"section {index}",
            "metadata": {"source_kind": "document", "locator": {"pdf": {}}},
        }
        for index in range(count)
    ]


def test_complete_document_source_writes_everything_in_one_transaction() -> None:
    source_id = uuid4()
    repository, cursor = _repository(
        [{"id": source_id}, {"id": "job-1"}, {"id": "job-1", "stage": "analyze_visuals"}]
    )
    result = asyncio.run(
        repository.complete_document_source(
            source_id=source_id,
            storage_key=f"uploads/{source_id}/source.pdf",
            content_sha256="a" * 64,
            size_bytes=10,
            mime_type="application/pdf",
            title="Book",
            document_metadata={"format": "pdf", "section_count": 3},
            sections=_sections(3),
            figures=[
                {
                    "frame_index": 0,
                    "storage_key": f"frames/{source_id}/doc-0.png",
                    "metadata": {"segment_index": 2},
                }
            ],
        )
    )
    assert result["job"]["stage"] == "analyze_visuals"
    update_source = cursor.executed[0][0]
    assert "retention_mode = 'keep_source'" in update_source
    assert "jsonb_build_object('document'" in update_source
    assert "source_type = 'document'" in update_source
    (segments_sql, segment_rows), (frames_sql, frame_rows) = cursor.many
    assert "insert into public.research_segments" in segments_sql
    assert [row[2] for row in segment_rows] == [0, 1, 2]
    assert [row[3] for row in segment_rows] == ["section 0", "section 1", "section 2"]
    assert "'document_image'" in frames_sql
    assert frame_rows[0][3] == f"frames/{source_id}/doc-0.png"
    job_update = cursor.executed[-1]
    assert job_update[1][0] == "analyze_visuals" and job_update[1][1] == 55


def test_document_without_figures_goes_straight_to_rules() -> None:
    source_id = uuid4()
    repository, cursor = _repository(
        [{"id": source_id}, {"id": "job-1"}, {"id": "job-1"}]
    )
    asyncio.run(
        repository.complete_document_source(
            source_id=source_id,
            storage_key="k",
            content_sha256="a" * 64,
            size_bytes=1,
            mime_type="application/epub+zip",
            title=None,
            document_metadata={},
            sections=_sections(1),
            figures=[],
        )
    )
    assert len(cursor.many) == 1
    assert cursor.executed[-1][1][:2] == ("extract_rules", 70)


def test_create_document_source_returns_duplicate_under_lock() -> None:
    existing = {"id": uuid4(), "status": "completed"}
    repository, cursor = _repository([existing, {"id": "job"}])
    result = asyncio.run(
        repository.create_document_source(
            source_id=uuid4(),
            owner_user_id=uuid4(),
            original_filename="b.pdf",
            mime_type="application/pdf",
            content_sha256="b" * 64,
        )
    )
    assert result["duplicate_of"] == str(existing["id"])
    assert "pg_advisory_xact_lock" in cursor.executed[0][0]
    assert "s.status <> 'failed'" in cursor.executed[1][0]
    assert not any("insert into" in sql for sql, _ in cursor.executed)


# ------------------------------------------------------------ integration


integration = pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not configured"
)


async def _cleanup_ids(repository: PostgresResearchRepository) -> set[str]:
    rows = await repository.get_sources_due_cleanup(
        failed_before=datetime.now(timezone.utc) + timedelta(days=1),
        limit=10_000,
    )
    return {str(row["id"]) for row in rows}


@integration
def test_document_source_round_trip_duplicate_and_retention() -> None:
    asyncio.run(_document_round_trip())


async def _document_round_trip() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(database_url=DATABASE_URL)
    owner = uuid4()
    source_id = uuid4()
    sha = uuid4().hex * 2
    try:
        created = await repository.create_document_source(
            source_id=source_id,
            owner_user_id=owner,
            original_filename="book.pdf",
            mime_type="application/pdf",
            content_sha256=sha,
            manual_text="notes",
        )
        assert "duplicate_of" not in created
        completed = await repository.complete_document_source(
            source_id=source_id,
            storage_key=f"uploads/{source_id}/source.pdf",
            content_sha256=sha,
            size_bytes=123,
            mime_type="application/pdf",
            title="Book",
            document_metadata={"format": "pdf", "section_count": 2, "image_count": 1},
            sections=_sections(2),
            figures=[
                {
                    "frame_index": 0,
                    "storage_key": f"frames/{source_id}/doc-0.png",
                    "metadata": {"segment_index": 1},
                }
            ],
        )
        assert completed["source"]["source_type"] == "document"
        assert completed["source"]["retention_mode"] == "keep_source"
        assert completed["source"]["metadata"]["input"]["manual_text"] == "notes"
        assert completed["job"]["stage"] == "analyze_visuals"

        duplicate = await repository.find_duplicate_source(
            owner_user_id=owner, content_sha256=sha
        )
        assert str(duplicate["source"]["id"]) == str(source_id)
        again = await repository.create_document_source(
            source_id=uuid4(),
            owner_user_id=owner,
            original_filename="copy.pdf",
            mime_type="application/pdf",
            content_sha256=sha,
        )
        assert again["duplicate_of"] == str(source_id)
        assert await repository.find_duplicate_source(
            owner_user_id=uuid4(), content_sha256=sha
        ) is None

        jobs = await repository.list_jobs(owner_user_id=owner)
        assert jobs[0]["document"]["section_count"] == 2

        # Even completed and on a deletable retention mode, a document with an
        # unfinished analysis is never cleaned up.
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.research_sources
                       set retention_mode = 'delete_after_processing',
                           status = 'completed'
                     where id = %s
                    """,
                    (source_id,),
                )
        assert str(source_id) not in await _cleanup_ids(repository)
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "delete from public.research_sources where owner_user_id = %s",
                    (owner,),
                )


@integration
def test_cleanup_skips_sources_with_needs_feature_candidates() -> None:
    asyncio.run(_needs_feature_protection())


async def _needs_feature_protection() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(database_url=DATABASE_URL)
    owner = uuid4()
    source_id = uuid4()
    candidate_id = uuid4()
    try:
        await repository.create_upload_source(
            source_id=source_id,
            owner_user_id=owner,
            original_filename="v.mp4",
            mime_type="video/mp4",
        )
        await repository.complete_upload(
            source_id=source_id,
            storage_key=f"uploads/{source_id}/source.mp4",
            content_sha256="c" * 64,
            size_bytes=1,
        )
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "update public.research_sources set status = 'completed' where id = %s",
                    (source_id,),
                )
        assert str(source_id) in await _cleanup_ids(repository)

        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[
                {
                    "id": candidate_id,
                    "title": "Needs feature",
                    "strategy_type": "research_rule_spec_v1",
                    "lineage": "test-needs-feature",
                    "hypothesis": {},
                    "genome": {},
                    "evidence": {},
                    "status": "draft",
                }
            ],
        )
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "update public.strategy_candidates set status = 'needs_feature' where id = %s",
                    (candidate_id,),
                )
        assert str(source_id) not in await _cleanup_ids(repository)
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "delete from public.strategy_candidates where id = %s",
                    (candidate_id,),
                )
                await cur.execute(
                    "delete from public.research_sources where id = %s",
                    (source_id,),
                )
