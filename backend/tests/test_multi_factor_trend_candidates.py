"""Research indicator and multi-factor profile contract tests (no VPS)."""

import importlib.util
from pathlib import Path

import pytest
import pandas as pd

from app.services.quant import (
    _rsi_series,
    compute_quant_snapshot,
    quant_research_feature_series,
)
from app.services.research_feature_builder import (
    evaluate_feature_adapter,
    verify_feature_spec,
)
from app.services.research_test_profiles import PROFILES, describe_profiles
from app.services.research_rules import SUPPORTED_FEATURES

from test_quant import make_candles

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
_spec = importlib.util.spec_from_file_location(
    "run_multi_factor_trend_candidates",
    SCRIPTS / "run_multi_factor_trend_candidates.py",
)
multi = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(multi)


@pytest.mark.parametrize("period", [7, 9, 10, 12])
def test_rsi_variants_preserve_warmup_and_avoid_future_candles(period):
    candles = make_candles(count=240)
    feature = f"rsi_{period}"
    assert feature in SUPPORTED_FEATURES
    points = quant_research_feature_series(candles, feature)
    assert len(points) == 240
    assert all(v is None for v in points[:period])
    assert all(0 <= v <= 100 for v in points[period:])
    early = quant_research_feature_series(candles[:100], feature)
    assert points[:100] == early


def test_rsi14_baseline_and_dmi_adx_are_unchanged():
    candles = make_candles(count=240)
    snapshot = compute_quant_snapshot(
        candles=candles, order_book_imbalance=0,
        exchange="kraken", symbol="BTC/USD", interval_minutes=60,
        include_market_structure=True,
    )
    assert snapshot["rsi_14"] == pytest.approx(_rsi_series(
        pd.Series([float(c["close"]) for c in candles]), 14
    ).iloc[-1])
    assert 0 <= snapshot["plus_di_14"] <= 100
    assert 0 <= snapshot["minus_di_14"] <= 100
    assert 0 <= snapshot["adx_14"] <= 100
    assert snapshot["ema_20"] > 0
    assert snapshot["nearest_resistance_distance_atr"] is None or (
        snapshot["nearest_resistance_distance_atr"] >= 0
    )


@pytest.mark.parametrize("feature", ["ema_20", "plus_di_14", "minus_di_14"])
def test_point_in_time_indicator_history(feature):
    candles = make_candles(count=240)
    history = quant_research_feature_series(candles, feature)
    assert history == quant_research_feature_series(candles[:130], feature) + history[130:]
    assert history[-1] is not None


def test_three_frozen_research_only_candidates_have_distinct_filters():
    candidates = multi.build_candidates()
    assert [c["label"] for c in candidates] == ["A", "B", "C"]
    assert len({str(c["id"]) for c in candidates}) == 3
    assert candidates == multi.build_candidates()
    rules = {c["label"]: c["genome"]["rule_spec"]["entry_rules"] for c in candidates}
    assert [rule["feature"] for rule in rules["A"]] == [
        "rsi_14", "rsi_14", "mft_ema_bullish_60",
        "nearest_resistance_distance_atr",
    ]
    assert any(rule["feature"] == "adx_14" for rule in rules["B"])
    assert any(rule["feature"] == "volume_ratio_20" for rule in rules["B"])
    assert any(rule["timeframe_minutes"] == 240 for rule in rules["C"])
    for candidate in candidates:
        genome = candidate["genome"]
        assert genome["research_only"] is True
        assert genome["rule_spec"]["direction"] == "long"
        assert genome["research_entry_risk"] == multi.ENTRY_RISK
        assert genome["research_exit_policy"] == multi.EXIT_POLICY
        assert candidate["evidence"]["provenance"]["execution_authority"] is False
        for adapter in genome["rule_spec"]["feature_adapters"].values():
            assert verify_feature_spec(adapter)["verification"]["auto_implementable"]


def test_ema_di_adapters_fail_closed_on_missing_inputs():
    adapters = multi.adapters()
    assert evaluate_feature_adapter(
        snapshot={"ema_20": 110, "ema_50": 100, "close_price": 111},
        feature="mft_ema_bullish_60", adapters=adapters,
    ) is True
    assert evaluate_feature_adapter(
        snapshot={"ema_20": None, "ema_50": 100, "close_price": 111},
        feature="mft_ema_bullish_60", adapters=adapters,
    ) is None
    assert evaluate_feature_adapter(
        snapshot={"plus_di_14": 24, "minus_di_14": 16},
        feature="mft_plus_di_dominant_60", adapters=adapters,
    ) is True


