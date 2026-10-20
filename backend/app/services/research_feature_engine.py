from __future__ import annotations

from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any

from app.services.quant import (
    QUANT_RESEARCH_FEATURE_WARMUPS,
    quant_research_feature_series,
)
from app.services.research_rules import SUPPORTED_FEATURES

FEATURE_ENGINE_VERSION = "research-feature-engine-v2"
HISTORY_SPEC_VERSION = "history-feature-v1"
HISTORY_FEATURE_MODES = {
    "stateful_sequence",
    "pattern_geometry",
    "contextual_boundary",
}
MAX_HISTORY_BARS = 512
MAX_SEQUENCE_STEPS = 4
MAX_EXPRESSION_DEPTH = 12

_RAW_FIELD_ALIASES = {
    "open": "open",
    "high": "high",
    "low": "low",
    "close": "close",
    "candle_open": "open",
    "candle_high": "high",
    "candle_low": "low",
    "candle_close": "close",
}
_ALLOWED_OPS = {
    "and", "or", "not", "eq", "lt", "lte", "gt", "gte",
    "add", "sub", "mul", "div", "abs", "midpoint", "min", "max",
}
_ALLOWED_ROLLING = {"min", "max", "mean"}


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(str(value))
        return number if number.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _int_between(value: Any, *, minimum: int, maximum: int) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if minimum <= parsed <= maximum else None


def _source_grounded_parameters(history_spec: dict[str, Any]) -> bool:
    provenance = history_spec.get("parameter_provenance")
    if not isinstance(provenance, dict):
        return False
    source = str(provenance.get("source") or "")
    if source == "source_evidence":
        indexes = provenance.get("segment_indexes")
        return isinstance(indexes, list) and any(
            isinstance(value, int) and value >= 0 for value in indexes
        )
    if source == "system_hypothesis":
        # An untested research hypothesis is not source evidence.
        # PAPER activation independently rejects this provenance.
        return (
            history_spec.get("research_only") is True
            and isinstance(provenance.get("hypothesis_id"), str)
            and bool(provenance["hypothesis_id"].strip())
            and isinstance(provenance.get("rationale"), str)
            and len(provenance["rationale"].strip()) >= 12
            and provenance.get("execution_authority") is False
            and not provenance.get("segment_indexes")
        )
    return False


def _feature_values(
    candles: list[dict[str, Any]],
    feature: str,
    start: int,
    end: int,
) -> list[Decimal | None]:
    """Read numeric closed-candle features, never mixing input provenances."""
    if start < 0 or end > len(candles) or end <= start:
        return [None]
    selected = candles[start:end]
    if all(feature in candle for candle in selected):
        return [_number(candle[feature]) for candle in selected]
    if any(feature in candle for candle in selected):
        return [None]
    # The same Quant computations feed snapshots and research history.
    series = quant_research_feature_series(candles[:end], feature)
    if series is None:
        return [None]
    return [_number(v) for v in series[start:end]]


def _history_numeric_values(
    candles: list[dict[str, Any]],
    *,
    field: str,
    feature: str,
    start: int,
    end: int,
) -> list[Decimal | None]:
    if feature:
        return _feature_values(candles, feature, start, end)
    if start < 0 or end > len(candles) or end <= start:
        return [None]
    return [_number(_raw_value(row, field)) for row in candles[start:end]]


def _numeric_reference_errors(
    *,
    field: str,
    feature: str,
    context: str,
) -> list[str]:
    if bool(field) == bool(feature):
        return [f"history_{context}_requires_field_xor_feature"]
    if field and field not in _RAW_FIELD_ALIASES:
        return [f"unsupported_history_field:{field}"]
    if feature and feature not in SUPPORTED_FEATURES:
        return [f"unsupported_history_feature:{feature}"]
    return []


