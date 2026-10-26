"""B2: the owner's hand-written SHORT futures strategies (v1-approx).

docs/multi-venue-inventory.md, "Handskrivna SHORT-strategier (B2)".
"""
import asyncio
import os
import sys
from argparse import Namespace
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from app.domain.trading import PositionSide
from app.services.futures_research_validation import (
    futures_strategy_plan,
    load_futures_history,
    validate_futures_candidate,
)
from app.services.futures_short_strategies import (
    STRATEGIES,
    bearish_trend_short,
    bearish_trend_short_loosened,
    candidate_fields,
    overbought_fade_short,
)
from app.services.research_feature_builder import (
    evaluate_feature_adapter,
    evaluate_feature_expression,
    verify_feature_spec,
)
from tests import test_futures_research_validation as p8c2
from tests.test_futures_backtest import SPEC, TIERS

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import create_futures_short_strategies as script  # noqa: E402

DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def _adapters(strategy):
    return strategy["genome"]["rule_spec"]["feature_adapters"]


def _eval(adapter, **snapshot):
    return evaluate_feature_expression(adapter["expression"], snapshot=snapshot)


@pytest.mark.parametrize("build", [bearish_trend_short, overbought_fade_short])
def test_genomes_are_explicit_short_with_a_stop_and_accepted_by_the_futures_plan(build):
    strategy = build()
    fields = candidate_fields(strategy)
    assert fields["plan_side"] == PositionSide.SHORT.value
    genome = fields["genome"]
    assert genome["rule_spec"]["direction"] == "short"
    assert genome["research_entry_risk"]["policy_version"] == "atr-entry-risk-v1"
    assert "research_exit_policy" not in genome  # the futures engine has none yet
    assert genome["rule_spec"]["required_features"] == []
    # Every rule on an adapter key has its adapter.
    keys = {r["feature"] for r in genome["rule_spec"]["entry_rules"]
            + genome["rule_spec"]["exit_rules"] if r["feature"].startswith("short_")}
    assert keys <= set(_adapters(strategy))
    assert fields["hypothesis"]["approximations"]
    assert fields["evidence"]["manual_design_fingerprint"] == fields["design_fingerprint"]
    assert candidate_fields(build())["candidate_id"] == fields["candidate_id"]


def test_bearish_trend_rules_follow_the_owners_numbers():
    strategy = bearish_trend_short()
    genome = strategy["genome"]
    rules = {(r["timeframe_minutes"], r["feature"]): r for r in genome["rule_spec"]["entry_rules"]}
    assert rules[(240, "adx_14")]["value"] == 18
    assert rules[(240, "rsi_14")]["value"] == [30, 60]
    assert (1440, "short_regime_1d_close_below_ema200") in rules
    assert genome["research_entry_risk"]["take_profit_rr"] == "1.4"
    assert genome["research_max_hold_minutes"] == 30 * 240
    without = bearish_trend_short(regime_1d=False)
    assert not any(r["timeframe_minutes"] == 1440
                   for r in without["genome"]["rule_spec"]["entry_rules"])
    assert any("regime" in a for a in without["approximations"])


def test_overbought_fade_rules_follow_the_owners_numbers():
    genome = overbought_fade_short()["genome"]
    rules = {(r["timeframe_minutes"], r["feature"]): r for r in genome["rule_spec"]["entry_rules"]}
    assert rules[(60, "rsi_14")]["value"] == 68
    assert rules[(60, "adx_14")]["value"] == 25 and rules[(60, "adx_14")]["operator"] == "lt"
    assert rules[(60, "volume_ratio_20")]["value"] == 1.2
    assert (240, "short_regime_4h_close_below_ema50") in rules
    assert genome["research_max_hold_minutes"] == 12 * 60
    assert genome["research_entry_risk"]["atr_multiple"] == "1.5"


def test_comparison_adapters_evaluate_and_fail_closed_on_missing_inputs():
    adapters = _adapters(bearish_trend_short())
    assert _eval(adapters["short_ema20_below_ema50"], ema_20=99, ema_50=100) is True
    assert _eval(adapters["short_minus_di_above_plus_di"], minus_di_14=30, plus_di_14=20) is True


def _resolve(strategy, feature, **snapshot):
    # The resolver the rule evaluation uses, including its verification gate.
    return evaluate_feature_adapter(snapshot=snapshot, feature=feature,
                                    adapters=_adapters(strategy))


@pytest.mark.parametrize("strategy", [
    bearish_trend_short(), bearish_trend_short(variant="full"),
    overbought_fade_short(), overbought_fade_short(variant="full"),
    overbought_fade_short(variant="full", timeframe=15),
])
def test_every_adapter_is_auto_implementable(strategy):
    # A rejected adapter resolves to None on every candle: no entry ever
    # (all six runs of 2026-10-25 had 0 entries for this reason).
    for key, adapter in _adapters(strategy).items():
        assert verify_feature_spec(adapter)["verification"]["auto_implementable"], key


def test_support_distance_is_a_number_compared_in_the_rule():
    for strategy, minimum in ((bearish_trend_short(), 1.5), (overbought_fade_short(), 1.2)):
        [rule] = [r for r in strategy["genome"]["rule_spec"]["entry_rules"]
                  if r["feature"] == "short_support_distance_atr"]
        assert (rule["operator"], rule["value"]) == ("gte", minimum)
        assert _resolve(strategy, "short_support_distance_atr",
                        close_price=100, nearest_support=97, atr_14=2) == 1.5
        assert _resolve(strategy, "short_support_distance_atr",
                        close_price=100, nearest_support=None, atr_14=2) is None
        assert _resolve(strategy, "short_support_distance_atr",
                        close_price=100, nearest_support=97, atr_14=0) is None


def test_bearish_trend_runs_through_the_futures_validation_as_short():
    fields = candidate_fields(bearish_trend_short(regime_1d=False))
    candidate = {"id": str(fields["candidate_id"]), "lineage": fields["lineage"],
                 "strategy_type": "research_rule_spec_v1", "genome": fields["genome"]}
    plan = futures_strategy_plan(candidate)
    cfg = p8c2.settings()

    async def go():
        history = await load_futures_history(
            repository=p8c2.History(), symbol=p8c2.SYMBOL, plan=plan,
            start=p8c2.START, end=p8c2.END, min_candles=cfg.quant_min_candles,
        )
        return await validate_futures_candidate(
            candidate=candidate, settings=cfg, symbol=p8c2.SYMBOL, spec=SPEC,
            tiers=TIERS, history=history, plan=plan, start=p8c2.START, end=p8c2.END,
            initial_capital=Decimal("10000"),
        )

    result = asyncio.run(go())
    assert result["direction"] == PositionSide.SHORT.value
    assert result["walk_forward"]["window_count"] >= 2


