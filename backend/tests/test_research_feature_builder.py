import pytest

from app.services.research_feature_engine import verify_history_feature_spec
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


def test_builder_does_not_guess_liquidity_sweep_semantics() -> None:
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
    rule_spec = result["candidate"]["genome"]["rule_spec"]

    assert result["ready_for_revalidation"] is False
    assert rule_spec["required_features"] == [
        "liquidity_sweep"
    ]
    assert (
        rule_spec["unresolved_rules"]["entry_rules"][0][
            "feature"
        ]
        == "liquidity_sweep"
    )
    assert "liquidity_sweep" not in rule_spec["feature_adapters"]
    resolution = result["summary"]["resolutions"][0]
    assert resolution["status"] == "reextract_required"
    assert resolution["reason"] == (
        "feature_engine_v2_requires_source_grounded_history_spec"
    )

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
    assert resolution["status"] == "reextract_required"


def test_builder_requires_reextract_for_resolvable_old_gap_without_rule() -> None:
    candidate = _candidate(
        required_features=["rsi"]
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

def _trap_history_spec(
    *,
    feature_key: str,
    side: str,
) -> dict:
    if side == "bear":
        break_condition = {
            "op": "lt",
            "args": [
                {"field": "candle_low"},
                {
                    "rolling": {
                        "op": "min",
                        "field": "candle_low",
                        "lookback": 3,
                        "offset": 1,
                    }
                },
            ],
        }
        boundary_capture = {
            "rolling": {
                "op": "min",
                "field": "candle_low",
                "lookback": 3,
                "offset": 1,
            }
        }
        confirmation = {
            "op": "and",
            "args": [
                {
                    "op": "gt",
                    "args": [
                        {"field": "candle_close"},
                        {"capture": "boundary"},
                    ],
                },
                {
                    "op": "gt",
                    "args": [
                        {"field": "candle_close"},
                        {"field": "candle_open"},
                    ],
                },
            ],
        }
        primitives = [
            "candle_open",
            "candle_low",
            "candle_close",
        ]
    else:
        break_condition = {
            "op": "gt",
            "args": [
                {"field": "candle_high"},
                {
                    "rolling": {
                        "op": "max",
                        "field": "candle_high",
                        "lookback": 3,
                        "offset": 1,
                    }
                },
            ],
        }
        boundary_capture = {
            "rolling": {
                "op": "max",
                "field": "candle_high",
                "lookback": 3,
                "offset": 1,
            }
        }
        confirmation = {
            "op": "and",
            "args": [
                {
                    "op": "lt",
                    "args": [
                        {"field": "candle_close"},
                        {"capture": "boundary"},
                    ],
                },
                {
                    "op": "lt",
                    "args": [
                        {"field": "candle_close"},
                        {"field": "candle_open"},
                    ],
                },
            ],
        }
        primitives = [
            "candle_open",
            "candle_high",
            "candle_close",
        ]

    return {
        "feature_key": feature_key,
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": primitives,
        "history_spec": {
            "lookback_bars": 6,
            "parameter_provenance": {
                "source": "source_evidence",
                "segment_indexes": [0],
            },
            "sequence": [
                {
                    "condition": break_condition,
                    "captures": {
                        "boundary": boundary_capture,
                    },
                },
                {
                    "condition": confirmation,
                    "captures": {},
                },
            ],
        },
    }


def test_builder_bear_bull_traps_fail_closed_without_source_history() -> None:
    for feature in (
        "bear_trap_reversal",
        "bull_trap_reversal",
    ):
        candidate = _candidate(
            required_features=[feature],
            unresolved_rules={
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": feature,
                        "operator": "eq",
                        "value": True,
                        "rationale": "Source names a trap but gives no history parameters.",
                    }
                ],
                "exit_rules": [],
            },
        )

        result = build_candidate_feature_resolution(
            candidate
        )
        resolution = result["summary"]["resolutions"][0]

        assert result["ready_for_revalidation"] is False
        assert resolution["status"] == "reextract_required"
        assert resolution["reason"] == (
            "feature_engine_v2_requires_source_grounded_history_spec"
        )
        assert feature not in (
            result["candidate"]["genome"]["rule_spec"][
                "feature_adapters"
            ]
        )


def test_builder_compiles_source_grounded_bear_bull_traps() -> None:
    for feature, side in (
        ("bear_trap_reversal", "bear"),
        ("bull_trap_reversal", "bull"),
    ):
        candidate = _candidate(
            required_features=[feature],
            unresolved_rules={
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": feature,
                        "operator": "eq",
                        "value": True,
                        "rationale": (
                            "Source explicitly defines a three-bar boundary "
                            "and a six-bar trap/reclaim window."
                        ),
                    }
                ],
                "exit_rules": [],
            },
            feature_specs=[
                _trap_history_spec(
                    feature_key=feature,
                    side=side,
                )
            ],
        )

        result = build_candidate_feature_resolution(
            candidate
        )
        rule_spec = result["candidate"]["genome"]["rule_spec"]
        resolution = result["summary"]["resolutions"][0]

        assert result["ready_for_revalidation"] is True
        assert resolution["status"] == "resolved_derived"
        assert resolution["reason"] == (
            "verified_generated_feature_spec"
        )
        assert feature in rule_spec["feature_adapters"]
        assert feature not in rule_spec["required_features"]

