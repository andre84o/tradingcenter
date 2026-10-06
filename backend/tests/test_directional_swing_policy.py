from decimal import Decimal

from app.services.directional_swing_policy import (
    MAX_HOLD_MINUTES,
    RECOVERY_START_MINUTES,
    evaluate_directional_swing_setup,
    get_directional_swing_profile,
)


def _snapshot(
    *,
    close: str = "100",
    support: str = "99",
    resistance: str = "105",
    strength: str = "80",
    support_distance: str = "1",
    resistance_distance: str = "5",
) -> dict:
    return {
        "close_price": close,
        "nearest_support": support,
        "nearest_support_strength": strength,
        "nearest_support_distance_pct": support_distance,
        "nearest_resistance": resistance,
        "nearest_resistance_strength": strength,
        "nearest_resistance_distance_pct": resistance_distance,
        "atr_14": "1",
        "ema_200_warmup_complete": True,
        "ema_200_distance_pct": "2",
        "macd_histogram": "0.2",
        "momentum_10_pct": "1",
        "rsi_14": "45",
        "rsi_divergence": "bullish",
        "liquidity_sweep_reclaim": True,
        "liquidity_sweep_low": "98.5",
        "liquidity_sweep_rejection": False,
        "liquidity_sweep_high": None,
        "higher_low": True,
        "lower_high": False,
        "market_structure_shift_bullish": True,
        "market_structure_shift_higher_low": "98.8",
        "market_structure_shift_bearish": False,
        "market_structure_shift_lower_high": None,
        "vwap_20": "101",
    }


def _short_snapshot() -> dict:
    row = _snapshot(
        close="100",
        support="95",
        resistance="101",
        support_distance="5",
        resistance_distance="1",
    )
    row.update(
        {
            "ema_200_distance_pct": "-2",
            "macd_histogram": "-0.2",
            "momentum_10_pct": "-1",
            "rsi_14": "55",
            "rsi_divergence": "bearish",
            "liquidity_sweep_reclaim": False,
            "liquidity_sweep_low": None,
            "liquidity_sweep_rejection": True,
            "liquidity_sweep_high": "101.5",
            "higher_low": False,
            "lower_high": True,
            "market_structure_shift_bullish": False,
            "market_structure_shift_higher_low": None,
            "market_structure_shift_bearish": True,
            "market_structure_shift_lower_high": "101.2",
            "vwap_20": "99",
        }
    )
    return row


def test_directional_policy_has_no_minimum_hold_and_eight_day_cap() -> None:
    profile = get_directional_swing_profile("momentum-day")

    assert profile["minimum_hold_minutes"] == 0
    assert profile["max_hold_minutes"] == MAX_HOLD_MINUTES
    assert MAX_HOLD_MINUTES == 8 * 24 * 60
    assert profile["recovery_start_minutes"] == RECOVERY_START_MINUTES
    assert profile["directions"] == ["long", "short"]
    assert profile["risk_per_trade_pct"] == "0.005"
    assert profile["maximum_allocation_pct"] == "0.25"
    assert profile["minimum_net_profit_pct"] == "2.00"
    assert profile["minimum_gross_room_pct"] == "3.00"
    assert profile["execution_authority"] is False


