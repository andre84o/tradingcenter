from datetime import datetime, timezone
from decimal import Decimal

from app.domain.models import BacktestMode
from app.services.backtest import (
    PreparedMultitimeframeBacktest,
)
from app.services.backtest_analysis import (
    build_atr_entry_risk_plan,
    build_breakout_retest_risk_plan,
    build_higher_low_risk_plan,
    build_liquidity_sweep_risk_plan,
    build_market_structure_entry_gate,
    build_market_structure_shift_risk_plan,
    build_structure_risk_plan,
    build_support_invalidation_risk_plan,
    build_support_entry_confirmation_gate,
    collect_entry_reward_risk_candidates,
    reward_risk_bucket,
    summarize_entry_reward_risk_candidates,
    summarize_market_structure_experiments,
)


def _snapshot(
    *,
    support_strength: str = "80",
    support_distance: str = "0.5",
    resistance_strength: str = "60",
    resistance_distance: str = "1.5",
) -> dict:
    return {
        "nearest_support_strength": support_strength,
        "nearest_support_distance_pct": support_distance,
        "nearest_resistance_strength": resistance_strength,
        "nearest_resistance_distance_pct": resistance_distance,
    }


def _context(
    snapshot_15: dict,
    snapshot_60: dict,
) -> dict:
    return {
        "snapshots": {
            15: snapshot_15,
            60: snapshot_60,
        }
    }


def test_strong_support_near_gate_uses_15m_or_60m() -> None:
    gate = build_market_structure_entry_gate(
        mode="strong_support_near",
        timeframes=(15, 60),
    )

    context = _context(
        _snapshot(
            support_strength="82",
            support_distance="0.6",
        ),
        _snapshot(
            support_strength="55",
            support_distance="0.4",
        ),
    )

    assert gate(context) is True


def test_no_near_strong_resistance_blocks_close_ceiling() -> None:
    gate = build_market_structure_entry_gate(
        mode="no_near_strong_resistance",
        timeframes=(15, 60),
    )

    context = _context(
        _snapshot(
            resistance_strength="88",
            resistance_distance="0.4",
        ),
        _snapshot(),
    )

    assert gate(context) is False


def test_support_advantage_requires_stronger_support() -> None:
    gate = build_market_structure_entry_gate(
        mode="support_stronger_than_resistance",
        timeframes=(15, 60),
    )

    assert gate(
        _context(
            _snapshot(
                support_strength="85",
                resistance_strength="70",
            ),
            _snapshot(
                support_strength="75",
                resistance_strength="65",
            ),
        )
    ) is True

    assert gate(
        _context(
            _snapshot(
                support_strength="65",
                resistance_strength="85",
            ),
            _snapshot(
                support_strength="60",
                resistance_strength="75",
            ),
        )
    ) is False


def test_support_confirmation_requires_both_timeframes() -> None:
    gate = build_market_structure_entry_gate(
        mode="support_confirmed_timeframes",
        timeframes=(15, 60),
    )

    assert gate(
        _context(
            _snapshot(
                support_strength="80",
                support_distance="0.5",
            ),
            _snapshot(
                support_strength="72",
                support_distance="0.9",
            ),
        )
    ) is True

    assert gate(
        _context(
            _snapshot(
                support_strength="80",
                support_distance="0.5",
            ),
            _snapshot(
                support_strength="68",
                support_distance="0.9",
            ),
        )
    ) is False


def test_market_structure_summary_reports_trade_quality() -> None:
    summary = summarize_market_structure_experiments(
        [
            {
                "variant": "A_runup_baseline",
                "return_pct": "-2",
                "max_drawdown_pct": "3",
                "trade_count": 4,
                "wins": 1,
                "losses": 3,
                "net_trade_pnl_usd": "-2",
                "entry_gate_rejections": 10,
            },
            {
                "variant": "A_runup_baseline",
                "return_pct": "1",
                "max_drawdown_pct": "1",
                "trade_count": 2,
                "wins": 1,
                "losses": 1,
                "net_trade_pnl_usd": "1",
                "entry_gate_rejections": 5,
            },
        ]
    )

    assert len(summary) == 1
    row = summary[0]
    assert row["total_trades"] == 6
    assert row["wins"] == 2
    assert row["losses"] == 4
    assert row["win_rate_pct"] == "33.33333333"
    assert row["mean_return_pct"] == "-0.50000000"
    assert row["mean_drawdown_pct"] == "2.00000000"
    assert row["total_net_trade_pnl_usd"] == "-1.00000000"
    assert row["mean_net_pnl_per_trade_usd"] == "-0.16666667"
    assert row["entry_gate_rejections"] == 15



