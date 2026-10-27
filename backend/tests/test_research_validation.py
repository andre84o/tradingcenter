import asyncio

import pytest

from app.config import Settings
from app.services.research_validation import (
    _effective_walk_forward_workers,
    _aggregate_candles,
    _challenger_rejection_details,
    _common_history_bounds,
    _load_candle_sets,
    _run_preflight_with_progress,
    challenger_eligibility,
    validate_strategy_candidate,
)
from app.services.research_validation_checkpoint import (
    CHECKPOINT_VERSION,
    validation_checkpoint_fingerprint,
)
from app.services.walk_forward import WalkForwardWindow


def _wf_summary(
    *,
    windows: int = 4,
    trades: int = 12,
    mean_return: str = "1.50",
    bh_delta: str = "0.40",
    sma_delta: str = "0.20",
    drawdown: str = "8.00",
) -> dict:
    return {
        "window_count": windows,
        "strategy": {
            "trade_count": trades,
            "mean_return_pct": mean_return,
            "worst_max_drawdown_pct": drawdown,
        },
        "paired_deltas": {
            "strategy_minus_buy_and_hold_mean_pct": bh_delta,
            "strategy_minus_sma_trend_mean_pct": sma_delta,
        },
    }


def test_research_validation_aggregates_30m_from_complete_15m_pairs() -> None:
    from datetime import datetime, timedelta, timezone

    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    rows = [
        {
            "open_time": start,
            "open": "100",
            "high": "104",
            "low": "99",
            "close": "103",
            "volume_base": "2",
            "trade_count": 5,
            "source": "kraken",
        },
        {
            "open_time": start + timedelta(minutes=15),
            "open": "103",
            "high": "106",
            "low": "102",
            "close": "105",
            "volume_base": "3",
            "trade_count": 7,
            "source": "kraken",
        },
    ]

    result = _aggregate_candles(
        rows,
        source_interval_minutes=15,
        target_interval_minutes=30,
    )

    assert len(result) == 1
    candle = result[0]
    assert candle["open_time"] == start
    assert candle["open"] == "100"
    assert candle["high"] == "106"
    assert candle["low"] == "99"
    assert candle["close"] == "105"
    assert candle["volume_base"] == "5"
    assert candle["trade_count"] == 12
    assert candle["source"] == "synthetic_30m_from_15m"


def test_research_validation_skips_incomplete_30m_bucket() -> None:
    from datetime import datetime, timezone

    result = _aggregate_candles(
        [
            {
                "open_time": datetime(
                    2025, 1, 1, tzinfo=timezone.utc
                ),
                "open": "100",
                "high": "101",
                "low": "99",
                "close": "100",
                "volume_base": "1",
                "trade_count": 1,
            }
        ],
        source_interval_minutes=15,
        target_interval_minutes=30,
    )

    assert result == []


def test_research_validation_30m_bounds_use_15m_archive() -> None:
    from datetime import datetime, timezone

    start = datetime(2019, 1, 1, tzinfo=timezone.utc)
    last = datetime(2026, 6, 30, 23, 45, tzinfo=timezone.utc)

    class Repository:
        async def get_historical_candle_bounds(
            self,
            *,
            interval_minutes,
            **kwargs,
        ):
            assert interval_minutes == 15
            return {
                "first_open_time": start,
                "last_open_time": last,
            }

    bounds = asyncio.run(
        _common_history_bounds(
            repository=Repository(),
            exchange="kraken",
            symbol="BTC/USD",
            timeframes={30},
            settings=Settings(),
        )
    )

    assert bounds == (
        start,
        datetime(2026, 7, 1, tzinfo=timezone.utc),
    )


