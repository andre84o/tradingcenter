from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from app.services.knowledge_bank import canonical_fingerprint
from app.services.research_feature_builder import (
    FEATURE_ALIASES,
    evaluate_feature_adapter,
)
from app.services.research_rules import SUPPORTED_FEATURES


RESEARCH_ENTRY_GATE_SPEC_VERSION = "research-entry-gate-spec-v1"
RESEARCH_ENTRY_GATE_POLICY_VERSION = "single-subject-all-rules-v1"

_OPERATOR_ALIASES = {
    ">": "gt",
    "gt": "gt",
    ">=": "gte",
    "gte": "gte",
    "<": "lt",
    "lt": "lt",
    "<=": "lte",
    "lte": "lte",
    "=": "eq",
    "==": "eq",
    "eq": "eq",
    "between": "between",
}


class ResearchEntryGateError(RuntimeError):
    pass


def canonical_feature_name(value: Any) -> str:
    raw = str(value or "").strip().lower()
    if not raw:
        raise ResearchEntryGateError("Entry gate feature is required")
    canonical = FEATURE_ALIASES.get(raw, raw)
    if canonical not in SUPPORTED_FEATURES:
        raise ResearchEntryGateError(
            f"Entry gate feature is not runtime-supported: {raw}"
        )
    return canonical


def canonical_operator(value: Any) -> str:
    token = str(value or "").strip().lower()
    operator = _OPERATOR_ALIASES.get(token)
    if operator is None:
        raise ResearchEntryGateError(
            f"Unsupported entry gate operator: {value!r}"
        )
    return operator


def _compare(
    actual: Any,
    *,
    operator: str,
    expected: Any,
) -> bool:
    if actual is None:
        return False

    if operator == "eq":
        if isinstance(actual, bool) or isinstance(expected, bool):
            return bool(actual) is bool(expected)
        try:
            return Decimal(str(actual)) == Decimal(str(expected))
        except (InvalidOperation, TypeError, ValueError):
            return (
                str(actual).strip().lower()
                == str(expected).strip().lower()
            )

    if operator == "between":
        if not isinstance(expected, list) or len(expected) != 2:
            return False
        try:
            actual_number = Decimal(str(actual))
            lower = Decimal(str(expected[0]))
            upper = Decimal(str(expected[1]))
        except (InvalidOperation, TypeError, ValueError):
            return False
        if lower > upper:
            lower, upper = upper, lower
        return lower <= actual_number <= upper

    try:
        actual_number = Decimal(str(actual))
        expected_number = Decimal(str(expected))
    except (InvalidOperation, TypeError, ValueError):
        return False

    if operator == "gt":
        return actual_number > expected_number
    if operator == "gte":
        return actual_number >= expected_number
    if operator == "lt":
        return actual_number < expected_number
    if operator == "lte":
        return actual_number <= expected_number
    return False


def validate_research_entry_gate_spec(
    spec: dict[str, Any],
) -> None:
    if not isinstance(spec, dict):
        raise ResearchEntryGateError(
            "Research entry gate spec must be an object"
        )
    if (
        str(spec.get("spec_version") or "")
        != RESEARCH_ENTRY_GATE_SPEC_VERSION
    ):
        raise ResearchEntryGateError(
            "Unsupported research entry gate spec version"
        )
    if (
        str(spec.get("policy_version") or "")
        != RESEARCH_ENTRY_GATE_POLICY_VERSION
    ):
        raise ResearchEntryGateError(
            "Unsupported research entry gate policy"
        )
    if str(spec.get("logic") or "") != "all":
        raise ResearchEntryGateError(
            "Research entry gate v1 requires all-rule logic"
        )

    rules = spec.get("rules")
    rules = rules if isinstance(rules, list) else []
    if not rules:
        raise ResearchEntryGateError(
            "Research entry gate requires at least one rule"
        )

    normalized_rules: list[dict[str, Any]] = []
    for row in rules:
        if not isinstance(row, dict):
            raise ResearchEntryGateError(
                "Research entry gate rule must be an object"
            )
        try:
            timeframe = int(row.get("timeframe_minutes"))
        except (TypeError, ValueError) as exc:
            raise ResearchEntryGateError(
                "Research entry gate timeframe must be an integer"
            ) from exc
        if timeframe <= 0:
            raise ResearchEntryGateError(
                "Research entry gate timeframe must be positive"
            )
        feature = canonical_feature_name(row.get("feature"))
        operator = canonical_operator(row.get("operator"))
        expected = deepcopy(row.get("value"))
        if expected is None:
            raise ResearchEntryGateError(
                "Research entry gate rule value is required"
            )
        if (
            operator == "between"
            and (
                not isinstance(expected, list)
                or len(expected) != 2
            )
        ):
            raise ResearchEntryGateError(
                "between entry gate requires a two-value list"
            )
        normalized_rules.append(
            {
                "timeframe_minutes": timeframe,
                "feature": feature,
                "operator": operator,
                "value": expected,
            }
        )

    supplied = str(spec.get("spec_fingerprint") or "").strip()
    identity = {
        "spec_version": spec.get("spec_version"),
        "policy_version": spec.get("policy_version"),
        "rule_subject_key": spec.get("rule_subject_key"),
        "effect_direction": spec.get("effect_direction"),
        "logic": spec.get("logic"),
        "rules": normalized_rules,
        "evidence": deepcopy(spec.get("evidence") or []),
    }
    expected_fingerprint = canonical_fingerprint(identity)
    if supplied and supplied != expected_fingerprint:
        raise ResearchEntryGateError(
            "Research entry gate spec fingerprint mismatch"
        )


