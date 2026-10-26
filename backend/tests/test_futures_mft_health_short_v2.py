"""MFT A 4h Health SHORT v2: the owner's SHORT-only health for the downside
(2026-10-26).

docs/multi-venue-inventory.md, "MFT A 4h Health SHORT v2 (nedsida)". Built
from multi-factor-trend-a-4h-health: EMA20 < EMA50, close < EMA20, support
>= 2 ATR below, ADX(14) > 20, -DI > +DI and the 1d close < 1d EMA200; swing
stop capped at 2.3 ATR; two closes above EMA20, 3 ATR trail from +1R, 30
days, 0.9 % risk. No LONG rule.
"""
import asyncio
import math
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.domain.models import TradeAction
from app.domain.trading import PositionSide
from app.services.futures_research_validation import (
    futures_signals,
    futures_strategy_plan,
    kraken_proxy_contract,
    load_kraken_proxy_history,
    validate_futures_candidate,
)
from app.services.futures_short_strategies import (
    candidate_fields,
    mft_health_short,
    mft_health_short_trend,
)
from app.services.research_feature_builder import verify_feature_spec
from app.services.research_test_profiles import (
    PROFILES,
    development_blocks,
    is_short_profile,
    profile_direction,
)
from app.services.strategy_registry import evaluate_registered_strategy
from tests import test_futures_research_validation as p8c2
from tests.test_futures_short_research_hub import _module, runner

D = Decimal
H4, D1 = timedelta(hours=4), timedelta(days=1)
PROFILE = "futures-mft-health-short-4h-v2"


def _spec(strategy=None):
    return (strategy or mft_health_short_trend())["genome"]["rule_spec"]


def _rules(strategy=None):
    return {(r["timeframe_minutes"], r["feature"]): (r["operator"], r["value"])
            for r in _spec(strategy)["entry_rules"]}


def test_v2_is_short_only_with_the_owners_entry():
    strategy = mft_health_short_trend()
    spec = _spec(strategy)
    assert spec["direction"] == "short" and "two_sided" not in strategy["genome"]
    assert _rules(strategy) == {
        (240, "mft_health_short_ema20_vs_ema50"): ("eq", True),
        (240, "mft_health_short_close_vs_ema20"): ("eq", True),
        (240, "short_support_distance_atr"): ("gte", 2.0),
        (1440, "short_regime_1d_close_below_ema200"): ("eq", True),
        (1440, "ema_200_warmup_complete"): ("eq", True),
        (240, "adx_14"): ("gt", 20),
        (240, "short_minus_di_above_plus_di"): ("eq", True),
    }
    adapters = spec["feature_adapters"]
    ops = {key: (adapter["expression"]["op"], adapter["primitive_features"])
           for key, adapter in adapters.items()}
    assert ops["mft_health_short_ema20_vs_ema50"] == ("lt", ["ema_20", "ema_50"])
    assert ops["mft_health_short_close_vs_ema20"] == ("lt", ["close_price", "ema_20"])
    assert ops["short_minus_di_above_plus_di"] == ("gt", ["minus_di_14", "plus_di_14"])
    assert ops["short_regime_1d_close_below_ema200"] == ("lt", ["close_price", "ema_200"])
    assert ops["mft_health_short_close_against_ema20"] == ("gt", ["close_price", "ema_20"])
    assert [r["feature"] for r in spec["exit_rules"]] == ["mft_health_short_close_against_ema20"]
    # No RSI filter, nothing LONG.
    assert not any(feature == "rsi_14" for _, feature in _rules(strategy))
    assert not any(key.startswith("long_") for key in adapters)
    # Every adapter is used by a rule and resolvable (a rejected adapter is
    # unknown on every candle: no entry ever).
    used = {r["feature"] for r in spec["entry_rules"] + spec["exit_rules"]}
    assert set(adapters) <= used
    for key, adapter in adapters.items():
        assert verify_feature_spec(adapter)["verification"]["auto_implementable"], key