def test_research_validation_loads_30m_from_15m_archive() -> None:
    from datetime import datetime, timedelta, timezone

    first = datetime(2024, 12, 31, tzinfo=timezone.utc)
    source_rows = []
    for index in range(200):
        opened = first + timedelta(minutes=15 * index)
        price = 100 + index
        source_rows.append(
            {
                "open_time": opened,
                "open": str(price),
                "high": str(price + 2),
                "low": str(price - 1),
                "close": str(price + 1),
                "volume_base": "1",
                "trade_count": 1,
                "source": "kraken",
            }
        )

    class Repository:
        async def get_historical_candles_between(
            self,
            *,
            interval_minutes,
            **kwargs,
        ):
            assert interval_minutes == 15
            return source_rows

    candle_sets = asyncio.run(
        _load_candle_sets(
            repository=Repository(),
            exchange="kraken",
            symbol="BTC/USD",
            timeframes={30},
            start=datetime(
                2025, 1, 1, tzinfo=timezone.utc
            ),
            end=datetime(
                2025, 1, 3, tzinfo=timezone.utc
            ),
            settings=Settings(),
        )
    )

    assert 30 in candle_sets
    assert len(candle_sets[30]) >= 40
    assert all(
        row["source"] == "synthetic_30m_from_15m"
        for row in candle_sets[30]
    )


def test_challenger_gate_requires_positive_oos_and_benchmarks() -> None:
    settings = Settings(
        research_challenger_min_windows=4,
        research_challenger_min_trades=10,
        research_challenger_max_drawdown_pct=20,
    )
    result = challenger_eligibility(
        per_symbol={
            "BTC/USD": {
                "walk_forward": _wf_summary(),
            }
        },
        settings=settings,
    )

    assert result["eligible"] is True
    assert result["paper_promotion_allowed"] is False


def test_challenger_gate_rejects_benchmark_underperformance() -> None:
    settings = Settings(
        research_challenger_min_windows=4,
        research_challenger_min_trades=10,
        research_challenger_max_drawdown_pct=20,
    )
    result = challenger_eligibility(
        per_symbol={
            "BTC/USD": {
                "walk_forward": _wf_summary(
                    bh_delta="-0.01",
                ),
            }
        },
        settings=settings,
    )

    assert result["eligible"] is False
    assert result["checks"][
        "beats_buy_and_hold_mean"
    ]["passed"] is False


def test_challenger_rejection_details_exposes_failed_gates() -> None:
    eligibility = {
        "eligible": False,
        "reason": "one_or_more_challenger_gates_failed",
        "checks": {
            "positive_mean_return": {"passed": False},
            "minimum_trades": {"passed": True},
            "drawdown_limit": {"passed": False},
        },
    }

    assert _challenger_rejection_details(eligibility) == {
        "rejection_reason": "one_or_more_challenger_gates_failed",
        "failed_challenger_checks": [
            "positive_mean_return",
            "drawdown_limit",
        ],
    }


def test_challenger_rejection_details_is_empty_when_eligible() -> None:
    assert _challenger_rejection_details(
        {
            "eligible": True,
            "reason": "all_challenger_gates_passed",
            "checks": {},
        }
    ) == {}


def test_candidate_validation_rejects_contradiction_before_data_access() -> None:
    class NoDataRepository:
        async def get_historical_candle_bounds(self, **kwargs):
            raise AssertionError(
                "Contradictory candidate must be rejected before data reads"
            )

    candidate = {
        "id": "d57144e5-ee4c-5649-a24c-51c3695f4186",
        "lineage": "research-video-test",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "swing",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": [],
                "entry_rules": [
                    {
                        "timeframe_minutes": 1440,
                        "feature": "trend_direction",
                        "operator": "eq",
                        "value": "downtrend",
                    },
                    {
                        "timeframe_minutes": 1440,
                        "feature": "higher_high",
                        "operator": "eq",
                        "value": True,
                    },
                ],
                "exit_rules": [],
            },
        },
    }

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    assert status == "rejected"
    assert summary["rejection_reason"] == (
        "contradictory_entry_rules"
    )
    assert summary["logical_consistency"]["passed"] is False


def test_candidate_validation_requires_resolved_trading_style_before_data_access() -> None:
    class NoDataRepository:
        async def get_historical_candle_bounds(self, **kwargs):
            raise AssertionError(
                "Unresolved trading style must stop before data reads"
            )

    candidate = {
        "id": "a67144e5-ee4c-5649-a24c-51c3695f4186",
        "lineage": "research-video-style-gap",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "unspecified",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "trading_style": "unspecified",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": [],
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "macd_histogram",
                        "operator": "gt",
                        "value": 0,
                    }
                ],
                "exit_rules": [],
            },
        },
    }

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    assert status == "needs_feature"
    assert summary["final_status"] == "needs_feature"
    assert summary["trading_style"] == "unspecified"
    assert summary["feature_gap"]["reason"] == (
        "trading_style_unspecified"
    )
    assert summary["feature_gap"]["field"] == "trading_style"
    assert summary["feature_gap"]["allowed_values"] == [
        "day",
        "swing",
    ]
    assert summary["challenger_eligibility"]["eligible"] is False
    assert summary.get("rejection_reason") is None