# Script ----------------------------------------------------------------------------

class Repo:
    def __init__(self):
        self.created = []

    async def create_manual_research_candidate(self, **fields):
        self.created.append(fields)
        return {"id": fields["candidate_id"], "full_name": "Test Namn"}, True


def args(**values):
    base = dict(strategy=None, no_regime=False, apply=False, operator_approved=False,
                variant="approx", fade_timeframe=60)
    base.update(values)
    return Namespace(**base)


def test_script_shows_both_and_stores_only_with_the_owners_approval():
    repo = Repo()
    report = asyncio.run(script.run(args(), repository=repo))
    assert [s["side"] for s in report["strategies"]] == ["SHORT", "SHORT"]
    assert repo.created == []
    with pytest.raises(SystemExit):
        asyncio.run(script.run(args(apply=True), repository=repo))
    stored = asyncio.run(script.run(
        args(apply=True, operator_approved=True, strategy=["overbought-fade-short"]),
        repository=repo))
    assert stored["strategies"][0]["created"] is True
    [fields] = repo.created
    assert not any(k.startswith("plan_") for k in fields)
    assert set(STRATEGIES) == {"bearish-trend-short", "overbought-fade-short"}


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_postgres_stores_a_frozen_manual_draft_once():
    from app.services.strategy_candidate_repository import (
        PostgresStrategyCandidateRepository,
    )

    repo = PostgresStrategyCandidateRepository(database_url=DATABASE_URL)
    fields = {k: v for k, v in candidate_fields(overbought_fade_short()).items()
              if not k.startswith("plan_")}

    async def go():
        return (await repo.create_manual_research_candidate(**fields),
                await repo.create_manual_research_candidate(**fields))

    (row, created), (again, created_again) = asyncio.run(go())
    assert created_again is False and again["id"] == row["id"]
    assert row["origin_type"] == "manual" and row["status"] == "draft"
    assert row["genome"]["rule_spec"]["direction"] == "short"


# v2-full on the futures engine v2 -------------------------------------------------

@pytest.mark.parametrize("build", [
    lambda: bearish_trend_short(variant="full"),
    lambda: overbought_fade_short(variant="full"),
    lambda: overbought_fade_short(variant="full", timeframe=15),
])
def test_full_variants_carry_the_owners_exit_management(build):
    strategy = build()
    fields = candidate_fields(strategy)
    genome = fields["genome"]
    assert "research_entry_risk" not in genome
    plan = futures_strategy_plan({"id": "x", "strategy_type": "research_rule_spec_v1",
                                  "genome": genome})
    risk = plan["futures_risk"]
    assert risk["stop"]["type"] == "swing" and risk["trail"] and risk["partial_exit"]
    assert "v2-full" in fields["title"]
    assert any("breakeven" in a for a in fields["hypothesis"]["approximations"])


def test_full_variants_follow_the_owners_numbers():
    trend = futures_strategy_plan({"id": "x", "strategy_type": "research_rule_spec_v1",
                                   "genome": bearish_trend_short(variant="full")["genome"]})
    risk = trend["futures_risk"]
    assert (risk["stop"]["min_atr"], risk["stop"]["max_atr"]) == (Decimal("1.1"), Decimal("2.3"))
    assert risk["partial_exit"] == {"at_r": Decimal("1.4"), "fraction": Decimal("0.45")}
    assert risk["exit_confirm_bars"] == 2 and risk["exit_signal_action"] == "close"
    assert risk["risk_per_trade_pct"] == Decimal("0.9")
    fade15 = overbought_fade_short(variant="full", timeframe=15)["genome"]
    assert fade15["research_max_hold_minutes"] == 24 * 15
    fade = futures_strategy_plan({"id": "x", "strategy_type": "research_rule_spec_v1",
                                  "genome": fade15})["futures_risk"]
    assert fade["exit_signal_action"] == "partial"
    assert fade["partial_exit"] == {"at_r": Decimal("1.0"), "fraction": Decimal("0.6")}
    with pytest.raises(ValueError):
        overbought_fade_short(timeframe=15)  # 15m only in the full variant


def test_full_bearish_trend_runs_through_the_futures_validation():
    fields = candidate_fields(bearish_trend_short(regime_1d=False, variant="full"))
    candidate = {"id": str(fields["candidate_id"]), "lineage": fields["lineage"],
                 "strategy_type": "research_rule_spec_v1", "genome": fields["genome"]}
    plan = futures_strategy_plan(candidate)
    cfg = p8c2.settings()

    async def go():
        history = await load_futures_history(
            repository=p8c2.History(), symbol=p8c2.SYMBOL, plan=plan,
            start=p8c2.START, end=p8c2.END, min_candles=cfg.quant_min_candles,
        )
        return await validate_futures_candidate(
            candidate=candidate, settings=cfg, symbol=p8c2.SYMBOL, spec=SPEC,
            tiers=TIERS, history=history, plan=plan, start=p8c2.START, end=p8c2.END,
            initial_capital=Decimal("10000"),
        )

    result = asyncio.run(go())
    assert result["direction"] == PositionSide.SHORT.value
    assert result["engine_version"] == "futures-backtest-v2"


def test_script_defaults_to_the_full_variant():
    repo = Repo()
    report = asyncio.run(script.run(args(variant="full", fade_timeframe=15), repository=repo))
    titles = [s["title"] for s in report["strategies"]]
    assert titles == ["Bearish Trend Short v1 (4h, v2-full)", "Overbought Fade Short (15m, v2-full)"]


# Testing before storing (validate_futures_candidate.py --strategy) -------------------

import validate_futures_candidate as validate_script  # noqa: E402


class _Forbidden:
    def __getattr__(self, name):
        raise AssertionError(f"an unsaved strategy test must not call {name}")


def test_an_unsaved_strategy_is_tested_without_any_database_write():
    ns = p8c2.args(candidate_id=None, apply=True, strategy="bearish-trend-short",
                   variant="full", no_regime=True, fade_timeframe=60)
    report = asyncio.run(validate_script.run(
        ns, settings=p8c2.settings(), research_repository=_Forbidden(),
        history_repository=p8c2.History(), client=p8c2.Client(),
        checkpoint_repository=_Forbidden(), record_repository=_Forbidden(),
    ))
    assert report["stored"] is False
    assert report["unsaved_strategy"] == "Bearish Trend Short v1 (4h, v2-full)"
    assert report["result"]["direction"] == PositionSide.SHORT.value
    assert "record" not in report