def _validate_node(
    node: Any,
    *,
    depth: int = 0,
    captures: set[str] | None = None,
) -> tuple[list[str], int]:
    captures = captures or set()
    if depth > MAX_EXPRESSION_DEPTH:
        return ["history_expression_depth_exceeded"], 0
    if not isinstance(node, dict):
        return ["history_expression_node_must_be_object"], 0

    if "field" in node:
        if set(node) != {"field"}:
            return ["history_field_node_has_extra_keys"], 0
        field = str(node.get("field") or "").strip().lower()
        return (
            [] if field in _RAW_FIELD_ALIASES
            else [f"unsupported_history_field:{field or 'missing'}"],
            0,
        )

    if "feature" in node:
        if set(node) != {"feature"}:
            return ["history_feature_node_has_extra_keys"], 0
        feature = str(node.get("feature") or "").strip().lower()
        if feature not in SUPPORTED_FEATURES:
            return [f"unsupported_history_feature:{feature or 'missing'}"], 0
        return [], QUANT_RESEARCH_FEATURE_WARMUPS.get(feature, 1)

    if "const" in node:
        if set(node) != {"const"}:
            return ["history_const_node_has_extra_keys"], 0
        value = node.get("const")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return (
                [] if Decimal(str(value)) == Decimal("0")
                else ["history_numeric_constant_not_zero"],
                0,
            )
        if not isinstance(value, (str, bool, type(None))):
            return ["unsupported_history_constant_type"], 0
        return [], 0

    if "capture" in node:
        if set(node) != {"capture"}:
            return ["history_capture_node_has_extra_keys"], 0
        name = str(node.get("capture") or "").strip()
        return (
            [] if name and name in captures
            else [f"unknown_history_capture:{name or 'missing'}"],
            0,
        )

    if "lag" in node:
        if set(node) != {"lag"} or not isinstance(node["lag"], dict):
            return ["invalid_history_lag"], 0
        raw = node["lag"]
        field = str(raw.get("field") or "").strip().lower()
        bars = _int_between(raw.get("bars"), minimum=1, maximum=MAX_HISTORY_BARS)
        errors = []
        feature = str(raw.get("feature") or "").strip().lower()
        errors.extend(_numeric_reference_errors(
            field=field, feature=feature, context="lag",
        ))
        if bars is None:
            errors.append("invalid_history_lag_bars")
        required = (bars or 0) + (QUANT_RESEARCH_FEATURE_WARMUPS.get(feature, 1) if feature else 0)
        if required > MAX_HISTORY_BARS:
            errors.append("history_required_bars_exceeded")
        return errors, required

    if "rolling" in node:
        if set(node) != {"rolling"} or not isinstance(node["rolling"], dict):
            return ["invalid_history_rolling"], 0
        raw = node["rolling"]
        op = str(raw.get("op") or "").strip().lower()
        field = str(raw.get("field") or "").strip().lower()
        feature = str(raw.get("feature") or "").strip().lower()
        lookback = _int_between(
            raw.get("lookback"), minimum=2, maximum=MAX_HISTORY_BARS
        )
        offset = _int_between(
            raw.get("offset", 1), minimum=0, maximum=MAX_HISTORY_BARS
        )
        errors = []
        if op not in _ALLOWED_ROLLING:
            errors.append(f"unsupported_history_rolling_op:{op or 'missing'}")
        errors.extend(_numeric_reference_errors(
            field=field, feature=feature, context="rolling",
        ))
        if lookback is None:
            errors.append("invalid_history_rolling_lookback")
        if offset is None:
            errors.append("invalid_history_rolling_offset")
        required = (lookback or 0) + (offset or 0)
        if feature:
            required += QUANT_RESEARCH_FEATURE_WARMUPS.get(feature, 1) - 1
            if required > MAX_HISTORY_BARS:
                errors.append("history_required_bars_exceeded")
        return errors, required

    if "slope" in node:
        if set(node) != {"slope"} or not isinstance(node["slope"], dict):
            return ["invalid_history_slope"], 0
        raw = node["slope"]
        field = str(raw.get("field") or "").strip().lower()
        lookback = _int_between(
            raw.get("lookback"), minimum=2, maximum=MAX_HISTORY_BARS
        )
        offset = _int_between(
            raw.get("offset", 0), minimum=0, maximum=MAX_HISTORY_BARS
        )
        errors = []
        feature = str(raw.get("feature") or "").strip().lower()
        errors.extend(_numeric_reference_errors(
            field=field, feature=feature, context="slope",
        ))
        if lookback is None:
            errors.append("invalid_history_slope_lookback")
        if offset is None:
            errors.append("invalid_history_slope_offset")
        required = (lookback or 0) + (offset or 0)
        if feature:
            required += QUANT_RESEARCH_FEATURE_WARMUPS.get(feature, 1) - 1
        if required > MAX_HISTORY_BARS:
            errors.append("history_required_bars_exceeded")
        return errors, required

    if "recent_low" in node:
        if set(node) != {"recent_low"} or not isinstance(node["recent_low"], dict):
            return ["invalid_history_recent_low"], 0
        raw = node["recent_low"]
        feature = str(raw.get("feature") or "").strip().lower()
        reference = _int_between(
            raw.get("reference_lookback"), minimum=2, maximum=MAX_HISTORY_BARS,
        )
        within = _int_between(
            raw.get("within"), minimum=1, maximum=MAX_HISTORY_BARS,
        )
        op = str(raw.get("op") or "lte").strip().lower()
        errors = []
        if feature not in SUPPORTED_FEATURES:
            errors.append(f"unsupported_history_feature:{feature or 'missing'}")
        if op not in {"lt", "lte"}:
            errors.append("unsupported_history_recent_low_op")
        if reference is None or within is None:
            errors.append("invalid_history_recent_low_window")
        required = (reference or 0) + (within or 0)
        if feature:
            required += QUANT_RESEARCH_FEATURE_WARMUPS.get(feature, 1) - 1
        if required > MAX_HISTORY_BARS:
            errors.append("history_required_bars_exceeded")
        return errors, required

    op = str(node.get("op") or "").strip().lower()
    args = node.get("args")
    if op not in _ALLOWED_OPS:
        return [f"unsupported_history_op:{op or 'missing'}"], 0
    if not isinstance(args, list):
        return ["history_expression_args_must_be_list"], 0

    errors: list[str] = []
    if op in {"not", "abs"} and len(args) != 1:
        errors.append(f"invalid_history_arity:{op}")
    elif op in {
        "eq", "lt", "lte", "gt", "gte", "add", "sub", "mul", "div",
        "midpoint",
    } and len(args) != 2:
        errors.append(f"invalid_history_arity:{op}")
    elif op in {"and", "or", "min", "max"} and len(args) < 2:
        errors.append(f"invalid_history_arity:{op}")

    required = 0
    for arg in args:
        child_errors, child_required = _validate_node(
            arg, depth=depth + 1, captures=captures
        )
        errors.extend(child_errors)
        required = max(required, child_required)
    return errors, required


