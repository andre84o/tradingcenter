from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from typing import Any

from app.services.hypothesis_combination_policy import (
    COMBINATION_POLICY_VERSION,
    RULE_SIGNAL_TYPES,
)
from app.services.knowledge_bank import canonical_fingerprint


COMPLEXITY_BUDGET_VERSION = "hypothesis-complexity-budget-v1"
MAX_SIMULTANEOUS_RULE_CHANGES = 1


def _component_id(component: dict[str, Any]) -> str:
    return str(component.get("knowledge_item_id") or "").strip()


def _rule_change_units(
    components: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str], list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    context_ids: list[str] = []
    missing_subject: list[dict[str, Any]] = []

    for component in components:
        knowledge_type = str(
            component.get("knowledge_type") or ""
        ).strip()
        component_id = _component_id(component)

        if knowledge_type not in RULE_SIGNAL_TYPES:
            if component_id:
                context_ids.append(component_id)
            continue

        subject_key = str(
            component.get("subject_key") or ""
        ).strip()
        if not subject_key:
            missing_subject.append(component)
            continue
        grouped[subject_key].append(component)

    units: list[dict[str, Any]] = []
    for subject_key, rows in sorted(grouped.items()):
        units.append(
            {
                "rule_subject_key": subject_key,
                "knowledge_item_ids": sorted(
                    {
                        _component_id(row)
                        for row in rows
                        if _component_id(row)
                    }
                ),
                "knowledge_types": sorted(
                    {
                        str(row.get("knowledge_type") or "")
                        for row in rows
                        if str(row.get("knowledge_type") or "")
                    }
                ),
                "effect_directions": sorted(
                    {
                        str(row.get("effect_direction") or "")
                        for row in rows
                        if str(row.get("effect_direction") or "")
                    }
                ),
            }
        )

    return units, sorted(set(context_ids)), missing_subject


def _split_plan(
    *,
    units: list[dict[str, Any]],
    context_ids: list[str],
) -> list[dict[str, Any]]:
    return [
        {
            "rule_subject_key": unit["rule_subject_key"],
            "rule_knowledge_item_ids": unit["knowledge_item_ids"],
            "context_knowledge_item_ids": context_ids,
            "simultaneous_rule_changes": 1,
            "next_stage": "hypothesis_ranking",
        }
        for unit in units
    ]