def _triangle_boundary_history_spec(
    *,
    feature_key: str,
    side: str,
) -> dict:
    field = (
        "candle_high"
        if side == "upper"
        else "candle_low"
    )
    return {
        "feature_key": feature_key,
        "mode": "pattern_geometry",
        "value_type": "number",
        "primitive_features": [field],
        "history_spec": {
            "lookback_bars": 3,
            "parameter_provenance": {
                "source": "source_evidence",
                "segment_indexes": [0],
            },
            "expression": {
                "rolling": {
                    "op": (
                        "max"
                        if side == "upper"
                        else "min"
                    ),
                    "field": field,
                    "lookback": 3,
                    "offset": 0,
                }
            },
        },
    }


def test_real_e2e_triangle_aliases_fail_closed_without_history_spec() -> None:
    candidate = _candidate(
        required_features=[
            "triangle_upper_boundary",
            "triangle_lower_boundary",
        ],
        unresolved_rules={
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "triangle_upper_boundary",
                    "operator": "gt",
                    "value": 0,
                },
                {
                    "timeframe_minutes": 15,
                    "feature": "triangle_lower_boundary",
                    "operator": "gt",
                    "value": 0,
                },
            ],
            "exit_rules": [],
        },
    )

    result = build_candidate_feature_resolution(candidate)
    resolutions = {
        item["feature_key"]: item
        for item in result["summary"]["resolutions"]
    }

    assert result["ready_for_revalidation"] is False
    assert resolutions[
        "triangle_upper_boundary"
    ]["canonical_feature"] == (
        "symmetrical_triangle_upper_boundary"
    )
    assert resolutions[
        "triangle_lower_boundary"
    ]["canonical_feature"] == (
        "symmetrical_triangle_lower_boundary"
    )
    assert all(
        item["status"] == "reextract_required"
        for item in resolutions.values()
    )


def test_real_e2e_triangle_aliases_compile_with_source_history_spec() -> None:
    candidate = _candidate(
        required_features=[
            "triangle_upper_boundary",
            "triangle_lower_boundary",
        ],
        unresolved_rules={
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "triangle_upper_boundary",
                    "operator": "gt",
                    "value": 0,
                },
                {
                    "timeframe_minutes": 15,
                    "feature": "triangle_lower_boundary",
                    "operator": "gt",
                    "value": 0,
                },
            ],
            "exit_rules": [],
        },
        feature_specs=[
            _triangle_boundary_history_spec(
                feature_key="triangle_upper_boundary",
                side="upper",
            ),
            _triangle_boundary_history_spec(
                feature_key="triangle_lower_boundary",
                side="lower",
            ),
        ],
    )

    result = build_candidate_feature_resolution(candidate)
    rule_spec = result["candidate"]["genome"]["rule_spec"]

    assert result["ready_for_revalidation"] is True
    assert rule_spec["required_features"] == []
    assert [
        rule["feature"]
        for rule in rule_spec["entry_rules"]
    ] == [
        "symmetrical_triangle_upper_boundary",
        "symmetrical_triangle_lower_boundary",
    ]
    assert set(rule_spec["feature_adapters"]) == {
        "symmetrical_triangle_upper_boundary",
        "symmetrical_triangle_lower_boundary",
    }


def test_semantic_triangle_rule_is_not_misclassified_as_alias() -> None:
    candidate = _candidate(
        required_features=[
            "settle_beyond_upper_boundary",
        ],
        unresolved_rules={
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "settle_beyond_upper_boundary",
                    "operator": "eq",
                    "value": True,
                    "rationale": (
                        "This needs boundary semantics, not a name rewrite."
                    ),
                }
            ],
            "exit_rules": [],
        },
    )

    result = build_candidate_feature_resolution(candidate)
    resolution = result["summary"]["resolutions"][0]

    assert result["ready_for_revalidation"] is False
    assert resolution["status"] == "spec_ready"
    assert resolution["reason"] == (
        "deterministic_semantics_not_yet_verified"
    )



def _rolling_feature_spec(
    *,
    feature: str,
    op: str = "min",
    lookback: int = 30,
    offset: int = 0,
    history_bars: int = 49,
) -> dict:
    return {
        "feature_key": "rolling_feature_check",
        "mode": "contextual_boundary",
        "value_type": "number",
        "primitive_features": [feature],
        "history_spec": {
            "lookback_bars": history_bars,
            "parameter_provenance": {
                "source": "source_evidence",
                "segment_indexes": [0],
            },
            "expression": {
                "rolling": {
                    "op": op,
                    "feature": feature,
                    "lookback": lookback,
                    "offset": offset,
                }
            },
        },
    }


