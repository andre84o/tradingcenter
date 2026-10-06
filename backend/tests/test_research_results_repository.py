import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import pytest

from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
    directional_swing_window_record,
    window_record_from_result,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def _result(*, return_pct: str = "2.5") -> dict:
    return {
        "window": {
            "index": 1,
            "train_start": "2020-01-01T00:00:00+00:00",
            "train_end": "2020-12-31T00:00:00+00:00",
            "purge_end": "2021-01-01T00:00:00+00:00",
            "test_start": "2021-01-01T00:00:00+00:00",
            "test_end": "2021-04-01T00:00:00+00:00",
            "embargo_end": "2021-04-08T00:00:00+00:00",
        },
        "strategy": {
            "return_pct": return_pct,
            "max_drawdown_pct": "3.25",
            "trade_count": 3,
            "wins": 2,
            "losses": 1,
            "trade_audit": [
                {"net_pnl_usd": "4"},
                {"net_pnl_usd": "2"},
                {"net_pnl_usd": "-2"},
            ],
        },
        "benchmarks": {
            "buy_and_hold": {
                "return_pct": "1.0",
                "max_drawdown_pct": "5.0",
            },
            "sma_trend": {
                "return_pct": "0.5",
                "max_drawdown_pct": "4.0",
            },
        },
        "regime": {
            "trend_regime": "bull",
            "volatility_regime": "normal",
            "realized_bar_volatility_pct": "1.2",
            "retrospective_only": True,
        },
        "historical_structure_cache": {
            "mode": "require",
            "eligible_snapshots": 10,
            "cache_hits": 10,
            "cache_misses": 0,
        },
        "lookahead_controls": {
            "purge_minutes": 1440,
            "embargo_minutes": 10080,
        },
    }


def test_window_record_extracts_dashboard_metrics() -> None:
    row = window_record_from_result(_result())

    assert row["window_index"] == 1
    assert str(row["strategy_return_pct"]) == "2.5"
    assert str(row["strategy_minus_buy_hold_pct"]) == "1.5"
    assert str(row["strategy_minus_sma_pct"]) == "2.0"
    assert str(row["win_rate_pct"]).startswith("66.666")
    assert str(row["profit_factor"]) == "3"
    assert row["trend_regime"] == "bull"
    assert row["volatility_regime"] == "normal"
    assert row["historical_structure_cache"]["cache_hits"] == 10
    assert row["result"]["lookahead_controls"]["purge_minutes"] == 1440


def test_research_results_migration_has_resume_identity_constraint() -> None:
    migration = Path(
        "postgres/migrations/006_research_experiments.sql"
    ).read_text(encoding="utf-8").lower()

    assert "create table public.research_experiments" in migration
    assert "create table public.research_experiment_windows" in migration
    assert "unique (experiment_id, window_index)" in migration
    assert "on delete cascade" in migration


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_experiment_persistence_and_window_upsert_are_resume_safe() -> None:
    asyncio.run(_exercise_experiment_persistence())


