from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from typing import Any

from app.services.research_feature_engine import (
    FEATURE_ENGINE_VERSION,
    HISTORY_FEATURE_MODES,
    evaluate_history_feature,
    verify_history_feature_spec,
)
from app.services.research_rules import SUPPORTED_FEATURES

FEATURE_BUILDER_VERSION = "research-feature-builder-v1.4"
FEATURE_REGISTRY_VERSION = "research-feature-registry-v1"
FEATURE_DSL_VERSION = "feature-dsl-v1"

ALLOWED_DSL_OPS = {
    "and",
    "or",
    "not",
    "eq",
    "lt",
    "lte",
    "gt",
    "gte",
    "add",
    "sub",
    "mul",
    "div",
    "abs",
    "midpoint",
    "min",
    "max",
}

FEATURE_ALIASES = {
    "rsi14": "rsi_14",
    "rsi": "rsi_14",
    "macd_hist": "macd_histogram",
    "macd_histogram_value": "macd_histogram",
    "atr14": "atr_14",
    "vwap20": "vwap_20",
    "price": "close_price",
    "close": "close_price",
    "support": "nearest_support",
    "resistance": "nearest_resistance",
    "support_distance_pct": "nearest_support_distance_pct",
    "resistance_distance_pct": "nearest_resistance_distance_pct",
    "market_trend": "trend_direction",
    "trend": "trend_direction",
    "triangle_upper_boundary": "symmetrical_triangle_upper_boundary",
    "triangle_lower_boundary": "symmetrical_triangle_lower_boundary",
}

INFORMATIONAL_CONCEPTS = {
    "candlestick_chart",
    "japanese_candlestick",
    "japanese_candlestick_chart",
    "use_candlestick_chart",
    "use_japanese_candlesticks",
}

STATIC_DERIVED_SPECS: dict[str, dict[str, Any]] = {}
STATIC_PROPOSED_SPECS: dict[str, dict[str, Any]] = {
    "liquidity_sweep": {
        "feature_key": "liquidity_sweep",
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": [
            "candle_high",
            "candle_low",
            "candle_close",
            "previous_swing_high",
            "previous_swing_low",
        ],
        "required_context": [
            "sweep_reference",
            "reclaim_policy",
            "same_candle_or_multi_candle_definition",
        ],
        "rationale": (
            "Liquidity sweep semantics vary by source and must not be "
            "guessed by the resolver."
        ),
    },
    "bullish_liquidity_sweep": {
        "feature_key": "bullish_liquidity_sweep",
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": [
            "candle_low",
            "candle_close",
            "previous_swing_low",
        ],
        "required_context": [
            "sweep_reference",
            "reclaim_policy",
        ],
        "rationale": (
            "The source must define what qualifies as the sweep and reclaim."
        ),
    },
    "liquidity_sweep_reclaim": {
        "feature_key": "liquidity_sweep_reclaim",
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": [
            "candle_low",
            "candle_close",
            "previous_swing_low",
        ],
        "required_context": [
            "sweep_reference",
            "reclaim_policy",
            "maximum_reclaim_bars",
        ],
        "rationale": (
            "Reclaim timing must come from source semantics rather than a "
            "hard-coded guess."
        ),
    },
    "bear_trap_reversal": {
        "feature_key": "bear_trap_reversal",
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": [
            "candle_low",
            "candle_close",
            "candle_direction",
            "previous_swing_low",
        ],
        "required_context": [
            "breakdown_reference",
            "reclaim_policy",
            "reversal_confirmation",
        ],
        "rationale": (
            "Bear-trap semantics require source-defined breakdown and "
            "reversal confirmation."
        ),
    },
    "bull_trap_reversal": {
        "feature_key": "bull_trap_reversal",
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": [
            "candle_high",
            "candle_close",
            "candle_direction",
            "previous_swing_high",
        ],
        "required_context": [
            "breakout_reference",
            "failure_policy",
            "reversal_confirmation",
        ],
        "rationale": (
            "Bull-trap semantics require source-defined breakout failure "
            "and reversal confirmation."
        ),
    },
    "breakout_retest_confirmation": {
        "feature_key": "breakout_retest_confirmation",
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": [
            "candle_high",
            "candle_low",
            "candle_close",
            "nearest_resistance",
        ],
        "required_context": [
            "prior_breakout_state",
            "retest_tolerance",
            "confirmation_rule",
        ],
        "rationale": (
            "Requires a breakout on an earlier closed candle, a later retest, "
            "and a deterministic confirmation condition."
        ),
    },
    "settle_beyond_pattern": {
        "feature_key": "settle_beyond_pattern",
        "mode": "contextual_boundary",
        "value_type": "boolean",
        "primitive_features": ["candle_close"],
        "required_context": [
            "pattern_boundary",
            "boundary_side",
        ],
        "rationale": (
            "A close can only be classified as beyond a pattern after the "
            "pattern boundary is deterministically defined."
        ),
    },
    "symmetrical_triangle_upper_boundary": {
        "feature_key": "symmetrical_triangle_upper_boundary",
        "mode": "pattern_geometry",
        "value_type": "number",
        "primitive_features": [
            "swing_high",
            "previous_swing_high",
            "candle_close",
        ],
        "required_context": [
            "pivot_timestamps",
            "minimum_pivot_count",
            "line_fit_policy",
        ],
        "rationale": (
            "A triangle boundary is a time-dependent line through qualifying "
            "pivot highs, not a single snapshot value."
        ),
    },
    "symmetrical_triangle_lower_boundary": {
        "feature_key": "symmetrical_triangle_lower_boundary",
        "mode": "pattern_geometry",
        "value_type": "number",
        "primitive_features": [
            "swing_low",
            "previous_swing_low",
            "candle_close",
        ],
        "required_context": [
            "pivot_timestamps",
            "minimum_pivot_count",
            "line_fit_policy",
        ],
        "rationale": (
            "A triangle boundary is a time-dependent line through qualifying "
            "pivot lows, not a single snapshot value."
        ),
    },
    "symmetrical_triangle_midline": {
        "feature_key": "symmetrical_triangle_midline",
        "mode": "pattern_geometry",
        "value_type": "number",
        "primitive_features": [],
        "required_context": [
            "symmetrical_triangle_upper_boundary",
            "symmetrical_triangle_lower_boundary",
        ],
        "rationale": (
            "Midline depends on verified upper and lower triangle boundaries."
        ),
    },
    "narrowing_swing_highs_lows": {
        "feature_key": "narrowing_swing_highs_lows",
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": [
            "swing_high",
            "previous_swing_high",
            "swing_low",
            "previous_swing_low",
        ],
        "required_context": [
            "minimum_pivot_count",
            "convergence_policy",
        ],
        "rationale": (
            "Requires a sequence of pivots, not only the latest pair."
        ),
    },
    "false_breakout": {
        "feature_key": "false_breakout",
        "mode": "stateful_sequence",
        "value_type": "boolean",
        "primitive_features": [
            "candle_high",
            "candle_low",
            "candle_close",
        ],
        "required_context": [
            "breakout_boundary",
            "reclaim_window",
        ],
        "rationale": (
            "Requires a deterministic boundary and a later reclaim/failure "
            "sequence."
        ),
    },
}


