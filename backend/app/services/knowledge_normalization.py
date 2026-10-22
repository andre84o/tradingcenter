from __future__ import annotations

import re
from typing import Any

from app.services.knowledge_bank import (
    ASSOCIATION_ONLY,
    INSUFFICIENT,
    OBSERVED,
    TESTED_NOT_SUPPORTED,
    TESTED_SUPPORTED,
    canonical_fingerprint,
    normalize_feature_name,
    to_json_compatible,
)


NORMALIZATION_VERSION = "knowledge-normalization-v1"

SUPPORTED_KNOWLEDGE_TYPES = frozenset(
    {
        "FEATURE_OUTCOME_ASSOCIATION",
        "FEATURE_LOSS_ASSOCIATION",
        "CANDIDATE_FAILURE_DIAGNOSIS",
        "ENTRY_FAILURE_FAMILY_OBSERVATION",
        "ENTRY_FAILURE_CLASSIFICATION_OBSERVATION",
        "STRATEGY_HISTORICAL_VALIDATION",
        "STRATEGY_REGIME_HISTORICAL_VALIDATION",
        "STRATEGY_FAMILY_VERDICT",
        "COUNTERFACTUAL_RULE_DECISION",
        "COUNTERFACTUAL_RULE_SYMBOL_RESULT",
        "PAPER_TRADE_FORWARD_SUMMARY",
        "PAPER_TRADE_REGIME_FORWARD_SUMMARY",
        "PAPER_SHADOW_FORWARD_RESULT",
    }
)

_ALLOWED_STATES = {
    OBSERVED,
    ASSOCIATION_ONLY,
    TESTED_SUPPORTED,
    TESTED_NOT_SUPPORTED,
    INSUFFICIENT,
}
_ALLOWED_EVIDENCE_TYPES = {
    "observation",
    "association",
    "historical_validation",
    "counterfactual",
    "paper_forward",
    "shadow_forward",
}
_ALLOWED_EFFECT_DIRECTIONS = {
    "positive",
    "negative",
    "neutral",
    "mixed",
    "unknown",
}
_QUALITY_ALIASES = {
    "low": "weak",
    "weak": "weak",
    "moderate": "medium",
    "medium": "medium",
    "high": "strong",
    "strong": "strong",
    "unknown": "unknown",
    "insufficient": "insufficient",
}
_SAFE_TOKEN = re.compile(r"[^a-z0-9._:-]+")
_TIMEFRAME = re.compile(r"^(?P<amount>\d+)(?P<unit>[mhd])$")


class KnowledgeNormalizationError(ValueError):
    pass


def _mapping(value: Any, *, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise KnowledgeNormalizationError(
            f"{field} must be an object"
        )
    return dict(value)


def _text(value: Any) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip()
    return normalized or None


def _token(value: Any) -> str | None:
    raw = _text(value)
    if raw is None:
        return None
    normalized = _SAFE_TOKEN.sub(
        "_",
        raw.lower(),
    ).strip("_")
    return normalized or None


def _string_list(
    value: Any,
    *,
    upper: bool = False,
    lower: bool = False,
) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, (list, tuple, set)):
        values = list(value)
    else:
        raise KnowledgeNormalizationError(
            "scope values must be strings or string arrays"
        )

    normalized: set[str] = set()
    for raw in values:
        text = str(raw or "").strip()
        if not text:
            continue
        if upper:
            text = text.upper()
        elif lower:
            text = text.lower()
        normalized.add(text)
    return sorted(normalized)


def _canonical_timeframe(value: Any) -> str:
    raw = str(value or "").strip().lower()
    match = _TIMEFRAME.fullmatch(raw)
    if match is None:
        raise KnowledgeNormalizationError(
            f"unsupported timeframe token: {value!r}"
        )
    amount = int(match.group("amount"))
    if amount <= 0:
        raise KnowledgeNormalizationError(
            f"timeframe must be positive: {value!r}"
        )
    unit = match.group("unit")
    minutes = amount
    if unit == "h":
        minutes *= 60
    elif unit == "d":
        minutes *= 1440
    return f"{minutes}m"