def test_candidate_validation_does_not_let_rule_style_mask_invalid_genome_style() -> None:
    class NoDataRepository:
        async def get_historical_candle_bounds(self, **kwargs):
            raise AssertionError(
                "Invalid execution style must stop before data reads"
            )

    candidate = {
        "id": "aa7144e5-ee4c-5649-a24c-51c3695f4186",
        "lineage": "research-video-genome-style-gap",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "unspecified",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "trading_style": "day",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": [],
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "macd_histogram",
                        "operator": "gt",
                        "value": 0,
                    }
                ],
                "exit_rules": [],
            },
        },
    }

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    assert status == "needs_feature"
    assert summary["feature_gap"]["reason"] == (
        "trading_style_unspecified"
    )
    assert summary["trading_style"] == "unspecified"
    assert summary["rule_trading_style"] == "day"


def test_candidate_validation_parks_short_side_before_style_gap() -> None:
    class NoDataRepository:
        async def get_historical_candle_bounds(self, **kwargs):
            raise AssertionError(
                "Hard-blocked candidate must stop before data reads"
            )

    candidate = {
        "id": "b67144e5-ee4c-5649-a24c-51c3695f4186",
        "lineage": "research-video-short-style-gap",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "unspecified",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "short",
                "trading_style": "unspecified",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": [],
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "macd_histogram",
                        "operator": "lt",
                        "value": 0,
                    }
                ],
                "exit_rules": [],
            },
        },
    }

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    # Safety net: a short candidate that reaches validation is parked for
    # short-side execution, not rejected, and before any data read.
    assert status == "needs_feature"
    assert "rejection_reason" not in summary
    assert summary["final_status"] == "needs_feature"
    assert summary["feature_gap"]["feature"] == "short_side_execution"
    assert summary["feature_gap"]["reason"] == (
        "short_side_execution_not_supported"
    )
    assert summary["feature_gap"]["observed_value"] == "short"
    assert summary["feature_gap"]["direction_ambiguous"] is False
    assert summary["challenger_eligibility"]["eligible"] is False
    assert summary["paper_promotion_allowed"] is False


def _direction_candidate(direction, *, entry_rules=None, required=None):
    return {
        "id": "c67144e5-ee4c-5649-a24c-51c3695f4186",
        "lineage": "research-video-direction",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "day",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": direction,
                "trading_style": "day",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": required or [],
                "entry_rules": entry_rules
                or [
                    {
                        "timeframe_minutes": 15,
                        "feature": "macd_histogram",
                        "operator": "lt",
                        "value": 0,
                    }
                ],
                "exit_rules": [],
            },
        },
    }


class _NoDataRepository:
    async def get_historical_candle_bounds(self, **kwargs):
        raise AssertionError("Parked candidate must stop before data reads")


@pytest.mark.parametrize("direction", ["both", "", None, "sideways"])
def test_candidate_validation_parks_ambiguous_direction(direction) -> None:
    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=_direction_candidate(direction),
            settings=Settings(),
            backtest_repository=_NoDataRepository(),
        )
    )
    assert status == "needs_feature"
    assert summary["feature_gap"]["feature"] == "short_side_execution"
    assert summary["feature_gap"]["reason"] == "direction_ambiguous"
    assert summary["feature_gap"]["direction_ambiguous"] is True


def test_candidate_validation_parks_short_with_feature_gap_without_builder() -> None:
    # A short candidate with unsupported features is parked for its side,
    # not sent to the Feature Builder.
    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=_direction_candidate(
                "short", required=["liquidity_sweep"]
            ),
            settings=Settings(),
            backtest_repository=_NoDataRepository(),
        )
    )
    assert status == "needs_feature"
    assert summary["feature_gap"]["feature"] == "short_side_execution"
    assert summary["feature_gap"]["next_action"] == (
        "await_short_side_execution_support"
    )


