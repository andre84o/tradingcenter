"""The owner's SHORT strategies in the Research Hub on Kraken price history.

docs/multi-venue-inventory.md, "SHORT i Research Hub på Kraken-historik".
Kraken prices through the futures engine with OKX futures costs: mark =
trade candles, funding not modelled, Kraken gaps carried over (nothing
filled), labelled and never OKX futures evidence.
"""
import asyncio
import importlib.util
import os
import sys
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.domain.trading import PositionSide
from app.services.futures_backtest import (
    FUNDING_NOT_MODELLED,
    FuturesBacktestConfig,
    FuturesBacktestRefused,
    run_futures_backtest,
)
from app.services.futures_research_validation import (
    KRAKEN_PROXY_MARKET,
    MARKET,
    FuturesValidationRefused,
    futures_checkpoint_fingerprint,
    futures_strategy_plan,
    futures_validation_record,
    kraken_proxy_contract,
    load_futures_history,
    load_kraken_proxy_history,
    validate_futures_candidate,
)
from app.services.research_test_profiles import PROFILES, is_short_profile
from tests import test_futures_research_validation as p8c2
from tests.test_futures_backtest import SPEC, TIERS, bars

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))


def _module(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = _module("run_futures_short_candidates")
KRAKEN = "BTC/USD"
D = Decimal


class KrakenCandles:
    """Kraken ``historical_candles`` for one symbol, with one missing candle."""

    def __init__(self, *, gap=True):
        first = p8c2.START - 130 * p8c2.STEP
        rows = p8c2._rows(first, int((p8c2.END - first) / p8c2.STEP))
        for row in rows:
            row["vwap"] = row["close"]
        if gap:
            del rows[-20]
        self.rows = rows

    async def get_historical_candles_between(self, *, exchange, symbol, interval_minutes,
                                             start, end):
        assert (exchange, symbol, interval_minutes) == ("kraken", KRAKEN, 240)
        return [dict(row) for row in self.rows if start <= row["open_time"] < end]


def _proxy(candles=None, checkpoints=None):
    cfg = p8c2.settings()
    row = p8c2.candidate("short")
    plan = futures_strategy_plan(row)
    spec, tiers = kraken_proxy_contract(KRAKEN)

    async def go():
        history = await load_kraken_proxy_history(
            repository=candles or KrakenCandles(), exchange="kraken", symbol=KRAKEN,
            plan=plan, start=p8c2.START, end=p8c2.END, min_candles=cfg.quant_min_candles,
        )
        return await validate_futures_candidate(
            candidate=row, settings=cfg, symbol=KRAKEN, spec=spec, tiers=tiers,
            history=history, plan=plan, start=p8c2.START, end=p8c2.END,
            initial_capital=D("100"), checkpoint_repository=checkpoints,
        )

    return asyncio.run(go())


def test_kraken_proxy_runs_short_and_is_labelled():
    result = _proxy()
    assert result["direction"] == PositionSide.SHORT.value
    assert result["market"] == KRAKEN_PROXY_MARKET != MARKET
    assert result["costs"]["funding_model"] == FUNDING_NOT_MODELLED
    assert result["costs"]["fee_bps"] == "5.0000"  # OKX futures taker
    assert result["price_source"].startswith("kraken:SPOT")
    assert result["walk_forward"]["window_count"] >= 2
    for window in result["walk_forward"]["windows"]:
        assert window["strategy"]["funding_total"] == "0"


def test_kraken_proxy_never_shares_checkpoints_with_okx():
    row = p8c2.candidate("short")
    common = dict(candidate=row, settings=p8c2.settings(), symbol=KRAKEN,
                  side=PositionSide.SHORT, leverage=D("1"), start=p8c2.START,
                  end=p8c2.END, contract={"x": 1})
    assert futures_checkpoint_fingerprint(**common, kraken_proxy=True) != (
        futures_checkpoint_fingerprint(**common))
    checkpoints = p8c2.Checkpoints()
    first = _proxy(checkpoints=checkpoints)
    again = _proxy(checkpoints=checkpoints)
    assert first["windows_saved"] and again["windows_reused"] == first["windows_saved"]


def test_a_proxy_result_is_never_stored_as_okx_futures_evidence():
    result = _proxy()
    with pytest.raises(FuturesValidationRefused) as refused:
        futures_validation_record(result, source="validation_run")
    assert refused.value.reason_code == "record_market_invalid"


def test_okx_history_still_refuses_gaps_and_missing_funding():
    history = p8c2.History()
    del history.trade[-20]
    plan = futures_strategy_plan(p8c2.candidate("short"))

    async def go():
        loaded = await load_futures_history(
            repository=history, symbol=p8c2.SYMBOL, plan=plan, start=p8c2.START,
            end=p8c2.END, min_candles=p8c2.settings().quant_min_candles)
        return await validate_futures_candidate(
            candidate=p8c2.candidate("short"), settings=p8c2.settings(), symbol=p8c2.SYMBOL,
            spec=SPEC, tiers=TIERS, history=loaded, plan=plan, start=p8c2.START,
            end=p8c2.END)

    with pytest.raises(FuturesValidationRefused) as refused:
        asyncio.run(go())
    assert refused.value.reason_code == "trade_history_gap"


def _config(**values):
    base = FuturesBacktestConfig(direction=PositionSide.SHORT, initial_capital=D("10000"),
                                 interval_minutes=60, funding_interval_minutes=480,
                                 fee_bps=D("5"), slippage_bps=D("0"))
    return replace(base, **values)


def test_engine_funding_and_gap_modes_are_explicit():
    trade = bars(["50000", "49900", "49800", "49700"])
    gapped = [trade[0], trade[1], trade[3]]
    run = dict(spec=SPEC, tiers=TIERS, mark_bars=trade, signals={})
    with pytest.raises(FuturesBacktestRefused) as refused:
        run_futures_backtest(config=_config(), trade_bars=trade, funding_rates={}, **run)
    assert refused.value.reason_code == "funding_history_gap"
    unfunded = _config(funding_model=FUNDING_NOT_MODELLED)
    result = run_futures_backtest(config=unfunded, trade_bars=trade, funding_rates={}, **run)
    assert result["assumptions"]["funding_model"] == FUNDING_NOT_MODELLED
    with pytest.raises(FuturesBacktestRefused) as refused:
        run_futures_backtest(config=unfunded, trade_bars=trade,
                             funding_rates={trade[0].open_time: D("0.0001")}, **run)
    assert refused.value.reason_code == "funding_model_conflict"
    with pytest.raises(FuturesBacktestRefused) as refused:
        run_futures_backtest(config=unfunded, trade_bars=gapped, funding_rates={}, **run)
    assert refused.value.reason_code == "trade_history_gap"
    carried = run_futures_backtest(config=replace(unfunded, history_gaps="carry"),
                                   trade_bars=gapped, funding_rates={}, **run)
    assert carried["assumptions"]["history_gap_count"] == 1
    with pytest.raises(FuturesBacktestRefused) as refused:
        run_futures_backtest(config=_config(history_gaps="carry"), trade_bars=gapped,
                             funding_rates={}, **run)
    assert refused.value.reason_code == "history_gaps_need_unfunded_run"


# Research Hub wiring -----------------------------------------------------------------

SHORT_PROFILES = [key for key in PROFILES if is_short_profile(key)]


def test_the_owners_three_short_profiles_resolve_to_the_runner():
    orchestrator = _module("run_research_orchestrator")
    assert sorted(SHORT_PROFILES) == [
        "futures-mft-health-long-4h",
        "futures-mft-health-long-short-4h",
        "futures-mft-health-short-4h",
        "futures-mft-health-short-4h-v2",
        "futures-short-bear-rally-1d",
        "futures-short-bearish-pullback-4h-rsi70",
        "futures-short-bearish-pullback-4h-rsi80",
        "futures-short-bearish-pullback-4h-v10-rsi70-adx25-vol-bearish",
        "futures-short-bearish-pullback-4h-v11-rsi70-adx25-vol",
        "futures-short-bearish-pullback-4h-v12-rsi80-adx25-vol-bearish",
        "futures-short-bearish-trend-4h",
        "futures-short-bearish-trend-4h-v1-1",
        "futures-short-bearish-trend-4h-v1-1-nostructure",
        "futures-short-bearish-trend-4h-v3",
        "futures-short-bearish-trend-4h-v3-regime",
        "futures-short-bearish-trend-4h-v3-regime-aggressive",
        "futures-short-overbought-fade-1h",
        "futures-short-overbought-fade-1h-v3",
        "futures-trend-long-short-4h",
    ]
    for key in SHORT_PROFILES:
        profile = PROFILES[key]
        resolved = orchestrator.resolve_runner(profile["strategy_family"], profile["spec_version"])
        assert resolved["script"] == "run_futures_short_candidates.py"
        assert resolved["signal_interval_minutes"] == profile["timeframe_minutes"]
        [built] = runner.load_candidates(profile["spec_version"])
        assert built["genome"]["rule_spec"]["direction"] == profile["direction"]
    assert not is_short_profile("mean-reversion") and not is_short_profile(None)


def test_validation_summary_feeds_the_batch_gate_rows():
    result = _proxy()
    status, summary = runner.validation_summary({KRAKEN: result}, {}, p8c2.settings())
    assert status in {"validated", "rejected"}
    assert summary["market"] == KRAKEN_PROXY_MARKET and summary["research_only"] is True
    assert summary["checkpointing"]["fingerprint"] == result["checkpoint_fingerprint"]
    rows = runner.step5b.gate_windows(summary, [KRAKEN])[KRAKEN]
    assert len(rows) == result["walk_forward"]["window_count"]
    assert set(rows[0]) == {"window", "strategy", "benchmarks", "regime"}
    refused_status, refused = runner.validation_summary({}, {KRAKEN: "trade_history_missing"},
                                                        p8c2.settings())
    assert refused_status == "rejected"
    assert refused["rejection_reason"] == "trade_history_missing"


def test_report_metrics_use_the_futures_rows():
    windows = _proxy()["walk_forward"]["windows"]
    metrics = runner.symbol_metrics(windows, test_days=2)
    assert metrics["market"] == KRAKEN_PROXY_MARKET and metrics["funding"] == "not_modelled"
    assert sum(metrics["exit_reasons"].values()) == metrics["trade_count"]


def test_runner_never_persists_and_refuses_overrides(monkeypatch):
    persisted = asyncio.run(runner.cmd_persist(SimpleNamespace(apply=True), []))
    assert persisted["persisted"] == []
    monkeypatch.setenv("RESEARCH_PARAMETER_OVERRIDES", '{"x": 1}')
    with pytest.raises(SystemExit):
        asyncio.run(runner.cmd_create(SimpleNamespace(apply=True), []))
    assert os.environ["RESEARCH_PARAMETER_OVERRIDES"]


def test_unknown_spec_is_refused():
    with pytest.raises(runner.FuturesShortStrategyMissing):
        runner.load_candidates("v99-4h")
    assert runner.build_candidates("breakout-trend-candidates-v2") == []


def test_hub_cards_carry_the_direction():
    from app.services.research_test_profiles import validation_batch_entries
    from app.services.research_validation_batches import batch_summary

    short = validation_batch_entries("futures-short-bearish-trend-4h", symbol="BTC/USD",
                                     existing_ids=set())
    long = validation_batch_entries("mean-reversion", symbol="BTC/USD", existing_ids=set())
    assert batch_summary(short)["direction"] == "short"
    assert batch_summary(long)["direction"] == "long"


def test_bearish_v3_caps_the_stop_and_leaves_v2_frozen():
    [v2] = runner.load_candidates("v2-4h")
    [v3] = runner.load_candidates("v3-4h")
    assert v2["id"] != v3["id"]
    assert "over_max" not in v2["genome"]["futures_risk"]["stop"]
    assert v3["genome"]["futures_risk"]["stop"]["over_max"] == "cap"
    assert v2["genome"]["rule_spec"] == v3["genome"]["rule_spec"]


def test_overbought_fade_v3_caps_at_1_8_atr_and_leaves_v2_frozen():
    for timeframe in ("1h", "15m"):
        [v2] = runner.load_candidates(f"v2-{timeframe}")
        [v3] = runner.load_candidates(f"v3-{timeframe}")
        assert v2["id"] != v3["id"] and v2["genome"]["rule_spec"] == v3["genome"]["rule_spec"]
        stop = v3["genome"]["futures_risk"]["stop"]
        assert (stop["over_max"], stop["max_atr"], stop["min_atr"]) == ("cap", "1.8", "0.8")
        assert "over_max" not in v2["genome"]["futures_risk"]["stop"]


def test_the_two_sided_trend_profile_is_labelled_both():
    from app.services.research_test_profiles import validation_batch_entries
    from app.services.research_validation_batches import batch_summary

    entries = validation_batch_entries("futures-trend-long-short-4h", symbol="BTC/USD",
                                       existing_ids=set())
    assert batch_summary(entries)["direction"] == "both"


def test_bearish_v1_1_profiles_load_new_frozen_candidates_and_leave_v3():
    [v3] = runner.load_candidates("v3-4h")
    [v4] = runner.load_candidates("v4-4h")
    [v5] = runner.load_candidates("v5-4h")
    assert len({v3["id"], v4["id"], v5["id"]}) == 3
    assert v4["lineage"] == v5["lineage"] == v3["lineage"] == "futures-short-bearish-trend"
    assert v4["genome"]["futures_risk"] == v3["genome"]["futures_risk"]
    assert v4["evidence"]["design_version"] == "futures-short-candidates-v4-4h"
    features = {r["feature"] for r in v5["genome"]["rule_spec"]["entry_rules"]}
    assert "short_support_distance_atr" not in features


def test_bars_are_utc_so_the_autumn_dst_change_is_not_a_duplicate():
    # Europe/Stockholm timestamps (the VPS session time zone) across
    # 2020-10-25: 02:00 CEST and 02:00 CET are different hours.
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    from app.services.futures_backtest import bars_from_rows

    zone = ZoneInfo("Europe/Stockholm")
    start = datetime(2020, 10, 25, tzinfo=timezone.utc)
    rows = [{"open_time": (start + timedelta(hours=i)).astimezone(zone), "open": D("1"),
             "high": D("1"), "low": D("1"), "close": D("1")} for i in range(4)]
    bars = sorted(bars_from_rows(rows), key=lambda bar: bar.open_time)
    assert all(later.open_time - earlier.open_time == timedelta(hours=1)
               for earlier, later in zip(bars, bars[1:]))
    with pytest.raises(FuturesBacktestRefused) as refused:
        bars_from_rows([{**rows[0], "open_time": datetime(2020, 10, 25)}])
    assert refused.value.reason_code == "trade_history_naive_time"