def _timeframes(value: Any) -> list[str]:
    raw = _string_list(value)
    normalized = {
        _canonical_timeframe(item)
        for item in raw
    }
    return sorted(
        normalized,
        key=lambda item: int(item[:-1]),
    )


def _scope(
    item: dict[str, Any],
) -> dict[str, Any]:
    scope = _mapping(item.get("scope"), field="scope")

    symbols = _string_list(
        item.get("symbol_scope"),
        upper=True,
    )
    scope_symbols = _string_list(
        scope.get("symbols"),
        upper=True,
    )
    if symbols != scope_symbols:
        raise KnowledgeNormalizationError(
            "symbol_scope disagrees with scope.symbols"
        )

    timeframes = _timeframes(
        item.get("timeframe_scope")
    )
    scope_timeframes = _timeframes(
        scope.get("timeframes")
    )
    if timeframes != scope_timeframes:
        raise KnowledgeNormalizationError(
            "timeframe_scope disagrees with scope.timeframes"
        )

    regimes = _string_list(
        item.get("regime_scope"),
        lower=True,
    )
    scope_regimes = _string_list(
        scope.get("regimes"),
        lower=True,
    )
    if regimes != scope_regimes:
        raise KnowledgeNormalizationError(
            "regime_scope disagrees with scope.regimes"
        )

    lineage = _text(
        item.get("lineage")
        if item.get("lineage") is not None
        else scope.get("lineage")
    )
    scope_lineage = _text(scope.get("lineage"))
    if (
        lineage is not None
        and scope_lineage is not None
        and lineage != scope_lineage
    ):
        raise KnowledgeNormalizationError(
            "lineage disagrees with scope.lineage"
        )

    strategy_version = _text(
        item.get("strategy_version")
        if item.get("strategy_version") is not None
        else scope.get("strategy_version")
    )
    scope_strategy_version = _text(
        scope.get("strategy_version")
    )
    if (
        strategy_version is not None
        and scope_strategy_version is not None
        and strategy_version != scope_strategy_version
    ):
        raise KnowledgeNormalizationError(
            "strategy_version disagrees with "
            "scope.strategy_version"
        )

    return {
        "symbols": symbols,
        "timeframes": timeframes,
        "regimes": regimes,
        "lineage": lineage,
        "strategy_version": strategy_version,
    }


def _dimension(
    *,
    knowledge_type: str,
    subject: dict[str, Any],
    claim: dict[str, Any],
) -> str:
    explicit = _token(subject.get("dimension"))
    if explicit in {"entry", "exit", "risk", "strategy"}:
        return explicit

    kind = _token(subject.get("kind")) or ""
    predicate = _token(claim.get("predicate")) or ""
    if (
        kind.startswith("entry_")
        or predicate.startswith("entry_")
        or knowledge_type.startswith("ENTRY_")
        or knowledge_type.startswith("COUNTERFACTUAL_RULE_")
    ):
        return "entry"
    if kind.startswith("exit_") or predicate.startswith("exit_"):
        return "exit"
    if kind.startswith("risk_") or predicate.startswith("risk_"):
        return "risk"
    if knowledge_type in {
        "CANDIDATE_FAILURE_DIAGNOSIS",
        "STRATEGY_HISTORICAL_VALIDATION",
        "STRATEGY_REGIME_HISTORICAL_VALIDATION",
        "STRATEGY_FAMILY_VERDICT",
        "PAPER_TRADE_FORWARD_SUMMARY",
        "PAPER_TRADE_REGIME_FORWARD_SUMMARY",
        "PAPER_SHADOW_FORWARD_RESULT",
    }:
        return "strategy"
    return "unspecified"


def _semantic_family(knowledge_type: str) -> str:
    if knowledge_type in {
        "FEATURE_OUTCOME_ASSOCIATION",
        "FEATURE_LOSS_ASSOCIATION",
    }:
        return "feature"
    if knowledge_type in {
        "ENTRY_FAILURE_FAMILY_OBSERVATION",
        "ENTRY_FAILURE_CLASSIFICATION_OBSERVATION",
    }:
        return "failure"
    if knowledge_type in {
        "COUNTERFACTUAL_RULE_DECISION",
        "COUNTERFACTUAL_RULE_SYMBOL_RESULT",
    }:
        return "rule"
    if knowledge_type == "PAPER_SHADOW_FORWARD_RESULT":
        return "strategy_comparison"
    return "strategy"


