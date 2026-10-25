"""Two-sided strategies: LONG and SHORT rules in one strategy.

docs/multi-venue-inventory.md, "Strategier med LONG och SHORT (alternativ 2)".
Owner's decision 2026-10-25: a held position is closed by the other side's
open signal and the new side opens on a later candle only (never an
implicit reversal); both sides opening on one candle cancel out; each side
must be net positive on its own.
"""
import asyncio
from copy import deepcopy
from decimal import Decimal

import pytest

from app.services.futures_backtest import (
    FuturesBacktestRefused,
    FuturesSignal,
    side_check,
    window_metrics,
)
from app.services.futures_research_validation import (
    FuturesValidationRefused,
    futures_strategy_plan,
    kraken_proxy_contract,
    load_kraken_proxy_history,
    validate_futures_candidate,
)
from app.services.research_validation_batches import combined_gate
from tests import test_futures_research_validation as p8c2
from tests.test_futures_backtest import HOUR, LONG, SHORT, T0, bars, config, run
from tests.test_futures_short_research_hub import KRAKEN, KrakenCandles

D = Decimal


def both(**values):
    return config(LONG, both_sides=True, **values)


def opened(side, **values):
    return FuturesSignal("open", stop_loss_pct=D("10"), side=side, **values)


def test_the_other_side_closes_first_and_opens_only_on_a_later_candle():
    trade = bars(["50000", "50500", "50000", "49500", "49000"])
    result = run(cfg=both(), trade=trade, signals={
        T0: opened(LONG),
        T0 + HOUR: opened(SHORT),      # closes the LONG, opens nothing
        T0 + 2 * HOUR: opened(SHORT),  # still valid: opens the SHORT
        T0 + 3 * HOUR: FuturesSignal("close", side=SHORT),
    })
    first, second = result["closed_trades"]
    assert (first["side"], first["exit_reason"]) == ("LONG", "opposite_signal")
    assert first["closed_at"] == (T0 + 2 * HOUR).isoformat()
    assert second["side"] == "SHORT" and second["opened_at"] == (T0 + 3 * HOUR).isoformat()
    assert second["exit_reason"] == "signal" and result["direction"] == "both"
    rows = window_metrics(result)["by_side"]
    assert rows["LONG"]["trades"] == 1 and rows["SHORT"]["trades"] == 1


def test_an_exit_only_closes_its_own_side_and_both_opens_cancel():
    trade = bars(["50000", "50500", "51000", "51000"])
    result = run(cfg=both(), trade=trade, signals={
        T0: (opened(LONG), opened(SHORT)),           # both sides: nothing
        T0 + HOUR: opened(LONG),
        T0 + 2 * HOUR: FuturesSignal("close", side=SHORT),  # not the held side
    })
    assert result["rejections"][0]["reason"] == "both_sides_signalled"
    [row] = result["closed_trades"]
    assert row["side"] == "LONG" and row["exit_reason"] == "end_of_data"


def test_each_side_keeps_its_own_maximum_hold_and_signals_need_a_side():
    trade = bars(["50000", "50100", "50200", "50300", "50400"])
    result = run(cfg=both(), trade=trade, signals={T0: opened(LONG, max_hold_minutes=60)})
    assert result["closed_trades"][0]["exit_reason"] == "maximum_holding_time_exit"
    with pytest.raises(FuturesBacktestRefused) as refused:
        run(cfg=both(), trade=trade, signals={T0: FuturesSignal("open", stop_loss_pct=D("10"))})
    assert refused.value.reason_code == "signal_side_missing"


def test_one_sided_runs_ignore_the_new_fields():
    plain = run(cfg=config(SHORT), signals={T0: FuturesSignal("open", stop_loss_pct=D("10")),
                                             T0 + 2 * HOUR: FuturesSignal("close")})
    assert plain["direction"] == "SHORT" and len(plain["closed_trades"]) == 1


# The genome and its plan ---------------------------------------------------------

