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


def test_isolated_4h_variants_change_exactly_one_element_from_v2():
    from copy import deepcopy
    from app.services.strategy_registry import normalize_research_exit_policy
    from app.services.research_feature_engine import verify_history_feature_spec

    baseline = multi.build_candidates(multi.FOUR_HOUR_SPEC_VERSION)[0]
    variants = multi.build_candidates(multi.ISOLATED_SPEC_VERSION)
    assert {candidate["label"] for candidate in variants} == set(multi.ISOLATED_VARIANTS)
    assert variants == multi.build_candidates(multi.ISOLATED_SPEC_VERSION)
    assert len({str(candidate["id"]) for candidate in variants + [baseline]}) == 8

    for candidate in variants:
        label = candidate["label"]
        assert candidate["genome"]["research_only"] is True
        assert candidate["evidence"]["provenance"]["execution_authority"] is False
        assert candidate["fingerprint"] != baseline["fingerprint"]
        actual = deepcopy(candidate["genome"])
        expected = deepcopy(baseline["genome"])
        expected["lineage"] = actual["lineage"]

        if label == "ADX":
            key = "mft_adx_14_rising_240"
            expected["rule_spec"]["entry_rules"] += [
                multi._rule(240, "adx_14", "gt", 25),
                multi._rule(240, key, "eq", True),
            ]
            expected["rule_spec"]["feature_adapters"][key] = actual["rule_spec"]["feature_adapters"][key]
            assert verify_history_feature_spec(
                actual["rule_spec"]["feature_adapters"][key]
            )["auto_implementable"]
        elif label == "PART":
            expected["research_exit_policy"]["partial_exit"] = {"trigger_r": 1.5, "fraction": 0.5}
            assert normalize_research_exit_policy(actual["research_exit_policy"])["partial_exit"] == {
                "trigger_r": "1.5", "fraction": "0.5",
            }
        elif label == "TRAIL":
            expected["research_exit_policy"]["atr_trail"]["atr_multiple"] = 1.9
        elif label == "TIME":
            expected["research_max_hold_minutes"] = 24 * 240
        elif label == "ROOM":
            expected["rule_spec"]["entry_rules"][-1]["value"] = 3.0
        elif label == "STOP":
            expected["research_entry_risk"]["atr_multiple"] = 2.2
        elif label == "HEALTH":
            key = "mft_two_closes_below_ema20_240"
            expected["rule_spec"]["exit_rules"].append(multi._rule(240, key, "eq", True))
            expected["rule_spec"]["feature_adapters"][key] = actual["rule_spec"]["feature_adapters"][key]
            assert verify_history_feature_spec(
                actual["rule_spec"]["feature_adapters"][key]
            )["auto_implementable"]
        else:
            pytest.fail(f"unrecognized variant {label}")
        assert actual == expected, f"{label} changed an unintended genome field"


def test_4h_trend_health_needs_two_closed_bars_below_ema20():
    from app.services.research_feature_engine import evaluate_history_feature

    candidates = {c["label"]: c for c in multi.build_candidates(multi.ISOLATED_SPEC_VERSION)}
    spec = candidates["HEALTH"]["genome"]["rule_spec"]["feature_adapters"][
        "mft_two_closes_below_ema20_240"
    ]
    candles = [{"close": "100"} for _ in range(118)]
    assert evaluate_history_feature(spec, candles=candles + [
        {"close": "70"}, {"close": "60"},
    ]) is True
    assert evaluate_history_feature(spec, candles=candles + [
        {"close": "70"}, {"close": "105"},
    ]) is False
    assert evaluate_history_feature(spec, candles=candles[:30]) is None


