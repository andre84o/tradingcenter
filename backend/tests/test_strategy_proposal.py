import asyncio
import os
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.challenger_repository import (
    PostgresChallengerRepository,
)
from app.services.strategy_proposal import (
    PostgresStrategyProposalService,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_validated_candidate_becomes_one_eligible_challenger() -> None:
    asyncio.run(_validated_candidate_becomes_one_challenger())


async def _validated_candidate_becomes_one_challenger() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:12]
    source_id = uuid4()
    candidate_id = uuid4()
    owner_user_id = uuid4()

    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.research_sources (
                  id,
                  owner_user_id,
                  source_type,
                  status,
                  metadata
                )
                values (%s, %s, 'text', 'completed', '{}'::jsonb)
                """,
                (source_id, owner_user_id),
            )
            await cur.execute(
                """
                insert into public.strategy_candidates (
                  id,
                  origin_type,
                  research_source_id,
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
                  %s,
                  'research_source',
                  %s,
                  %s,
                  'research_rule_spec_v1',
                  %s,
                  %s,
                  %s,
                  %s,
                  'validated',
                  %s
                )
                """,
                (
                    candidate_id,
                    source_id,
                    f"CI proposal {suffix}",
                    f"research-ci-{suffix}",
                    Jsonb({"statement": "CI validated candidate"}),
                    Jsonb(
                        {
                            "lineage": f"research-ci-{suffix}",
                            "strategy_type": "research_rule_spec_v1",
                            "research_only": True,
                            "trading_style": "day",
                            "rule_spec": {
                                "version": "research_rule_spec_v1",
                                "direction": "long",
                                "entry_rules": [],
                                "exit_rules": [],
                                "risk_rules": {},
                                "required_features": [],
                                "entry_logic": "all",
                                "exit_logic": "any",
                            },
                        }
                    ),
                    Jsonb({"source_summary": "CI evidence"}),
                    Jsonb(
                        {
                            "validation_version": "research-validation-v1",
                            "final_status": "validated",
                            "paper_promotion_allowed": False,
                            "challenger_eligibility": {
                                "eligible": True,
                                "reason": "all_challenger_gates_passed",
                                "paper_promotion_allowed": False,
                                "checks": {
                                    "minimum_windows": {
                                        "passed": True,
                                        "actual": 4,
                                        "required": 4,
                                    }
                                },
                            },
                        }
                    ),
                ),
            )
        await conn.commit()
    finally:
        await conn.close()

    service = PostgresStrategyProposalService(
        database_url=DATABASE_URL
    )
    first = await service.create_next_validated_candidate(
        candidate_id=candidate_id
    )
    assert first is not None
    assert first["created"] is True
    assert first["candidate_id"] == candidate_id

    second = await service.create_next_validated_candidate(
        candidate_id=candidate_id
    )
    assert second is None

    registry = PostgresChallengerRepository(
        database_url=DATABASE_URL
    )
    detail = await registry.get_challenger(
        challenger_id=first["challenger_id"]
    )
    assert detail is not None
    assert detail["current_status"] == "eligible"
    assert detail["source_kind"] == "strategy_candidate"
    assert detail["source_candidate_id"] == candidate_id
    assert detail["config_snapshot"]["research_only"] is True
    assert (
        detail["provenance"]["proposal_policy_version"]
        == "validated-candidate-challenger-v1"
    )
    assert detail["provenance"]["paper_promotion_allowed"] is False
    assert detail["provenance"]["execution_authority"] is False

    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select status
                  from public.strategy_candidates
                 where id = %s
                """,
                (candidate_id,),
            )
            candidate = await cur.fetchone()
            assert candidate is not None
            assert candidate["status"] == "challenger"

            await cur.execute(
                """
                select count(*) as count
                  from public.strategy_versions
                 where source_candidate_id = %s
                """,
                (candidate_id,),
            )
            version_count = await cur.fetchone()
            assert version_count is not None
            assert version_count["count"] == 1

            await cur.execute(
                """
                select count(*) as count
                  from public.challengers
                 where source_candidate_id = %s
                """,
                (candidate_id,),
            )
            challenger_count = await cur.fetchone()
            assert challenger_count is not None
            assert challenger_count["count"] == 1
    finally:
        await conn.close()



def test_pending_advisory_review_is_not_frozen() -> None:
    asyncio.run(_pending_advisory_review_is_not_frozen())


async def _pending_advisory_review_is_not_frozen() -> None:
    assert DATABASE_URL is not None
    source_id = uuid4()
    candidate_id = uuid4()
    owner_user_id = uuid4()

    conn = await AsyncConnection.connect(DATABASE_URL)
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.research_sources (
                  id,
                  owner_user_id,
                  source_type,
                  status,
                  metadata
                )
                values (%s, %s, 'text', 'completed', %s)
                """,
                (
                    source_id,
                    owner_user_id,
                    Jsonb(
                        {
                            "rule_review_state": {
                                "status": "pending",
                            }
                        }
                    ),
                ),
            )
            await cur.execute(
                """
                insert into public.strategy_candidates (
                  id,
                  origin_type,
                  research_source_id,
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
                  %s,
                  'research_source',
                  %s,
                  'CI pending review',
                  'research_rule_spec_v1',
                  %s,
                  '{}'::jsonb,
                  %s,
                  '{}'::jsonb,
                  'validated',
                  %s
                )
                """,
                (
                    candidate_id,
                    source_id,
                    f"research-pending-{candidate_id.hex[:12]}",
                    Jsonb({"research_only": True}),
                    Jsonb(
                        {
                            "final_status": "validated",
                            "challenger_eligibility": {
                                "eligible": True,
                            },
                        }
                    ),
                ),
            )
        await conn.commit()
    finally:
        await conn.close()

    service = PostgresStrategyProposalService(
        database_url=DATABASE_URL
    )
    result = await service.create_next_validated_candidate(
        candidate_id=candidate_id
    )
    assert result is None

def test_ineligible_candidate_is_not_bridged() -> None:
    asyncio.run(_ineligible_candidate_is_not_bridged())


async def _ineligible_candidate_is_not_bridged() -> None:
    assert DATABASE_URL is not None
    candidate_id = uuid4()

    conn = await AsyncConnection.connect(DATABASE_URL)
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.strategy_candidates (
                  id,
                  origin_type,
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
                  %s,
                  'research_source',
                  'CI ineligible',
                  'research_rule_spec_v1',
                  %s,
                  '{}'::jsonb,
                  %s,
                  '{}'::jsonb,
                  'validated',
                  %s
                )
                """,
                (
                    candidate_id,
                    f"research-ineligible-{candidate_id.hex[:12]}",
                    Jsonb({"research_only": True}),
                    Jsonb(
                        {
                            "final_status": "validated",
                            "challenger_eligibility": {
                                "eligible": False,
                            },
                        }
                    ),
                ),
            )
        await conn.commit()
    finally:
        await conn.close()

    service = PostgresStrategyProposalService(
        database_url=DATABASE_URL
    )
    result = await service.create_next_validated_candidate(
        candidate_id=candidate_id
    )
    assert result is None

    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select status
                  from public.strategy_candidates
                 where id = %s
                """,
                (candidate_id,),
            )
            row = await cur.fetchone()
            assert row is not None
            assert row["status"] == "validated"
    finally:
        await conn.close()
