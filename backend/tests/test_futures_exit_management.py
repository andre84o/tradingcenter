"""Futures engine v2: exit management, risk sizing and the futures_risk plan.

docs/multi-venue-inventory.md, "Futures-motorn v2: stopp, delutgång,
trailing och risk-%". Hand-computed on the P8c1 fixtures: 0.01 BTC
contracts, 10 000 capital, 5 bps taker fee, no slippage.
"""
from datetime import timedelta
from decimal import Decimal

import pytest

from app.domain.models import TradeAction
from app.domain.trading import PositionSide
from app.services import futures_research_validation as validation
from app.services.futures_backtest import FuturesSignal
from app.services.futures_research_validation import (
    FuturesValidationRefused,
    _futures_risk_signal,
    futures_risk_for_genome,
    futures_strategy_plan,
)
from tests.test_futures_backtest import HOUR, SHORT, T0, bars, config, run

D = Decimal


def short_open(**values):
    return FuturesSignal("open", stop_loss_pct=D("2"), **values)


def test_partial_take_profit_then_locked_stop_short_by_hand():
    # Entry 50 000, stop 2 % = 51 000, R = 1 000. Partial 50 % at 1R
    # (49 000): 9 of 19 contracts; stop locked at entry - 0.2R = 49 800.
    trade = bars(["50000", "49500", "49700", "49700"],
                 lows=["50000", "48900", "49600", "49700"],
                 highs=["50000", "49500", "49900", "49700"])
    result = run(cfg=config(SHORT), trade=trade, signals={T0: short_open(
        partial_at_r=D("1"), partial_fraction=D("0.5"), lock_r=D("0.2"))})
    [row] = result["closed_trades"]
    assert row["exit_reason"] == "stop_loss" and D(row["exit_price"]) == D("49800")
    [partial] = row["partial_exits"]
    assert partial["contracts"] == "9" and D(partial["exit_price"]) == D("49000")
    assert (row["contracts"], row["contracts_at_close"]) == ("19", "10")
    # 9 x 0.01 x 1 000 - 2.205 + 10 x 0.01 x 200 - 2.49 - entry fee 4.75
    assert D(row["net_pnl"]) == D("87.795") + D("17.51") - D("4.75")
    assert D(row["fees"]) == D("4.75") + D("2.205") + D("2.49")


def test_trailing_stop_follows_the_best_mark_after_activation_short():
    # Trail 1 % of entry (500) from the lowest mark, active after 1R.
    trade = bars(["50000", "49000", "49200", "49200"],
                 lows=["50000", "48800", "49000", "49200"],
                 highs=["50000", "49000", "49400", "49200"],
                 opens=["50000", "50000", "49000", "49200"])
    result = run(cfg=config(SHORT), trade=trade, signals={T0: short_open(
        trail_activation_r=D("1"), trail_distance_pct=D("1"))})
    [row] = result["closed_trades"]
    assert row["exit_reason"] == "stop_loss" and D(row["exit_price"]) == D("49300")
    assert D(row["net_pnl"]) == D("0.19") * D("700") - D("0.19") * D("49300") * D("0.0005") - D("4.75")


def test_trail_never_loosens_and_waits_for_its_activation():
    trade = bars(["50000", "49800", "50400", "50400"],
                 lows=["50000", "49700", "49800", "50400"],
                 highs=["50000", "49800", "50500", "50400"])
    # 300 of excursion < 1R: the trail is never active, the stop stays 51 000.
    result = run(cfg=config(SHORT), trade=trade, signals={T0: short_open(
        trail_activation_r=D("1"), trail_distance_pct=D("0.5"))})
    [row] = result["closed_trades"]
    assert row["exit_reason"] == "end_of_data" and row["stop_loss_price"] == "51000.00"


def test_risk_percent_sizes_the_position_and_never_exceeds_the_budget():
    # 1 % of 10 000 lost at a 2 % stop -> 5 000 notional = 10 contracts.
    result = run(cfg=config(SHORT), signals={T0: short_open(risk_pct=D("1")),
                                              T0 + 2 * HOUR: FuturesSignal("close")})
    assert D(result["closed_trades"][0]["contracts"]) == 10
    capped = run(cfg=config(SHORT), signals={T0: short_open(risk_pct=D("5")),
                                              T0 + 2 * HOUR: FuturesSignal("close")})
    assert capped["closed_trades"][0]["contracts"] == "19"  # margin budget
    refused = run(cfg=config(SHORT), signals={T0: short_open(risk_pct=D("0"))})
    assert refused["rejections"][0]["reason"] == "risk_sizing_invalid"


