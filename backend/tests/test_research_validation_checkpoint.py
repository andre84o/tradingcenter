from copy import deepcopy

from app.config import Settings
from app.services.research_validation_checkpoint import (
    CHECKPOINT_VERSION,
    index_validation_checkpoints,
    preflight_checkpoint_matches,
    validation_checkpoint_fingerprint,
    walk_forward_checkpoint_matches,
)


def _candidate() -> dict:
    return {
        "id": "11111111-1111-1111-1111-111111111111",
        "lineage": "research-checkpoint-test",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "macd_histogram",
                        "operator": "gt",
                        "value": 0,
                    }
                ],
                "exit_rules": [],
            },
        },
    }


def test_checkpoint_fingerprint_is_stable_for_same_inputs() -> None:
    settings = Settings()
    candidate = _candidate()

    first = validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=settings,
    )
    second = validation_checkpoint_fingerprint(
        candidate=deepcopy(candidate),
        settings=Settings(),
    )

    assert first == second
    assert len(first) == 64


def test_checkpoint_fingerprint_changes_with_strategy_or_settings() -> None:
    candidate = _candidate()
    changed_candidate = deepcopy(candidate)
    changed_candidate["genome"]["rule_spec"]["entry_rules"][0][
        "value"
    ] = 1

    baseline = validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=Settings(),
    )
    strategy_changed = validation_checkpoint_fingerprint(
        candidate=changed_candidate,
        settings=Settings(),
    )
    settings_changed = validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=Settings(
            research_walk_forward_test_days=60,
        ),
    )

    assert baseline != strategy_changed
    assert baseline != settings_changed


def test_checkpoint_index_and_payload_guards() -> None:
    rows = [
        {
            "symbol": "BTC/USD",
            "checkpoint_kind": "preflight",
            "window_index": 0,
            "payload": {"kind": "preflight"},
        },
        {
            "symbol": "BTC/USD",
            "checkpoint_kind": "walk_forward",
            "window_index": 2,
            "payload": {"kind": "window"},
        },
    ]
    indexed = index_validation_checkpoints(rows)

    assert indexed[
        ("BTC/USD", "preflight", 0)
    ] == {"kind": "preflight"}
    assert indexed[
        ("BTC/USD", "walk_forward", 2)
    ] == {"kind": "window"}

    preflight = {
        "checkpoint_version": CHECKPOINT_VERSION,
        "history_start": "2019-01-01T00:00:00+00:00",
        "history_end": "2026-07-01T00:00:00+00:00",
        "preflight_start": "2026-01-02T00:00:00+00:00",
        "backtest_id": "abc",
        "result": {"return_pct": "1.0"},
    }
    assert preflight_checkpoint_matches(
        preflight,
        history_start="2019-01-01T00:00:00+00:00",
        history_end="2026-07-01T00:00:00+00:00",
        preflight_start="2026-01-02T00:00:00+00:00",
    )
    assert not preflight_checkpoint_matches(
        preflight,
        history_start="2020-01-01T00:00:00+00:00",
        history_end="2026-07-01T00:00:00+00:00",
        preflight_start="2026-01-02T00:00:00+00:00",
    )

    window = {
        "test_start": "2025-01-01T00:00:00+00:00",
        "test_end": "2025-04-01T00:00:00+00:00",
    }
    payload = {
        "checkpoint_version": CHECKPOINT_VERSION,
        "window": window,
        "result": {"strategy": {"return_pct": "2.0"}},
    }
    assert walk_forward_checkpoint_matches(
        payload,
        window=window,
    )
    assert not walk_forward_checkpoint_matches(
        payload,
        window={**window, "test_end": "2025-05-01T00:00:00+00:00"},
    )



def test_checkpoint_fingerprint_ignores_builder_metadata_versions() -> None:
    candidate = _candidate()
    candidate["genome"]["rule_spec"][
        "feature_builder_version"
    ] = "research-feature-builder-v1.2"
    candidate["genome"]["rule_spec"][
        "feature_registry_version"
    ] = "research-feature-registry-v1"

    bumped = deepcopy(candidate)
    bumped["genome"]["rule_spec"][
        "feature_builder_version"
    ] = "research-feature-builder-v1.3"
    bumped["genome"]["rule_spec"][
        "feature_registry_version"
    ] = "research-feature-registry-v2"

    baseline = validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=Settings(),
    )
    metadata_bumped = validation_checkpoint_fingerprint(
        candidate=bumped,
        settings=Settings(),
    )

    assert baseline == metadata_bumped


def test_checkpoint_fingerprint_changes_with_feature_adapter_semantics() -> None:
    candidate = _candidate()
    candidate["genome"]["rule_spec"]["feature_adapters"] = {
        "breakdown_reclaim_confirmation": {
            "feature_key": "breakdown_reclaim_confirmation",
            "mode": "stateful_sequence",
            "history_spec": {
                "lookback_bars": 6,
                "parameter_provenance": {
                    "source": "source_evidence",
                    "segment_indexes": [0],
                },
                "sequence": [
                    {
                        "condition": {
                            "op": "lt",
                            "args": [
                                {"field": "low"},
                                {
                                    "rolling": {
                                        "op": "min",
                                        "field": "low",
                                        "lookback": 3,
                                        "offset": 1,
                                    }
                                },
                            ],
                        },
                        "captures": {},
                    },
                    {
                        "condition": {
                            "op": "gt",
                            "args": [
                                {"field": "close"},
                                {"lag": {"field": "low", "bars": 1}},
                            ],
                        },
                        "captures": {},
                    },
                ],
            },
        }
    }

    changed = deepcopy(candidate)
    changed["genome"]["rule_spec"]["feature_adapters"][
        "breakdown_reclaim_confirmation"
    ]["history_spec"]["lookback_bars"] = 7

    baseline = validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=Settings(),
    )
    adapter_changed = validation_checkpoint_fingerprint(
        candidate=changed,
        settings=Settings(),
    )

    assert baseline != adapter_changed
