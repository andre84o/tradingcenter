from decimal import Decimal

import pytest

from app.services.knowledge_bank import (
    INSUFFICIENT,
    OBSERVED,
)
from app.services.knowledge_historical_validation import (
    PROJECTOR_NAME,
    PROJECTOR_VERSION,
    SOURCE_KIND,
    build_historical_validation_items,
    historical_validation_source_fingerprint,
)


def _experiment(**overrides):
    row = {
        "id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        "candidate_id": "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
        "name": "trend pullback ETH walk-forward",
        "experiment_type": "walk_forward",
        "status": "completed",
        "symbol": "ETH/USD",
        "lineage": "trend-pullback-v1",
        "strategy_type": "trend_pullback_v1",
        "mode": "research",
        "evaluation_start": "2026-01-01T00:00:00+00:00",
        "evaluation_end": "2026-06-01T00:00:00+00:00",
        "train_days": 60,
        "test_days": 14,
        "purge_minutes": 240,
        "embargo_days": 1,
        "benchmark_interval_minutes": 15,
        "benchmark_sma_lookback": 50,
        "structure_cache_mode": "prefer",
        "strategy_version": "trend-pullback-v1",
        "config_snapshot": {
            "execution_protocol": {
                "evaluation_interval_minutes": 15,
            },
            "experiment_fingerprint": "e" * 64,
        },
        "summary": {
            "methodology": {
                "window_order": "strictly_chronological",
                "test_windows_overlap": False,
            },
            "strategy": {
                "mean_return_pct": "0.10",
            },
            "paired_deltas": {
                "strategy_minus_buy_and_hold_mean_pct": "0.05",
            },
        },
        "error_metadata": {},
        "started_at": "2026-06-01T00:00:00+00:00",
        "completed_at": "2026-06-01T01:00:00+00:00",
    }
    row.update(overrides)
    return row


def _window(
    index: int,
    *,
    strategy_return_pct: str,
    trend_regime: str,
    volatility_regime: str,
    trade_count: int,
    wins: int,
    losses: int,
    strategy_minus_buy_hold_pct: str,
    strategy_minus_sma_pct: str,
):
    return {
        "id": index,
        "experiment_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        "window_index": index,
        "train_start": f"2026-0{index}-01T00:00:00+00:00",
        "train_end": f"2026-0{index}-20T00:00:00+00:00",
        "test_start": f"2026-0{index}-21T00:00:00+00:00",
        "test_end": f"2026-0{index}-28T00:00:00+00:00",
        "embargo_end": f"2026-0{index}-29T00:00:00+00:00",
        "strategy_return_pct": Decimal(strategy_return_pct),
        "max_drawdown_pct": Decimal("2.5") + Decimal(index),
        "trade_count": trade_count,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": None,
        "profit_factor": None,
        "buy_hold_return_pct": Decimal("0.25"),
        "buy_hold_max_drawdown_pct": Decimal("3"),
        "sma_return_pct": Decimal("0.10"),
        "sma_max_drawdown_pct": Decimal("2"),
        "strategy_minus_buy_hold_pct": Decimal(
            strategy_minus_buy_hold_pct
        ),
        "strategy_minus_sma_pct": Decimal(
            strategy_minus_sma_pct
        ),
        "trend_regime": trend_regime,
        "volatility_regime": volatility_regime,
        "realized_bar_volatility_pct": Decimal("1.5"),
        "historical_structure_cache": {},
        "regime_metadata": {},
        "result": {"window": {"index": index}},
    }