def _confirmation_context(
    *,
    one_momentum: str = "0.20",
    five_momentum: str = "0.15",
    fifteen_score: str = "0.10",
    one_close: str = "101",
    one_vwap: str = "100",
    fifteen_macd_hist: str = "0.5",
) -> dict:
    return {
        "snapshots": {
            1: {
                "momentum_10_pct": one_momentum,
                "close_price": one_close,
                "vwap_20": one_vwap,
            },
            5: {
                "momentum_10_pct": five_momentum,
            },
            15: {
                "score": fifteen_score,
                "macd_histogram": fifteen_macd_hist,
            },
        }
    }


def test_support_confirmation_gate_keeps_base_gate() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="1m_momentum_positive",
        base_gate=lambda context: False,
    )

    assert gate(_confirmation_context()) is False


def test_support_confirmation_1m_momentum_requires_positive() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="1m_momentum_positive",
        base_gate=lambda context: True,
    )

    assert gate(_confirmation_context()) is True
    assert gate(
        _confirmation_context(one_momentum="-0.01")
    ) is False


def test_support_confirmation_above_vwap_requires_reclaim() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="1m_above_vwap",
        base_gate=lambda context: True,
    )

    assert gate(_confirmation_context()) is True
    assert gate(
        _confirmation_context(
            one_close="99",
            one_vwap="100",
        )
    ) is False


def test_support_confirmation_15m_macd_requires_positive() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="15m_macd_hist_positive",
        base_gate=lambda context: True,
    )

    assert gate(_confirmation_context()) is True
    assert gate(
        _confirmation_context(
            fifteen_macd_hist="-0.001",
        )
    ) is False


def test_support_confirmation_fast_bounce_needs_both_signals() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="fast_bounce_confirmation",
        base_gate=lambda context: True,
    )

    assert gate(_confirmation_context()) is True
    assert gate(
        _confirmation_context(one_momentum="-0.01")
    ) is False
    assert gate(
        _confirmation_context(
            one_close="99",
            one_vwap="100",
        )
    ) is False


def test_support_confirmation_multi_tf_needs_1m_and_5m_momentum() -> None:
    gate = build_support_entry_confirmation_gate(
        mode="multi_tf_momentum_confirmation",
        base_gate=lambda context: True,
    )

    assert gate(_confirmation_context()) is True
    assert gate(
        _confirmation_context(five_momentum="-0.01")
    ) is False


def _risk_context(
    *,
    price: str = "100",
    support_15: str = "98",
    resistance_15: str = "106",
    support_strength: str = "80",
    resistance_strength: str = "70",
) -> dict:
    return {
        "price": price,
        "snapshots": {
            15: {
                "nearest_support": support_15,
                "nearest_support_strength": support_strength,
                "nearest_resistance": resistance_15,
                "nearest_resistance_strength": resistance_strength,
            },
            60: {},
            240: {},
            1440: {},
        },
    }


def test_structure_risk_plan_places_stop_and_target_around_levels() -> None:
    plan = build_structure_risk_plan(
        timeframes=(15, 60, 240, 1440),
        stop_buffer_pct=Decimal("0.25"),
        target_buffer_pct=Decimal("0.10"),
    )
    result = plan(_risk_context())

    assert result["approved"] is True
    assert result["support_timeframe_minutes"] == 15
    assert result["resistance_timeframe_minutes"] == 15
    assert result["stop_loss_price_usd"] < Decimal("98")
    assert result["take_profit_price_usd"] < Decimal("106")
    assert result["take_profit_price_usd"] > Decimal("100")
    assert result["reward_risk"] > Decimal("2")


def test_structure_risk_plan_rejects_reward_risk_below_two() -> None:
    plan = build_structure_risk_plan(
        timeframes=(15,),
        min_reward_risk=Decimal("2"),
    )
    result = plan(
        _risk_context(
            support_15="98",
            resistance_15="103",
        )
    )

    assert result["approved"] is False
    assert result["reason"] == "reward_risk_below_minimum"
    assert result["reward_risk"] < Decimal("2")


def test_structure_risk_plan_rejects_missing_meaningful_support() -> None:
    plan = build_structure_risk_plan(
        timeframes=(15,),
        min_support_strength=Decimal("70"),
    )
    result = plan(_risk_context(support_strength="60"))

    assert result == {
        "approved": False,
        "reason": "no_meaningful_support",
    }


