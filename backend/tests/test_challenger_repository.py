import asyncio
import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from psycopg import AsyncConnection

from app.services.challenger_repository import (
    ChallengerRepositoryError,
    PostgresChallengerRepository,
)
from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_challenger_registry_persists_append_only_history() -> None:
    asyncio.run(_exercise_registry())


async def _exercise_registry() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    repository = PostgresChallengerRepository(
        database_url=DATABASE_URL
    )
    research_repository = PostgresResearchResultsRepository(
        database_url=DATABASE_URL
    )

    champion = await repository.create_strategy_version(
        lineage=f"ci-champion-{suffix}",
        version=f"champion-v1-{suffix}",
        strategy_type="trend_pullback_v1",
        config_snapshot={"entry_threshold": "0.60"},
        provenance={"test": True},
    )
    challenger_version = await repository.create_strategy_version(
        lineage=f"ci-challenger-{suffix}",
        version=f"challenger-v2-{suffix}",
        strategy_type="trend_pullback_v1",
        parent_version_id=champion["id"],
        config_snapshot={"entry_threshold": "0.61"},
        provenance={"test": True},
    )
    challenger = await repository.create_challenger(
        strategy_version_id=challenger_version["id"],
        parent_champion_version_id=champion["id"],
        source_kind="manual",
        hypothesis={"reason": "ci"},
        provenance={"test": True},
    )
    await repository.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="validation_started",
        source="research",
    )

    experiment = await research_repository.create_experiment(
        name=f"ci challenger experiment {suffix}",
        experiment_type="walk_forward",
        symbol="BTC/USD",
        lineage=f"ci-challenger-{suffix}",
        strategy_type="trend_pullback_v1",
        mode="research",
        evaluation_start=datetime(2020, 1, 1, tzinfo=timezone.utc),
        evaluation_end=datetime(2021, 1, 1, tzinfo=timezone.utc),
        strategy_version=f"challenger-v2-{suffix}",
        config_snapshot={"test": True},
    )
    await repository.link_research_experiment(
        challenger_id=challenger["id"],
        research_experiment_id=experiment["id"],
        purpose="historical_validation",
    )

    shadow = await repository.create_paper_shadow_run(
        challenger_id=challenger["id"],
        champion_strategy_version_id=champion["id"],
        challenger_strategy_version_id=challenger_version["id"],
        config_snapshot={"mode": "shadow"},
    )
    assert shadow["execution_authority"] is False

    second_shadow = await repository.create_paper_shadow_run(
        challenger_id=challenger["id"],
        champion_strategy_version_id=champion["id"],
        challenger_strategy_version_id=challenger_version["id"],
        config_snapshot={"mode": "shadow", "retry": True},
    )
    assert second_shadow["id"] != shadow["id"]
    assert second_shadow["execution_authority"] is False

    await repository.append_paper_shadow_event(
        paper_shadow_run_id=shadow["id"],
        event_type="started",
    )
    await repository.append_paper_shadow_observation(
        paper_shadow_run_id=shadow["id"],
        observed_at=datetime(2026, 10, 3, tzinfo=timezone.utc),
        symbol="BTC/USD",
        market_regime={"primary_regime": "trend_up"},
        champion_decision={"action": "hold"},
        challenger_decision={"action": "buy"},
        realized_outcome={"return_pct": "0.4"},
        cost_snapshot={"ai_cost_usd": "0"},
    )
    await repository.save_paper_shadow_result(
        paper_shadow_run_id=shadow["id"],
        evaluator_version="shadow-evaluator-v1",
        champion_metrics={"return_pct": "0.1", "trade_count": 1},
        challenger_metrics={"return_pct": "0.4", "trade_count": 1},
        comparison_metrics={"return_delta_pct": "0.3"},
        observation_start=datetime(2026, 10, 3, tzinfo=timezone.utc),
        observation_end=datetime(2026, 10, 4, tzinfo=timezone.utc),
    )

    detail = await repository.get_challenger(
        challenger_id=challenger["id"]
    )
    assert detail is not None
    assert detail["current_status"] == "validating"
    assert detail["linked_experiment_count"] == 1
    assert detail["shadow_run_count"] == 2
    original_shadow = next(
        run
        for run in detail["paper_shadow_runs"]
        if run["id"] == shadow["id"]
    )
    assert original_shadow["execution_authority"] is False
    assert original_shadow["observation_count"] == 1
    assert (
        original_shadow["latest_result"]["comparison_metrics"][
            "return_delta_pct"
        ]
        == "0.3"
    )

    await repository.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="rejected",
        reason_code="shadow_underperformance",
        reason_details={"regime": "trend_down"},
        source="paper_shadow",
    )
    detail = await repository.get_challenger(
        challenger_id=challenger["id"]
    )
    assert detail is not None
    assert detail["current_status"] == "rejected"
    assert detail["events"][-1]["reason_code"] == (
        "shadow_underperformance"
    )

    await repository.record_champion_transition(
        strategy_version_id=champion["id"],
        action="seeded",
        provenance={"test": True},
    )
    history = await repository.list_champion_history(limit=20)
    row = next(
        item
        for item in history
        if item["strategy_version_id"] == champion["id"]
    )
    assert row["action"] == "seeded"

    conn = await AsyncConnection.connect(DATABASE_URL)
    try:
        async with conn.cursor() as cur:
            with pytest.raises(Exception):
                await cur.execute(
                    """
                    update public.challengers
                    set source_kind = 'learning_analysis'
                    where id = %s
                    """,
                    (challenger["id"],),
                )
            await conn.rollback()

            with pytest.raises(Exception):
                await cur.execute(
                    """
                    update public.strategy_versions
                    set version = 'mutated-in-place'
                    where id = %s
                    """,
                    (challenger_version["id"],),
                )
            await conn.rollback()

            with pytest.raises(Exception):
                await cur.execute(
                    """
                    insert into public.paper_shadow_runs (
                      challenger_id,
                      champion_strategy_version_id,
                      challenger_strategy_version_id,
                      execution_authority
                    )
                    values (%s, %s, %s, true)
                    """,
                    (
                        challenger["id"],
                        champion["id"],
                        challenger_version["id"],
                    ),
                )
            await conn.rollback()
    finally:
        await conn.close()


def test_rejected_event_requires_reason_code() -> None:
    asyncio.run(_rejected_event_requires_reason())


async def _rejected_event_requires_reason() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    repository = PostgresChallengerRepository(
        database_url=DATABASE_URL
    )
    version = await repository.create_strategy_version(
        lineage=f"ci-reject-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="trend_pullback_v1",
        config_snapshot={},
    )
    challenger = await repository.create_challenger(
        strategy_version_id=version["id"],
        parent_champion_version_id=None,
        source_kind="manual",
    )
    with pytest.raises(
        ChallengerRepositoryError,
        match="Challenger event persistence failed",
    ):
        await repository.append_challenger_event(
            challenger_id=challenger["id"],
            event_type="rejected",
            source="manual",
        )
