from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from app.services.knowledge_bank import (
    ASSOCIATION_ONLY,
    OBSERVED,
    TESTED_SUPPORTED,
    canonical_fingerprint,
)


COMBINATION_POLICY_VERSION = "knowledge-combination-policy-v1"

COMBINABLE_KNOWLEDGE_TYPES = frozenset(
    {
        "FEATURE_OUTCOME_ASSOCIATION",
        "FEATURE_LOSS_ASSOCIATION",
        "ENTRY_FAILURE_FAMILY_OBSERVATION",
        "COUNTERFACTUAL_RULE_DECISION",
        "COUNTERFACTUAL_RULE_SYMBOL_RESULT",
        "STRATEGY_HISTORICAL_VALIDATION",
        "STRATEGY_REGIME_HISTORICAL_VALIDATION",
        "COUNTERFACTUAL_RULE_DECISION",
        "COUNTERFACTUAL_RULE_SYMBOL_RESULT",
    }
)
RULE_SIGNAL_TYPES = frozenset(
    {
        "FEATURE_OUTCOME_ASSOCIATION",
        "FEATURE_LOSS_ASSOCIATION",
        "ENTRY_FAILURE_FAMILY_OBSERVATION",
    }
)
ALLOWED_EVIDENCE_STATES = frozenset(
    {
        OBSERVED,
        ASSOCIATION_ONLY,
        TESTED_SUPPORTED,
    }
)
ALLOWED_EVIDENCE_QUALITIES = frozenset(
    {
        "weak",
        "medium",
        "strong",
    }
)
ACTIONABLE_EFFECT_DIRECTIONS = frozenset(
    {
        "positive",
        "negative",
    }
)


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    return sorted(
        {
            str(item).strip()
            for item in value
            if str(item or "").strip()
        }
    )


def _scope_values(
    item: dict[str, Any],
    *,
    scope_key: str,
    fallback_key: str,
) -> list[str]:
    scope = item.get("scope")
    if isinstance(scope, dict):
        scoped = _string_list(scope.get(scope_key))
        if scoped:
            return scoped
    return _string_list(item.get(fallback_key))


def _intersect_explicit_scopes(
    items: list[dict[str, Any]],
    *,
    scope_key: str,
    fallback_key: str,
) -> tuple[list[str], bool]:
    explicit = [
        set(
            _scope_values(
                item,
                scope_key=scope_key,
                fallback_key=fallback_key,
            )
        )
        for item in items
    ]
    explicit = [values for values in explicit if values]
    if not explicit:
        return [], False

    intersection = set.intersection(*explicit)
    return sorted(intersection), len(explicit) > 1 and not intersection


def _scalar_scope(
    item: dict[str, Any],
    key: str,
) -> str | None:
    value = item.get(key)
    if value is None:
        scope = item.get("scope")
        if isinstance(scope, dict):
            value = scope.get(key)
    normalized = str(value or "").strip()
    return normalized or None


def _item_id(item: dict[str, Any]) -> str:
    return str(item.get("id") or "").strip()


def _provenance_complete(item: dict[str, Any]) -> bool:
    required = (
        "source_kind",
        "source_id",
        "source_fingerprint",
        "projector_name",
        "projector_version",
        "claim_fingerprint",
    )
    return all(str(item.get(key) or "").strip() for key in required)


def _component_summary(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "knowledge_item_id": _item_id(item),
        "knowledge_type": str(item.get("knowledge_type") or ""),
        "subject_key": str(item.get("subject_key") or ""),
        "evidence_state": str(item.get("evidence_state") or ""),
        "evidence_quality": str(item.get("evidence_quality") or ""),
        "effect_direction": str(item.get("effect_direction") or ""),
        "source_kind": str(item.get("source_kind") or ""),
        "source_id": str(item.get("source_id") or ""),
        "claim_fingerprint": str(item.get("claim_fingerprint") or ""),
    }