def normalize_feature_key(value: Any) -> str:
    return re.sub(
        r"[^a-z0-9_]+",
        "_",
        str(value or "")
        .strip()
        .lower()
        .replace("-", "_"),
    ).strip("_")


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _numeric(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def _validate_expression(
    node: Any,
    *,
    depth: int = 0,
) -> tuple[set[str], list[str], bool]:
    if depth > 12:
        return set(), ["expression_depth_exceeded"], False
    if not isinstance(node, dict):
        return set(), ["expression_node_must_be_object"], False

    if "field" in node:
        if set(node) != {"field"}:
            return set(), ["field_node_has_extra_keys"], False
        field = normalize_feature_key(node.get("field"))
        if not field:
            return set(), ["empty_field_reference"], False
        if field not in SUPPORTED_FEATURES:
            return {field}, [f"unsupported_field:{field}"], False
        return {field}, [], False

    if "const" in node:
        if set(node) != {"const"}:
            return set(), ["const_node_has_extra_keys"], False
        value = node.get("const")
        if not isinstance(
            value,
            (str, int, float, bool),
        ) and value is not None:
            return set(), ["unsupported_constant_type"], False
        uses_numeric = (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
        )
        return set(), [], uses_numeric

    op = str(node.get("op") or "").strip().lower()
    args = node.get("args")
    if op not in ALLOWED_DSL_OPS:
        return set(), [f"unsupported_op:{op or 'missing'}"], False
    if not isinstance(args, list):
        return set(), ["expression_args_must_be_list"], False

    arity_errors: list[str] = []
    if op in {"not", "abs"} and len(args) != 1:
        arity_errors.append(f"invalid_arity:{op}")
    elif op in {
        "eq",
        "lt",
        "lte",
        "gt",
        "gte",
        "add",
        "sub",
        "mul",
        "div",
        "midpoint",
    } and len(args) != 2:
        arity_errors.append(f"invalid_arity:{op}")
    elif op in {"and", "or", "min", "max"} and len(args) < 2:
        arity_errors.append(f"invalid_arity:{op}")

    refs: set[str] = set()
    errors = list(arity_errors)
    uses_numeric = False
    for arg in args:
        child_refs, child_errors, child_numeric = _validate_expression(
            arg,
            depth=depth + 1,
        )
        refs.update(child_refs)
        errors.extend(child_errors)
        uses_numeric = uses_numeric or child_numeric

    return refs, errors, uses_numeric


def verify_feature_spec(
    raw_spec: dict[str, Any],
) -> dict[str, Any]:
    feature_key = normalize_feature_key(
        raw_spec.get("feature_key")
        or raw_spec.get("feature")
    )
    mode = str(
        raw_spec.get("mode")
        or raw_spec.get("kind")
        or "unimplemented_concept"
    ).strip().lower()
    value_type = str(
        raw_spec.get("value_type") or "boolean"
    ).strip().lower()
    expression = raw_spec.get("expression")

    refs: set[str] = set()
    errors: list[str] = []
    uses_numeric_constants = False
    history_verification: dict[str, Any] = {}

    if not feature_key:
        errors.append("missing_feature_key")
    if value_type not in {"boolean", "number", "string"}:
        errors.append("unsupported_value_type")

    if mode == "derived_expression":
        refs, expression_errors, uses_numeric_constants = (
            _validate_expression(expression)
        )
        errors.extend(expression_errors)
    elif mode in HISTORY_FEATURE_MODES:
        history_verification = verify_history_feature_spec(
            raw_spec
        )
        errors.extend(
            history_verification.get("errors")
            or []
        )
    elif expression is not None:
        errors.append(
            "non_expression_mode_must_not_define_expression"
        )

    declared_primitives = {
        normalize_feature_key(value)
        for value in (
            raw_spec.get("primitive_features")
            or []
        )
        if normalize_feature_key(value)
    }
    if declared_primitives:
        unknown_declared = declared_primitives - SUPPORTED_FEATURES
        errors.extend(
            f"unsupported_declared_primitive:{value}"
            for value in sorted(unknown_declared)
        )
        if mode == "derived_expression" and refs != declared_primitives:
            errors.append(
                "primitive_features_do_not_match_expression"
            )

    auto_implementable = (
        (
            mode == "derived_expression"
            and not errors
            and not uses_numeric_constants
        )
        or (
            mode in HISTORY_FEATURE_MODES
            and not errors
            and bool(
                history_verification.get(
                    "auto_implementable"
                )
            )
        )
    )

    normalized = {
        "feature_key": feature_key,
        "feature_version": FEATURE_REGISTRY_VERSION,
        "dsl_version": FEATURE_DSL_VERSION,
        "feature_engine_version": (
            FEATURE_ENGINE_VERSION
            if mode in HISTORY_FEATURE_MODES
            else None
        ),
        "mode": mode,
        "value_type": value_type,
        "primitive_features": sorted(
            refs or declared_primitives
        ),
        "expression": (
            expression
            if mode == "derived_expression"
            else None
        ),
        "history_spec": (
            raw_spec.get("history_spec")
            if (
                mode in HISTORY_FEATURE_MODES
                and isinstance(
                    raw_spec.get("history_spec"),
                    dict,
                )
            )
            else None
        ),
        "required_context": [
            str(value)[:200]
            for value in (
                raw_spec.get("required_context")
                or []
            )
            if str(value).strip()
        ],
        "rationale": str(
            raw_spec.get("rationale") or ""
        )[:2000],
        "limitations": [
            str(value)[:500]
            for value in (
                raw_spec.get("limitations")
                or []
            )
            if str(value).strip()
        ][:20],
        "verification": {
            "verifier": FEATURE_DSL_VERSION,
            "structural_valid": not errors,
            "errors": errors,
            "uses_numeric_constants": (
                uses_numeric_constants
            ),
            "arbitrary_code_allowed": False,
            "auto_implementable": auto_implementable,
            "history": history_verification,
        },
    }
    normalized["fingerprint"] = _fingerprint(
        {
            key: value
            for key, value in normalized.items()
            if key != "fingerprint"
        }
    )
    return normalized


def _eq(left: Any, right: Any) -> bool:
    left_number = _numeric(left)
    right_number = _numeric(right)
    if left_number is not None and right_number is not None:
        return left_number == right_number
    return left == right


def _ordered_compare(
    left: Any,
    right: Any,
    op: str,
) -> bool | None:
    left_number = _numeric(left)
    right_number = _numeric(right)
    if left_number is None or right_number is None:
        return None
    if op == "lt":
        return left_number < right_number
    if op == "lte":
        return left_number <= right_number
    if op == "gt":
        return left_number > right_number
    return left_number >= right_number


def evaluate_feature_expression(
    expression: Any,
    *,
    snapshot: dict[str, Any],
) -> Any:
    if not isinstance(expression, dict):
        return None
    if "field" in expression:
        field = normalize_feature_key(
            expression.get("field")
        )
        return snapshot.get(field)
    if "const" in expression:
        return expression.get("const")

    op = str(
        expression.get("op") or ""
    ).strip().lower()
    args = expression.get("args")
    if op not in ALLOWED_DSL_OPS or not isinstance(args, list):
        return None

    values = [
        evaluate_feature_expression(
            arg,
            snapshot=snapshot,
        )
        for arg in args
    ]

    if op == "not":
        return (
            None
            if len(values) != 1 or values[0] is None
            else not bool(values[0])
        )
    if op == "and":
        if any(value is False for value in values):
            return False
        if any(value is None for value in values):
            return None
        return all(bool(value) for value in values)
    if op == "or":
        if any(value is True for value in values):
            return True
        if any(value is None for value in values):
            return None
        return any(bool(value) for value in values)
    if op == "eq":
        if len(values) != 2 or any(
            value is None for value in values
        ):
            return None
        return _eq(values[0], values[1])
    if op in {"lt", "lte", "gt", "gte"}:
        if len(values) != 2 or any(
            value is None for value in values
        ):
            return None
        return _ordered_compare(
            values[0],
            values[1],
            op,
        )

    numbers = [
        _numeric(value)
        for value in values
    ]
    if any(value is None for value in numbers):
        return None
    numeric_values = [
        value
        for value in numbers
        if value is not None
    ]
    if op == "abs" and len(numeric_values) == 1:
        return abs(numeric_values[0])
    if op == "add" and len(numeric_values) == 2:
        return numeric_values[0] + numeric_values[1]
    if op == "sub" and len(numeric_values) == 2:
        return numeric_values[0] - numeric_values[1]
    if op == "mul" and len(numeric_values) == 2:
        return numeric_values[0] * numeric_values[1]
    if op == "div" and len(numeric_values) == 2:
        if numeric_values[1] == 0:
            return None
        return numeric_values[0] / numeric_values[1]
    if op == "midpoint" and len(numeric_values) == 2:
        return (
            numeric_values[0] + numeric_values[1]
        ) / Decimal("2")
    if op == "min" and numeric_values:
        return min(numeric_values)
    if op == "max" and numeric_values:
        return max(numeric_values)
    return None


def evaluate_feature_adapter(
    *,
    snapshot: dict[str, Any],
    feature: str,
    adapters: dict[str, Any] | None,
    history: list[dict[str, Any]] | None = None,
) -> Any:
    key = normalize_feature_key(feature)
    if key in snapshot:
        return snapshot.get(key)
    if not isinstance(adapters, dict):
        return None
    raw = adapters.get(key)
    if not isinstance(raw, dict):
        return None
    spec = verify_feature_spec(raw)
    verification = spec.get("verification") or {}
    if not verification.get("auto_implementable"):
        return None
    if str(spec.get("mode") or "") in HISTORY_FEATURE_MODES:
        return evaluate_history_feature(
            spec,
            candles=history,
        )
    return evaluate_feature_expression(
        spec.get("expression"),
        snapshot=snapshot,
    )


def feature_registry_fingerprint(
    rows: list[dict[str, Any]] | None,
) -> str:
    normalized = [
        {
            "feature_key": normalize_feature_key(
                row.get("feature_key")
            ),
            "feature_version": str(
                row.get("feature_version") or ""
            ),
            "feature_kind": str(
                row.get("feature_kind") or ""
            ),
            "status": str(
                row.get("status") or ""
            ),
            "fingerprint": str(
                row.get("fingerprint") or ""
            ),
        }
        for row in rows or []
        if isinstance(row, dict)
        and str(row.get("status") or "").lower()
        == "verified"
        and normalize_feature_key(
            row.get("feature_key")
        )
    ]
    normalized.sort(
        key=lambda item: (
            item["feature_key"],
            item["feature_version"],
            item["fingerprint"],
        )
    )
    return _fingerprint(
        {
            "feature_engine_version": FEATURE_ENGINE_VERSION,
            "features": normalized,
        }
    )


def _registered_feature_index(
    rows: list[dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    output: dict[str, dict[str, Any]] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        if str(
            row.get("status") or ""
        ).lower() != "verified":
            continue
        key = normalize_feature_key(
            row.get("feature_key")
        )
        if not key:
            continue
        output[key] = row
    return output


def _resolution(
    *,
    raw_feature: str,
    proposed_specs: dict[str, dict[str, Any]],
    registered_features: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    normalized = normalize_feature_key(raw_feature)
    if normalized in SUPPORTED_FEATURES:
        return {
            "feature_key": normalized,
            "original_feature": raw_feature,
            "status": "resolved_existing",
            "kind": "native",
            "canonical_feature": normalized,
            "reason": "native_feature",
        }

    alias = FEATURE_ALIASES.get(normalized)
    if alias:
        if alias in SUPPORTED_FEATURES:
            return {
                "feature_key": normalized,
                "original_feature": raw_feature,
                "status": "resolved_existing",
                "kind": "alias",
                "canonical_feature": alias,
                "reason": "canonical_alias",
            }

        generated = proposed_specs.get(normalized)
        if generated is not None:
            generated = {
                **generated,
                "feature_key": alias,
            }
            spec = verify_feature_spec(generated)
            auto = bool(
                (spec.get("verification") or {}).get(
                    "auto_implementable"
                )
            )
            return {
                "feature_key": normalized,
                "original_feature": raw_feature,
                "status": (
                    "resolved_derived"
                    if auto
                    else "reextract_required"
                ),
                "kind": (
                    "derived"
                    if auto
                    else "proposed"
                ),
                "canonical_feature": alias,
                "spec": spec,
                "reason": (
                    "verified_generated_feature_spec"
                    if auto
                    else (
                        "feature_engine_v2_requires_"
                        "source_grounded_history_spec"
                    )
                ),
            }

        canonical_proposed = STATIC_PROPOSED_SPECS.get(
            alias
        )
        if canonical_proposed is not None:
            spec = verify_feature_spec(
                {
                    **canonical_proposed,
                    "feature_key": alias,
                }
            )
            return {
                "feature_key": normalized,
                "original_feature": raw_feature,
                "status": "reextract_required",
                "kind": "proposed",
                "canonical_feature": alias,
                "spec": spec,
                "reason": (
                    "feature_engine_v2_requires_"
                    "source_grounded_history_spec"
                ),
            }

    registered = registered_features.get(
        normalized
    )
    if registered is not None:
        kind = str(
            registered.get("feature_kind")
            or ""
        ).lower()
        spec = (
            registered.get("spec")
            if isinstance(
                registered.get("spec"),
                dict,
            )
            else {}
        )
        if kind == "alias":
            canonical = normalize_feature_key(
                spec.get("canonical_feature")
            )
            if canonical in SUPPORTED_FEATURES:
                return {
                    "feature_key": normalized,
                    "original_feature": raw_feature,
                    "status": "resolved_existing",
                    "kind": "alias",
                    "canonical_feature": canonical,
                    "reason": "verified_registry_alias",
                }
        if kind == "informational":
            return {
                "feature_key": normalized,
                "original_feature": raw_feature,
                "status": "informational",
                "kind": "informational",
                "reason": "verified_registry_informational",
            }
        if kind == "derived":
            verified_spec = verify_feature_spec(
                spec
            )
            if bool(
                (
                    verified_spec.get(
                        "verification"
                    )
                    or {}
                ).get(
                    "auto_implementable"
                )
            ):
                return {
                    "feature_key": normalized,
                    "original_feature": raw_feature,
                    "status": "resolved_derived",
                    "kind": "derived",
                    "canonical_feature": normalized,
                    "spec": verified_spec,
                    "reason": "verified_registry_feature",
                }

    if normalized in INFORMATIONAL_CONCEPTS:
        return {
            "feature_key": normalized,
            "original_feature": raw_feature,
            "status": "informational",
            "kind": "informational",
            "reason": "source_instruction_not_executable_feature",
        }

    static_derived = STATIC_DERIVED_SPECS.get(
        normalized
    )
    if static_derived is not None:
        spec = verify_feature_spec(
            static_derived
        )
        return {
            "feature_key": normalized,
            "original_feature": raw_feature,
            "status": (
                "resolved_derived"
                if (
                    spec.get("verification") or {}
                ).get("auto_implementable")
                else "spec_ready"
            ),
            "kind": "derived",
            "canonical_feature": normalized,
            "spec": spec,
            "reason": "verified_static_feature_spec",
        }

    proposed = proposed_specs.get(normalized)
    if proposed is not None:
        spec = verify_feature_spec(proposed)
        auto = bool(
            (spec.get("verification") or {}).get(
                "auto_implementable"
            )
        )
        requires_reextract = (
            str(spec.get("mode") or "")
            in HISTORY_FEATURE_MODES
            and not auto
        )
        return {
            "feature_key": normalized,
            "original_feature": raw_feature,
            "status": (
                "resolved_derived"
                if auto
                else (
                    "reextract_required"
                    if requires_reextract
                    else "spec_ready"
                )
            ),
            "kind": (
                "derived"
                if auto
                else "proposed"
            ),
            "canonical_feature": normalized,
            "spec": spec,
            "reason": (
                "verified_generated_feature_spec"
                if auto
                else (
                    "feature_engine_v2_requires_source_grounded_history_spec"
                    if requires_reextract
                    else "generated_spec_requires_engine_support"
                )
            ),
        }

    static_proposed = STATIC_PROPOSED_SPECS.get(
        normalized
    )
    if static_proposed is not None:
        spec = verify_feature_spec(
            static_proposed
        )
        return {
            "feature_key": normalized,
            "original_feature": raw_feature,
            "status": "reextract_required",
            "kind": "proposed",
            "canonical_feature": normalized,
            "spec": spec,
            "reason": (
                "feature_engine_v2_requires_source_grounded_history_spec"
            ),
        }

    spec = verify_feature_spec(
        {
            "feature_key": normalized,
            "mode": "unimplemented_concept",
            "value_type": "boolean",
            "rationale": (
                "Concept preserved from source evidence; deterministic "
                "semantics have not been verified yet."
            ),
        }
    )
    return {
        "feature_key": normalized,
        "original_feature": raw_feature,
        "status": "spec_ready",
        "kind": "proposed",
        "canonical_feature": normalized,
        "spec": spec,
        "reason": "deterministic_semantics_not_yet_verified",
    }


def _spec_index(
    rule_spec: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    output: dict[str, dict[str, Any]] = {}
    for raw in (
        rule_spec.get("feature_specs")
        or []
    ):
        if not isinstance(raw, dict):
            continue
        key = normalize_feature_key(
            raw.get("feature_key")
            or raw.get("feature")
        )
        if key:
            output[key] = raw
    return output


def _concept_index(
    evidence: dict[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    output: dict[str, list[dict[str, Any]]] = {}
    for raw in (
        evidence.get("concepts")
        or []
    ):
        if not isinstance(raw, dict):
            continue
        key = normalize_feature_key(
            raw.get("name")
        )
        if not key:
            continue
        output.setdefault(key, []).append(
            {
                "name": str(
                    raw.get("name") or ""
                ),
                "description": str(
                    raw.get("description") or ""
                )[:1000],
                "confidence": raw.get(
                    "confidence"
                ),
            }
        )
    return output


def _append_rule_once(
    target: list[dict[str, Any]],
    rule: dict[str, Any],
) -> None:
    signature = _fingerprint(rule)
    existing = {
        _fingerprint(item)
        for item in target
        if isinstance(item, dict)
    }
    if signature not in existing:
        target.append(rule)


def _registry_entry(
    resolution: dict[str, Any],
) -> dict[str, Any]:
    feature_key = str(
        resolution["feature_key"]
    )
    kind = str(
        resolution.get("kind")
        or "proposed"
    )
    spec = resolution.get("spec")
    if not isinstance(spec, dict):
        spec = {
            "feature_key": feature_key,
            "feature_version": (
                FEATURE_REGISTRY_VERSION
            ),
            "mode": kind,
            "canonical_feature": (
                resolution.get(
                    "canonical_feature"
                )
            ),
        }
    status = (
        "verified"
        if resolution.get("status")
        in {
            "resolved_existing",
            "resolved_derived",
            "informational",
        }
        else "proposed"
    )
    fingerprint = _fingerprint(
        {
            "feature_key": feature_key,
            "kind": kind,
            "status": status,
            "spec": spec,
        }
    )
    return {
        "feature_key": feature_key,
        "feature_version": (
            FEATURE_REGISTRY_VERSION
        ),
        "feature_kind": kind,
        "status": status,
        "spec": spec,
        "verification": (
            spec.get("verification")
            if isinstance(spec, dict)
            else {}
        )
        or {},
        "fingerprint": fingerprint,
    }


def native_feature_registry_entries() -> list[dict[str, Any]]:
    return [
        {
            "feature_key": feature,
            "feature_version": (
                FEATURE_REGISTRY_VERSION
            ),
            "feature_kind": "native",
            "status": "verified",
            "spec": {
                "feature_key": feature,
                "feature_version": (
                    FEATURE_REGISTRY_VERSION
                ),
                "mode": "native_snapshot",
                "source_schema": "price-action-v1",
            },
            "verification": {
                "verifier": FEATURE_DSL_VERSION,
                "structural_valid": True,
                "arbitrary_code_allowed": False,
                "auto_implementable": True,
            },
            "fingerprint": _fingerprint(
                {
                    "feature": feature,
                    "source_schema": "price-action-v1",
                }
            ),
        }
        for feature in sorted(
            SUPPORTED_FEATURES
        )
    ]


def build_candidate_feature_resolution(
    candidate: dict[str, Any],
    *,
    registry_entries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    updated = deepcopy(candidate)
    registered_features = (
        _registered_feature_index(
            registry_entries
        )
    )
    registry_fingerprint = (
        feature_registry_fingerprint(
            registry_entries
        )
    )
    genome = (
        updated.get("genome")
        if isinstance(
            updated.get("genome"),
            dict,
        )
        else {}
    )
    rule_spec = (
        genome.get("rule_spec")
        if isinstance(
            genome.get("rule_spec"),
            dict,
        )
        else {}
    )
    evidence = (
        updated.get("evidence")
        if isinstance(
            updated.get("evidence"),
            dict,
        )
        else {}
    )

    required_raw = [
        str(value).strip()
        for value in (
            rule_spec.get(
                "required_features"
            )
            or []
        )
        if str(value).strip()
    ]
    required = list(
        dict.fromkeys(
            normalize_feature_key(value)
            for value in required_raw
            if normalize_feature_key(value)
        )
    )
    proposed_specs = _spec_index(
        rule_spec
    )
    concept_index = _concept_index(
        evidence
    )

    resolutions: dict[
        str,
        dict[str, Any],
    ] = {}
    for raw in required_raw:
        key = normalize_feature_key(raw)
        if not key or key in resolutions:
            continue
        resolved = _resolution(
            raw_feature=raw,
            proposed_specs=proposed_specs,
            registered_features=registered_features,
        )
        resolved["source_evidence"] = (
            concept_index.get(key) or []
        )
        resolved["resolved_rule_count"] = 0
        resolutions[key] = resolved

    entry_rules = [
        deepcopy(rule)
        for rule in (
            rule_spec.get("entry_rules")
            or []
        )
        if isinstance(rule, dict)
    ]
    exit_rules = [
        deepcopy(rule)
        for rule in (
            rule_spec.get("exit_rules")
            or []
        )
        if isinstance(rule, dict)
    ]
    adapters = deepcopy(
        rule_spec.get("feature_adapters")
        if isinstance(
            rule_spec.get(
                "feature_adapters"
            ),
            dict,
        )
        else {}
    )

    unresolved = (
        rule_spec.get("unresolved_rules")
        if isinstance(
            rule_spec.get(
                "unresolved_rules"
            ),
            dict,
        )
        else {}
    )
    remaining_unresolved: dict[
        str,
        list[dict[str, Any]],
    ] = {
        "entry_rules": [],
        "exit_rules": [],
    }

    unresolved_count_by_feature: dict[
        str,
        int,
    ] = {}
    for side in (
        "entry_rules",
        "exit_rules",
    ):
        for raw_rule in (
            unresolved.get(side)
            or []
        ):
            if not isinstance(raw_rule, dict):
                continue
            feature_key = normalize_feature_key(
                raw_rule.get("feature")
            )
            if not feature_key:
                continue
            unresolved_count_by_feature[
                feature_key
            ] = (
                unresolved_count_by_feature.get(
                    feature_key,
                    0,
                )
                + 1
            )
            resolution = resolutions.get(
                feature_key
            )
            if resolution is None:
                resolution = _resolution(
                    raw_feature=feature_key,
                    proposed_specs=proposed_specs,
                    registered_features=registered_features,
                )
                resolution[
                    "source_evidence"
                ] = concept_index.get(
                    feature_key
                ) or []
                resolution[
                    "resolved_rule_count"
                ] = 0
                resolutions[
                    feature_key
                ] = resolution

            status = str(
                resolution.get("status")
                or ""
            )
            compiled_feature: str | None = None
            if status == "resolved_existing":
                compiled_feature = str(
                    resolution.get(
                        "canonical_feature"
                    )
                    or feature_key
                )
            elif status == "resolved_derived":
                spec = resolution.get("spec")
                if isinstance(spec, dict):
                    compiled_feature = str(
                        resolution.get(
                            "canonical_feature"
                        )
                        or feature_key
                    )
                    adapters[
                        compiled_feature
                    ] = {
                        **spec,
                        "feature_key": (
                            compiled_feature
                        ),
                    }

            if compiled_feature is None:
                remaining_unresolved[
                    side
                ].append(
                    deepcopy(raw_rule)
                )
                continue

            compiled = deepcopy(
                raw_rule
            )
            compiled["feature"] = (
                compiled_feature
            )
            target = (
                entry_rules
                if side == "entry_rules"
                else exit_rules
            )
            _append_rule_once(
                target,
                compiled,
            )
            resolution[
                "resolved_rule_count"
            ] = int(
                resolution.get(
                    "resolved_rule_count"
                )
                or 0
            ) + 1

    rule_features = {
        normalize_feature_key(
            rule.get("feature")
        )
        for rule in [
            *entry_rules,
            *exit_rules,
        ]
        if isinstance(rule, dict)
    }

    remaining_required: list[str] = []
    for key in required:
        resolution = resolutions.get(
            key
        )
        if resolution is None:
            remaining_required.append(
                key
            )
            continue
        status = str(
            resolution.get("status")
            or ""
        )
        unresolved_count = int(
            unresolved_count_by_feature.get(
                key,
                0,
            )
        )
        resolved_rule_count = int(
            resolution.get(
                "resolved_rule_count"
            )
            or 0
        )
        canonical = normalize_feature_key(
            resolution.get(
                "canonical_feature"
            )
            or key
        )

        resolved = False
        if (
            status == "informational"
            and unresolved_count == 0
        ):
            resolved = True
        elif status in {
            "resolved_existing",
            "resolved_derived",
        }:
            if (
                unresolved_count > 0
                and resolved_rule_count
                == unresolved_count
            ):
                resolved = True
            elif (
                unresolved_count == 0
                and (
                    canonical in rule_features
                    or key in rule_features
                )
            ):
                resolved = True

        if not resolved:
            if status in {
                "resolved_existing",
                "resolved_derived",
            }:
                resolution[
                    "status"
                ] = "reextract_required"
                resolution[
                    "reason"
                ] = (
                    "feature_support_exists_but_original_rule_definition_"
                    "was_not_preserved"
                )
            remaining_required.append(
                key
            )

    normalized_resolutions = [
        resolutions[key]
        for key in sorted(
            resolutions
        )
    ]

    builder_status = (
        "ready_for_revalidation"
        if (
            not remaining_required
            and not any(
                remaining_unresolved.values()
            )
            and bool(entry_rules)
        )
        else "needs_feature_support"
    )
    if (
        not remaining_required
        and not any(
            remaining_unresolved.values()
        )
        and not entry_rules
    ):
        builder_status = (
            "blocked_missing_entry_rules"
        )

    rule_spec = {
        **rule_spec,
        "entry_rules": entry_rules,
        "exit_rules": exit_rules,
        "required_features": (
            remaining_required
        ),
        "unresolved_rules": (
            remaining_unresolved
        ),
        "feature_adapters": adapters,
        "feature_builder_version": (
            FEATURE_BUILDER_VERSION
        ),
        "feature_registry_version": (
            FEATURE_REGISTRY_VERSION
        ),
    }
    genome = {
        **genome,
        "rule_spec": rule_spec,
    }

    builder_summary = {
        "builder_version": (
            FEATURE_BUILDER_VERSION
        ),
        "registry_version": (
            FEATURE_REGISTRY_VERSION
        ),
        "registry_fingerprint": (
            registry_fingerprint
        ),
        "dsl_version": FEATURE_DSL_VERSION,
        "status": builder_status,
        "required_features_before": (
            required
        ),
        "required_features_remaining": (
            remaining_required
        ),
        "unresolved_rule_count": sum(
            len(value)
            for value in (
                remaining_unresolved.values()
            )
        ),
        "resolved_adapter_count": len(
            adapters
        ),
        "resolutions": (
            normalized_resolutions
        ),
        "automatic_revalidation": (
            builder_status
            == "ready_for_revalidation"
        ),
        "arbitrary_code_generation": False,
        "paper_execution_authority": False,
        "live_execution_authority": False,
    }

    deterministic = (
        evidence.get(
            "deterministic_testability"
        )
        if isinstance(
            evidence.get(
                "deterministic_testability"
            ),
            dict,
        )
        else {}
    )
    evidence = {
        **evidence,
        "feature_builder": builder_summary,
        "deterministic_testability": {
            **deterministic,
            "feature_complete": (
                not remaining_required
            ),
            "eligible_for_rule_adapter": (
                builder_status
                == "ready_for_revalidation"
            ),
            "missing_features": (
                remaining_required
            ),
            "compiler_state": (
                "ready_for_rule_adapter"
                if (
                    builder_status
                    == "ready_for_revalidation"
                )
                else "blocked"
            ),
        },
    }

    updated["genome"] = genome
    updated["evidence"] = evidence

    registry_entries = [
        _registry_entry(
            resolution
        )
        for resolution in (
            normalized_resolutions
        )
    ]

    return {
        "candidate": updated,
        "summary": builder_summary,
        "resolutions": (
            normalized_resolutions
        ),
        "registry_entries": (
            registry_entries
        ),
        "ready_for_revalidation": (
            builder_status
            == "ready_for_revalidation"
        ),
    }
