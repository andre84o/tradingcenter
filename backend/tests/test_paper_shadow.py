import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.challenger_repository import (
    PostgresChallengerRepository,
)
from app.services.paper_shadow import (
    PostgresPaperShadowRepository,
    compare_signal_quality,
    evaluate_shadow_signal,
    signal_quality_metrics,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_research_only_strategy_can_be_shadow_evaluated() -> None:
    genome = {
        "lineage": "ci-shadow-rule",
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "rule_spec": {
            "direction": "long",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 1,
                    "feature": "close_price",
                    "operator": "gt",
                    "value": 100,
                }
            ],
            "exit_rules": [],
        },
    }
    intelligence_run = {
        "quant_context": {
            "BTC/USD": {
                "1": {
                    "close_price": "110",
                    "score": "0.2",
                }
            }
        },
        "outputs": [],
        "final_decisions": {
            "decision_engine": "python_agent_strategy_v2",
        },
    }

    signal = evaluate_shadow_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=intelligence_run,
    )

    assert signal["action"] == "BUY"
    assert signal["reference_price_usd"] == "110.00000000"


def test_signal_quality_is_descriptive_only() -> None:
    rows = [
        {
            "forward_return_pct": "5",
            "champion_decision": {"action": "HOLD"},
            "challenger_decision": {"action": "BUY"},
        },
        {
            "forward_return_pct": "-2",
            "champion_decision": {"action": "SELL"},
            "challenger_decision": {"action": "SELL"},
        },
    ]
    champion = signal_quality_metrics(
        rows,
        decision_key="champion_decision",
    )
    challenger = signal_quality_metrics(
        rows,
        decision_key="challenger_decision",
    )
    comparison = compare_signal_quality(
        rows,
        champion_metrics=champion,
        challenger_metrics=challenger,
    )

    assert champion["actionable_signals"] == 1
    assert challenger["actionable_signals"] == 2
    assert challenger["mean_action_quality_pct"] == "3.50000000"
    assert comparison["disagreement_count"] == 1
    assert comparison["descriptive_only"] is True
    assert comparison["promotion_authority"] is False
    assert comparison["automatic_winner_selection"] is False


def test_shadow_run_is_idempotent_and_never_executes() -> None:
    asyncio.run(_exercise_shadow_run())