def test_momentum_can_open_long_near_support() -> None:
    snapshots = {
        15: _snapshot(),
        60: _snapshot(),
        240: _snapshot(),
    }

    result = evaluate_directional_swing_setup(
        lineage="momentum-day",
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert result["eligible"] is True
    assert result["direction"] == "long"
    assert Decimal(result["stop_loss_price_usd"]) < Decimal("100")
    assert result["risk_per_trade_pct"] == "0.005"
    assert result["maximum_allocation_pct"] == "0.25"
    assert Decimal(
        result["economic_room"]["distance_pct"]
    ) >= Decimal("3")


def test_momentum_can_open_short_near_resistance() -> None:
    snapshots = {
        15: _short_snapshot(),
        60: _short_snapshot(),
        240: _short_snapshot(),
    }

    result = evaluate_directional_swing_setup(
        lineage="momentum-day",
        snapshots=snapshots,
        current_price=Decimal("100"),
    )

    assert result["eligible"] is True
    assert result["direction"] == "short"
    assert Decimal(result["stop_loss_price_usd"]) > Decimal("100")


def test_conservative_requires_directional_liquidity_sweep() -> None:
    row = _snapshot()
    row["nearest_support_distance_pct"] = "0.5"
    row["liquidity_sweep_reclaim"] = False
    snapshots = {15: row, 60: row, 240: row}

    blocked = evaluate_directional_swing_setup(
        lineage="conservative-day",
        snapshots=snapshots,
        current_price=Decimal("100"),
    )
    assert blocked["eligible"] is False

    row["liquidity_sweep_reclaim"] = True
    allowed = evaluate_directional_swing_setup(
        lineage="conservative-day",
        snapshots=snapshots,
        current_price=Decimal("100"),
    )
    assert allowed["eligible"] is True
    assert allowed["direction"] == "long"


def test_macro_requires_market_structure_shift() -> None:
    row = _snapshot()
    row["market_structure_shift_bullish"] = False
    snapshots = {60: row, 240: row, 1440: row}

    blocked = evaluate_directional_swing_setup(
        lineage="macro-swing",
        snapshots=snapshots,
        current_price=Decimal("100"),
    )
    assert blocked["eligible"] is False

    row["market_structure_shift_bullish"] = True
    allowed = evaluate_directional_swing_setup(
        lineage="macro-swing",
        snapshots=snapshots,
        current_price=Decimal("100"),
    )
    assert allowed["eligible"] is True


def test_news_profile_fails_closed_without_event_context() -> None:
    row = _snapshot()
    row["atr_expansion"] = True

    result = evaluate_directional_swing_setup(
        lineage="news-reactive-day",
        snapshots={5: row, 15: row, 60: row},
        current_price=Decimal("100"),
    )

    assert result == {
        "eligible": False,
        "reason": "historical_event_context_required",
        "policy_version": "support-resistance-directional-swing-v1.1",
    }



def test_momentum_blocks_entry_without_three_percent_economic_room() -> None:
    row = _snapshot(
        resistance="102.5",
        resistance_distance="2.5",
    )
    snapshots = {
        15: dict(row),
        60: dict(row),
        240: dict(row),
    }

    result = evaluate_directional_swing_setup(
        lineage="momentum-day",
        snapshots=snapshots,
        current_price=Decimal("100"),
        friction_pct_by_direction={
            "long": Decimal("0.90"),
            "short": Decimal("0.90"),
        },
    )

    assert result["eligible"] is False
    assert result["reason"] == "insufficient_economic_room"
    assert (
        "long:insufficient_economic_room"
        in result["rejection_reasons"]
    )


def test_economic_room_includes_friction_plus_minimum_net_profit() -> None:
    row = _snapshot(
        resistance="103.2",
        resistance_distance="3.2",
    )
    snapshots = {
        15: dict(row),
        60: dict(row),
        240: dict(row),
    }

    allowed = evaluate_directional_swing_setup(
        lineage="momentum-day",
        snapshots=snapshots,
        current_price=Decimal("100"),
        friction_pct_by_direction={
            "long": Decimal("0.90"),
            "short": Decimal("0.90"),
        },
    )
    assert allowed["eligible"] is True
    assert Decimal(
        allowed["economic_room"][
            "minimum_required_room_pct"
        ]
    ) == Decimal("3.00")

    blocked = evaluate_directional_swing_setup(
        lineage="momentum-day",
        snapshots=snapshots,
        current_price=Decimal("100"),
        friction_pct_by_direction={
            "long": Decimal("1.50"),
            "short": Decimal("1.50"),
        },
    )
    assert blocked["eligible"] is False
    assert blocked["reason"] == "insufficient_economic_room"



def test_profile_override_changes_only_research_economic_room_gate() -> None:
    row = _snapshot(
        resistance="102.60",
        resistance_distance="2.60",
    )
    snapshots = {
        15: dict(row),
        60: dict(row),
        240: dict(row),
    }

    baseline = evaluate_directional_swing_setup(
        lineage="momentum-day",
        snapshots=snapshots,
        current_price=Decimal("100"),
        friction_pct_by_direction={
            "long": Decimal("0.90"),
            "short": Decimal("0.90"),
        },
    )
    assert baseline["eligible"] is False
    assert baseline["reason"] == "insufficient_economic_room"

    profile = get_directional_swing_profile("momentum-day")
    profile["minimum_gross_room_pct"] = "2.50"
    profile["minimum_net_profit_pct"] = "1.60"

    variant = evaluate_directional_swing_setup(
        lineage="momentum-day",
        snapshots=snapshots,
        current_price=Decimal("100"),
        friction_pct_by_direction={
            "long": Decimal("0.90"),
            "short": Decimal("0.90"),
        },
        profile_override=profile,
    )
    assert variant["eligible"] is True
    assert variant["economic_room"][
        "minimum_required_room_pct"
    ] == "2.50"
