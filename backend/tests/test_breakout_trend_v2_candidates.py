"""breakout-trend-v2 candidates and the prior_high_20 structure reference."""

import importlib.util
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from app.domain.models import BacktestMode
from app.services.backtest import run_multitimeframe_backtest
from app.services.backtest_analysis import build_research_entry_risk_plan
from app.services.paper_activation import paper_runtime_compatibility
from app.services.paper_research_exits import paper_entry_risk_plan
from app.services.quant import quant_research_feature_series
from app.services.research_feature_builder import verify_feature_spec
from app.services.research_feature_engine import history_requirements_for_genome
from app.services.strategy_registry import (
    normalize_research_entry_risk,
    required_timeframes_for_genome,
    research_exit_policy_for_genome,
)

PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "run_breakout_trend_v2_candidates.py"
)
SPEC = importlib.util.spec_from_file_location(
    "run_breakout_trend_v2_candidates", PATH
)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)

START = datetime(2025, 1, 1, tzinfo=timezone.utc)


V1 = "breakout-trend-v2-candidates-v1"
V2 = "breakout-trend-v2-candidates-v2"


def _candidates(spec=V1):
    return {item["label"]: item for item in module.build_candidates(spec)}


def test_two_deterministic_candidates_differ_only_by_adx_filter():
    first, second = module.build_candidates(V1), module.build_candidates(V1)
    assert [c["id"] for c in first] == [c["id"] for c in second]
    a, b = _candidates()["A"]["genome"], _candidates()["B"]["genome"]
    a_rules = a["rule_spec"]["entry_rules"]
    b_rules = b["rule_spec"]["entry_rules"]
    assert b_rules[: len(a_rules)] == a_rules
    assert [(r["feature"], r["operator"], r["value"]) for r in b_rules[len(a_rules):]] == [
        ("adx_14", "gt", 20),
        (module.ADX_RISING_FEATURE, "eq", True),
    ]
    for genome in (a, b):
        assert genome["research_only"] is True
        # Validation only accepts a cadence at or below the 15-minute poll.
        assert "research_evaluation_interval_minutes" not in genome
        assert genome["risk_per_trade_pct"] == 0.01
        assert genome["research_max_hold_minutes"] == 30 * 24 * 60
        assert genome["rule_spec"]["exit_rules"] == []
        assert tuple(required_timeframes_for_genome(genome)) == (60, 240)


def test_entry_rules_follow_the_specification():
    rules = {
        (r["timeframe_minutes"], r["feature"]): (r["operator"], r["value"])
        for r in _candidates()["A"]["genome"]["rule_spec"]["entry_rules"]
    }
    assert rules == {
        (60, module.BREAKOUT_FEATURE): ("eq", True),
        (60, module.COMPRESSION_FEATURE): ("eq", True),
        (60, "volume_ratio_20"): ("gte", 1.3),
        (240, "ema_200_warmup_complete"): ("eq", True),
        (240, "ema_200_distance_pct"): ("gt", 0),
        (240, module.EMA50_FEATURE): ("eq", True),
    }


def test_exits_are_structure_stop_and_atr_trail_from_one_r():
    genome = _candidates()["A"]["genome"]
    assert normalize_research_entry_risk(genome["research_entry_risk"]) == {
        "policy_version": "structure-20-atr-research-v1",
        "atr_timeframe_minutes": 60,
        "reference": "prior_high_20",
        "buffer_atr_multiple": "0.5",
        "min_distance_atr": "1.0",
        "max_distance_atr": "2.5",
        "take_profit_rr": None,
    }
    assert research_exit_policy_for_genome(genome) == {
        "policy_version": "research-exit-policy-v2",
        "atr_trail": {
            "atr_multiple": "3.0",
            "atr_timeframe": 60,
            "activation_r": "1.0",
        },
    }


def test_history_adapters_are_auto_implementable_research_hypotheses():
    genome = _candidates()["B"]["genome"]
    adapters = genome["rule_spec"]["feature_adapters"]
    assert set(adapters) == {
        module.COMPRESSION_FEATURE,
        module.BREAKOUT_FEATURE,
        module.EMA50_FEATURE,
        module.ADX_RISING_FEATURE,
    }
    for adapter in adapters.values():
        verification = verify_feature_spec(adapter)["verification"]
        assert verification["auto_implementable"] is True, verification
    assert history_requirements_for_genome(genome) == {60: 120, 240: 200}


def test_candidates_have_no_paper_authority():
    genome = _candidates()["A"]["genome"]
    allowed, reasons = paper_runtime_compatibility(
        genome=genome, strategy_type="research_rule_spec_v1"
    )
    assert not allowed
    assert "research_structure_stop_not_paper_supported" in reasons
    plan = paper_entry_risk_plan(genome=genome, price=Decimal("100"), snapshots={})
    assert plan["approved"] is False
    assert plan["reason"] == "research_structure_stop_not_paper_supported"


