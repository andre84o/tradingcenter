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
    analysis_run_id = uuid4()
    evidence_policy_id = uuid4()
    experiment_id = uuid4()
    experiment_id = uuid4()
    experiment_id = uuid4()
    lineage = f"research-ci-{suffix}"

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
                    lineage,
                    Jsonb({"statement": "CI validated candidate"}),
                    Jsonb(
                        {
                            "lineage": lineage,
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
            await cur.execute(
                """
                insert into public.research_experiments (
                  id,
                  candidate_id,
                  name,
                  experiment_type,
                  status,
                  symbol,
                  lineage,
                  strategy_type,
                  mode,
                  evaluation_start,
                  evaluation_end,
                  strategy_version,
                  config_snapshot,
                  completed_at
                )
                values (
                  %s, %s, %s, 'walk_forward', 'completed',
                  'BTC/USD', %s, 'research_rule_spec_v1',
                  'research',
                  '2024-01-01T00:00:00Z',
                  '2024-07-01T00:00:00Z',
                  %s, '{}'::jsonb, now()
                )
                """,
                (
                    experiment_id,
                    candidate_id,
                    f"CI evidence experiment {suffix}",
                    lineage,
                    lineage,
                ),
            )
            await cur.execute(
                """
                insert into public.learning_analysis_runs (
                  id,
                  analyzer_version,
                  analysis_policy_version,
                  feature_registry_version,
                  strategy_version,
                  data_source,
                  lineage,
                  symbol,
                  sample_size,
                  features_tested,
                  comparisons_performed,
                  evidence_quality,
                  config_snapshot,
                  result_json,
                  research_experiment_id
                )
                values (
                  %s,
                  'ci-analyzer-v1',
                  'ci-analysis-policy-v1',
                  'ci-feature-registry-v1',
                  %s,
                  'historical_validation',
                  %s,
                  'BTC/USD',
                  24,
                  1,
                  1,
                  'weak',
                  '{}'::jsonb,
                  '{}'::jsonb,
                  %s
                )
                """,
                (analysis_run_id, lineage, lineage, experiment_id),
            )
            await cur.execute(
                """
                insert into public.learning_evidence_policy_evaluations (
                  id,
                  learning_analysis_run_id,
                  evidence_policy_version,
                  evidence_set_fingerprint,
                  status,
                  lineage,
                  strategy_version,
                  primary_symbol,
                  analysis_run_ids,
                  policy_snapshot,
                  result_json
                )
                values (
                  %s, %s, 'evidence-policy-v1', %s,
                  'EVIDENCE_SUPPORTED', %s, %s, 'BTC/USD',
                  %s, '{}'::jsonb, '{}'::jsonb
                )
                """,
                (
                    evidence_policy_id,
                    analysis_run_id,
                    "a" * 64,
                    lineage,
                    lineage,
                    Jsonb([str(analysis_run_id)]),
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
        == "validated-candidate-challenger-v3"
    )
    assert detail["provenance"]["paper_promotion_allowed"] is False
    assert detail["provenance"]["evidence_policy"]["status"] == (
        "EVIDENCE_SUPPORTED"
    )
    assert detail["source_learning_analysis_run_id"] == analysis_run_id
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



def test_validated_candidate_without_supported_evidence_is_not_bridged() -> None:
    asyncio.run(_validated_candidate_without_supported_evidence())


async def _validated_candidate_without_supported_evidence() -> None:
    assert DATABASE_URL is not None
    source_id = uuid4()
    candidate_id = uuid4()
    owner_user_id = uuid4()
    lineage = f"research-no-evidence-{candidate_id.hex[:12]}"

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
                  %s, 'research_source', %s, 'CI no evidence',
                  'research_rule_spec_v1', %s, '{}'::jsonb, %s,
                  '{}'::jsonb, 'validated', %s
                )
                """,
                (
                    candidate_id,
                    source_id,
                    lineage,
                    Jsonb(
                        {
                            "lineage": lineage,
                            "strategy_type": "research_rule_spec_v1",
                            "research_only": True,
                        }
                    ),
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

            await cur.execute(
                """
                select count(*) as count
                from public.challengers
                where source_candidate_id = %s
                """,
                (candidate_id,),
            )
            count = await cur.fetchone()
            assert count is not None
            assert count["count"] == 0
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



def test_automatic_queue_skips_older_candidate_without_supported_evidence() -> None:
    asyncio.run(_automatic_queue_skips_unsupported_candidate())


async def _automatic_queue_skips_unsupported_candidate() -> None:
    assert DATABASE_URL is not None
    owner_user_id = uuid4()
    old_source_id = uuid4()
    new_source_id = uuid4()
    old_candidate_id = uuid4()
    new_candidate_id = uuid4()
    analysis_run_id = uuid4()
    evidence_policy_id = uuid4()
    experiment_id = uuid4()
    old_lineage = f"research-starved-{old_candidate_id.hex[:12]}"
    new_lineage = f"research-ready-{new_candidate_id.hex[:12]}"

    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            for source_id in (old_source_id, new_source_id):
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

            for (
                candidate_id,
                source_id,
                lineage,
                created_at,
            ) in (
                (
                    old_candidate_id,
                    old_source_id,
                    old_lineage,
                    "2000-01-01T00:00:00Z",
                ),
                (
                    new_candidate_id,
                    new_source_id,
                    new_lineage,
                    "2000-01-02T00:00:00Z",
                ),
            ):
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
                      validation_summary,
                      created_at,
                      updated_at
                    )
                    values (
                      %s,
                      'research_source',
                      %s,
                      %s,
                      'research_rule_spec_v1',
                      %s,
                      '{}'::jsonb,
                      %s,
                      '{}'::jsonb,
                      'validated',
                      %s,
                      %s,
                      %s
                    )
                    """,
                    (
                        candidate_id,
                        source_id,
                        f"CI queue {lineage}",
                        lineage,
                        Jsonb(
                            {
                                "lineage": lineage,
                                "strategy_type": "research_rule_spec_v1",
                                "research_only": True,
                            }
                        ),
                        Jsonb(
                            {
                                "final_status": "validated",
                                "challenger_eligibility": {
                                    "eligible": True,
                                },
                            }
                        ),
                        created_at,
                        created_at,
                    ),
                )

            await cur.execute(
                """
                insert into public.research_experiments (
                  id,
                  candidate_id,
                  name,
                  experiment_type,
                  status,
                  symbol,
                  lineage,
                  strategy_type,
                  mode,
                  evaluation_start,
                  evaluation_end,
                  strategy_version,
                  config_snapshot,
                  completed_at
                )
                values (
                  %s,
                  %s,
                  %s,
                  'walk_forward',
                  'completed',
                  'BTC/USD',
                  %s,
                  'research_rule_spec_v1',
                  'research',
                  '2024-01-01T00:00:00Z',
                  '2024-07-01T00:00:00Z',
                  %s,
                  '{}'::jsonb,
                  now()
                )
                """,
                (
                    experiment_id,
                    new_candidate_id,
                    f"CI queue evidence {new_lineage}",
                    new_lineage,
                    new_lineage,
                ),
            )
            await cur.execute(
                """
                insert into public.research_experiments (
                  id,
                  candidate_id,
                  name,
                  experiment_type,
                  status,
                  symbol,
                  lineage,
                  strategy_type,
                  mode,
                  evaluation_start,
                  evaluation_end,
                  strategy_version,
                  config_snapshot,
                  completed_at
                )
                values (
                  %s,
                  %s,
                  %s,
                  'walk_forward',
                  'completed',
                  'BTC/USD',
                  %s,
                  'research_rule_spec_v1',
                  'research',
                  '2024-01-01T00:00:00Z',
                  '2024-07-01T00:00:00Z',
                  %s,
                  '{}'::jsonb,
                  now()
                )
                """,
                (
                    experiment_id,
                    new_candidate_id,
                    "CI queue starvation evidence",
                    new_lineage,
                    new_lineage,
                ),
            )

            await cur.execute(
                """
                insert into public.learning_analysis_runs (
                  id,
                  analyzer_version,
                  analysis_policy_version,
                  feature_registry_version,
                  strategy_version,
                  data_source,
                  lineage,
                  symbol,
                  sample_size,
                  features_tested,
                  comparisons_performed,
                  evidence_quality,
                  config_snapshot,
                  result_json,
                  research_experiment_id
                )
                values (
                  %s,
                  'ci-analyzer-v1',
                  'ci-analysis-policy-v1',
                  'ci-feature-registry-v1',
                  %s,
                  'historical_validation',
                  %s,
                  'BTC/USD',
                  24,
                  1,
                  1,
                  'weak',
                  '{}'::jsonb,
                  '{}'::jsonb,
                  %s
                )
                """,
                (
                    analysis_run_id,
                    new_lineage,
                    new_lineage,
                    experiment_id,
                ),
            )
            await cur.execute(
                """
                insert into public.learning_evidence_policy_evaluations (
                  id,
                  learning_analysis_run_id,
                  evidence_policy_version,
                  evidence_set_fingerprint,
                  status,
                  lineage,
                  strategy_version,
                  primary_symbol,
                  analysis_run_ids,
                  policy_snapshot,
                  result_json
                )
                values (
                  %s,
                  %s,
                  'evidence-policy-v1',
                  %s,
                  'EVIDENCE_SUPPORTED',
                  %s,
                  %s,
                  'BTC/USD',
                  %s,
                  '{}'::jsonb,
                  '{}'::jsonb
                )
                """,
                (
                    evidence_policy_id,
                    analysis_run_id,
                    "b" * 64,
                    new_lineage,
                    new_lineage,
                    Jsonb([str(analysis_run_id)]),
                ),
            )
        await conn.commit()
    finally:
        await conn.close()

    service = PostgresStrategyProposalService(
        database_url=DATABASE_URL
    )
    result = await service.create_next_validated_candidate()

    assert result is not None
    assert result["created"] is True
    assert result["candidate_id"] == new_candidate_id

    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select id, status
                  from public.strategy_candidates
                 where id = any(%s::uuid[])
                 order by created_at asc
                """,
                ([old_candidate_id, new_candidate_id],),
            )
            rows = await cur.fetchall()
            assert [row["id"] for row in rows] == [
                old_candidate_id,
                new_candidate_id,
            ]
            assert rows[0]["status"] == "validated"
            assert rows[1]["status"] == "challenger"
    finally:
        await conn.close()
