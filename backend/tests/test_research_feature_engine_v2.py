from copy import deepcopy
from decimal import Decimal

from app.domain.models import TradeAction
from app.services.research_feature_builder import (
    build_candidate_feature_resolution,
)
from app.services.research_feature_engine import (
    FEATURE_ENGINE_VERSION,
    evaluate_history_feature,
    history_requirements_for_genome,
    verify_history_feature_spec,
)
from app.services.strategy_registry import evaluate_registered_strategy


def _history_spec() -> dict:
    return {
        "feature_key": "sweep_reclaim",
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": ["candle_low", "candle_close"],
        "history_spec": {
            "lookback_bars": 6,
            "parameter_provenance": {
                "source": "source_evidence",
                "segment_indexes": [2],
            },
            "sequence": [
                {
                    "condition": {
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
                    },
                    "captures": {
                        "boundary": {
                            "rolling": {
                                "op": "min",
                                "field": "candle_low",
                                "lookback": 3,
                                "offset": 1,
                            }
                        }
                    },
                },
                {
                    "condition": {
                        "op": "gt",
                        "args": [
                            {"field": "candle_close"},
                            {"capture": "boundary"},
                        ],
                    }
                },
            ],
        },
    }


def _candles() -> list[dict]:
    values = [
        ("100", "102", "99", "101"),
        ("101", "103", "100", "102"),
        ("102", "104", "101", "103"),
        ("103", "104", "98", "99"),
        ("99", "102", "98.5", "101.5"),
        ("101.5", "103", "100", "102"),
    ]
    return [
        {"open": o, "high": h, "low": l, "close": c}
        for o, h, l, c in values
    ]


def test_history_engine_accepts_only_source_grounded_parameters() -> None:
    verified = verify_history_feature_spec(_history_spec())
    assert verified["auto_implementable"] is True
    assert verified["feature_engine_version"] == FEATURE_ENGINE_VERSION

    unsafe = deepcopy(_history_spec())
    unsafe["history_spec"]["parameter_provenance"] = {
        "source": "model_default",
        "segment_indexes": [2],
    }
    rejected = verify_history_feature_spec(unsafe)
    assert rejected["auto_implementable"] is False
    assert "history_parameters_not_source_grounded" in rejected["errors"]


def test_stateful_sequence_captures_boundary_and_requires_current_confirmation() -> None:
    assert evaluate_history_feature(_history_spec(), candles=_candles()) is True
    stale = _candles()
    stale[-1]["close"] = "97"
    assert evaluate_history_feature(_history_spec(), candles=stale) is False


def test_feature_builder_compiles_source_grounded_stateful_spec() -> None:
    candidate = {
        "id": "11111111-1111-1111-1111-111111111111",
        "research_source_id": "22222222-2222-2222-2222-222222222222",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "rule_spec": {
                "direction": "long",
                "entry_rules": [],
                "exit_rules": [],
                "required_features": ["sweep_reclaim"],
                "unresolved_rules": {
                    "entry_rules": [
                        {
                            "timeframe_minutes": 15,
                            "feature": "sweep_reclaim",
                            "operator": "eq",
                            "value": True,
                        }
                    ],
                    "exit_rules": [],
                },
                "feature_specs": [_history_spec()],
            },
        },
        "evidence": {
            "concepts": [
                {
                    "name": "sweep_reclaim",
                    "description": "Source-defined sweep then reclaim.",
                    "confidence": 0.9,
                }
            ]
        },
    }
    result = build_candidate_feature_resolution(candidate)
    rule_spec = result["candidate"]["genome"]["rule_spec"]
    assert result["ready_for_revalidation"] is True
    assert rule_spec["required_features"] == []
    assert "sweep_reclaim" in rule_spec["feature_adapters"]


def test_registered_strategy_executes_history_adapter() -> None:
    genome = {
        "lineage": "history-engine-test",
        "strategy_type": "research_rule_spec_v1",
        "trading_style": "day",
        "rule_spec": {
            "direction": "long",
            "entry_logic": "all",
            "exit_logic": "any",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "sweep_reclaim",
                    "operator": "eq",
                    "value": True,
                }
            ],
            "exit_rules": [],
            "feature_adapters": {"sweep_reclaim": _history_spec()},
        },
    }
    assert history_requirements_for_genome(genome)[15] >= 6
    signal = evaluate_registered_strategy(
        genome=genome,
        snapshots={15: {"close_price": "102", "candle_close": "102"}},
        current_price=Decimal("102"),
        feature_history={15: _candles()},
    )
    assert signal is not None
    assert signal.action == TradeAction.BUY
    assert signal.snapshot["entry_rules"][0]["feature_source"] == "feature_adapter"


