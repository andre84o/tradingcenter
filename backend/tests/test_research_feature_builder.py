from app.services.research_feature_builder import (
    FEATURE_DSL_VERSION,
    build_candidate_feature_resolution,
    evaluate_feature_adapter,
    feature_registry_fingerprint,
    normalize_feature_key,
    verify_feature_spec,
)


def _candidate(
    *,
    required_features,
    unresolved_rules=None,
    feature_specs=None,
):
    return {
        "id": "11111111-1111-1111-1111-111111111111",
        "research_source_id": (
            "22222222-2222-2222-2222-222222222222"
        ),
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "entry_logic": "all",
                "exit_logic": "any",
                "entry_rules": [],
                "exit_rules": [],
                "required_features": required_features,
                "unresolved_rules": (
                    unresolved_rules
                    or {
                        "entry_rules": [],
                        "exit_rules": [],
                    }
                ),
                "feature_specs": feature_specs or [],
            },
        },
        "evidence": {
            "concepts": [],
            "deterministic_testability": {},
        },
    }


def test_feature_key_normalization() -> None:
    assert normalize_feature_key(
        " Breakout-Retest Confirmation "
    ) == "breakout_retest_confirmation"


def test_dsl_verifier_accepts_safe_expression_without_code() -> None:
    spec = verify_feature_spec(
        {
            "feature_key": "close_above_swing",
            "mode": "derived_expression",
            "value_type": "boolean",
            "primitive_features": [
                "candle_close",
                "previous_swing_high",
            ],
            "expression": {
                "op": "gt",
                "args": [
                    {"field": "candle_close"},
                    {"field": "previous_swing_high"},
                ],
            },
        }
    )

    assert spec["dsl_version"] == FEATURE_DSL_VERSION
    assert spec["verification"]["structural_valid"] is True
    assert spec["verification"]["auto_implementable"] is True
    assert spec["verification"]["arbitrary_code_allowed"] is False


def test_dsl_verifier_refuses_unknown_field_and_numeric_threshold() -> None:
    unknown = verify_feature_spec(
        {
            "feature_key": "mystery",
            "mode": "derived_expression",
            "value_type": "boolean",
            "primitive_features": ["future_price"],
            "expression": {
                "op": "gt",
                "args": [
                    {"field": "future_price"},
                    {"const": 100},
                ],
            },
        }
    )
    assert unknown["verification"]["structural_valid"] is False
    assert unknown["verification"]["auto_implementable"] is False

    numeric = verify_feature_spec(
        {
            "feature_key": "rsi_custom",
            "mode": "derived_expression",
            "value_type": "boolean",
            "primitive_features": ["rsi_14"],
            "expression": {
                "op": "gt",
                "args": [
                    {"field": "rsi_14"},
                    {"const": 55},
                ],
            },
        }
    )
    assert numeric["verification"]["structural_valid"] is True
    assert numeric["verification"]["uses_numeric_constants"] is True
    assert numeric["verification"]["auto_implementable"] is False


def test_builder_compiles_liquidity_sweep_from_preserved_rule() -> None:
    candidate = _candidate(
        required_features=["liquidity_sweep"],
        unresolved_rules={
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "liquidity_sweep",
                    "operator": "eq",
                    "value": True,
                    "rationale": "Sweep prior low and reclaim.",
                }
            ],
            "exit_rules": [],
        },
    )

    result = build_candidate_feature_resolution(
        candidate
    )
    built = result["candidate"]
    rule_spec = built["genome"]["rule_spec"]

    assert result["ready_for_revalidation"] is True
    assert rule_spec["required_features"] == []
    assert rule_spec["unresolved_rules"]["entry_rules"] == []
    assert (
        rule_spec["entry_rules"][0]["feature"]
        == "liquidity_sweep"
    )
    assert "liquidity_sweep" in rule_spec["feature_adapters"]

    value = evaluate_feature_adapter(
        snapshot={
            "candle_low": "98",
            "candle_close": "101",
            "previous_swing_low": "100",
        },
        feature="liquidity_sweep",
        adapters=rule_spec["feature_adapters"],
    )
    assert value is True


