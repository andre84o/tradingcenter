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
