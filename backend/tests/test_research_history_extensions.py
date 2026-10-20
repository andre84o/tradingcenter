"""Research history primitives and research-only hypothesis/stop boundaries."""
from decimal import Decimal

import pytest

from app.services.backtest_analysis import build_research_entry_risk_plan
from app.services.paper_activation import paper_runtime_compatibility
from app.services.paper_research_exits import paper_entry_risk_plan
from app.services.quant import quant_research_feature_series
from app.services.research_feature_engine import (
    evaluate_history_feature,
    verify_history_feature_spec,
)
from app.services.strategy_registry import normalize_research_entry_risk
from tests.test_research_exit_and_entry_risk import _genome


def _spec(expression, *, lookback=60, hypothesis=False):
    provenance = (
        {
            "source": "system_hypothesis",
            "hypothesis_id": "bb-fade-research-2026-10",
            "rationale": "Test an explicit unvalidated range hypothesis",
            "execution_authority": False,
        }
        if hypothesis else
        {"source": "source_evidence", "segment_indexes": [0]}
    )
    return {
        "feature_key": "research_test_adapter",
        "mode": "contextual_boundary",
        "value_type": "boolean",
        "primitive_features": ["rsi_14"],
        "history_spec": {
            "lookback_bars": lookback,
            "research_only": bool(hypothesis),
            "parameter_provenance": provenance,
            "expression": expression,
        },
    }


def test_history_feature_lag_slope_numeric_and_missing_value():
    candles = [{"rsi_14": v} for v in [1, 2, 3, 4]]
    lag = _spec({"lag": {"feature": "rsi_14", "bars": 1}}, lookback=2)
    slope = _spec(
        {"slope": {"feature": "rsi_14", "lookback": 3, "offset": 0}},
        lookback=3,
    )
    assert evaluate_history_feature(lag, candles=candles) == Decimal(3)
    assert evaluate_history_feature(slope, candles=candles) == Decimal(1)
    assert evaluate_history_feature(lag, candles=[{"rsi_14": 1}]) is None
    assert evaluate_history_feature(slope, candles=[{}, {}, {}]) is None


def test_strict_rising_feature_expression_and_adx_now_vs_lag():
    expression = {
        "op": "and",
        "args": [
            {"op": "gt", "args": [
                {"feature": "adx_14"}, {"lag": {"feature": "adx_14", "bars": 1}},
            ]},
            {"op": "gt", "args": [
                {"feature": "adx_14"}, {"const": "20"},
            ]},
        ],
    }
    spec = _spec(expression, lookback=29)
    values = [19]*27 + [21, 23]
    assert evaluate_history_feature(
        spec, candles=[{"adx_14": v} for v in values]
    ) is True
    assert evaluate_history_feature(
        spec, candles=[{"adx_14": v} for v in [19]*27 + [23, 21]]
    ) is False

    monotonic = _spec({
        "op": "and", "args": [
            {"op": "gt", "args": [
                {"feature": "rsi_14"}, {"lag": {"feature": "rsi_14", "bars": 1}},
            ]},
            {"op": "gt", "args": [
                {"lag": {"feature": "rsi_14", "bars": 1}},
                {"lag": {"feature": "rsi_14", "bars": 2}},
            ]},
        ],
    }, lookback=3)
    assert evaluate_history_feature(
        monotonic, candles=[{"rsi_14": v} for v in [10, 12, 13]]
    ) is True
    assert evaluate_history_feature(
        monotonic, candles=[{"rsi_14": v} for v in [10, 14, 13]]
    ) is False


def test_ema50_lag_and_slope_on_closed_240m_history():
    candles = [
        {"open": str(i+99), "high": str(i+101), "low": str(i+98),
         "close": str(i+100)}
        for i in range(65)
    ]
    spec = _spec({"slope": {
        "feature": "ema_50", "lookback": 3, "offset": 0,
    }}, lookback=52)
    assert verify_history_feature_spec(spec)["required_history_bars"] == 52
    actual = evaluate_history_feature(spec, candles=candles[-52:])
    assert actual is not None and actual > 0
    assert evaluate_history_feature(spec, candles=candles[-51:]) is None
    assert quant_research_feature_series(candles[:49], "ema_50")[-1] is None


def test_adx_lag_and_recent_rise():
    candles = [
        {"high": str(i+102), "low": str(i+98), "close": str(i+100)}
        for i in range(55)
    ]
    spec = _spec({"lag": {"feature": "adx_14", "bars": 1}}, lookback=29)
    assert verify_history_feature_spec(spec)["required_history_bars"] == 29
    assert evaluate_history_feature(spec, candles=candles[-29:]) == Decimal("100")
    assert evaluate_history_feature(spec, candles=candles[-28:]) is None