def _history(highs, *, last_open):
    rows = []
    opened = last_open - timedelta(hours=len(highs) - 1)
    for high in highs:
        rows.append({"open_time": opened, "high": str(high)})
        opened += timedelta(hours=1)
    return rows


def _plan(**overrides):
    return build_research_entry_risk_plan(
        {
            "policy_version": "structure-20-atr-research-v1",
            "atr_timeframe_minutes": 60,
            "reference": "prior_high_20",
            "buffer_atr_multiple": 0.5,
            "min_distance_atr": 1.0,
            "max_distance_atr": 2.5,
            "take_profit_rr": None,
            **overrides,
        }
    )


def test_prior_high_20_excludes_the_breakout_candle():
    last = START + timedelta(hours=40)
    # 20 prior highs peak at 105; the breakout candle's own high is 109.
    history = _history([100] * 5 + list(range(86, 106)) + [109], last_open=last)
    snapshot = {"atr_14": "2", "source_candle_open_time": last.isoformat(),
                "resistance_20": "109"}
    result = _plan()(
        {"price": Decimal("107"), "snapshots": {60: snapshot},
         "feature_history": {60: history}}
    )
    assert result["approved"] is True
    assert result["structure_reference_price_usd"] == Decimal("105")
    assert result["stop_loss_price_usd"] == Decimal("104")
    assert result["structure_stop_distance_atr"] == Decimal("1.5")
    assert result["take_profit_price_usd"] is None

    # The snapshot's high_20 includes the breakout candle: stop 108 is
    # above the entry, so that reference can never accept a breakout.
    legacy = _plan(reference="high_20")(
        {"price": Decimal("107"), "snapshots": {60: snapshot}}
    )
    assert legacy == {"approved": False, "reason": "invalid_long_structure_stop"}


@pytest.mark.parametrize(
    "price, reason",
    [
        (Decimal("105.5"), "structure_stop_outside_atr_bounds"),  # 0.75 ATR
        (Decimal("110"), "structure_stop_outside_atr_bounds"),  # 3.0 ATR
    ],
)
def test_prior_high_20_atr_distance_bounds(price, reason):
    last = START + timedelta(hours=40)
    history = _history([100] * 20 + [104], last_open=last)
    snapshot = {"atr_14": "2", "source_candle_open_time": last.isoformat()}
    result = _plan()(
        {"price": price, "snapshots": {60: snapshot},
         "feature_history": {60: history}}
    )
    assert result == {"approved": False, "reason": reason}


def test_prior_high_20_fails_closed_without_matching_history():
    last = START + timedelta(hours=40)
    snapshot = {"atr_14": "2", "source_candle_open_time": last.isoformat()}
    missing = {"approved": False, "reason": "missing_structure_atr_reference"}
    plan = _plan()
    assert plan({"price": Decimal("103"), "snapshots": {60: snapshot}}) == missing
    short = _history([100] * 20, last_open=last)
    assert plan({"price": Decimal("103"), "snapshots": {60: snapshot},
                 "feature_history": {60: short}}) == missing
    stale = _history([100] * 21, last_open=last - timedelta(hours=1))
    assert plan({"price": Decimal("103"), "snapshots": {60: snapshot},
                 "feature_history": {60: stale}}) == missing


def test_prior_high_matches_candle_times_from_a_non_utc_session():
    # The VPS database returns candle times in its session time zone
    # (+02:00); the snapshot records the same instant in UTC. v1 compared
    # the text and rejected every breakout entry on BTC/USD windows 10-14.
    last = START + timedelta(hours=40)
    stockholm = timezone(timedelta(hours=2))
    history = [
        {**row, "open_time": row["open_time"].astimezone(stockholm)}
        for row in _history([100] * 5 + list(range(86, 106)) + [109], last_open=last)
    ]
    snapshot = {"atr_14": "2", "source_candle_open_time": last.isoformat()}
    result = _plan()(
        {"price": Decimal("107"), "snapshots": {60: snapshot},
         "feature_history": {60: history}}
    )
    assert result["approved"] is True
    assert result["structure_reference_price_usd"] == Decimal("105")


