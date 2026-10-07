import asyncio
from pathlib import Path
from uuid import UUID

import pytest

from app.services.historical_validation_adapter import (
    HistoricalValidationAdapterError,
    normalize_historical_validation_observations,
    run_historical_validation_adapter,
)


EXPERIMENT_ID = UUID("11111111-1111-1111-1111-111111111111")


def _experiment(*, status: str = "completed") -> dict:
    return {
        "id": EXPERIMENT_ID,
        "name": "trend-pullback validation",
        "status": status,
        "symbol": "BTC/USD",
        "lineage": "trend-pullback-v1",
        "strategy_version": "trend-pullback-v1",
        "config_snapshot": {
            "genome": {
                "lineage": "trend-pullback-v1",
                "strategy_type": "trend_pullback_v1",
            }
        },
    }


def _trade(
    *,
    pnl: str,
    score: str,
    entry_time: str,
    exit_time: str,
) -> dict:
    return {
        "entry_time": entry_time,
        "exit_time": exit_time,
        "entry_fill_price_usd": "100",
        "entry_market_price_usd": "99.9",
        "exit_fill_price_usd": "102",
        "quantity": "2",
        "net_pnl_usd": pnl,
        "holding_minutes": 60,
        "entry_score": score,
        "entry_quant_score": "0.33",
        "entry_timeframe_scores": {
            "1": "0.11",
            "5": "0.22",
            "15": "0.44",
            "60": "0.55",
        },
        "entry_market_regime": {
            "primary_regime": "trend_up",
            "volatility_state": "low",
        },
        "entry_strategy_snapshot": {
            "strategy_type": "trend_pullback_v1",
            "quality_score": score,
            "higher_timeframe_scores": {
                "240": "0.2",
                "1440": "0.1",
            },
            "supports": {
                "15": {
                    "strength": "80",
                    "distance_pct": "0.4",
                },
                "60": {
                    "strength": "75",
                    "distance_pct": "0.7",
                },
            },
            "room_to_resistance_pct": {
                "5": "2.0",
                "15": "2.0",
            },
            "confirmation_count": 4,
        },
        "path_metrics": {
            "mfe_pct": "3.1",
            "mae_pct": "0.8",
        },
        "exit_reason": "signal_exit",
    }


def _windows() -> list[dict]:
    return [
        {
            "id": 10,
            "window_index": 1,
            "trend_regime": "bull",
            "volatility_regime": "normal",
            "result": {
                "strategy": {
                    "trade_audit": [
                        _trade(
                            pnl="4",
                            score="0.8",
                            entry_time=(
                                "2021-01-10T00:00:00+00:00"
                            ),
                            exit_time=(
                                "2021-01-10T01:00:00+00:00"
                            ),
                        )
                    ]
                }
            },
        },
        {
            "id": 11,
            "window_index": 2,
            "trend_regime": "range",
            "volatility_regime": "high",
            "result": {
                "strategy": {
                    "trade_audit": [
                        _trade(
                            pnl="-2",
                            score="0.4",
                            entry_time=(
                                "2021-04-10T00:00:00+00:00"
                            ),
                            exit_time=(
                                "2021-04-10T01:00:00+00:00"
                            ),
                        )
                    ]
                }
            },
        },
    ]


def test_normalizer_maps_trade_audit_to_learning_observations() -> None:
    normalized = normalize_historical_validation_observations(
        experiment=_experiment(),
        windows=_windows(),
    )

    assert normalized["windows_read"] == 2
    assert normalized["trade_records_seen"] == 2
    assert normalized["trade_records_normalized"] == 2
    assert normalized["trade_records_skipped"] == 0

    winner, loser = normalized["observations"]
    assert winner["outcome"] == "win"
    assert loser["outcome"] == "loss"
    assert winner["window_index"] == 1
    assert loser["analysis_partition"] == "window:2"
    assert winner["mfe_pct"] == "3.1"
    assert winner["mae_pct"] == "0.8"
    assert winner["entry_strategy_score"] == "0.8"
    assert winner["strategy_version"] == "trend-pullback-v1"
    assert (
        winner["entry_strategy_snapshot"]["components"]["quant"]
        == "0.33"
    )
    assert (
        winner["entry_strategy_snapshot"]["timeframe_scores"]["15"]
        == "0.44"
    )
    assert (
        winner["entry_market_regime"]["primary_regime"]
        == "trend_up"
    )
    assert (
        loser["entry_market_regime"]["volatility_state"]
        == "low"
    )
    assert (
        winner["validation_window_regime"]["trend_regime"]
        == "bull"
    )
    assert (
        loser["validation_window_regime"][
            "volatility_regime"
        ]
        == "high"
    )
    assert winner["net_return_pct"] == "2.00"