def test_candidate_validation_short_with_other_hard_blocker_stays_rejected() -> None:
    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=_direction_candidate(
                "short",
                entry_rules=[
                    {
                        "timeframe_minutes": 15,
                        "feature": "macd_histogram",
                        "operator": "gt",
                        "value": 0,
                    },
                    {
                        "timeframe_minutes": 15,
                        "feature": "macd_histogram",
                        "operator": "lt",
                        "value": 0,
                    },
                ],
            ),
            settings=Settings(),
            backtest_repository=_NoDataRepository(),
        )
    )
    assert status == "rejected"
    assert summary["rejection_reason"] == "contradictory_entry_rules"
    assert summary["adapter_blockers"] == [
        "contradictory_entry_rules",
        "long_only_spot_adapter",
    ]


def test_candidate_validation_preserves_unknown_features_for_learning() -> None:
    class NoDataRepository:
        async def get_historical_candle_bounds(self, **kwargs):
            raise AssertionError(
                "Feature-gap candidate must wait before historical reads"
            )

    candidate = {
        "id": "e67144e5-ee4c-5649-a24c-51c3695f4186",
        "lineage": "research-video-feature-gap",
        "strategy_type": "research_rule_spec_v1",
        "hypothesis": {
            "statement": "Buy after a liquidity sweep and reclaim."
        },
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "day",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": ["liquidity_sweep"],
                "entry_rules": [],
                "exit_rules": [],
            },
        },
        "evidence": {
            "concepts": [
                {
                    "name": "liquidity_sweep",
                    "description": (
                        "Price sweeps a prior low before reclaiming."
                    ),
                    "confidence": 0.91,
                }
            ]
        },
    }

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    assert status == "needs_feature"
    assert summary["final_status"] == "needs_feature"
    assert summary["feature_gap"]["required_features"] == [
        "liquidity_sweep"
    ]
    assert summary["feature_gap"]["next_action"] == (
        "run_feature_builder"
    )
    assert summary["feature_gap"]["concept_evidence"][0]["name"] == (
        "liquidity_sweep"
    )
    assert summary["challenger_eligibility"]["eligible"] is False
    assert summary.get("rejection_reason") is None


def test_candidate_with_contradiction_is_rejected_even_with_feature_gap() -> None:
    class NoDataRepository:
        async def get_historical_candle_bounds(self, **kwargs):
            raise AssertionError(
                "Contradictory candidate must stop before data reads"
            )

    candidate = {
        "id": "f67144e5-ee4c-5649-a24c-51c3695f4186",
        "lineage": "research-video-invalid-feature-gap",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "day",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": ["liquidity_sweep"],
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "candle_color",
                        "operator": "eq",
                        "value": "bullish",
                    },
                    {
                        "timeframe_minutes": 15,
                        "feature": "candle_color",
                        "operator": "eq",
                        "value": "bearish",
                    },
                ],
                "exit_rules": [],
            },
        },
    }

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=Settings(),
            backtest_repository=NoDataRepository(),
        )
    )

    assert status == "rejected"
    assert summary["rejection_reason"] == "contradictory_entry_rules"



def test_preflight_progress_maps_engine_progress() -> None:
    events: list[dict] = []

    def runner(*, progress_callback):
        progress_callback(
            {
                "phase": "quant_precompute",
                "completed": 50,
                "total": 100,
                "percent": 50.0,
            }
        )
        progress_callback(
            {
                "phase": "strategy_replay",
                "completed": 50,
                "total": 100,
                "percent": 50.0,
            }
        )
        return {"ok": True}

    async def capture(detail: dict) -> None:
        events.append(detail)

    result = asyncio.run(
        _run_preflight_with_progress(
            runner=runner,
            runner_kwargs={},
            progress_callback=capture,
            progress_context={
                "phase": "historical_preflight",
                "symbol": "BTC/USD",
            },
            overall_start=0.25,
            overall_span=0.20,
        )
    )

    assert result == {"ok": True}
    assert [event["engine_phase"] for event in events] == [
        "quant_precompute",
        "strategy_replay",
    ]
    assert events[0]["fraction"] == pytest.approx(0.30)
    assert events[1]["fraction"] == pytest.approx(0.40)
    assert events[1]["engine_percent"] == 50.0



