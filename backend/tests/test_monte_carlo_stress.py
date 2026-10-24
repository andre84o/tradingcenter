"""Monte Carlo Stress Testing v1 and the verified trade sample it reads."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from app.services.monte_carlo_stress import (
    AUTHORITY,
    MIN_TRADES,
    SCENARIOS,
    block_length,
    build_joint_stress,
    build_stress_report,
    concurrent_exposure,
)
from app.services.research_trade_sample import extract_trade_sample
from tests.robustness_fixtures import walk_forward

# Shares the session-cached walk_forward() backtests with the other
# robustness modules; keep them on one pytest-xdist worker (--dist loadgroup).
pytestmark = pytest.mark.xdist_group("robustness_walk_forward")

START = datetime(2024, 1, 1, tzinfo=timezone.utc)
EXPERIMENT = {"id": "e1", "symbol": "BTC/USD"}


def trade(entry, hours, net, *, fee=0.08, slippage=0.02, mae="1.0", qty="0.2", entry_fill="100", exit_fill="100"):
    return {
        "entry_time": entry.isoformat(), "exit_time": (entry + timedelta(hours=hours)).isoformat(),
        "net_pnl_usd": str(net), "gross_pnl_usd": str(net + fee + slippage),
        "exchange_fee_usd": str(fee), "slippage_cost_usd": str(slippage),
        "quantity": qty, "entry_fill_price_usd": entry_fill, "exit_fill_price_usd": exit_fill,
        "exit_reason": "rule_exit", "path_metrics": {"mae_pct": mae} if mae is not None else {},
    }


def window(index, start, days, audit, capital=100.0, return_pct=None, drawdown="2.0"):
    net = sum(float(t["net_pnl_usd"]) for t in audit)
    return {
        "window_index": index,
        "test_start": start.isoformat(),
        "test_end": (start + timedelta(days=days)).isoformat(),
        "result": {"window": {"index": index}, "strategy": {
            "initial_capital_usd": str(capital),
            "return_pct": str(net / capital * 100 if return_pct is None else return_pct),
            "max_drawdown_pct": drawdown, "trade_count": len(audit), "trade_audit": audit,
            "ai_cost_usd": "5.0",  # platform cost: never part of trading PnL
        }},
    }


def sample_rows(n_per_window=20, windows=3, seed=3, capital=100.0):
    rnd = random.Random(seed)
    rows = []
    for w in range(windows):
        start = START + timedelta(days=30 * w)
        audit = [trade(start + timedelta(hours=10 * i), 5, round(rnd.gauss(0.05, 1.0), 6)) for i in range(n_per_window)]
        rows.append(window(w + 1, start, 20, audit, capital=capital))
    return rows


# ---- trade sample ---------------------------------------------------------


def test_sample_keeps_window_capital_and_equity_before_each_trade():
    rows = [
        window(1, START, 5, [trade(START, 1, 10.0), trade(START + timedelta(hours=2), 1, -22.0)]),
        window(2, START + timedelta(days=10), 5, [trade(START + timedelta(days=10), 1, 5.0)], capital=50.0),
    ]
    sample = extract_trade_sample(rows)
    assert sample.usable and sample.issues == []
    first, second, third = sample.trades
    assert (first.equity_before_usd, second.equity_before_usd) == (100.0, 110.0)
    assert second.return_fraction == pytest.approx(-0.2)
    assert third.equity_before_usd == 50.0  # a new window starts with fresh capital
    assert first.costs_usd == pytest.approx(0.1)


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda r: r[0]["result"]["strategy"].pop("trade_audit"), "missing_trade_audit"),
        (lambda r: r[0]["result"]["strategy"].update(trade_count=5), "trade_count_mismatch"),
        (lambda r: r[0]["result"]["strategy"].update(return_pct="9.0"), "pnl_reconciliation_mismatch"),
        (lambda r: r[0]["result"]["strategy"].update(initial_capital_usd=None), "missing_window_capital"),
        (lambda r: r[0]["result"]["strategy"]["trade_audit"][0].update(net_pnl_usd="nan"), "invalid_trade_fields"),
        (lambda r: r[0]["result"]["strategy"]["trade_audit"][0].update(quantity="0"), "invalid_trade_fields"),
        (lambda r: r[0]["result"]["strategy"]["trade_audit"][0].update(entry_time="2023-12-01T00:00:00+00:00"),
         "trade_outside_window"),
        (lambda r: r[0]["result"]["strategy"]["trade_audit"][1].update(entry_time=START.isoformat()),
         "overlapping_trades"),
    ],
)
def test_malformed_samples_are_refused_not_repaired(mutate, code):
    rows = [window(1, START, 5, [trade(START, 3, 1.0), trade(START + timedelta(hours=4), 1, -0.5)])]
    mutate(rows)
    sample = extract_trade_sample(rows)
    assert not sample.usable
    assert code in {issue["code"] for issue in sample.fatal}
    report = build_stress_report(experiment=EXPERIMENT, sample=sample)
    assert report["status"] == "INSUFFICIENT_DATA"
    assert "scenarios" not in report


def test_empty_and_small_samples_give_insufficient_data():
    empty = build_stress_report(experiment=EXPERIMENT, sample=extract_trade_sample([]))
    assert empty["status"] == "INSUFFICIENT_DATA" and empty["reasons"] == ["no_windows"]
    small = build_stress_report(experiment=EXPERIMENT, sample=extract_trade_sample(sample_rows(n_per_window=5)))
    assert small["sample_size"] == 15 < MIN_TRADES
    assert small["status"] == "INSUFFICIENT_DATA" and small["reasons"] == ["too_few_trades"]
    assert "scenarios" not in small
    no_trades = build_stress_report(experiment=EXPERIMENT, sample=extract_trade_sample([window(1, START, 5, [])]))
    assert no_trades["status"] == "INSUFFICIENT_DATA"


# ---- simulation -----------------------------------------------------------


def test_same_seed_reproduces_and_another_seed_differs():
    sample = extract_trade_sample(sample_rows())
    first = build_stress_report(experiment=EXPERIMENT, sample=sample, seed=11, simulations=300)
    again = build_stress_report(experiment=EXPERIMENT, sample=sample, seed=11, simulations=300)
    other = build_stress_report(experiment=EXPERIMENT, sample=sample, seed=12, simulations=300)
    assert first == again
    assert first["input_fingerprint"] != other["input_fingerprint"]
    assert first["scenarios"]["baseline"]["distributions"] != other["scenarios"]["baseline"]["distributions"]
    assert first["status"] == "READY" and first["seed"] == 11 and first["simulations"] == 300
    assert first["sample_size"] == 60 and first["block_length"] == block_length(60) == 4
    assert first["authority"] == AUTHORITY
    assert AUTHORITY["simulated_observations_are_evidence"] is False
    assert AUTHORITY["counts_as_out_of_sample_windows"] is False


def test_observed_path_drawdown_and_compounding_per_window():
    # 100 -> 110 -> 88 -> 92.4 in one window; a second window restarts at 100.
    rows = [
        window(1, START, 5, [trade(START, 1, 10.0, mae="0"), trade(START + timedelta(hours=2), 1, -22.0, mae="0"),
                             trade(START + timedelta(hours=4), 1, 4.4, mae="0")]),
        window(2, START + timedelta(days=10), 5, [trade(START + timedelta(days=10), 1, -5.0, mae="0")]),
    ]
    sample = extract_trade_sample(rows)
    many = sample_rows(n_per_window=30, windows=1)  # pad to the trade floor in another window
    sample.windows += extract_trade_sample(many).windows
    report = build_stress_report(experiment=EXPERIMENT, sample=sample, simulations=100)
    observed = report["scenarios"]["baseline"]["observed"]
    pad = sum(t.net_pnl_usd for t in sample.windows[2].trades)
    assert observed["net_pnl_usd"] == pytest.approx(-12.6 + pad, abs=1e-6)
    growth = 0.924 * 0.95 * (1 + pad / 100)
    assert observed["compound_return_pct"] == pytest.approx((growth - 1) * 100, abs=1e-6)
    assert observed["max_window_drawdown_pct"] >= 20.0 - 1e-9
    assert observed["max_losing_streak"] >= 1


def test_all_losing_and_all_winning_samples():
    losing = extract_trade_sample([window(1, START, 30, [trade(START + timedelta(hours=2 * i), 1, -0.5) for i in range(40)])])
    winning = extract_trade_sample([window(1, START, 30, [trade(START + timedelta(hours=2 * i), 1, 0.5) for i in range(40)])])
    lose = build_stress_report(experiment=EXPERIMENT, sample=losing, simulations=100)
    win = build_stress_report(experiment=EXPERIMENT, sample=winning, simulations=100)
    assert lose["scenarios"]["baseline"]["probability_negative_net_pnl"] == 1.0
    assert lose["scenarios"]["baseline"]["distributions"]["max_losing_streak"]["percentiles"]["p50"] == 40
    assert win["scenarios"]["baseline"]["probability_negative_net_pnl"] == 0.0
    assert win["scenarios"]["baseline"]["distributions"]["max_window_drawdown_pct"]["max"] == 0.0


def test_cost_scenarios_charge_fees_and_slippage_against_equity():
    rows = [window(1, START, 30, [trade(START + timedelta(hours=2 * i), 1, 1.0, fee=0.4, slippage=0.1, mae=None)
                                  for i in range(40)])]
    report = build_stress_report(experiment=EXPERIMENT, sample=extract_trade_sample(rows), simulations=100)
    base = report["scenarios"]["baseline"]["observed"]["net_pnl_usd"]
    doubled = report["scenarios"]["cost_x2"]["observed"]["net_pnl_usd"]
    extra = report["scenarios"]["cost_plus_10bps"]["observed"]["net_pnl_usd"]
    # Unshuffled, the baseline reproduces the stored net PnL exactly.
    assert base == pytest.approx(40.0, abs=1e-6)
    assert doubled < base and extra < base
    assert report["intra_trade_estimate_available"] is False
    assert "max_window_intra_trade_drawdown_estimate_pct" not in report["scenarios"]["baseline"]["distributions"]
    assert report["assumptions"]["ai_platform_cost_in_trading_pnl"] is False
    assert set(report["scenarios"]) == set(SCENARIOS)
    combined = report["scenarios"]["combined"]["observed"]["net_pnl_usd"]
    assert combined < doubled


def test_degraded_market_scales_wins_down_and_losses_up():
    rows = [window(1, START, 30, [trade(START + timedelta(hours=2 * i), 1, 1.0 if i % 2 else -1.0) for i in range(40)])]
    report = build_stress_report(experiment=EXPERIMENT, sample=extract_trade_sample(rows), simulations=100)
    base = report["scenarios"]["baseline"]
    degraded = report["scenarios"]["degraded_market"]
    assert degraded["observed"]["net_pnl_usd"] < base["observed"]["net_pnl_usd"]
    assert degraded["probability_negative_net_pnl"] >= base["probability_negative_net_pnl"]
    assert (
        degraded["distributions"]["max_window_intra_trade_drawdown_estimate_pct"]["mean"]
        >= base["distributions"]["max_window_intra_trade_drawdown_estimate_pct"]["mean"]
    )


def test_resource_limits_are_enforced():
    sample = extract_trade_sample(sample_rows())
    with pytest.raises(ValueError):
        build_stress_report(experiment=EXPERIMENT, sample=sample, simulations=10)
    with pytest.raises(ValueError):
        build_stress_report(experiment=EXPERIMENT, sample=sample, simulations=20_000)
    with pytest.raises(ValueError):
        build_stress_report(experiment=EXPERIMENT, sample=sample, seed=-1)


# ---- representative data: the real backtest engine --------------------------


@pytest.fixture(scope="module")
def backtested():
    return {symbol: walk_forward(symbol, seed) for symbol, seed in (("BTC/USD", 1), ("ETH/USD", 2))}


def test_real_backtest_trades_reconcile_with_fees_and_slippage(backtested):
    stored, _ = backtested["BTC/USD"]
    sample = extract_trade_sample(stored)
    assert sample.usable and [i["code"] for i in sample.issues] == []
    assert len(sample.trades) >= MIN_TRADES
    for window_sample, row in zip(sample.windows, stored):
        strategy = row["result"]["strategy"]
        assert window_sample.capital_usd == 100.0
        assert sum(t.net_pnl_usd for t in window_sample.trades) == pytest.approx(
            float(strategy["return_pct"]), abs=1e-4
        )
        assert sum(t.costs_usd for t in window_sample.trades) == pytest.approx(
            float(strategy["exchange_fee_usd"]) + float(strategy["slippage_cost_usd"]), abs=1e-6
        )
    report = build_stress_report(experiment=EXPERIMENT, sample=sample, simulations=200)
    assert report["status"] == "READY"
    observed = report["scenarios"]["baseline"]["observed"]
    # The resampling unit reproduces the stored results exactly when unshuffled.
    assert observed["net_pnl_usd"] == pytest.approx(
        sum(float(r["result"]["strategy"]["return_pct"]) for r in stored), abs=1e-4
    )
    mtm = report["observed_mark_to_market"]["worst_window_drawdown_pct"]
    assert observed["max_window_drawdown_pct"] <= mtm + 1e-6  # realized never exceeds MTM
    assert report["intra_trade_estimate_available"] is True


def test_joint_btc_eth_on_synchronized_windows(backtested):
    experiments = {"BTC/USD": {"id": "b"}, "ETH/USD": {"id": "e"}}
    samples = {s: extract_trade_sample(backtested[s][0]) for s in experiments}
    prices = {s: backtested[s][1] for s in experiments}
    joint = build_joint_stress(experiments=experiments, samples=samples, price_series=prices, simulations=200)
    assert joint["status"] == "READY", joint.get("reasons")
    assert joint["concurrent_exposure"]["overlapping_trade_pairs"] > 0
    assert joint["correlated_exposure"]["status"] == "READY"
    assert joint["correlated_exposure"]["authority"]["risk_guard_effect"] is False
    assert 0.0 <= joint["probability_negative_combined_net_pnl"] <= 1.0
    assert joint["observed"]["combined_net_pnl_usd"] == pytest.approx(
        sum(t.net_pnl_usd for s in samples.values() for t in s.trades), abs=1e-6
    )
    assert joint == build_joint_stress(experiments=experiments, samples=samples, price_series=prices, simulations=200)
    assert joint["calendar_blocks"] == 8 and joint["calendar_blocks_with_trades"] >= 8
    no_prices = build_joint_stress(experiments=experiments, samples=samples, price_series=None, simulations=200)
    assert no_prices["correlated_exposure"]["status"] == "INSUFFICIENT_DATA"
    assert no_prices["mark_to_market_shocks"] is None


def test_joint_refuses_unsynchronized_or_missing_symbols(backtested):
    btc = extract_trade_sample(backtested["BTC/USD"][0])
    shifted_rows = [dict(r, test_start=(datetime.fromisoformat(r["test_start"]) + timedelta(days=1)).isoformat())
                    for r in backtested["ETH/USD"][0]]
    eth = extract_trade_sample(shifted_rows)
    experiments = {"BTC/USD": {"id": "b"}, "ETH/USD": {"id": "e"}}
    unsynced = build_joint_stress(experiments=experiments, samples={"BTC/USD": btc, "ETH/USD": eth}, price_series=None)
    assert unsynced["status"] == "INSUFFICIENT_DATA"
    assert "probability_negative_combined_net_pnl" not in unsynced
    missing = build_joint_stress(experiments={"BTC/USD": {"id": "b"}}, samples={"BTC/USD": btc}, price_series=None)
    assert missing["reasons"] == ["missing_symbol:ETH/USD"]


def test_joint_needs_enough_calendar_blocks(backtested):
    experiments = {"BTC/USD": {"id": "b"}, "ETH/USD": {"id": "e"}}
    samples = {s: extract_trade_sample(backtested[s][0][:2]) for s in experiments}  # 4 weekly blocks
    joint = build_joint_stress(experiments=experiments, samples=samples, price_series=None, simulations=200)
    assert joint["status"] == "INSUFFICIENT_DATA"
    assert joint["reasons"] == ["too_few_calendar_blocks_with_trades"]
    assert "distributions" not in joint


def test_concurrent_exposure_without_overlap():
    a = [(START, START + timedelta(hours=1), 10.0)]
    b = [(START + timedelta(hours=2), START + timedelta(hours=3), 20.0)]
    assert concurrent_exposure(a, b)["peak"] is None
    overlap = concurrent_exposure(a, [(START + timedelta(minutes=30), START + timedelta(hours=2), 20.0)])
    assert overlap["overlapping_trade_pairs"] == 1
    assert overlap["concurrent_exposure_minutes"] == 30.0
    assert overlap["peak"] == (30.0, 10.0, 20.0)


def test_block_length_rule():
    assert [block_length(n) for n in (1, 8, 30, 1000)] == [1, 2, 3, 10]
    assert np.isclose(block_length(27), 3)