def verify_history_feature_spec(raw_spec: dict[str, Any]) -> dict[str, Any]:
    mode = str(raw_spec.get("mode") or "").strip().lower()
    history_spec = raw_spec.get("history_spec")
    errors: list[str] = []
    required_history_bars = 0

    if mode not in HISTORY_FEATURE_MODES:
        errors.append("unsupported_history_feature_mode")
    if not isinstance(history_spec, dict):
        errors.append("missing_history_spec")
        history_spec = {}

    lookback = _int_between(
        history_spec.get("lookback_bars"), minimum=2, maximum=MAX_HISTORY_BARS
    )
    if lookback is None:
        errors.append("invalid_history_lookback_bars")
        lookback = 0
    if history_spec and not _source_grounded_parameters(history_spec):
        errors.append("history_parameters_not_source_grounded")

    expression = history_spec.get("expression")
    sequence = history_spec.get("sequence")

    if mode == "stateful_sequence":
        if not isinstance(sequence, list) or not (2 <= len(sequence) <= MAX_SEQUENCE_STEPS):
            errors.append("invalid_history_sequence")
        else:
            captures: set[str] = set()
            for index, step in enumerate(sequence):
                if not isinstance(step, dict):
                    errors.append(f"invalid_history_sequence_step:{index}")
                    continue
                step_errors, step_required = _validate_node(
                    step.get("condition"), captures=captures
                )
                errors.extend(f"sequence_step_{index}:{value}" for value in step_errors)
                required_history_bars = max(required_history_bars, step_required)
                raw_captures = step.get("captures") or {}
                if not isinstance(raw_captures, dict):
                    errors.append(f"invalid_history_captures:{index}")
                    continue
                for name, capture_node in raw_captures.items():
                    capture_name = str(name).strip()
                    if not capture_name:
                        errors.append(f"empty_history_capture:{index}")
                        continue
                    capture_errors, capture_required = _validate_node(
                        capture_node, captures=captures
                    )
                    errors.extend(
                        f"sequence_capture_{index}:{value}"
                        for value in capture_errors
                    )
                    required_history_bars = max(
                        required_history_bars, capture_required
                    )
                    captures.add(capture_name)
        if expression is not None:
            errors.append("stateful_sequence_must_not_define_expression")
    else:
        if not isinstance(expression, dict):
            errors.append("missing_history_expression")
        else:
            expression_errors, expression_required = _validate_node(expression)
            errors.extend(expression_errors)
            required_history_bars = max(
                required_history_bars, expression_required
            )
        if sequence is not None:
            errors.append("non_sequence_history_mode_has_sequence")

    required_history_bars = min(
        MAX_HISTORY_BARS, max(lookback, required_history_bars)
    )
    normalized = {
        "history_spec_version": HISTORY_SPEC_VERSION,
        "feature_engine_version": FEATURE_ENGINE_VERSION,
        "mode": mode,
        "lookback_bars": lookback,
        "required_history_bars": required_history_bars,
        "parameter_provenance": history_spec.get("parameter_provenance") or {},
        # Preserve fingerprints of every existing source_evidence adapter.
        # Explicit research-only hypotheses receive a distinct identity.
        **({"research_only": True} if history_spec.get("research_only") is True else {}),
        "expression": expression if isinstance(expression, dict) else None,
        "sequence": sequence if isinstance(sequence, list) else None,
        "structural_valid": not errors,
        "errors": errors,
        "auto_implementable": not errors,
    }
    normalized["fingerprint"] = _fingerprint(
        {key: value for key, value in normalized.items() if key != "fingerprint"}
    )
    return normalized