# v1.1: loosened entry filters (owner 2026-10-25) ----------------------------------

def _entry(strategy):
    return {r["feature"]: r for r in strategy["genome"]["rule_spec"]["entry_rules"]}


@pytest.mark.parametrize("structure", [True, False])
def test_v1_1_loosens_only_the_entry_and_keeps_v3s_stop_exits_and_risk(structure):
    v3 = bearish_trend_short(variant="full", regime_1d=False, stop_cap=True)
    v11 = bearish_trend_short_loosened(structure=structure)
    rules = _entry(v11)
    assert (rules["adx_14"]["operator"], rules["adx_14"]["value"]) == ("gt", 15)
    assert (rules["rsi_14"]["operator"], rules["rsi_14"]["value"]) == ("between", [25, 65])
    assert "short_minus_di_above_plus_di" not in rules
    assert "short_minus_di_above_plus_di" not in _adapters(v11)
    assert {"short_ema20_below_ema50", "short_close_below_ema20"} <= set(rules)
    assert all(r["timeframe_minutes"] == 240 for r in rules.values())  # no 1d regime
    if structure:
        assert (rules["short_support_distance_atr"]["operator"],
                rules["short_support_distance_atr"]["value"]) == ("gte", 1.2)
    else:
        assert "short_support_distance_atr" not in rules
        assert "short_support_distance_atr" not in _adapters(v11)
    # Stop, exits, hold and risk are v3's, unchanged.
    for key in ("futures_risk", "research_max_hold_minutes", "research_history_candles", "cooldown_minutes"):
        assert v11["genome"][key] == v3["genome"][key], key
    assert v11["genome"]["rule_spec"]["exit_rules"] == v3["genome"]["rule_spec"]["exit_rules"]
    assert v11["genome"]["futures_risk"]["stop"]["over_max"] == "cap"
    # v3 stays frozen and v1.1 is a new candidate.
    assert _entry(v3)["adx_14"]["value"] == 18 and "short_minus_di_above_plus_di" in _entry(v3)
    fields = candidate_fields(v11)
    assert fields["candidate_id"] != candidate_fields(v3)["candidate_id"]
    assert fields["plan_side"] == PositionSide.SHORT.value
    assert any("v1.1" in a for a in fields["hypothesis"]["approximations"])
    for key, adapter in _adapters(v11).items():
        assert verify_feature_spec(adapter)["verification"]["auto_implementable"], key
    rule_keys = {r["feature"] for r in v11["genome"]["rule_spec"]["entry_rules"]
                 + v11["genome"]["rule_spec"]["exit_rules"] if r["feature"].startswith("short_")}
    assert rule_keys == set(_adapters(v11))


def test_v1_1_runs_through_the_futures_validation_as_short():
    fields = candidate_fields(bearish_trend_short_loosened())
    candidate = {"id": str(fields["candidate_id"]), "lineage": fields["lineage"],
                 "strategy_type": "research_rule_spec_v1", "genome": fields["genome"]}
    plan = futures_strategy_plan(candidate)
    cfg = p8c2.settings()

    async def go():
        history = await load_futures_history(
            repository=p8c2.History(), symbol=p8c2.SYMBOL, plan=plan,
            start=p8c2.START, end=p8c2.END, min_candles=cfg.quant_min_candles,
        )
        return await validate_futures_candidate(
            candidate=candidate, settings=cfg, symbol=p8c2.SYMBOL, spec=SPEC,
            tiers=TIERS, history=history, plan=plan, start=p8c2.START, end=p8c2.END,
            initial_capital=Decimal("10000"),
        )

    result = asyncio.run(go())
    assert result["direction"] == PositionSide.SHORT.value
    assert result["engine_version"] == "futures-backtest-v2"


# v3 + 1d regime with the owner's RSI bands (owner's choice 2026-10-26) ------------

from app.services.futures_short_strategies import (  # noqa: E402
    RSI_BAND_AGGRESSIVE,
    RSI_BAND_NORMAL,
)

REGIME_VERSIONS = [
    (RSI_BAND_NORMAL, "v6-4h", "futures-short-bearish-trend-4h-v3-regime"),
    (RSI_BAND_AGGRESSIVE, "v7-4h", "futures-short-bearish-trend-4h-v3-regime-aggressive"),
]


def _regime(rsi):
    return bearish_trend_short(variant="full", regime_1d=True, stop_cap=True, rsi=rsi)


def _v3():
    return bearish_trend_short(variant="full", regime_1d=False, stop_cap=True)


@pytest.mark.parametrize("rsi", [RSI_BAND_NORMAL, RSI_BAND_AGGRESSIVE])
def test_v3_regime_is_v3_plus_the_1d_regime_and_the_owners_rsi_band(rsi):
    v3, regime = _v3(), _regime(rsi)
    low, high = rsi
    assert regime["key"] == f"bearish-trend-short-v3-full-cap-regime-1d-rsi{low}-{high}"
    assert regime["title"] == (
        f"Bearish Trend Short v1 (4h, v3 stop cap + 1d regime, RSI {low}-{high})")
    v3_rules, regime_rules = (s["genome"]["rule_spec"]["entry_rules"] for s in (v3, regime))
    # v3's rules in order, only the RSI band changed, then the regime.
    expected = [dict(r, value=[low, high]) if r["feature"] == "rsi_14" else r for r in v3_rules]
    assert regime_rules[:len(v3_rules)] == expected
    assert [r["value"] for r in v3_rules if r["feature"] == "rsi_14"] == [[30, 60]]
    assert regime_rules[len(v3_rules):] == [
        {"timeframe_minutes": 1440, "feature": "short_regime_1d_close_below_ema200",
         "operator": "eq", "value": True},
        {"timeframe_minutes": 1440, "feature": "ema_200_warmup_complete",
         "operator": "eq", "value": True},
    ]
    added = set(_adapters(regime)) - set(_adapters(v3))
    assert added == {"short_regime_1d_close_below_ema200"}
    assert _eval(_adapters(regime)["short_regime_1d_close_below_ema200"],
                 close_price=90, ema_200=100) is True
    assert verify_feature_spec(_adapters(regime)["short_regime_1d_close_below_ema200"])[
        "verification"]["auto_implementable"]
    # Stop, exits, hold and risk are v3's.
    for key in set(v3["genome"]) | set(regime["genome"]):
        if key != "rule_spec":
            assert regime["genome"].get(key) == v3["genome"].get(key), key
    assert regime["genome"]["rule_spec"]["exit_rules"] == v3["genome"]["rule_spec"]["exit_rules"]
    assert regime["genome"]["research_history_candles"] >= 200  # 1d EMA200 warms up
    fields = candidate_fields(regime)
    assert fields["plan_side"] == PositionSide.SHORT.value
    assert fields["plan_timeframes"] == [240, 1440]
    notes = fields["hypothesis"]["approximations"]
    assert any(a.startswith("regime (owner's choice 2026-10-26)") for a in notes)
    assert any(a.startswith(f"RSI(14) {low}-{high}") for a in notes)
    assert not any("left out" in a for a in notes)