def test_recent_20_low_in_last_six_is_a_real_event():
    # Earlier 20 bars 10; a low of 8 occurs inside the latest six bars.
    values = [10]*20 + [10, 10, 8, 10, 10, 10]
    spec = _spec({"recent_low": {
        "feature": "rsi_14", "reference_lookback": 20,
        "within": 6, "op": "lt",
    }}, lookback=26)
    assert verify_history_feature_spec(spec)["required_history_bars"] == 26
    assert evaluate_history_feature(
        spec, candles=[{"rsi_14": v} for v in values]
    ) is True
    assert evaluate_history_feature(
        spec, candles=[{"rsi_14": v} for v in [10]*26]
    ) is False
    assert evaluate_history_feature(
        spec, candles=[{"rsi_14": v} for v in values[1:]]
    ) is None


def test_recent_bollinger_low_uses_quant_values_without_future():
    prices = [100 + 0.4*(i%5) + 0.03*i for i in range(65)]
    candles = [{"close": str(v)} for v in prices]
    spec = _spec({"recent_low": {
        "feature": "bollinger_bandwidth_pct",
        "reference_lookback": 20, "within": 6,
    }}, lookback=45)
    assert verify_history_feature_spec(spec)["required_history_bars"] == 45
    outcome = evaluate_history_feature(spec, candles=candles[-45:])
    assert isinstance(outcome, bool)
    assert evaluate_history_feature(spec, candles=candles[-44:]) is None
    assert evaluate_history_feature(
        spec, candles=(candles + [{"close": "99999"}])[-46:-1],
    ) == outcome


def test_system_hypothesis_explicit_and_rejected_for_paper():
    spec = _spec({"rolling": {
        "op": "min", "feature": "rsi_14", "lookback": 3, "offset": 0,
    }}, lookback=3, hypothesis=True)
    verified = verify_history_feature_spec(spec)
    assert verified["auto_implementable"]
    assert evaluate_history_feature(
        spec, candles=[{"rsi_14": 2}, {"rsi_14": 5}, {"rsi_14": 1}],
    ) == Decimal(1)
    from copy import deepcopy
    bad = deepcopy(spec)
    bad["history_spec"]["parameter_provenance"]["rationale"] = ""
    assert "history_parameters_not_source_grounded" in (
        verify_history_feature_spec(bad)["errors"]
    )
    genome = _genome()
    genome["rule_spec"]["feature_adapters"] = {"research_test_adapter": spec}
    genome["rule_spec"]["entry_rules"] = [{
        "timeframe_minutes": 15, "feature": "research_test_adapter",
        "operator": "gt", "value": 0,
    }]
    supported, reasons = paper_runtime_compatibility(
        genome=genome, strategy_type="research_rule_spec_v1",
    )
    assert not supported
    assert "system_hypothesis_not_paper_supported" in reasons


STRUCTURE = {
    "policy_version": "structure-20-atr-research-v1",
    "atr_timeframe_minutes": 240,
    "reference": "low_20",
    "buffer_atr_multiple": "0.5",
    "min_distance_atr": "1",
    "max_distance_atr": "2.5",
    "take_profit_rr": None,
}


def test_structure_stop_is_research_only_and_bounded():
    normalized = normalize_research_entry_risk(STRUCTURE)
    assert normalized["reference"] == "low_20"
    plan = build_research_entry_risk_plan(STRUCTURE)
    assert plan is not None
    result = plan({"price": Decimal("100"), "snapshots": {
        240: {"atr_14": "5", "support_20": "90", "resistance_20": "110"},
    }})
    assert result["approved"] is True
    assert result["stop_loss_price_usd"] == Decimal("87.5")
    assert result["structure_stop_distance_atr"] == Decimal("2.5")
    high = {**STRUCTURE, "reference": "high_20"}
    rejected = build_research_entry_risk_plan(high)(
        {"price": Decimal("100"), "snapshots": {
            240: {"atr_14": "5", "resistance_20": "110"},
        }}
    )
    assert rejected["approved"] is False
    assert rejected["reason"] == "invalid_long_structure_stop"
    genome = _genome(research_entry_risk=STRUCTURE)
    allowed, reasons = paper_runtime_compatibility(
        genome=genome, strategy_type="research_rule_spec_v1",
    )
    assert not allowed
    assert "research_structure_stop_not_paper_supported" in reasons
    paper = paper_entry_risk_plan(
        genome=genome, price=Decimal("100"),
        snapshots={240: {"atr_14": "5", "support_20": "90"}},
    )
    assert paper["approved"] is False
    assert paper["reason"] == "research_structure_stop_not_paper_supported"


@pytest.mark.parametrize("bad", [
    {**STRUCTURE, "min_distance_atr": "3", "max_distance_atr": "2.5"},
    {**STRUCTURE, "reference": "invented"},
    {**STRUCTURE, "buffer_atr_multiple": "-1"},
    {**STRUCTURE, "unknown_field": 1},
])
def test_bad_structure_policy_fails_closed(bad):
    with pytest.raises(ValueError):
        normalize_research_entry_risk(bad)