def two_sided(long=None, short=None):
    return {
        "id": "00000000-0000-0000-0000-00000000b0b0", "lineage": "two-sided-test",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "rule_spec": {"version": "research_rule_spec_v1", "direction": "both",
                          "entry_rules": [], "exit_rules": [], "required_features": []},
            "two_sided": {"version": "two-sided-v1",
                          "long": long or p8c2.candidate("long")["genome"],
                          "short": short or p8c2.candidate("short")["genome"]},
        },
    }


def test_plan_takes_each_side_from_its_own_genome():
    plan = futures_strategy_plan(two_sided())
    assert plan["two_sided"] is True and plan["side"] is None
    assert set(plan["sides"]) == {LONG, SHORT}
    assert plan["sides"][SHORT]["side"] is SHORT


@pytest.mark.parametrize("change, detail", [
    (lambda c: c["genome"]["two_sided"].update(version="x"), "version"),
    (lambda c: c["genome"]["two_sided"].pop("short"), "SHORT missing"),
    (lambda c: c["genome"]["two_sided"]["short"]["rule_spec"].update(direction="long"),
     "SHORT direction"),
])
def test_an_inconsistent_two_sided_genome_is_refused(change, detail):
    candidate = deepcopy(two_sided())
    change(candidate)
    with pytest.raises(FuturesValidationRefused) as refused:
        futures_strategy_plan(candidate)
    assert (refused.value.reason_code, refused.value.detail) == ("two_sided_invalid", detail)
    unspecified = deepcopy(two_sided())
    unspecified["genome"].pop("two_sided")
    with pytest.raises(FuturesValidationRefused) as refused:
        futures_strategy_plan(unspecified)
    assert refused.value.reason_code == "direction_not_explicit"


def test_sides_must_decide_on_the_same_candles():
    short = deepcopy(p8c2.candidate("short")["genome"])
    for rule in short["rule_spec"]["entry_rules"] + short["rule_spec"]["exit_rules"]:
        rule["timeframe_minutes"] = 60
    short["research_entry_risk"] = {**short["research_entry_risk"], "atr_timeframe_minutes": 60}
    with pytest.raises(FuturesValidationRefused) as refused:
        futures_strategy_plan(two_sided(short=short))
    assert refused.value.detail == "timeframe mismatch"


def test_two_sided_validation_on_kraken_prices_reports_each_side():
    cfg = p8c2.settings()
    candidate = two_sided()
    plan = futures_strategy_plan(candidate)
    spec, tiers = kraken_proxy_contract(KRAKEN)

    async def go():
        history = await load_kraken_proxy_history(
            repository=KrakenCandles(), exchange="kraken", symbol=KRAKEN, plan=plan,
            start=p8c2.START, end=p8c2.END, min_candles=cfg.quant_min_candles)
        return await validate_futures_candidate(
            candidate=candidate, settings=cfg, symbol=KRAKEN, spec=spec, tiers=tiers,
            history=history, plan=plan, start=p8c2.START, end=p8c2.END,
            initial_capital=D("100"))

    result = asyncio.run(go())
    assert result["direction"] == "both"
    assert set(result["signals"]["by_side"]) == {"LONG", "SHORT"}
    assert result["side_check"]["version"] == "two-sided-side-check-v1"
    for window in result["walk_forward"]["windows"]:
        assert "by_side" in window["strategy"]


# The per-side rule ----------------------------------------------------------------

def window(net_long, net_short):
    return {"strategy": {"by_side": {"LONG": {"trades": 2, "net_pnl_usd": net_long},
                                     "SHORT": {"trades": 2, "net_pnl_usd": net_short}}}}


def test_side_check_fails_when_one_side_loses_overall():
    assert side_check([{"strategy": {}}]) is None  # one-sided
    ok = side_check([window("3", "-1"), window("1", "2")])
    assert ok["passed"] is True and ok["sides"]["SHORT"]["net_pnl_usd"] == "1"
    bad = side_check([window("5", "-1"), window("5", "-1")])
    assert bad["passed"] is False and bad["failing_sides"] == ["SHORT"]


