"""Strategy Comparison: valid pairs, exact deltas, blockers, thin evidence."""

from app.services.strategy_comparison import (
    blockers,
    compare,
    comparisons_for,
    evidence_grade,
)
from app.services.strategy_lab_discovery import lab_results

PERIOD = {"start": "2022-01-01", "end": "2023-12-31"}
COSTS = {"fee_bps_per_side": 10, "slippage_bps_per_side": 5}


def job(jid, family, *, ret, win, dd, trades, period=PERIOD, costs=COSTS, tf="5m", symbol="BTC/USD",
        capital="10000", test_days=90, exchange="kraken", status="completed", **extra):
    return {
        "id": jid, "profile": f"{family}-v1-{tf}", "strategy_family": family, "spec_version": f"v1-{tf}",
        "profile_label": family, "symbols": [symbol], "test_period": period, "status": status, "step": 1,
        "data_check": {"exchange": exchange, "version": "data-check-v1"},
        "result": {
            "costs": costs, "window_capital_usd": capital, "window_test_days": test_days,
            "evidence_level": "SUPPORTED",
            "per_symbol": {symbol: {
                "compound_return_pct": ret, "win_rate_pct": win, "max_window_drawdown_pct": dd,
                "trade_count": trades, "net_pnl_usd": ret * 100, "average_r": 0.2,
                "window_sharpe_annualized": 0.5, "positive_windows": 3, "fees_and_slippage_usd": 40,
                "buy_hold_mean_return_pct": 4.0, "window_count": 6,
            }},
        },
        **extra,
    }


OLD = job("old", "strategy-lab-aaaaaaaaaaaa", ret=-8.0, win=38.0, dd=24.0, trades=80)
NEW = job("new", "strategy-lab-bbbbbbbbbbbb", ret=12.0, win=47.0, dd=13.0, trades=72)


def test_identical_conditions_give_exact_deltas() -> None:
    c = compare(NEW, OLD)
    assert c["valid"] and c["blockers"] == []
    rows = {r["metric"]: r for r in c["metrics"]}
    assert rows["return_pct"]["delta"] == "20.0" and rows["return_pct"]["better"] == "new"
    assert rows["win_rate_pct"]["delta"] == "9.0"
    assert rows["max_drawdown_pct"]["delta"] == "-11.0" and rows["max_drawdown_pct"]["better"] == "new"
    assert rows["trade_count"]["delta"] == "-8" and rows["trade_count"]["better"] is None
    assert c["verdict"] == "new_higher_return_not_higher_risk"
    assert c["benchmark_buy_hold_mean_return_pct"] == 4.0
    assert c["needs_verification"] is True  # historical development data


def test_different_conditions_block_the_comparison() -> None:
    cases = {
        "different_period": job("x", "strategy-lab-cccccccccccc", ret=1, win=1, dd=1, trades=80,
                                period={"start": "2020-01-01", "end": "2021-12-31"}),
        "different_fee_bps_per_side": job("x", "strategy-lab-cccccccccccc", ret=1, win=1, dd=1, trades=80,
                                          costs={"fee_bps_per_side": 26, "slippage_bps_per_side": 5}),
        "different_exchange": job("x", "strategy-lab-cccccccccccc", ret=1, win=1, dd=1, trades=80, exchange="okx"),
        "different_window_capital_usd": job("x", "strategy-lab-cccccccccccc", ret=1, win=1, dd=1, trades=80,
                                            capital="5000"),
        "different_timeframe_minutes": job("x", "strategy-lab-cccccccccccc", ret=1, win=1, dd=1, trades=80, tf="15m"),
        "different_symbol": job("x", "strategy-lab-cccccccccccc", ret=1, win=1, dd=1, trades=80, symbol="ETH/USD"),
    }
    for expected, other in cases.items():
        result = compare(NEW, other)
        assert not result["valid"] and expected in result["blockers"], expected
        assert "metrics" not in result