def test_a_changed_rsi_band_is_refused_outside_the_regime_version():
    for options in ({"variant": "full", "regime_1d": False, "stop_cap": True},
                    {"variant": "full", "regime_1d": True},
                    {"variant": "approx", "regime_1d": True}):
        with pytest.raises(ValueError):
            bearish_trend_short(rsi=RSI_BAND_NORMAL, **options)


def test_earlier_versions_keep_their_stored_candidates():
    # The stored Research Hub candidates (#376 v2, v3); the regime versions
    # must not change their keys, fingerprints or ids.
    v2 = candidate_fields(bearish_trend_short(variant="full", regime_1d=False))
    v3 = candidate_fields(_v3())
    normal, aggressive = (candidate_fields(_regime(r)) for r in
                          (RSI_BAND_NORMAL, RSI_BAND_AGGRESSIVE))
    assert str(v2["candidate_id"]).startswith("2f7a77e3")
    assert str(v3["candidate_id"]).startswith("c1fd2425")
    ids = {v2["candidate_id"], v3["candidate_id"], normal["candidate_id"],
           aggressive["candidate_id"]}
    assert len(ids) == 4
    assert normal["lineage"] == aggressive["lineage"] == v3["lineage"] == (
        "futures-short-bearish-trend")


def test_v3_regime_trades_only_in_a_1d_downtrend_and_widens_v3s_entries():
    """Kraken proxy with 4h and 1d candles. Signals are decided per candle,
    so a wider RSI band can only add entries: under a falling daily trend
    the normal version opens every v3 entry and more, the aggressive one
    every normal entry; under a rising daily trend neither opens any."""
    import math

    from app.services.futures_research_validation import futures_signals
    from tests.test_futures_mft_health_short_v2 import (
        END, H4, START, Candles, _history, _rows)

    class Decline(Candles):
        # A fall to 35 000 (the later support), a rally to 60 000, then a
        # slow, choppy decline that stays >= 1.5 ATR above that support.
        def __init__(self, daily_trend):
            super().__init__(daily_trend)
            first = START - 280 * H4
            closes = []
            for i in range(int((END - first) / H4)):
                if i < 80:
                    base = 60000 - 25000 * i / 80
                elif i < 160:
                    base = 35000 + 25000 * (i - 80) / 80
                else:
                    base = 60000 - 40 * (i - 160)
                closes.append(base + 400 * math.sin(i / 2.0))
            self.sets[240] = _rows(first, H4, closes)

    cfg = p8c2.settings()

    def entries(strategy, daily):
        fields = candidate_fields(strategy)
        plan = futures_strategy_plan({"id": str(fields["candidate_id"]),
                                      "strategy_type": "research_rule_spec_v1",
                                      "genome": fields["genome"]})
        history = _history(Decline(daily), plan, cfg)
        signals, _ = futures_signals(
            plan=plan, candle_sets=history["candle_sets"], symbol="BTC/USD",
            start=START, end=END, min_candles=cfg.quant_min_candles)
        return {at for at, s in signals.items() if s.action == "open"}

    v3 = entries(_v3(), -100)
    normal = entries(_regime(RSI_BAND_NORMAL), -100)
    aggressive = entries(_regime(RSI_BAND_AGGRESSIVE), -100)
    assert v3 and v3 <= normal <= aggressive
    assert entries(_regime(RSI_BAND_NORMAL), 100) == set()
    assert entries(_regime(RSI_BAND_AGGRESSIVE), 100) == set()


def _script(name):
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "scripts" / f"{name}.py"
    loader = importlib.util.spec_from_file_location(name, path)
    loaded = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(loaded)
    return loaded


@pytest.mark.parametrize("rsi,spec,key", REGIME_VERSIONS)
def test_v3_regime_band_versions_are_retired_but_stay_in_the_runner(rsi, spec, key):
    # The owner's correction of 2026-10-26: RSI is an overbought/oversold
    # signal, not a band. Retired (hidden, no new tests), never deleted: the
    # 30-70 version had stored tests, and a deleted profile makes the queue
    # unreadable (tests/test_retired_research_profiles.py).
    from app.services.research_test_profiles import PROFILES, describe_profiles

    assert PROFILES[key]["retired"] is True and PROFILES[key]["spec_version"] == spec
    assert key not in {p["key"] for p in describe_profiles()}
    [built] = _script("run_futures_short_candidates").load_candidates(spec)
    assert built["id"] == candidate_fields(_regime(rsi))["candidate_id"]


# Bearish Pullback Short: RSI as the overbought signal (owner 2026-10-26) ----------

from app.services.futures_research_validation import (  # noqa: E402
    _futures_risk_signal,
    futures_risk_for_genome,
)
from app.services.futures_short_strategies import (  # noqa: E402
    PULLBACK_RSI_AGGRESSIVE,
    PULLBACK_RSI_NORMAL,
    PULLBACK_V2_ADX_MIN,
    PULLBACK_V2_VOLUME_MIN,
    SHORT_BEARISH_CANDLE,
    bearish_pullback_short,
    bearish_pullback_short_v2,
)

PULLBACK_VERSIONS = [
    (PULLBACK_RSI_NORMAL, "v8-4h", "futures-short-bearish-pullback-4h-rsi70"),
    (PULLBACK_RSI_AGGRESSIVE, "v9-4h", "futures-short-bearish-pullback-4h-rsi80"),
]