def test_candidate_validation_resumes_completed_checkpoints(
    monkeypatch,
) -> None:
    from datetime import datetime, timezone

    import app.services.research_validation as module

    candidate = {
        "id": "77777777-7777-7777-7777-777777777777",
        "lineage": "research-checkpoint-resume",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "day",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": [],
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "macd_histogram",
                        "operator": "gt",
                        "value": 0,
                    }
                ],
                "exit_rules": [],
            },
        },
    }
    settings = Settings(
        market_data_symbols="BTC/USD",
        research_validation_start_date="2025-01-01",
        research_validation_end_date="2026-01-01",
        research_walk_forward_train_days=30,
        research_walk_forward_test_days=30,
        research_walk_forward_purge_minutes=0,
        research_walk_forward_embargo_days=0,
    ).model_copy(
        # Below the evidence floors, which Settings refuses; forced in so a
        # tiny synthetic series can exercise the resume path.
        update={"research_challenger_min_windows": 1, "research_challenger_min_trades": 1}
    )
    start = datetime(
        2025, 1, 1, tzinfo=timezone.utc
    )
    end = datetime(
        2026, 1, 1, tzinfo=timezone.utc
    )
    window = WalkForwardWindow(
        index=1,
        train_start=start,
        train_end=datetime(
            2025, 2, 1, tzinfo=timezone.utc
        ),
        purge_end=datetime(
            2025, 2, 1, tzinfo=timezone.utc
        ),
        test_start=datetime(
            2025, 2, 1, tzinfo=timezone.utc
        ),
        test_end=datetime(
            2025, 3, 1, tzinfo=timezone.utc
        ),
        embargo_end=datetime(
            2025, 3, 1, tzinfo=timezone.utc
        ),
    )
    preflight_start = max(
        start,
        end - module.timedelta(
            days=settings.research_backtest_days
        ),
    )
    fingerprint = validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=settings,
        benchmark_interval=240,
    )
    preflight_result = {
        "symbol": "BTC/USD",
        "return_pct": "1.00000000",
        "max_drawdown_pct": "1.00000000",
        "trade_count": 1,
        "wins": 1,
        "losses": 0,
    }
    window_result = {
        "window": window.as_dict(),
        "strategy": {
            "return_pct": "1.00000000",
            "max_drawdown_pct": "1.00000000",
            "trade_count": 1,
            "wins": 1,
            "losses": 0,
        },
        "benchmarks": {
            "buy_and_hold": {
                "return_pct": "0.10000000",
                "max_drawdown_pct": "1.00000000",
                "trade_count": 1,
                "wins": 1,
                "losses": 0,
            },
            "sma_trend": {
                "return_pct": "0.20000000",
                "max_drawdown_pct": "1.00000000",
                "trade_count": 1,
                "wins": 1,
                "losses": 0,
            },
        },
        "regime": {
            "trend_regime": "bull",
            "realized_bar_volatility_pct": (
                "1.00000000"
            ),
        },
        "historical_structure_cache": None,
        "lookahead_controls": {},
    }

    class Checkpoints:
        async def prune_validation_checkpoints(
            self,
            **kwargs,
        ):
            assert (
                kwargs["validation_fingerprint"]
                == fingerprint
            )
            return 0

        async def get_validation_checkpoints(
            self,
            **kwargs,
        ):
            assert (
                kwargs["validation_fingerprint"]
                == fingerprint
            )
            return [
                {
                    "symbol": "BTC/USD",
                    "checkpoint_kind": "preflight",
                    "window_index": 0,
                    "payload": {
                        "checkpoint_version": (
                            CHECKPOINT_VERSION
                        ),
                        "history_start": start.isoformat(),
                        "history_end": end.isoformat(),
                        "preflight_start": (
                            preflight_start.isoformat()
                        ),
                        "backtest_id": "saved-backtest",
                        "result": preflight_result,
                    },
                },
                {
                    "symbol": "BTC/USD",
                    "checkpoint_kind": "walk_forward",
                    "window_index": 1,
                    "payload": {
                        "checkpoint_version": (
                            CHECKPOINT_VERSION
                        ),
                        "window": window.as_dict(),
                        "result": window_result,
                    },
                },
            ]

        async def save_validation_checkpoint(
            self,
            **kwargs,
        ):
            raise AssertionError(
                "Checkpointed work must not be recomputed"
            )

    class Backtests:
        async def save_run(self, **kwargs):
            raise AssertionError(
                "Checkpointed preflight must not be saved again"
            )

    async def fake_bounds(**kwargs):
        return start, end

    async def no_candles(**kwargs):
        raise AssertionError(
            "Checkpointed work must not load candles"
        )

    monkeypatch.setattr(
        module,
        "_common_history_bounds",
        fake_bounds,
    )
    monkeypatch.setattr(
        module,
        "_load_candle_sets",
        no_candles,
    )
    monkeypatch.setattr(
        module,
        "build_walk_forward_windows",
        lambda **kwargs: [window],
    )
    monkeypatch.setattr(
        module,
        "run_multitimeframe_backtest",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError(
                "Checkpointed preflight must not execute"
            )
        ),
    )
    monkeypatch.setattr(
        module,
        "evaluate_walk_forward_window",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError(
                "Checkpointed window must not execute"
            )
        ),
    )

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=settings,
            backtest_repository=Backtests(),
            checkpoint_repository=Checkpoints(),
        )
    )

    assert status == "validated"
    assert summary["checkpointing"]["reused_preflights"] == 1
    assert summary["checkpointing"]["reused_windows"] == 1
    assert summary["checkpointing"]["saved_preflights"] == 0
    assert summary["checkpointing"]["saved_windows"] == 0



