"""Bear Rally Short (1d) and the bear-rally-features-v1 provider.

docs/multi-venue-inventory.md, "Bear Rally Short (1d)". In a daily
downtrend of the coin and of BTC/USD, short a rally rejected at EMA50; out
on the first close above EMA20, 3 ATR stop. The provider computes the
regime (EMA75 below and falling over 20 candles) on the coin and on BTC/USD
from closed daily candles; the Kraken proxy loads BTC/USD's daily candles
next to the coin's own.
"""
import asyncio
import math
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.trading import PositionSide
from app.services.futures_research_validation import (
    FuturesValidationRefused,
    futures_signals,
    futures_strategy_plan,
    kraken_proxy_contract,
    load_futures_history,
    load_kraken_proxy_history,
    validate_futures_candidate,
)
from app.services.futures_short_strategies import bear_rally_short, candidate_fields
from app.services.research_feature_providers import (
    BEAR_RALLY_FEATURES,
    FeatureProviderInvalid,
    bear_rally_features,
    feature_provider_for_genome,
)
from tests import test_futures_research_validation as p8c2
from tests.test_futures_short_research_hub import _module, runner

D = Decimal
D1 = timedelta(days=1)
START = datetime(2022, 1, 1, tzinfo=timezone.utc)
END = START + timedelta(days=160)
FIRST = START - 300 * D1
PROVIDER = {"version": "bear-rally-features-v1", "timeframe_minutes": 1440,
            "ema_length": 75, "slope_bars": 20, "market_symbol": "BTC/USD"}


def _rows(closes, first=FIRST):
    rows, prev = [], closes[0]
    for k, close in enumerate(closes):
        high, low = max(prev, close) * 1.01, min(prev, close) * 0.99
        rows.append({"open_time": first + k * D1, "open": D(str(round(prev, 2))),
                     "high": D(str(round(high, 2))), "low": D(str(round(low, 2))),
                     "close": D(str(round(close, 2))), "volume_base": D("10"),
                     "vwap": D(str(round(close, 2))), "price_kind": "trade"})
        prev = close
    return rows


def _path(base, *, falling, amp=0.08, period=13, days=None):
    days = days or int((END - FIRST) / D1)
    rate = -0.003 if falling else 0.003
    return [base * math.exp(rate * i) * (1 + amp * math.sin(i / period * 2 * math.pi))
            for i in range(days)]


class Candles:
    def __init__(self, *, btc_falling=True, eth_falling=True, btc=True):
        self.sets = {"ETH/USD": _rows(_path(4000, falling=eth_falling))}
        if btc:
            self.sets["BTC/USD"] = _rows(_path(60000, falling=btc_falling))

    async def get_historical_candles_between(self, *, exchange, symbol, interval_minutes,
                                             start, end):
        assert interval_minutes == 1440
        return [dict(r) for r in self.sets.get(symbol, []) if start <= r["open_time"] < end]


def _candidate():
    fields = candidate_fields(bear_rally_short())
    return {"id": str(fields["candidate_id"]), "lineage": fields["lineage"],
            "strategy_type": "research_rule_spec_v1", "genome": fields["genome"]}


def _history(candles, symbol="ETH/USD"):
    plan = futures_strategy_plan(_candidate())
    cfg = p8c2.settings()
    return plan, cfg, asyncio.run(load_kraken_proxy_history(
        repository=candles, exchange="kraken", symbol=symbol, plan=plan, start=START,
        end=END, min_candles=cfg.quant_min_candles))


# The strategy --------------------------------------------------------------------

