import importlib.util
import random
from pathlib import Path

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


def test_single_deterministic_candidate_with_seed_risk():
    first = module.build_candidates()
    second = module.build_candidates()

    assert [item["id"] for item in first] == [item["id"] for item in second]
    (candidate,) = first
    genome = candidate["genome"]
    assert candidate["label"] == "A"
    assert genome["strategy_type"] == "research_rule_spec_v1"
    assert genome["trading_style"] == "swing"
    assert genome["research_history_candles"] == 240
    assert genome["research_evaluation_interval_minutes"] == 15
    assert genome["stop_loss_pct"] == 0.02
    assert genome["take_profit_rr"] == 1.5
    assert genome["rule_spec"]["required_features"] == []
    assert candidate["evidence"]["origin"] == "system_hypothesis"
    assert candidate["evidence"]["provenance"]["strategy_family"] == (
        "mean_reversion"
    )


def test_vwap_adapter_is_auto_implementable():
    verification = verify_feature_spec(module.vwap_adapter())[
        "verification"
    ]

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


def test_candidate_equals_the_balanced_gate():
    gate = build_agent_strategy_research_entry_gate("balanced-day")
    (candidate,) = module.build_candidates()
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