def test_research_hub_profiles_are_manual_and_match_runner():
    orchestrator_spec = importlib.util.spec_from_file_location(
        "run_research_orchestrator", SCRIPTS / "run_research_orchestrator.py"
    )
    orchestrator = importlib.util.module_from_spec(orchestrator_spec)
    orchestrator_spec.loader.exec_module(orchestrator)
    for label in ("a", "b", "c"):
        key = f"multi-factor-trend-{label}"
        profile = PROFILES[key]
        runner = orchestrator.resolve_runner(profile["strategy_family"], "v1")
        assert runner["script"] == "run_multi_factor_trend_candidates.py"
        assert runner["signal_interval_minutes"] == 60
        assert runner["evaluation_interval_minutes"] is None
        assert profile["symbols"] == ("BTC/USD", "ETH/USD")
    visible = {p["key"] for p in describe_profiles()}
    assert {"multi-factor-trend-a", "multi-factor-trend-b", "multi-factor-trend-c"} <= visible


def test_four_hour_a_is_exact_candle_timeframe_port_of_frozen_one_hour_a():
    from copy import deepcopy

    original = multi.build_candidates()[0]
    four_hour_candidates = multi.build_candidates(multi.FOUR_HOUR_SPEC_VERSION)
    assert len(four_hour_candidates) == 1
    clone = four_hour_candidates[0]
    assert clone == multi.build_candidates(multi.FOUR_HOUR_SPEC_VERSION)[0]
    assert clone["label"] == "A4H"
    assert clone["lineage"] == "multi-factor-trend-a-4h"
    assert clone["id"] != original["id"]
    assert clone["fingerprint"] != original["fingerprint"]
    assert clone["evidence"]["design_version"] == multi.FOUR_HOUR_SPEC_VERSION
    assert clone["genome"]["research_only"] is True

    rules = clone["genome"]["rule_spec"]["entry_rules"]
    assert all(rule["timeframe_minutes"] == 240 for rule in rules)
    assert [(r["feature"], r["operator"], r["value"]) for r in rules] == [
        ("rsi_14", "gt", 20),
        ("rsi_14", "lt", 80),
        ("mft_ema_bullish_240", "eq", True),
        ("nearest_resistance_distance_atr", "gte", 2.0),
    ]
    assert clone["genome"]["research_entry_risk"]["atr_timeframe_minutes"] == 240
    assert clone["genome"]["research_exit_policy"]["atr_trail"]["atr_timeframe"] == 240

    # Reverse only timeframe/identity changes and compare EVERY frozen genome
    # field, including risk sizing, exits, max hold and all numeric thresholds.
    restored = deepcopy(clone["genome"])
    restored["lineage"] = original["genome"]["lineage"]
    restored["research_entry_risk"]["atr_timeframe_minutes"] = 60
    restored["research_exit_policy"]["atr_trail"]["atr_timeframe"] = 60
    adapters = restored["rule_spec"]["feature_adapters"]
    adapter = adapters.pop("mft_ema_bullish_240")
    adapter["feature_key"] = "mft_ema_bullish_60"
    adapters["mft_ema_bullish_60"] = adapter
    for rule in restored["rule_spec"]["entry_rules"]:
        rule["timeframe_minutes"] = 60
        if rule["feature"] == "mft_ema_bullish_240":
            rule["feature"] = "mft_ema_bullish_60"
    assert restored == original["genome"]
    assert original == multi.build_candidates()[0]


def test_four_hour_a_profile_resolves_to_distinct_research_runner():
    orchestrator_spec = importlib.util.spec_from_file_location(
        "run_research_orchestrator_4h", SCRIPTS / "run_research_orchestrator.py"
    )
    orchestrator = importlib.util.module_from_spec(orchestrator_spec)
    orchestrator_spec.loader.exec_module(orchestrator)

    profile = PROFILES["multi-factor-trend-a-4h"]
    runner = orchestrator.resolve_runner(profile["strategy_family"], "v2")
    assert runner["script"] == "run_multi_factor_trend_candidates.py"
    assert runner["label"] == "A4H"
    assert runner["signal_interval_minutes"] == 240
    assert runner["evaluation_interval_minutes"] is None
    assert profile["intelligence_poll_seconds"] == 14400
    assert profile["symbols"] == ("BTC/USD", "ETH/USD")

    listed = {p["key"]: p for p in describe_profiles()}
    assert listed["multi-factor-trend-a-4h"]["timeframe"] == "4h"
    assert listed["multi-factor-trend-a"]["timeframe"] == "1h"
    assert listed["multi-factor-trend-a-4h"]["validation_model"] == (
        listed["multi-factor-trend-a"]["validation_model"]
    )
