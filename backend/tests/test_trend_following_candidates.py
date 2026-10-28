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
V3 = "trend-following-candidates-v3"


def test_v3_is_daily_trend_with_chandelier_and_rule_exit():
    (v3,) = module.build_candidates(V3)
    genome = v3["genome"]
    spec = genome["rule_spec"]

    assert str(v3["id"]) == "60e369dc-b5e4-50b9-8f5f-a6a64cffec32"
    assert [rule["feature"] for rule in spec["entry_rules"]] == [
        "ema_200_warmup_complete",
        "ema_200_distance_pct",
    ]
    assert spec["exit_rules"] == [
        {
            "timeframe_minutes": 1440,
            "feature": "ema_200_distance_pct",
            "operator": "lt",
            "value": 0,
        }
    ]
    assert spec["feature_adapters"] == {}
    assert required_timeframes_for_genome(genome) == (1440,)
    assert research_entry_risk_for_genome(genome)["atr_multiple"] == "3.0"
    # Chandelier semantics through the shared v2 engine path: ATR trail
    # from the entry, no activation, no scale-out, no breakeven.
    assert research_exit_policy_for_genome(genome) == {
        "policy_version": "research-exit-policy-v2",
        "atr_trail": {"atr_multiple": "3.0", "atr_timeframe": 1440},
    }
    assert genome["research_max_hold_minutes"] == 90 * 24 * 60
    assert genome["risk_per_trade_pct"] == 0.01
    assert genome["entry_cash_pct"] == 0.5
    assert genome["max_position_pct"] == 0.5
    assert v3["evidence"]["provenance"]["risk_overrides"] == {
        "risk_per_trade_pct": 0.01,
        "entry_cash_pct": 0.5,
        "max_position_pct": 0.5,
    }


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
    first = module.build_candidates(V1)
    second = module.build_candidates(V1)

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
    (candidate,) = module.build_candidates(V1)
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


V4 = "trend-following-candidates-v4"


def test_v4_is_v3_with_sma_200_only_and_v3_is_unchanged():
    (v3,) = module.build_candidates(V3)
    (v4,) = module.build_candidates(V4)
    assert str(v3["id"]) == "60e369dc-b5e4-50b9-8f5f-a6a64cffec32"
    assert v4["id"] != v3["id"]
    assert v4["lineage"] == v4["genome"]["lineage"] == "trend-following-1d-sma200"
    spec = v4["genome"]["rule_spec"]
    assert [rule["feature"] for rule in spec["entry_rules"]] == [
        "sma_200_warmup_complete",
        "sma_200_distance_pct",
    ]
    assert spec["exit_rules"] == [
        {"timeframe_minutes": 1440, "feature": "sma_200_distance_pct", "operator": "lt", "value": 0}
    ]
    # Everything else is v3's: swap the trend indicator back and the genomes match.
    swapped = {
        **v4["genome"],
        "lineage": v3["genome"]["lineage"],
        "rule_spec": {**spec, **{
            key: [
                {**rule, "feature": rule["feature"].replace("sma_200", "ema_200")}
                for rule in spec[key]
            ]
            for key in ("entry_rules", "exit_rules")
        }},
    }
    assert swapped == v3["genome"]
    assert v4["evidence"]["provenance"]["derived_from"]["spec_version"] == V3
    assert "SMA200" in v4["title"] and "EMA200" not in v4["title"]


def test_the_sma200_rerun_profile_is_the_same_frozen_v4_beside_the_first_test(tmp_path):
    """Owner's request 2026-10-28: the v4 test again after the prepared
    cache fix (#523). The first test's rejected entries stay as the record;
    the rerun is its own profile with the same family, spec and blocks."""
    from app.services.research_hub_queue import add_profile_tests
    from app.services.research_queue import Queue
    from app.services.research_test_profiles import get_profile

    first = get_profile("trend-following-sma200")
    rerun = get_profile("trend-following-sma200-r2")
    for key in ("strategy_family", "spec_version", "timeframe_minutes", "symbols", "development_only"):
        assert rerun[key] == first[key], key
    assert rerun["rerun_of"] == "trend-following-sma200"
    queue = Queue(tmp_path / "queue.json")
    add_profile_tests(queue, profile="trend-following-sma200", added_by="test")
    added = add_profile_tests(queue, profile="trend-following-sma200-r2", added_by="test")
    assert added["skipped"] == []
    rerun_entries = [e for e in queue.load()["entries"] if e["profile"] == "trend-following-sma200-r2"]
    assert len(rerun_entries) == 8 and {e["symbols"][0] for e in rerun_entries} == {"BTC/USD", "ETH/USD"}
    assert all(e["spec_version"] == "v4" for e in rerun_entries)