def _concept_key(
    *,
    knowledge_type: str,
    subject: dict[str, Any],
    item: dict[str, Any],
    scope: dict[str, Any],
) -> str:
    kind = _token(subject.get("kind")) or ""

    if knowledge_type == "STRATEGY_FAMILY_VERDICT":
        if kind != "strategy_family":
            raise KnowledgeNormalizationError(
                "strategy family verdict requires subject.kind=strategy_family"
            )
        family = _token(subject.get("strategy_family"))
        if family is None:
            raise KnowledgeNormalizationError(
                "strategy family verdict requires subject.strategy_family"
            )
        if _token(item.get("subject_key")) != f"strategy_family:{family}":
            raise KnowledgeNormalizationError(
                "strategy family verdict subject_key disagrees with subject.strategy_family"
            )
        return f"strategy_family:{family}"

    if kind == "feature":
        feature = normalize_feature_name(
            str(subject.get("feature_key") or "")
        )
        return f"feature:{feature}"

    if kind == "counterfactual_rule":
        family = _token(subject.get("rule_family"))
        if family is None:
            raise KnowledgeNormalizationError(
                "counterfactual rule_family is required"
            )
        return f"rule:{family}"

    if kind == "entry_failure_family":
        family = _token(subject.get("family"))
        if family is None:
            raise KnowledgeNormalizationError(
                "entry failure family is required"
            )
        return f"failure_family:{family}"

    if kind == "entry_failure_classification":
        classification = _token(
            subject.get("classification")
        )
        if classification is None:
            raise KnowledgeNormalizationError(
                "entry failure classification is required"
            )
        return f"failure_classification:{classification}"

    if knowledge_type in {
        "CANDIDATE_FAILURE_DIAGNOSIS",
        "STRATEGY_HISTORICAL_VALIDATION",
        "STRATEGY_REGIME_HISTORICAL_VALIDATION",
        "PAPER_TRADE_FORWARD_SUMMARY",
        "PAPER_TRADE_REGIME_FORWARD_SUMMARY",
        "PAPER_SHADOW_FORWARD_RESULT",
    }:
        lineage = _token(
            scope.get("lineage")
            or subject.get("lineage")
            or item.get("lineage")
        )
        if lineage is not None:
            return f"strategy:{lineage}"

    subject_key = _token(item.get("subject_key"))
    if subject_key is None:
        raise KnowledgeNormalizationError(
            "subject_key is required"
        )
    return subject_key


def _quality(value: Any) -> str:
    raw = str(value or "unknown").strip().lower()
    if raw not in _QUALITY_ALIASES:
        raise KnowledgeNormalizationError(
            f"unsupported evidence quality: {value!r}"
        )
    return _QUALITY_ALIASES[raw]


def _sample_size(value: Any) -> int:
    try:
        sample_size = int(value or 0)
    except (TypeError, ValueError) as exc:
        raise KnowledgeNormalizationError(
            "sample_size must be an integer"
        ) from exc
    if sample_size < 0:
        raise KnowledgeNormalizationError(
            "sample_size cannot be negative"
        )
    return sample_size


def _causal_level(
    *,
    evidence_type: str,
    evidence_state: str,
) -> str:
    if evidence_type == "counterfactual":
        return "counterfactual"
    if (
        evidence_type == "association"
        or evidence_state == ASSOCIATION_ONLY
    ):
        return "association_only"
    return "descriptive"


def _rule_fields(
    *,
    subject: dict[str, Any],
    claim: dict[str, Any],
) -> dict[str, Any]:
    operator = _text(claim.get("operator"))
    value = to_json_compatible(claim.get("value"))
    threshold = to_json_compatible(
        subject.get("threshold_pct")
        if subject.get("threshold_pct") is not None
        else claim.get("threshold")
    )

    range_value = claim.get("range")
    normalized_range = (
        to_json_compatible(range_value)
        if isinstance(range_value, dict)
        else None
    )

    return {
        "operator": operator,
        "value": value,
        "threshold": threshold,
        "range": normalized_range,
    }


