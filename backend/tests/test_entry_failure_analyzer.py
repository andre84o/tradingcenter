from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services.entry_failure_analyzer import (
    build_entry_failure_family_context,
    classify_entry_failure_families,
    analyze_entry_failure,
    analyze_entry_failures,
)


TRADE_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _snapshot(
    *,
    score: str,
    momentum: str,
    macd_histogram: str,
    close: str = "100",
    resistance_distance: str = "2",
    support_strength: str = "80",
    resistance_strength: str = "60",
    volatility: str = "0.8",
) -> dict:
    return {
        "source_candle_open_time": (
            "2026-10-01T09:59:00+00:00"
        ),
        "close_price": close,
        "score": score,
        "bias": "bullish",
        "rsi_14": "55",
        "momentum_10_pct": momentum,
        "macd_histogram": macd_histogram,
        "atr_14": "1",
        "vwap_20": "99",
        "volatility_20_pct": volatility,
        "nearest_support_strength": support_strength,
        "nearest_support_distance_pct": "0.5",
        "nearest_resistance_strength": resistance_strength,
        "nearest_resistance_distance_pct": resistance_distance,
    }


def _observation() -> dict:
    entry_at = datetime(
        2026, 10, 1, 10, 0, tzinfo=timezone.utc
    )
    quant_context = {
        "BTC/USD": {
            "1": _snapshot(
                score="0.4",
                momentum="0.2",
                macd_histogram="0.1",
            ),
            "5": _snapshot(
                score="0.3",
                momentum="0.2",
                macd_histogram="0.1",
            ),
            "15": _snapshot(
                score="0.2",
                momentum="0.1",
                macd_histogram="0.1",
            ),
            "60": _snapshot(
                score="0.1",
                momentum="0.1",
                macd_histogram="0.1",
            ),
            "240": _snapshot(
                score="0.1",
                momentum="0.1",
                macd_histogram="0.1",
                volatility="5",
            ),
            "1440": _snapshot(
                score="0.1",
                momentum="0.1",
                macd_histogram="0.1",
                volatility="5",
            ),
        }
    }
    quant_context["BTC/USD"]["1"][
        "source_candle_open_time"
    ] = "2026-10-01T09:59:00+00:00"
    quant_context["BTC/USD"]["5"][
        "source_candle_open_time"
    ] = "2026-10-01T09:55:00+00:00"
    quant_context["BTC/USD"]["15"][
        "source_candle_open_time"
    ] = "2026-10-01T09:45:00+00:00"
    quant_context["BTC/USD"]["60"][
        "source_candle_open_time"
    ] = "2026-10-01T09:00:00+00:00"
    quant_context["BTC/USD"]["240"][
        "source_candle_open_time"
    ] = "2026-10-01T06:00:00+00:00"
    quant_context["BTC/USD"]["1440"][
        "source_candle_open_time"
    ] = "2026-09-30T10:00:00+00:00"

    return {
        "id": TRADE_ID,
        "closing_trade_id": (
            "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        ),
        "agent_id": "cccccccc-cccc-4ccc-8ccc-cccccccccccc",
        "lineage": "momentum-day",
        "symbol": "BTC/USD",
        "opened_at": entry_at,
        "entry_decision_id": (
            "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
        ),
        "entry_action": "buy",
        "entry_decision_at": entry_at,
        "entry_strategy_score": "0.30",
        "entry_confidence": "0.30",
        "entry_market_regime": {
            "primary_regime": "trend_up",
            "volatility_state": "normal",
        },
        "entry_strategy_snapshot": {
            "timeframe_scores": {
                "1": "0.4",
                "5": "0.3",
                "15": "0.2",
                "60": "0.1",
            }
        },
        "entry_genome": {
            "entry_threshold": "0.26",
            "timeframe_weights": {
                "1": "0.4",
                "5": "0.3",
                "15": "0.2",
                "60": "0.1",
            },
        },
        "entry_quant_context": quant_context,
    }


def _source_trade() -> dict:
    return {
        "trade_learning_outcome_id": TRADE_ID,
        "path_complete": True,
        "primary_failure": "NO_OPPORTUNITY_LOSS",
        "market_path_mfe_pct": "0.50",
        "cost_adjusted_mfe_pct": "-0.35363967",
        "final_return_pct": "-1.20",
    }


def _history() -> list[dict]:
    entry_at = datetime(
        2026, 10, 1, 10, 0, tzinfo=timezone.utc
    )
    return [
        {
            "id": "11111111-1111-4111-8111-111111111111",
            "action": "hold",
            "strategy_score": "0.20",
            "created_at": entry_at - timedelta(minutes=30),
        },
        {
            "id": "22222222-2222-4222-8222-222222222222",
            "action": "buy",
            "strategy_score": "0.28",
            "created_at": entry_at - timedelta(minutes=15),
        },
        {
            "id": "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            "action": "buy",
            "strategy_score": "0.30",
            "created_at": entry_at,
        },
    ]


def _candles(prior_close: str = "99") -> list[dict]:
    entry_at = datetime(
        2026, 10, 1, 10, 0, tzinfo=timezone.utc
    )
    return [
        {
            "open_time": entry_at - timedelta(minutes=61),
            "open": prior_close,
            "high": prior_close,
            "low": prior_close,
            "close": prior_close,
        },
        {
            "open_time": entry_at - timedelta(minutes=1),
            "open": "99.9",
            "high": "100",
            "low": "99.8",
            "close": "100",
        },
    ]


def test_entry_features_are_cut_off_at_entry_and_signal_age_is_saved() -> None:
    result = analyze_entry_failure(
        observation=_observation(),
        source_trade=_source_trade(),
        signal_history=_history(),
        pre_entry_candles=_candles(),
        break_even_mfe_pct=Decimal("0.85363967"),
    )

    assert result["future_fields_used_as_entry_features"] is False
    assert result["point_in_time_validation"] == {
        "snapshots_checked": 6,
        "future_snapshots": 0,
    }
    assert result["feature_cutoff_at"] == (
        "2026-10-01T10:00:00+00:00"
    )
    features = result["entry_features"]
    assert features["time_since_last_signal_change_minutes"] == (
        "15.00000000"
    )
    assert features["signal_change_direction"] == "hold_to_buy"
    assert features["consecutive_same_signal_count"] == 2
    assert features["strategy_score_change_from_previous"] == (
        "0.02000000"
    )
    assert "LATE_ENTRY" in result["diagnostic_tags"]


def test_poor_resistance_room_is_cost_aware() -> None:
    observation = _observation()
    observation["entry_quant_context"]["BTC/USD"]["15"][
        "nearest_resistance_distance_pct"
    ] = "0.60"

    result = analyze_entry_failure(
        observation=observation,
        source_trade=_source_trade(),
        signal_history=_history()[-1:],
        pre_entry_candles=_candles(),
        break_even_mfe_pct=Decimal("0.85363967"),
    )

    assert "POOR_RESISTANCE_ROOM" in result["diagnostic_tags"]
    assert result["primary_entry_failure"] == (
        "POOR_RESISTANCE_ROOM"
    )
    assert result["entry_features"][
        "minimum_resistance_room_pct"
    ] == "0.60000000"


def test_momentum_exhaustion_requires_cost_relevant_runup_and_weak_short_signal() -> None:
    observation = _observation()
    observation["entry_quant_context"]["BTC/USD"]["1"][
        "momentum_10_pct"
    ] = "-0.01"

    result = analyze_entry_failure(
        observation=observation,
        source_trade=_source_trade(),
        signal_history=_history()[-1:],
        pre_entry_candles=_candles(prior_close="98"),
        break_even_mfe_pct=Decimal("0.85363967"),
    )

    assert Decimal(
        result["entry_features"]["pre_entry_runup_60m_pct"]
    ) > Decimal("0.85363967")
    assert "MOMENTUM_EXHAUSTION" in result["diagnostic_tags"]


def test_future_outcome_label_does_not_change_entry_classification() -> None:
    first = _source_trade()
    second = dict(first)
    second["market_path_mfe_pct"] = "0.01"
    second["final_return_pct"] = "-9.99"

    a = analyze_entry_failure(
        observation=_observation(),
        source_trade=first,
        signal_history=_history(),
        pre_entry_candles=_candles(),
        break_even_mfe_pct=Decimal("0.85363967"),
    )
    b = analyze_entry_failure(
        observation=_observation(),
        source_trade=second,
        signal_history=_history(),
        pre_entry_candles=_candles(),
        break_even_mfe_pct=Decimal("0.85363967"),
    )

    assert a["primary_entry_failure"] == b["primary_entry_failure"]
    assert a["diagnostic_tags"] == b["diagnostic_tags"]
    assert a["entry_features"] == b["entry_features"]
    assert a["outcome_label"] != b["outcome_label"]


def test_aggregate_only_proposes_entry_hypotheses() -> None:
    observation = _observation()
    observation["entry_quant_context"]["BTC/USD"]["15"][
        "nearest_resistance_distance_pct"
    ] = "0.50"
    result = analyze_entry_failures(
        observations_by_id={TRADE_ID: observation},
        source_trade_paths=[_source_trade()],
        signal_history_by_trade_id={TRADE_ID: _history()},
        pre_entry_candles_by_trade_id={TRADE_ID: _candles()},
        break_even_mfe_pct=Decimal("0.85363967"),
        source_loss_path_run_id="source-run",
        source_result_fingerprint="fingerprint",
        lineage="momentum-day",
    )

    assert result["sample_size"] == 1
    assert result["evidence_quality"] == "weak"
    assert result["next_stage"] == "entry_counterfactual_research"
    assert result["authority"] == {
        "execution_authority": False,
        "paper_mutation_allowed": False,
        "candidate_creation_allowed": False,
        "automatic_experiment_start_allowed": False,
        "promotion_allowed": False,
    }
    assert any(
        row["family"] == "resistance_room_filter"
        for row in result["hypothesis_families"]
    )
    assert all(
        row["parameter_values_selected"] is False
        for row in result["hypothesis_families"]
    )



def test_future_quant_snapshot_is_rejected_fail_closed() -> None:
    observation = _observation()
    observation["entry_quant_context"]["BTC/USD"]["15"][
        "source_candle_open_time"
    ] = "2026-10-01T10:00:00+00:00"

    try:
        analyze_entry_failure(
            observation=observation,
            source_trade=_source_trade(),
            signal_history=_history(),
            pre_entry_candles=_candles(),
            break_even_mfe_pct=Decimal("0.85363967"),
        )
    except ValueError as exc:
        assert "future/unclosed" in str(exc)
    else:
        raise AssertionError(
            "future quant snapshot must be rejected"
        )



def _fresh_buy_history() -> list[dict]:
    entry_at = datetime(
        2026, 10, 1, 10, 0, tzinfo=timezone.utc
    )
    return [
        {
            "id": "11111111-1111-4111-8111-111111111111",
            "action": "hold",
            "strategy_score": "0.20",
            "created_at": entry_at - timedelta(minutes=15),
        },
        {
            "id": "dddddddd-dddd-4ddd-8ddd-dddddddddddd",
            "action": "buy",
            "strategy_score": "0.30",
            "created_at": entry_at,
        },
    ]


def _remove_structure(snapshot: dict) -> None:
    for key in (
        "market_structure_version",
        "support_levels",
        "resistance_levels",
        "nearest_support",
        "nearest_support_strength",
        "nearest_support_distance_pct",
        "nearest_resistance",
        "nearest_resistance_strength",
        "nearest_resistance_distance_pct",
    ):
        snapshot.pop(key, None)


def test_no_clear_requires_every_failure_family_to_be_testable() -> None:
    result = analyze_entry_failure(
        observation=_observation(),
        source_trade=_source_trade(),
        signal_history=_fresh_buy_history(),
        pre_entry_candles=_candles(),
        break_even_mfe_pct=Decimal("0.85363967"),
    )

    assert result["feature_coverage"] == "ENTRY_FEATURES_COMPLETE"
    assert result["untestable_failure_families"] == []
    assert result["primary_entry_failure"] == "NO_CLEAR_ENTRY_FAILURE"
    assert result["diagnostic_tags"] == ["NO_CLEAR_ENTRY_FAILURE"]


def test_partial_coverage_without_detected_failure_is_insufficient() -> None:
    observation = _observation()
    observation["entry_market_regime"] = {}
    observation["entry_quant_context"]["BTC/USD"].pop("240")
    observation["entry_quant_context"]["BTC/USD"].pop("1440")
    for interval in ("5", "15", "60"):
        _remove_structure(
            observation["entry_quant_context"]["BTC/USD"][interval]
        )

    result = analyze_entry_failure(
        observation=observation,
        source_trade=_source_trade(),
        signal_history=_fresh_buy_history(),
        pre_entry_candles=[],
        break_even_mfe_pct=Decimal("0.85363967"),
    )

    assert result["feature_coverage"] == "ENTRY_FEATURES_PARTIAL"
    assert result["primary_entry_failure"] == (
        "INSUFFICIENT_ENTRY_FEATURES"
    )
    assert "POOR_RESISTANCE_ROOM" in result[
        "untestable_failure_families"
    ]
    assert "MOMENTUM_EXHAUSTION" in result[
        "untestable_failure_families"
    ]
    assert "ADVERSE_REGIME" in result[
        "untestable_failure_families"
    ]
    reasons = {
        item["reason"]
        for item in result["missing_features"]
    }
    assert "missing_historical_candles" in reasons
    assert "missing_market_structure_snapshot" in reasons
    assert "missing_regime_snapshot" in reasons


def test_detected_failure_wins_even_when_coverage_is_partial() -> None:
    observation = _observation()
    observation["entry_market_regime"] = {}
    observation["entry_quant_context"]["BTC/USD"].pop("240")
    observation["entry_quant_context"]["BTC/USD"].pop("1440")
    observation["entry_quant_context"]["BTC/USD"]["15"][
        "nearest_resistance_distance_pct"
    ] = "0.20"

    result = analyze_entry_failure(
        observation=observation,
        source_trade=_source_trade(),
        signal_history=_fresh_buy_history(),
        pre_entry_candles=_candles(),
        break_even_mfe_pct=Decimal("0.85363967"),
    )

    assert result["feature_coverage"] == "ENTRY_FEATURES_PARTIAL"
    assert result["primary_entry_failure"] == (
        "POOR_RESISTANCE_ROOM"
    )
    assert "ADVERSE_REGIME" in result[
        "untestable_failure_families"
    ]


def test_regime_can_be_reconstructed_from_frozen_entry_quant_context() -> None:
    observation = _observation()
    observation["entry_market_regime"] = {}

    result = analyze_entry_failure(
        observation=observation,
        source_trade=_source_trade(),
        signal_history=_fresh_buy_history(),
        pre_entry_candles=_candles(),
        break_even_mfe_pct=Decimal("0.85363967"),
    )

    assert result["entry_features"]["primary_regime"] == "trend_up"
    assert result["entry_features"]["volatility_state"] == "normal"
    provenance = result["entry_features"]["regime_provenance"]
    assert provenance["directional"] == (
        "reconstructed_from_entry_quant_context"
    )
    assert provenance["volatility"] == (
        "reconstructed_from_entry_quant_context"
    )


def test_missing_entry_threshold_is_reported_but_not_reconstructed() -> None:
    observation = _observation()
    observation["entry_genome"].pop("entry_threshold")

    result = analyze_entry_failure(
        observation=observation,
        source_trade=_source_trade(),
        signal_history=_fresh_buy_history(),
        pre_entry_candles=_candles(),
        break_even_mfe_pct=Decimal("0.85363967"),
    )

    assert result["entry_features"]["entry_threshold"] is None
    assert {
        "feature": "entry_threshold",
        "reason": "not_recorded_at_entry",
    } in result["missing_features"]


def test_aggregate_reports_coverage_and_testability_counts() -> None:
    observation = _observation()
    result = analyze_entry_failures(
        observations_by_id={TRADE_ID: observation},
        source_trade_paths=[_source_trade()],
        signal_history_by_trade_id={
            TRADE_ID: _fresh_buy_history()
        },
        pre_entry_candles_by_trade_id={
            TRADE_ID: _candles()
        },
        break_even_mfe_pct=Decimal("0.85363967"),
        source_loss_path_run_id="source-run",
        source_result_fingerprint="fingerprint",
        lineage="momentum-day",
    )

    assert result["feature_coverage_counts"] == {
        "ENTRY_FEATURES_COMPLETE": 1
    }
    assert result["untestable_failure_family_counts"] == {}
    assert set(result["testable_failure_family_counts"]) == {
        "POOR_RESISTANCE_ROOM",
        "MOMENTUM_EXHAUSTION",
        "ADVERSE_REGIME",
        "HIGH_VOLATILITY_ENTRY",
        "WEAK_SUPPORT_CONTEXT",
        "WEAK_MULTI_TIMEFRAME_CONFIRMATION",
        "LATE_ENTRY",
    }


def test_shared_family_classifier_preserves_priority_and_partial_coverage() -> None:
    result = classify_entry_failure_families(
        family_flags={
            "POOR_RESISTANCE_ROOM": True,
            "MOMENTUM_EXHAUSTION": None,
            "ADVERSE_REGIME": True,
            "HIGH_VOLATILITY_ENTRY": False,
            "WEAK_SUPPORT_CONTEXT": None,
            "WEAK_MULTI_TIMEFRAME_CONFIRMATION": None,
            "LATE_ENTRY": None,
        }
    )

    assert result["feature_coverage"] == "ENTRY_FEATURES_PARTIAL"
    assert result["primary_entry_failure"] == "ADVERSE_REGIME"
    assert result["diagnostic_tags"] == [
        "ADVERSE_REGIME",
        "POOR_RESISTANCE_ROOM",
    ]
    assert "MOMENTUM_EXHAUSTION" in result[
        "untestable_failure_families"
    ]


def test_historical_family_context_keeps_late_entry_unsupported() -> None:
    observation = _observation()
    result = build_entry_failure_family_context(
        symbol="BTC/USD",
        entry_at=observation["entry_decision_at"],
        quant_context=observation["entry_quant_context"],
        strategy_snapshot=observation["entry_strategy_snapshot"],
        genome=observation["entry_genome"],
        pre_entry_candles=_candles(),
        break_even_mfe_pct=Decimal("0.85363967"),
        signal_history=None,
        late_entry_supported=False,
    )

    assert result["family_flags"]["LATE_ENTRY"] is None
    assert result["late_entry"] == {
        "supported": False,
        "status": "unsupported_in_backfill_v1",
    }
    assert any(
        row["reason"] == "unsupported_in_backfill_v1"
        for row in result["missing_features"]
    )
    assert result["point_in_time_validation"][
        "future_snapshots"
    ] == 0