def build_research_entry_gate_spec(
    *,
    rule_subject_key: str,
    effect_direction: str,
    rules: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
) -> dict[str, Any]:
    normalized_rules = [
        {
            "timeframe_minutes": int(row["timeframe_minutes"]),
            "feature": canonical_feature_name(row["feature"]),
            "operator": canonical_operator(row["operator"]),
            "value": deepcopy(row["value"]),
        }
        for row in rules
    ]
    identity = {
        "spec_version": RESEARCH_ENTRY_GATE_SPEC_VERSION,
        "policy_version": RESEARCH_ENTRY_GATE_POLICY_VERSION,
        "rule_subject_key": str(rule_subject_key),
        "effect_direction": str(effect_direction),
        "logic": "all",
        "rules": normalized_rules,
        "evidence": deepcopy(evidence),
    }
    result = {
        **identity,
        "spec_fingerprint": canonical_fingerprint(identity),
    }
    validate_research_entry_gate_spec(result)
    return result


def required_timeframes_for_entry_gate(
    spec: dict[str, Any] | None,
) -> tuple[int, ...]:
    if spec is None:
        return ()
    validate_research_entry_gate_spec(spec)
    return tuple(
        sorted(
            {
                int(row["timeframe_minutes"])
                for row in spec["rules"]
            }
        )
    )


def compile_research_entry_gate(
    spec: dict[str, Any],
) -> Callable[[dict[str, Any]], bool]:
    frozen = deepcopy(spec)
    validate_research_entry_gate_spec(frozen)
    rules = [
        dict(row)
        for row in frozen["rules"]
    ]

    def gate(context: dict[str, Any]) -> bool:
        snapshots = (
            context.get("snapshots")
            if isinstance(context.get("snapshots"), dict)
            else {}
        )
        feature_history = (
            context.get("feature_history")
            if isinstance(context.get("feature_history"), dict)
            else {}
        )
        for rule in rules:
            interval = int(rule["timeframe_minutes"])
            snapshot = snapshots.get(interval)
            if not isinstance(snapshot, dict):
                snapshot = snapshots.get(str(interval))
            if not isinstance(snapshot, dict):
                return False

            feature = str(rule["feature"])
            actual = (
                snapshot.get(feature)
                if feature in snapshot
                else evaluate_feature_adapter(
                    snapshot=snapshot,
                    feature=feature,
                    adapters=None,
                    history=feature_history.get(interval),
                )
            )
            if not _compare(
                actual,
                operator=str(rule["operator"]),
                expected=rule.get("value"),
            ):
                return False
        return True

    return gate


__all__ = [
    "RESEARCH_ENTRY_GATE_POLICY_VERSION",
    "RESEARCH_ENTRY_GATE_SPEC_VERSION",
    "ResearchEntryGateError",
    "build_research_entry_gate_spec",
    "canonical_feature_name",
    "canonical_operator",
    "compile_research_entry_gate",
    "required_timeframes_for_entry_gate",
    "validate_research_entry_gate_spec",
]
