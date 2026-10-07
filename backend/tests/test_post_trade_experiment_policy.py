from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from app.config import Settings
from app.services.post_trade_experiment_policy import (
    EXPERIMENT_POLICY_VERSION,
    build_post_trade_experiment_plans,
    canonical_json_bytes,
    fingerprint_payload,
)


CANDIDATE_ID = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")


def _settings() -> Settings:
    return Settings(
        research_validation_start_date="2019-01-01",
        research_validation_end_date="2026-07-01",
        research_walk_forward_train_days=365,
        research_walk_forward_test_days=90,
        research_walk_forward_purge_minutes=1440,
        research_walk_forward_embargo_days=7,
    )


def _candidate() -> dict:
    return {
        "id": CANDIDATE_ID,
        "origin_type": "post_trade",
        "status": "draft",
        "lineage": "trend-pullback-v1",
        "strategy_type": None,
        "hypothesis": {
            "hypothesis_type": "feature_direction",
            "feature": "support_15m_strength",
            "direction": "higher_in_wins",
            "authority_level": "none",
            "suggested_experiment": {
                "experiment_type": "parameter_sensitivity",
                "feature": "support_15m_strength",
                "parameter": "trend_pullback.min_support_strength",
                "baseline": None,
                "proposed": None,
                "validation_required": True,
            },
        },
        "evidence": {
            "symbol": "BTC/USD",
            "data_source": "paper",
        },
    }


def test_canonical_json_normalizes_numeric_and_time_representations() -> None:
    first = {
        "b": 70,
        "a": datetime(
            2019, 1, 1, 1, 0,
            tzinfo=timezone(timedelta(hours=1)),
        ),
    }
    second = {
        "a": datetime(2019, 1, 1, tzinfo=timezone.utc),
        "b": Decimal("70.0000"),
    }

    assert canonical_json_bytes(first) == canonical_json_bytes(second)
    assert fingerprint_payload(first) == fingerprint_payload(second)


def test_policy_builds_expected_support_strength_sweep() -> None:
    plans = build_post_trade_experiment_plans(
        candidate=_candidate(),
        settings=_settings(),
    )

    assert len(plans) == 5
    assert [
        plan["variant_value"]
        for plan in plans
    ] == ["65", "70", "75", "80", "85"]

    first = plans[0]
    config = first["config_snapshot"]
    assert config["experiment_policy_version"] == (
        EXPERIMENT_POLICY_VERSION
    )
    assert config["baseline"] == "70"
    assert config["allowed_range"] == ["65", "85"]
    assert config["step_size"] == "5"
    assert config["sweep"] == ["65", "70", "75", "80", "85"]
    assert config["generation_mode"] == "deterministic"
    assert config["baseline_source"]["lineage"] == "trend-pullback-v1"
    assert config["baseline_source"]["source"] == "research"
    assert len(config["baseline_source"]["genome_fingerprint"]) == 64
    assert config["baseline_genome_snapshot"][
        "trend_pullback"
    ]["min_support_strength"] == 70.0
    assert config["genome"]["trend_pullback"][
        "min_support_strength"
    ] == 65.0

    protocol = config["validation_protocol"]
    assert protocol == {
        "symbol": "BTC/USD",
        "evaluation_start": "2019-01-01T00:00:00+00:00",
        "evaluation_end": "2026-07-01T00:00:00+00:00",
        "train_days": 365,
        "test_days": 90,
        "purge_minutes": 1440,
        "embargo_days": 7,
        "benchmark_interval_minutes": 240,
        "benchmark_sma_lookback": 20,
        "structure_cache_mode": "require",
    }

    execution = config["execution_protocol"]
    assert execution["execution_version"] == (
        "walk-forward-execution-v2"
    )
    assert execution["market_data_provider"] == "kraken"
    assert execution["base_interval_minutes"] == 1
    assert execution["evaluation_interval_minutes"] == 15
    assert execution["history_candles"] == 120
    assert execution["min_candles"] == 40
    assert execution["initial_capital_usd"] == "100"
    assert execution["fee_bps"] == "40"
    assert execution["slippage_bps"] == "5"
    assert execution["max_volume_participation_pct"] == "0.10"
    assert execution["market_structure_version"]

    fingerprints = {
        plan["experiment_fingerprint"]
        for plan in plans
    }
    assert len(fingerprints) == 5
    assert all(len(value) == 64 for value in fingerprints)


def test_same_inputs_produce_same_experiment_fingerprints() -> None:
    first = build_post_trade_experiment_plans(
        candidate=_candidate(),
        settings=_settings(),
    )
    second = build_post_trade_experiment_plans(
        candidate=_candidate(),
        settings=_settings(),
    )

    assert [
        plan["experiment_fingerprint"]
        for plan in first
    ] == [
        plan["experiment_fingerprint"]
        for plan in second
    ]


