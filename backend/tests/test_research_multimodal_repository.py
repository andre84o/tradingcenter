import asyncio
import os
from uuid import uuid4

import pytest

from app.services.research_repository import PostgresResearchRepository


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_image_source_routes_directly_to_vision() -> None:
    asyncio.run(_exercise_image_source())


async def _exercise_image_source() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(database_url=DATABASE_URL)
    source_id = uuid4()
    owner_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="strategy.png",
        mime_type="image/png",
        source_type="image",
        job_type="multimodal_learning",
        manual_text="Buy after reclaim.",
    )
    try:
        result = await repository.complete_image_upload(
            source_id=source_id,
            storage_key="uploads/test/strategy.png",
            content_sha256="abc123",
            size_bytes=123,
            manual_text="Buy after reclaim.",
        )

        assert result["source"]["source_type"] == "image"
        assert result["job"]["stage"] == "analyze_visuals"

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select transcript, metadata
                    from public.research_segments
                    where source_id = %s
                    """,
                    (source_id,),
                )
                segment = dict(await cur.fetchone())
                await cur.execute(
                    """
                    select frame_kind
                    from public.research_frames
                    where source_id = %s
                    """,
                    (source_id,),
                )
                frame = dict(await cur.fetchone())

        assert segment["transcript"] == "Buy after reclaim."
        assert segment["metadata"]["source_kind"] == "image"
        assert frame["frame_kind"] == "source_image"
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "delete from public.research_sources where id = %s",
                    (source_id,),
                )


def test_text_source_skips_media_and_vision() -> None:
    asyncio.run(_exercise_text_source())


async def _exercise_text_source() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(database_url=DATABASE_URL)
    source_id = uuid4()
    owner_id = uuid4()
    text = "Enter long after support reclaim."

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="strategy-notes.txt",
        mime_type="text/plain",
        source_type="text",
        job_type="multimodal_learning",
        manual_text=text,
    )
    try:
        result = await repository.complete_text_source(
            source_id=source_id,
            manual_text=text,
            content_sha256="def456",
            size_bytes=len(text.encode("utf-8")),
        )

        assert result["source"]["source_type"] == "text"
        assert result["job"]["stage"] == "extract_rules"

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select transcript, metadata
                    from public.research_segments
                    where source_id = %s
                    """,
                    (source_id,),
                )
                segment = dict(await cur.fetchone())
                await cur.execute(
                    """
                    select count(*) as frame_count
                    from public.research_frames
                    where source_id = %s
                    """,
                    (source_id,),
                )
                frame_count = int((await cur.fetchone())["frame_count"])

        assert segment["transcript"] == text
        assert segment["metadata"]["source_kind"] == "text"
        assert frame_count == 0
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "delete from public.research_sources where id = %s",
                    (source_id,),
                )