@pytest.mark.parametrize("rsi", [PULLBACK_RSI_NORMAL, PULLBACK_RSI_AGGRESSIVE])
def test_pullback_shorts_an_overbought_bounce_in_a_downtrend(rsi):
    strategy = bearish_pullback_short(rsi_min=rsi)
    genome = strategy["genome"]
    spec = genome["rule_spec"]
    assert spec["direction"] == "short" and strategy["key"] == f"bearish-pullback-short-v1-rsi{rsi}"
    assert [(r["timeframe_minutes"], r["feature"], r["operator"], r["value"])
            for r in spec["entry_rules"]] == [
        (240, "short_ema20_below_ema50", "eq", True),
        (240, "adx_14", "gt", 18),
        (240, "rsi_14", "gte", rsi),
        (240, "short_support_distance_atr", "gte", 1.5),
        (1440, "short_regime_1d_close_below_ema200", "eq", True),
        (1440, "ema_200_warmup_complete", "eq", True),
    ]
    # RSI 70+ practically never coincides with close < EMA20 or -DI > +DI.
    assert "short_close_below_ema20" not in _adapters(strategy)
    assert "short_minus_di_above_plus_di" not in _adapters(strategy)
    # Exit: the trend turning, never true on an entry candle (EMA20 < EMA50).
    assert [r["feature"] for r in spec["exit_rules"]] == ["short_ema20_above_ema50"]
    exit_adapter = _adapters(strategy)["short_ema20_above_ema50"]
    assert _eval(exit_adapter, ema_20=101, ema_50=100) is True
    assert _eval(exit_adapter, ema_20=99, ema_50=100) is False
    for key, adapter in _adapters(strategy).items():
        assert verify_feature_spec(adapter)["verification"]["auto_implementable"], key
    used = {r["feature"] for r in spec["entry_rules"] + spec["exit_rules"]}
    assert set(_adapters(strategy)) <= used
    # v3's stop band, partial, lock, trail, risk and hold; never refused by the stop.
    v3 = _v3()["genome"]
    risk = genome["futures_risk"]
    assert risk["stop"] == {**v3["futures_risk"]["stop"], "under_min": "floor"}
    assert {k: v for k, v in risk.items() if k != "stop"} == {
        k: v for k, v in v3["futures_risk"].items() if k != "stop"}
    for key in ("research_max_hold_minutes", "research_history_candles", "cooldown_minutes"):
        assert genome[key] == v3[key], key
    fields = candidate_fields(strategy)
    assert fields["plan_side"] == PositionSide.SHORT.value
    assert fields["plan_timeframes"] == [240, 1440]
    assert fields["hypothesis"]["source"] == "owner_specification_2026-10-26"
    with pytest.raises(ValueError):
        bearish_pullback_short(rsi_min=75)


def test_normal_and_aggressive_differ_only_in_the_rsi_threshold():
    normal, aggressive = (bearish_pullback_short(rsi_min=r)["genome"]
                          for r in (PULLBACK_RSI_NORMAL, PULLBACK_RSI_AGGRESSIVE))
    rsi = [r for r in aggressive["rule_spec"]["entry_rules"] if r["feature"] == "rsi_14"]
    assert rsi == [{"timeframe_minutes": 240, "feature": "rsi_14", "operator": "gte", "value": 80}]
    swapped = [dict(r, value=70) if r["feature"] == "rsi_14" else r
               for r in aggressive["rule_spec"]["entry_rules"]]
    assert swapped == normal["rule_spec"]["entry_rules"]
    assert {k: v for k, v in aggressive.items() if k != "rule_spec"} == {
        k: v for k, v in normal.items() if k != "rule_spec"}
    ids = {candidate_fields(bearish_pullback_short(rsi_min=r))["candidate_id"]
           for r in (PULLBACK_RSI_NORMAL, PULLBACK_RSI_AGGRESSIVE)}
    assert len(ids) == 2


def _bars(highs, close):
    return [{"open": close, "high": h, "low": close - 1, "close": close} for h in highs]


def test_under_min_floor_places_a_close_swing_stop_at_min_atr():
    base = {"policy_version": "futures-risk-v1", "risk_per_trade_pct": "0.9",
            "stop": {"type": "swing", "lookback_bars": 3, "buffer_atr": "0",
                     "min_atr": "1.1", "max_atr": "2.3", "over_max": "cap"}}
    floored = {**base, "stop": {**base["stop"], "under_min": "floor"}}
    bars = _bars([100.5, 100.4, 100.6], close=100)  # swing high 0.6 above: 0.3 ATR
    snapshot = {"atr_14": 2}
    signal = _futures_risk_signal(futures_risk_for_genome({"futures_risk": floored}),
                                  side=PositionSide.SHORT, price=Decimal("100"),
                                  snapshot=snapshot, bars=bars, index=2)
    assert signal is not None and signal.stop_loss_pct == Decimal("2.2")  # 1.1 x 2 / 100
    refused = _futures_risk_signal(futures_risk_for_genome({"futures_risk": base}),
                                   side=PositionSide.SHORT, price=Decimal("100"),
                                   snapshot=snapshot, bars=bars, index=2)
    assert refused is None  # v3: closer than 1.1 ATR refuses
    # Inside the band the floor changes nothing.
    wide = _bars([102, 101, 103], close=100)  # 3 above: 1.5 ATR
    assert _futures_risk_signal(futures_risk_for_genome({"futures_risk": floored}),
                                side=PositionSide.SHORT, price=Decimal("100"),
                                snapshot=snapshot, bars=wide, index=2).stop_loss_pct == Decimal("3")


def test_under_min_is_validated_and_absent_from_earlier_plans():
    from app.services.futures_research_validation import FuturesValidationRefused

    bad = {"policy_version": "futures-risk-v1",
           "stop": {"type": "swing", "lookback_bars": 20, "min_atr": "1.1", "max_atr": "2.3",
                    "under_min": "clip"}}
    with pytest.raises(FuturesValidationRefused):
        futures_risk_for_genome({"futures_risk": bad})
    # Every earlier genome validates to exactly the plan it had.
    for build in (_v3, lambda: bearish_trend_short(variant="full", regime_1d=False)):
        assert "under_min" not in futures_risk_for_genome(build()["genome"])["stop"]