def test_builder_compiles_generated_snapshot_dsl_spec() -> None:
    candidate = _candidate(
        required_features=[
            "close_above_previous_swing_high"
        ],
        unresolved_rules={
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": (
                        "close_above_previous_swing_high"
                    ),
                    "operator": "eq",
                    "value": True,
                    "rationale": "Source rule.",
                }
            ],
            "exit_rules": [],
        },
        feature_specs=[
            {
                "feature_key": (
                    "close_above_previous_swing_high"
                ),
                "mode": "derived_expression",
                "value_type": "boolean",
                "primitive_features": [
                    "candle_close",
                    "previous_swing_high",
                ],
                "expression": {
                    "op": "gt",
                    "args": [
                        {"field": "candle_close"},
                        {"field": "previous_swing_high"},
                    ],
                },
            }
        ],
    )

    result = build_candidate_feature_resolution(
        candidate
    )

    assert result["ready_for_revalidation"] is True
    assert (
        result["summary"]["resolutions"][0]["status"]
        == "resolved_derived"
    )


def test_builder_keeps_old_gap_blocked_when_rule_was_not_preserved() -> None:
    candidate = _candidate(
        required_features=[
            "breakout_retest_confirmation"
        ]
    )

    result = build_candidate_feature_resolution(
        candidate
    )

    assert result["ready_for_revalidation"] is False
    resolution = result[
        "summary"
    ]["resolutions"][0]
    assert resolution["status"] == "spec_ready"


def test_builder_requires_reextract_for_resolvable_old_gap_without_rule() -> None:
    candidate = _candidate(
        required_features=["liquidity_sweep"]
    )

    result = build_candidate_feature_resolution(
        candidate
    )

    assert result["ready_for_revalidation"] is False
    resolution = result[
        "summary"
    ]["resolutions"][0]
    assert resolution["status"] == "reextract_required"


def test_informational_candlestick_instruction_does_not_block_candidate() -> None:
    candidate = _candidate(
        required_features=["use_candlestick_chart"]
    )
    candidate["genome"]["rule_spec"]["entry_rules"] = [
        {
            "timeframe_minutes": 15,
            "feature": "macd_histogram",
            "operator": "gt",
            "value": 0,
        }
    ]

    result = build_candidate_feature_resolution(
        candidate
    )

    assert result["ready_for_revalidation"] is True
    assert (
        result["candidate"]["genome"]["rule_spec"][
            "required_features"
        ]
        == []
    )



def test_builder_reuses_verified_registry_derived_feature() -> None:
    candidate = _candidate(
        required_features=[
            "close_above_previous_swing_high"
        ],
        unresolved_rules={
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": (
                        "close_above_previous_swing_high"
                    ),
                    "operator": "eq",
                    "value": True,
                }
            ],
            "exit_rules": [],
        },
    )
    registry_entries = [
        {
            "feature_key": (
                "close_above_previous_swing_high"
            ),
            "feature_version": (
                "research-feature-registry-v1"
            ),
            "feature_kind": "derived",
            "status": "verified",
            "spec": verify_feature_spec(
                {
                    "feature_key": (
                        "close_above_previous_swing_high"
                    ),
                    "mode": "derived_expression",
                    "value_type": "boolean",
                    "primitive_features": [
                        "candle_close",
                        "previous_swing_high",
                    ],
                    "expression": {
                        "op": "gt",
                        "args": [
                            {
                                "field": (
                                    "candle_close"
                                )
                            },
                            {
                                "field": (
                                    "previous_swing_high"
                                )
                            },
                        ],
                    },
                }
            ),
        }
    ]

    result = build_candidate_feature_resolution(
        candidate,
        registry_entries=registry_entries,
    )

    assert result["ready_for_revalidation"] is True
    resolution = result["summary"]["resolutions"][0]
    assert resolution["status"] == "resolved_derived"
    assert resolution["reason"] == "verified_registry_feature"
    assert (
        "close_above_previous_swing_high"
        in result["candidate"]["genome"]["rule_spec"][
            "feature_adapters"
        ]
    )



def test_registry_fingerprint_changes_when_verified_features_change() -> None:
    empty = feature_registry_fingerprint([])
    with_feature = feature_registry_fingerprint(
        [
            {
                "feature_key": "liquidity_sweep",
                "feature_version": (
                    "research-feature-registry-v1"
                ),
                "feature_kind": "derived",
                "status": "verified",
                "fingerprint": "abc",
            }
        ]
    )
    changed_feature = feature_registry_fingerprint(
        [
            {
                "feature_key": "liquidity_sweep",
                "feature_version": (
                    "research-feature-registry-v1"
                ),
                "feature_kind": "derived",
                "status": "verified",
                "fingerprint": "def",
            }
        ]
    )

    assert empty != with_feature
    assert with_feature != changed_feature