def evaluate_knowledge_combination(
    *,
    items: list[dict[str, Any]],
    relations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    normalized = [
        dict(item)
        for item in items
        if isinstance(item, dict)
    ]
    normalized.sort(
        key=lambda item: (
            _item_id(item),
            str(item.get("claim_fingerprint") or ""),
        )
    )

    blocks: list[dict[str, Any]] = []

    def block(
        code: str,
        message: str,
        item_ids: list[str] | None = None,
    ) -> None:
        blocks.append(
            {
                "code": code,
                "message": message,
                "knowledge_item_ids": sorted(
                    {
                        value
                        for value in (item_ids or [])
                        if value
                    }
                ),
            }
        )

    if len(normalized) < 2:
        block(
            "MINIMUM_COMPONENT_COUNT",
            "A combination requires at least two knowledge items.",
            [_item_id(item) for item in normalized],
        )

    ids = [_item_id(item) for item in normalized]
    if any(not value for value in ids):
        block(
            "MISSING_KNOWLEDGE_ITEM_ID",
            "Every knowledge item must have a persisted id.",
            ids,
        )
    if len([value for value in ids if value]) != len(
        set(value for value in ids if value)
    ):
        block(
            "DUPLICATE_KNOWLEDGE_ITEM",
            "The same knowledge item cannot be combined twice.",
            ids,
        )

    claim_fingerprints = [
        str(item.get("claim_fingerprint") or "").strip()
        for item in normalized
    ]
    nonempty_claims = [
        value for value in claim_fingerprints if value
    ]
    if len(nonempty_claims) != len(set(nonempty_claims)):
        block(
            "DUPLICATE_CLAIM",
            "Equivalent claims do not form an independent combination.",
            ids,
        )

    for item in normalized:
        item_id = _item_id(item)
        knowledge_type = str(
            item.get("knowledge_type") or ""
        ).strip()
        evidence_state = str(
            item.get("evidence_state") or ""
        ).strip()
        evidence_quality = str(
            item.get("evidence_quality") or ""
        ).strip().lower()
        effect_direction = str(
            item.get("effect_direction") or ""
        ).strip().lower()

        if knowledge_type not in COMBINABLE_KNOWLEDGE_TYPES:
            block(
                "KNOWLEDGE_TYPE_NOT_COMBINABLE",
                (
                    "Knowledge type is not approved for hypothesis "
                    f"combination: {knowledge_type or 'missing'}."
                ),
                [item_id],
            )
        if evidence_state not in ALLOWED_EVIDENCE_STATES:
            block(
                "EVIDENCE_STATE_NOT_ELIGIBLE",
                (
                    "Knowledge evidence state is not eligible for "
                    f"combination: {evidence_state or 'missing'}."
                ),
                [item_id],
            )
        if evidence_quality not in ALLOWED_EVIDENCE_QUALITIES:
            block(
                "EVIDENCE_QUALITY_NOT_ELIGIBLE",
                (
                    "Knowledge evidence quality must be weak, medium, "
                    "or strong before combination."
                ),
                [item_id],
            )
        if not _provenance_complete(item):
            block(
                "PROVENANCE_INCOMPLETE",
                "Knowledge item is missing immutable source provenance.",
                [item_id],
            )
        if (
            knowledge_type in RULE_SIGNAL_TYPES
            and effect_direction not in ACTIONABLE_EFFECT_DIRECTIONS
        ):
            block(
                "RULE_SIGNAL_DIRECTION_NOT_ACTIONABLE",
                (
                    "Rule-signal knowledge requires a positive or negative "
                    "effect direction."
                ),
                [item_id],
            )

    subject_directions: dict[str, set[str]] = defaultdict(set)
    subject_ids: dict[str, list[str]] = defaultdict(list)
    for item in normalized:
        subject_key = str(item.get("subject_key") or "").strip()
        direction = str(
            item.get("effect_direction") or ""
        ).strip().lower()
        if not subject_key:
            continue
        if direction in ACTIONABLE_EFFECT_DIRECTIONS:
            subject_directions[subject_key].add(direction)
        subject_ids[subject_key].append(_item_id(item))

    for subject_key, directions in sorted(
        subject_directions.items()
    ):
        if {"positive", "negative"} <= directions:
            block(
                "SUBJECT_DIRECTION_CONFLICT",
                (
                    "Selected knowledge contains opposing effect directions "
                    f"for {subject_key}."
                ),
                subject_ids[subject_key],
            )

    selected_ids = {value for value in ids if value}
    for relation in relations or []:
        if not isinstance(relation, dict):
            continue
        source_id = str(
            relation.get("source_knowledge_id") or ""
        ).strip()
        target_id = str(
            relation.get("target_knowledge_id") or ""
        ).strip()
        relation_type = str(
            relation.get("relation_type") or ""
        ).strip().upper()

        if (
            relation_type == "CONTRADICTS"
            and source_id in selected_ids
            and target_id in selected_ids
        ):
            block(
                "EXPLICIT_CONTRADICTION",
                "Selected knowledge items have a CONTRADICTS relation.",
                [source_id, target_id],
            )
        if (
            relation_type == "SUPERSEDES"
            and target_id in selected_ids
        ):
            block(
                "SUPERSEDED_KNOWLEDGE_SELECTED",
                "A selected knowledge item has been superseded.",
                [target_id],
            )

    combined_scope: dict[str, Any] = {}
    for scope_key, fallback_key, code in (
        ("symbols", "symbol_scope", "SYMBOL_SCOPE_CONFLICT"),
        (
            "timeframes",
            "timeframe_scope",
            "TIMEFRAME_SCOPE_CONFLICT",
        ),
        ("regimes", "regime_scope", "REGIME_SCOPE_CONFLICT"),
    ):
        values, conflict = _intersect_explicit_scopes(
            normalized,
            scope_key=scope_key,
            fallback_key=fallback_key,
        )
        combined_scope[scope_key] = values
        if conflict:
            block(
                code,
                (
                    f"Explicit {scope_key} scopes do not overlap across "
                    "the selected knowledge items."
                ),
                ids,
            )

    lineages = {
        value
        for item in normalized
        if (value := _scalar_scope(item, "lineage"))
    }
    strategy_versions = {
        value
        for item in normalized
        if (value := _scalar_scope(item, "strategy_version"))
    }
    if len(lineages) > 1:
        block(
            "LINEAGE_SCOPE_CONFLICT",
            "Explicit lineage scopes do not match.",
            ids,
        )
    if len(strategy_versions) > 1:
        block(
            "STRATEGY_VERSION_SCOPE_CONFLICT",
            "Explicit strategy-version scopes do not match.",
            ids,
        )
    combined_scope["lineage"] = (
        next(iter(lineages)) if len(lineages) == 1 else None
    )
    combined_scope["strategy_version"] = (
        next(iter(strategy_versions))
        if len(strategy_versions) == 1
        else None
    )

    unique_blocks = {
        canonical_fingerprint(block_row): block_row
        for block_row in blocks
    }
    blocks = sorted(
        unique_blocks.values(),
        key=lambda row: (
            row["code"],
            row["knowledge_item_ids"],
            row["message"],
        ),
    )

    components = [
        _component_summary(item)
        for item in normalized
    ]
    sources = {
        (
            str(item.get("source_kind") or ""),
            str(item.get("source_id") or ""),
        )
        for item in normalized
        if str(item.get("source_id") or "").strip()
    }
    evidence_summary = {
        "component_count": len(normalized),
        "independent_source_count": len(sources),
        "knowledge_type_counts": dict(
            sorted(
                Counter(
                    str(item.get("knowledge_type") or "")
                    for item in normalized
                ).items()
            )
        ),
        "evidence_state_counts": dict(
            sorted(
                Counter(
                    str(item.get("evidence_state") or "")
                    for item in normalized
                ).items()
            )
        ),
        "evidence_quality_counts": dict(
            sorted(
                Counter(
                    str(item.get("evidence_quality") or "").lower()
                    for item in normalized
                ).items()
            )
        ),
    }

    warnings: list[str] = []
    if any(
        str(item.get("evidence_state") or "") == ASSOCIATION_ONLY
        for item in normalized
    ):
        warnings.append(
            "Association-only evidence may seed research hypotheses but "
            "does not establish causality."
        )
    if len(sources) < len(normalized):
        warnings.append(
            "Multiple components come from the same source; source "
            "independence is not implied."
        )

    combination_identity = {
        "policy_version": COMBINATION_POLICY_VERSION,
        "claim_fingerprints": sorted(nonempty_claims),
        "combined_scope": combined_scope,
    }
    eligible = not blocks

    return {
        "policy_version": COMBINATION_POLICY_VERSION,
        "eligible": eligible,
        "decision": (
            "ELIGIBLE_FOR_COMPLEXITY_BUDGET"
            if eligible
            else "BLOCKED"
        ),
        "combination_fingerprint": canonical_fingerprint(
            combination_identity
        ),
        "knowledge_item_ids": sorted(
            value for value in ids if value
        ),
        "components": components,
        "combined_scope": combined_scope,
        "evidence_summary": evidence_summary,
        "blocks": blocks,
        "warnings": warnings,
        "next_stage": (
            "complexity_budget"
            if eligible
            else "stop"
        ),
        "authority": {
            "candidate_creation": False,
            "automatic_test_start": False,
            "paper_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
    }