def test_v2_stop_exit_trail_hold_and_risk():
    genome = mft_health_short_trend()["genome"]
    assert "research_entry_risk" not in genome and "research_exit_policy" not in genome
    assert genome["futures_risk"] == {
        "policy_version": "futures-risk-v1",
        "stop": {"type": "swing", "lookback_bars": 20, "buffer_atr": "0.35",
                 "min_atr": "1.1", "max_atr": "2.3", "over_max": "cap"},
        "trail": {"atr_multiple": "3.0", "activation_r": "1.0"},
        "risk_per_trade_pct": "0.9",
        "exit_confirm_bars": 2,
        "exit_signal_action": "close",
    }
    # Trail multiple, max hold and two-close exit are the health strategy's.
    v1 = mft_health_short()["genome"]
    assert genome["futures_risk"]["trail"] == v1["futures_risk"]["trail"]
    assert genome["research_max_hold_minutes"] == v1["research_max_hold_minutes"] == 30 * 24 * 60
    assert genome["research_history_candles"] >= 200  # 1d EMA200 warms up


def test_v2_is_a_new_frozen_candidate_and_v1_is_unchanged():
    fields = candidate_fields(mft_health_short_trend())
    v1 = candidate_fields(mft_health_short())
    assert fields["candidate_id"] != v1["candidate_id"]
    assert candidate_fields(mft_health_short_trend())["candidate_id"] == fields["candidate_id"]
    assert fields["lineage"] == v1["lineage"] == "mft-a-4h-health-short"
    assert fields["plan_side"] == PositionSide.SHORT.value
    assert fields["plan_timeframes"] == [240, 1440]
    assert fields["hypothesis"]["source"] == "owner_specification_2026-10-26"
    assert v1["hypothesis"]["source"] == "owner_specification_2026-10-25"
    # v1 keeps its RSI filter and 2.5 ATR stop cap.
    assert (240, "rsi_14") in _rules(mft_health_short())
    assert mft_health_short()["genome"]["futures_risk"]["stop"]["max_atr"] == "2.5"


def _snapshots(rng):
    atr = rng.uniform(100, 600)
    close = rng.uniform(20000, 60000)
    support = rng.choice([None, close - rng.uniform(0, 5) * atr])
    return {
        240: {"close_price": close, "ema_20": close * rng.uniform(0.97, 1.03),
              "ema_50": close * rng.uniform(0.97, 1.03), "atr_14": atr,
              "nearest_support": support, "adx_14": rng.choice([20, rng.uniform(5, 50)]),
              "plus_di_14": rng.uniform(5, 40), "minus_di_14": rng.uniform(5, 40)},
        1440: {"close_price": close * rng.uniform(0.9, 1.1),
               "ema_200": close * rng.uniform(0.9, 1.1),
               "ema_200_warmup_complete": rng.random() < 0.85},
    }


def _expected_entry(s):
    h4, d1 = s[240], s[1440]
    return (h4["ema_20"] < h4["ema_50"] and h4["close_price"] < h4["ema_20"]
            and h4["nearest_support"] is not None
            and (h4["close_price"] - h4["nearest_support"]) / h4["atr_14"] >= 2.0
            and h4["adx_14"] > 20 and h4["minus_di_14"] > h4["plus_di_14"]
            and d1["close_price"] < d1["ema_200"] and d1["ema_200_warmup_complete"] is True)


def test_rules_decide_exactly_the_owners_entry_and_exit():
    # The futures path evaluates the rules as written (direction "long" for
    # the side-agnostic evaluator) and the engine applies SHORT.
    genome = mft_health_short_trend()["genome"]
    genome["rule_spec"]["direction"] = "long"
    rng = random.Random(26)
    entries = exits = 0
    for _ in range(4000):
        snapshots = _snapshots(rng)
        signal = evaluate_registered_strategy(
            genome=genome, snapshots=snapshots,
            current_price=Decimal(str(snapshots[240]["close_price"])))
        expected = _expected_entry(snapshots)
        entries += expected
        assert (signal is not None and signal.action is TradeAction.BUY) is expected
        if not expected:
            above = snapshots[240]["close_price"] > snapshots[240]["ema_20"]
            exits += above
            assert (signal is not None and signal.action is TradeAction.SELL) is above
    assert entries > 20 and exits > 100


# Kraken proxy run with 4h and 1d candles ------------------------------------------

START = datetime(2026, 3, 1, tzinfo=timezone.utc)
END = START + timedelta(days=30)


def _rows(first, step, closes):
    rows, prev = [], closes[0]
    for index, value in enumerate(closes):
        close, open_ = D(str(round(value, 2))), D(str(round(prev, 2)))
        rows.append({"open_time": first + index * step, "open": open_,
                     "high": max(open_, close) + 60, "low": min(open_, close) - 60,
                     "close": close, "volume_base": D("10"), "vwap": close,
                     "price_kind": "trade"})
        prev = value
    return rows


