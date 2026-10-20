import importlib.util
import random
from pathlib import Path

import pytest

from app.domain.models import TradeAction
from app.services.agent_strategy_research_gates import (
    build_agent_strategy_research_entry_gate,
)
from app.services.research_feature_builder import verify_feature_spec
from app.services.strategy_registry import evaluate_registered_strategy

PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "run_mean_reversion_candidates.py"
)
SPEC = importlib.util.spec_from_file_location(
    "run_mean_reversion_candidates", PATH
)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


V1 = "mean-reversion-candidates-v1"
V2 = "mean-reversion-candidates-v2"
V3 = "mean-reversion-candidates-v3"
V4 = "mean-reversion-candidates-v4"
V5 = "mean-reversion-candidates-v5"
V6 = "mean-reversion-candidates-v6"


def test_v1_is_frozen_to_the_validated_candidate():
    (candidate,) = module.build_candidates(V1)

    assert str(candidate["id"]) == "28df8de0-19d7-5b75-a3ca-1817c7d1c207"
    assert candidate["genome"]["take_profit_rr"] == 1.5
    assert candidate["genome"]["rule_spec"]["exit_rules"] == []


def test_v2_adds_vwap_exit_and_lower_take_profit_only():
    (v1,) = module.build_candidates(V1)
    (v2,) = module.build_candidates(V2)
    spec_v1 = v1["genome"]["rule_spec"]
    spec_v2 = v2["genome"]["rule_spec"]

    assert v2["id"] != v1["id"]
    assert v2["genome"]["take_profit_rr"] == 1.2
    assert spec_v2["entry_rules"] == spec_v1["entry_rules"]
    assert spec_v2["exit_rules"] == module.vwap_exit_rules()
    assert {
        key: value
        for key, value in v2["genome"].items()
        if key not in {"take_profit_rr", "rule_spec"}
    } == {
        key: value
        for key, value in v1["genome"].items()
        if key not in {"take_profit_rr", "rule_spec"}
    }
    assert spec_v2["feature_adapters"] == {
        **spec_v1["feature_adapters"],
        module.VWAP_EXIT_FEATURE: module.vwap_exit_adapter(),
    }


def test_single_deterministic_candidate_with_seed_risk():
    first = module.build_candidates(V5)
    second = module.build_candidates(V5)

    assert [item["id"] for item in first] == [item["id"] for item in second]
    (candidate,) = first
    genome = candidate["genome"]
    assert candidate["label"] == "A"
    assert genome["strategy_type"] == "research_rule_spec_v1"
    assert genome["trading_style"] == "swing"
    assert genome["research_history_candles"] == 240
    assert genome["research_evaluation_interval_minutes"] == 15
    assert genome["stop_loss_pct"] == 0.02
    assert genome["take_profit_rr"] == 10.0
    assert genome["rule_spec"]["required_features"] == []
    assert candidate["evidence"]["origin"] == "system_hypothesis"
    assert candidate["evidence"]["provenance"]["strategy_family"] == (
        "mean_reversion"
    )


@pytest.mark.parametrize(
    "adapter", [module.vwap_adapter(), module.vwap_exit_adapter()]
)
def test_vwap_adapters_are_auto_implementable(adapter):
    verification = verify_feature_spec(adapter)["verification"]

    assert verification["auto_implementable"] is True
    assert verification["errors"] == []


def _snapshot(rng: random.Random) -> dict:
    return {
        "close_price": rng.choice([98, 100, 102]),
        "vwap_20": 100,
        "rsi_divergence": rng.choice(["bullish", "bearish", "none"]),
        "nearest_support_strength": rng.choice([60, 70, 80]),
        "nearest_support_distance_pct": rng.choice([0.5, 1, 1.5]),
        "ema_200_warmup_complete": rng.random() < 0.8,
    }


@pytest.mark.parametrize("spec_version", [V1, V2])
def test_candidate_entry_equals_the_balanced_gate(spec_version):
    gate = build_agent_strategy_research_entry_gate("balanced-day")
    (candidate,) = module.build_candidates(spec_version)
    rng = random.Random(7)
    hits = 0
    for _ in range(3000):
        snapshots = {15: _snapshot(rng)}
        signal = evaluate_registered_strategy(
            genome=candidate["genome"], snapshots=snapshots
        )
        expected = gate({"snapshots": snapshots})
        hits += int(expected)
        assert (signal.action == TradeAction.BUY) is expected
    assert hits > 0


def test_v2_signals_exit_only_when_close_is_above_vwap():
    (candidate,) = module.build_candidates(V2)
    rng = random.Random(11)
    for _ in range(1000):
        snapshot = _snapshot(rng)
        signal = evaluate_registered_strategy(
            genome=candidate["genome"], snapshots={15: snapshot}
        )
        above = snapshot["close_price"] > snapshot["vwap_20"]
        assert (signal.action == TradeAction.SELL) is above