def evaluate_hypothesis_complexity(
    *,
    combination: dict[str, Any],
) -> dict[str, Any]:
    snapshot = deepcopy(
        combination if isinstance(combination, dict) else {}
    )
    blocks: list[dict[str, Any]] = []

    def block(code: str, message: str) -> None:
        blocks.append(
            {
                "code": code,
                "message": message,
            }
        )

    upstream_policy = str(
        snapshot.get("policy_version") or ""
    ).strip()
    upstream_eligible = snapshot.get("eligible") is True
    upstream_decision = str(
        snapshot.get("decision") or ""
    ).strip()
    upstream_next_stage = str(
        snapshot.get("next_stage") or ""
    ).strip()

    if upstream_policy != COMBINATION_POLICY_VERSION:
        block(
            "UPSTREAM_POLICY_VERSION_MISMATCH",
            (
                "Complexity Budget requires the current D1 Combination "
                "Policy decision."
            ),
        )
    if not upstream_eligible:
        block(
            "UPSTREAM_COMBINATION_NOT_ELIGIBLE",
            "D1 Combination Policy did not approve this combination.",
        )
    if upstream_decision != "ELIGIBLE_FOR_COMPLEXITY_BUDGET":
        block(
            "UPSTREAM_DECISION_NOT_ELIGIBLE",
            (
                "D1 decision must be ELIGIBLE_FOR_COMPLEXITY_BUDGET "
                "before D2 can evaluate complexity."
            ),
        )
    if upstream_next_stage != "complexity_budget":
        block(
            "UPSTREAM_STAGE_MISMATCH",
            "D1 next_stage must be complexity_budget.",
        )

    authority = snapshot.get("authority")
    authority = authority if isinstance(authority, dict) else {}
    if any(bool(value) for value in authority.values()):
        block(
            "UPSTREAM_AUTHORITY_VIOLATION",
            (
                "D1 output must not grant candidate, test, PAPER, "
                "promotion or LIVE authority."
            ),
        )

    components = snapshot.get("components")
    components = (
        [dict(row) for row in components if isinstance(row, dict)]
        if isinstance(components, list)
        else []
    )
    units, context_ids, missing_subject = _rule_change_units(
        components
    )

    if missing_subject:
        block(
            "RULE_CHANGE_SUBJECT_MISSING",
            (
                "Rule-signal evidence must identify a subject_key before "
                "its complexity can be budgeted."
            ),
        )

    rule_change_count = len(units)
    if rule_change_count == 0:
        block(
            "NO_RULE_CHANGE_UNIT",
            (
                "At least one rule-signal subject is required for a "
                "testable hypothesis."
            ),
        )

    budget_exceeded = (
        rule_change_count > MAX_SIMULTANEOUS_RULE_CHANGES
    )
    if budget_exceeded:
        block(
            "SIMULTANEOUS_RULE_CHANGE_LIMIT_EXCEEDED",
            (
                "Hypothesis contains more simultaneous rule changes than "
                "the v1 single-rule research budget allows."
            ),
        )

    combination_fingerprint = str(
        snapshot.get("combination_fingerprint") or ""
    ).strip()
    budget_identity = {
        "complexity_budget_version": COMPLEXITY_BUDGET_VERSION,
        "combination_policy_version": upstream_policy,
        "combination_fingerprint": combination_fingerprint,
        "max_simultaneous_rule_changes": (
            MAX_SIMULTANEOUS_RULE_CHANGES
        ),
        "rule_change_units": units,
        "context_knowledge_item_ids": context_ids,
    }

    split_plan = (
        _split_plan(units=units, context_ids=context_ids)
        if budget_exceeded
        else []
    )
    blocking_codes = {row["code"] for row in blocks}
    split_only = blocking_codes == {
        "SIMULTANEOUS_RULE_CHANGE_LIMIT_EXCEEDED"
    }
    eligible = not blocks

    if eligible:
        decision = "ELIGIBLE_FOR_HYPOTHESIS_RANKING"
        next_stage = "hypothesis_ranking"
    elif split_only:
        decision = "SPLIT_REQUIRED"
        next_stage = "split_single_rule_hypotheses"
    else:
        decision = "BLOCKED"
        next_stage = "stop"

    return {
        "complexity_budget_version": COMPLEXITY_BUDGET_VERSION,
        "eligible": eligible,
        "decision": decision,
        "complexity_fingerprint": canonical_fingerprint(
            budget_identity
        ),
        "source_combination_fingerprint": combination_fingerprint,
        "budget": {
            "policy": "single_rule_change_per_test",
            "max_simultaneous_rule_changes": (
                MAX_SIMULTANEOUS_RULE_CHANGES
            ),
            "observed_rule_change_count": rule_change_count,
            "context_evidence_count": len(context_ids),
            "budget_exceeded": budget_exceeded,
        },
        "rule_change_units": units,
        "context_knowledge_item_ids": context_ids,
        "split_required": split_only,
        "recommended_splits": split_plan,
        "blocks": sorted(
            blocks,
            key=lambda row: (row["code"], row["message"]),
        ),
        "next_stage": next_stage,
        "warnings": [
            (
                "D2 measures simultaneous rule-change complexity only; "
                "evidence strength and ranking remain D3 responsibilities."
            ),
            (
                "Context evidence supports a rule-change hypothesis but "
                "does not consume an additional rule-change unit."
            ),
        ],
        "authority": {
            "candidate_creation": False,
            "automatic_test_start": False,
            "paper_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
    }
