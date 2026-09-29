import asyncio
import os
from uuid import uuid4

import pytest

from app.services.research_repository import (
    PostgresResearchRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def _candidate(candidate_id, title: str) -> dict:
    return {
        "id": candidate_id,
        "title": title,
        "strategy_type": "research_rule_spec_v1",
        "lineage": f"test-{title}",
        "hypothesis": {"statement": title},
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
        },
        "evidence": {
            "deterministic_testability": {
                "compiler_state": "ready_for_rule_adapter"
            }
        },
        "status": "draft",
    }


def test_new_extraction_replaces_only_old_draft_candidates() -> None:
    asyncio.run(_exercise_candidate_replacement())


async def _exercise_candidate_replacement() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )
    source_id = uuid4()
    owner_id = uuid4()

    await repository.create_upload_source(
        source_id=source_id,
        owner_user_id=owner_id,
        original_filename="candidate-replacement.mp4",
        mime_type="video/mp4",
    )

    preserved_id = uuid4()
    stale_draft_id = uuid4()
    current_id = uuid4()

    try:
        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[
                _candidate(
                    preserved_id,
                    "Promoted candidate",
                ),
                _candidate(
                    stale_draft_id,
                    "Stale draft",
                ),
            ],
        )

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.strategy_candidates
                       set status = 'challenger'
                     where id = %s
                    """,
                    (preserved_id,),
                )

        await repository.save_strategy_candidates(
            source_id=source_id,
            candidates=[
                _candidate(
                    current_id,
                    "Current extraction",
                )
            ],
        )

        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select id, title, status
                    from public.strategy_candidates
                    where research_source_id = %s
                    order by title
                    """,
                    (source_id,),
                )
                rows = [
                    dict(row)
                    for row in await cur.fetchall()
                ]

        assert {
            row["id"]
            for row in rows
        } == {
            preserved_id,
            current_id,
        }
        assert all(
            row["id"] != stale_draft_id
            for row in rows
        )
        preserved = next(
            row
            for row in rows
            if row["id"] == preserved_id
        )
        assert preserved["status"] == "challenger"
        current = next(
            row
            for row in rows
            if row["id"] == current_id
        )
        assert current["status"] == "draft"
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_sources
                    where id = %s
                    """,
                    (source_id,),
                )