def test_v3_is_v1_with_rr_1_only():
    (v1,) = module.build_candidates(V1)
    (v2,) = module.build_candidates(V2)
    (v3,) = module.build_candidates(V3)
    assert v3["id"] not in {v1["id"], v2["id"]}
    assert v3["genome"]["take_profit_rr"] == 1.0
    assert v3["genome"]["stop_loss_pct"] == 0.02
    assert v3["genome"]["trading_style"] == "swing"
    spec_v1 = v1["genome"]["rule_spec"]
    spec_v3 = v3["genome"]["rule_spec"]
    assert spec_v3["entry_rules"] == spec_v1["entry_rules"]
    assert spec_v3["exit_rules"] == []
    assert spec_v3["feature_adapters"] == spec_v1["feature_adapters"]
    assert {
        key: value for key, value in v3["genome"].items()
        if key not in {"take_profit_rr", "rule_spec"}
    } == {
        key: value for key, value in v1["genome"].items()
        if key not in {"take_profit_rr", "rule_spec"}
    }


def test_frozen_ids_of_v1_to_v3():
    ids = {v: str(module.build_candidates(v)[0]["id"]) for v in (V1, V2, V3)}
    assert ids == {
        V1: "28df8de0-19d7-5b75-a3ca-1817c7d1c207",
        V2: "bc5a1f10-97f9-575e-a82d-d0c3e0a15644",
        V3: "744aa050-335b-5a8f-b60a-9fffad1b9ffc",
    }
    for version in (V1, V2, V3):
        assert "research_exit_policy" not in module.build_candidates(version)[0]["genome"]


def test_v4_is_v1_entries_and_stop_with_exit_policy_v2():
    from app.services.strategy_registry import (
        required_timeframes_for_genome,
        research_exit_policy_for_genome,
    )

    (v1,) = module.build_candidates(V1)
    (v4,) = module.build_candidates(V4)
    genome = v4["genome"]
    assert genome["stop_loss_pct"] == 0.02
    assert genome["take_profit_rr"] == 10.0
    assert genome["rule_spec"]["entry_rules"] == v1["genome"]["rule_spec"]["entry_rules"]
    assert genome["rule_spec"]["exit_rules"] == []
    assert research_exit_policy_for_genome(genome) == {
        "policy_version": "research-exit-policy-v2",
        "partial_exit": {"trigger_r": "1.0", "fraction": "0.5"},
        "breakeven": {"trigger_r": "1.5", "offset_r": "0.1"},
        "atr_trail": {"atr_multiple": "2.0", "atr_timeframe": 60},
    }
    assert 60 in required_timeframes_for_genome(genome)
    assert {
        key: value for key, value in genome.items()
        if key not in {"take_profit_rr", "rule_spec", "research_exit_policy"}
    } == {
        key: value for key, value in v1["genome"].items()
        if key not in {"take_profit_rr", "rule_spec"}
    }


def test_v4_id_is_frozen_and_v5_only_adds_trail_activation():
    (v4,) = module.build_candidates(V4)
    (v5,) = module.build_candidates(V5)
    assert str(v4["id"]) == "1a865b81-2238-57b6-8fe9-8def79d5ae95"
    assert v5["id"] != v4["id"]
    p4 = v4["genome"]["research_exit_policy"]
    p5 = v5["genome"]["research_exit_policy"]
    assert p5["atr_trail"] == {**p4["atr_trail"], "activation_r": 1.0}
    assert {k: v for k, v in p5.items() if k != "atr_trail"} == {k: v for k, v in p4.items() if k != "atr_trail"}
    assert {k: v for k, v in v5["genome"].items() if k != "research_exit_policy"} == {
        k: v for k, v in v4["genome"].items() if k != "research_exit_policy"
    }


def test_v5_id_is_frozen():
    assert str(module.build_candidates(V5)[0]["id"]) == "79dd0add-a094-5954-b697-acb2305e1075"


def test_v6_is_v1_on_1h_with_wider_stop_and_longer_hold():
    from app.services.strategy_registry import required_timeframes_for_genome

    (v1,) = module.build_candidates(V1)
    (v6,) = module.build_candidates(V6)
    assert module.SPEC_VERSION == V6
    genome = v6["genome"]
    assert v6["lineage"] == "mean-reversion-60m"
    assert genome["stop_loss_pct"] == 0.03
    assert genome["take_profit_rr"] == 1.5
    assert genome["trading_style"] == "swing"
    assert genome["research_max_hold_minutes"] == 10080
    assert genome["research_evaluation_interval_minutes"] == 15
    assert genome["research_history_candles"] == 240
    assert "research_exit_policy" not in genome
    assert genome["rule_spec"]["exit_rules"] == []
    rules = genome["rule_spec"]["entry_rules"]
    assert {rule["timeframe_minutes"] for rule in rules} == {60}
    # same features, operators and values as v1, only the timeframe moved
    strip = lambda rows: [{k: v for k, v in r.items() if k != "timeframe_minutes"} for r in rows]
    assert strip(rules) == strip(v1["genome"]["rule_spec"]["entry_rules"])
    assert genome["rule_spec"]["feature_adapters"] == v1["genome"]["rule_spec"]["feature_adapters"]
    assert 60 in required_timeframes_for_genome(genome)
