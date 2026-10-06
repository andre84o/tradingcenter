from decimal import Decimal

from app.services.learning_analyzer import (
    FEATURE_REGISTRY,
    analyze_learning_observations,
)


def _row(
    *,
    outcome: str,
    month: str,
    strategy_score: str,
    room_15m: str,
    regime: str,
) -> dict:
    return {
        "outcome": outcome,
        "closed_at": f"{month}-15T12:00:00+00:00",
        "net_return_pct": "1.2" if outcome == "win" else "-0.8",
        "raw_return_pct": "1.5" if outcome == "win" else "-0.5",
        "benchmark_return_pct": (
            "0.7" if outcome == "win" else "-0.2"
        ),
        "excess_return_pct": (
            "0.5" if outcome == "win" else "-0.6"
        ),
        "return_attribution_available": True,
        "return_attribution_version": "trade-outcome-attribution-v1",
        "mfe_pct": "2.0" if outcome == "win" else "0.4",
        "mae_pct": "0.3" if outcome == "win" else "1.3",
        "entry_strategy_score": strategy_score,
        "entry_confidence": strategy_score,
        "entry_market_regime": {
            "primary_regime": regime,
            "volatility_state": "normal",
        },
        "entry_genome": {
            "lineage": "trend-pullback-v1",
            "strategy_type": "trend_pullback_v1",
        },
        "entry_strategy_snapshot": {
            "strategy_type": "trend_pullback_v1",
            "quality_score": strategy_score,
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
                "5": room_15m,
                "15": room_15m,
            },
            "confirmation_count": 4,
        },
    }


def test_learning_analyzer_keeps_feature_analysis_descriptive() -> None:
    rows = [
        _row(
            outcome="win",
            month="2026-01",
            strategy_score="0.8",
            room_15m="2.0",
            regime="trend_up",
        ),
        _row(
            outcome="loss",
            month="2026-01",
            strategy_score="0.4",
            room_15m="0.5",
            regime="trend_up",
        ),
        _row(
            outcome="win",
            month="2026-02",
            strategy_score="0.7",
            room_15m="1.8",
            regime="range",
        ),
        _row(
            outcome="loss",
            month="2026-02",
            strategy_score="0.3",
            room_15m="0.4",
            regime="range",
        ),
    ]

    result = analyze_learning_observations(
        rows,
        data_source="historical_validation",
        lineage="trend-pullback-v1",
        symbol="BTC/USD",
    )

    assert result["analyzer_version"] == "learning-analyzer-v1.1"
    assert result["sample_size"] == 4
    assert result["features_tested"] == len(FEATURE_REGISTRY)
    assert result["comparisons_performed"] > 0
    assert result["features_with_signal"] == 0
    assert result["features_with_strong_signal"] == 0
    assert result["multiple_comparisons_method"] == "none_v1"
    assert result["evidence_quality"] == "weak"
    assert result["windows_observed"] == 2
    assert set(result["regimes_observed"]) == {"range", "trend_up"}

    attribution = result["return_attribution"]
    assert attribution["descriptive_only"] is True
    assert attribution["available_count"] == 4
    assert attribution["coverage_pct"] == "100.00000000"
    assert attribution["mean_raw_return_pct"] == "0.50000000"
    assert attribution["mean_net_return_pct"] == "0.20000000"
    assert attribution["mean_benchmark_return_pct"] == "0.25000000"
    assert attribution["mean_excess_return_pct"] == "-0.05000000"
    assert attribution["positive_excess_count"] == 2
    assert attribution["positive_excess_rate_pct"] == "50.00000000"
    assert attribution["versions"] == [
        "trade-outcome-attribution-v1"
    ]

    by_name = {
        item["feature"]: item
        for item in result["feature_findings"]
    }
    room = by_name["resistance_room_15m_pct"]
    assert room["status"] == "unscored"
    assert room["direction"] == "higher_in_wins"
    assert Decimal(room["direction_consistency"]) == Decimal("1")
    assert room["effect_size"] is not None

    absent = by_name["quant_component"]
    assert absent["status"] == "no_data"


def test_learning_analyzer_marks_one_sided_outcomes_insufficient() -> None:
    result = analyze_learning_observations(
        [
            _row(
                outcome="win",
                month="2026-01",
                strategy_score="0.8",
                room_15m="2.0",
                regime="trend_up",
            )
        ],
        data_source="paper",
    )

    assert result["evidence_quality"] == "insufficient"
    assert result["comparisons_performed"] == 0