def test_bear_rally_is_a_daily_short_with_the_studys_rules():
    strategy = bear_rally_short()
    genome = strategy["genome"]
    spec = genome["rule_spec"]
    assert spec["direction"] == "short" and genome["lineage"] == "futures-short-bear-rally-1d"
    assert [(r["timeframe_minutes"], r["feature"], r["operator"], r["value"])
            for r in spec["entry_rules"]] == [
        (1440, "bear_rally_coin_regime", "eq", True),
        (1440, "bear_rally_market_regime", "eq", True),
        (1440, "bear_rally_rejected_at_ema50", "eq", True),
    ]
    assert [r["feature"] for r in spec["exit_rules"]] == ["bear_rally_exit_above_ema20"]
    assert genome["research_feature_provider"] == PROVIDER
    assert genome["futures_risk"] == {
        "policy_version": "futures-risk-v1", "stop": {"type": "atr", "atr_multiple": "3.0"},
        "exit_confirm_bars": 1, "exit_signal_action": "close"}
    assert genome["research_max_hold_minutes"] == 90 * 1440  # the longest allowed
    assert genome["research_history_candles"] >= 75 + 20
    fields = candidate_fields(strategy)
    assert fields["plan_side"] == PositionSide.SHORT.value and fields["plan_timeframes"] == [1440]
    assert fields["hypothesis"]["source"] == "vps_offline_study_2026-10-26"
    plan = futures_strategy_plan(_candidate())
    assert plan["feature_provider"] == PROVIDER and plan["base_interval"] == 1440


def test_the_provider_is_validated_and_fails_closed():
    assert feature_provider_for_genome({}) is None
    for bad in ({**PROVIDER, "version": "x"}, {**PROVIDER, "market_symbol": "ETH/USD"},
                {**PROVIDER, "timeframe_minutes": 240}, {**PROVIDER, "ema_length": 5},
                {**PROVIDER, "slope_bars": 0}, {**PROVIDER, "extra": 1}):
        with pytest.raises(FeatureProviderInvalid):
            feature_provider_for_genome({"research_feature_provider": bad})
    genome = dict(_candidate()["genome"])
    genome["rule_spec"] = {**genome["rule_spec"], "entry_rules": [
        {**r, "timeframe_minutes": 240} for r in genome["rule_spec"]["entry_rules"]]}
    with pytest.raises(FuturesValidationRefused) as refused:
        futures_strategy_plan({**_candidate(), "genome": genome})
    assert refused.value.reason_code == "feature_provider_timeframe_mismatch"


def test_okx_history_refuses_the_provider():
    plan = futures_strategy_plan(_candidate())
    with pytest.raises(FuturesValidationRefused) as refused:
        asyncio.run(load_futures_history(repository=None, symbol="ETH/USD:XPERP", plan=plan,
                                         start=START, end=END, min_candles=10))
    assert refused.value.reason_code == "feature_provider_needs_kraken_history"


# The provider --------------------------------------------------------------------

def _ema(values, length):
    alpha, out = 2 / (length + 1), []
    for value in values:
        out.append(value if not out else alpha * value + (1 - alpha) * out[-1])
    return out


def test_features_follow_the_rules_on_closed_candles():
    rng = random.Random(7)
    closes = [100.0]
    for _ in range(259):
        closes.append(closes[-1] * (1 + rng.uniform(-0.04, 0.035)))
    rows = _rows(closes)
    closes = [float(r["close"]) for r in rows]  # as stored (two decimals)
    market = _rows([c * 15 * (1 + rng.uniform(-0.01, 0.01)) for c in closes])
    features = bear_rally_features(PROVIDER, rows=rows, market_rows=market)
    ema75, ema50, ema20 = _ema(closes, 75), _ema(closes, 50), _ema(closes, 20)
    m_closes = [float(r["close"]) for r in market]
    m_ema75 = _ema(m_closes, 75)
    entries = 0
    for i, row in enumerate(rows):
        f = features[row["open_time"]]
        assert set(BEAR_RALLY_FEATURES) <= set(f)
        close, high = float(row["close"]), float(row["high"])
        if i < 74 + 20:
            assert f["bear_rally_coin_regime"] is None  # EMA75 + 20 candles not there yet
        else:
            assert f["bear_rally_coin_regime"] == (
                close < ema75[i] and ema75[i] < ema75[i - 20])
            assert f["bear_rally_market_regime"] == (
                m_closes[i] < m_ema75[i] and m_ema75[i] < m_ema75[i - 20])
            assert f["bear_rally_ema"] == pytest.approx(ema75[i])
        if i >= 49:
            assert f["bear_rally_rejected_at_ema50"] == (high >= ema50[i] and close < ema50[i])
        entry = all(f[k] is True for k in BEAR_RALLY_FEATURES[:3])
        entries += entry
        if i >= 19:
            # The exit never holds on an entry candle (it would win over it).
            assert f["bear_rally_exit_above_ema20"] == (close > ema20[i] and not entry)
    assert entries > 0


