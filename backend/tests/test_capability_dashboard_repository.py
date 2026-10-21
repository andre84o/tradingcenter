"""list_capability_dashboard_rows against PostgreSQL: the evidence joins."""

import asyncio
import os
from uuid import uuid4

import pytest
from psycopg.types.json import Jsonb

from app.services.capability_dashboard import build_capability_dashboard_notices
from app.services.research_repository import PostgresResearchRepository

DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


async def _seed(*, reextraction_status: str | None):
    import psycopg

    owner, source, candidate = uuid4(), uuid4(), uuid4()
    feature = f"triangle_midline_{uuid4().hex[:6]}"
    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.research_sources (id, owner_user_id, source_type, status, metadata, title)
                values (%s, %s, 'text', 'completed', '{}'::jsonb, 'Triangle video')
                """,
                (source, owner),
            )
            await cur.execute(
                """
                insert into public.strategy_candidates (
                  id, origin_type, research_source_id, title, strategy_type,
                  lineage, hypothesis, genome, evidence, status, validation_summary
                ) values (
                  %s, 'research_source', %s, 'Triangle idea', 'research_rule_spec_v1',
                  %s, '{}'::jsonb, '{}'::jsonb, '{}'::jsonb, 'needs_feature', '{}'::jsonb
                )
                """,
                (candidate, source, f"ci-triangle-{uuid4().hex[:6]}"),
            )
            await cur.execute(
                """
                insert into public.research_feature_gaps (
                  candidate_id, research_source_id, feature_key,
                  normalized_feature_key, status, resolver_version,
                  registry_version, resolution, gap_domain, gap_code,
                  capability_ir
                ) values (
                  %s, %s, %s, %s, 'reextract_required', 'v', 'v',
                  %s, 'internal_defect', 'RESOLVER_MAPPING_FAILURE', %s
                )
                """,
                (
                    candidate,
                    source,
                    feature,
                    feature,
                    Jsonb({"reason": "feature_support_exists_but_original_rule_definition_was_not_preserved"}),
                    Jsonb(
                        {
                            "target": {
                                "builder_status": "reextract_required",
                                "builder_reason": (
                                    "feature_support_exists_but_original_rule_definition_was_not_preserved"
                                ),
                            },
                            "missing_requirements": [
                                {"requirement_key": "parameter.pivots", "requirement_type": "parameter", "role": "source_parameter"}
                            ],
                        }
                    ),
                ),
            )
            if reextraction_status:
                await cur.execute(
                    """
                    insert into public.research_source_reextractions (
                      research_source_id, trigger_candidate_id,
                      target_extraction_schema_version, reason,
                      attempt_number, status
                    ) values (%s, %s, 'v2', 'feature_spec_reextract', 1, %s)
                    """,
                    (source, candidate, reextraction_status),
                )
        await conn.commit()
    return owner, candidate, source


async def _cleanup(candidate, source) -> None:
    # The database is shared with other integration tests; a leftover
    # needs_feature candidate would enter their Feature Builder backlog.
    import psycopg

    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        await conn.execute("delete from public.strategy_candidates where id = %s", (candidate,))
        await conn.execute("delete from public.research_sources where id = %s", (source,))
        await conn.commit()


def test_rows_carry_job_and_requirement_evidence() -> None:
    async def run():
        owner, candidate, source = await _seed(reextraction_status="queued")
        repository = PostgresResearchRepository(database_url=DATABASE_URL)
        try:
            rows = await repository.list_capability_dashboard_rows(owner_user_id=owner)
        finally:
            await _cleanup(candidate, source)
        assert len(rows) == 1
        row = rows[0]
        assert row["reextraction_status"] == "queued"
        assert row["missing_requirements"][0]["key"] == "parameter.pivots"
        assert row["ir_target"]["builder_status"] == "reextract_required"
        issue = build_capability_dashboard_notices(rows)[0]
        assert issue["problem"]["class"] == "incomplete_research_input"
        assert issue["workflow"]["status"] == "queued"
        assert issue["cases"][0]["candidate_id"] == str(candidate)

    asyncio.run(run())


def test_rows_without_a_job_are_not_in_progress() -> None:
    async def run():
        owner, candidate, source = await _seed(reextraction_status=None)
        repository = PostgresResearchRepository(database_url=DATABASE_URL)
        try:
            rows = await repository.list_capability_dashboard_rows(owner_user_id=owner)
        finally:
            await _cleanup(candidate, source)
        issue = build_capability_dashboard_notices(rows)[0]
        assert issue["workflow"]["status"] == "awaiting_automatic_step"
        assert issue["workflow"]["active_job"] is None

    asyncio.run(run())
