"""trend-following-1h (owner's specification 2026-10-25): one frozen 1h long
candidate through the step 5b chain and the Research Hub profile."""

import importlib.util
import sys
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
_SPEC = importlib.util.spec_from_file_location("run_trend_1h_candidates", ROOT / "scripts/run_trend_1h_candidates.py")
runner = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(runner)


def _module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def genome():
    [candidate] = runner.build_candidates()
    return candidate["genome"]


def test_the_profile_resolves_to_the_frozen_candidate():
    from app.services.research_test_profiles import PROFILES, validation_batch_entries

    profile = PROFILES["trend-following-1h"]
    resolved = _module("run_research_orchestrator").resolve_runner(profile["strategy_family"], profile["spec_version"])
    assert resolved["script"] == "run_trend_1h_candidates.py"
    assert resolved["signal_interval_minutes"] == 60 == profile["timeframe_minutes"]
    [first, again] = runner.build_candidates(), runner.build_candidates()
    assert first[0]["id"] == again[0]["id"]  # deterministic, frozen
    assert validation_batch_entries("trend-following-1h", symbol="BTC/USD", existing_ids=set())
    assert runner.build_candidates("trend-1h-candidates-v9") == []


def test_the_genome_follows_the_owners_numbers_and_is_valid():
    from app.services.research_feature_builder import verify_feature_spec
    from app.services.strategy_lab_spec import check_genome
    from app.services.strategy_registry import normalize_research_entry_risk, normalize_research_exit_policy

    g = genome()
    rules = {(r["timeframe_minutes"], r["feature"]): r for r in g["rule_spec"]["entry_rules"]}
    assert g["rule_spec"]["entry_rules"][0]["timeframe_minutes"] == 60
    assert rules[(60, "adx_14")]["value"] == 18 and rules[(60, "adx_14")]["operator"] == "gt"
    assert rules[(60, "rsi_14")]["value"] == [45, 75]
    assert rules[(60, "volume_ratio_20")] == {"timeframe_minutes": 60, "feature": "volume_ratio_20",
                                               "operator": "gte", "value": 1.1}
    assert (240, "ema_200_warmup_complete") in rules and rules[(240, "ema_200_distance_pct")]["value"] == 0
    risk = normalize_research_entry_risk(g["research_entry_risk"])
    assert (risk["reference"], risk["buffer_atr_multiple"], risk["min_distance_atr"],
            risk["max_distance_atr"], risk["cap_distance_atr"], risk["take_profit_rr"]) == (
        "low_20", "0.3", "1.0", "2.2", "2.2", None)
    trail = normalize_research_exit_policy(g["research_exit_policy"])["atr_trail"]
    assert Decimal(str(trail["atr_multiple"])) == 3 and Decimal(str(trail["activation_r"])) == 1
    assert g["research_max_hold_minutes"] == 7 * 24 * 60 and g["risk_per_trade_pct"] == 0.009
    assert g["rule_spec"]["direction"] == "long" and "research_evaluation_interval_minutes" not in g
    for key, adapter in g["rule_spec"]["feature_adapters"].items():
        assert verify_feature_spec(adapter)["verification"]["auto_implementable"], key
    assert check_genome(g) == []


def test_paper_labels_it_as_needing_the_structure_stop():
    from app.services.strategy_lab_paper_capabilities import genome_blockers

    assert genome_blockers(genome()) == ["research_structure_stop_not_paper_supported"]


def _plan_for(support, atr="100", price="10000"):
    from app.services.backtest_analysis import build_research_entry_risk_plan
    from app.services.strategy_registry import normalize_research_entry_risk

    plan = build_research_entry_risk_plan(normalize_research_entry_risk(genome()["research_entry_risk"]))
    return plan({"price": Decimal(price),
                 "snapshots": {60: {"support_20": Decimal(support), "atr_14": Decimal(atr)}}})


def test_the_structure_stop_is_capped_at_2_2_atr_and_refused_under_1_atr():
    near = _plan_for("9880")  # 9880 - 30 = 9850 -> 1.5 ATR
    assert near["approved"] and near["stop_loss_price_usd"] == Decimal("9850")
    far = _plan_for("9500")   # 4.3 ATR away -> placed at 2.2 ATR
    assert far["approved"] and far["stop_loss_price_usd"] == Decimal("9780")
    close = _plan_for("9950")  # 9950 - 30 = 9920 -> 0.8 ATR
    assert not close["approved"] and close["reason"] == "structure_stop_outside_atr_bounds"


def _snapshots(**changes):
    hourly = {"close_price": 105, "ema_20": 102, "ema_50": 100, "adx_14": 25, "plus_di_14": 30,
              "minus_di_14": 15, "rsi_14": 60, "volume_ratio_20": 1.4}
    hourly.update(changes)
    return {60: hourly, 240: {"ema_200_warmup_complete": True, "ema_200_distance_pct": 4.0}}


@pytest.mark.parametrize("changes, action", [
    ({}, "buy"),
    ({"volume_ratio_20": 1.0}, "hold"),
    ({"rsi_14": 80}, "hold"),
    ({"plus_di_14": 10}, "hold"),
    ({"ema_20": 99}, "hold"),
])
def test_the_rules_buy_only_when_every_condition_holds(changes, action):
    from app.services.strategy_registry import evaluate_registered_strategy

    signal = evaluate_registered_strategy(genome=genome(), snapshots=_snapshots(**changes),
                                          current_price=Decimal("105"))
    assert signal.action.value == action