def test_a_missing_market_candle_makes_the_market_regime_unknown():
    rows = _rows(_path(4000, falling=True, days=200))
    market = _rows(_path(60000, falling=True, days=200))
    del market[150]
    features = bear_rally_features(PROVIDER, rows=rows, market_rows=market)
    assert features[rows[150]["open_time"]]["bear_rally_market_regime"] is None
    assert features[rows[151]["open_time"]]["bear_rally_market_regime"] is not None
    no_market = bear_rally_features(PROVIDER, rows=rows, market_rows=None)
    assert all(f["bear_rally_market_regime"] is None for f in no_market.values())


# The Kraken proxy ------------------------------------------------------------------

def _entries(candles, symbol="ETH/USD"):
    plan, cfg, history = _history(candles, symbol)
    signals, counts = futures_signals(
        plan=plan, candle_sets=history["candle_sets"], symbol=symbol, start=START, end=END,
        min_candles=cfg.quant_min_candles, market_candles=history["market_candles"])
    return counts["entries"], history


def test_eth_trades_only_while_btc_is_in_a_downtrend():
    falling, history = _entries(Candles(btc_falling=True))
    assert falling > 0
    assert history["market_candles"][0]["close"] > 10000  # BTC/USD's candles were loaded
    assert history["funding_interval_minutes"] == 1440  # on the daily candle grid
    rising, _ = _entries(Candles(btc_falling=False))
    assert rising == 0


def test_btc_reads_its_own_candles_as_the_market():
    plan, cfg, history = _history(Candles(), "BTC/USD")
    assert history["market_candles"] is history["candle_sets"][1440]


def test_missing_btc_history_refuses_the_symbol():
    with pytest.raises(FuturesValidationRefused) as refused:
        _history(Candles(btc=False))
    assert refused.value.reason_code == "market_history_missing"


def test_the_validation_trades_short_on_daily_candles():
    plan, cfg, history = _history(Candles())
    spec, tiers = kraken_proxy_contract("ETH/USD")
    result = asyncio.run(validate_futures_candidate(
        candidate=_candidate(), settings=cfg, symbol="ETH/USD", spec=spec, tiers=tiers,
        history=history, plan=plan, start=START, end=END, initial_capital=D("100")))
    assert result["direction"] == PositionSide.SHORT.value
    trades = sum(int(w["strategy"].get("trade_count") or 0)
                 for w in result["walk_forward"]["windows"])
    assert trades > 0


# The Research Hub profile ------------------------------------------------------------

def test_the_profile_runs_blocks_1_to_4_on_btc_and_eth():
    from app.services.research_test_profiles import PROFILES, development_blocks, is_short_profile

    key = "futures-short-bear-rally-1d"
    profile = PROFILES[key]
    assert is_short_profile(key) and profile["direction"] == "short"
    assert profile["development_only"] is True and profile["timeframe_minutes"] == 1440
    assert profile["symbols"] == ("BTC/USD", "ETH/USD")
    assert [b["block"] for b in development_blocks(1440)] == [1, 2, 3, 4]
    resolved = _module("run_research_orchestrator").resolve_runner(
        profile["strategy_family"], profile["spec_version"])
    assert resolved["script"] == "run_futures_short_candidates.py"
    assert resolved["signal_interval_minutes"] == 1440
    [built] = runner.load_candidates(profile["spec_version"])
    assert built["id"] == candidate_fields(bear_rally_short())["candidate_id"]
    assert built["lineage"] == profile["strategy_family"]