class Candles:
    """Kraken 4h: a fall to 40 000 (the later support), a rally to 60 000 and
    a choppy decline; 1d: falling (regime SHORT) or rising (no entry)."""

    def __init__(self, daily_trend):
        first4 = START - 280 * H4
        closes = []
        for i in range(int((END - first4) / H4)):
            if i < 80:
                base = 60000 - 20000 * i / 80
            elif i < 160:
                base = 40000 + 20000 * (i - 80) / 80
            else:
                base = max(44000, 60000 - 16000 * (i - 160) / 200)
            closes.append(base + 250 * math.sin(i / 2.5))
        first1 = START - 300 * D1
        days = int((END - first1) / D1)
        self.sets = {240: _rows(first4, H4, closes),
                     1440: _rows(first1, D1, [60000 + daily_trend * i for i in range(days)])}

    async def get_historical_candles_between(self, *, exchange, symbol, interval_minutes,
                                             start, end):
        return [dict(r) for r in self.sets[interval_minutes] if start <= r["open_time"] < end]


def _candidate():
    fields = candidate_fields(mft_health_short_trend())
    return {"id": str(fields["candidate_id"]), "lineage": fields["lineage"],
            "strategy_type": "research_rule_spec_v1", "genome": fields["genome"]}


def _history(candles, plan, cfg):
    return asyncio.run(load_kraken_proxy_history(
        repository=candles, exchange="kraken", symbol="BTC/USD", plan=plan,
        start=START, end=END, min_candles=cfg.quant_min_candles))


def test_kraken_proxy_reads_1d_and_the_regime_gates_the_entries():
    candidate, cfg = _candidate(), p8c2.settings()
    plan = futures_strategy_plan(candidate)
    assert plan["side"] is PositionSide.SHORT and plan["timeframes"] == [240, 1440]
    counts = {}
    for name, trend in (("falling", -100), ("rising", 100)):
        history = _history(Candles(trend), plan, cfg)
        assert set(history["candle_sets"]) == {240, 1440}
        _, counts[name] = futures_signals(plan=plan, candle_sets=history["candle_sets"],
                                          symbol="BTC/USD", start=START, end=END,
                                          min_candles=cfg.quant_min_candles)
    assert counts["falling"]["entries"] > 0
    assert counts["rising"]["entries"] == 0
    assert counts["rising"]["exits"] == counts["falling"]["exits"] > 0


def test_kraken_proxy_validation_trades_short():
    candidate, cfg = _candidate(), p8c2.settings()
    plan = futures_strategy_plan(candidate)
    spec, tiers = kraken_proxy_contract("BTC/USD")
    result = asyncio.run(validate_futures_candidate(
        candidate=candidate, settings=cfg, symbol="BTC/USD", spec=spec, tiers=tiers,
        history=_history(Candles(-100), plan, cfg), plan=plan, start=START, end=END,
        initial_capital=D("100")))
    assert result["direction"] == PositionSide.SHORT.value
    assert result["engine_version"] == "futures-backtest-v2"
    trades = sum(int(w["strategy"].get("trade_count") or 0)
                 for w in result["walk_forward"]["windows"])
    assert trades > 0


# Research Hub profile ---------------------------------------------------------------

def test_profile_runs_blocks_1_to_4_through_the_futures_runner():
    profile = PROFILES[PROFILE]
    assert profile_direction(PROFILE) == "short" and is_short_profile(PROFILE)
    assert profile["development_only"] is True  # no holdout block
    assert profile["symbols"] == ("BTC/USD", "ETH/USD")
    assert profile["timeframe_minutes"] == 240
    assert [b["block"] for b in development_blocks(240)] == [1, 2, 3, 4]
    resolved = _module("run_research_orchestrator").resolve_runner(
        profile["strategy_family"], profile["spec_version"])
    assert resolved["script"] == "run_futures_short_candidates.py"
    [built] = runner.load_candidates(profile["spec_version"])
    assert built["lineage"] == profile["strategy_family"] == "mft-a-4h-health-short"
    assert built["id"] == candidate_fields(mft_health_short_trend())["candidate_id"]
    assert built["evidence"]["design_version"] == "futures-short-candidates-health-short-v2-4h"
