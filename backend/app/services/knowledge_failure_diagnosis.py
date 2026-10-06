from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
import re
from typing import Any

from app.services.knowledge_bank import (
    ASSOCIATION_ONLY,
    INSUFFICIENT,
    OBSERVED,
    canonical_fingerprint,
    normalize_feature_name,
)


PROJECTOR_NAME = "failure-diagnosis"
PROJECTOR_VERSION = "v1"
SOURCE_KIND = "research_candidate_diagnosis"

_SAFE_TOKEN = re.compile(r"[^a-z0-9._:-]+")


def _token(value: Any, *, fallback: str) -> str:
    normalized = _SAFE_TOKEN.sub(
        "_",
        str(value or "").strip().lower(),
    ).strip("_")
    return normalized or fallback


def _int(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _diagnostic_summary(
    diagnosis: dict[str, Any],
) -> dict[str, Any]:
    summary = diagnosis.get("summary")
    normalized = (
        deepcopy(summary)
        if isinstance(summary, dict)
        else {}
    )
    normalized.pop("counterfactual_recommendations", None)
    normalized.pop("recommendation_policy_version", None)
    return normalized


def failure_diagnosis_source_fingerprint(
    *,
    diagnosis: dict[str, Any],
) -> str:
    return canonical_fingerprint(
        {
            "id": diagnosis.get("id"),
            "candidate_id": diagnosis.get("candidate_id"),
            "diagnosis_version": diagnosis.get(
                "diagnosis_version"
            ),
            "validation_fingerprint": diagnosis.get(
                "validation_fingerprint"
            ),
            "status": diagnosis.get("status"),
            "summary": _diagnostic_summary(diagnosis),
        }
    )


def projection_run_key(
    *,
    source_id: str,
    source_fingerprint: str,
) -> str:
    return canonical_fingerprint(
        {
            "projector_name": PROJECTOR_NAME,
            "projector_version": PROJECTOR_VERSION,
            "source_kind": SOURCE_KIND,
            "source_id": source_id,
            "source_fingerprint": source_fingerprint,
        }
    )


def _timeframe_scope(
    candidate: dict[str, Any],
) -> list[str]:
    genome = candidate.get("genome")
    if not isinstance(genome, dict) or not genome:
        return []
    try:
        from app.services.strategy_registry import (
            required_timeframes_for_genome,
        )

        values = {
            int(value)
            for value in required_timeframes_for_genome(
                genome
            )
            if int(value) > 0
        }
    except (KeyError, TypeError, ValueError):
        return []
    return [f"{value}m" for value in sorted(values)]


def _symbols(summary: dict[str, Any]) -> list[str]:
    overall = summary.get("overall_diagnosis")
    overall = (
        overall
        if isinstance(overall, dict)
        else {}
    )
    raw = overall.get("symbols")
    if not isinstance(raw, list):
        return []
    return sorted(
        {
            str(value).strip()
            for value in raw
            if str(value or "").strip()
        }
    )


def _evidence_quality(
    summary: dict[str, Any],
) -> str:
    confidence = summary.get("diagnosis_confidence")
    confidence = (
        confidence
        if isinstance(confidence, dict)
        else {}
    )
    level = str(
        confidence.get("level") or ""
    ).strip().lower()
    return {
        "low": "weak",
        "moderate": "medium",
        "high": "strong",
    }.get(level, "unknown")


def _scope(
    *,
    candidate: dict[str, Any],
    symbols: list[str],
    timeframes: list[str],
    regimes: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "symbols": symbols,
        "timeframes": timeframes,
        "regimes": regimes or [],
        "lineage": candidate.get("lineage"),
        "strategy_version": None,
    }


def _base_item(
    *,
    diagnosis: dict[str, Any],
    candidate: dict[str, Any],
    source_id: str,
    source_fingerprint: str,
    knowledge_type: str,
    subject_key: str,
    subject: dict[str, Any],
    claim: dict[str, Any],
    scope: dict[str, Any],
    evidence_state: str,
    evidence_type: str,
    effect_direction: str,
    evidence_quality: str,
    sample_size: int,
    metrics: dict[str, Any],
) -> dict[str, Any]:
    claim_fingerprint = canonical_fingerprint(
        {
            "subject": subject,
            "claim": claim,
            "scope": scope,
        }
    )
    return {
        "knowledge_type": knowledge_type,
        "subject_key": subject_key,
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": scope["symbols"],
        "timeframe_scope": scope["timeframes"],
        "regime_scope": scope["regimes"],
        "lineage": candidate.get("lineage"),
        "strategy_version": None,
        "strategy_version_id": None,
        "evidence_state": evidence_state,
        "evidence_type": evidence_type,
        "effect_direction": effect_direction,
        "evidence_quality": evidence_quality,
        "sample_size": sample_size,
        "metrics": metrics,
        "evidence_period_start": None,
        "evidence_period_end": None,
        "source_kind": SOURCE_KIND,
        "source_id": source_id,
        "source_fingerprint": source_fingerprint,
        "claim_fingerprint": claim_fingerprint,
        "projector_name": PROJECTOR_NAME,
        "projector_version": PROJECTOR_VERSION,
        "provenance": {
            "diagnosis_id": source_id,
            "candidate_id": str(
                diagnosis.get("candidate_id") or ""
            ),
            "diagnosis_version": diagnosis.get(
                "diagnosis_version"
            ),
            "validation_fingerprint": diagnosis.get(
                "validation_fingerprint"
            ),
            "candidate_title": candidate.get("title"),
            "candidate_strategy_type": candidate.get(
                "strategy_type"
            ),
            "candidate_status": candidate.get("status"),
            "counterfactual_recommendations_projected": False,
        },
    }


def _feature_effect_direction(
    association: dict[str, Any],
) -> str:
    correlation = _decimal(
        association.get("correlation_with_loss")
    )
    if correlation is None:
        delta = _decimal(
            association.get("loss_minus_win_mean")
        )
        correlation = delta
    if correlation is None:
        return "unknown"
    if correlation > 0:
        return "negative"
    if correlation < 0:
        return "positive"
    return "neutral"


def _feature_direction_label(
    effect_direction: str,
) -> str:
    return {
        "negative": "higher_value_associated_with_loss",
        "positive": "higher_value_associated_with_win",
        "neutral": "no_direction",
    }.get(effect_direction, "unknown")


def build_failure_diagnosis_items(
    *,
    diagnosis: dict[str, Any],
    candidate: dict[str, Any],
) -> tuple[str, str, list[dict[str, Any]]]:
    source_id = str(diagnosis.get("id") or "").strip()
    if not source_id:
        raise ValueError("candidate diagnosis id is required")
    if str(diagnosis.get("status") or "").strip().lower() != "completed":
        raise ValueError(
            "failure diagnosis knowledge requires a completed diagnosis"
        )

    candidate_id = str(candidate.get("id") or "").strip()
    if not candidate_id:
        raise ValueError("strategy candidate id is required")
    if candidate_id != str(
        diagnosis.get("candidate_id") or ""
    ).strip():
        raise ValueError(
            "diagnosis candidate_id does not match candidate"
        )
    if str(candidate.get("status") or "").strip().lower() != "rejected":
        raise ValueError(
            "failure diagnosis knowledge requires a rejected candidate"
        )

    summary = _diagnostic_summary(diagnosis)
    overall = summary.get("overall_diagnosis")
    overall = (
        overall
        if isinstance(overall, dict)
        else {}
    )
    entry_analysis = summary.get("entry_analysis")
    entry_analysis = (
        entry_analysis
        if isinstance(entry_analysis, dict)
        else {}
    )
    entry_failure = entry_analysis.get(
        "entry_failure_analyzer"
    )
    entry_failure = (
        entry_failure
        if isinstance(entry_failure, dict)
        else {}
    )
    symbols = _symbols(summary)
    candidate_timeframes = _timeframe_scope(candidate)
    quality = _evidence_quality(summary)
    source_fingerprint = (
        failure_diagnosis_source_fingerprint(
            diagnosis=diagnosis
        )
    )
    run_key = projection_run_key(
        source_id=source_id,
        source_fingerprint=source_fingerprint,
    )

    candidate_subject = {
        "kind": "strategy_candidate",
        "candidate_id": candidate_id,
        "lineage": candidate.get("lineage"),
        "strategy_type": candidate.get("strategy_type"),
    }
    candidate_scope = _scope(
        candidate=candidate,
        symbols=symbols,
        timeframes=candidate_timeframes,
    )
    items = [
        _base_item(
            diagnosis=diagnosis,
            candidate=candidate,
            source_id=source_id,
            source_fingerprint=source_fingerprint,
            knowledge_type="CANDIDATE_FAILURE_DIAGNOSIS",
            subject_key=f"candidate:{candidate_id}",
            subject=candidate_subject,
            claim={
                "predicate": "candidate_failure_diagnosis",
                "candidate_status": "rejected",
                "causality_proven": False,
            },
            scope=candidate_scope,
            evidence_state=OBSERVED,
            evidence_type="observation",
            effect_direction="negative",
            evidence_quality=quality,
            sample_size=_int(overall.get("trade_count")),
            metrics={
                "overall_diagnosis": overall,
                "diagnosis_confidence": summary.get(
                    "diagnosis_confidence"
                ),
                "source_failure_counts": entry_failure.get(
                    "source_failure_counts"
                ),
                "primary_entry_failure_counts": (
                    entry_failure.get(
                        "primary_entry_failure_counts"
                    )
                ),
                "diagnostic_tag_counts": entry_failure.get(
                    "diagnostic_tag_counts"
                ),
                "missing_feature_counts": entry_failure.get(
                    "missing_feature_counts"
                ),
                "regime_analysis": summary.get(
                    "regime_analysis"
                ),
                "symbol_analysis": summary.get(
                    "symbol_analysis"
                ),
            },
        )
    ]

    family_rows = entry_failure.get(
        "failure_family_coverage"
    )
    family_rows = (
        family_rows
        if isinstance(family_rows, list)
        else []
    )
    primary_counts = entry_failure.get(
        "primary_entry_failure_counts"
    )
    primary_counts = (
        primary_counts
        if isinstance(primary_counts, dict)
        else {}
    )
    tag_counts = entry_failure.get(
        "diagnostic_tag_counts"
    )
    tag_counts = (
        tag_counts
        if isinstance(tag_counts, dict)
        else {}
    )
    known_families: set[str] = set()

    for raw in family_rows:
        if not isinstance(raw, dict):
            continue
        family = str(raw.get("family") or "").strip()
        if not family:
            continue
        known_families.add(family)
        testable = _int(raw.get("testable_trades"))
        tagged = _int(raw.get("tagged_trades"))
        state = (
            INSUFFICIENT
            if testable == 0
            else OBSERVED
        )
        effect = (
            "unknown"
            if testable == 0
            else (
                "negative"
                if tagged > 0
                else "neutral"
            )
        )
        items.append(
            _base_item(
                diagnosis=diagnosis,
                candidate=candidate,
                source_id=source_id,
                source_fingerprint=source_fingerprint,
                knowledge_type=(
                    "ENTRY_FAILURE_FAMILY_OBSERVATION"
                ),
                subject_key=(
                    "entry_failure_family:"
                    f"{_token(family, fallback='unknown')}"
                ),
                subject={
                    "kind": "entry_failure_family",
                    "family": family,
                },
                claim={
                    "predicate": (
                        "entry_failure_family_incidence"
                    ),
                    "status": (
                        "untestable"
                        if testable == 0
                        else (
                            "observed"
                            if tagged > 0
                            else "not_observed_within_testable"
                        )
                    ),
                    "causal_interpretation_allowed": False,
                },
                scope=candidate_scope,
                evidence_state=state,
                evidence_type="observation",
                effect_direction=effect,
                evidence_quality=quality,
                sample_size=testable,
                metrics={
                    **raw,
                    "primary_count": _int(
                        primary_counts.get(family)
                    ),
                    "diagnostic_tag_count": _int(
                        tag_counts.get(family)
                    ),
                    "eligible_no_opportunity_losses": _int(
                        entry_failure.get(
                            "entry_failure_eligible_no_opportunity_losses"
                        )
                    ),
                },
            )
        )

    for classification, count_raw in sorted(
        primary_counts.items()
    ):
        classification = str(classification).strip()
        count = _int(count_raw)
        if (
            not classification
            or classification in known_families
            or count <= 0
        ):
            continue
        items.append(
            _base_item(
                diagnosis=diagnosis,
                candidate=candidate,
                source_id=source_id,
                source_fingerprint=source_fingerprint,
                knowledge_type=(
                    "ENTRY_FAILURE_CLASSIFICATION_OBSERVATION"
                ),
                subject_key=(
                    "entry_failure_classification:"
                    f"{_token(classification, fallback='unknown')}"
                ),
                subject={
                    "kind": "entry_failure_classification",
                    "classification": classification,
                },
                claim={
                    "predicate": (
                        "primary_entry_failure_classification"
                    ),
                    "status": "observed",
                    "causal_interpretation_allowed": False,
                },
                scope=candidate_scope,
                evidence_state=(
                    INSUFFICIENT
                    if classification
                    == "INSUFFICIENT_ENTRY_FEATURES"
                    else OBSERVED
                ),
                evidence_type="observation",
                effect_direction="unknown",
                evidence_quality=quality,
                sample_size=count,
                metrics={
                    "count": count,
                    "eligible_no_opportunity_losses": _int(
                        entry_failure.get(
                            "entry_failure_eligible_no_opportunity_losses"
                        )
                    ),
                },
            )
        )

    behaviors = entry_analysis.get("rule_behavior")
    behaviors = (
        behaviors
        if isinstance(behaviors, list)
        else []
    )
    behavior_by_rule = {
        str(row.get("rule_id")): row
        for row in behaviors
        if isinstance(row, dict)
        and str(row.get("rule_id") or "")
    }
    associations = summary.get(
        "feature_loss_association"
    )
    associations = (
        associations
        if isinstance(associations, list)
        else []
    )

    for raw in associations:
        if not isinstance(raw, dict):
            continue
        feature = str(raw.get("feature") or "").strip()
        if not feature:
            continue
        status = str(raw.get("status") or "").strip()
        state = (
            ASSOCIATION_ONLY
            if status == "association_only"
            else INSUFFICIENT
        )
        effect = (
            _feature_effect_direction(raw)
            if state == ASSOCIATION_ONLY
            else "unknown"
        )
        behavior = behavior_by_rule.get(
            str(raw.get("rule_id") or ""),
            {},
        )
        winner_samples = _int(
            raw.get(
                "winner_samples",
                behavior.get("winner_samples"),
            )
        )
        loser_samples = _int(
            raw.get(
                "loser_samples",
                behavior.get("loser_samples"),
            )
        )
        timeframe = _int(raw.get("timeframe_minutes"))
        feature_scope = _scope(
            candidate=candidate,
            symbols=symbols,
            timeframes=(
                [f"{timeframe}m"]
                if timeframe > 0
                else []
            ),
        )
        normalized_feature = normalize_feature_name(
            feature
        )
        items.append(
            _base_item(
                diagnosis=diagnosis,
                candidate=candidate,
                source_id=source_id,
                source_fingerprint=source_fingerprint,
                knowledge_type="FEATURE_LOSS_ASSOCIATION",
                subject_key=f"feature:{normalized_feature}",
                subject={
                    "kind": "feature",
                    "feature_key": normalized_feature,
                    "dimension": "entry",
                },
                claim={
                    "predicate": "feature_loss_association",
                    "diagnostic_status": status,
                    "direction": _feature_direction_label(
                        effect
                    ),
                    "rule_id": raw.get("rule_id"),
                    "operator": raw.get("operator"),
                    "value": raw.get("value"),
                    "causal_interpretation_allowed": False,
                },
                scope=feature_scope,
                evidence_state=state,
                evidence_type="association",
                effect_direction=effect,
                evidence_quality=quality,
                sample_size=(
                    winner_samples + loser_samples
                ),
                metrics={
                    "association": raw,
                    "rule_behavior": behavior,
                },
            )
        )

    return source_fingerprint, run_key, items