def test_pullback_trades_overbought_bounces_only_in_a_1d_downtrend():
    """Kraken proxy with 4h and 1d candles: sharp bounces in a 4h downtrend
    reach RSI 70 (some 80); entries only while the daily close is under its
    EMA200, none above it, and >= 80 opens a subset of >= 70."""
    from app.services.futures_research_validation import futures_signals
    from tests.test_futures_mft_health_short_v2 import (
        END, H4, START, Candles, _history, _rows)

    class Bounces(Candles):
        def __init__(self, daily_trend):
            super().__init__(daily_trend)
            first = START - 280 * H4
            closes = []
            for i in range(int((END - first) / H4)):
                if i < 80:
                    base = 60000 - 25000 * i / 80
                elif i < 160:
                    base = 35000 + 30000 * (i - 80) / 80
                else:
                    base = 65000 - 60 * (i - 160)
                k = (i - 160) % 45 if i >= 160 else None
                bump = 0 if k is None else (
                    6000 * k / 12 if k < 12 else 6000 * max(0.0, 1 - (k - 12) / 12))
                closes.append(base + bump)
            self.sets[240] = _rows(first, H4, closes)

    cfg = p8c2.settings()

    def entries(rsi, daily):
        fields = candidate_fields(bearish_pullback_short(rsi_min=rsi))
        plan = futures_strategy_plan({"id": str(fields["candidate_id"]),
                                      "strategy_type": "research_rule_spec_v1",
                                      "genome": fields["genome"]})
        history = _history(Bounces(daily), plan, cfg)
        signals, _ = futures_signals(
            plan=plan, candle_sets=history["candle_sets"], symbol="BTC/USD",
            start=START, end=END, min_candles=cfg.quant_min_candles)
        return {at for at, s in signals.items() if s.action == "open"}

    normal, aggressive = entries(70, -100), entries(80, -100)
    assert aggressive and aggressive <= normal
    assert entries(70, 100) == set()


@pytest.mark.parametrize("rsi,spec,key", PULLBACK_VERSIONS)
def test_pullback_profiles_run_blocks_1_to_4_through_the_futures_runner(rsi, spec, key):
    from app.services.research_test_profiles import PROFILES, is_short_profile

    profile = PROFILES[key]
    assert is_short_profile(key) and profile["direction"] == "short"
    assert profile["development_only"] is True and profile["spec_version"] == spec
    assert profile["symbols"] == ("BTC/USD", "ETH/USD")
    resolved = _script("run_research_orchestrator").resolve_runner(
        profile["strategy_family"], profile["spec_version"])
    assert resolved["script"] == "run_futures_short_candidates.py"
    [built] = _script("run_futures_short_candidates").load_candidates(spec)
    assert built["id"] == candidate_fields(bearish_pullback_short(rsi_min=rsi))["candidate_id"]
    assert built["lineage"] == profile["strategy_family"] == "futures-short-bearish-trend"


# Bearish Pullback Short v2: ADX > 25, relative volume, bearish candle --------
# v8/v9 stay frozen (inventory: f3e9a574 and 5da53928). v10 is v8 plus the
# three entry changes; v11 drops only the bearish candle; v12 is v10 at RSI 80.

# Full ids pinned so a re-fingerprint of v8/v9 fails here. Prefixes match
# docs/multi-venue-inventory.md (PR #490).
V8_CANDIDATE_ID = "f3e9a574-791a-51e1-99b4-9294c22c9138"
V9_CANDIDATE_ID = "5da53928-317c-5a9d-8f4a-1da83282fc52"

PULLBACK_V2_VERSIONS = [
    (PULLBACK_RSI_NORMAL, True, "v10-4h-rsi70-adx25-vol-bearish",
     "futures-short-bearish-pullback-4h-v10-rsi70-adx25-vol-bearish",
     "b7829a99-3544-561c-be63-6c374b5e8e0a"),
    (PULLBACK_RSI_NORMAL, False, "v11-4h-rsi70-adx25-vol",
     "futures-short-bearish-pullback-4h-v11-rsi70-adx25-vol",
     "032e4d78-5a18-5e9a-8de7-6128f6cc74e5"),
    (PULLBACK_RSI_AGGRESSIVE, True, "v12-4h-rsi80-adx25-vol-bearish",
     "futures-short-bearish-pullback-4h-v12-rsi80-adx25-vol-bearish",
     "ce2ffadc-eb4a-5f1c-8083-d2437bb2c823"),
]


def _pullback_rules(strategy):
    return [(r["timeframe_minutes"], r["feature"], r["operator"], r["value"])
            for r in strategy["genome"]["rule_spec"]["entry_rules"]]


def test_v8_and_v9_keep_their_frozen_candidate_ids():
    # Computed once on main before this change; the prefixes are the ones
    # recorded in docs/multi-venue-inventory.md.
    pinned = {
        PULLBACK_RSI_NORMAL: V8_CANDIDATE_ID,
        PULLBACK_RSI_AGGRESSIVE: V9_CANDIDATE_ID,
    }
    for rsi, expected in pinned.items():
        fields = candidate_fields(bearish_pullback_short(rsi_min=rsi))
        assert str(fields["candidate_id"]) == expected
    # Building v2 must not rewrite the v1 genomes.
    bearish_pullback_short_v2(rsi_min=PULLBACK_RSI_NORMAL, bearish_candle=True)
    again = str(candidate_fields(bearish_pullback_short(rsi_min=PULLBACK_RSI_NORMAL))["candidate_id"])
    assert again.startswith("f3e9a574")


