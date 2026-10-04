from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest

from app.config import Settings
from app.services.replay_take_profit_historical import (
    build_replay_take_profit_historical_plans,
)
from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def _replay_result() -> dict:
    return {
        "analyzer_version": "fixed-entry-counterfactual-replay-v1",
        "lineage": "momentum-day",
        "source_analysis_run_id": (
            "370e5054-0449-4254-b6de-9de6ab82fbf9"
        ),
        "market_data_provider": "kraken",
        "ranking_scope": (
            "loss_only_hypothesis_recovery_not_strategy_selection"
        ),
        "frozen_friction": {
            "fee_bps": "40",
            "slippage_bps": "5",
            "break_even_mfe_pct": "0.85363967",
        },
        "variant_recovery_ranking": [
            {
                "variant_id": "take_profit:t1.50",
                "family": "take_profit_sensitivity",
                "parameters": {
                    "target_multiplier": "1.50",
                    "target_return_pct": "1.28045951",
                },
                "trades_worsened": 0,
                "became_profitable": 6,
                "intrabar_ambiguous_count": 0,
            }
        ],
    }


def test_candidate_free_research_experiment_is_idempotent() -> None:
    asyncio.run(_exercise_candidate_free_idempotency())


async def _exercise_candidate_free_idempotency() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchResultsRepository(
        database_url=DATABASE_URL
    )
    settings = Settings(
        database_backend="postgres",
        database_url=DATABASE_URL,
        research_validation_start_date="2019-01-01",
        research_validation_end_date="2026-07-01",
    )
    plan = build_replay_take_profit_historical_plans(
        replay_run_id=uuid4(),
        replay_result=_replay_result(),
        settings=settings,
        symbols=("BTC/USD",),
    )[1]
    experiment_id = None
    try:
        first, first_created = (
            await repository.create_idempotent_experiment(
                plan=plan
            )
        )
        experiment_id = first["id"]
        second, second_created = (
            await repository.create_idempotent_experiment(
                plan=plan
            )
        )

        assert first_created is True
        assert second_created is False
        assert second["id"] == first["id"]
        assert first["candidate_id"] is None
    finally:
        if experiment_id is not None:
            async with repository._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        delete from public.research_experiments
                        where id = %s
                        """,
                        (experiment_id,),
                    )
