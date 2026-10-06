from __future__ import annotations

from copy import deepcopy
import re
from typing import Any

from app.services.hypothesis_test_plan import (
    TEST_PLAN_POLICY_VERSION,
    TEST_PLAN_VERSION,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_normalization import (
    KnowledgeNormalizationError,
    normalize_knowledge_item,
)
from app.services.parent_strategy_selection import (
    PARENT_SELECTION_POLICY_VERSION,
    PARENT_SELECTION_VERSION,
)
from app.services.strategy_registry import (
    RESEARCH_ENTRY_GATE_OVERLAY_V1,
    WEIGHTED_SIGNAL_V1,
    get_strategy_definition,
    strategy_type_for_genome,
)


IMMUTABLE_CHILD_VERSION = "immutable-child-candidate-v1"
MUTATION_BINDING_POLICY_VERSION = (
    "single-subject-declarative-entry-gate-v1"
)
DECLARATIVE_GATE_VERSION = "declarative-feature-gate-v1"

_PLAN_CORE_KEYS = (
    "test_plan_version",
    "test_plan_policy_version",
    "hypothesis",
    "mutation_contract",
    "baseline_contract",
    "historical_test",
    "criteria",
    "cost_assumptions",
    "provenance",
)
_BINDING_CORE_KEYS = (
    "parent_selection_version",
    "parent_selection_policy_version",
    "plan_fingerprint",
    "selection_basis",
    "parent",
    "scope_compatibility",
    "baseline_provenance",
)
_CHILD_CORE_KEYS = (
    "immutable_child_version",
    "mutation_binding_policy_version",
    "plan_fingerprint",
    "parent_binding_fingerprint",
    "hypothesis_identity_fingerprint",
    "parent",
    "mutation",
    "child",
    "provenance",
)

_TIMEFRAME_RE = re.compile(
    r"^(?P<value>\d+)(?P<unit>m|h|d)?$",
    re.IGNORECASE,
)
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


class ImmutableChildCandidateError(RuntimeError):
    pass


def _authority_clear(payload: dict[str, Any]) -> bool:
    authority = payload.get("authority")
    if not isinstance(authority, dict):
        return True
    return not any(bool(value) for value in authority.values())


def _core(
    payload: dict[str, Any],
    keys: tuple[str, ...],
) -> dict[str, Any]:
    return {
        key: deepcopy(payload.get(key))
        for key in keys
    }


def _timeframe_minutes(value: Any) -> int:
    if isinstance(value, int) and value > 0:
        return value
    token = str(value or "").strip().lower()
    match = _TIMEFRAME_RE.fullmatch(token)
    if match is None:
        raise ImmutableChildCandidateError(
            f"Unsupported timeframe value: {value!r}"
        )
    amount = int(match.group("value"))
    unit = (match.group("unit") or "m").lower()
    if amount <= 0:
        raise ImmutableChildCandidateError(
            f"Timeframe must be positive: {value!r}"
        )
    if unit == "m":
        return amount
    if unit == "h":
        return amount * 60
    if unit == "d":
        return amount * 1440
    raise ImmutableChildCandidateError(
        f"Unsupported timeframe unit: {value!r}"
    )


def _validate_plan(test_plan: dict[str, Any]) -> None:
    if str(test_plan.get("test_plan_version") or "") != TEST_PLAN_VERSION:
        raise ImmutableChildCandidateError(
            "E2 requires the current D4 test plan version"
        )
    if (
        str(test_plan.get("test_plan_policy_version") or "")
        != TEST_PLAN_POLICY_VERSION
    ):
        raise ImmutableChildCandidateError(
            "E2 requires the current D4 test plan policy"
        )
    if str(test_plan.get("status") or "") != "READY_FOR_PARENT_SELECTION":
        raise ImmutableChildCandidateError(
            "E2 requires the frozen D4 plan used by E1"
        )
    supplied = str(test_plan.get("plan_fingerprint") or "").strip()
    expected = canonical_fingerprint(
        _core(test_plan, _PLAN_CORE_KEYS)
    )
    if not supplied or supplied != expected:
        raise ImmutableChildCandidateError(
            "D4 plan fingerprint does not match frozen contents"
        )
    if not _authority_clear(test_plan):
        raise ImmutableChildCandidateError(
            "D4 plan unexpectedly grants downstream authority"
        )

    mutation = (
        test_plan.get("mutation_contract")
        if isinstance(test_plan.get("mutation_contract"), dict)
        else {}
    )
    if int(mutation.get("simultaneous_rule_changes") or 0) != 1:
        raise ImmutableChildCandidateError(
            "E2 requires exactly one D4 rule subject"
        )
    if mutation.get("parameter_binding_required_before_execution") is not True:
        raise ImmutableChildCandidateError(
            "D4 mutation contract must require parameter binding"
        )
    if mutation.get("exit_logic_must_remain_unchanged") is not True:
        raise ImmutableChildCandidateError(
            "E2 requires unchanged exit logic"
        )
    if mutation.get("risk_guard_mutation_allowed") is not False:
        raise ImmutableChildCandidateError(
            "E2 cannot bind Risk Guard mutations"
        )


def _validate_parent_binding(
    *,
    test_plan: dict[str, Any],
    parent_binding: dict[str, Any],
) -> None:
    if (
        str(parent_binding.get("parent_selection_version") or "")
        != PARENT_SELECTION_VERSION
    ):
        raise ImmutableChildCandidateError(
            "E2 requires the current E1 parent binding version"
        )
    if (
        str(parent_binding.get("parent_selection_policy_version") or "")
        != PARENT_SELECTION_POLICY_VERSION
    ):
        raise ImmutableChildCandidateError(
            "E2 requires the current E1 parent binding policy"
        )
    if str(parent_binding.get("status") or "") != "PARENT_BOUND":
        raise ImmutableChildCandidateError(
            "E1 parent binding is not ready for E2"
        )
    if str(parent_binding.get("next_stage") or "") != "immutable_child_candidate":
        raise ImmutableChildCandidateError(
            "E1 next_stage must be immutable_child_candidate"
        )
    if parent_binding.get("execution_ready") is not False:
        raise ImmutableChildCandidateError(
            "E1 must remain non-executable before E2"
        )
    if not _authority_clear(parent_binding):
        raise ImmutableChildCandidateError(
            "E1 parent binding unexpectedly grants authority"
        )

    if (
        str(parent_binding.get("plan_fingerprint") or "")
        != str(test_plan.get("plan_fingerprint") or "")
    ):
        raise ImmutableChildCandidateError(
            "E1 parent binding does not belong to the supplied D4 plan"
        )

    supplied = str(
        parent_binding.get("parent_binding_fingerprint") or ""
    ).strip()
    expected = canonical_fingerprint(
        _core(parent_binding, _BINDING_CORE_KEYS)
    )
    if not supplied or supplied != expected:
        raise ImmutableChildCandidateError(
            "E1 parent binding fingerprint does not match frozen contents"
        )


def _operator(value: Any) -> str:
    token = str(value or "").strip().lower()
    mapped = _OPERATOR_ALIASES.get(token)
    if mapped is None:
        raise ImmutableChildCandidateError(
            f"Unsupported executable rule operator: {value!r}"
        )
    return mapped


def _between_value(normalized: dict[str, Any]) -> list[Any] | None:
    direct = normalized.get("rule_value")
    if isinstance(direct, list) and len(direct) == 2:
        return deepcopy(direct)

    raw_range = normalized.get("range")
    if not isinstance(raw_range, dict):
        return None
    for lower_key, upper_key in (
        ("lower", "upper"),
        ("min", "max"),
        ("start", "end"),
    ):
        if lower_key in raw_range and upper_key in raw_range:
            return [
                deepcopy(raw_range[lower_key]),
                deepcopy(raw_range[upper_key]),
            ]
    return None


def _expected_value(
    *,
    normalized: dict[str, Any],
    operator: str,
) -> Any:
    if operator == "between":
        value = _between_value(normalized)
        if value is None:
            raise ImmutableChildCandidateError(
                "between rule requires an explicit two-value range"
            )
        return value

    value = normalized.get("rule_value")
    if value is None:
        value = normalized.get("threshold")
    if value is None:
        raise ImmutableChildCandidateError(
            "E2 cannot invent a missing rule value or threshold"
        )
    return deepcopy(value)


def _selected_rule_items(
    *,
    test_plan: dict[str, Any],
    knowledge_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    mutation = test_plan["mutation_contract"]
    expected_ids = [
        str(value).strip()
        for value in (
            mutation.get("rule_knowledge_item_ids") or []
        )
        if str(value or "").strip()
    ]
    if not expected_ids:
        raise ImmutableChildCandidateError(
            "D4 mutation contract has no rule knowledge provenance"
        )

    by_id: dict[str, dict[str, Any]] = {}
    for item in knowledge_items:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "").strip()
        if item_id:
            by_id[item_id] = dict(item)

    missing = [
        item_id
        for item_id in expected_ids
        if item_id not in by_id
    ]
    if missing:
        raise ImmutableChildCandidateError(
            "E2 is missing rule knowledge items: "
            + ", ".join(sorted(missing))
        )
    return [by_id[item_id] for item_id in expected_ids]


def _build_gate_rules(
    *,
    test_plan: dict[str, Any],
    selected_items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    mutation = test_plan["mutation_contract"]
    subject_key = str(
        mutation.get("rule_subject_key") or ""
    ).strip()
    effect_direction = str(
        mutation.get("effect_direction") or ""
    ).strip().lower()
    plan_scope = (
        test_plan.get("historical_test", {}).get("scope", {})
        if isinstance(test_plan.get("historical_test"), dict)
        else {}
    )
    plan_timeframes = sorted(
        {
            _timeframe_minutes(value)
            for value in (plan_scope.get("timeframes") or [])
        }
    )

    rules: list[dict[str, Any]] = []
    evidence: list[dict[str, Any]] = []
    parameter_signatures: set[str] = set()
    feature_names: set[str] = set()

    for item in selected_items:
        if str(item.get("subject_key") or "").strip() != subject_key:
            raise ImmutableChildCandidateError(
                "Rule knowledge subject does not match the D4 mutation subject"
            )
        try:
            normalized = normalize_knowledge_item(item)
        except KnowledgeNormalizationError as exc:
            raise ImmutableChildCandidateError(
                f"Rule knowledge normalization failed: {exc}"
            ) from exc

        evidence_direction = str(
            (normalized.get("evidence") or {}).get("effect_direction")
            or ""
        ).strip().lower()
        if evidence_direction != effect_direction:
            raise ImmutableChildCandidateError(
                "Rule knowledge effect direction does not match D4"
            )

        feature = str(normalized.get("feature") or "").strip()
        if not feature:
            raise ImmutableChildCandidateError(
                "E2 v1 can bind only explicit feature-backed entry rules"
            )
        feature_names.add(feature)

        operator = _operator(normalized.get("operator"))
        expected = _expected_value(
            normalized=normalized,
            operator=operator,
        )
        parameter_signatures.add(
            canonical_fingerprint(
                {
                    "feature": feature,
                    "operator": operator,
                    "value": expected,
                }
            )
        )

        item_timeframes = sorted(
            {
                _timeframe_minutes(value)
                for value in (normalized.get("timeframes") or [])
            }
        )
        if not item_timeframes:
            if len(plan_timeframes) != 1:
                raise ImmutableChildCandidateError(
                    "Rule knowledge has no timeframe and D4 scope is ambiguous"
                )
            item_timeframes = list(plan_timeframes)

        if plan_timeframes and not set(item_timeframes).issubset(
            set(plan_timeframes)
        ):
            raise ImmutableChildCandidateError(
                "Rule knowledge timeframe is outside the frozen D4 scope"
            )

        for timeframe in item_timeframes:
            rules.append(
                {
                    "timeframe_minutes": timeframe,
                    "feature": feature,
                    "operator": operator,
                    "value": deepcopy(expected),
                }
            )

        evidence.append(
            {
                "knowledge_item_id": str(
                    normalized.get("knowledge_item_id") or ""
                ),
                "normalization_fingerprint": str(
                    normalized.get("normalization_fingerprint") or ""
                ),
                "concept_fingerprint": str(
                    normalized.get("concept_fingerprint") or ""
                ),
                "feature": feature,
                "operator": operator,
                "value": deepcopy(expected),
                "timeframes": item_timeframes,
                "effect_direction": evidence_direction,
            }
        )

    if len(feature_names) != 1:
        raise ImmutableChildCandidateError(
            "A single D4 rule subject cannot bind multiple executable features"
        )
    if len(parameter_signatures) != 1:
        raise ImmutableChildCandidateError(
            "Selected rule evidence disagrees on operator or threshold"
        )

    deduped: dict[str, dict[str, Any]] = {}
    for rule in rules:
        deduped[canonical_fingerprint(rule)] = rule
    return (
        sorted(
            deduped.values(),
            key=lambda row: (
                int(row["timeframe_minutes"]),
                str(row["feature"]),
                str(row["operator"]),
                str(row["value"]),
            ),
        ),
        sorted(
            evidence,
            key=lambda row: row["knowledge_item_id"],
        ),
    )


def child_candidate_core(
    payload: dict[str, Any],
) -> dict[str, Any]:
    return _core(payload, _CHILD_CORE_KEYS)


def validate_immutable_child_candidate(
    *,
    test_plan: dict[str, Any],
    parent_binding: dict[str, Any],
    child_candidate: dict[str, Any],
) -> None:
    _validate_plan(test_plan)
    _validate_parent_binding(
        test_plan=test_plan,
        parent_binding=parent_binding,
    )
    if (
        str(child_candidate.get("immutable_child_version") or "")
        != IMMUTABLE_CHILD_VERSION
    ):
        raise ImmutableChildCandidateError(
            "Unsupported E2 immutable child version"
        )
    if (
        str(child_candidate.get("mutation_binding_policy_version") or "")
        != MUTATION_BINDING_POLICY_VERSION
    ):
        raise ImmutableChildCandidateError(
            "Unsupported E2 mutation binding policy"
        )
    if str(child_candidate.get("status") or "") != "IMMUTABLE_CHILD_READY":
        raise ImmutableChildCandidateError(
            "E2 child is not ready for research-only execution"
        )
    if str(child_candidate.get("next_stage") or "") != "research_only_execution":
        raise ImmutableChildCandidateError(
            "E2 next_stage must be research_only_execution"
        )
    if child_candidate.get("execution_ready") is not False:
        raise ImmutableChildCandidateError(
            "E2 must not grant execution authority before E3"
        )
    if not _authority_clear(child_candidate):
        raise ImmutableChildCandidateError(
            "E2 child unexpectedly grants downstream authority"
        )

    if (
        str(child_candidate.get("plan_fingerprint") or "")
        != str(test_plan.get("plan_fingerprint") or "")
    ):
        raise ImmutableChildCandidateError(
            "E2 child does not belong to the supplied D4 plan"
        )
    if (
        str(child_candidate.get("parent_binding_fingerprint") or "")
        != str(parent_binding.get("parent_binding_fingerprint") or "")
    ):
        raise ImmutableChildCandidateError(
            "E2 child does not belong to the supplied E1 parent binding"
        )

    supplied = str(
        child_candidate.get("child_candidate_fingerprint") or ""
    ).strip()
    expected = canonical_fingerprint(
        child_candidate_core(child_candidate)
    )
    if not supplied or supplied != expected:
        raise ImmutableChildCandidateError(
            "E2 child fingerprint does not match immutable contents"
        )

    child = (
        child_candidate.get("child")
        if isinstance(child_candidate.get("child"), dict)
        else {}
    )
    genome = (
        child.get("immutable_child_genome")
        if isinstance(child.get("immutable_child_genome"), dict)
        else {}
    )
    if not genome:
        raise ImmutableChildCandidateError(
            "E2 child has no immutable genome"
        )
    if canonical_fingerprint(genome) != str(
        child.get("child_genome_fingerprint") or ""
    ):
        raise ImmutableChildCandidateError(
            "E2 child genome fingerprint mismatch"
        )


def build_immutable_child_candidate(
    *,
    test_plan: dict[str, Any],
    parent_binding: dict[str, Any],
    knowledge_items: list[dict[str, Any]],
) -> dict[str, Any]:
    plan = deepcopy(test_plan if isinstance(test_plan, dict) else {})
    binding = deepcopy(
        parent_binding if isinstance(parent_binding, dict) else {}
    )
    _validate_plan(plan)
    _validate_parent_binding(
        test_plan=plan,
        parent_binding=binding,
    )

    parent = (
        deepcopy(binding.get("parent"))
        if isinstance(binding.get("parent"), dict)
        else {}
    )
    parent_genome = (
        deepcopy(parent.get("immutable_parent_genome"))
        if isinstance(parent.get("immutable_parent_genome"), dict)
        else {}
    )
    if not parent_genome:
        raise ImmutableChildCandidateError(
            "E1 parent binding is missing immutable_parent_genome"
        )
    if canonical_fingerprint(parent_genome) != str(
        parent.get("parent_genome_fingerprint") or ""
    ):
        raise ImmutableChildCandidateError(
            "E1 parent genome fingerprint mismatch"
        )

    parent_type = strategy_type_for_genome(parent_genome)
    if parent_type != str(parent.get("strategy_type") or ""):
        raise ImmutableChildCandidateError(
            "E1 parent strategy type does not match immutable parent genome"
        )
    if parent_type in {
        WEIGHTED_SIGNAL_V1.strategy_type,
        RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type,
    }:
        raise ImmutableChildCandidateError(
            "E2 v1 requires a non-overlay research parent that can be "
            "evaluated through the registered research strategy engine"
        )
    try:
        definition = get_strategy_definition(parent_genome)
    except ValueError as exc:
        raise ImmutableChildCandidateError(
            "E1 parent genome is not registry-valid"
        ) from exc
    if not definition.research_only:
        raise ImmutableChildCandidateError(
            "E2 v1 cannot wrap a strategy with runtime execution authority"
        )

    selected_items = _selected_rule_items(
        test_plan=plan,
        knowledge_items=knowledge_items,
    )
    rules, evidence = _build_gate_rules(
        test_plan=plan,
        selected_items=selected_items,
    )
    if not rules:
        raise ImmutableChildCandidateError(
            "E2 could not bind an executable feature gate"
        )

    mutation = plan["mutation_contract"]
    hypothesis = plan.get("hypothesis")
    hypothesis = (
        hypothesis if isinstance(hypothesis, dict) else {}
    )
    mutation_identity = {
        "plan_fingerprint": plan["plan_fingerprint"],
        "parent_binding_fingerprint": binding[
            "parent_binding_fingerprint"
        ],
        "rule_subject_key": mutation["rule_subject_key"],
        "effect_direction": mutation["effect_direction"],
        "rules": rules,
        "evidence": evidence,
    }
    mutation_fingerprint = canonical_fingerprint(
        mutation_identity
    )
    parent_lineage = str(parent.get("lineage") or "").strip()
    child_lineage = (
        f"{parent_lineage}-e2-{mutation_fingerprint[:12]}"
    )

    gate = {
        "version": DECLARATIVE_GATE_VERSION,
        "logic": "all",
        "rule_subject_key": mutation["rule_subject_key"],
        "effect_direction": mutation["effect_direction"],
        "rules": rules,
        "evidence": evidence,
        "mutation_fingerprint": mutation_fingerprint,
    }
    child_genome = {
        **deepcopy(parent_genome),
        "lineage": child_lineage,
        "strategy_type": (
            RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
        ),
        "research_only": True,
        "base_genome": deepcopy(parent_genome),
        "entry_gate_overlay": gate,
    }
    child_genome_fingerprint = canonical_fingerprint(
        child_genome
    )

    parent_snapshot = {
        "strategy_version_id": parent.get("strategy_version_id"),
        "strategy_version": parent.get("strategy_version"),
        "lineage": parent.get("lineage"),
        "strategy_type": parent.get("strategy_type"),
        "parent_genome_fingerprint": parent.get(
            "parent_genome_fingerprint"
        ),
        "strategy_version_row_fingerprint": parent.get(
            "strategy_version_row_fingerprint"
        ),
    }
    mutation_snapshot = {
        "rule_subject_key": mutation["rule_subject_key"],
        "effect_direction": mutation["effect_direction"],
        "simultaneous_rule_changes": 1,
        "parameterization_status": "bound",
        "binding_kind": "declarative_entry_gate",
        "gate_version": DECLARATIVE_GATE_VERSION,
        "rules": rules,
        "evidence": evidence,
        "mutation_fingerprint": mutation_fingerprint,
        "exit_logic_unchanged": True,
        "risk_guard_mutation": False,
    }
    child_snapshot = {
        "lineage": child_lineage,
        "strategy_type": (
            RESEARCH_ENTRY_GATE_OVERLAY_V1.strategy_type
        ),
        "research_only": True,
        "immutable_child_genome": child_genome,
        "child_genome_fingerprint": child_genome_fingerprint,
    }
    provenance = {
        "source_plan_fingerprint": plan["plan_fingerprint"],
        "source_parent_binding_fingerprint": binding[
            "parent_binding_fingerprint"
        ],
        "source_parent_strategy_version_id": parent.get(
            "strategy_version_id"
        ),
        "hypothesis_identity_fingerprint": hypothesis.get(
            "identity_fingerprint"
        ),
        "rule_knowledge_item_ids": sorted(
            row["knowledge_item_id"]
            for row in evidence
        ),
    }

    core = {
        "immutable_child_version": IMMUTABLE_CHILD_VERSION,
        "mutation_binding_policy_version": (
            MUTATION_BINDING_POLICY_VERSION
        ),
        "plan_fingerprint": plan["plan_fingerprint"],
        "parent_binding_fingerprint": binding[
            "parent_binding_fingerprint"
        ],
        "hypothesis_identity_fingerprint": hypothesis.get(
            "identity_fingerprint"
        ),
        "parent": parent_snapshot,
        "mutation": mutation_snapshot,
        "child": child_snapshot,
        "provenance": provenance,
    }
    result = {
        **core,
        "child_candidate_fingerprint": canonical_fingerprint(core),
        "status": "IMMUTABLE_CHILD_READY",
        "execution_ready": False,
        "next_stage": "research_only_execution",
        "authority": {
            "automatic_test_start": False,
            "historical_research_execution": False,
            "candidate_persistence": False,
            "paper_mutation": False,
            "risk_guard_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
        "warnings": [
            (
                "E2 creates only a fingerprinted immutable research child. "
                "E3 must explicitly grant bounded historical research execution."
            ),
            (
                "The child wraps the frozen parent and changes entry behavior "
                "only through the evidence-backed declarative gate."
            ),
        ],
    }
    validate_immutable_child_candidate(
        test_plan=plan,
        parent_binding=binding,
        child_candidate=result,
    )
    return result