def normalize_knowledge_item(
    item: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise KnowledgeNormalizationError(
            "knowledge item must be an object"
        )

    knowledge_type = str(
        item.get("knowledge_type") or ""
    ).strip()
    if knowledge_type not in SUPPORTED_KNOWLEDGE_TYPES:
        raise KnowledgeNormalizationError(
            "unsupported knowledge_type: "
            f"{knowledge_type or 'missing'}"
        )

    subject = _mapping(
        item.get("subject"),
        field="subject",
    )
    claim = _mapping(
        item.get("claim"),
        field="claim",
    )
    scope = _scope(item)

    evidence_state = str(
        item.get("evidence_state") or ""
    ).strip()
    if evidence_state not in _ALLOWED_STATES:
        raise KnowledgeNormalizationError(
            f"unsupported evidence_state: {evidence_state!r}"
        )

    evidence_type = str(
        item.get("evidence_type") or ""
    ).strip().lower()
    if evidence_type not in _ALLOWED_EVIDENCE_TYPES:
        raise KnowledgeNormalizationError(
            f"unsupported evidence_type: {evidence_type!r}"
        )

    effect_direction = str(
        item.get("effect_direction") or "unknown"
    ).strip().lower()
    if effect_direction not in _ALLOWED_EFFECT_DIRECTIONS:
        raise KnowledgeNormalizationError(
            "unsupported effect_direction: "
            f"{effect_direction!r}"
        )

    feature = None
    if _token(subject.get("kind")) == "feature":
        feature = normalize_feature_name(
            str(subject.get("feature_key") or "")
        )

    rule_family = _token(subject.get("rule_family"))
    direction = _token(claim.get("direction"))
    rule = _rule_fields(
        subject=subject,
        claim=claim,
    )
    dimension = _dimension(
        knowledge_type=knowledge_type,
        subject=subject,
        claim=claim,
    )
    semantic_family = _semantic_family(knowledge_type)
    concept_key = _concept_key(
        knowledge_type=knowledge_type,
        subject=subject,
        item=item,
        scope=scope,
    )

    strategy_type = _text(subject.get("strategy_type"))
    provenance = (
        item.get("provenance")
        if isinstance(item.get("provenance"), dict)
        else {}
    )
    if strategy_type is None:
        strategy_type = _text(
            provenance.get("candidate_strategy_type")
            or provenance.get("challenger_strategy_type")
        )

    claim_view = {
        "predicate": _token(claim.get("predicate")),
        "scope_kind": _token(claim.get("scope_kind")),
        "descriptive_only": bool(
            claim.get("descriptive_only", False)
        ),
    }

    comparison_identity = {
        "semantic_family": semantic_family,
        "concept_key": concept_key,
        "feature": feature,
        "rule_family": rule_family,
        "dimension": dimension,
        "operator": rule["operator"],
        "value": rule["value"],
        "threshold": rule["threshold"],
        "range": rule["range"],
        "symbols": scope["symbols"],
        "timeframes": scope["timeframes"],
        "regimes": scope["regimes"],
        "lineage": scope["lineage"],
        "strategy_version": scope["strategy_version"],
        "strategy_type": strategy_type,
    }
    concept_identity = {
        "semantic_family": semantic_family,
        "concept_key": concept_key,
        "feature": feature,
        "rule_family": rule_family,
        "dimension": dimension,
        "operator": rule["operator"],
        "value": rule["value"],
        "threshold": rule["threshold"],
        "range": rule["range"],
    }

    normalized = {
        "normalization_version": NORMALIZATION_VERSION,
        "knowledge_item_id": (
            str(item.get("id"))
            if item.get("id") is not None
            else None
        ),
        "knowledge_type": knowledge_type,
        "semantic_family": semantic_family,
        "concept_key": concept_key,
        "concept_fingerprint": canonical_fingerprint(
            concept_identity
        ),
        "semantic_fingerprint": canonical_fingerprint(
            comparison_identity
        ),
        "feature": feature,
        "rule_family": rule_family,
        "direction": direction,
        "operator": rule["operator"],
        "threshold": rule["threshold"],
        "range": rule["range"],
        "rule_value": rule["value"],
        "dimension": dimension,
        "symbols": scope["symbols"],
        "timeframes": scope["timeframes"],
        "regimes": scope["regimes"],
        "lineage": scope["lineage"],
        "strategy_version": scope["strategy_version"],
        "strategy_type": strategy_type,
        "claim": claim_view,
        "evidence": {
            "state": evidence_state,
            "type": evidence_type,
            "effect_direction": effect_direction,
            "quality": _quality(
                item.get("evidence_quality")
            ),
            "confidence": _quality(
                item.get("evidence_quality")
            ),
            "sample_size": _sample_size(
                item.get("sample_size")
            ),
            "causal_level": _causal_level(
                evidence_type=evidence_type,
                evidence_state=evidence_state,
            ),
        },
        "provenance": {
            "source_kind": _text(item.get("source_kind")),
            "source_id": _text(item.get("source_id")),
            "source_fingerprint": _text(
                item.get("source_fingerprint")
            ),
            "claim_fingerprint": _text(
                item.get("claim_fingerprint")
            ),
            "projector_name": _text(
                item.get("projector_name")
            ),
            "projector_version": _text(
                item.get("projector_version")
            ),
        },
    }

    required_provenance = (
        "source_kind",
        "source_id",
        "source_fingerprint",
        "claim_fingerprint",
        "projector_name",
        "projector_version",
    )
    missing = [
        field
        for field in required_provenance
        if not normalized["provenance"].get(field)
    ]
    if missing:
        raise KnowledgeNormalizationError(
            "missing immutable provenance fields: "
            + ",".join(missing)
        )

    normalized["normalization_fingerprint"] = (
        canonical_fingerprint(
            {
                key: value
                for key, value in normalized.items()
                if key
                not in {
                    "knowledge_item_id",
                    "normalization_fingerprint",
                }
            }
        )
    )
    return normalized


def normalize_knowledge_items(
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    normalized = [
        normalize_knowledge_item(dict(item))
        for item in items
    ]
    normalized.sort(
        key=lambda item: (
            item["concept_key"],
            item["semantic_fingerprint"],
            str(item.get("knowledge_item_id") or ""),
        )
    )
    return normalized


def build_normalization_report(
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    normalized: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []

    for item in items:
        try:
            normalized.append(
                normalize_knowledge_item(dict(item))
            )
        except (
            KnowledgeNormalizationError,
            TypeError,
            ValueError,
        ) as exc:
            blocked.append(
                {
                    "knowledge_item_id": (
                        str(item.get("id"))
                        if isinstance(item, dict)
                        and item.get("id") is not None
                        else None
                    ),
                    "knowledge_type": (
                        str(item.get("knowledge_type") or "")
                        if isinstance(item, dict)
                        else ""
                    ),
                    "reason": str(exc),
                }
            )

    type_counts: dict[str, int] = {}
    family_counts: dict[str, int] = {}
    for item in normalized:
        knowledge_type = item["knowledge_type"]
        family = item["semantic_family"]
        type_counts[knowledge_type] = (
            type_counts.get(knowledge_type, 0) + 1
        )
        family_counts[family] = (
            family_counts.get(family, 0) + 1
        )

    return {
        "normalization_version": NORMALIZATION_VERSION,
        "input_count": len(items),
        "normalized_count": len(normalized),
        "blocked_count": len(blocked),
        "all_current_items_normalizable": not blocked,
        "knowledge_type_counts": dict(
            sorted(type_counts.items())
        ),
        "semantic_family_counts": dict(
            sorted(family_counts.items())
        ),
        "blocked": blocked,
        "authority": {
            "candidate_creation": False,
            "paper": False,
            "promotion": False,
            "live": False,
        },
    }
