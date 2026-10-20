import importlib.util
import random
from pathlib import Path

from app.domain.models import TradeAction
from app.services.agent_strategy_research_gates import (
    build_agent_strategy_research_entry_gate,
)
from app.services.strategy_registry import evaluate_registered_strategy

PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "run_liquidity_sweep_candidates.py"
)
SPEC = importlib.util.spec_from_file_location(
    "run_liquidity_sweep_candidates", PATH
)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


V1 = "liquidity-sweep-candidates-v1"
V2 = "liquidity-sweep-candidates-v2"


def _rules(candidate) -> dict:
    return {
        rule["feature"]: (rule["operator"], rule["value"])
        for rule in candidate["genome"]["rule_spec"]["entry_rules"]
    }


def test_v1_is_frozen_to_the_validated_candidates():
    assert [str(c["id"]) for c in module.build_candidates(V1)] == [
        "6f7412a6-c333-5f69-baed-11b31ab94085",
        "87dae641-fba7-52f1-8cd0-ba06ced96a24",
    ]


def test_v2_relaxes_only_the_three_thresholds():
    for v1, v2 in zip(module.build_candidates(V1), module.build_candidates(V2)):
        assert v2["id"] != v1["id"]
        assert _rules(v2) == {
            **_rules(v1),
            "volume_ratio_20": ("gte", 0.8),
            "nearest_support_strength": ("gte", 50),
            "nearest_support_distance_pct": ("lte", 2),
        }
        assert {k: v for k, v in v2["genome"].items() if k != "rule_spec"} == {
            k: v for k, v in v1["genome"].items() if k != "rule_spec"
        }


def test_one_deterministic_candidate_per_gate_branch():
    first = module.build_candidates()
    second = module.build_candidates()

    assert [item["id"] for item in first] == [item["id"] for item in second]
    assert [item["label"] for item in first] == ["A", "B"]
    for candidate, interval in zip(first, (15, 60)):
        genome = candidate["genome"]
        assert genome["strategy_type"] == "research_rule_spec_v1"
        assert genome["trading_style"] == "swing"
        assert genome["research_history_candles"] == 240
        assert genome["research_evaluation_interval_minutes"] == 15
        assert genome["stop_loss_pct"] == 0.02
        assert genome["take_profit_rr"] == 1.5
        assert genome["rule_spec"]["required_features"] == []
        assert genome["rule_spec"]["exit_rules"] == []
        assert {
            rule["timeframe_minutes"]
            for rule in genome["rule_spec"]["entry_rules"]
        } == {interval}
        assert candidate["evidence"]["provenance"]["strategy_family"] == (
            "liquidity_sweep_reversal"
        )


def _snapshot(rng: random.Random) -> dict:
    return {
        "close_price": 100,
        "liquidity_sweep_reclaim": rng.random() < 0.6,
        "volume_ratio_20": rng.choice([0.8, 1, 1.4]),
        "macd_histogram": rng.choice([-0.5, 0, 0.5]),
        "nearest_support_strength": rng.choice([60, 70, 80]),
        "nearest_support_distance_pct": rng.choice([0.5, 1, 1.5]),
        "ema_200_warmup_complete": rng.random() < 0.8,
    }


def test_v1_candidates_together_equal_the_conservative_gate():
    gate = build_agent_strategy_research_entry_gate("conservative-day")
    candidates = module.build_candidates(V1)
    rng = random.Random(7)
    hits = {"A": 0, "B": 0}
    for _ in range(3000):
        snapshots = {15: _snapshot(rng), 60: _snapshot(rng)}
        buys = {
            candidate["label"]: evaluate_registered_strategy(
                genome=candidate["genome"], snapshots=snapshots
            ).action
            == TradeAction.BUY
            for candidate in candidates
        }
        for label, bought in buys.items():
            hits[label] += int(bought)
        assert any(buys.values()) is gate({"snapshots": snapshots})
    assert all(hits.values())
