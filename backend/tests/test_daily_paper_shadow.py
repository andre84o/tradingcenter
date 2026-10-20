"""Daily PAPER Shadow for daily strategies (decision 2026-10-20).

A challenger whose every required timeframe is daily or longer is shadowed
on one observation per symbol per UTC day, scored on the 24-hour forward
return, with floors of 60 observations and 10 actionable signals per side.
The default Shadow (every 15-minute Intelligence run, 4-hour horizon, 192 /
24) is unchanged for every other challenger.
"""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest

from app.services.challenger_repository import PostgresChallengerRepository
from app.services.paper_shadow import (
    PostgresPaperShadowRepository,
    daily_shadow_profile,
    observation_bucket,
)
from app.services.promotion_gate import (
    evaluate_promotion_policy,
    promotion_policy_snapshot,
    shadow_floors,
)
from tests.test_challenger_eligibility_v2 import _trend_v3
from tests.test_paper_research_max_hold import _trend_v3_genome
from tests.test_promotion_gate_risk_adjusted import _eligibility, _historical

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
DAILY = "paper-shadow-daily-v1"


def test_daily_profile_only_for_daily_genomes():
    assert daily_shadow_profile(_trend_v3_genome()) == {
        "shadow_policy_version": DAILY,
        "observation_interval_minutes": 1440,
        "observation_offset_minutes": 60,
        "forward_horizon_minutes": 1440,
        "min_observations": 60,
        "min_actionable_signals_per_side": 10,
        "challenger_timeframes": [1440],
    }
    intraday = {
        **_trend_v3_genome(),
        "rule_spec": {
            **_trend_v3_genome()["rule_spec"],
            "entry_rules": [
                *_trend_v3_genome()["rule_spec"]["entry_rules"],
                {
                    "timeframe_minutes": 240,
                    "feature": "higher_low",
                    "operator": "eq",
                    "value": True,
                },
            ],
        },
    }
    assert daily_shadow_profile(intraday) is None
    assert daily_shadow_profile({"strategy_type": "weighted_signal_v1"}) is None
    assert daily_shadow_profile({}) is None


def test_one_bucket_per_utc_day_from_one_oclock():
    config = daily_shadow_profile(_trend_v3_genome())
    day = datetime(2026, 10, 20, tzinfo=UTC)

    def bucket(hour, minute=0, days=0):
        return observation_bucket(
            config, day + timedelta(days=days, hours=hour, minutes=minute)
        )

    assert bucket(1) == (day + timedelta(hours=1), day + timedelta(days=1, hours=1))
    assert bucket(23, 59) == bucket(1)
    # 00:30 still belongs to the previous day's bucket.
    assert bucket(0, 30, days=1) == bucket(1)
    assert bucket(1, days=1)[0] == day + timedelta(days=1, hours=1)
    assert observation_bucket({"forward_horizon_minutes": 240}, day) is None


def test_gate_uses_the_runs_frozen_floors():
    daily_config = {"shadow_policy_version": DAILY}
    assert shadow_floors(daily_config) == {
        "shadow_policy_version": DAILY,
        "min_observations": 60,
        "min_actionable_signals_per_side": 10,
    }
    assert shadow_floors({"shadow_policy_version": "paper-shadow-v1"})[
        "min_observations"
    ] == 192
    assert shadow_floors(None)["min_actionable_signals_per_side"] == 24

    champion = {
        "observation_count": 60,
        "actionable_signals": 12,
        "mean_action_quality_pct": "0.20",
        "positive_action_rate_pct": "52",
    }
    challenger = {
        "observation_count": 60,
        "actionable_signals": 40,
        "mean_action_quality_pct": "0.80",
        "positive_action_rate_pct": "60",
    }
    comparison = {
        "observation_count": 60,
        "mean_action_quality_delta_pct": "0.60",
        "positive_action_rate_delta_pct": "8",
    }
    historical = _historical(_eligibility(_trend_v3()))

    def evaluate(config):
        return evaluate_promotion_policy(
            champion_metrics=champion,
            challenger_metrics=challenger,
            comparison_metrics=comparison,
            historical_evidence=historical,
            evidence_policy={"status": "EVIDENCE_SUPPORTED"},
            shadow_config=config,
        )

    daily = evaluate(daily_config)
    assert daily["decision"] == "PROMOTED"
    assert daily["checks"]["shadow_floors"]["min_observations"] == 60
    # The same evidence under the default Shadow is too thin.
    default = evaluate({"shadow_policy_version": "paper-shadow-v1"})
    assert default["decision"] == "DEFERRED"
    assert set(default["reason_codes"]) == {
        "insufficient_observations",
        "insufficient_actionable_signals",
    }
    thin = evaluate_promotion_policy(
        champion_metrics={**champion, "actionable_signals": 9},
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=historical,
        evidence_policy={"status": "EVIDENCE_SUPPORTED"},
        shadow_config=daily_config,
    )
    assert thin["decision"] == "DEFERRED"
    assert thin["next_evaluation_condition"]["conditions"][0][
        "requirements"
    ] == {
        "observation_count_gte": 60,
        "champion_actionable_gte": 10,
        "challenger_actionable_gte": 10,
    }


