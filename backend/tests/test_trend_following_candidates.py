import importlib.util
import itertools
from pathlib import Path

from app.domain.models import TradeAction
from app.services.research_feature_builder import verify_feature_spec
from app.services.strategy_registry import (
    evaluate_registered_strategy,
    required_timeframes_for_genome,
    research_entry_risk_for_genome,
    research_exit_policy_for_genome,
)

PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "run_trend_following_candidates.py"
)
SPEC = importlib.util.spec_from_file_location(
    "run_trend_following_candidates", PATH
)
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)


V1 = "trend-following-candidates-v1"
V2 = "trend-following-candidates-v2"


def test_v1_is_frozen_and_v2_only_adds_the_max_hold():
    (v1,) = module.build_candidates(V1)
    (v2,) = module.build_candidates(V2)

    assert str(v1["id"]) == "4d455cb1-4ea0-546b-90d9-6511789044b4"
    assert "research_max_hold_minutes" not in v1["genome"]
    assert v2["genome"]["research_max_hold_minutes"] == 43200
    assert v2["id"] != v1["id"]
    assert {
        k: v for k, v in v2["genome"].items() if k != "research_max_hold_minutes"
    } == v1["genome"]


def test_single_deterministic_candidate_with_atr_stop_and_trailing():
    first = module.build_candidates()
    second = module.build_candidates()

    assert [item["id"] for item in first] == [item["id"] for item in second]
    (candidate,) = first
    genome = candidate["genome"]
    assert candidate["label"] == "A"
    assert genome["strategy_type"] == "research_rule_spec_v1"
    assert genome["trading_style"] == "swing"
    assert genome["research_history_candles"] == 240
    assert "research_evaluation_interval_minutes" not in genome
    assert genome["rule_spec"]["required_features"] == []
    assert genome["rule_spec"]["exit_rules"] == []
    assert research_entry_risk_for_genome(genome) == {
        "policy_version": "atr-entry-risk-v1",
        "atr_timeframe_minutes": 1440,
        "atr_multiple": "2.0",
        "take_profit_rr": None,
    }
    assert research_exit_policy_for_genome(genome) == {
        "policy_version": "profit-protection-trailing-v1",
        "activation_pct": "0.02",
        "trail_pct": "0.06",
    }
    assert required_timeframes_for_genome(genome) == (240, 1440)
    assert candidate["evidence"]["provenance"]["strategy_family"] == (
        "trend_following"
    )


def test_structure_adapter_is_auto_implementable():
    verification = verify_feature_spec(module.structure_adapter())[
        "verification"
    ]

    assert verification["auto_implementable"] is True
    assert verification["errors"] == []


def test_entry_requires_daily_trend_and_bullish_4h_structure():
    (candidate,) = module.build_candidates()
    cases = itertools.product(
        [True, False],  # ema warm
        [1.5, 0, -1.5],  # ema_200_distance_pct
        [True, False],  # market_structure_shift_bullish
        [True, False],  # higher_low
    )
    hits = 0
    for warm, distance, shift, higher_low in cases:
        snapshots = {
            1440: {
                "close_price": 100,
                "ema_200_warmup_complete": warm,
                "ema_200_distance_pct": distance,
            },
            240: {
                "close_price": 100,
                "market_structure_shift_bullish": shift,
                "higher_low": higher_low,
            },
        }
        signal = evaluate_registered_strategy(
            genome=candidate["genome"], snapshots=snapshots
        )
        expected = warm and distance > 0 and (shift or higher_low)
        hits += int(expected)
        assert (signal.action == TradeAction.BUY) is expected
    assert hits == 3