def test_an_exit_signal_can_take_only_the_partial():
    trade = bars(["50000", "49800", "49700", "49700"])
    result = run(cfg=config(SHORT), trade=trade, signals={
        T0: short_open(partial_at_r=D("5"), partial_fraction=D("0.6")),
        T0 + HOUR: FuturesSignal("partial"),
        T0 + 2 * HOUR: FuturesSignal("partial"),  # already taken: ignored
    })
    [row] = result["closed_trades"]
    assert len(row["partial_exits"]) == 1
    assert row["partial_exits"][0]["reason"] == "partial_signal"
    assert row["exit_reason"] == "end_of_data"


def test_one_lot_cannot_be_split_but_the_stop_is_still_locked():
    trade = bars(["50000", "49500", "49700", "49700"],
                 lows=["50000", "48900", "49600", "49700"],
                 highs=["50000", "49500", "49900", "49700"])
    result = run(cfg=config(SHORT, initial_capital=D("600")), trade=trade,
                 signals={T0: short_open(partial_at_r=D("1"), partial_fraction=D("0.5"),
                                         lock_r=D("0.2"))})
    [row] = result["closed_trades"]
    assert row["contracts"] == "1"
    assert row["partial_exits"][0]["reason"] == "partial_below_lot"
    assert row["exit_reason"] == "stop_loss" and D(row["exit_price"]) == D("49800")


def test_a_signal_without_v2_fields_behaves_as_before():
    plain = run(cfg=config(SHORT), signals={T0: short_open(),
                                            T0 + 2 * HOUR: FuturesSignal("close")})
    [row] = plain["closed_trades"]
    assert row["partial_exits"] == [] and row["contracts"] == row["contracts_at_close"]


# The futures_risk plan ---------------------------------------------------------------

def risk(**values):
    base = {"policy_version": "futures-risk-v1",
            "stop": {"type": "swing", "lookback_bars": 3, "buffer_atr": 0.35,
                     "min_atr": 1.1, "max_atr": 2.3}}
    base.update(values)
    return base


def test_futures_risk_is_validated_and_bounded():
    plan = futures_risk_for_genome({"futures_risk": risk(
        take_profit_rr=None, partial_exit={"at_r": 1.4, "fraction": 0.45}, lock_r=0.2,
        trail={"atr_multiple": 2, "activation_r": 1.4}, risk_per_trade_pct=0.9,
        exit_confirm_bars=2)})
    assert plan["stop"]["min_atr"] == D("1.1") and plan["exit_confirm_bars"] == 2
    assert plan["partial_exit"] == {"at_r": D("1.4"), "fraction": D("0.45")}
    assert futures_risk_for_genome({}) is None
    for bad in (
        risk(policy_version="x"),
        risk(stop={"type": "swing", "lookback_bars": 1, "min_atr": 1, "max_atr": 2}),
        risk(stop={"type": "swing", "lookback_bars": 5, "min_atr": 2, "max_atr": 1}),
        risk(stop={"type": "percent"}),
        risk(partial_exit={"at_r": 1, "fraction": 1}),
        risk(lock_r=0.2),  # needs a partial
        risk(exit_signal_action="partial"),  # needs a partial
        risk(risk_per_trade_pct=6),
        risk(exit_confirm_bars=0),
        risk(leverage=3),  # unknown key
    ):
        with pytest.raises(FuturesValidationRefused):
            futures_risk_for_genome({"futures_risk": bad})


def _rows(highs, lows):
    return [{"open_time": T0 + i * HOUR, "high": D(h), "low": D(l)}
            for i, (h, l) in enumerate(zip(highs, lows))]


