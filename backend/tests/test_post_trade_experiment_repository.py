from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest

from app.config import Settings
from app.services.post_trade_experiment_policy import (
    build_post_trade_experiment_plans,
)
from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
)
from app.services.strategy_candidate_repository import (
    PostgresStrategyCandidateRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_idempotent_experiment_creation_and_variant_identity() -> None:
    asyncio.run(_exercise_idempotent_experiment_creation())


async def _exercise_idempotent_experiment_creation() -> None:
    assert DATABASE_URL is not None
    candidate_repository = PostgresStrategyCandidateRepository(
        database_url=DATABASE_URL
    )
    research_repository = PostgresResearchResultsRepository(
        database_url=DATABASE_URL
    )
    analysis_run_id = uuid4()
    candidate_id = uuid4()

    candidate, created = (
        await candidate_repository.create_post_trade_candidate(
            candidate_id=candidate_id,
            source_analysis_run_id=analysis_run_id,
            title="pytest support hypothesis",
            strategy_type=None,
            lineage="trend-pullback-v1",
            hypothesis={
                "hypothesis_type": "feature_direction",
                "feature": "support_15m_strength",
                "direction": "higher_in_wins",
                "authority_level": "none",
                "suggested_experiment": {
                    "parameter": (
                        "trend_pullback.min_support_strength"
                    ),
                },
            },
            evidence={
                "source_analysis_run_id": str(analysis_run_id),
                "symbol": "BTC/USD",
                "data_source": "paper",
            },
            genome={},
        )
    )
    assert created is True

    settings = Settings(
        database_backend="postgres",
        database_url=DATABASE_URL,
        research_validation_start_date="2019-01-01",
        research_validation_end_date="2026-07-01",
    )
    plans = build_post_trade_experiment_plans(
        candidate=candidate,
        settings=settings,
    )
    baseline_plan = next(
        plan
        for plan in plans
        if plan["variant_value"] == "70"
    )
    higher_plan = next(
        plan
        for plan in plans
        if plan["variant_value"] == "75"
    )

    created_ids = []
    try:
        first, first_created = (
            await research_repository.create_idempotent_experiment(
                plan=baseline_plan
            )
        )
        created_ids.append(first["id"])
        second, second_created = (
            await research_repository.create_idempotent_experiment(
                plan=baseline_plan
            )
        )

        assert first_created is True
        assert second_created is False
        assert second["id"] == first["id"]
        assert first["candidate_id"] == candidate_id
        assert first["status"] == "running"
        assert (
            first["config_snapshot"]["experiment_fingerprint"]
            == baseline_plan["experiment_fingerprint"]
        )

        variant, variant_created = (
            await research_repository.create_idempotent_experiment(
                plan=higher_plan
            )
        )
        created_ids.append(variant["id"])
        assert variant_created is True
        assert variant["id"] != first["id"]
        assert (
            variant["config_snapshot"]["variant_value"]
            == "75"
        )
    finally:
        async with research_repository._connection() as conn:
            async with conn.cursor() as cur:
                if created_ids:
                    await cur.execute(
                        """
                        delete from public.research_experiments
                        where id = any(%s)
                        """,
                        (created_ids,),
                    )
                await cur.execute(
                    """
                    delete from public.strategy_candidates
                    where id = %s
                    """,
                    (candidate_id,),
                )