def test_isolated_4h_hub_profiles_never_queue_the_previously_seen_holdout(tmp_path):
    from app.services.research_queue import Queue
    from app.services.research_hub_queue import add_profile_test
    from app.services.research_test_profiles import (
        ResearchProfileError, validate_profile_entry,
    )
    import json

    orchestrator_spec = importlib.util.spec_from_file_location(
        "run_research_orchestrator_isolated_4h",
        SCRIPTS / "run_research_orchestrator.py",
    )
    orchestrator = importlib.util.module_from_spec(orchestrator_spec)
    orchestrator_spec.loader.exec_module(orchestrator)

    for label, (_, kind) in multi.ISOLATED_VARIANTS.items():
        key = f"multi-factor-trend-a-4h-{kind}"
        profile = PROFILES[key]
        assert profile["development_only"] is True
        # Opened for ETH/USD on 2026-10-24 (operator decision).
        assert profile["symbols"] == ("BTC/USD", "ETH/USD")
        runner = orchestrator.resolve_runner(profile["strategy_family"], "v3")
        assert runner["label"] == label
        assert runner["signal_interval_minutes"] == 240

        queue = Queue(tmp_path / f"{kind}.json")
        add_profile_test(queue, profile=key, symbol="BTC/USD")
        entries = queue.load()["entries"]
        assert [entry["block"] for entry in entries] == [1, 2, 3, 4]
        assert all(entry["holdout_skipped"] == "chain_already_saw_holdout" for entry in entries)
        holdout = {
            **entries[0],
            "id": "forbidden-b5",
            "block": 5,
            "step": 4,
            "test_period": {"start": "2025-01-01", "end": "2026-06-30"},
        }
        with pytest.raises(ResearchProfileError, match="forbids reused holdout"):
            validate_profile_entry(holdout)


def test_preexisting_completed_4h_a_holdout_is_readable_but_not_runnable(tmp_path):
    """The actual 2026-10-22 BTC baseline b5 must not poison the whole queue."""
    from app.services.research_queue import Queue, QueueError
    from app.services.research_hub_queue import add_profile_test
    from app.services.research_test_profiles import validation_batch_entries

    key = "multi-factor-trend-a-4h"
    dev = validation_batch_entries(key, symbol="BTC/USD", existing_ids=set())
    assert [entry["block"] for entry in dev] == [1, 2, 3, 4]
    batch = "multi-factor-trend-a-4h-btc-usd-g0"
    archived = {
        **dev[-1],
        "id": batch + "-b5",
        "batch_id": batch,
        "lineage_root": batch,
        "block": 5,
        "step": 4,
        "test_period": {"start": "2025-01-01", "end": "2026-06-30"},
        "status": "completed",
        "added_at": "2026-10-22T22:29:20+00:00",
        "finished_at": "2026-10-22T23:02:28+00:00",
    }

    queue = Queue(tmp_path / "existing.json")
    queue.update(lambda payload: payload["entries"].extend([*dev, archived]))
    assert queue.load()["entries"][-1] == archived

    # The archive may coexist with a brand-new variant in the same queue.
    add_profile_test(queue, profile="multi-factor-trend-a-4h-adx", symbol="BTC/USD")
    entries = queue.load()["entries"]
    new_blocks = [e["block"] for e in entries if e["profile"].endswith("-adx")]
    assert new_blocks == [1, 2, 3, 4]
    assert entries[4] == archived

    # A completed old result must never become a runnable/retryable holdout,
    # and a different timestamp or identity must not forge archival status.
    changes = (
        {"status": "pending"},
        {"status": "running"},
        {"status": "failed"},
        {"status": "rejected"},
        {"added_at": "2026-10-23T14:30:00+00:00"},
        {"finished_at": "2026-10-23T14:45:00+00:00"},
        {"finished_at": None},
        {"id": batch + "-2-b5"},
        {"generation": 1},
        {"profile": "multi-factor-trend-a-4h-adx",
         "strategy_family": "multi-factor-trend-a-4h-adx",
         "spec_version": "v3"},
    )
    for change in changes:
        other = {**archived, **change}
        with pytest.raises(QueueError, match="forbids reused holdout"):
            queue.update(lambda payload: payload["entries"].append(other))
    assert queue.load()["entries"] == entries


def test_choppiness_index_is_point_in_time_and_bounded():
    candles = make_candles(count=240)
    assert "choppiness_14" in SUPPORTED_FEATURES
    history = quant_research_feature_series(candles, "choppiness_14")
    assert all(value is None for value in history[:14])
    assert all(0 <= value <= 100 for value in history[14:])
    assert history[:130] == quant_research_feature_series(candles[:130], "choppiness_14")
    snapshot = compute_quant_snapshot(
        candles=candles, order_book_imbalance=0,
        exchange="kraken", symbol="BTC/USD", interval_minutes=240,
        include_market_structure=True,
    )
    assert snapshot["choppiness_14"] == pytest.approx(history[-1])