def _raw_value(candle: dict[str, Any], field: str) -> Any:
    key = _RAW_FIELD_ALIASES.get(field)
    return candle.get(key) if key is not None else None


def _ordered_compare(left: Any, right: Any, op: str) -> bool | None:
    left_number = _number(left)
    right_number = _number(right)
    if left_number is None or right_number is None:
        return None
    if op == "lt":
        return left_number < right_number
    if op == "lte":
        return left_number <= right_number
    if op == "gt":
        return left_number > right_number
    return left_number >= right_number


def _evaluate_node(
    node: Any,
    *,
    candles: list[dict[str, Any]],
    index: int,
    captures: dict[str, Any],
) -> Any:
    if not isinstance(node, dict) or index < 0 or index >= len(candles):
        return None
    if "field" in node:
        return _raw_value(candles[index], str(node["field"]).strip().lower())
    if "feature" in node:
        feature = str(node.get("feature") or "").strip().lower()
        values = _feature_values(candles[:index + 1], feature, index, index + 1)
        return values[0] if len(values) == 1 else None
    if "const" in node:
        return node.get("const")
    if "capture" in node:
        return captures.get(str(node.get("capture") or "").strip())
    if "lag" in node:
        raw = node["lag"]
        target = index - int(raw["bars"])
        if target < 0:
            return None
        field = str(raw.get("field") or "").strip().lower()
        feature = str(raw.get("feature") or "").strip().lower()
        if feature:
            values = _feature_values(candles[:index + 1], feature, target, target + 1)
            return values[0] if len(values) == 1 else None
        return _raw_value(candles[target], field)
    if "rolling" in node:
        raw = node["rolling"]
        lookback = int(raw["lookback"])
        offset = int(raw.get("offset", 1))
        end = index - offset + 1
        start = end - lookback
        if start < 0 or end <= start:
            return None
        feature = str(raw.get("feature") or "").strip().lower()
        values = _history_numeric_values(
            candles[:index + 1],
            field=str(raw.get("field") or "").strip().lower(),
            feature=feature,
            start=start, end=end,
        )
        if any(value is None for value in values):
            return None
        numbers = [value for value in values if value is not None]
        op = str(raw["op"]).strip().lower()
        if op == "min":
            return min(numbers)
        if op == "max":
            return max(numbers)
        if op == "mean":
            return sum(numbers, Decimal("0")) / Decimal(len(numbers))
        return None
    if "slope" in node:
        raw = node["slope"]
        lookback = int(raw["lookback"])
        offset = int(raw.get("offset", 0))
        end = index - offset + 1
        start = end - lookback
        if start < 0 or end <= start:
            return None
        values = _history_numeric_values(
            candles[:index + 1],
            field=str(raw.get("field") or "").strip().lower(),
            feature=str(raw.get("feature") or "").strip().lower(),
            start=start, end=end,
        )
        if any(value is None for value in values):
            return None
        numbers = [value for value in values if value is not None]
        n = Decimal(len(numbers))
        xs = [Decimal(i) for i in range(len(numbers))]
        x_mean = sum(xs, Decimal("0")) / n
        y_mean = sum(numbers, Decimal("0")) / n
        numerator = sum(
            (x - x_mean) * (y - y_mean) for x, y in zip(xs, numbers)
        )
        denominator = sum((x - x_mean) * (x - x_mean) for x in xs)
        return None if denominator == 0 else numerator / denominator

    if "recent_low" in node:
        raw = node["recent_low"]
        feature = str(raw["feature"]).strip().lower()
        reference = int(raw["reference_lookback"])
        within = int(raw["within"])
        start = index - within - reference + 1
        values = _feature_values(candles[:index + 1], feature, start, index + 1)
        if len(values) != reference + within or any(value is None for value in values):
            return None
        vals = [v for v in values if v is not None]
        for offset in range(within):
            point = reference + offset
            previous_low = min(vals[offset:point])
            if (vals[point] < previous_low if raw.get("op", "lte") == "lt"
                else vals[point] <= previous_low):
                return True
        return False

    op = str(node.get("op") or "").strip().lower()
    args = node.get("args") or []
    values = [
        _evaluate_node(arg, candles=candles, index=index, captures=captures)
        for arg in args
    ]
    if op == "not":
        return None if len(values) != 1 or values[0] is None else not bool(values[0])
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
        if len(values) != 2 or any(value is None for value in values):
            return None
        left_number = _number(values[0])
        right_number = _number(values[1])
        if left_number is not None and right_number is not None:
            return left_number == right_number
        return values[0] == values[1]
    if op in {"lt", "lte", "gt", "gte"}:
        if len(values) != 2 or any(value is None for value in values):
            return None
        return _ordered_compare(values[0], values[1], op)

    numbers = [_number(value) for value in values]
    if any(value is None for value in numbers):
        return None
    numeric = [value for value in numbers if value is not None]
    if op == "abs" and len(numeric) == 1:
        return abs(numeric[0])
    if op == "add" and len(numeric) == 2:
        return numeric[0] + numeric[1]
    if op == "sub" and len(numeric) == 2:
        return numeric[0] - numeric[1]
    if op == "mul" and len(numeric) == 2:
        return numeric[0] * numeric[1]
    if op == "div" and len(numeric) == 2:
        return None if numeric[1] == 0 else numeric[0] / numeric[1]
    if op == "midpoint" and len(numeric) == 2:
        return (numeric[0] + numeric[1]) / Decimal("2")
    if op == "min" and numeric:
        return min(numeric)
    if op == "max" and numeric:
        return max(numeric)
    return None