def test_structure_risk_plan_can_use_atr_buffer() -> None:
    context = _risk_context()
    context["snapshots"][15]["atr_14"] = "2"

    plan = build_structure_risk_plan(
        timeframes=(15,),
        stop_buffer_atr_multiple=Decimal("0.5"),
    )
    result = plan(context)

    assert result["approved"] is True
    assert result["stop_buffer_mode"] == "atr"
    assert result["stop_buffer_usd"] == Decimal("1.0")
    assert result["stop_loss_price_usd"] == Decimal("97.0")


def test_structure_risk_plan_requires_atr_when_atr_buffer_enabled() -> None:
    plan = build_structure_risk_plan(
        timeframes=(15,),
        stop_buffer_atr_multiple=Decimal("1"),
    )
    result = plan(_risk_context())

    assert result == {
        "approved": False,
        "reason": "missing_atr_for_structure_stop",
    }


def test_atr_entry_risk_plan_uses_entry_atr_distance() -> None:
    context = _risk_context()
    context["snapshots"][15]["atr_14"] = "2"

    plan = build_atr_entry_risk_plan(
        timeframe_minutes=15,
        atr_multiple=Decimal("2"),
        take_profit_rr=Decimal("2"),
    )
    result = plan(context)

    assert result["approved"] is True
    assert result["stop_loss_price_usd"] == Decimal("96")
    assert result["take_profit_price_usd"] == Decimal("108")
    assert result["stop_loss_pct"] == Decimal("0.04")
    assert result["atr_multiple"] == Decimal("2")


def test_atr_entry_risk_plan_fails_closed_without_atr() -> None:
    plan = build_atr_entry_risk_plan(
        timeframe_minutes=15,
        atr_multiple=Decimal("2"),
        take_profit_rr=Decimal("2"),
    )

    assert plan(_risk_context()) == {
        "approved": False,
        "reason": "missing_atr_for_dynamic_stop",
    }


def test_support_invalidation_risk_plan_uses_nearest_strong_support() -> None:
    context = _risk_context()
    context["snapshots"][15]["atr_14"] = "2"

    plan = build_support_invalidation_risk_plan(
        timeframes=(15, 60),
        min_support_strength=Decimal("70"),
        buffer_atr_multiple=Decimal("0.5"),
        take_profit_rr=Decimal("2.1"),
    )
    result = plan(context)

    assert result["approved"] is True
    assert result["support_price_usd"] == Decimal("98")
    assert result["stop_loss_price_usd"] == Decimal("97")
    assert result["take_profit_rr"] == Decimal("2.1")


def test_higher_low_risk_plan_uses_confirmed_higher_low() -> None:
    context = _risk_context()
    context["snapshots"][60] = {
        "higher_low": True,
        "swing_low": "94",
        "atr_14": "4",
    }
    context["snapshots"][240] = {
        "higher_low": True,
        "swing_low": "96",
        "atr_14": "3",
    }

    plan = build_higher_low_risk_plan(
        timeframes=(60, 240, 1440),
        buffer_atr_multiple=Decimal("0.5"),
        take_profit_rr=Decimal("2.2"),
    )
    result = plan(context)

    assert result["approved"] is True
    assert result["higher_low_timeframe_minutes"] == 240
    assert result["higher_low_price_usd"] == Decimal("96")
    assert result["stop_loss_price_usd"] == Decimal("94.5")
    assert result["take_profit_rr"] == Decimal("2.2")


def test_higher_low_risk_plan_fails_closed_without_confirmed_structure() -> None:
    plan = build_higher_low_risk_plan(
        timeframes=(60, 240, 1440),
    )

    assert plan(_risk_context()) == {
        "approved": False,
        "reason": "no_confirmed_higher_low_reference",
    }


def test_breakout_retest_risk_plan_uses_breakout_level() -> None:
    context = _risk_context()
    context["snapshots"][15].update(
        {
            "breakout_retest_confirmation": True,
            "breakout_retest_level": "98",
            "atr_14": "2",
        }
    )

    plan = build_breakout_retest_risk_plan(
        timeframe_minutes=15,
        buffer_atr_multiple=Decimal("0.5"),
        take_profit_rr=Decimal("2"),
    )
    result = plan(context)

    assert result["approved"] is True
    assert result["stop_loss_price_usd"] == Decimal("97")
    assert result["breakout_retest_level"] == Decimal("98")