def test_prior_high_fix_invalidates_only_prior_high_checkpoints():
    from app.config import Settings
    from app.services.backtest_analysis import PRIOR_HIGH_REFERENCE_VERSION
    from app.services.research_validation_checkpoint import (
        validation_checkpoint_fingerprint,
    )

    settings = Settings(market_data_symbols="BTC/USD")
    spec = _candidates()["A"]
    candidate = {"id": str(spec["id"]), "lineage": spec["lineage"],
                 "strategy_type": spec["strategy_type"], "genome": spec["genome"]}
    fingerprint = validation_checkpoint_fingerprint(
        candidate=candidate, settings=settings
    )
    atr_genome = {
        **spec["genome"],
        "research_entry_risk": {
            "policy_version": "atr-entry-risk-v1",
            "atr_timeframe_minutes": 60,
            "atr_multiple": 2.0,
            "take_profit_rr": None,
        },
    }
    import app.services.research_validation_checkpoint as checkpoint

    original = checkpoint.PRIOR_HIGH_REFERENCE_VERSION
    try:
        checkpoint.PRIOR_HIGH_REFERENCE_VERSION = "prior-high-reference-v1"
        assert validation_checkpoint_fingerprint(
            candidate=candidate, settings=settings
        ) != fingerprint
        atr_candidate = {**candidate, "genome": atr_genome}
        atr_before = validation_checkpoint_fingerprint(
            candidate=atr_candidate, settings=settings
        )
    finally:
        checkpoint.PRIOR_HIGH_REFERENCE_VERSION = original
    assert PRIOR_HIGH_REFERENCE_VERSION == "prior-high-reference-v2"
    assert validation_checkpoint_fingerprint(
        candidate=atr_candidate, settings=settings
    ) == atr_before


def _synthetic_candles():
    """Uptrend, a tight 30 h range, one volume breakout, a run, a drop."""
    rows, price = [], Decimal(100)

    def add(open_, close, *, pad, volume=100):
        rows.append((open_, max(open_, close) + pad, min(open_, close) - pad, close, volume))

    for index in range(1400):
        close = price + Decimal("0.05") + (Decimal("0.3") if index % 2 else Decimal("-0.25"))
        add(price, close, pad=Decimal("0.5"))
        price = close
    for index in range(30):
        close = price + (Decimal("0.05") if index % 2 else Decimal("-0.05"))
        add(price, close, pad=Decimal("0.4"))
        price = close
    breakout_index = len(rows)
    add(price, price + Decimal("1.6"), pad=Decimal("0.1"), volume=300)
    price += Decimal("1.6")
    for _ in range(40):
        add(price, price + Decimal("0.6"), pad=Decimal("0.2"))
        price += Decimal("0.6")
    for _ in range(40):
        add(price, price - Decimal("0.8"), pad=Decimal("0.2"))
        price -= Decimal("0.8")

    hourly, opened = [], START
    for open_, high, low, close, volume in rows:
        hourly.append({
            "open_time": opened.isoformat(), "open": str(open_), "high": str(high),
            "low": str(low), "close": str(close), "vwap": str(close),
            "volume_base": str(volume), "trade_count": 100,
        })
        opened += timedelta(hours=1)
    four_hour = []
    for start in range(0, len(hourly) - 3, 4):
        group = hourly[start:start + 4]
        four_hour.append({
            "open_time": group[0]["open_time"], "open": group[0]["open"],
            "high": str(max(Decimal(x["high"]) for x in group)),
            "low": str(min(Decimal(x["low"]) for x in group)),
            "close": group[-1]["close"], "vwap": group[-1]["close"],
            "volume_base": str(sum(Decimal(x["volume_base"]) for x in group)),
            "trade_count": 400,
        })
    return hourly, four_hour, breakout_index


def _replay(genome, hourly, four_hour):
    return run_multitimeframe_backtest(
        candle_sets={60: hourly, 240: four_hour},
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=60,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),
        mode=BacktestMode.RESEARCH,
        # The validation cadence (15-minute runtime poll) on 1h candles.
        evaluation_interval_minutes=15,
        history_candles=240,
        min_candles=40,
        evaluation_start=START + timedelta(hours=1380),
        entry_risk_plan=build_research_entry_risk_plan(genome["research_entry_risk"]),
        research_exit_policy=genome["research_exit_policy"],
    )


def test_replay_enters_on_the_breakout_and_exits_on_the_atr_trail():
    hourly, four_hour, breakout_index = _synthetic_candles()
    result = _replay(_candidates()["A"]["genome"], hourly, four_hour)

    assert result["trade_count"] == 1
    trade = result["trade_audit"][0]
    # Decided when the breakout candle closed.
    assert trade["entry_time"] == (
        START + timedelta(hours=breakout_index + 1)
    ).isoformat()
    prior_high = max(Decimal(row["high"]) for row in hourly[breakout_index - 20:breakout_index])
    assert Decimal(trade["stop_loss_price_usd"]) < prior_high
    assert trade["exit_reason"] == "research_atr_trailing_stop_exit"
    assert Decimal(trade["exit_fill_price_usd"]) > Decimal(trade["entry_fill_price_usd"])


