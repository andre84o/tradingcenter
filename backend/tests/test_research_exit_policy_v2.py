"""research-exit-policy-v2: scale-out, move-to-breakeven and ATR trailing.

Every expected number below is derived by hand from the candle path and
the policy, independently of the implementation:

entry 100, initial stop 98  ->  R = 2 per unit
partial_exit  trigger_r 1, fraction 0.5   ->  scale-out at 100 + 1 x 2 = 102
breakeven     trigger_r 1, offset_r 0.1   ->  stop to 100 + 0.1 x 2 = 100.2
atr_trail     atr_multiple 2, ATR 1       ->  stop = high since entry - 2

The v1 trailing policy and every non-research strategy type are untouched;
that is covered by the existing replay tests and the agent-score baselines,
which do not change.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.models import BacktestMode
from app.services.backtest import (
    _new_research_exit_v2_state,
    _scan_research_exit_v2,
    run_multitimeframe_backtest,
)
from app.services.backtest_analysis import build_research_entry_risk_plan
from app.services.strategy_registry import (
    normalize_research_exit_policy,
    required_timeframes_for_genome,
)
from tests.prepared_backtests import REPLAY_GROUP, prepared_series

pytestmark = REPLAY_GROUP

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
V2 = "research-exit-policy-v2"
FULL = {
    "policy_version": V2,
    "partial_exit": {"trigger_r": 1, "fraction": 0.5},
    "breakeven": {"trigger_r": 1, "offset_r": 0.1},
    "atr_trail": {"atr_multiple": 2, "atr_timeframe": 15},
}


def _path(rows: list[tuple[str, str, str]]):
    candles, closes = [], []
    opened = START
    for open_, high, low in rows:
        candles.append(
            {"open_time": opened.isoformat(), "open": open_, "high": high, "low": low, "close": open_}
        )
        opened += timedelta(minutes=15)
        closes.append(opened)
    return candles, closes


def _scan(candles, closes, state, policy, *, after=None, take_profit=None, allow_partial=True):
    return _scan_research_exit_v2(
        base_candles=candles,
        base_close_times=closes,
        after=after or START,
        through=closes[-1],
        state=state,
        policy=normalize_research_exit_policy(policy),
        take_profit=take_profit,
        allow_partial=allow_partial,
    )


def _state(atr="1"):
    return _new_research_exit_v2_state(
        entry_price=Decimal("100"), initial_stop=Decimal("98"), atr_value=Decimal(atr)
    )


# --- normalisation ----------------------------------------------------------


def test_v2_policy_normalises_every_block_to_strings():
    assert normalize_research_exit_policy(FULL) == {
        "policy_version": V2,
        "partial_exit": {"trigger_r": "1", "fraction": "0.5"},
        "breakeven": {"trigger_r": "1", "offset_r": "0.1"},
        "atr_trail": {"atr_multiple": "2", "atr_timeframe": 15},
    }
    # offset_r defaults to 0 (exact breakeven)
    only_be = normalize_research_exit_policy({"policy_version": V2, "breakeven": {"trigger_r": 1}})
    assert only_be["breakeven"] == {"trigger_r": "1", "offset_r": "0"}


@pytest.mark.parametrize(
    "policy",
    [
        {"policy_version": V2},  # nothing configured
        {"policy_version": V2, "partial_exit": {"trigger_r": 1}},  # incomplete block fails closed
        {"policy_version": V2, "partial_exit": {"trigger_r": 1, "fraction": 1}},
        {"policy_version": V2, "partial_exit": {"trigger_r": 0, "fraction": 0.5}},
        {"policy_version": V2, "breakeven": {"trigger_r": 1, "offset_r": 1}},
        {"policy_version": V2, "breakeven": {"trigger_r": 1, "offset_r": -0.1}},
        {"policy_version": V2, "atr_trail": {"atr_multiple": 2}},
        {"policy_version": V2, "atr_trail": {"atr_multiple": 0, "atr_timeframe": 15}},
        {"policy_version": V2, "atr_trail": {"atr_multiple": 2, "atr_timeframe": "15"}},
        {"policy_version": V2, "activation_pct": 0.01},  # trail_pct missing
        {"policy_version": V2, "breakeven": {"trigger_r": 1, "extra": 1}},
        {**FULL, "unknown": 1},
    ],
)
def test_malformed_v2_policy_fails_closed(policy):
    with pytest.raises(ValueError, match="research_exit_policy"):
        normalize_research_exit_policy(policy)


def test_v1_policy_validation_is_unchanged():
    v1 = {"policy_version": "profit-protection-trailing-v1", "activation_pct": 0.01, "trail_pct": 0.01}
    assert normalize_research_exit_policy(v1) == {
        "policy_version": "profit-protection-trailing-v1",
        "activation_pct": "0.01",
        "trail_pct": "0.01",
    }
    with pytest.raises(ValueError, match="unknown keys"):
        normalize_research_exit_policy({**v1, "partial_exit": {"trigger_r": 1, "fraction": 0.5}})


def test_atr_trail_timeframe_is_loaded_for_the_replay():
    genome = {
        "strategy_type": "research_rule_spec_v1",
        "rule_spec": {"entry_rules": [{"timeframe_minutes": 15}], "exit_rules": []},
        "research_exit_policy": {**FULL, "atr_trail": {"atr_multiple": 2, "atr_timeframe": 60}},
    }
    assert 60 in required_timeframes_for_genome(genome)


# --- the scan, candle by candle --------------------------------------------


def test_full_policy_path_scale_out_breakeven_then_atr_trail_exit():
    candles, closes = _path(
        [
            ("100", "101", "99.5"),    # c1: hw 101 -> trail 99 (> 98)
            ("101", "102.5", "100.8"),  # c2: scale-out at 102, BE 100.2, hw 102.5 -> trail 100.5
            ("102", "103", "101"),      # c3: hw 103 -> trail 101
            ("101.5", "101.8", "100.9"),  # c4: low 100.9 <= 101 -> exit at 101
        ]
    )
    state = _state()

    first = _scan(candles, closes, state, FULL)
    assert first["kind"] == "partial"
    assert Decimal(first["market_price_usd"]) == Decimal("102")
    assert first["partial_exit_r"] == "1" and first["partial_exit_fraction"] == "0.5"
    assert first["trigger_time"] == closes[1]
    # same candle already raised the stop: breakeven 100.2, then trail 100.5
    assert state["stop"] == Decimal("100.5") and state["stop_source"] == "atr_trail"

    second = _scan(candles, closes, state, FULL, after=first["resume_after"])
    assert second["kind"] == "exit"
    assert second["reason"] == "research_atr_trailing_stop_exit"
    assert Decimal(second["market_price_usd"]) == Decimal("101")
    assert second["trigger_time"] == closes[3]

    events = [e["event"] for e in state["events"]]
    assert events == ["atr_trail_update", "breakeven", "atr_trail_update", "atr_trail_update"]
    breakeven = next(e for e in state["events"] if e["event"] == "breakeven")
    assert breakeven["breakeven_stop_price"] == "100.2"
    assert breakeven["breakeven_triggered_at_r"] == "1"
    trail_prices = [Decimal(e["atr_trail_stop_price"]) for e in state["events"] if e["event"] == "atr_trail_update"]
    assert trail_prices == [Decimal("99"), Decimal("100.5"), Decimal("101")]


def test_a_stop_raised_in_a_candle_never_stops_that_same_candle():
    # c1 reaches +1R (BE to 100.2) and its low is 100.1, below the new stop.
    candles, closes = _path([("100", "102", "100.1"), ("101", "101.5", "100.6")])
    state = _state()
    hit = _scan(candles, closes, state, {"policy_version": V2, "breakeven": {"trigger_r": 1, "offset_r": 0.1}})
    assert hit is None
    assert state["stop"] == Decimal("100.2")
    # next candle's low 100.6 is above it as well: still open
    assert state["stop_source"] == "breakeven"


def test_breakeven_stop_exit_is_labelled():
    candles, closes = _path([("100", "102", "100.5"), ("100.4", "100.6", "100.1")])
    state = _state()
    hit = _scan(candles, closes, state, {"policy_version": V2, "breakeven": {"trigger_r": 1, "offset_r": 0.1}})
    assert hit["reason"] == "research_breakeven_stop_exit"
    # gap below the stop fills at the open: min(100.2, 100.4) = 100.2
    assert Decimal(hit["market_price_usd"]) == Decimal("100.2")


def test_stop_never_moves_down():
    # trail is above breakeven when BE triggers: BE must not lower it
    candles, closes = _path([("100", "103", "100"), ("102.9", "103", "102")])
    state = _state(atr="0.5")
    policy = {
        "policy_version": V2,
        "breakeven": {"trigger_r": 1.5, "offset_r": 0},
        "atr_trail": {"atr_multiple": 2, "atr_timeframe": 15},
    }
    _scan(candles, closes, state, policy)
    # c1: BE trigger 103 -> 100, then trail 103 - 1 = 102 raises it
    assert state["stop"] == Decimal("102")
    be = next(e for e in state["events"] if e["event"] == "breakeven")
    assert be["stop_raised"] is True
    # a breakeven firing after the trail is higher reports stop_raised False
    state2 = _state(atr="0.5")
    candles2, closes2 = _path([("100", "102.9", "100"), ("102.8", "103", "102.5")])
    _scan(candles2, closes2, state2, policy)
    be2 = next(e for e in state2["events"] if e["event"] == "breakeven")
    assert be2["stop_raised"] is False
    assert state2["stop"] == Decimal("102")


def test_atr_trail_wins_over_percent_trail():
    candles, closes = _path([("100", "104", "100")])
    state = _state(atr="1")
    policy = {
        "policy_version": V2,
        "activation_pct": 0.01,
        "trail_pct": 0.001,  # percent trail would be 103.896
        "atr_trail": {"atr_multiple": 2, "atr_timeframe": 15},
    }
    _scan(candles, closes, state, policy)
    assert state["stop"] == Decimal("102") and state["stop_source"] == "atr_trail"


def test_percent_trail_in_v2_matches_v1_arithmetic():
    candles, closes = _path([("100", "102", "100"), ("101.9", "102", "100.9")])
    state = _state()
    policy = {"policy_version": V2, "activation_pct": 0.01, "trail_pct": 0.01}
    hit = _scan(candles, closes, state, policy)
    # hw 102 >= 101 activates; stop 102 x 0.99 = 100.98; c2 low 100.9 -> exit
    assert hit["reason"] == "research_trailing_stop_exit"
    assert Decimal(hit["market_price_usd"]) == Decimal("100.98")


def test_take_profit_and_stop_first_tie_break_are_kept():
    candles, closes = _path([("100", "103", "97.5")])
    hit = _scan(candles, closes, _state(), {"policy_version": V2, "breakeven": {"trigger_r": 1}}, take_profit=Decimal("103"))
    assert hit["reason"] == "stop_loss_exit"
    assert hit["tie_break_rule"] == "stop_first_conservative"
    assert Decimal(hit["market_price_usd"]) == Decimal("98")


def test_no_valid_initial_stop_disables_r_based_mechanisms():
    candles, closes = _path([("100", "110", "100")])
    state = _new_research_exit_v2_state(entry_price=Decimal("100"), initial_stop=None, atr_value=Decimal("1"))
    hit = _scan(candles, closes, state, FULL)
    assert hit is None
    assert state["r_unit"] is None
    assert not state["partial_done"] and not state["breakeven_done"]
    # the ATR trail is not R-based and still runs
    assert state["stop"] == Decimal("108")


def test_partial_is_deferred_while_a_liquidity_order_is_pending():
    candles, closes = _path([("100", "102.5", "100.8")])
    state = _state()
    hit = _scan(candles, closes, state, FULL, allow_partial=False)
    assert hit is None and state["partial_done"] is False


# --- through the replay engine ---------------------------------------------


def _wave(count: int) -> list[dict]:
    """40 candles up, 40 down by 0.25; high/low +-1 so ATR(14) is 2."""
    rows, opened = [], START
    for index in range(count):
        step = index % 80
        price = Decimal(100) + Decimal(step if step < 40 else 80 - step) * Decimal("0.25")
        rows.append(
            {
                "open_time": opened.isoformat(),
                "open": str(price),
                "high": str(price + 1),
                "low": str(price - 1),
                "close": str(price + Decimal("0.2")),
                "vwap": str(price),
                "volume_base": "100",
                "trade_count": 100,
            }
        )
        opened += timedelta(minutes=15)
    return rows


def _genome(policy):
    return {
        "lineage": "research-exit-v2-test",
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "day",
        "stop_loss_pct": 0.02,
        "take_profit_rr": 1.5,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.2,
        "max_drawdown_pct": 0.5,
        "cooldown_minutes": 0,
        "min_confidence": 0.1,
        "research_entry_risk": {
            "policy_version": "atr-entry-risk-v1",
            "atr_timeframe_minutes": 15,
            "atr_multiple": 2,
            "take_profit_rr": None,
        },
        "research_exit_policy": policy,
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "long",
            "entry_logic": "all",
            "exit_logic": "any",
            "required_features": [],
            "entry_rules": [
                {"timeframe_minutes": 15, "feature": "candle_color", "operator": "eq", "value": "bullish"}
            ],
            "exit_rules": [],
        },
    }


def _run(policy):
    genome = _genome(policy)
    candles = _wave(1200)
    return run_multitimeframe_backtest(
        candle_sets={15: candles},
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),
        mode=BacktestMode.RESEARCH,
        evaluation_interval_minutes=15,
        history_candles=120,
        min_candles=40,
        entry_risk_plan=build_research_entry_risk_plan(genome["research_entry_risk"]),
        research_exit_policy=policy,
        prepared=prepared_series(candles, interval=15),
    )


def test_replay_scale_out_keeps_one_trade_record_with_blended_exit():
    result = _run(FULL)
    assert result["trade_count"] > 0
    counts = result["research_exit_v2_counts"]
    assert counts["partial_exits"] > 0 and counts["breakeven_moves"] > 0 and counts["atr_trail_updates"] > 0
    assert result["research_exit_policy"]["policy_version"] == V2

    with_partial = [t for t in result["trade_audit"] if any(e["event"] == "partial_exit" for e in t["research_exit_events"])]
    assert with_partial
    for trade in with_partial:
        entry_fill = Decimal(trade["entry_fill_price_usd"])
        stop = Decimal(trade["stop_loss_price_usd"])
        partial = next(e for e in trade["research_exit_events"] if e["event"] == "partial_exit")
        # trigger at +1R measured from the entry fill and the initial stop
        assert Decimal(partial["partial_exit_price"]).quantize(Decimal("0.01")) == (
            entry_fill + (entry_fill - stop)
        ).quantize(Decimal("0.01"))
        assert partial["partial_exit_fraction"] == "0.5"
        assert Decimal(partial["remaining_quantity"]) > 0
        # one record per round trip: quantity is the full entry size
        assert Decimal(partial["quantity"]) == pytest.approx(Decimal(trade["quantity"]) / 2, rel=Decimal("1e-6"))
        assert trade["exit_reason"] != "partial_exit"


def test_replay_atr_trail_uses_hw_minus_two_atr_and_only_rises():
    result = _run({"policy_version": V2, "atr_trail": {"atr_multiple": 2, "atr_timeframe": 15}})
    seen = False
    for trade in result["trade_audit"]:
        updates = [e for e in trade["research_exit_events"] if e["event"] == "atr_trail_update"]
        prices = [Decimal(e["atr_trail_stop_price"]) for e in updates]
        assert prices == sorted(prices)
        for event in updates:
            seen = True
            assert Decimal(event["atr_trail_stop_price"]) == Decimal(event["high_water_usd"]) - 2 * Decimal(event["atr_value"])
    assert seen
    assert "research_atr_trailing_stop_exit" in result["exit_reason_counts"]


def test_cash_accounting_holds_with_partials():
    result = _run(FULL)
    total_net = sum(Decimal(t["net_pnl_usd"]) for t in result["trade_audit"])
    # every trade is closed by the end, so equity is capital plus net P&L
    assert Decimal(result["ending_net_equity_usd"]) == pytest.approx(
        Decimal("100") + total_net, abs=Decimal("0.01")
    )


def test_results_without_v2_have_no_new_keys():
    v1 = _run({"policy_version": "profit-protection-trailing-v1", "activation_pct": 0.01, "trail_pct": 0.01})
    assert "research_exit_v2_counts" not in v1
    assert all("research_exit_events" not in t for t in v1["trade_audit"])


# --- ATR trail activation ---------------------------------------------------

ACTIVATED = {
    "policy_version": V2,
    "atr_trail": {"atr_multiple": 2, "atr_timeframe": 15, "activation_r": 1},
}


def test_activation_r_is_optional_and_normalised():
    assert normalize_research_exit_policy(ACTIVATED)["atr_trail"] == {
        "atr_multiple": "2", "atr_timeframe": 15, "activation_r": "1",
    }
    assert "activation_r" not in normalize_research_exit_policy(FULL)["atr_trail"]
    with pytest.raises(ValueError, match="activation_r"):
        normalize_research_exit_policy(
            {"policy_version": V2, "atr_trail": {"atr_multiple": 2, "atr_timeframe": 15, "activation_r": 0}}
        )


def test_trail_waits_for_activation_and_initial_stop_holds_until_then():
    # entry 100, stop 98, R 2, activation at 102; ATR 1 -> trail = hw - 2
    candles, closes = _path(
        [
            ("100", "101.5", "99"),     # hw 101.5 < 102: no trail (would be 99.5)
            ("100", "100.5", "98.5"),   # low 98.5 > 98 initial stop: still open
            ("100", "102.5", "100"),    # hw 102.5 >= 102: trail 100.5
            ("101", "101.2", "100.4"),  # low 100.4 <= 100.5 -> trail exit
        ]
    )
    state = _state()
    hit = _scan(candles, closes, state, ACTIVATED)
    assert hit["reason"] == "research_atr_trailing_stop_exit"
    assert Decimal(hit["market_price_usd"]) == Decimal("100.5")
    assert hit["trigger_time"] == closes[3]
    updates = [Decimal(e["atr_trail_stop_price"]) for e in state["events"] if e["event"] == "atr_trail_update"]
    assert updates == [Decimal("100.5")]


def test_without_activation_the_same_path_trails_from_the_first_candle():
    candles, closes = _path([("100", "101.5", "99"), ("100", "100.5", "99.4")])
    state = _state()
    hit = _scan(candles, closes, state, {**ACTIVATED, "atr_trail": {"atr_multiple": 2, "atr_timeframe": 15}})
    # c1: trail 99.5 from the first candle; c2 low 99.4 -> exit at 99.5
    assert hit["reason"] == "research_atr_trailing_stop_exit"
    assert Decimal(hit["market_price_usd"]) == Decimal("99.5")


def test_activation_needs_a_valid_r():
    candles, closes = _path([("100", "110", "100")])
    state = _new_research_exit_v2_state(entry_price=Decimal("100"), initial_stop=None, atr_value=Decimal("1"))
    assert _scan(candles, closes, state, ACTIVATED) is None
    assert state["stop"] is None


# --- research_max_hold_minutes ----------------------------------------------


def _plain_research_genome(**extra):
    genome = _genome({"policy_version": V2, "breakeven": {"trigger_r": 50}})
    genome.pop("research_exit_policy")
    genome.pop("research_entry_risk")
    genome.update(extra)
    return genome


def _run_plain(genome, count=1200):
    candles = _wave(count)
    return run_multitimeframe_backtest(
        candle_sets={15: candles}, genome=genome, symbol="BTC/USD", base_interval_minutes=15,
        initial_capital_usd=Decimal("100"), fee_bps=Decimal("10"), slippage_bps=Decimal("5"),
        mode=BacktestMode.RESEARCH, evaluation_interval_minutes=15, history_candles=120, min_candles=40,
        prepared=prepared_series(candles, interval=15),
    )


def test_research_max_hold_overrides_the_style_hold():
    short = _run_plain(_plain_research_genome(research_max_hold_minutes=60))
    default = _run_plain(_plain_research_genome())
    # 4 candles of 0.25 move ~1 %, inside the 2 % stop and 3 % target, so a
    # 60 minute hold ends trades on time; the day style (1080) never does.
    held = [t["holding_minutes"] for t in short["trade_audit"] if t["exit_reason"] == "maximum_holding_time_exit"]
    assert held and max(held) <= 60 + 15
    assert all(
        t["holding_minutes"] >= 1080
        for t in default["trade_audit"]
        if t["exit_reason"] == "maximum_holding_time_exit"
    )
    assert short["trade_count"] > default["trade_count"]


@pytest.mark.parametrize("value", [0, -5, 1.5, "60", True])
def test_research_max_hold_fails_closed(value):
    # The refusal does not depend on the series length; a short series
    # keeps each case from replaying 1200 candles first.
    with pytest.raises(ValueError, match="research_max_hold_minutes"):
        _run_plain(_plain_research_genome(research_max_hold_minutes=value), count=200)