def test_rolling_min_of_quant_bollinger_bandwidth_is_point_in_time() -> None:
    from app.services.quant import quant_research_feature_series
    from app.services.research_feature_engine import (
        evaluate_history_feature,
    )

    prices = [
        100.0 + (index % 9) * 0.15 + index * 0.01
        for index in range(70)
    ]
    candles = [{"close": str(value)} for value in prices]
    spec = _rolling_feature_spec(feature="bollinger_bandwidth_pct")
    verified = verify_feature_spec(spec)
    assert verified["verification"]["auto_implementable"] is True
    assert verify_history_feature_spec(spec)["required_history_bars"] == 49

    expected = min(
        quant_research_feature_series(
            candles, "bollinger_bandwidth_pct"
        )[-30:]
    )
    observed = evaluate_feature_adapter(
        snapshot={},
        feature="rolling_feature_check",
        adapters={"rolling_feature_check": spec},
        history=candles[-49:],
    )
    assert float(observed) == pytest.approx(expected)
    assert evaluate_history_feature(spec, candles=candles[-48:]) is None

    # A future candle must not alter the result for the cutoff candle.
    future = candles + [{"close": "9999"}]
    assert evaluate_history_feature(spec, candles=future[-50:-1]) == observed


@pytest.mark.parametrize(
    "op,expected",
    [("min", 2), ("max", 8), ("mean", 14 / 3)],
)
def test_rolling_feature_works_for_existing_numeric_values(
    op: str,
    expected: float,
) -> None:
    from app.services.research_feature_engine import evaluate_history_feature

    candles = [
        {"rsi_14": value}
        for value in [10, 6, 8, 4, 2, 999]
    ]
    spec = _rolling_feature_spec(
        feature="rsi_14", op=op,
        lookback=3, offset=1, history_bars=6,
    )
    assert verify_feature_spec(spec)["verification"]["auto_implementable"]
    assert float(evaluate_history_feature(spec, candles=candles)) == pytest.approx(
        expected
    )


def test_rolling_feature_rejects_unknown_or_missing_values() -> None:
    from app.services.research_feature_engine import evaluate_history_feature

    unknown = _rolling_feature_spec(
        feature="invented_feature", lookback=3,
        offset=0, history_bars=3,
    )
    assert verify_feature_spec(unknown)["verification"]["auto_implementable"] is False

    spec = _rolling_feature_spec(
        feature="rsi_14", lookback=3,
        offset=0, history_bars=3,
    )
    assert evaluate_history_feature(
        spec, candles=[{"rsi_14": 1}, {}, {"rsi_14": 3}]
    ) is None
    assert evaluate_history_feature(
        spec, candles=[{"rsi_14": 1}, {"rsi_14": 2}]
    ) is None
    assert evaluate_history_feature(
        spec, candles=[{"rsi_14": 1}, {"rsi_14": float("nan")}, {"rsi_14": 3}]
    ) is None

    ambiguous = _rolling_feature_spec(
        feature="rsi_14", lookback=3, offset=0, history_bars=3,
    )
    ambiguous["history_spec"]["expression"]["rolling"]["field"] = "close"
    assert verify_feature_spec(ambiguous)["verification"]["auto_implementable"] is False


def test_rolling_feature_warmup_for_adx_and_ema50() -> None:
    from app.services.research_feature_engine import (
        evaluate_history_feature,
    )

    candles = [
        {
            "close": str(100 + index),
            "high": str(101 + index),
            "low": str(99 + index),
        }
        for index in range(70)
    ]
    for feature, required in (
        ("adx_14", 30),
        ("ema_50_distance_pct", 52),
    ):
        spec = _rolling_feature_spec(
            feature=feature, op="mean", lookback=3,
            offset=0, history_bars=required,
        )
        verified = verify_feature_spec(spec)
        assert verified["verification"]["auto_implementable"]
        assert verify_history_feature_spec(spec)["required_history_bars"] == required
        assert evaluate_history_feature(
            spec, candles=candles[-required + 1:]
        ) is None
        actual = evaluate_history_feature(
            spec, candles=candles[-required:]
        )
        assert actual is not None
        assert float(actual) >= 0


def test_bull_trap_sequence_without_source_history_stays_unresolved() -> None:
    candidate = _candidate(
        required_features=["bull_trap_sequence"],
        unresolved_rules={
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "bull_trap_sequence",
                    "operator": "eq",
                    "value": True,
                }
            ],
            "exit_rules": [],
        },
        feature_specs=[
            {
                "feature_key": "bull_trap_sequence",
                "mode": "stateful_sequence",
                "value_type": "boolean",
                "primitive_features": ["candle_high", "candle_close"],
                "required_context": [
                    "breakout_reference",
                    "failure_policy",
                    "reversal_confirmation",
                ],
            }
        ],
    )
    result = build_candidate_feature_resolution(candidate)
    rule_spec = result["candidate"]["genome"]["rule_spec"]
    assert result["ready_for_revalidation"] is False
    assert rule_spec["required_features"] == ["bull_trap_sequence"]
    assert "bull_trap_sequence" not in rule_spec.get("feature_adapters", {})
    resolution = result["summary"]["resolutions"][0]
    assert resolution["status"] == "reextract_required"
    assert resolution["kind"] == "proposed"
    assert resolution["reason"] == (
        "feature_engine_v2_requires_source_grounded_history_spec"
    )