def test_adx_variant_requires_adx_to_rise_on_the_breakout():
    hourly, four_hour, breakout_index = _synthetic_candles()
    adx = quant_research_feature_series(
        hourly[breakout_index - 150:breakout_index + 1], "adx_14"
    )
    # The synthetic range keeps ADX flat (> 20 but not higher than the
    # previous candle), so only B's "rising" rule fails.
    assert adx[-1] > 20 and not adx[-1] > adx[-2]
    assert _replay(_candidates()["A"]["genome"], hourly, four_hour)["trade_count"] == 1
    assert _replay(_candidates()["B"]["genome"], hourly, four_hour)["trade_count"] == 0


def test_v1_candidate_ids_are_frozen():
    ids = {c["label"]: str(c["id"]) for c in module.build_candidates(V1)}
    assert ids == {
        # The ids validated on the VPS (experiment 49bd8e01). The first
        # build (56474299/f2274c35) set a 60-minute cadence and was rejected
        # as invalid_research_evaluation_interval before any window.
        "A": "ddd17b82-1264-56a8-8062-83838236fb46",
        "B": "9534264d-2f0d-57f7-b231-9eb46818ae70",
    }
    assert module.SPEC_VERSION == V2


def test_v2_loosens_only_breakout_volume_and_stop_bounds():
    v1 = _candidates(V1)["A"]["genome"]
    v2 = _candidates(V2)["A"]["genome"]
    rules = {
        (r["timeframe_minutes"], r["feature"]): (r["operator"], r["value"])
        for r in v2["rule_spec"]["entry_rules"]
    }
    assert rules == {
        (60, "close_above_prior_10_high_60"): ("eq", True),
        (60, module.COMPRESSION_FEATURE): ("eq", True),
        (60, "volume_ratio_20"): ("gte", 1.0),
        (240, "ema_200_warmup_complete"): ("eq", True),
        (240, "ema_200_distance_pct"): ("gt", 0),
        (240, module.EMA50_FEATURE): ("eq", True),
    }
    assert normalize_research_entry_risk(v2["research_entry_risk"]) == {
        "policy_version": "structure-20-atr-research-v1",
        "atr_timeframe_minutes": 60,
        "reference": "prior_high_10",
        "buffer_atr_multiple": "0.5",
        "min_distance_atr": "1.0",
        "max_distance_atr": "3.5",
        "take_profit_rr": None,
    }
    adapters = v2["rule_spec"]["feature_adapters"]
    breakout = adapters["close_above_prior_10_high_60"]
    rolling = breakout["history_spec"]["expression"]["args"][1]["rolling"]
    assert rolling == {"op": "max", "field": "high", "lookback": 10, "offset": 1}
    assert verify_feature_spec(breakout)["verification"]["auto_implementable"] is True
    # Everything else is the same as v1.
    for key in ("research_exit_policy", "research_max_hold_minutes",
                "risk_per_trade_pct", "trading_style", "research_history_candles"):
        assert v2[key] == v1[key]
    assert adapters[module.COMPRESSION_FEATURE] == (
        v1["rule_spec"]["feature_adapters"][module.COMPRESSION_FEATURE]
    )
    assert adapters[module.EMA50_FEATURE] == (
        v1["rule_spec"]["feature_adapters"][module.EMA50_FEATURE]
    )


def test_prior_high_10_uses_the_ten_candles_before_the_breakout():
    last = START + timedelta(hours=40)
    # 10 prior highs peak at 103; the 20-bar level would be 110.
    history = _history([110] + [100] * 9 + list(range(94, 104)) + [109], last_open=last)
    snapshot = {"atr_14": "2", "source_candle_open_time": last.isoformat()}
    context = {"price": Decimal("106"), "snapshots": {60: snapshot},
               "feature_history": {60: history}}
    ten = _plan(reference="prior_high_10", max_distance_atr=3.5)(context)
    assert ten["approved"] is True
    assert ten["structure_reference_price_usd"] == Decimal("103")
    assert ten["stop_loss_price_usd"] == Decimal("102")
    assert ten["structure_stop_distance_atr"] == Decimal("2")
    # The 20-bar reference sits above this entry, so it cannot accept it.
    twenty = _plan(reference="prior_high_20", max_distance_atr=3.5)(context)
    assert twenty == {"approved": False, "reason": "invalid_long_structure_stop"}
    short = _history([100] * 10, last_open=last)
    assert _plan(reference="prior_high_10")(
        {"price": Decimal("106"), "snapshots": {60: snapshot},
         "feature_history": {60: short}}
    ) == {"approved": False, "reason": "missing_structure_atr_reference"}