def evaluate_history_feature(
    spec: dict[str, Any],
    *,
    candles: list[dict[str, Any]] | None,
) -> Any:
    verification = verify_history_feature_spec(spec)
    if not verification["auto_implementable"] or not candles:
        return None
    if len(candles) < int(verification["required_history_bars"]):
        return None

    current = len(candles) - 1
    if verification["mode"] != "stateful_sequence":
        return _evaluate_node(
            verification["expression"],
            candles=candles,
            index=current,
            captures={},
        )

    steps = verification["sequence"] or []
    search_start = max(
        0, current - int(verification["lookback_bars"]) + 1
    )

    def match_step(
        step_index: int,
        start_index: int,
        captures: dict[str, Any],
    ) -> bool:
        step = steps[step_index]
        is_last = step_index == len(steps) - 1
        indexes = [current] if is_last else range(start_index, current)
        for candidate_index in indexes:
            if candidate_index < start_index:
                continue
            passed = _evaluate_node(
                step.get("condition"),
                candles=candles,
                index=candidate_index,
                captures=captures,
            )
            if passed is not True:
                continue
            next_captures = dict(captures)
            failed_capture = False
            for name, node in (step.get("captures") or {}).items():
                value = _evaluate_node(
                    node,
                    candles=candles,
                    index=candidate_index,
                    captures=next_captures,
                )
                if value is None:
                    failed_capture = True
                    break
                next_captures[str(name)] = value
            if failed_capture:
                continue
            if is_last:
                return True
            if match_step(
                step_index + 1, candidate_index + 1, next_captures
            ):
                return True
        return False

    return match_step(0, search_start, {})


def history_requirements_for_genome(
    genome: dict[str, Any],
) -> dict[int, int]:
    rule_spec = genome.get("rule_spec")
    if not isinstance(rule_spec, dict):
        return {}
    adapters = rule_spec.get("feature_adapters")
    if not isinstance(adapters, dict):
        return {}

    requirements: dict[int, int] = {}
    for side in ("entry_rules", "exit_rules"):
        for rule in rule_spec.get(side) or []:
            if not isinstance(rule, dict):
                continue
            feature = str(rule.get("feature") or "").strip()
            raw_spec = adapters.get(feature)
            if not isinstance(raw_spec, dict):
                continue
            if str(raw_spec.get("mode") or "").strip().lower() not in HISTORY_FEATURE_MODES:
                continue
            verification = verify_history_feature_spec(raw_spec)
            if not verification["auto_implementable"]:
                continue
            try:
                interval = int(rule.get("timeframe_minutes"))
            except (TypeError, ValueError):
                continue
            requirements[interval] = max(
                requirements.get(interval, 0),
                int(verification["required_history_bars"]),
            )
    return requirements


def genome_uses_history_engine(genome: dict[str, Any]) -> bool:
    return bool(history_requirements_for_genome(genome))