def test_choppiness_index_matches_definition():
    import math

    # Steady 1-unit trend: true range 2 per bar (gap 1 + range 1).
    candles = [
        {"open": i, "high": i + 1, "low": i, "close": i + 1}
        for i in range(0, 30, 2)
    ]
    value = quant_research_feature_series(candles, "choppiness_14")[-1]
    # 14 true ranges of 2 over a 14-bar span from low 2 to high 29.
    assert value == pytest.approx(100 * math.log10(28 / 27) / math.log10(14))
    flat = [{"open": 1, "high": 1, "low": 1, "close": 1} for _ in range(20)]
    assert quant_research_feature_series(flat, "choppiness_14")[-1] is None


def test_structure_stop_cap_tightens_far_stops_and_rejects_close_ones():
    from decimal import Decimal
    from app.services.backtest_analysis import build_research_entry_risk_plan
    from app.services.strategy_registry import normalize_research_entry_risk

    spec = {
        "policy_version": "structure-20-atr-research-v1",
        "atr_timeframe_minutes": 240,
        "reference": "low_20",
        "buffer_atr_multiple": 0.35,
        "min_distance_atr": 1.10,
        "max_distance_atr": 2.30,
        "cap_distance_atr": 2.30,
        "take_profit_rr": None,
    }
    assert normalize_research_entry_risk(spec)["cap_distance_atr"] == "2.3"
    without = {k: v for k, v in spec.items() if k != "cap_distance_atr"}
    assert "cap_distance_atr" not in normalize_research_entry_risk(without)
    with pytest.raises(ValueError, match="cap"):
        normalize_research_entry_risk({**spec, "cap_distance_atr": 1.0})
    plan = build_research_entry_risk_plan(spec)

    def context(support):
        return {"price": "100", "snapshots": {240: {"atr_14": 2, "support_20": support}}}

    # Swing low 90 - 0.7 = 89.3 is 5.35 ATR away: capped to 100 - 4.6.
    far = plan(context(90))
    assert far["approved"] is True and far["structure_stop_capped"] is True
    assert far["stop_loss_price_usd"] == Decimal("95.4")
    # Swing low 97 - 0.7 = 96.3 is 1.85 ATR away: the structure stop holds.
    near = plan(context(97))
    assert near["approved"] is True and near["structure_stop_capped"] is False
    assert near["stop_loss_price_usd"] == Decimal("96.3")
    # 98.5 - 0.7 = 97.8 is 1.1 ATR away: still allowed; closer rejects.
    assert plan(context(98.5))["approved"] is True
    assert plan(context(99))["reason"] == "structure_stop_outside_atr_bounds"
    assert plan(context(None))["reason"] == "missing_structure_atr_reference"
    # Without the cap the far stop still rejects exactly as before.
    assert build_research_entry_risk_plan(without)(context(90))["reason"] == (
        "structure_stop_outside_atr_bounds"
    )