def test_the_batch_gate_refuses_a_losing_side(monkeypatch):
    import app.services.research_validation as validation

    rows = [{
        **window("5", "-1"),
        "window": {"index": i, "test_start": f"2024-0{i}-01", "test_end": f"2024-0{i}-15"},
        "benchmarks": {"buy_and_hold": {"return_pct": "0"}, "sma_trend": {"return_pct": "0"}},
        "regime": {"trend_regime": "range", "realized_bar_volatility_pct": "1"},
    } for i in range(1, 5)]
    for row in rows:
        row["strategy"].update(return_pct="2", trade_count=4, wins=3, losses=1,
                               max_drawdown_pct="1")
    monkeypatch.setattr(validation, "challenger_eligibility",
                        lambda **_: {"eligible": True, "reason": None, "checks": {}})
    entries = [{"status": "completed", "block": 1, "symbols": ["BTC/USD"],
                "result": {"windows": {"BTC/USD": rows}}}]
    gate = combined_gate(entries, settings=p8c2.settings())
    assert gate["eligible"] is False and gate["reason"] == "side_net_negative"
    assert "side_net_positive" in gate["failed_checks"]


# The owner's two-sided trend strategy (choice A, 2026-10-25) ---------------------

def test_bullish_trend_long_mirrors_bearish_trend_short_v3():
    from app.services.futures_short_strategies import bearish_trend_short, bullish_trend_long

    long = bullish_trend_long()["genome"]
    short = bearish_trend_short(variant="full", regime_1d=False, stop_cap=True)["genome"]
    assert long["rule_spec"]["direction"] == "long"
    assert long["futures_risk"] == short["futures_risk"]  # same stop, exits, risk
    rules = {r["feature"]: r for r in long["rule_spec"]["entry_rules"]}
    assert rules["rsi_14"]["value"] == [40, 70] and rules["adx_14"]["value"] == 18
    assert rules["long_resistance_distance_atr"]["value"] == 1.5
    assert long["research_max_hold_minutes"] == short["research_max_hold_minutes"]


def test_the_trend_long_short_strategy_plans_both_sides_on_4h():
    from app.services.futures_short_strategies import candidate_fields, trend_long_short

    fields = candidate_fields(trend_long_short())
    assert fields["plan_side"] == "both"
    plan = futures_strategy_plan({"id": str(fields["candidate_id"]),
                                  "strategy_type": "research_rule_spec_v1",
                                  "genome": fields["genome"]})
    assert plan["two_sided"] and plan["base_interval"] == 240


# The owner's two-sided multi-factor-trend-a-4h-health (2026-10-25) --------------

def test_mft_health_short_is_the_exact_mirror_of_the_long_side():
    from app.services.futures_short_strategies import mft_health_long, mft_health_short

    long = mft_health_long()["genome"]
    short = mft_health_short()["genome"]
    assert (long["rule_spec"]["direction"], short["rule_spec"]["direction"]) == ("long", "short")
    assert long["futures_risk"] == short["futures_risk"]  # same stop, trail, risk, max hold
    assert long["research_max_hold_minutes"] == short["research_max_hold_minutes"] == 30 * 24 * 60
    risk = long["futures_risk"]
    assert risk["stop"]["over_max"] == "cap" and risk["stop"]["max_atr"] == "2.5"
    assert risk["risk_per_trade_pct"] == "0.9" and risk["exit_confirm_bars"] == 2
    assert risk["trail"] == {"atr_multiple": "3.0", "activation_r": "1.0"}
    assert "partial_exit" not in risk and "take_profit_rr" not in risk

    def ops(genome):
        adapters = genome["rule_spec"]["feature_adapters"]
        return [adapters[r["feature"]]["expression"]["op"] if r["feature"] in adapters
                else (r["feature"], r["operator"], r["value"])
                for r in genome["rule_spec"]["entry_rules"] + genome["rule_spec"]["exit_rules"]]

    # EMA20 vs EMA50, close vs EMA20, RSI, distance >= 2 ATR, exit against EMA20.
    assert ops(long) == ["gt", "gt", ("rsi_14", "between", [20, 80]), "div", "lt"]
    assert ops(short) == ["lt", "lt", ("rsi_14", "between", [20, 80]), "div", "gt"]
    distances = [g["rule_spec"]["entry_rules"][3] for g in (long, short)]
    assert [d["feature"] for d in distances] == ["long_resistance_distance_atr",
                                                 "short_support_distance_atr"]
    assert all(d["operator"] == "gte" and d["value"] == 2.0 for d in distances)