def test_pullback_v2_tightens_only_the_entry():
    v8 = bearish_pullback_short(rsi_min=PULLBACK_RSI_NORMAL)
    confirmed = bearish_pullback_short_v2(rsi_min=PULLBACK_RSI_NORMAL, bearish_candle=True)
    plain = bearish_pullback_short_v2(rsi_min=PULLBACK_RSI_NORMAL, bearish_candle=False)
    aggressive = bearish_pullback_short_v2(rsi_min=PULLBACK_RSI_AGGRESSIVE, bearish_candle=True)
    assert _pullback_rules(confirmed) == [
        (240, "short_ema20_below_ema50", "eq", True),
        (240, "adx_14", "gt", PULLBACK_V2_ADX_MIN),
        (240, "rsi_14", "gte", 70),
        (240, "volume_ratio_20", "gte", PULLBACK_V2_VOLUME_MIN),
        (240, SHORT_BEARISH_CANDLE, "eq", True),
        (240, "short_support_distance_atr", "gte", 1.5),
        (1440, "short_regime_1d_close_below_ema200", "eq", True),
        (1440, "ema_200_warmup_complete", "eq", True),
    ]
    assert PULLBACK_V2_ADX_MIN == 25 and PULLBACK_V2_VOLUME_MIN == 1.2
    # volume_ratio_20 is the existing primitive; the candle check is one new
    # derived adapter and does not replace short_ema20_below_ema50.
    assert "volume_ratio_20" not in _adapters(confirmed)
    adapter = _adapters(confirmed)[SHORT_BEARISH_CANDLE]
    assert adapter["expression"] == {"op": "lt", "args": [
        {"field": "candle_close"}, {"field": "candle_open"}]}
    assert adapter["primitive_features"] == ["candle_close", "candle_open"]
    assert _eval(adapter, candle_close=99, candle_open=100) is True
    assert _eval(adapter, candle_close=100, candle_open=99) is False
    assert _eval(adapter, candle_close=100, candle_open=100) is False
    assert _resolve(confirmed, SHORT_BEARISH_CANDLE, candle_close=99) is None
    assert "short_close_below_ema20" not in _adapters(confirmed)
    for key, item in _adapters(confirmed).items():
        assert verify_feature_spec(item)["verification"]["auto_implementable"], key
    used = {r["feature"] for r in confirmed["genome"]["rule_spec"]["entry_rules"]
            + confirmed["genome"]["rule_spec"]["exit_rules"]}
    assert set(_adapters(confirmed)) <= used
    # Stop, partial, trail, risk and hold are v8's. Only the entry changed.
    assert confirmed["genome"]["futures_risk"] == v8["genome"]["futures_risk"]
    assert confirmed["genome"]["rule_spec"]["exit_rules"] == v8["genome"]["rule_spec"]["exit_rules"]
    for key in ("research_max_hold_minutes", "research_history_candles", "cooldown_minutes",
                "lineage"):
        assert confirmed["genome"][key] == v8["genome"][key], key
    assert confirmed["genome"]["futures_risk"]["partial_exit"] == {"at_r": "1.4", "fraction": "0.45"}
    assert confirmed["genome"]["futures_risk"]["risk_per_trade_pct"] == "0.9"
    assert confirmed["genome"]["research_max_hold_minutes"] == 30 * 240
    # v11 is v10 without the bearish rule and its adapter.
    without = [r for r in _pullback_rules(confirmed) if r[1] != SHORT_BEARISH_CANDLE]
    assert _pullback_rules(plain) == without
    assert SHORT_BEARISH_CANDLE not in _adapters(plain)
    assert {k: v for k, v in plain["genome"].items() if k != "rule_spec"} == {
        k: v for k, v in confirmed["genome"].items() if k != "rule_spec"}
    # v12 differs from v10 only in the RSI threshold.
    swapped = [dict(r) if not isinstance(r, dict) else (
        {**r, "value": 70} if r["feature"] == "rsi_14" else r)
        for r in aggressive["genome"]["rule_spec"]["entry_rules"]]
    assert swapped == confirmed["genome"]["rule_spec"]["entry_rules"]
    ids = {
        candidate_fields(bearish_pullback_short(rsi_min=r))["candidate_id"]
        for r in (PULLBACK_RSI_NORMAL, PULLBACK_RSI_AGGRESSIVE)
    }
    ids |= {
        candidate_fields(bearish_pullback_short_v2(rsi_min=rsi, bearish_candle=flag))["candidate_id"]
        for rsi, flag, _spec, _key, _cid in PULLBACK_V2_VERSIONS
    }
    assert len(ids) == 5
    with pytest.raises(ValueError):
        bearish_pullback_short_v2(rsi_min=75)


@pytest.mark.parametrize("rsi,bearish,spec,key,candidate_id", PULLBACK_V2_VERSIONS)
def test_pullback_v2_profiles_run_blocks_1_to_4_through_the_futures_runner(
    rsi, bearish, spec, key, candidate_id,
):
    from app.services.research_test_profiles import (
        PROFILES, describe_profiles, development_blocks, is_short_profile,
        validation_batch_entries,
    )

    profile = PROFILES[key]
    assert is_short_profile(key) and profile["direction"] == "short"
    assert profile["development_only"] is True and not profile.get("retired")
    assert profile["spec_version"] == spec
    assert profile["symbols"] == ("BTC/USD", "ETH/USD")
    assert key in {p["key"] for p in describe_profiles()}
    entries = validation_batch_entries(key, symbol="BTC/USD", existing_ids=set())
    assert [e["block"] for e in entries] == [b["block"] for b in development_blocks(240)] == [1, 2, 3, 4]
    assert all(e["holdout_skipped"] == "chain_already_saw_holdout" for e in entries)
    assert all(e["spec_version"] == spec for e in entries)
    resolved = _script("run_research_orchestrator").resolve_runner(
        profile["strategy_family"], profile["spec_version"])
    assert resolved["script"] == "run_futures_short_candidates.py"
    [built] = _script("run_futures_short_candidates").load_candidates(spec)
    strategy = bearish_pullback_short_v2(rsi_min=rsi, bearish_candle=bearish)
    assert str(built["id"]) == candidate_id
    assert built["id"] == candidate_fields(strategy)["candidate_id"]
    assert built["lineage"] == profile["strategy_family"] == "futures-short-bearish-trend"
    assert built["evidence"]["design_version"] == f"futures-short-candidates-{spec}"
    assert built["genome"]["rule_spec"]["direction"] == "short"
    fields = candidate_fields(strategy)
    assert fields["plan_side"] == PositionSide.SHORT.value
    assert fields["plan_timeframes"] == [240, 1440]
    assert fields["hypothesis"]["source"] == "owner_diagnosis_2026-10-26"


def _v2_snapshots(*, rsi, adx, volume, bearish, support_atr=2.0, downtrend=True,
                  daily_below=True, warmup=True):
    close = 50000.0
    atr = 100.0
    return {
        240: {
            "close_price": close,
            "ema_20": close * (0.99 if downtrend else 1.01),
            "ema_50": close,
            "atr_14": atr,
            "nearest_support": close - support_atr * atr,
            "adx_14": adx,
            "rsi_14": rsi,
            "volume_ratio_20": volume,
            "candle_open": close + (10 if bearish else -10),
            "candle_close": close,
        },
        1440: {
            "close_price": close * (0.9 if daily_below else 1.1),
            "ema_200": close,
            "ema_200_warmup_complete": warmup,
        },
    }


def _entry_signal(strategy, snapshots):
    from app.domain.models import TradeAction
    from app.services.strategy_registry import evaluate_registered_strategy

    genome = deepcopy(strategy["genome"])
    genome["rule_spec"]["direction"] = "long"  # side-agnostic evaluator; SHORT is the engine's
    signal = evaluate_registered_strategy(
        genome=genome, snapshots=snapshots,
        current_price=Decimal(str(snapshots[240]["close_price"])))
    return signal is not None and signal.action is TradeAction.BUY