def test_v1_1_4h_candidate_is_frozen_research_only_and_fully_specified():
    from app.services.research_feature_engine import verify_history_feature_spec
    from app.services.strategy_registry import (
        normalize_research_entry_risk,
        normalize_research_exit_policy,
    )

    baseline = multi.build_candidates(multi.FOUR_HOUR_SPEC_VERSION)[0]
    candidate = multi.build_candidates(multi.V1_1_SPEC_VERSION)[0]
    assert candidate == multi.build_candidates(multi.V1_1_SPEC_VERSION)[0]
    assert baseline == multi.build_candidates(multi.FOUR_HOUR_SPEC_VERSION)[0]
    genome = candidate["genome"]
    provenance = candidate["evidence"]["provenance"]
    assert candidate["label"] == "V11"
    assert candidate["lineage"] == genome["lineage"] == "multi-factor-trend-v1-1-4h"
    assert candidate["id"] != baseline["id"]
    assert provenance["strategy"] == "multi_factor_trend_v1.1_4h"
    assert provenance["execution_authority"] is False
    assert genome["research_only"] is True
    assert genome["rule_spec"]["direction"] == "long"
    for key in ("risk_per_trade_pct", "entry_cash_pct", "max_position_pct"):
        assert genome[key] == baseline["genome"][key]

    rules = genome["rule_spec"]["entry_rules"]
    assert all(rule["timeframe_minutes"] == 240 for rule in rules)
    assert [(r["feature"], r["operator"], r["value"]) for r in rules] == [
        ("rsi_14", "gt", 40),
        ("rsi_14", "lt", 70),
        ("mft_ema_bullish_240", "eq", True),
        ("adx_14", "gt", 18),
        ("mft_plus_di_dominant_240", "eq", True),
        ("mft_adx_14_rising_2_240", "eq", True),
        ("volume_ratio_20", "gte", 1.25),
        ("nearest_resistance_distance_atr", "gte", 2.2),
        ("choppiness_14", "lt", 61.8),
        ("mft_close_not_below_ema50_3_240", "eq", True),
    ]
    adapters = genome["rule_spec"]["feature_adapters"]
    for key in (
        "mft_adx_14_rising_2_240",
        "mft_close_not_below_ema50_3_240",
        "mft_two_closes_below_ema20_240",
    ):
        assert verify_history_feature_spec(adapters[key])["auto_implementable"]
    assert genome["rule_spec"]["exit_rules"] == [
        multi._rule(240, "mft_two_closes_below_ema20_240", "eq", True)
    ]
    assert normalize_research_entry_risk(genome["research_entry_risk"]) == {
        "policy_version": "structure-20-atr-research-v1",
        "atr_timeframe_minutes": 240,
        "reference": "low_20",
        "buffer_atr_multiple": "0.35",
        "min_distance_atr": "1.1",
        "max_distance_atr": "2.3",
        "cap_distance_atr": "2.3",
        "take_profit_rr": None,
    }
    assert normalize_research_exit_policy(genome["research_exit_policy"]) == {
        "policy_version": "research-exit-policy-v2",
        "partial_exit": {"trigger_r": "1.4", "fraction": "0.45"},
        "breakeven": {"trigger_r": "1.4", "offset_r": "0.2"},
        "atr_trail": {"atr_multiple": "2.0", "atr_timeframe": 240, "activation_r": "1.4"},
    }
    assert genome["research_max_hold_minutes"] == 30 * 240


def test_v1_1_4h_history_gates_use_closed_bars_only():
    from app.services.research_feature_engine import evaluate_history_feature

    adapters = multi.build_candidates(multi.V1_1_SPEC_VERSION)[0]["genome"][
        "rule_spec"
    ]["feature_adapters"]
    ema50 = adapters["mft_close_not_below_ema50_3_240"]
    flat = [{"close": "100"} for _ in range(117)]
    assert evaluate_history_feature(ema50, candles=flat + [
        {"close": "101"}, {"close": "102"}, {"close": "103"},
    ]) is True
    assert evaluate_history_feature(ema50, candles=flat + [
        {"close": "90"}, {"close": "102"}, {"close": "103"},
    ]) is False
    assert evaluate_history_feature(ema50, candles=flat[:20]) is None


def test_v1_1_4h_hub_profile_queues_development_blocks_on_btc_and_eth(tmp_path):
    from app.services.research_queue import Queue
    from app.services.research_hub_queue import add_profile_test

    orchestrator_spec = importlib.util.spec_from_file_location(
        "run_research_orchestrator_v1_1", SCRIPTS / "run_research_orchestrator.py"
    )
    orchestrator = importlib.util.module_from_spec(orchestrator_spec)
    orchestrator_spec.loader.exec_module(orchestrator)

    key = "multi-factor-trend-v1-1-4h"
    profile = PROFILES[key]
    assert profile["development_only"] is True
    assert profile["symbols"] == ("BTC/USD", "ETH/USD")
    assert profile["intelligence_poll_seconds"] == 14400
    runner = orchestrator.resolve_runner(profile["strategy_family"], "v4")
    assert runner["label"] == "V11"
    assert runner["signal_interval_minutes"] == 240
    listed = {p["key"]: p for p in describe_profiles()}
    assert listed[key]["timeframe"] == "4h"
    for symbol in profile["symbols"]:
        queue = Queue(tmp_path / f"{symbol.replace('/', '-')}.json")
        add_profile_test(queue, profile=key, symbol=symbol)
        entries = queue.load()["entries"]
        assert [entry["block"] for entry in entries] == [1, 2, 3, 4]
        assert {entry["status"] for entry in entries} == {"pending"}


V1_2_FINGERPRINT = (
    "d5b617f14c0eb58e1c23608eaaa04b68487a21f478dbeb125d5a3184b23f26d9"
)
V1_2_ID = "31136346-5ce5-52f0-bbba-913fedf914e0"


