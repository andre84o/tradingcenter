from copy import deepcopy
from decimal import Decimal

from app.domain.models import TradeAction
from app.services.agent_strategy import evaluate_agent_signal
from app.services.strategy_registry import (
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