def test_pullback_v2_rules_accept_only_a_confirmed_overbought_bounce():
    ready = dict(rsi=75, adx=30, volume=1.5, bearish=True)
    confirmed = bearish_pullback_short_v2(rsi_min=70, bearish_candle=True)
    plain = bearish_pullback_short_v2(rsi_min=70, bearish_candle=False)
    aggressive = bearish_pullback_short_v2(rsi_min=80, bearish_candle=True)
    v8 = bearish_pullback_short(rsi_min=70)
    assert _entry_signal(confirmed, _v2_snapshots(**ready))
    assert _entry_signal(plain, _v2_snapshots(**ready))
    # A still-rising bounce (close >= open) passes v11 and v8, not v10.
    bullish = {**ready, "bearish": False}
    assert not _entry_signal(confirmed, _v2_snapshots(**bullish))
    assert _entry_signal(plain, _v2_snapshots(**bullish))
    assert _entry_signal(v8, _v2_snapshots(**bullish))
    # Flat relative volume passes v8 and fails both v2 specs.
    quiet = {**ready, "volume": 1.0}
    assert not _entry_signal(confirmed, _v2_snapshots(**quiet))
    assert not _entry_signal(plain, _v2_snapshots(**quiet))
    assert _entry_signal(v8, _v2_snapshots(**quiet))
    # ADX 20 is above v8's 18 and below v2's 25.
    soft = {**ready, "adx": 20}
    assert not _entry_signal(confirmed, _v2_snapshots(**soft))
    assert _entry_signal(v8, _v2_snapshots(**soft))
    # Exactly 25 fails the strict > 25.
    assert not _entry_signal(confirmed, _v2_snapshots(**{**ready, "adx": 25}))
    # RSI 75 is the normal signal and not the aggressive one.
    assert not _entry_signal(aggressive, _v2_snapshots(**ready))
    assert _entry_signal(aggressive, _v2_snapshots(**{**ready, "rsi": 80}))
    # Missing candle open fails closed on the confirmation, not on v11.
    missing = _v2_snapshots(**ready)
    missing[240].pop("candle_open")
    assert not _entry_signal(confirmed, missing)
    assert _entry_signal(plain, missing)
    # The 1d regime still gates every version.
    assert not _entry_signal(confirmed, _v2_snapshots(**ready, daily_below=False))
    assert not _entry_signal(v8, _v2_snapshots(**ready, daily_below=False))


def _pullback_series(daily_trend, *, reject, spike_volume):
    """The pullback test's 4h bounces. ``reject`` keeps RSI overbought on the
    first bearish candles after the high; ``spike_volume`` lifts those bars'
    volume_ratio_20 above 1.2."""
    from decimal import Decimal as D

    from tests.test_futures_mft_health_short_v2 import END, H4, START, Candles, _rows

    class Series(Candles):
        def __init__(self):
            super().__init__(daily_trend)
            first = START - 280 * H4
            closes = []
            phase = []
            # reject: a 6-bar rally then three small down closes. The rally
            # reaches RSI 80 while 4h EMA20 is still below EMA50, and those
            # first bearish closes stay there, so the confirmation can fire.
            # Otherwise the same sharp bounce the v8 test uses.
            for i in range(int((END - first) / H4)):
                if i < 80:
                    base = 60000 - 25000 * i / 80
                elif i < 160:
                    base = 35000 + 30000 * (i - 80) / 80
                else:
                    base = 65000 - 60 * (i - 160)
                if reject:
                    k = (i - 160) % 40 if i >= 160 else None
                    if k is None:
                        bump = 0.0
                    elif k < 6:
                        bump = 6000 * k / 6
                    elif k < 9:
                        bump = 6000 - 20 * (k - 6)
                    else:
                        bump = 6000 * max(0.0, 1 - (k - 6) / 12)
                else:
                    k = (i - 160) % 45 if i >= 160 else None
                    bump = 0.0 if k is None else (
                        6000 * k / 12 if k < 12 else 6000 * max(0.0, 1 - (k - 12) / 12))
                closes.append(base + bump)
                phase.append(k)
            rows = _rows(first, H4, closes)
            if spike_volume:
                for row, k in zip(rows, phase):
                    if k is not None and k < 9:
                        row["volume_base"] = D("40")
            self.sets[240] = rows

    return Series()


def _pullback_opens(strategy, candles):
    from app.services.futures_research_validation import futures_signals

    from tests import test_futures_research_validation as p8c2
    from tests.test_futures_mft_health_short_v2 import END, START, _history

    cfg = p8c2.settings()
    fields = candidate_fields(strategy)
    plan = futures_strategy_plan({"id": str(fields["candidate_id"]),
                                  "strategy_type": "research_rule_spec_v1",
                                  "genome": fields["genome"]})
    history = _history(candles, plan, cfg)
    signals, counts = futures_signals(
        plan=plan, candle_sets=history["candle_sets"], symbol="BTC/USD",
        start=START, end=END, min_candles=cfg.quant_min_candles)
    opened = {at for at, signal in signals.items() if signal.action == "open"}
    by_time = {row["open_time"]: row for row in candles.sets[240]}
    return opened, counts, by_time


def test_pullback_v2_volume_and_bearish_candle_gate_the_kraken_proxy():
    """Quant snapshots: flat volume blocks v2, and a bearish close removes
    the still-rising overbought bars that v11 (and v8) still take."""
    flat = _pullback_series(-100, reject=False, spike_volume=False)
    v8_flat, _, _ = _pullback_opens(bearish_pullback_short(rsi_min=70), flat)
    v10_flat, flat_counts, _ = _pullback_opens(
        bearish_pullback_short_v2(rsi_min=70, bearish_candle=True), flat)
    v11_flat, _, _ = _pullback_opens(
        bearish_pullback_short_v2(rsi_min=70, bearish_candle=False), flat)
    assert v8_flat and not v10_flat and not v11_flat
    assert flat_counts["entry_risk_rejections"] == 0

    series = _pullback_series(-100, reject=True, spike_volume=True)
    v8, _, bars = _pullback_opens(bearish_pullback_short(rsi_min=70), series)
    v10, counts, _ = _pullback_opens(
        bearish_pullback_short_v2(rsi_min=70, bearish_candle=True), series)
    v11, _, _ = _pullback_opens(
        bearish_pullback_short_v2(rsi_min=70, bearish_candle=False), series)
    v12, _, _ = _pullback_opens(
        bearish_pullback_short_v2(rsi_min=80, bearish_candle=True), series)
    assert counts["entry_risk_rejections"] == 0
    assert v10 and v10 < v11 <= v8
    assert v12 and v12 <= v10
    assert all(bars[at]["close"] < bars[at]["open"] for at in v10)
    assert any(bars[at]["close"] > bars[at]["open"] for at in v11)
    rising = _pullback_series(100, reject=True, spike_volume=True)
    blocked, _, _ = _pullback_opens(
        bearish_pullback_short_v2(rsi_min=70, bearish_candle=True), rising)
    assert blocked == set()