def test_v1_2_4h_candidate_is_frozen_research_only_and_fully_specified():
    from app.services.strategy_registry import (
        normalize_research_entry_risk,
        normalize_research_exit_policy,
        research_max_hold_minutes_for_genome,
    )

    assert multi.SPEC_VERSIONS[multi.V1_2_SPEC_VERSION] == {"frozen": True}
    # Earlier frozen specs are untouched.
    assert multi.build_candidates(multi.V1_1_SPEC_VERSION)[0]["fingerprint"] == (
        "7ddae4f8321a33ae2a9e1155c9d2443dfb18570b8cd3553e22353ba834f3e27b"
    )
    assert multi.build_candidates(multi.FOUR_HOUR_SPEC_VERSION)[0]["fingerprint"] == (
        "415a209b4accb6d26d387107c6e5a34c19d7a16130915af69664c226ff29e930"
    )
    baseline = multi.build_candidates(multi.FOUR_HOUR_SPEC_VERSION)[0]
    parent = multi.build_candidates(multi.V1_1_SPEC_VERSION)[0]
    candidate = multi.build_candidates(multi.V1_2_SPEC_VERSION)[0]
    assert candidate == multi.build_candidates(multi.V1_2_SPEC_VERSION)[0]
    genome = candidate["genome"]
    provenance = candidate["evidence"]["provenance"]
    assert candidate["label"] == "V12"
    assert candidate["lineage"] == genome["lineage"] == "multi-factor-trend-v1-2-4h"
    assert candidate["fingerprint"] == V1_2_FINGERPRINT
    assert str(candidate["id"]) == V1_2_ID
    assert candidate["fingerprint"] != parent["fingerprint"]
    assert candidate["id"] != baseline["id"]
    assert candidate["evidence"]["manual_design_fingerprint"] == V1_2_FINGERPRINT
    assert candidate["evidence"]["design_version"] == multi.V1_2_SPEC_VERSION
    assert provenance["strategy"] == "multi_factor_trend_v1.2_4h"
    assert provenance["spec_version"] == multi.V1_2_SPEC_VERSION
    assert provenance["derived_from"] == {
        "lineage": "multi-factor-trend-v1-1-4h",
        "spec_version": multi.V1_1_SPEC_VERSION,
    }
    assert "compared_against" not in provenance
    assert provenance["execution_authority"] is False
    assert genome["research_only"] is True
    assert genome["rule_spec"]["direction"] == "long"
    assert genome["rule_spec"]["exit_logic"] == "any"
    for key in ("risk_per_trade_pct", "entry_cash_pct", "max_position_pct"):
        assert genome[key] == baseline["genome"][key] == {
            "risk_per_trade_pct": 0.01,
            "entry_cash_pct": 0.5,
            "max_position_pct": 0.5,
        }[key]

    rules = genome["rule_spec"]["entry_rules"]
    assert all(rule["timeframe_minutes"] == 240 for rule in rules)
    assert [(r["feature"], r["operator"], r["value"]) for r in rules] == [
        ("rsi_14", "gt", 40),
        ("rsi_14", "lt", 70),
        ("mft_ema_bullish_240", "eq", True),
        ("adx_14", "gt", 18),
        ("mft_plus_di_dominant_240", "eq", True),
        ("volume_ratio_20", "gte", 1.0),
        ("nearest_resistance_distance_atr", "gte", 1.5),
    ]
    for feature in ("rsi_14", "adx_14", "volume_ratio_20", "nearest_resistance_distance_atr"):
        assert feature in SUPPORTED_FEATURES
    adapters = genome["rule_spec"]["feature_adapters"]
    assert verify_feature_spec(adapters["mft_ema_bullish_240"])["verification"]["auto_implementable"]
    assert verify_feature_spec(adapters["mft_plus_di_dominant_240"])["verification"]["auto_implementable"]
    assert adapters["mft_ema_bullish_240"]["expression"] == {
        "op": "and",
        "args": [
            {"op": "gt", "args": [{"field": "ema_20"}, {"field": "ema_50"}]},
            {"op": "gt", "args": [{"field": "close_price"}, {"field": "ema_20"}]},
        ],
    }
    assert adapters["mft_plus_di_dominant_240"]["expression"] == {
        "op": "gt",
        "args": [{"field": "plus_di_14"}, {"field": "minus_di_14"}],
    }
    # v1.1-only gates are not part of this spec. The unused 60m DI adapter
    # is inherited from the 4h A copy, as in v1.1, and no rule references it.
    for absent in (
        "mft_adx_14_rising_2_240",
        "mft_close_not_below_ema50_3_240",
        "mft_two_closes_below_ema20_240",
        "choppiness_14",
    ):
        assert absent not in adapters
        assert all(rule["feature"] != absent for rule in rules)
    assert "mft_plus_di_dominant_60" in adapters
    assert genome["rule_spec"]["exit_rules"] == []
    assert normalize_research_entry_risk(genome["research_entry_risk"]) == {
        "policy_version": "structure-20-atr-research-v1",
        "atr_timeframe_minutes": 240,
        "reference": "low_20",
        "buffer_atr_multiple": "0.35",
        "min_distance_atr": "1.1",
        "max_distance_atr": "2.3",
        "cap_distance_atr": "2.3",
        "take_profit_rr": None,
    }
    assert normalize_research_exit_policy(genome["research_exit_policy"]) == {
        "policy_version": "research-exit-policy-v2",
        "partial_exit": {"trigger_r": "1.4", "fraction": "0.45"},
        "breakeven": {"trigger_r": "1.4", "offset_r": "0.2"},
        "atr_trail": {"atr_multiple": "2.0", "atr_timeframe": 240, "activation_r": "1.4"},
    }
    assert genome["research_max_hold_minutes"] == 7200
    assert research_max_hold_minutes_for_genome(genome, default=0) == 7200