def test_parallel_validation_uses_three_workers_for_native_timeframes() -> None:
    settings = Settings(research_walk_forward_workers=3)

    assert _effective_walk_forward_workers(
        settings=settings,
        validation_timeframes={15, 60, 240},
        pending_window_count=24,
    ) == 3


def test_parallel_validation_uses_three_workers_for_synthetic_timeframes() -> None:
    settings = Settings(research_walk_forward_workers=3)

    assert _effective_walk_forward_workers(
        settings=settings,
        validation_timeframes={30, 180, 240},
        pending_window_count=24,
    ) == 3



def test_candidate_validation_runs_three_native_windows_in_parallel(
    monkeypatch,
) -> None:
    from datetime import datetime, timedelta, timezone

    import app.services.research_validation as module

    candidate = {
        "id": "88888888-8888-8888-8888-888888888888",
        "lineage": "research-parallel-validation",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "day",
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_logic": "all",
                "exit_logic": "any",
                "required_features": [],
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "macd_histogram",
                        "operator": "gt",
                        "value": 0,
                    }
                ],
                "exit_rules": [],
            },
        },
    }
    settings = Settings(
        market_data_symbols="BTC/USD",
        research_walk_forward_workers=3,
        research_walk_forward_train_days=30,
        research_walk_forward_test_days=30,
        research_walk_forward_purge_minutes=0,
        research_walk_forward_embargo_days=0,
    ).model_copy(
        # Below the evidence floors, which Settings refuses; forced in so a
        # tiny synthetic series can exercise the resume path.
        update={"research_challenger_min_windows": 1, "research_challenger_min_trades": 1}
    )
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    windows = []
    cursor = start
    for index in range(1, 4):
        train_end = cursor + timedelta(days=30)
        test_end = train_end + timedelta(days=30)
        windows.append(
            WalkForwardWindow(
                index=index,
                train_start=cursor,
                train_end=train_end,
                purge_end=train_end,
                test_start=train_end,
                test_end=test_end,
                embargo_end=test_end,
            )
        )
        cursor = test_end
    history_end = windows[-1].test_end

    def window_result(window):
        return {
            "window": window.as_dict(),
            "strategy": {
                "return_pct": "1.00000000",
                "max_drawdown_pct": "1.00000000",
                "trade_count": 1,
                "wins": 1,
                "losses": 0,
            },
            "benchmarks": {
                "buy_and_hold": {
                    "return_pct": "0.10000000",
                    "max_drawdown_pct": "1.00000000",
                    "trade_count": 1,
                    "wins": 1,
                    "losses": 0,
                },
                "sma_trend": {
                    "return_pct": "0.20000000",
                    "max_drawdown_pct": "1.00000000",
                    "trade_count": 1,
                    "wins": 1,
                    "losses": 0,
                },
            },
            "regime": {
                "trend_regime": "bull",
                "realized_bar_volatility_pct": "1.00000000",
            },
            "historical_structure_cache": None,
            "lookahead_controls": {},
        }

    results = [window_result(window) for window in windows]
    saved: list[int] = []
    captured: dict[str, object] = {}

    # An earlier ETH/USD-only validation of the same candidate and settings.
    from app.services.research_validation_checkpoint import (
        validation_checkpoint_fingerprint,
    )

    eth_settings = settings.model_copy(
        update={"market_data_symbols": "ETH/USD"}
    )
    eth_fingerprint = validation_checkpoint_fingerprint(
        candidate=candidate, settings=eth_settings, benchmark_interval=240
    )
    candidate["validation_summary"] = {
        "checkpointing": {
            "fingerprint": eth_fingerprint,
            "symbols": ["ETH/USD"],
        },
        "per_symbol": {
            "ETH/USD": {
                "walk_forward": {
                    "window_count": 3,
                    "windows": [],
                    "strategy": {"trade_count": 3},
                },
            },
        },
    }

    class Checkpoints:
        async def prune_validation_checkpoints(self, **kwargs):
            captured["prune"] = kwargs
            return 0

        async def get_validation_checkpoints(self, **kwargs):
            return []

        async def save_validation_checkpoint(self, **kwargs):
            if kwargs["checkpoint_kind"] == "walk_forward":
                saved.append(kwargs["window_index"])

    class Backtests:
        async def save_run(self, **kwargs):
            return "preflight-backtest"

    async def fake_bounds(**kwargs):
        return start, history_end

    async def fake_load(**kwargs):
        return {15: [], 240: []}

    async def fake_preflight(**kwargs):
        return {
            "symbol": "BTC/USD",
            "return_pct": "1.00000000",
            "max_drawdown_pct": "1.00000000",
            "trade_count": 1,
            "wins": 1,
            "losses": 0,
        }

    async def fake_execute(**kwargs):
        captured["workers"] = kwargs["workers"]
        captured["execution_protocol"] = kwargs[
            "execution_protocol"
        ]
        completed = list(kwargs["initial_results"])
        for result in results:
            completed.append(result)
            await kwargs["on_result"](result, completed)
        return {
            "summary": {
                "windows": results,
            }
        }

    monkeypatch.setattr(module, "_common_history_bounds", fake_bounds)
    monkeypatch.setattr(module, "_load_candle_sets", fake_load)
    monkeypatch.setattr(module, "_run_preflight_with_progress", fake_preflight)
    monkeypatch.setattr(
        module,
        "build_walk_forward_windows",
        lambda **kwargs: windows,
    )
    monkeypatch.setattr(module, "execute_walk_forward", fake_execute)

    status, summary = asyncio.run(
        validate_strategy_candidate(
            candidate=candidate,
            settings=settings,
            backtest_repository=Backtests(),
            checkpoint_repository=Checkpoints(),
        )
    )

    assert captured["workers"] == 3
    # LATEST_RUN_ONLY_OVERWRITES_PREVIOUS: only BTC/USD rows may be pruned,
    # and the earlier ETH/USD result is kept next to the new BTC/USD one.
    assert captured["prune"]["symbols"] == ["BTC/USD"]
    assert sorted(summary["per_symbol"]) == ["BTC/USD", "ETH/USD"]
    assert summary["per_symbol"]["ETH/USD"]["carried_over"] is True
    assert summary["per_symbol"]["ETH/USD"]["checkpoint_fingerprint"] == (
        eth_fingerprint
    )
    assert summary["per_symbol"]["BTC/USD"]["checkpoint_symbols"] == [
        "BTC/USD"
    ]
    assert summary["checkpointing"]["symbols"] == ["BTC/USD"]
    assert summary["checkpointing"]["carried_over_symbols"] == ["ETH/USD"]
    assert summary["challenger_eligibility_version"] == (
        "challenger-eligibility-v2"
    )
    assert summary["challenger_eligibility"]["version"] == (
        "challenger-eligibility-v2"
    )
    assert captured["execution_protocol"][
        "base_interval_minutes"
    ] == 15
    assert saved == [1, 2, 3]
    assert summary["per_symbol"]["BTC/USD"][
        "walk_forward_workers"
    ] == 3
    assert summary["checkpointing"][
        "walk_forward_workers_requested"
    ] == 3
    assert status == "validated"
