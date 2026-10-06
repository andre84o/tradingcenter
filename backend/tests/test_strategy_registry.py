from copy import deepcopy
from decimal import Decimal

from app.domain.models import TradeAction
from app.services.agent_strategy import evaluate_agent_signal
from app.services.research_feature_builder import (
    verify_feature_spec,
)
from app.services.strategy_registry import (
    RESEARCH_ENTRY_GATE_OVERLAY_V1,
    RESEARCH_RULE_SPEC_V1,
    TREND_PULLBACK_RESEARCH_GENOME,
    evaluate_registered_strategy,
    get_strategy_definition,
    required_timeframes_for_genome,
)


def _snapshots() -> dict[int, dict]:
    return {
        1: {
            "score": "0.30",
            "close_price": "100",
            "vwap_20": "99.80",
            "momentum_10_pct": "0.20",
            "macd_histogram": "0.10",
        },
        5: {
            "score": "0.25",
            "close_price": "100",
            "momentum_10_pct": "0.15",
            "macd_histogram": "0.08",
            "resistance_levels": [
                {
                    "price": "101.50",
                    "strength": "55",
                    "distance_pct": "99",
                }
            ],
        },
        15: {
            "score": "0.20",
            "close_price": "100",
            "support_levels": [
                {
                    "price": "99.50",
                    "strength": "82",
                    "distance_pct": "99",
                }
            ],
            "resistance_levels": [
                {
                    "price": "102.00",
                    "strength": "65",
                    "distance_pct": "0.01",
                }
            ],
        },
        60: {
            "score": "0.15",
            "close_price": "100",
            "support_levels": [
                {
                    "price": "99.20",
                    "strength": "75",
                    "distance_pct": "50",
                }
            ],
            "resistance_levels": [
                {
                    "price": "104.00",
                    "strength": "70",
                }
            ],
        },
        240: {
            "score": "0.30",
            "close_price": "100",
        },
        1440: {
            "score": "0.25",
            "close_price": "100",
        },
    }


def test_registry_marks_trend_pullback_as_research_only() -> None:
    definition = get_strategy_definition(
        TREND_PULLBACK_RESEARCH_GENOME
    )

    assert definition.strategy_type == "trend_pullback_v1"
    assert definition.research_only is True
    assert required_timeframes_for_genome(
        TREND_PULLBACK_RESEARCH_GENOME
    ) == (1, 5, 15, 60, 240, 1440)