def test_symbol_and_validation_protocol_are_part_of_identity() -> None:
    settings = _settings()
    btc = build_post_trade_experiment_plans(
        candidate=_candidate(),
        settings=settings,
        symbol="btc/usd",
    )[1]
    eth = build_post_trade_experiment_plans(
        candidate=_candidate(),
        settings=settings,
        symbol="ETH/USD",
    )[1]

    shifted = _settings()
    shifted.research_validation_start_date = "2020-01-01"
    later = build_post_trade_experiment_plans(
        candidate=_candidate(),
        settings=shifted,
        symbol="BTC/USD",
    )[1]

    assert btc["symbol"] == "BTC/USD"
    assert btc["experiment_fingerprint"] != eth["experiment_fingerprint"]
    assert btc["experiment_fingerprint"] != later["experiment_fingerprint"]


def test_candidate_experiment_layer_has_no_validation_or_execution_imports() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    path = (
        backend_root
        / "app/services/post_trade_experiment_policy.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    forbidden_prefixes = (
        "app.services.historical_validation",
        "app.services.evidence_policy",
        "app.services.challenger",
        "app.services.execution",
        "app.services.paper",
        "app.workers.colony",
    )
    assert not any(
        module.startswith(forbidden_prefixes)
        for module in imported
    )


def test_learning_analyzer_does_not_auto_start_research_experiments() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    script = (
        backend_root / "scripts/run_learning_analyzer.py"
    ).read_text(encoding="utf-8")

    assert "post_trade_experiment_policy" not in script
    assert "create_idempotent_experiment" not in script


def test_execution_settings_are_part_of_experiment_identity() -> None:
    base = _settings()
    first = build_post_trade_experiment_plans(
        candidate=_candidate(),
        settings=base,
    )[1]

    changed = _settings()
    changed.paper_fee_bps = Decimal("25")
    second = build_post_trade_experiment_plans(
        candidate=_candidate(),
        settings=changed,
    )[1]

    assert (
        first["experiment_fingerprint"]
        != second["experiment_fingerprint"]
    )
    assert (
        first["config_snapshot"]["execution_protocol"]["fee_bps"]
        == "40"
    )
    assert (
        second["config_snapshot"]["execution_protocol"]["fee_bps"]
        == "25"
    )



def _momentum_candidate(parameter: str = "entry_threshold") -> dict:
    feature = (
        "entry_strategy_score"
        if parameter == "entry_threshold"
        else "entry_confidence"
    )
    return {
        "id": CANDIDATE_ID,
        "origin_type": "post_trade",
        "status": "draft",
        "lineage": "momentum-day",
        "strategy_type": "weighted_signal_v1",
        "hypothesis": {
            "hypothesis_type": "feature_direction",
            "feature": feature,
            "direction": "higher_in_wins",
            "authority_level": "none",
            "suggested_experiment": {
                "experiment_type": "parameter_sensitivity",
                "feature": feature,
                "parameter": parameter,
                "baseline": None,
                "proposed": None,
                "validation_required": True,
            },
        },
        "evidence": {
            "symbol": "BTC/USD",
            "data_source": "paper",
            "evidence_quality": "weak",
        },
    }


def test_seed_baseline_uses_faithful_mode_and_relative_threshold_sweep() -> None:
    plans = build_post_trade_experiment_plans(
        candidate=_momentum_candidate(),
        settings=_settings(),
    )

    assert [plan["variant_value"] for plan in plans] == [
        "0.247",
        "0.26",
        "0.273",
        "0.286",
        "0.299",
    ]
    first = plans[0]
    config = first["config_snapshot"]
    assert first["mode"] == "faithful"
    assert config["backtest_mode"] == "faithful"
    assert config["baseline_source"]["source"] == "seed"
    assert config["baseline_source"]["strategy_type"] == (
        "weighted_signal_v1"
    )
    assert config["baseline"] == "0.26"
    assert config["step_size"] == "0.013"
    assert config["allowed_range"] == ["0.247", "0.299"]
    assert config["experiment_identity"]["backtest_mode"] == "faithful"


def test_seed_variant_changes_only_selected_parameter_and_not_baseline() -> None:
    plans = build_post_trade_experiment_plans(
        candidate=_momentum_candidate(),
        settings=_settings(),
    )
    config = plans[-1]["config_snapshot"]
    baseline = config["baseline_genome_snapshot"]
    variant = config["genome"]

    assert baseline["entry_threshold"] == 0.26
    assert variant["entry_threshold"] == 0.299
    for key, value in baseline.items():
        if key == "entry_threshold":
            continue
        assert variant[key] == value

    second = build_post_trade_experiment_plans(
        candidate=_momentum_candidate(),
        settings=_settings(),
    )
    assert second[1]["config_snapshot"][
        "baseline_genome_snapshot"
    ]["entry_threshold"] == 0.26


def test_research_baseline_keeps_research_backtest_mode() -> None:
    plan = build_post_trade_experiment_plans(
        candidate=_candidate(),
        settings=_settings(),
    )[0]

    assert plan["mode"] == "research"
    assert (
        plan["config_snapshot"]["baseline_source"]["source"]
        == "research"
    )
    assert (
        plan["config_snapshot"]["experiment_identity"]["backtest_mode"]
        == "research"
    )