def test_pattern_geometry_uses_source_grounded_slope_expression() -> None:
    spec = {
        "feature_key": "contracting_triangle",
        "mode": "pattern_geometry",
        "value_type": "boolean",
        "history_spec": {
            "lookback_bars": 5,
            "parameter_provenance": {
                "source": "source_evidence",
                "segment_indexes": [4],
            },
            "expression": {
                "op": "and",
                "args": [
                    {
                        "op": "lt",
                        "args": [
                            {"slope": {"field": "candle_high", "lookback": 5}},
                            {"const": 0},
                        ],
                    },
                    {
                        "op": "gt",
                        "args": [
                            {"slope": {"field": "candle_low", "lookback": 5}},
                            {"const": 0},
                        ],
                    },
                ],
            },
        },
    }
    candles = [
        {"open": "100", "high": "110", "low": "90", "close": "100"},
        {"open": "100", "high": "108", "low": "92", "close": "100"},
        {"open": "100", "high": "106", "low": "94", "close": "100"},
        {"open": "100", "high": "104", "low": "96", "close": "100"},
        {"open": "100", "high": "102", "low": "98", "close": "100"},
    ]
    assert evaluate_history_feature(spec, candles=candles) is True

def _trap_spec(
    *,
    feature_key: str,
    side: str,
) -> dict:
    if side == "bear":
        comparator = "lt"
        rolling_op = "min"
        rolling_field = "candle_low"
        reclaim_comparator = "gt"
        direction_comparator = "gt"
    else:
        comparator = "gt"
        rolling_op = "max"
        rolling_field = "candle_high"
        reclaim_comparator = "lt"
        direction_comparator = "lt"

    boundary = {
        "rolling": {
            "op": rolling_op,
            "field": rolling_field,
            "lookback": 3,
            "offset": 1,
        }
    }
    return {
        "feature_key": feature_key,
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": [
            "candle_open",
            rolling_field,
            "candle_close",
        ],
        "history_spec": {
            "lookback_bars": 6,
            "parameter_provenance": {
                "source": "source_evidence",
                "segment_indexes": [1],
            },
            "sequence": [
                {
                    "condition": {
                        "op": comparator,
                        "args": [
                            {"field": rolling_field},
                            boundary,
                        ],
                    },
                    "captures": {
                        "boundary": boundary,
                    },
                },
                {
                    "condition": {
                        "op": "and",
                        "args": [
                            {
                                "op": reclaim_comparator,
                                "args": [
                                    {"field": "candle_close"},
                                    {"capture": "boundary"},
                                ],
                            },
                            {
                                "op": direction_comparator,
                                "args": [
                                    {"field": "candle_close"},
                                    {"field": "candle_open"},
                                ],
                            },
                        ],
                    },
                },
            ],
        },
    }


def test_source_grounded_bear_and_bull_trap_sequences_execute_symmetrically() -> None:
    bear_candles = [
        {"open": "100", "high": "102", "low": "99", "close": "101"},
        {"open": "101", "high": "103", "low": "100", "close": "102"},
        {"open": "102", "high": "104", "low": "101", "close": "103"},
        {"open": "103", "high": "104", "low": "98", "close": "99"},
        {"open": "99", "high": "102", "low": "98.5", "close": "101"},
        {"open": "101", "high": "103", "low": "100", "close": "102"},
    ]
    bull_candles = [
        {"open": "100", "high": "101", "low": "99", "close": "100"},
        {"open": "100", "high": "102", "low": "99.5", "close": "101"},
        {"open": "101", "high": "103", "low": "100", "close": "102"},
        {"open": "102", "high": "104", "low": "101", "close": "103.5"},
        {"open": "103.5", "high": "103.7", "low": "101", "close": "102"},
        {"open": "102", "high": "102.5", "low": "99", "close": "100"},
    ]

    bear = _trap_spec(
        feature_key="bear_trap_reversal",
        side="bear",
    )
    bull = _trap_spec(
        feature_key="bull_trap_reversal",
        side="bull",
    )

    assert verify_history_feature_spec(bear)["auto_implementable"] is True
    assert verify_history_feature_spec(bull)["auto_implementable"] is True
    assert evaluate_history_feature(
        bear,
        candles=bear_candles,
    ) is True
    assert evaluate_history_feature(
        bull,
        candles=bull_candles,
    ) is True

    bear_without_reclaim = deepcopy(bear_candles)
    bear_without_reclaim[-1]["close"] = "98"
    assert evaluate_history_feature(
        bear,
        candles=bear_without_reclaim,
    ) is False

    bull_without_failure = deepcopy(bull_candles)
    bull_without_failure[-1]["close"] = "104"
    assert evaluate_history_feature(
        bull,
        candles=bull_without_failure,
    ) is False