async def _exercise_shadow_run() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    registry = PostgresChallengerRepository(
        database_url=DATABASE_URL
    )
    shadow = PostgresPaperShadowRepository(
        database_url=DATABASE_URL
    )

    champion = await registry.create_strategy_version(
        lineage=f"ci-shadow-champion-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={
            "lineage": f"ci-shadow-champion-{suffix}",
            "entry_threshold": 0.5,
            "exit_threshold": 0.5,
        },
        provenance={"test": True},
    )
    challenger_version = await registry.create_strategy_version(
        lineage=f"ci-shadow-challenger-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="research_rule_spec_v1",
        config_snapshot={
            "lineage": f"ci-shadow-challenger-{suffix}",
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "rule_spec": {
                "direction": "long",
                "required_features": [],
                "entry_rules": [
                    {
                        "timeframe_minutes": 1,
                        "feature": "close_price",
                        "operator": "gt",
                        "value": 90,
                    }
                ],
                "exit_rules": [],
            },
        },
        provenance={"test": True},
    )
    challenger = await registry.create_challenger(
        strategy_version_id=challenger_version["id"],
        parent_champion_version_id=None,
        source_kind="manual",
        provenance={"test": True},
    )
    await registry.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="validation_passed",
        source="research",
    )
    await registry.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="marked_eligible",
        source="research",
    )

    run = await shadow.start_next_shadow_run(
        champion_strategy_version_id=champion["id"],
        challenger_id=challenger["id"],
        symbols=["BTC/USD"],
        forward_horizon_minutes=1,
        min_observations=1,
    )
    assert run is not None
    assert run["execution_authority"] is False
    assert run["config_snapshot"]["result_semantics"] == (
        "signal_quality_descriptive_only"
    )
    assert run["provenance"]["automatic_promotion"] is False
    assert run["provenance"]["additional_ai_provider_calls"] == 0

    duplicate = await shadow.start_next_shadow_run(
        champion_strategy_version_id=champion["id"],
        challenger_id=challenger["id"],
        symbols=["BTC/USD"],
        forward_horizon_minutes=1,
        min_observations=1,
    )
    assert duplicate is None

    observed_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    intelligence_run_id = uuid4()
    forward_run_id = uuid4()

    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.intelligence_runs (
                  id,
                  exchange,
                  symbols,
                  status,
                  final_decisions,
                  total_ai_cost_usd,
                  started_at,
                  completed_at,
                  quant_context
                )
                values (
                  %s,
                  'kraken',
                  ARRAY['BTC/USD'],
                  'completed',
                  '{}'::jsonb,
                  0,
                  %s,
                  %s,
                  %s
                )
                """,
                (
                    intelligence_run_id,
                    observed_at - timedelta(minutes=1),
                    observed_at,
                    Jsonb(
                        {
                            "BTC/USD": {
                                "1": {
                                    "close_price": "100",
                                    "score": "0.1",
                                }
                            }
                        }
                    ),
                ),
            )
            await cur.execute(
                """
                insert into public.intelligence_runs (
                  id,
                  exchange,
                  symbols,
                  status,
                  final_decisions,
                  total_ai_cost_usd,
                  started_at,
                  completed_at,
                  quant_context
                )
                values (
                  %s,
                  'kraken',
                  ARRAY['BTC/USD'],
                  'completed',
                  '{}'::jsonb,
                  0,
                  %s,
                  %s,
                  %s
                )
                """,
                (
                    forward_run_id,
                    observed_at + timedelta(minutes=1),
                    observed_at + timedelta(minutes=2),
                    Jsonb(
                        {
                            "BTC/USD": {
                                "1": {
                                    "close_price": "105",
                                    "score": "0.2",
                                }
                            }
                        }
                    ),
                ),
            )
        await conn.commit()
    finally:
        await conn.close()

    inserted = await shadow.append_observation_if_new(
        paper_shadow_run_id=run["id"],
        intelligence_run_id=intelligence_run_id,
        observed_at=observed_at,
        symbol="BTC/USD",
        market_regime={"trend_regime": "bull"},
        champion_decision={
            "action": "HOLD",
            "reference_price_usd": "100",
        },
        challenger_decision={
            "action": "BUY",
            "reference_price_usd": "100",
        },
        cost_snapshot={"additional_ai_cost_usd": "0"},
        provenance={
            "execution_authority": False,
            "additional_ai_provider_calls": 0,
        },
    )
    assert inserted is True

    inserted_again = await shadow.append_observation_if_new(
        paper_shadow_run_id=run["id"],
        intelligence_run_id=intelligence_run_id,
        observed_at=observed_at,
        symbol="BTC/USD",
        market_regime={"trend_regime": "bull"},
        champion_decision={
            "action": "HOLD",
            "reference_price_usd": "100",
        },
        challenger_decision={
            "action": "BUY",
            "reference_price_usd": "100",
        },
        cost_snapshot={"additional_ai_cost_usd": "0"},
        provenance={"execution_authority": False},
    )
    assert inserted_again is False

    result = await shadow.build_result_if_ready(
        paper_shadow_run_id=run["id"],
        forward_horizon_minutes=1,
        min_observations=1,
    )
    assert result is not None
    assert (
        result["challenger_metrics"]["mean_action_quality_pct"]
        == "5.00000000"
    )
    assert result["comparison_metrics"]["promotion_authority"] is False
    assert (
        result["comparison_metrics"]["automatic_winner_selection"]
        is False
    )
    assert result["provenance"]["additional_ai_provider_calls"] == 0

    completed = await shadow.complete_run(
        paper_shadow_run_id=run["id"],
        result=result,
    )
    assert completed is True

    detail = await registry.get_challenger(
        challenger_id=challenger["id"]
    )
    assert detail is not None
    assert detail["current_status"] == "shadow_completed"
    assert detail["paper_shadow_runs"][0]["execution_authority"] is False
    assert (
        detail["paper_shadow_runs"][0]["latest_result"][
            "comparison_metrics"
        ]["promotion_authority"]
        is False
    )