def test_liquidity_sweep_risk_plan_uses_sweep_low() -> None:
    context = _risk_context()
    context["snapshots"][15].update(
        {
            "liquidity_sweep_reclaim": True,
            "liquidity_sweep_low": "97.5",
            "atr_14": "2",
        }
    )

    plan = build_liquidity_sweep_risk_plan(
        timeframe_minutes=15,
        buffer_atr_multiple=Decimal("0.25"),
        take_profit_rr=Decimal("2"),
    )
    result = plan(context)

    assert result["approved"] is True
    assert result["stop_loss_price_usd"] == Decimal("97.00")
    assert result["liquidity_sweep_low"] == Decimal("97.5")


def test_market_structure_shift_risk_plan_uses_shift_higher_low() -> None:
    context = _risk_context()
    context["snapshots"][240] = {
        "market_structure_shift_bullish": True,
        "market_structure_shift_higher_low": "94",
        "market_structure_shift_break_level": "97",
        "atr_14": "4",
    }

    plan = build_market_structure_shift_risk_plan(
        timeframe_minutes=240,
        buffer_atr_multiple=Decimal("0.5"),
        take_profit_rr=Decimal("2.2"),
    )
    result = plan(context)

    assert result["approved"] is True
    assert result["stop_loss_price_usd"] == Decimal("92.0")
    assert (
        result["market_structure_shift_higher_low"]
        == Decimal("94")
    )
    assert result["take_profit_rr"] == Decimal("2.2")


def test_structure_specific_risk_plans_fail_closed_without_signal() -> None:
    assert build_breakout_retest_risk_plan(
        timeframe_minutes=15,
    )(_risk_context())["approved"] is False

    assert build_liquidity_sweep_risk_plan(
        timeframe_minutes=15,
    )(_risk_context())["approved"] is False

    assert build_market_structure_shift_risk_plan(
        timeframe_minutes=240,
    )(_risk_context())["approved"] is False


def test_reward_risk_bucket_boundaries() -> None:
    assert reward_risk_bucket(Decimal("0.49")) == "lt_0_5"
    assert reward_risk_bucket(Decimal("0.5")) == "0_5_to_1"
    assert reward_risk_bucket(Decimal("1")) == "1_to_1_5"
    assert reward_risk_bucket(Decimal("1.5")) == "1_5_to_2"
    assert reward_risk_bucket(Decimal("2")) == "2_to_3"
    assert reward_risk_bucket(Decimal("3")) == "gte_3"


def test_collect_and_summarize_entry_reward_risk_candidates() -> None:
    now = datetime(
        2026,
        1,
        1,
        12,
        0,
        tzinfo=timezone.utc,
    )
    current = {
        "open_time": "2026-01-01T11:59:00+00:00",
        "close": "100",
    }
    snapshots = {
        15: {
            "score": "1",
            "bias": "bullish",
            "close_price": "100",
            "atr_14": "2",
            "nearest_support": "98",
            "nearest_support_strength": "80",
            "nearest_resistance": "103",
            "nearest_resistance_strength": "70",
        },
        60: {
            "score": "1",
            "bias": "bullish",
            "close_price": "100",
            "atr_14": "2",
        },
        240: {
            "score": "0",
            "bias": "bullish",
            "close_price": "100",
            "atr_14": "3",
        },
    }
    prepared = PreparedMultitimeframeBacktest(
        symbol="BTC/USD",
        base_interval_minutes=1,
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        ordered_sets={1: [current]},
        evaluation_points=[
            (current, now, snapshots),
        ],
        quant_snapshot_computations=0,
        vwap_estimated=False,
        evaluation_start=None,
        evaluation_end=None,
    )
    genome = {
        "entry_threshold": "0.1",
        "weights": {
            "quant": "1",
            "news": "0",
            "macro": "0",
            "chief": "0",
        },
        "timeframe_weights": {
            "15": "1",
            "60": "0",
            "240": "0",
        },
    }
    plan = build_structure_risk_plan(
        timeframes=(15,),
        min_reward_risk=Decimal("0"),
    )

    samples = collect_entry_reward_risk_candidates(
        prepared=prepared,
        genome=genome,
        entry_gate=lambda context: True,
        risk_plan=plan,
        mode=BacktestMode.RESEARCH,
    )
    assert len(samples) == 1
    assert samples[0]["reward_risk"] is not None
    assert samples[0]["regime"] == "trending_up"

    samples[0]["symbol"] = "BTC/USD"
    summary = summarize_entry_reward_risk_candidates(
        samples
    )
    assert len(summary) == 1
    assert summary[0]["symbol"] == "BTC/USD"
    assert summary[0]["candidates"] == 1
    assert sum(
        summary[0]["buckets"].values()
    ) == 1
