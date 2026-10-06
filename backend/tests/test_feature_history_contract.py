from copy import deepcopy

import pytest

from app.services.feature_history_contract import (
    FEATURE_HISTORY_SCHEMA_VERSION,
    PAPER_FEATURE_HISTORY_CUTOFF_ANCHOR,
    PAPER_FEATURE_HISTORY_RUNTIME_CONTRACT_VERSION,
    FeatureHistoryContractError,
    history_requirement_fingerprint,
    history_requirement_manifest,
    paper_feature_history_runtime_contract,
)


def _adapter(*, feature_key: str, lookback_bars: int) -> dict:
    return {
        "feature_key": feature_key,
        "mode": "pattern_geometry",
        "value_type": "boolean",
        "primitive_features": ["candle_close"],
        "history_spec": {
            "lookback_bars": lookback_bars,
            "parameter_provenance": {
                "source": "source_evidence",
                "segment_indexes": [1],
            },
            "expression": {
                "op": "gt",
                "args": [
                    {"field": "candle_close"},
                    {
                        "rolling": {
                            "op": "mean",
                            "field": "candle_close",
                            "lookback": lookback_bars,
                            "offset": 0,
                        }
                    },
                ],
            },
        },
    }


def _genome() -> dict:
    fast = _adapter(
        feature_key="above_mean_fast",
        lookback_bars=6,
    )
    slow = _adapter(
        feature_key="above_mean_slow",
        lookback_bars=8,
    )
    return {
        "lineage": "feature-history-contract-test",
        "strategy_type": "research_rule_spec_v1",
        "rule_spec": {
            "direction": "long",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "above_mean_fast",
                    "operator": "eq",
                    "value": True,
                },
                {
                    "timeframe_minutes": 60,
                    "feature": "above_mean_slow",
                    "operator": "eq",
                    "value": True,
                },
            ],
            "exit_rules": [],
            "feature_adapters": {
                "above_mean_fast": fast,
                "above_mean_slow": slow,
            },
        },
    }


def test_runtime_contract_is_frozen_and_fail_closed() -> None:
    contract = paper_feature_history_runtime_contract()

    assert (
        contract["runtime_contract_version"]
        == PAPER_FEATURE_HISTORY_RUNTIME_CONTRACT_VERSION
    )
    assert (
        contract["feature_history_schema_version"]
        == FEATURE_HISTORY_SCHEMA_VERSION
    )
    assert contract["cutoff"]["anchor"] == PAPER_FEATURE_HISTORY_CUTOFF_ANCHOR
    assert contract["cutoff"]["wall_clock_allowed"] is False
    assert contract["cutoff"]["future_candles_allowed"] is False
    assert contract["window"]["strictly_ordered"] is True
    assert contract["window"]["gap_free"] is True
    assert contract["source"]["closed_candles_only"] is True
    assert contract["authority"]["exact_active_strategy_version_only"] is True
    assert contract["authority"]["live_execution_authority"] is False
    assert contract["failure_policy"]["mode"] == "fail_closed"


def test_history_requirement_manifest_is_canonical() -> None:
    manifest = history_requirement_manifest(_genome())

    assert manifest["requirements"] == [
        {"timeframe_minutes": 15, "required_bars": 6},
        {"timeframe_minutes": 60, "required_bars": 8},
    ]


def test_history_requirement_fingerprint_is_order_independent() -> None:
    genome = _genome()
    reordered = deepcopy(genome)
    reordered["rule_spec"]["entry_rules"].reverse()
    reordered["rule_spec"]["feature_adapters"] = {
        "above_mean_slow": reordered["rule_spec"]["feature_adapters"][
            "above_mean_slow"
        ],
        "above_mean_fast": reordered["rule_spec"]["feature_adapters"][
            "above_mean_fast"
        ],
    }

    first = history_requirement_fingerprint(genome)
    second = history_requirement_fingerprint(reordered)

    assert len(first) == 64
    assert first == second


def test_history_requirement_fingerprint_changes_with_required_window() -> None:
    genome = _genome()
    changed = deepcopy(genome)
    changed["rule_spec"]["feature_adapters"]["above_mean_fast"] = _adapter(
        feature_key="above_mean_fast",
        lookback_bars=7,
    )

    assert history_requirement_fingerprint(
        genome
    ) != history_requirement_fingerprint(changed)


def test_invalid_history_adapter_fails_closed() -> None:
    genome = _genome()
    genome["rule_spec"]["feature_adapters"]["above_mean_fast"][
        "history_spec"
    ]["parameter_provenance"] = {
        "source": "model_default",
        "segment_indexes": [1],
    }

    with pytest.raises(
        FeatureHistoryContractError,
        match="not runtime-compatible",
    ):
        history_requirement_manifest(genome)


def test_contract_rejects_non_research_rule_strategy() -> None:
    with pytest.raises(
        FeatureHistoryContractError,
        match="research_rule_spec_v1 only",
    ):
        history_requirement_manifest(
            {"strategy_type": "weighted_signal_v1"}
        )
