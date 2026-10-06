from __future__ import annotations

from copy import deepcopy
from typing import Any


AGENT_STRATEGY_RESEARCH_PROFILES: dict[str, dict[str, Any]] = {
    "momentum-day": {
        "strategy_family": "breakout_trend",
        "indicators": [
            "bollinger_breakout_up",
            "volume_ratio_20",
            "rsi_14",
            "macd_histogram",
            "ema_200_distance_pct",
            "momentum_10_pct",
            "atr_14",
            "order_book_imbalance",
        ],
        "entry_hypothesis": (
            "closed-candle breakout with relative-volume and momentum "
            "confirmation, conditioned on higher-timeframe trend context"
        ),
        "entry_runtime_status": "research_testable",
        "directional_swing_policy_version": (
            "support-resistance-directional-swing-v1.1"
        ),
        "directional_swing_status": "research_testable",
        "stop_loss_research": {
            "primary_model": "atr_or_breakout_structure",
            "atr_multiples": [1.5, 2.0, 2.5],
            "atr_timeframe_minutes": 5,
            "structure_timeframes": [5, 15, 60],
            "structure_buffer_atr_multiples": [0.0, 0.25, 0.5],
            "runtime_status": "research_testable",
        },
        "required_new_features": [],
    },
    "balanced-day": {
        "strategy_family": "mean_reversion",
        "indicators": [
            "rsi_14",
            "vwap_20",
            "macd_histogram",
            "ema_200_distance_pct",
            "atr_14",
            "nearest_support",
            "nearest_support_strength",
            "nearest_support_distance_pct",
        ],
        "entry_hypothesis": (
            "mean reversion from statistically stretched price near verified "
            "support toward VWAP/fair value"
        ),
        "entry_runtime_status": "research_testable",
        "directional_swing_policy_version": (
            "support-resistance-directional-swing-v1.1"
        ),
        "directional_swing_status": "research_testable",
        "stop_loss_research": {
            "primary_model": "support_invalidation",
            "structure_timeframes": [5, 15, 60],
            "buffer_atr_multiples": [0.0, 0.25, 0.5],
            "runtime_status": "research_testable",
        },
        "required_new_features": [],
    },
    "news-reactive-day": {
        "strategy_family": "event_retracement",
        "indicators": [
            "atr_14",
            "atr_expansion",
            "volume_ratio_20",
            "vwap_20",
            "macd_histogram",
            "ema_200_distance_pct",
        ],
        "entry_hypothesis": (
            "event impulse followed by deterministic retracement/retest rather "
            "than chasing the first event candle"
        ),
        "stop_loss_research": {
            "primary_model": "atr_event_structure",
            "atr_multiples": [2.0, 2.5, 3.0],
            "atr_timeframe_minutes": 5,
            "structure_timeframes": [1, 5, 15],
            "runtime_status": "research_testable",
        },
        "required_new_features": [],
        "entry_runtime_status": "blocked_historical_event_context",
        "directional_swing_policy_version": (
            "support-resistance-directional-swing-v1.1"
        ),
        "directional_swing_status": (
            "blocked_historical_event_context"
        ),
    },
    "conservative-day": {
        "strategy_family": "liquidity_sweep_reversal",
        "indicators": [
            "swing_low",
            "previous_swing_low",
            "higher_low",
            "nearest_support",
            "nearest_support_strength",
            "atr_14",
            "volume_ratio_20",
            "macd_histogram",
            "ema_200_distance_pct",
        ],
        "entry_hypothesis": (
            "liquidity sweep below a confirmed swing/support reference followed "
            "by a closed-candle reclaim and bullish confirmation"
        ),
        "entry_runtime_status": "research_testable",
        "directional_swing_policy_version": (
            "support-resistance-directional-swing-v1.1"
        ),
        "directional_swing_status": "research_testable",
        "stop_loss_research": {
            "primary_model": "below_liquidity_sweep_low",
            "structure_timeframes": [15, 60],
            "buffer_atr_multiples": [0.0, 0.10, 0.25],
            "runtime_status": "research_testable",
        },
        "required_new_features": [],
    },
    "macro-swing": {
        "strategy_family": "market_structure_shift",
        "indicators": [
            "swing_high",
            "previous_swing_high",
            "swing_low",
            "previous_swing_low",
            "higher_high",
            "higher_low",
            "lower_high",
            "lower_low",
            "trend_direction",
            "macd_histogram",
            "ema_200_distance_pct",
            "atr_14",
            "nearest_support",
            "nearest_resistance",
        ],
        "entry_hypothesis": (
            "higher-timeframe market-structure shift through a relevant lower "
            "high followed by a higher-low/retest confirmation"
        ),
        "entry_runtime_status": "research_testable",
        "directional_swing_policy_version": (
            "support-resistance-directional-swing-v1.1"
        ),
        "directional_swing_status": "research_testable",
        "stop_loss_research": {
            "primary_model": "market_structure_shift_higher_low",
            "structure_timeframes": [60, 240, 1440],
            "buffer_atr_multiples": [0.0, 0.25, 0.5],
            "runtime_status": "research_testable",
        },
    },
}


def get_agent_strategy_research_profile(
    lineage: str,
) -> dict[str, Any]:
    normalized = str(lineage or "").strip().lower()
    try:
        return deepcopy(
            AGENT_STRATEGY_RESEARCH_PROFILES[normalized]
        )
    except KeyError as exc:
        raise ValueError(
            f"Unknown seed-agent research lineage: {lineage}"
        ) from exc
