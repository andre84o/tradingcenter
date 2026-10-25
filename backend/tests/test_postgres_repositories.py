import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.ai.providers import ProviderResult
from app.services.agent_replay_repository import (
    PostgresAgentReplayRepository,
)
from app.services.postgres_repositories import (
    PostgresBacktestRepository,
    PostgresColonyRepository,
    PostgresDashboardRepository,
    PostgresHistoricalDataRepository,
    PostgresIntelligenceRepository,
    PostgresMarketDataRepository,
    PostgresQuantRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_postgres_runtime_repositories_round_trip() -> None:
    asyncio.run(_exercise_repositories())


async def _exercise_repositories() -> None:
    assert DATABASE_URL is not None
    market = PostgresMarketDataRepository(
        database_url=DATABASE_URL
    )
    quant = PostgresQuantRepository(
        database_url=DATABASE_URL
    )
    historical = PostgresHistoricalDataRepository(
        database_url=DATABASE_URL
    )
    backtest = PostgresBacktestRepository(
        database_url=DATABASE_URL
    )
    intelligence = PostgresIntelligenceRepository(
        database_url=DATABASE_URL
    )
    colony = PostgresColonyRepository(
        database_url=DATABASE_URL
    )
    dashboard = PostgresDashboardRepository(
        database_url=DATABASE_URL
    )
    replay = PostgresAgentReplayRepository(
        database_url=DATABASE_URL
    )

    now = datetime(2026, 9, 28, 20, 0, tzinfo=timezone.utc)
    candle_time = now - timedelta(minutes=1)

    await market.save_market_data(
        ticker={
            "exchange": "kraken",
            "symbol": "BTC/USD",
            "observed_at": now.isoformat(),
            "last_price": "100",
            "bid_price": "99.5",
            "ask_price": "100.5",
            "volume_24h_base": "10",
            "vwap_24h": "100",
            "low_24h": "95",
            "high_24h": "105",
            "open_24h": "98",
        },
        candles=[
            {
                "exchange": "kraken",
                "symbol": "BTC/USD",
                "interval_minutes": 1,
                "open_time": candle_time.isoformat(),
                "open": "99",
                "high": "101",
                "low": "98",
                "close": "100",
                "vwap": "99.5",
                "volume_base": "3",
                "trade_count": 12,
            }
        ],
        order_book={
            "exchange": "kraken",
            "symbol": "BTC/USD",
            "observed_at": now.isoformat(),
            "best_bid": "99.5",
            "best_ask": "100.5",
            "spread_usd": "1",
            "bid_depth_usd": "1000",
            "ask_depth_usd": "900",
            "imbalance": "0.0526315789",
            "levels": 1,
            "bids": [["99.5", "10"]],
            "asks": [["100.5", "9"]],
        },
    )

    candles = await quant.get_candles(
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=1,
        limit=10,
    )
    assert len(candles) == 1
    assert Decimal(str(candles[0]["close"])) == Decimal("100")

    await historical.upsert_candles(
        [
            {
                "exchange": "kraken",
                "symbol": "BTC/USD",
                "interval_minutes": 1,
                "open_time": (
                    candle_time - timedelta(minutes=1)
                ).isoformat(),
                "open": "97",
                "high": "99",
                "low": "96",
                "close": "98",
                "volume_base": "2",
                "trade_count": 8,
                "source": "test",
            },
            {
                "exchange": "kraken",
                "symbol": "BTC/USD",
                "interval_minutes": 1,
                "open_time": candle_time.isoformat(),
                "open": "90",
                "high": "91",
                "low": "89",
                "close": "90",
                "volume_base": "1",
                "trade_count": 4,
                "source": "test-overlap",
            },
        ]
    )
    chart_candles = await replay.get_candles(
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=1,
        start=candle_time - timedelta(minutes=2),
        end=now,
    )
    assert len(chart_candles) == 2
    assert chart_candles[0]["source_kind"] == "historical"
    assert Decimal(str(chart_candles[0]["close"])) == Decimal("98")
    assert chart_candles[1]["source_kind"] == "live"
    assert Decimal(str(chart_candles[1]["close"])) == Decimal("100")

    order_book = await quant.get_latest_order_book(
        exchange="kraken",
        symbol="BTC/USD",
    )
    assert order_book is not None
    assert Decimal(str(order_book["best_bid"])) == Decimal("99.5")

    await quant.save_snapshot(
        {
            "exchange": "kraken",
            "symbol": "BTC/USD",
            "interval_minutes": 1,
            "calculated_at": now.isoformat(),
            "source_candle_open_time": candle_time.isoformat(),
            "input_candle_count": 40,
            "close_price": "100",
            "rsi_14": "50",
            "macd": "1",
            "macd_signal": "0.5",
            "macd_histogram": "0.5",
            "atr_14": "2",
            "vwap_20": "99",
            "momentum_10_pct": "0.1",
            "volatility_20_pct": "0.2",
            "support_20": "95",
            "resistance_20": "105",
            "order_book_imbalance": "0.05",
            "score": "0.2",
            "bias": "bullish",
            "market_structure_version": "pivot-cluster-v1",
            "support_levels": [
                {
                    "price": "95",
                    "strength": "80",
                }
            ],
            "resistance_levels": [
                {
                    "price": "105",
                    "strength": "75",
                }
            ],
            "nearest_support": "95",
            "nearest_support_strength": "80",
            "nearest_support_distance_pct": "5",
            "nearest_resistance": "105",
            "nearest_resistance_strength": "75",
            "nearest_resistance_distance_pct": "5",
        }
    )
    latest_quant = await quant.get_latest_snapshot(
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=1,
    )
    assert latest_quant is not None

    await historical.upsert_candles(
        [
            {
                "exchange": "kraken",
                "symbol": "BTC/USD",
                "interval_minutes": 15,
                "open_time": candle_time.isoformat(),
                "open": "99",
                "high": "101",
                "low": "98",
                "close": "100",
                "volume_base": "3",
                "trade_count": 12,
                "source": "test",
            }
        ]
    )
    history = await backtest.get_historical_candles_between(
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=15,
        start=candle_time - timedelta(minutes=1),
        end=candle_time + timedelta(minutes=1),
    )
    assert len(history) == 1
    assert history[0]["_vwap_estimated"] is True

    await historical.upsert_market_structure(
        [
            {
                "exchange": "kraken",
                "symbol": "BTC/USD",
                "interval_minutes": 15,
                "source_candle_open_time": candle_time.isoformat(),
                "reference_close_price": "100",
                "atr_14": "2",
                "market_structure_version": "pivot-cluster-v1",
                "history_candles": 120,
                "input_candle_count": 120,
                "levels": [
                    {
                        "kind": "support",
                        "price": "95",
                        "strength": "80",
                    }
                ],
                "level_count": 1,
                "source": "test",
            }
        ]
    )
    structures = await historical.get_market_structure_between(
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=15,
        start=candle_time - timedelta(minutes=1),
        end=candle_time + timedelta(minutes=1),
        market_structure_version="pivot-cluster-v1",
        history_candles=120,
    )
    assert len(structures) == 1
    assert structures[0]["level_count"] == 1

    seed = {
        "lineage": "postgres-ci",
        "trading_style": "day",
        "component_weights": {},
        "timeframe_weights": {},
        "entry_cash_pct": 0.10,
    }
    agents = await colony.ensure_seed_agents(
        seed_genomes=[seed],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    agent = next(
        row for row in agents
        if row["lineage"] == "postgres-ci"
    )
    account = await colony.get_account(agent["id"])
    assert Decimal(str(agent["birth_capital_usd"])) == Decimal("1000")
    assert Decimal(str(account["cash_balance_usd"])) == Decimal("1000")
    assert Decimal(str(agent["genome"]["entry_cash_pct"])) == Decimal("0.1")

    legacy_seed = {
        "lineage": "postgres-ci-legacy-capital",
        "trading_style": "day",
        "component_weights": {},
        "timeframe_weights": {},
    }
    legacy_agents = await colony.ensure_seed_agents(
        seed_genomes=[legacy_seed],
        birth_capital_usd=Decimal("100"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    legacy_agent = next(
        row for row in legacy_agents
        if row["lineage"] == "postgres-ci-legacy-capital"
    )
    legacy_account = await colony.get_account(legacy_agent["id"])
    assert Decimal(str(legacy_agent["birth_capital_usd"])) == Decimal("100")
    assert Decimal(str(legacy_account["cash_balance_usd"])) == Decimal("100")

    upgraded_legacy_seed = {
        **legacy_seed,
        "entry_cash_pct": 0.10,
    }
    refreshed_legacy_agents = await colony.ensure_seed_agents(
        seed_genomes=[upgraded_legacy_seed],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    refreshed_legacy = next(
        row for row in refreshed_legacy_agents
        if row["lineage"] == "postgres-ci-legacy-capital"
    )
    refreshed_legacy_account = await colony.get_account(
        refreshed_legacy["id"]
    )
    assert Decimal(
        str(refreshed_legacy["birth_capital_usd"])
    ) == Decimal("100")
    assert Decimal(
        str(refreshed_legacy["gross_equity_usd"])
    ) == Decimal("100")
    assert Decimal(
        str(refreshed_legacy["net_equity_usd"])
    ) == Decimal("100")
    assert Decimal(
        str(refreshed_legacy["peak_net_equity_usd"])
    ) == Decimal("100")
    assert Decimal(
        str(refreshed_legacy_account["cash_balance_usd"])
    ) == Decimal("100")
    assert "entry_cash_pct" not in (refreshed_legacy["genome"] or {})

    await colony._execute(
        """
        update public.agents
           set gross_equity_usd = %s,
               net_equity_usd = %s,
               peak_net_equity_usd = %s
         where id = %s
        """,
        (
            Decimal("300"),
            Decimal("300"),
            Decimal("300"),
            refreshed_legacy["id"],
        ),
    )
    child_id = await colony.clone_agent(
        parent_id=refreshed_legacy["id"],
        child_genome=refreshed_legacy["genome"],
    )
    assert child_id is not None
    child = await colony.get_agent(child_id)
    child_account = await colony.get_account(child_id)
    assert Decimal(str(child["birth_capital_usd"])) == Decimal("100")
    assert Decimal(str(child_account["cash_balance_usd"])) == Decimal("100")

    colony_net = await colony.get_colony_risk_net_equity(
        risk_date=now.date(),
    )
    assert colony_net >= Decimal("100")

    baseline = await colony.get_or_create_colony_daily_baseline(
        risk_date=now.date(),
        starting_net_equity_usd=colony_net,
    )
    baseline_again = await colony.get_or_create_colony_daily_baseline(
        risk_date=now.date(),
        starting_net_equity_usd=Decimal("999"),
    )
    assert baseline == colony_net
    assert baseline_again == baseline

    exposure = await colony.get_colony_total_exposure_usd(
        exchange="kraken",
    )
    assert exposure == Decimal("0")

    snapshots = await intelligence.get_latest_quant_snapshots(
        exchange="kraken",
        symbols=["BTC/USD"],
        interval_minutes=[1],
    )
    assert Decimal(
        snapshots["BTC/USD"]["1"]["close_price"]
    ) == Decimal("100")
    assert isinstance(
        snapshots["BTC/USD"]["1"]["calculated_at"],
        str,
    )

    run_id = await intelligence.create_run(
        exchange="kraken",
        symbols=["BTC/USD"],
        quant_snapshot_ids=[
            int(snapshots["BTC/USD"]["1"]["id"])
        ],
        quant_context=snapshots,
    )
    provider_result = ProviderResult(
        role="quant",
        provider="test",
        model="test-model",
        text='{"bias":"neutral"}',
        input_tokens=10,
        output_tokens=5,
        cached_tokens=0,
        search_queries=0,
        source_urls=[],
        estimated_cost_usd=Decimal("0.001"),
    )
    await intelligence.record_usage(
        run_id=run_id,
        result=provider_result,
        purpose="ci",
    )
    await intelligence.save_output(
        run_id=run_id,
        result=provider_result,
        parsed_output={"bias": "neutral"},
    )
    cost = await intelligence.complete_run(
        run_id=run_id,
        final_decisions={"BTC/USD": {"action": "hold"}},
    )
    assert cost == Decimal("0.00100000")

    completed = await intelligence.get_latest_completed_run()
    assert completed is not None
    assert str(completed["id"]) == str(run_id)
    assert len(completed["outputs"]) == 1

    overview = await dashboard.get_overview()
    assert overview["summary"]["active_agents"] >= 1
    assert overview["summary"]["total_agents_created"] >= 1
    assert overview["latest_intelligence"] is not None

    dashboard_agent = next(
        row
        for row in overview["agents"]
        if row["lineage"] == "postgres-ci"
    )
    assert int(dashboard_agent["agent_number"]) >= 1
    assert dashboard_agent["born_at"] is not None
    assert "lifecycle_state" in dashboard_agent
    assert "current_drawdown_pct" in dashboard_agent
    assert "risk_multiplier" in dashboard_agent
    assert dashboard_agent["completed_episodes"] >= 0
    assert dashboard_agent["reliable_lifecycle_episodes"] >= 0
    assert "expectancy_r" in dashboard_agent
    assert "expectancy_r_10" in dashboard_agent
    assert "expectancy_r_20" in dashboard_agent
    assert "expectancy_r_40" in dashboard_agent
    # USD per trade on the same episodes; None exactly when R is None.
    for window in ("", "_10", "_20", "_40"):
        assert f"expectancy_usd{window}" in dashboard_agent
        assert (dashboard_agent[f"expectancy_usd{window}"] is None) == (
            dashboard_agent[f"expectancy_r{window}"] is None
        )
    assert "stalled" in dashboard_agent
    assert "last_trade_at" in dashboard_agent
    assert "last_trade_side" in dashboard_agent
    assert isinstance(
        dashboard_agent["lifecycle_history"],
        list,
    )



def test_dead_generation_zero_seed_is_replaced_without_reactivation() -> None:
    asyncio.run(_exercise_dead_seed_recovery())


async def _exercise_dead_seed_recovery() -> None:
    assert DATABASE_URL is not None
    colony = PostgresColonyRepository(
        database_url=DATABASE_URL
    )
    lineage = f"dead-seed-recovery-{uuid4().hex[:12]}"
    seed = {
        "lineage": lineage,
        "trading_style": "day",
        "component_weights": {},
        "timeframe_weights": {},
        "entry_cash_pct": 0.07,
    }

    first_agents = await colony.ensure_seed_agents(
        seed_genomes=[seed],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    original = next(
        row for row in first_agents
        if row["lineage"] == lineage
    )
    original_id = original["id"]

    await colony.mark_agent_dead(
        agent_id=original_id
    )
    dead = await colony.get_agent(original_id)
    assert dead["status"] == "dead"
    assert dead["died_at"] is not None
    original_died_at = dead["died_at"]

    recovered_agents = await colony.ensure_seed_agents(
        seed_genomes=[seed],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    recovered = next(
        row for row in recovered_agents
        if row["lineage"] == lineage
    )

    assert recovered["id"] != original_id
    assert recovered["status"] == "active"
    assert int(recovered["generation"]) == 0
    assert recovered["parent_id"] is None
    assert recovered["execution_role"] == "evolution"
    assert recovered["strategy_version_id"] is None
    assert Decimal(
        str(recovered["birth_capital_usd"])
    ) == Decimal("1000")
    assert Decimal(
        str(recovered["genome"]["entry_cash_pct"])
    ) == Decimal("0.07")

    account = await colony.get_account(
        recovered["id"]
    )
    assert Decimal(
        str(account["cash_balance_usd"])
    ) == Decimal("1000")

    dead_after = await colony.get_agent(original_id)
    assert dead_after["status"] == "dead"
    assert dead_after["died_at"] == original_died_at

    rows = await colony._fetchall(
        """
        select
          id,
          status,
          generation,
          parent_id,
          execution_role,
          strategy_version_id
        from public.agents
        where lineage = %s
          and generation = 0
        order by born_at asc, id asc
        """,
        (lineage,),
    )
    assert len(rows) == 2
    assert sum(
        row["status"] == "dead"
        for row in rows
    ) == 1
    assert sum(
        row["status"] == "active"
        for row in rows
    ) == 1

    repeated_agents = await colony.ensure_seed_agents(
        seed_genomes=[seed],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    repeated = next(
        row for row in repeated_agents
        if row["lineage"] == lineage
    )
    assert repeated["id"] == recovered["id"]

    rows_after_repeat = await colony._fetchall(
        """
        select id
        from public.agents
        where lineage = %s
          and generation = 0
        """,
        (lineage,),
    )
    assert len(rows_after_repeat) == 2