def test_completed_experiment_projects_aggregate_and_regimes() -> None:
    windows = [
        _window(
            1,
            strategy_return_pct="1.0",
            trend_regime="bull",
            volatility_regime="high",
            trade_count=10,
            wins=6,
            losses=4,
            strategy_minus_buy_hold_pct="0.75",
            strategy_minus_sma_pct="0.90",
        ),
        _window(
            2,
            strategy_return_pct="-0.5",
            trend_regime="bull",
            volatility_regime="high",
            trade_count=8,
            wins=3,
            losses=5,
            strategy_minus_buy_hold_pct="-0.75",
            strategy_minus_sma_pct="-0.60",
        ),
        _window(
            3,
            strategy_return_pct="-1.0",
            trend_regime="bear",
            volatility_regime="normal",
            trade_count=6,
            wins=2,
            losses=4,
            strategy_minus_buy_hold_pct="-1.25",
            strategy_minus_sma_pct="-1.10",
        ),
    ]

    source_fingerprint, run_key, items = (
        build_historical_validation_items(
            experiment=_experiment(),
            windows=windows,
        )
    )

    assert len(source_fingerprint) == 64
    assert len(run_key) == 64
    assert len(items) == 3

    aggregate = items[0]
    assert aggregate["projector_name"] == PROJECTOR_NAME
    assert aggregate["projector_version"] == PROJECTOR_VERSION
    assert aggregate["source_kind"] == SOURCE_KIND
    assert aggregate["knowledge_type"] == (
        "STRATEGY_HISTORICAL_VALIDATION"
    )
    assert aggregate["evidence_state"] == OBSERVED
    assert aggregate["evidence_type"] == "historical_validation"
    assert aggregate["effect_direction"] == "mixed"
    assert aggregate["evidence_quality"] == "unknown"
    assert aggregate["sample_size"] == 24
    assert aggregate["symbol_scope"] == ["ETH/USD"]
    assert aggregate["timeframe_scope"] == ["15m"]
    assert aggregate["regime_scope"] == []
    assert aggregate["metrics"]["window_count"] == 3
    assert aggregate["metrics"]["positive_windows"] == 1
    assert aggregate["metrics"]["negative_windows"] == 2
    assert aggregate["metrics"]["wins"] == 11
    assert aggregate["metrics"]["losses"] == 13

    regime_items = {
        tuple(item["regime_scope"]): item
        for item in items[1:]
    }
    bull = regime_items[
        ("trend:bull", "volatility:high")
    ]
    assert bull["effect_direction"] == "mixed"
    assert bull["sample_size"] == 18
    assert bull["metrics"]["window_count"] == 2

    bear = regime_items[
        ("trend:bear", "volatility:normal")
    ]
    assert bear["effect_direction"] == "negative"
    assert bear["sample_size"] == 6


def test_completed_experiment_without_windows_is_insufficient() -> None:
    _, _, items = build_historical_validation_items(
        experiment=_experiment(),
        windows=[],
    )

    assert len(items) == 1
    item = items[0]
    assert item["evidence_state"] == INSUFFICIENT
    assert item["effect_direction"] == "unknown"
    assert item["evidence_quality"] == "insufficient"
    assert item["sample_size"] == 0
    assert item["metrics"]["window_count"] == 0
    assert item["evidence_period_start"] == (
        "2026-01-01T00:00:00+00:00"
    )
    assert item["evidence_period_end"] == (
        "2026-06-01T00:00:00+00:00"
    )


def test_non_completed_experiment_fails_closed() -> None:
    with pytest.raises(
        ValueError,
        match="completed research experiment",
    ):
        build_historical_validation_items(
            experiment=_experiment(status="running"),
            windows=[],
        )


def test_source_fingerprint_is_window_order_independent() -> None:
    first = _window(
        1,
        strategy_return_pct="1",
        trend_regime="bull",
        volatility_regime="normal",
        trade_count=2,
        wins=2,
        losses=0,
        strategy_minus_buy_hold_pct="0.5",
        strategy_minus_sma_pct="0.4",
    )
    second = _window(
        2,
        strategy_return_pct="-1",
        trend_regime="bear",
        volatility_regime="high",
        trade_count=2,
        wins=0,
        losses=2,
        strategy_minus_buy_hold_pct="-0.5",
        strategy_minus_sma_pct="-0.4",
    )

    fp_a = historical_validation_source_fingerprint(
        experiment=_experiment(),
        windows=[first, second],
    )
    fp_b = historical_validation_source_fingerprint(
        experiment=_experiment(),
        windows=[second, first],
    )

    assert fp_a == fp_b


def test_explicit_evidence_quality_is_preserved() -> None:
    experiment = _experiment(
        summary={
            "evidence_quality": "medium",
        }
    )
    windows = [
        _window(
            1,
            strategy_return_pct="0.5",
            trend_regime="bull",
            volatility_regime="normal",
            trade_count=4,
            wins=3,
            losses=1,
            strategy_minus_buy_hold_pct="0.2",
            strategy_minus_sma_pct="0.3",
        )
    ]

    _, _, items = build_historical_validation_items(
        experiment=experiment,
        windows=windows,
    )

    assert items[0]["evidence_quality"] == "medium"
