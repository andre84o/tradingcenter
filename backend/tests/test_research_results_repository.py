import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import pytest

from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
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