def test_normalizer_maps_directional_swing_trades() -> None:
    experiment = _experiment()
    experiment["lineage"] = "momentum-day"
    experiment["strategy_version"] = (
        "support-resistance-directional-swing-v1.1"
    )

    windows = [
        {
            "id": 21,
            "window_index": 1,
            "result": {
                "trades": [
                    {
                        "opened_at": "2026-04-10T00:00:00+00:00",
                        "closed_at": "2026-04-10T02:00:00+00:00",
                        "entry_fill_price_usd": "100",
                        "entry_market_price_usd": "99.9",
                        "quantity": "2",
                        "net_pnl_usd": "4",
                        "net_return_pct": "2",
                        "holding_minutes": "120",
                        "exit_reason": "profit_protection_exit",
                        "setup": {
                            "setup_score": 5,
                            "confirmation_count": 4,
                        },
                    },
                    {
                        "opened_at": "2026-04-12T00:00:00+00:00",
                        "closed_at": "2026-04-12T01:00:00+00:00",
                        "entry_fill_price_usd": "100",
                        "entry_market_price_usd": "100.1",
                        "quantity": "2",
                        "net_pnl_usd": "-2",
                        "net_return_pct": "-1",
                        "holding_minutes": "60",
                        "exit_reason": "structural_stop_exit",
                        "setup": {
                            "setup_score": 3,
                            "confirmation_count": 3,
                        },
                    },
                ]
            },
        }
    ]

    normalized = normalize_historical_validation_observations(
        experiment=experiment,
        windows=windows,
    )

    assert normalized["windows_read"] == 1
    assert normalized["trade_records_seen"] == 2
    assert normalized["trade_records_normalized"] == 2
    assert normalized["trade_records_skipped"] == 0
    winner, loser = normalized["observations"]
    assert winner["outcome"] == "win"
    assert loser["outcome"] == "loss"
    assert winner["opened_at"] == "2026-04-10T00:00:00+00:00"
    assert winner["closed_at"] == "2026-04-10T02:00:00+00:00"
    assert winner["entry_strategy_score"] == 5
    assert winner["entry_strategy_snapshot"]["confirmation_count"] == 4


def test_normalizer_blocks_non_completed_experiment() -> None:
    with pytest.raises(
        HistoricalValidationAdapterError,
        match="requires a completed",
    ):
        normalize_historical_validation_observations(
            experiment=_experiment(status="running"),
            windows=_windows(),
        )


class _ResearchRepository:
    def __init__(self, *, status: str = "completed") -> None:
        self.experiment = _experiment(status=status)
        self.windows_requested = False

    async def get_experiment(self, *, experiment_id: UUID) -> dict:
        assert experiment_id == EXPERIMENT_ID
        return self.experiment

    async def get_experiment_windows(
        self,
        *,
        experiment_id: UUID,
    ) -> list[dict]:
        assert experiment_id == EXPERIMENT_ID
        self.windows_requested = True
        return _windows()


class _LearningRepository:
    def __init__(self, *, existing_run_id: str | None = None) -> None:
        self.existing_run_id = existing_run_id
        self.saved = 0

    async def get_research_analysis_run_id(self, **kwargs) -> str | None:
        assert kwargs["research_experiment_id"] == EXPERIMENT_ID
        return self.existing_run_id

    async def save_analysis_run_with_status(self, **kwargs):
        self.saved += 1
        assert kwargs["research_experiment_id"] == EXPERIMENT_ID
        assert (
            kwargs["result"]["data_source"]
            == "historical_validation"
        )
        return "22222222-2222-2222-2222-222222222222", True


def test_adapter_analyzes_completed_experiment() -> None:
    research = _ResearchRepository()
    learning = _LearningRepository()

    result = asyncio.run(
        run_historical_validation_adapter(
            experiment_id=EXPERIMENT_ID,
            research_repository=research,
            learning_repository=learning,
        )
    )

    assert result["adapter_status"] == "created"
    assert result["data_source"] == "historical_validation"
    assert result["sample_size"] == 2
    assert result["winner_count"] == 1
    assert result["loser_count"] == 1
    assert result["windows_observed"] == 2
    assert learning.saved == 1


def test_adapter_skips_existing_analysis_before_reading_windows() -> None:
    research = _ResearchRepository()
    learning = _LearningRepository(
        existing_run_id=(
            "33333333-3333-3333-3333-333333333333"
        )
    )

    result = asyncio.run(
        run_historical_validation_adapter(
            experiment_id=EXPERIMENT_ID,
            research_repository=research,
            learning_repository=learning,
        )
    )

    assert result["adapter_status"] == "skipped_existing"
    assert result["run_id"].startswith("33333333")
    assert research.windows_requested is False
    assert learning.saved == 0


def test_adapter_migration_enforces_provenance_and_identity() -> None:
    migration = Path(
        "postgres/migrations/022_historical_validation_adapter.sql"
    ).read_text(encoding="utf-8").lower()

    assert "research_experiment_id uuid" in migration
    assert "data_source <> 'historical_validation'" in migration
    assert "research_experiment_id is not null" in migration
    assert "learning_analysis_runs_research_identity_uk" in migration
    assert "on delete restrict" in migration