async def _exercise_experiment_persistence() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchResultsRepository(
        database_url=DATABASE_URL
    )
    experiment = await repository.create_experiment(
        name="pytest walk-forward",
        experiment_type="walk_forward",
        symbol="BTC/USD",
        lineage="trend-pullback-v1",
        strategy_type="trend_pullback_v1",
        mode="research",
        evaluation_start=datetime(
            2019, 1, 1, tzinfo=timezone.utc
        ),
        evaluation_end=datetime(
            2026, 7, 1, tzinfo=timezone.utc
        ),
        train_days=365,
        test_days=90,
        purge_minutes=1440,
        embargo_days=7,
        benchmark_interval_minutes=240,
        benchmark_sma_lookback=20,
        structure_cache_mode="require",
        strategy_version="trend-pullback-v1",
        config_snapshot={
            "ai_provider_calls": 0,
            "frozen_strategy": True,
        },
    )
    experiment_id = UUID(str(experiment["id"]))

    try:
        first = await repository.upsert_window(
            experiment_id=experiment_id,
            result=_result(return_pct="2.5"),
        )
        second = await repository.upsert_window(
            experiment_id=experiment_id,
            result=_result(return_pct="3.0"),
        )

        assert first["id"] == second["id"]

        windows = await repository.get_experiment_windows(
            experiment_id=experiment_id
        )
        assert len(windows) == 1
        assert str(windows[0]["strategy_return_pct"]) == "3.0000000000"

        summary = {
            "window_count": 1,
            "strategy": {
                "compound_return_pct": "3.00000000",
                "trade_count": 3,
            },
        }
        completed = await repository.mark_experiment_status(
            experiment_id=experiment_id,
            status="completed",
            summary=summary,
        )
        assert completed is not None
        assert completed["status"] == "completed"
        assert completed["completed_at"] is not None

        detail = await repository.get_experiment(
            experiment_id=experiment_id
        )
        assert detail is not None
        assert detail["window_count"] == 1
        assert detail["summary"]["window_count"] == 1

        listed = await repository.get_experiments(
            lineage="trend-pullback-v1",
            symbol="BTC/USD",
            experiment_type="walk_forward",
            status="completed",
            limit=10,
        )
        assert any(
            row["id"] == experiment_id
            for row in listed
        )
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_experiments
                    where id = %s
                    """,
                    (experiment_id,),
                )



def test_directional_swing_window_record_preserves_full_audit() -> None:
    start = datetime(2026, 4, 1, tzinfo=timezone.utc)
    entry_end = datetime(2026, 5, 1, tzinfo=timezone.utc)
    exit_tail_end = datetime(
        2026,
        5,
        9,
        0,
        2,
        tzinfo=timezone.utc,
    )
    result = {
        "policy_version": (
            "support-resistance-directional-swing-v1.1"
        ),
        "symbol": "BTC/USD",
        "month": "2026-04",
        "synthetic_short": True,
        "return_pct": "1.25",
        "max_drawdown_pct": "0.75",
        "trade_count": 2,
        "wins": 1,
        "losses": 1,
        "win_rate_pct": "50",
        "trades": [
            {"net_pnl_usd": "6"},
            {"net_pnl_usd": "-2"},
        ],
        "setup_rejection_counts": {
            "insufficient_economic_room": 10
        },
    }

    row = directional_swing_window_record(
        result=result,
        evaluation_start=start,
        entry_window_end=entry_end,
        exit_tail_end=exit_tail_end,
    )

    assert row["window_index"] == 1
    assert row["train_start"] == start
    assert row["train_end"] == start
    assert row["test_start"] == start
    assert row["test_end"] == exit_tail_end
    assert row["embargo_end"] == exit_tail_end
    assert str(row["strategy_return_pct"]) == "1.25"
    assert str(row["max_drawdown_pct"]) == "0.75"
    assert str(row["win_rate_pct"]) == "50"
    assert str(row["profit_factor"]) == "3"
    assert row["regime_metadata"]["no_training_window"] is True
    assert row["regime_metadata"]["synthetic_short"] is True
    assert row["result"]["setup_rejection_counts"][
        "insufficient_economic_room"
    ] == 10


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_directional_swing_window_persists_in_existing_research_tables() -> None:
    asyncio.run(_exercise_directional_swing_persistence())


async def _exercise_directional_swing_persistence() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchResultsRepository(
        database_url=DATABASE_URL
    )
    start = datetime(2026, 4, 1, tzinfo=timezone.utc)
    entry_end = datetime(2026, 5, 1, tzinfo=timezone.utc)
    exit_tail_end = datetime(
        2026,
        5,
        9,
        0,
        2,
        tzinfo=timezone.utc,
    )
    experiment = await repository.create_experiment(
        name="pytest directional swing persistence",
        experiment_type="strategy_experiment",
        symbol="BTC/USD",
        lineage="momentum-day",
        strategy_type="directional_swing",
        mode="research",
        evaluation_start=start,
        evaluation_end=exit_tail_end,
        strategy_version=(
            "support-resistance-directional-swing-v1.1"
        ),
        config_snapshot={
            "pytest": True,
            "research_kind": "directional_swing",
        },
    )
    experiment_id = UUID(str(experiment["id"]))

    try:
        result = {
            "policy_version": (
                "support-resistance-directional-swing-v1.1"
            ),
            "symbol": "BTC/USD",
            "month": "2026-04",
            "synthetic_short": True,
            "return_pct": "0.50",
            "max_drawdown_pct": "0.25",
            "trade_count": 1,
            "wins": 1,
            "losses": 0,
            "win_rate_pct": "100",
            "trades": [
                {
                    "direction": "long",
                    "net_pnl_usd": "5",
                    "exit_reason": (
                        "profit_protection_exit"
                    ),
                }
            ],
            "setup_rejection_counts": {
                "insufficient_economic_room": 3
            },
        }
        first = await (
            repository.upsert_directional_swing_window(
                experiment_id=experiment_id,
                result=result,
                evaluation_start=start,
                entry_window_end=entry_end,
                exit_tail_end=exit_tail_end,
            )
        )
        result["return_pct"] = "0.75"
        second = await (
            repository.upsert_directional_swing_window(
                experiment_id=experiment_id,
                result=result,
                evaluation_start=start,
                entry_window_end=entry_end,
                exit_tail_end=exit_tail_end,
            )
        )

        assert first["id"] == second["id"]
        windows = await repository.get_experiment_windows(
            experiment_id=experiment_id
        )
        assert len(windows) == 1
        assert str(windows[0]["strategy_return_pct"]) == (
            "0.7500000000"
        )
        assert windows[0]["result"]["trades"][0][
            "direction"
        ] == "long"
        assert windows[0]["result"][
            "setup_rejection_counts"
        ]["insufficient_economic_room"] == 3
    finally:
        async with repository._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    delete from public.research_experiments
                    where id = %s
                    """,
                    (experiment_id,),
                )