def test_trend_pullback_buys_only_after_all_hierarchy_gates() -> None:
    signal = evaluate_registered_strategy(
        genome=TREND_PULLBACK_RESEARCH_GENOME,
        snapshots=_snapshots(),
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.BUY
    assert signal.snapshot["entry_allowed"] is True
    assert signal.snapshot["distance_method"] == (
        "rebased_from_absolute_level_price"
    )


def test_trend_pullback_rebases_levels_instead_of_trusting_stale_distance() -> None:
    signal = evaluate_registered_strategy(
        genome=TREND_PULLBACK_RESEARCH_GENOME,
        snapshots=_snapshots(),
        current_price=Decimal("100"),
    )

    assert signal is not None
    support = signal.snapshot["supports"]["15"]
    assert support is not None
    assert support["distance_pct"] == 0.5
    assert signal.snapshot["room_to_resistance_pct"]["15"] == 2.0


def test_trend_pullback_reclassifies_old_resistance_as_support() -> None:
    snapshots = _snapshots()
    snapshots[15]["support_levels"] = []
    snapshots[15]["resistance_levels"] = [
        {
            "price": "99.50",
            "strength": "82",
            "distance_pct": "99",
        },
        {
            "price": "102.00",
            "strength": "65",
            "distance_pct": "0.01",
        },
    ]

    signal = evaluate_registered_strategy(
        genome=TREND_PULLBACK_RESEARCH_GENOME,
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.BUY
    assert signal.snapshot["supports"]["15"]["price"] == 99.5
    assert signal.snapshot["supports"]["15"]["distance_pct"] == 0.5
    assert signal.snapshot["room_to_resistance_pct"]["15"] == 2.0


def test_trend_pullback_reclassifies_old_support_as_resistance() -> None:
    snapshots = _snapshots()
    snapshots[5]["support_levels"] = [
        {
            "price": "101.50",
            "strength": "55",
            "distance_pct": "88",
        }
    ]
    snapshots[5]["resistance_levels"] = []

    signal = evaluate_registered_strategy(
        genome=TREND_PULLBACK_RESEARCH_GENOME,
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.BUY
    assert signal.snapshot["room_to_resistance_pct"]["5"] == 1.5


def test_trend_pullback_waits_when_higher_timeframe_trend_is_not_allowed() -> None:
    snapshots = _snapshots()
    snapshots[1440]["score"] = "0.00"

    signal = evaluate_registered_strategy(
        genome=TREND_PULLBACK_RESEARCH_GENOME,
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.HOLD
    assert signal.score == Decimal("0")
    assert signal.snapshot["failed_gate"] == "higher_timeframe_trend"


def test_trend_pullback_requires_strong_support_close_to_price() -> None:
    snapshots = _snapshots()
    snapshots[15]["support_levels"][0]["strength"] = "60"
    snapshots[60]["support_levels"][0]["strength"] = "60"

    signal = evaluate_registered_strategy(
        genome=TREND_PULLBACK_RESEARCH_GENOME,
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.HOLD
    assert signal.score == Decimal("0")
    assert signal.snapshot["failed_gate"] == "strong_support_pullback"


def test_trend_pullback_rejects_nearby_local_resistance() -> None:
    snapshots = _snapshots()
    snapshots[5]["resistance_levels"][0]["price"] = "100.50"

    signal = evaluate_registered_strategy(
        genome=TREND_PULLBACK_RESEARCH_GENOME,
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.HOLD
    assert signal.score == Decimal("0")
    assert signal.snapshot["failed_gate"] == "room_to_resistance"


def test_trend_pullback_requires_bounce_on_both_short_timeframes() -> None:
    snapshots = _snapshots()
    snapshots[5]["momentum_10_pct"] = "-0.10"
    snapshots[5]["macd_histogram"] = "-0.05"

    signal = evaluate_registered_strategy(
        genome=TREND_PULLBACK_RESEARCH_GENOME,
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.HOLD
    assert signal.score == Decimal("0")
    assert signal.snapshot["failed_gate"] == "bounce_confirmation"


def test_trend_pullback_can_emit_exit_when_both_higher_timeframes_fail() -> None:
    snapshots = _snapshots()
    snapshots[240]["score"] = "-0.20"
    snapshots[1440]["score"] = "-0.30"

    signal = evaluate_registered_strategy(
        genome=TREND_PULLBACK_RESEARCH_GENOME,
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.SELL
    assert signal.snapshot["exit_signal"] == (
        "higher_timeframe_invalidation"
    )


def test_research_strategy_is_hard_blocked_from_paper_agent_signal() -> None:
    genome = deepcopy(TREND_PULLBACK_RESEARCH_GENOME)
    intelligence_run = {
        "quant_context": {
            "BTC/USD": {
                str(interval): snapshot
                for interval, snapshot in _snapshots().items()
            }
        },
        "outputs": [],
        "final_decisions": {},
    }

    signal = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=intelligence_run,
    )

    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["research_only"] is True
    assert signal.snapshot["paper_entry_allowed"] is False


def _research_rule_genome(
    *,
    direction: str = "long",
) -> dict:
    return {
        "lineage": "video-rule-test",
        "strategy_type": (
            RESEARCH_RULE_SPEC_V1.strategy_type
        ),
        "trading_style": "day",
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": direction,
            "entry_logic": "all",
            "exit_logic": "any",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "higher_high",
                    "operator": "eq",
                    "value": True,
                },
                {
                    "timeframe_minutes": 15,
                    "feature": "candle_color",
                    "operator": "eq",
                    "value": "bullish",
                },
            ],
            "exit_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "candle_color",
                    "operator": "eq",
                    "value": "bearish",
                }
            ],
        },
    }


def _resistance_overlay_genome() -> dict:
    base = _research_rule_genome()
    return {
        **deepcopy(base),
        "lineage": "video-rule-test-resistance-room-010",
        "strategy_type": (
            RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
        ),
        "research_only": True,
        "base_genome": base,
        "entry_gate_overlay": {
            "version": "resistance-room-gate-v1",
            "rule_family": "resistance_room_gate",
            "timeframes": [5, 15, 60],
            "min_distance_pct": 0.10,
            "missing_resistance_policy": "allow",
        },
    }


def _overlay_snapshots() -> dict[int, dict]:
    return {
        5: {
            "close_price": "100",
            "market_structure_version": "pivot-cluster-v1",
            "support_levels": [],
            "resistance_levels": [],
        },
        15: {
            "close_price": "100",
            "higher_high": True,
            "candle_color": "bullish",
            "market_structure_version": "pivot-cluster-v1",
            "support_levels": [],
            "resistance_levels": [
                {
                    "price": "100.20",
                    "strength": "60",
                }
            ],
        },
        60: {
            "close_price": "100",
            "market_structure_version": "pivot-cluster-v1",
            "support_levels": [],
            "resistance_levels": [],
        },
    }


def test_research_entry_gate_overlay_uses_base_plus_gate_timeframes() -> None:
    assert required_timeframes_for_genome(
        _resistance_overlay_genome()
    ) == (5, 15, 60)


def test_research_entry_gate_overlay_passes_when_room_is_sufficient() -> None:
    signal = evaluate_registered_strategy(
        genome=_resistance_overlay_genome(),
        snapshots=_overlay_snapshots(),
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.BUY
    gate = signal.snapshot["entry_gate_overlay"]
    assert gate["passed"] is True
    assert gate["resistance_present"] is True
    assert gate["resistance_timeframe"] == 15
    assert gate["resistance_room_pct"] == 0.2


def test_research_entry_gate_overlay_blocks_closest_resistance() -> None:
    snapshots = _overlay_snapshots()
    snapshots[5]["resistance_levels"] = [
        {
            "price": "100.08",
            "strength": "50",
        }
    ]

    signal = evaluate_registered_strategy(
        genome=_resistance_overlay_genome(),
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["failed_gate"] == (
        "resistance_room_gate"
    )
    gate = signal.snapshot["entry_gate_overlay"]
    assert gate["passed"] is False
    assert gate["resistance_timeframe"] == 5
    assert gate["resistance_room_pct"] == 0.08


def test_research_entry_gate_overlay_allows_missing_resistance() -> None:
    snapshots = _overlay_snapshots()
    for interval in (5, 15, 60):
        snapshots[interval]["resistance_levels"] = []
        snapshots[interval]["support_levels"] = []

    signal = evaluate_registered_strategy(
        genome=_resistance_overlay_genome(),
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.BUY
    gate = signal.snapshot["entry_gate_overlay"]
    assert gate["resistance_present"] is False
    assert gate["passed"] is True


def test_research_entry_gate_overlay_fails_closed_without_structure_context() -> None:
    snapshots = _overlay_snapshots()
    for interval in (5, 15, 60):
        snapshots[interval].pop(
            "market_structure_version",
            None,
        )
        snapshots[interval]["support_levels"] = []
        snapshots[interval]["resistance_levels"] = []
        for key in (
            "nearest_support",
            "nearest_support_strength",
            "nearest_support_distance_pct",
            "nearest_resistance",
            "nearest_resistance_strength",
            "nearest_resistance_distance_pct",
        ):
            snapshots[interval].pop(key, None)

    signal = evaluate_registered_strategy(
        genome=_resistance_overlay_genome(),
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["failed_gate"] == (
        "missing_resistance_structure_context"
    )
    gate = signal.snapshot["entry_gate_overlay"]
    assert gate["evaluated"] is False
    assert gate["structured_timeframes"] == []
    assert gate["passed"] is False


def test_research_entry_gate_overlay_preserves_base_exit() -> None:
    snapshots = _overlay_snapshots()
    snapshots[15]["higher_high"] = False
    snapshots[15]["candle_color"] = "bearish"

    signal = evaluate_registered_strategy(
        genome=_resistance_overlay_genome(),
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.SELL
    assert signal.snapshot["exit_triggered"] is True
    assert signal.snapshot["entry_gate_overlay"] == {
        "evaluated": False,
        "reason": "base_strategy_not_entering",
    }


def test_research_rule_spec_uses_dynamic_timeframes() -> None:
    genome = _research_rule_genome()

    assert required_timeframes_for_genome(
        genome
    ) == (15,)


def test_research_rule_spec_enters_when_all_rules_match() -> None:
    signal = evaluate_registered_strategy(
        genome=_research_rule_genome(),
        snapshots={
            15: {
                "close_price": "100",
                "higher_high": True,
                "candle_color": "bullish",
            }
        },
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.BUY
    assert signal.score == Decimal("1")
    assert signal.snapshot["entry_allowed"] is True
    assert all(
        item["passed"]
        for item in signal.snapshot["entry_rules"]
    )


def test_research_rule_spec_exit_is_any_rule() -> None:
    signal = evaluate_registered_strategy(
        genome=_research_rule_genome(),
        snapshots={
            15: {
                "close_price": "100",
                "higher_high": False,
                "candle_color": "bearish",
            }
        },
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.SELL
    assert signal.snapshot["exit_triggered"] is True


def test_research_rule_spec_blocks_short_in_long_spot_engine() -> None:
    signal = evaluate_registered_strategy(
        genome=_research_rule_genome(
            direction="short"
        ),
        snapshots={
            15: {
                "close_price": "100",
                "higher_high": True,
                "candle_color": "bullish",
            }
        },
        current_price=Decimal("100"),
    )

    assert signal is not None
    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["failed_gate"] == (
        "unsupported_direction_for_spot_backtest"
    )



def test_research_rule_spec_uses_verified_feature_adapter() -> None:
    genome = _research_rule_genome()
    genome["rule_spec"]["entry_rules"] = [
        {
            "timeframe_minutes": 15,
            "feature": (
                "close_above_previous_swing_high"
            ),
            "operator": "eq",
            "value": True,
        }
    ]
    genome["rule_spec"]["exit_rules"] = []
    genome["rule_spec"]["feature_adapters"] = {
        "close_above_previous_swing_high": verify_feature_spec(
            {
                "feature_key": (
                    "close_above_previous_swing_high"
                ),
                "mode": "derived_expression",
                "value_type": "boolean",
                "primitive_features": [
                    "candle_close",
                    "previous_swing_high",
                ],
                "expression": {
                    "op": "gt",
                    "args": [
                        {"field": "candle_close"},
                        {
                            "field": (
                                "previous_swing_high"
                            )
                        },
                    ],
                },
            }
        )
    }

    signal = evaluate_registered_strategy(
        genome=genome,
        snapshots={
            15: {
                "close_price": "101",
                "candle_close": "101",
                "previous_swing_high": "100",
            }
        },
        current_price=Decimal("101"),
    )

    assert signal is not None
    assert signal.action == TradeAction.BUY
    entry = signal.snapshot["entry_rules"][0]
    assert entry["passed"] is True
    assert entry["feature_source"] == "feature_adapter"
    assert entry["actual"] is True