def test_missing_costs_or_data_source_is_not_comparable() -> None:
    no_costs = job("x", "strategy-lab-cccccccccccc", ret=1, win=1, dd=1, trades=80, costs=None)
    assert "missing_fee_bps_per_side:b" in blockers(NEW, no_costs)
    no_source = dict(job("y", "strategy-lab-cccccccccccc", ret=1, win=1, dd=1, trades=80), data_check=None)
    assert "missing_exchange:b" in blockers(NEW, no_source)


def test_a_fixed_profile_with_its_own_sizing_is_not_compared_as_equal() -> None:
    fixed = job("f", "breakout-trend-v2", ret=1, win=1, dd=1, trades=80)
    fixed["profile"] = "breakout-trend-v2-1h"
    assert "different_position_model" in blockers(NEW, fixed)


def test_few_trades_never_give_a_winner() -> None:
    thin = job("thin", "strategy-lab-dddddddddddd", ret=30.0, win=80.0, dd=2.0, trades=3)
    c = compare(thin, OLD)
    assert c["valid"] and c["verdict"] == "insufficient_evidence"
    assert c["evidence"]["new_grade"] == "insufficient"
    assert evidence_grade(20, min_trades=10, solid_trades=50) == "limited"
    assert evidence_grade(None, min_trades=10, solid_trades=50) == "insufficient"


def test_higher_return_with_higher_drawdown_is_not_called_better() -> None:
    risky = job("r", "strategy-lab-eeeeeeeeeeee", ret=15.0, win=40.0, dd=40.0, trades=90)
    assert compare(risky, OLD)["verdict"] == "new_higher_return_higher_risk"


def test_comparisons_for_lists_valid_pairs_near_misses_and_suggestions_only() -> None:
    other_period = job("op", "strategy-lab-cccccccccccc", ret=1, win=1, dd=1, trades=80,
                       period={"start": "2020-01-01", "end": "2021-12-31"})
    running = job("run", "strategy-lab-ffffffffffff", ret=1, win=1, dd=1, trades=80, status="running")
    same = job("same", "strategy-lab-bbbbbbbbbbbb", ret=1, win=1, dd=1, trades=80)
    out = comparisons_for(NEW, [NEW, OLD, other_period, running, same])
    assert [c["old_job_id"] for c in out["comparisons"]] == ["old"]
    assert [n["old_job_id"] for n in out["not_comparable"]] == ["op"]
    assert out["suggestions"][0]["reason"] == "run_the_other_strategy_on_this_period"
    assert out["suggestions"][0]["period"] == ["2022-01-01", "2023-12-31"]


def test_discovery_evidence_carries_comparisons_without_holdout_results() -> None:
    def entry(jid, family, ret, period=PERIOD, step=1):
        j = job(jid, family, ret=ret, win=40.0, dd=10.0, trades=60, period=period)
        raw = {**j["result"], "evidence_level": {"evidence_level": "SUPPORTED"}}
        return {**j, "step": step, "status": "completed", "result": raw,
                "data_check": {"exchange": "kraken", "version": "data-check-v1", "ok": True}}

    queue = {"entries": [
        entry("a", "strategy-lab-aaaaaaaaaaaa", -2.0),
        entry("b", "strategy-lab-bbbbbbbbbbbb", 5.0),
        entry("h", "strategy-lab-cccccccccccc", 50.0, period={"start": "2024-01-01", "end": "2026-06-30"}, step=2),
    ]}
    items = lab_results(queue)
    b = next(i for i in items if i["strategy"] == "strategy-lab-bbbbbbbbbbbb")
    assert b["comparisons"] and b["comparisons"][0]["vs"] == "strategy-lab-aaaaaaaaaaaa"
    assert b["comparisons"][0]["return_pct_delta"] == 7.0
    assert all("cccccccccccc" not in str(i) for i in items)