def test_v1_2_4h_hub_profile_queues_development_blocks_and_refuses_holdout(tmp_path):
    from app.services.research_queue import Queue
    from app.services.research_hub_queue import add_profile_test
    from app.services.research_test_profiles import ResearchProfileError, validate_profile_entry

    orchestrator_spec = importlib.util.spec_from_file_location(
        "run_research_orchestrator_v1_2", SCRIPTS / "run_research_orchestrator.py"
    )
    orchestrator = importlib.util.module_from_spec(orchestrator_spec)
    orchestrator_spec.loader.exec_module(orchestrator)

    key = "multi-factor-trend-v1-2-4h"
    profile = PROFILES[key]
    assert profile["development_only"] is True
    assert profile["symbols"] == ("BTC/USD", "ETH/USD")
    assert profile["spec_version"] == "v5"
    assert profile["timeframe_minutes"] == 240
    assert profile["intelligence_poll_seconds"] == 14400
    runner = orchestrator.resolve_runner(profile["strategy_family"], "v5")
    assert runner["label"] == "V12"
    assert runner["script"] == "run_multi_factor_trend_candidates.py"
    assert runner["signal_interval_minutes"] == 240
    assert runner["fingerprint"] == V1_2_FINGERPRINT
    assert runner["candidate_id"] == V1_2_ID
    listed = {p["key"]: p for p in describe_profiles()}
    assert listed[key]["timeframe"] == "4h"
    assert listed[key]["label"] == profile["label"]
    periods = [
        (1, {"start": "2020-01-01", "end": "2021-03-31"}),
        (2, {"start": "2021-04-01", "end": "2022-06-30"}),
        (3, {"start": "2022-07-01", "end": "2023-09-30"}),
        (4, {"start": "2023-10-01", "end": "2024-12-31"}),
    ]
    for symbol in profile["symbols"]:
        queue = Queue(tmp_path / f"{symbol.replace('/', '-')}.json")
        add_profile_test(queue, profile=key, symbol=symbol)
        entries = queue.load()["entries"]
        assert [(entry["block"], entry["test_period"]) for entry in entries] == periods
        assert {entry["status"] for entry in entries} == {"pending"}
        assert {entry["holdout_skipped"] for entry in entries} == {"chain_already_saw_holdout"}
        assert all(entry["walk_forward"]["anchor"] == "test_start" for entry in entries)
        assert all(entry["block"] != 5 for entry in entries)
        holdout = {
            **entries[0],
            "id": "forbidden-b5",
            "block": 5,
            "step": 4,
            "test_period": {"start": "2025-01-01", "end": "2026-06-30"},
        }
        with pytest.raises(ResearchProfileError, match="forbids reused holdout"):
            validate_profile_entry(holdout)
