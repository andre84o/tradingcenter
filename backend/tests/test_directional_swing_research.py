from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services.backtest import PreparedMultitimeframeBacktest
from app.services.directional_swing_research import (
    _build_zone_lock,
    _risk_based_allocation_pct,
    _update_zone_lock_departure,
    _zone_reentry_decision,
    run_directional_swing_research,
)
from app.services.directional_swing_policy import (
    get_directional_swing_profile,
)


def _candle(
    opened_at: datetime,
    *,
    open_price: str,
    high: str,
    low: str,
    close: str,
) -> dict:
    return {
        "open_time": opened_at.isoformat(),
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
        "vwap": close,
        "volume_base": "10",
    }


def _long_snapshot() -> dict:
    return {
        "close_price": "100",
        "nearest_support": "99",
        "nearest_support_strength": "80",
        "nearest_support_distance_pct": "1",
        "nearest_resistance": "110",
        "nearest_resistance_strength": "80",
        "nearest_resistance_distance_pct": "10",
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
        "higher_low": True,
        "lower_high": False,
        "market_structure_shift_bullish": False,
        "market_structure_shift_bearish": False,
        "vwap_20": "99.5",
    }


def _short_snapshot() -> dict:
    return {
        "close_price": "100",
        "nearest_support": "90",
        "nearest_support_strength": "80",
        "nearest_support_distance_pct": "10",
        "nearest_resistance": "101",
        "nearest_resistance_strength": "80",
        "nearest_resistance_distance_pct": "1",
        "atr_14": "1",
        "ema_200_warmup_complete": True,
        "ema_200_distance_pct": "-2",
        "macd_histogram": "-0.2",
        "momentum_10_pct": "-1",
        "rsi_14": "55",
        "rsi_divergence": "bearish",
        "liquidity_sweep_reclaim": False,
        "liquidity_sweep_rejection": True,
        "liquidity_sweep_high": "101.5",
        "higher_low": False,
        "lower_high": True,
        "market_structure_shift_bullish": False,
        "market_structure_shift_bearish": False,
        "vwap_20": "100.5",
    }


def _prepared(
    *,
    candles: list[dict],
    first_snapshot: dict,
    second_snapshot: dict | None = None,
    second_now: datetime | None = None,
    base_interval_minutes: int = 1,
) -> PreparedMultitimeframeBacktest:
    first_now = (
        datetime.fromisoformat(candles[0]["open_time"])
        + timedelta(minutes=base_interval_minutes)
    )
    snapshots_a = {
        15: dict(first_snapshot),
        60: dict(first_snapshot),
        240: dict(first_snapshot),
        1440: dict(first_snapshot),
    }
    points = [(candles[0], first_now, snapshots_a)]
    if second_now is not None:
        snapshots_b = {
            15: dict(second_snapshot or first_snapshot),
            60: dict(second_snapshot or first_snapshot),
            240: dict(second_snapshot or first_snapshot),
            1440: dict(second_snapshot or first_snapshot),
        }
        points.append((candles[-1], second_now, snapshots_b))

    return PreparedMultitimeframeBacktest(
        symbol="BTC/USD",
        base_interval_minutes=base_interval_minutes,
        evaluation_interval_minutes=15,
        history_candles=240,
        min_candles=40,
        ordered_sets={base_interval_minutes: candles},
        evaluation_points=points,
        quant_snapshot_computations=0,
        vwap_estimated=False,
        evaluation_start=first_now,
        evaluation_end=second_now or first_now,
    )


