from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest

from app.services.strategy_candidate_repository import (
    PostgresStrategyCandidateRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_post_trade_candidate_is_draft_and_idempotent() -> None:
    asyncio.run(_exercise_post_trade_candidate())


def test_manual_research_candidate_is_draft_and_idempotent() -> None:
    asyncio.run(_exercise_manual_research_candidate())


async def _exercise_manual_research_candidate() -> None:
    assert DATABASE_URL is not None
    repository = PostgresStrategyCandidateRepository(
        database_url=DATABASE_URL
    )
    fingerprint = uuid4().hex
    first_id = uuid4()
    second_id = uuid4()
    evidence = {
        "schema_version": "manual-research-candidate-design-v1",
        "manual_design_fingerprint": fingerprint,
        "source_candidate_id": str(uuid4()),
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "automatic_validation_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
    }
    hypothesis = {
        "schema_version": "manual-research-candidate-design-v1",
        "rule_family": "resistance_room_gate",
        "threshold_pct": "0.10000000",
    }
    genome = {
        "lineage": "manual-research-test",
        "strategy_type": "research_entry_gate_overlay_v1",
        "research_only": True,
        "base_genome": {
            "lineage": "base",
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "rule_spec": {
                "direction": "long",
                "required_features": [],
                "entry_rules": [],
                "exit_rules": [],
            },
        },
        "entry_gate_overlay": {
            "version": "resistance-room-gate-v1",
            "rule_family": "resistance_room_gate",
            "timeframes": [5, 15, 60],
            "min_distance_pct": 0.10,
            "missing_resistance_policy": "allow",
        },
    }

    first, created = (
        await repository.create_manual_research_candidate(
            candidate_id=first_id,
            design_fingerprint=fingerprint,
            title="Manual resistance-room candidate",
            strategy_type="research_entry_gate_overlay_v1",
            lineage="manual-research-test",
            hypothesis=hypothesis,
            evidence=evidence,
            genome=genome,
        )
    )

    assert created is True
    assert first["id"] == first_id
    assert first["origin_type"] == "manual"
    assert first["status"] == "draft"
    assert first["research_source_id"] is None
    assert (
        first["evidence"]["manual_design_fingerprint"]
        == fingerprint
    )

    second, created_again = (
        await repository.create_manual_research_candidate(
            candidate_id=second_id,
            design_fingerprint=fingerprint,
            title="Duplicate should not be created",
            strategy_type="research_entry_gate_overlay_v1",
            lineage="manual-research-test",
            hypothesis=hypothesis,
            evidence=evidence,
            genome=genome,
        )
    )

    assert created_again is False
    assert second["id"] == first_id
    assert second["status"] == "draft"

    async with repository._connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                delete from public.strategy_candidates
                where id = %s
                """,
                (first_id,),
            )


async def _exercise_post_trade_candidate() -> None:
    assert DATABASE_URL is not None
    repository = PostgresStrategyCandidateRepository(
        database_url=DATABASE_URL
    )
    analysis_run_id = uuid4()
    first_id = uuid4()
    second_id = uuid4()

    hypothesis = {
        "schema_version": "post-trade-candidate-v1",
        "feature": "support_15m_strength",
        "authority_level": "none",
    }
    evidence = {
        "schema_version": "post-trade-candidate-v1",
        "source_analysis_run_id": str(analysis_run_id),
        "provenance": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
        },
    }

    first, created = await repository.create_post_trade_candidate(
        candidate_id=first_id,
        source_analysis_run_id=analysis_run_id,
        title="Post-trade support hypothesis",
        strategy_type=None,
        lineage="trend-pullback-v1",
        hypothesis=hypothesis,
        evidence=evidence,
        genome={},
    )

    assert created is True
    assert first["id"] == first_id
    assert first["origin_type"] == "post_trade"
    assert first["status"] == "draft"
    assert first["research_source_id"] is None
    assert first["genome"] == {}
    assert first["hypothesis"]["authority_level"] == "none"

    second, created_again = await repository.create_post_trade_candidate(
        candidate_id=second_id,
        source_analysis_run_id=analysis_run_id,
        title="Duplicate should not be created",
        strategy_type=None,
        lineage="trend-pullback-v1",
        hypothesis=hypothesis,
        evidence=evidence,
        genome={},
    )

    assert created_again is False
    assert second["id"] == first_id
    assert second["status"] == "draft"