def test_mft_health_profiles_run_long_short_and_both_through_the_futures_runner():
    from app.services.futures_short_strategies import candidate_fields, mft_health_long_short
    from app.services.research_test_profiles import PROFILES, profile_direction

    fields = candidate_fields(mft_health_long_short())
    assert fields["plan_side"] == "both" and fields["plan_timeframes"] == [240]
    expected = {"futures-mft-health-long-4h": ("health-long-4h", "long"),
                "futures-mft-health-short-4h": ("health-short-4h", "short"),
                "futures-mft-health-long-short-4h": ("health-ls-4h", "both")}
    for key, (spec, direction) in expected.items():
        assert PROFILES[key]["spec_version"] == spec and profile_direction(key) == direction


def test_spot_paper_refuses_a_futures_long_genome():
    from app.services.futures_short_strategies import mft_health_long, mft_health_long_short
    from app.services.paper_activation import paper_runtime_compatibility

    for build in (mft_health_long, mft_health_long_short):
        ok, reasons = paper_runtime_compatibility(genome=build()["genome"],
                                                  strategy_type="research_rule_spec_v1")
        assert not ok and "futures_risk_not_paper_supported" in reasons


def test_the_hub_shows_trades_wins_and_net_per_side_per_block():
    from app.services.research_validation_batches import block_metrics, block_sides

    rows = [{**window("5", "-1"), "window": {"index": i}} for i in range(1, 3)]
    rows[0]["strategy"]["by_side"]["LONG"]["wins"] = 2
    entry = {"status": "completed", "block": 1, "symbols": ["BTC/USD"],
             "result": {"windows": {"BTC/USD": rows}}}
    sides = block_metrics(entry)["sides"]
    assert sides["passed"] is False and sides["failing_sides"] == ["SHORT"]
    assert sides["sides"]["LONG"] == {"trades": 4, "wins": 2, "net_pnl_usd": "10"}
    assert sides["sides"]["SHORT"]["net_pnl_usd"] == "-2"
    assert block_sides([{"strategy": {}}]) is None  # one-sided: no per-side row


def test_two_sided_sides_share_one_set_of_quant_snapshots(monkeypatch):
    """Both sides read the same candles with the same history, so the Quant
    snapshots are computed once; the signals equal computing them per side."""
    import app.services.futures_research_validation as frv
    from app.services.futures_short_strategies import candidate_fields, mft_health_long_short

    fields = candidate_fields(mft_health_long_short())
    plan = futures_strategy_plan({"id": str(fields["candidate_id"]),
                                  "strategy_type": "research_rule_spec_v1",
                                  "genome": fields["genome"]})
    rows = KrakenCandles(gap=False).rows
    kwargs = dict(candle_sets={240: rows}, symbol=KRAKEN, start=rows[130]["open_time"],
                  end=rows[-1]["open_time"], min_candles=60)
    calls = []
    real = frv.prepare_multitimeframe_backtest
    monkeypatch.setattr(frv, "prepare_multitimeframe_backtest",
                        lambda **kw: calls.append(1) or real(**kw))
    shared = frv.futures_signals(plan=plan, **kwargs)
    assert len(calls) == 1
    merged = {}
    for side, sub in plan["sides"].items():
        signals, _ = frv.futures_signals(plan=sub, **kwargs)
        for at, signal in signals.items():
            merged.setdefault(at, []).append(
                frv.replace(signal, side=side, max_hold_minutes=sub["max_hold_minutes"]))
    assert shared[0] == {at: s[0] if len(s) == 1 else tuple(s) for at, s in merged.items()}