def test_policy_snapshot_records_the_daily_floors():
    snapshot = promotion_policy_snapshot()

    assert snapshot["min_observations"] == 192
    assert snapshot["daily_shadow_floors"] == {
        "shadow_policy_version": DAILY,
        "forward_horizon_minutes": 1440,
        "observation_interval_minutes": 1440,
        "min_observations": 60,
        "min_actionable_signals_per_side": 10,
        "authority": "operator_decision_2026_10_20",
    }


# --- Run start and observation buckets against PostgreSQL --------------------


@pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not configured"
)
def test_daily_challenger_gets_a_daily_run_and_one_observation_per_day():
    asyncio.run(_exercise_daily_run())


async def _exercise_daily_run() -> None:
    suffix = uuid4().hex[:10]
    registry = PostgresChallengerRepository(database_url=DATABASE_URL)
    shadow = PostgresPaperShadowRepository(database_url=DATABASE_URL)
    champion = await registry.create_strategy_version(
        lineage=f"ci-daily-shadow-champion-{suffix}",
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot={"lineage": f"ci-daily-shadow-champion-{suffix}"},
        provenance={"test": True},
    )
    genome = {**_trend_v3_genome(), "lineage": f"ci-daily-shadow-{suffix}"}
    version = await registry.create_strategy_version(
        lineage=genome["lineage"],
        version=f"v3-{suffix}",
        strategy_type="research_rule_spec_v1",
        config_snapshot=genome,
        provenance={"test": True},
    )
    challenger = await registry.create_challenger(
        strategy_version_id=version["id"],
        parent_champion_version_id=None,
        source_kind="manual",
        provenance={"test": True},
    )
    for event in ("validation_passed", "marked_eligible"):
        await registry.append_challenger_event(
            challenger_id=challenger["id"], event_type=event, source="research"
        )

    run = await shadow.start_next_shadow_run(
        champion_strategy_version_id=champion["id"],
        challenger_id=challenger["id"],
        symbols=["BTC/USD"],
        forward_horizon_minutes=240,
        min_observations=192,
    )
    config = run["config_snapshot"]
    assert config["shadow_policy_version"] == DAILY
    assert config["forward_horizon_minutes"] == 1440
    assert config["min_observations"] == 60
    assert config["base_min_observations"] == 60
    assert config["observation_interval_minutes"] == 1440

    day = datetime.now(UTC).replace(
        hour=0, minute=0, second=0, microsecond=0
    ) - timedelta(days=3)

    async def observe(at: datetime) -> bool:
        intelligence_run_id = uuid4()
        async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
            await conn.execute(
                """
                insert into public.intelligence_runs (
                  id, exchange, symbols, status, final_decisions,
                  total_ai_cost_usd, started_at, completed_at, quant_context
                )
                values (%s, 'kraken', ARRAY['BTC/USD'], 'completed',
                        '{}'::jsonb, 0, %s, %s, '{}'::jsonb)
                """,
                (intelligence_run_id, at - timedelta(minutes=1), at),
            )
        return await shadow.append_observation_if_new(
            paper_shadow_run_id=run["id"],
            intelligence_run_id=intelligence_run_id,
            observed_at=at,
            bucket=observation_bucket(config, at),
            symbol="BTC/USD",
            market_regime={},
            champion_decision={"action": "HOLD"},
            challenger_decision={"action": "BUY"},
            cost_snapshot={},
            provenance={"test": True},
        )

    assert await observe(day + timedelta(hours=1, minutes=5)) is True
    assert await observe(day + timedelta(hours=1, minutes=20)) is False
    assert await observe(day + timedelta(hours=23)) is False
    assert await observe(day + timedelta(days=1, hours=0, minutes=50)) is False
    assert await observe(day + timedelta(days=1, hours=1, minutes=5)) is True