def test_swing_stop_is_above_the_recent_high_and_refused_outside_its_atr_band():
    plan = futures_risk_for_genome({"futures_risk": risk(take_profit_rr=2)})
    rows = _rows(["101", "103", "102", "100"], ["99", "100", "99", "98"])
    # Highest high of the last 3 bars (103) + 0.35 x ATR 2 = 103.7; price 100.
    signal = _futures_risk_signal(plan, side=SHORT, price=D("100"),
                                  snapshot={"atr_14": "2"}, bars=rows, index=3)
    assert signal.stop_loss_pct == D("3.7") and signal.take_profit_pct == D("7.4")
    # 3.7 / 1 ATR = 3.7 ATR > 2.3: refused; too little history: refused.
    assert _futures_risk_signal(plan, side=SHORT, price=D("100"), snapshot={"atr_14": "1"},
                                bars=rows, index=3) is None
    assert _futures_risk_signal(plan, side=SHORT, price=D("100"), snapshot={"atr_14": "2"},
                                bars=rows, index=1) is None
    assert _futures_risk_signal(plan, side=SHORT, price=D("100"), snapshot={},
                                bars=rows, index=3) is None
    # LONG mirrors it below the lowest low.
    long_signal = _futures_risk_signal(plan, side=PositionSide.LONG, price=D("101"),
                                       snapshot={"atr_14": "2"}, bars=rows, index=3)
    assert long_signal.stop_loss_pct == (D("101") - (D("98") - D("0.7"))) / D("101") * 100


def test_a_capped_swing_stop_is_placed_at_its_ceiling_instead_of_refused():
    rows = _rows(["101", "103", "102", "100"], ["99", "100", "99", "98"])
    capped = futures_risk_for_genome({"futures_risk": risk(stop={
        "type": "swing", "lookback_bars": 3, "buffer_atr": 0.35, "min_atr": 1.1,
        "max_atr": 2.3, "over_max": "cap"})})
    # 3.7 / 1 ATR = 3.7 ATR > 2.3: placed at 2.3 ATR = 2.3 % of 100.
    signal = _futures_risk_signal(capped, side=SHORT, price=D("100"),
                                  snapshot={"atr_14": "1"}, bars=rows, index=3)
    assert signal.stop_loss_pct == D("2.3")
    # Too close still refuses: (103 + 0.35 x 5 - 100) / 5 = 0.95 ATR < 1.1.
    assert _futures_risk_signal(capped, side=SHORT, price=D("100"), snapshot={"atr_14": "5"},
                                bars=rows, index=3) is None
    with pytest.raises(FuturesValidationRefused):
        futures_risk_for_genome({"futures_risk": risk(stop={
            "type": "swing", "lookback_bars": 3, "min_atr": 1, "max_atr": 2,
            "over_max": "widen"})})


def test_a_genome_with_futures_risk_needs_no_research_entry_risk():
    genome = {"strategy_type": "research_rule_spec_v1", "futures_risk": risk(),
              "rule_spec": {"direction": "short", "entry_rules": [
                  {"timeframe_minutes": 60, "feature": "rsi_14", "operator": "gt", "value": 68}],
                  "exit_rules": []}}
    plan = futures_strategy_plan({"id": "x", "strategy_type": "research_rule_spec_v1",
                                  "genome": genome})
    assert plan["entry_risk_plan"] is None and plan["futures_risk"]["stop"]["type"] == "swing"


def test_exit_rules_must_hold_on_consecutive_candles(monkeypatch):
    sequence = iter([TradeAction.SELL, TradeAction.HOLD, TradeAction.SELL, TradeAction.SELL])

    class Prepared:
        evaluation_points = [({"open_time": T0 + i * HOUR, "close": "100"}, None, {})
                             for i in range(4)]

    monkeypatch.setattr(validation, "prepare_multitimeframe_backtest", lambda **_: Prepared())
    monkeypatch.setattr(validation, "evaluate_registered_strategy",
                        lambda **_: type("S", (), {"action": next(sequence)})())
    monkeypatch.setattr(validation, "_feature_history", lambda *a: {})
    plan = {"genome": {"rule_spec": {"direction": "short"}}, "side": SHORT,
            "base_interval": 60, "evaluation_interval": 60, "history_candles": 10,
            "futures_risk": {"exit_confirm_bars": 2, "exit_signal_action": "partial"}}
    signals, counts = validation.futures_signals(
        plan=plan, candle_sets={60: []}, symbol="BTC/USD:XPERP",
        start=T0, end=T0 + timedelta(hours=4), min_candles=1)
    assert list(signals) == [T0 + 3 * HOUR]  # the second SELL in a row
    assert signals[T0 + 3 * HOUR].action == "partial" and counts["exits"] == 1