def test_long_can_capture_fast_five_percent_move_without_minimum_hold() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = [
        _candle(
            start,
            open_price="100",
            high="100.2",
            low="99.8",
            close="100",
        ),
        _candle(
            start + timedelta(minutes=1),
            open_price="100",
            high="106",
            low="99.9",
            close="105.5",
        ),
    ]
    prepared = _prepared(
        candles=candles,
        first_snapshot=_long_snapshot(),
        second_now=start + timedelta(minutes=2),
    )

    result = run_directional_swing_research(
        prepared=prepared,
        lineage="momentum-day",
        initial_capital_usd=Decimal("1000"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    assert result["trade_count"] == 1
    trade = result["trades"][0]
    assert trade["direction"] == "long"
    assert trade["exit_reason"] == "hard_profit_capture_exit"
    assert Decimal(trade["holding_minutes"]) == Decimal("1")
    assert Decimal(trade["net_pnl_usd"]) > 0


def test_short_can_capture_fast_five_percent_drop() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = [
        _candle(
            start,
            open_price="100",
            high="100.2",
            low="99.8",
            close="100",
        ),
        _candle(
            start + timedelta(minutes=1),
            open_price="100",
            high="100.1",
            low="94",
            close="94.5",
        ),
    ]
    prepared = _prepared(
        candles=candles,
        first_snapshot=_short_snapshot(),
        second_now=start + timedelta(minutes=2),
    )

    result = run_directional_swing_research(
        prepared=prepared,
        lineage="momentum-day",
        initial_capital_usd=Decimal("1000"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    assert result["trade_count"] == 1
    trade = result["trades"][0]
    assert trade["direction"] == "short"
    assert trade["exit_reason"] == "hard_profit_capture_exit"
    assert Decimal(trade["holding_minutes"]) == Decimal("1")
    assert Decimal(trade["net_pnl_usd"]) > 0


def test_position_is_forced_closed_at_eight_days() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = []
    for hour in range(8 * 24 + 2):
        price = "100" if hour == 0 else "99.4"
        candles.append(
            _candle(
                start + timedelta(hours=hour),
                open_price=price,
                high="99.8" if hour else "100.2",
                low="99.2" if hour else "99.8",
                close=price,
            )
        )

    first_now = start + timedelta(hours=1)
    deadline = first_now + timedelta(days=8)
    prepared = _prepared(
        candles=candles,
        first_snapshot=_long_snapshot(),
        second_now=deadline,
        base_interval_minutes=60,
    )

    result = run_directional_swing_research(
        prepared=prepared,
        lineage="momentum-day",
        initial_capital_usd=Decimal("1000"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    assert result["trade_count"] == 1
    trade = result["trades"][0]
    assert trade["exit_reason"] == "max_hold_8d_exit"
    assert Decimal(trade["holding_minutes"]) == Decimal(
        str(8 * 24 * 60)
    )


def test_synthetic_short_is_explicitly_non_executable() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = [
        _candle(
            start,
            open_price="100",
            high="100",
            low="100",
            close="100",
        )
    ]
    prepared = _prepared(
        candles=candles,
        first_snapshot=_short_snapshot(),
    )

    result = run_directional_swing_research(
        prepared=prepared,
        lineage="momentum-day",
        initial_capital_usd=Decimal("1000"),
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert result["research_only"] is True
    assert result["synthetic_short"] is True
    assert result["short_funding_model"] == (
        "excluded_research_only"
    )
    assert result["execution_authority"] is False
    assert result["paper_mutation_allowed"] is False


def test_long_recovers_to_cost_adjusted_break_even_after_day_six() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = []
    for hour in range(6 * 24 + 3):
        if hour == 0:
            candles.append(
                _candle(
                    start,
                    open_price="100",
                    high="100.2",
                    low="99.8",
                    close="100",
                )
            )
            continue
        high = "99.8"
        close = "99.5"
        if hour >= 6 * 24 + 1:
            high = "101.5"
            close = "100.5"
        candles.append(
            _candle(
                start + timedelta(hours=hour),
                open_price="99.5",
                high=high,
                low="99.2",
                close=close,
            )
        )

    first_now = start + timedelta(hours=1)
    second_now = first_now + timedelta(days=6, hours=2)
    prepared = _prepared(
        candles=candles,
        first_snapshot=_long_snapshot(),
        second_now=second_now,
        base_interval_minutes=60,
    )

    result = run_directional_swing_research(
        prepared=prepared,
        lineage="momentum-day",
        initial_capital_usd=Decimal("1000"),
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert result["trade_count"] == 1
    trade = result["trades"][0]
    assert trade["exit_reason"] == "break_even_recovery_exit"
    assert abs(Decimal(trade["net_pnl_usd"])) < Decimal("0.01")
    assert Decimal(trade["holding_minutes"]) >= Decimal(
        str(6 * 24 * 60)
    )


def test_entry_window_end_blocks_new_tail_entries() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    first = _candle(
        start,
        open_price="100",
        high="100",
        low="100",
        close="100",
    )
    second = _candle(
        start + timedelta(minutes=15),
        open_price="100",
        high="100",
        low="100",
        close="100",
    )
    snapshot = _long_snapshot()
    prepared = PreparedMultitimeframeBacktest(
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        history_candles=240,
        min_candles=40,
        ordered_sets={1: [first, second]},
        evaluation_points=[
            (
                first,
                start + timedelta(minutes=1),
                {
                    15: snapshot,
                    60: snapshot,
                    240: snapshot,
                    1440: snapshot,
                },
            ),
            (
                second,
                start + timedelta(minutes=16),
                {
                    15: snapshot,
                    60: snapshot,
                    240: snapshot,
                    1440: snapshot,
                },
            ),
        ],
        quant_snapshot_computations=0,
        vwap_estimated=False,
        evaluation_start=start,
        evaluation_end=start + timedelta(minutes=16),
    )

    result = run_directional_swing_research(
        prepared=prepared,
        lineage="momentum-day",
        initial_capital_usd=Decimal("1000"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        entry_window_end=start,
    )

    assert result["trade_count"] == 0
    assert result["entry_window_end"] == start.isoformat()



def test_risk_based_sizing_reduces_allocation_for_wider_stop() -> None:
    narrow = {
        "direction": "long",
        "stop_loss_price_usd": "99",
        "risk_per_trade_pct": "0.005",
        "maximum_allocation_pct": "0.25",
    }
    wide = {
        **narrow,
        "stop_loss_price_usd": "96",
    }

    narrow_sizing = _risk_based_allocation_pct(
        setup=narrow,
        market_price=Decimal("100"),
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )
    wide_sizing = _risk_based_allocation_pct(
        setup=wide,
        market_price=Decimal("100"),
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    assert (
        Decimal("0")
        < wide_sizing["allocation_pct"]
        < narrow_sizing["allocation_pct"]
        <= Decimal("0.25")
    )
    assert (
        narrow_sizing["allocation_pct"]
        * narrow_sizing["estimated_stop_loss_fraction"]
        <= Decimal("0.005")
    )
    assert (
        wide_sizing["allocation_pct"]
        * wide_sizing["estimated_stop_loss_fraction"]
        <= Decimal("0.005")
    )


def test_structural_stop_creates_same_zone_reentry_lock() -> None:
    profile = get_directional_swing_profile("momentum-day")
    trade = {
        "direction": "long",
        "exit_reason": "structural_stop_exit",
        "closed_at": "2026-01-01T12:00:00+00:00",
        "setup": {
            "level": {
                "price": "99",
                "timeframe_minutes": 60,
                "distance_pct": "0.20",
            },
            "structure_event_tokens": ["sweep:old"],
        },
    }
    lock = _build_zone_lock(trade=trade)
    assert lock is not None

    zone_locks = {"long": lock}
    same_setup = {
        "direction": "long",
        "level": {
            "price": "99.1",
            "timeframe_minutes": 60,
            "distance_pct": "0.20",
        },
        "structure_event_tokens": ["sweep:old"],
    }
    blocked = _zone_reentry_decision(
        setup=same_setup,
        zone_locks=zone_locks,
        profile=profile,
    )
    assert blocked["blocked"] is True


def test_zone_lock_releases_on_new_structure_event() -> None:
    profile = get_directional_swing_profile("momentum-day")
    lock = {
        "direction": "long",
        "level_price_usd": "99",
        "level_timeframe_minutes": 60,
        "entry_structure_event_tokens": ["sweep:old"],
        "exit_reason": "structural_stop_exit",
        "locked_at": "2026-01-01T12:00:00+00:00",
        "departed": False,
    }
    result = _zone_reentry_decision(
        setup={
            "direction": "long",
            "level": {
                "price": "99.1",
                "timeframe_minutes": 60,
                "distance_pct": "0.20",
            },
            "structure_event_tokens": [
                "sweep:old",
                "sweep:new",
            ],
        },
        zone_locks={"long": lock},
        profile=profile,
    )
    assert result["blocked"] is False
    assert result["release_reason"] == "new_structure_event"


def test_zone_lock_releases_only_after_departure_and_retest() -> None:
    profile = get_directional_swing_profile("momentum-day")
    lock = {
        "direction": "long",
        "level_price_usd": "99",
        "level_timeframe_minutes": 60,
        "entry_structure_event_tokens": [],
        "exit_reason": "structural_stop_exit",
        "locked_at": "2026-01-01T12:00:00+00:00",
        "departed": False,
    }
    locks = {"long": lock}

    _update_zone_lock_departure(
        zone_locks=locks,
        current_price=Decimal("101"),
        profile=profile,
    )
    assert locks["long"]["departed"] is True

    still_away = _zone_reentry_decision(
        setup={
            "direction": "long",
            "level": {
                "price": "99",
                "timeframe_minutes": 60,
                "distance_pct": "1.00",
            },
            "structure_event_tokens": [],
        },
        zone_locks=locks,
        profile=profile,
    )
    assert still_away["blocked"] is True

    retest = _zone_reentry_decision(
        setup={
            "direction": "long",
            "level": {
                "price": "99",
                "timeframe_minutes": 60,
                "distance_pct": "0.30",
            },
            "structure_event_tokens": [],
        },
        zone_locks=locks,
        profile=profile,
    )
    assert retest["blocked"] is False
    assert retest["release_reason"] == "departed_then_retested"


def test_trade_audit_uses_risk_sizing_not_setup_score_allocation() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = [
        _candle(
            start,
            open_price="100",
            high="100.2",
            low="99.8",
            close="100",
        ),
        _candle(
            start + timedelta(minutes=1),
            open_price="100",
            high="106",
            low="99.9",
            close="105.5",
        ),
    ]
    prepared = _prepared(
        candles=candles,
        first_snapshot=_long_snapshot(),
        second_now=start + timedelta(minutes=2),
    )

    result = run_directional_swing_research(
        prepared=prepared,
        lineage="momentum-day",
        initial_capital_usd=Decimal("1000"),
        fee_bps=Decimal("40"),
        slippage_bps=Decimal("5"),
    )

    trade = result["trades"][0]
    sizing = trade["setup"]["sizing"]
    assert sizing["method"] == "cost_aware_stop_risk_v1"
    assert sizing["risk_per_trade_pct"] == "0.005"
    assert Decimal(sizing["allocation_pct"]) <= Decimal("0.25")
    assert Decimal(
        sizing["estimated_stop_loss_usd"]
    ) <= Decimal("5.00000001")
