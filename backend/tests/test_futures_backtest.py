"""P8c1: futures LONG/SHORT backtest engine (synthetic history only).

docs/multi-venue-inventory.md, "Futures- och SHORT-backtest (P8c1)".
Hand-computed: 0.01 BTC contracts, 10 000 capital, 5 bps taker fee, no
slippage unless stated.
"""
import ast
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.config import Settings
from app.domain.trading import PositionSide
from app.services.backtest_fees import BacktestFeeUnavailable
from app.services.futures_backtest import (
    Bar,
    FuturesBacktestConfig,
    FuturesBacktestRefused,
    FuturesSignal,
    run_futures_backtest,
)
from app.services.futures_paper_model import FuturesExecutionParams, funding_payment
from app.services.market_data.okx_futures import FuturesInstrumentSpec, PositionTier

D = Decimal
T0 = datetime(2026, 9, 1, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
LONG, SHORT = PositionSide.LONG, PositionSide.SHORT
SPEC = FuturesInstrumentSpec(
    internal_symbol="BTC/USD:XPERP", instrument_id="BTC-USD_UM-SWAP",
    instrument_family="BTC-USD_UM", rule_type="xperp", state="live",
    contract_type="linear", contract_value=D("0.01"), contract_value_currency="BTC",
    contract_multiplier=D("1"), settle_currency="USDC", tick_size=D("0.1"),
    lot_size=D("1"), min_size=D("1"), max_leverage=D("50"),
    listed_at=None, expires_at=None, raw={},
)
TIERS = (
    PositionTier(1, D("0"), D("100"), D("0.004"), D("0.02"), D("50")),
    PositionTier(2, D("101"), D("1000"), D("0.01"), D("0.05"), D("20")),
)
OPEN = FuturesSignal("open", stop_loss_pct=D("10"))


def config(direction=LONG, **values):
    base = dict(
        direction=direction, initial_capital=D("10000"), interval_minutes=60,
        funding_interval_minutes=480, fee_bps=D("5"), slippage_bps=D("0"),
    )
    base.update(values)
    return FuturesBacktestConfig(**base)


def bars(closes, *, lows=None, highs=None, opens=None):
    result = []
    for index, close in enumerate(closes):
        close = D(close)
        open_ = D(opens[index]) if opens else close
        result.append(Bar(
            open_time=T0 + index * HOUR, open=open_,
            high=D(highs[index]) if highs else max(open_, close),
            low=D(lows[index]) if lows else min(open_, close),
            close=close,
        ))
    return result


def funding(rate="0", hours=(0, 8, 16)):
    return {T0 + h * HOUR: D(rate) for h in hours}


def run(cfg=None, trade=None, mark=None, rates=None, signals=None, tiers=TIERS):
    trade = trade or bars(["50000", "50500", "51000", "51000"])
    return run_futures_backtest(
        config=cfg or config(), spec=SPEC, tiers=tiers, trade_bars=trade,
        mark_bars=mark if mark is not None else trade,
        funding_rates=funding() if rates is None else rates,
        signals={T0: OPEN, T0 + 2 * HOUR: FuturesSignal("close")}
        if signals is None else signals,
    )


def test_long_round_trip_by_hand():
    # Budget 10000 / 1.0005 -> 19 contracts = 0.19 BTC at 50 000 = 9 500.
    result = run()
    [trade] = result["closed_trades"]
    assert (trade["contracts"], trade["entry_price"], trade["exit_price"]) == (
        "19", "50000", "51000"
    )
    # 10000 - 4.75 entry fee + 190 PnL - 4.845 exit fee.
    assert D(result["final_equity"]) == D("10180.405")
    assert trade["exit_reason"] == "signal" and result["trades"] == 1


def test_short_is_its_own_side_never_a_mirror():
    falling = bars(["50000", "49500", "49000", "49000"])
    short = run(config(SHORT), trade=falling)
    assert D(short["final_equity"]) == D("10000") - D("4.75") + D("190") - D("4.655")
    # The same SHORT strategy loses when the price rises: no mirroring.
    assert D(run(config(SHORT))["final_equity"]) < D("10000")
    assert short["direction"] == "SHORT"


def test_funding_uses_the_published_rate_and_mark_with_the_paper_sign():
    trade = bars(["50000"] * 10)
    signals = {T0: OPEN}
    long = run(trade=trade, rates=funding("0.0001"), signals=signals)
    short = run(config(SHORT), trade=trade, rates=funding("0.0001"), signals=signals)
    # Opened 01:00; the 08:00 settlement only: 0.19 x 50 000 x 0.0001.
    assert D(long["funding_total"]) == D("-0.95") == -D(short["funding_total"])
    paper, _, _ = funding_payment(
        side=LONG, base_quantity=D("0.19"), mark_price_native=D("50000"),
        funding_rate=D("0.0001"), price_currency="USD", settle_currency="USD",
        fx_map={}, now=T0, params=FuturesExecutionParams(),
    )
    assert paper == D(long["funding_total"])
    assert long["closed_trades"][0]["exit_reason"] == "end_of_data"


def test_stop_loss_on_mark_and_a_gap_fills_at_the_open():
    mark = bars(["50000", "48500", "48500", "48500"], lows=["50000", "44000", "48500", "48500"])
    stopped = run(trade=bars(["50000", "48500", "48500", "48500"]), mark=mark,
                  signals={T0: OPEN})
    [trade] = stopped["closed_trades"]
    assert (trade["exit_reason"], trade["exit_price"]) == ("stop_loss", "45000.0")
    gap = bars(["50000", "44000", "44000", "44000"], opens=["50000", "44000", "44000", "44000"])
    [gapped] = run(trade=gap, mark=gap, signals={T0: OPEN})["closed_trades"]
    assert (gapped["exit_reason"], gapped["exit_price"]) == ("stop_loss", "44000")


def test_take_profit_and_stop_in_one_candle_takes_the_stop():
    signal = {T0: FuturesSignal("open", stop_loss_pct=D("2"), take_profit_pct=D("2"))}
    wide = bars(["50000", "50000", "50000"], lows=["50000", "48000", "50000"],
                highs=["50000", "52000", "50000"])
    [trade] = run(trade=wide, signals=signal)["closed_trades"]
    assert trade["exit_reason"] == "stop_loss"
    up = bars(["50000", "51500", "51500"], highs=["50000", "51500", "51500"])
    [trade] = run(trade=up, signals=signal)["closed_trades"]
    assert (trade["exit_reason"], trade["exit_price"]) == ("take_profit", "51000.00")


def test_liquidation_loses_the_isolated_margin_at_three_x():
    # 59 contracts = 0.59 BTC, margin 29 500 / 3; liquidation ~33 467.
    gap = bars(["50000", "33000", "33000"], opens=["50000", "33000", "33000"])
    result = run(config(leverage=D("3")), trade=gap, signals={T0: OPEN})
    [trade] = result["closed_trades"]
    assert trade["exit_reason"] == "liquidation" and result["liquidations"] == 1
    margin = D("29500") / 3
    assert D(result["final_equity"]) == D("10000") - D("14.75") - margin
    assert D(trade["liquidation_price"]) > D("33000")


def test_a_stop_beyond_liquidation_is_refused_like_paper():
    signal = {T0: FuturesSignal("open", stop_loss_pct=D("40"))}
    result = run(config(leverage=D("3")), signals=signal)
    assert result["trades"] == 0
    assert result["rejections"][0]["reason"] == "protective_levels_invalid"
    assert run(signals={T0: FuturesSignal("open")})["rejections"][0]["reason"] == (
        "stop_loss_required"
    )


@pytest.mark.parametrize(
    "kwargs, code",
    [
        ({"cfg": config(leverage=D("4"))}, "leverage_out_of_range"),
        ({"cfg": config(leverage=D("0.5"))}, "leverage_out_of_range"),
        ({"mark": bars(["50000", "50500", "51000"])}, "mark_history_missing"),
        ({"trade": bars(["50000"] * 18), "rates": funding(hours=(0, 16))},
         "funding_history_gap"),
        ({"rates": {}}, "funding_history_gap"),
        ({"rates": {**funding(), T0 + timedelta(minutes=30): D("0")}},
         "funding_interval_not_on_candle_grid"),
        ({"signals": {T0 - HOUR: OPEN}}, "signal_outside_history"),
        ({"trade": bars(["50000", "50500"])[:1] + bars(["1", "2", "51000"])[2:]},
         "trade_history_gap"),
        ({"tiers": ()}, "tiers_missing"),
        ({"cfg": config(funding_interval_minutes=90)}, "funding_interval_not_on_candle_grid"),
    ],
)
def test_missing_or_inconsistent_inputs_refuse(kwargs, code):
    with pytest.raises(FuturesBacktestRefused) as refused:
        run(**kwargs)
    assert refused.value.reason_code == code


def test_config_takes_the_p8b_fee_and_refuses_without_one():
    with pytest.raises(BacktestFeeUnavailable):
        FuturesBacktestConfig.from_settings(
            Settings(_env_file=None), direction=LONG, initial_capital=D("100"),
            interval_minutes=60, funding_interval_minutes=480,
        )
    cfg = FuturesBacktestConfig.from_settings(
        Settings(_env_file=None, paper_futures_taker_fee_rate="0.0005"),
        direction=SHORT, initial_capital=D("100"), interval_minutes=60,
        funding_interval_minutes=480,
    )
    assert (cfg.fee_bps, cfg.slippage_bps, cfg.leverage) == (D("5"), D("5"), D("1"))


def test_slippage_moves_both_fills_against_the_trader():
    result = run(replace(config(), slippage_bps=D("10")))
    [trade] = result["closed_trades"]
    assert D(trade["entry_price"]) == D("50050") and D(trade["exit_price"]) == D("50949")


def test_result_labels_its_currency_and_assumptions():
    assumptions = run()["assumptions"]
    assert assumptions["accounting_currency"] == "USD"
    assert assumptions["settlement_currency"] == "USDC"
    assert assumptions["settlement_fx"] == "not_applied"


def test_engine_imports_only_pure_contract_math():
    # No database, PAPER engine, Risk Guard, permission or LIVE import.
    tree = ast.parse(Path("app/services/futures_backtest.py").read_text())
    modules = {
        node.module for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    } | {
        alias.name for node in ast.walk(tree) if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert modules == {
        "__future__", "dataclasses", "datetime", "decimal", "typing",
        "app.domain.trading", "app.services.backtest_fees",
        "app.services.futures_paper_model", "app.services.futures_paper_types",
        "app.services.market_data.okx_futures",
    }


def test_maximum_hold_closes_at_the_first_close_at_or_after_the_limit():
    flat = bars(["50000"] * 6)
    [trade] = run(replace(config(), max_hold_minutes=120), trade=flat,
                  signals={T0: OPEN})["closed_trades"]
    # Opened 01:00, limit 03:00: the 02:00 candle closes at 03:00.
    assert (trade["exit_reason"], trade["closed_at"]) == (
        "maximum_holding_time_exit", (T0 + 3 * HOUR).isoformat()
    )
    with pytest.raises(FuturesBacktestRefused):
        run(replace(config(), max_hold_minutes=0))


def test_only_a_benchmark_config_holds_without_a_stop():
    no_stop = {T0: FuturesSignal("open")}
    assert run(signals=no_stop)["rejections"][0]["reason"] == "stop_loss_required"
    [trade] = run(replace(config(), require_stop_loss=False), signals=no_stop)["closed_trades"]
    assert trade["stop_loss_price"] is None and trade["exit_reason"] == "end_of_data"


def test_window_metrics_feed_the_walk_forward_rows():
    from app.services.futures_backtest import window_metrics

    row = window_metrics(run())
    assert (row["trade_count"], row["wins"], row["losses"]) == (1, 1, 0)
    assert D(row["net_pnl_usd"]) == D("180.405")
    assert D(row["total_execution_cost_usd"]) == D("9.595")


def test_slippage_cost_is_counted_and_reaches_the_window_row():
    from app.services.futures_backtest import window_metrics

    result = run(replace(config(), slippage_bps=D("10")))
    # Entry 50 050 vs close 50 000 and exit 50 949 vs 51 000, on 0.19 BTC.
    assert D(result["slippage_total"]) == D("0.19") * (D("50") + D("51"))
    row = window_metrics(result)
    assert D(row["slippage_cost_usd"]) == D(result["slippage_total"])
    assert D(row["exchange_fee_usd"]) == D(result["fees_total"])
    assert D(row["total_execution_cost_usd"]) == D(result["fees_total"]) + D(result["slippage_total"])
    assert [D(value) for value in row["trade_pnl_usd"]] == [
        D(trade["net_pnl"]) for trade in result["closed_trades"]
    ]
