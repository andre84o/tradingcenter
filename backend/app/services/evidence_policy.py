from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any
from uuid import UUID


EVIDENCE_POLICY_VERSION = "evidence-policy-v1"
EVIDENCE_POLICY_MODE = "replication-structure-v1"


class EvidencePolicyError(RuntimeError):
    pass


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _comparable_finding(row: dict[str, Any]) -> bool:
    direction = str(row.get("direction") or "")
    effect = _decimal(row.get("effect_size"))
    return (
        row.get("status") != "no_data"
        and direction in {"higher_in_wins", "lower_in_wins"}
        and effect is not None
        and effect != 0
        and int(row.get("winner_samples") or 0) > 0
        and int(row.get("loser_samples") or 0) > 0
    )


def _compatible_run(
    primary: dict[str, Any],
    candidate: dict[str, Any],
) -> bool:
    if str(candidate.get("id")) == str(primary.get("id")):
        return False
    if candidate.get("data_source") != "historical_validation":
        return False
    if not candidate.get("research_experiment_id"):
        return False
    if (
        str(candidate.get("research_experiment_id"))
        == str(primary.get("research_experiment_id"))
    ):
        return False
    identity_fields = (
        "lineage",
        "strategy_version",
        "analyzer_version",
        "analysis_policy_version",
        "feature_registry_version",
    )
    return all(
        candidate.get(field) == primary.get(field)
        for field in identity_fields
    )



def _time(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _same_symbol_period_is_independent(
    primary: dict[str, Any],
    candidate: dict[str, Any],
) -> bool:
    primary_start = _time(
        primary.get("research_evaluation_start")
    )
    primary_end = _time(
        primary.get("research_evaluation_end")
    )
    candidate_start = _time(
        candidate.get("research_evaluation_start")
    )
    candidate_end = _time(
        candidate.get("research_evaluation_end")
    )
    if (
        primary_start is None
        or primary_end is None
        or candidate_start is None
        or candidate_end is None
    ):
        return False
    return (
        candidate_end <= primary_start
        or candidate_start >= primary_end
    )


def _evidence_fingerprint(
    *,
    analysis_run_ids: list[str],
) -> str:
    payload = json.dumps(
        {
            "evidence_policy_version": EVIDENCE_POLICY_VERSION,
            "analysis_run_ids": sorted(analysis_run_ids),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def _analysis_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    result = _dict(row.get("result_json"))
    return {
        "run_id": str(row.get("id")),
        "research_experiment_id": (
            str(row["research_experiment_id"])
            if row.get("research_experiment_id")
            else None
        ),
        "symbol": row.get("symbol"),
        "research_evaluation_start": (
            _time(row.get("research_evaluation_start")).isoformat()
            if _time(row.get("research_evaluation_start"))
            else None
        ),
        "research_evaluation_end": (
            _time(row.get("research_evaluation_end")).isoformat()
            if _time(row.get("research_evaluation_end"))
            else None
        ),
        "sample_size": int(row.get("sample_size") or 0),
        "windows_observed": int(row.get("windows_observed") or 0),
        "comparisons_performed": int(
            row.get("comparisons_performed") or 0
        ),
        "evidence_quality": row.get("evidence_quality"),
        "multiple_comparisons_method": row.get(
            "multiple_comparisons_method"
        ),
        "regimes_observed": result.get("regimes_observed") or [],
        "volatility_regimes_observed": (
            result.get("volatility_regimes_observed") or []
        ),
    }


async def evaluate_learning_evidence_policy(
    *,
    learning_analysis_run_id: UUID,
    learning_repository: Any,
) -> dict[str, Any]:
    primary = await learning_repository.get_analysis_run(
        run_id=learning_analysis_run_id
    )
    if primary is None:
        raise EvidencePolicyError(
            f"Learning analysis not found: {learning_analysis_run_id}"
        )

    primary_findings = await learning_repository.get_analysis_findings(
        run_id=learning_analysis_run_id
    )

    lineage = primary.get("lineage")
    all_runs = await learning_repository.get_analysis_runs(
        lineage=lineage,
        symbol=None,
        data_source="historical_validation",
        evidence_quality=None,
        limit=200,
    )
    peers = [
        row
        for row in all_runs
        if _compatible_run(primary, row)
    ]

    primary_symbol = str(primary.get("symbol") or "")
    same_symbol_candidates = [
        row
        for row in peers
        if str(row.get("symbol") or "") == primary_symbol
    ]
    same_symbol_peers = [
        row
        for row in same_symbol_candidates
        if _same_symbol_period_is_independent(primary, row)
    ]
    overlapping_same_symbol_peers = [
        row
        for row in same_symbol_candidates
        if row not in same_symbol_peers
    ]
    cross_symbol_peers = [
        row
        for row in peers
        if str(row.get("symbol") or "")
        and str(row.get("symbol") or "") != primary_symbol
    ]

    peer_findings: dict[str, dict[str, dict[str, Any]]] = {}
    for peer in peers:
        peer_id = str(peer["id"])
        rows = await learning_repository.get_analysis_findings(
            run_id=UUID(peer_id)
        )
        peer_findings[peer_id] = {
            str(item.get("feature_name")): item
            for item in rows
            if _comparable_finding(item)
        }

    primary_features = {
        str(item.get("feature_name")): item
        for item in primary_findings
        if _comparable_finding(item)
    }

    feature_evidence: list[dict[str, Any]] = []
    supported_features: list[str] = []
    primary_sample_size = int(primary.get("sample_size") or 0)

    for feature_name, finding in sorted(primary_features.items()):
        direction = str(finding["direction"])
        same_matches: list[str] = []
        cross_matches: list[str] = []

        for peer in same_symbol_peers:
            peer_id = str(peer["id"])
            peer_finding = peer_findings.get(peer_id, {}).get(
                feature_name
            )
            if (
                peer_finding is not None
                and peer_finding.get("direction") == direction
            ):
                same_matches.append(peer_id)

        for peer in cross_symbol_peers:
            peer_id = str(peer["id"])
            peer_finding = peer_findings.get(peer_id, {}).get(
                feature_name
            )
            if (
                peer_finding is not None
                and peer_finding.get("direction") == direction
            ):
                cross_matches.append(peer_id)

        observed_samples = (
            int(finding.get("winner_samples") or 0)
            + int(finding.get("loser_samples") or 0)
        )
        coverage_pct = (
            round(
                observed_samples / primary_sample_size * 100,
                2,
            )
            if primary_sample_size > 0
            else None
        )
        replicated = bool(same_matches)
        cross_confirmed = bool(cross_matches)
        if replicated and cross_confirmed:
            supported_features.append(feature_name)

        feature_evidence.append(
            {
                "feature": feature_name,
                "direction": direction,
                "effect_size": (
                    str(finding.get("effect_size"))
                    if finding.get("effect_size") is not None
                    else None
                ),
                "direction_consistency": (
                    str(finding.get("direction_consistency"))
                    if finding.get("direction_consistency") is not None
                    else None
                ),
                "primary_feature_coverage_pct": coverage_pct,
                "primary_partitions_observed": int(
                    finding.get("partitions_observed") or 0
                ),
                "same_symbol_replicated": replicated,
                "same_symbol_matching_run_ids": same_matches,
                "cross_symbol_confirmed": cross_confirmed,
                "cross_symbol_matching_run_ids": cross_matches,
            }
        )

    blocking_reasons: list[dict[str, str]] = []
    reasons: list[dict[str, str]] = []

    if primary.get("data_source") != "historical_validation":
        blocking_reasons.append(
            {
                "code": "historical_validation_required",
                "message": (
                    "Evidence Policy v1 only evaluates immutable "
                    "historical_validation analyses."
                ),
            }
        )
    if not primary.get("research_experiment_id"):
        blocking_reasons.append(
            {
                "code": "research_experiment_provenance_missing",
                "message": (
                    "The primary Learning Analysis is not linked to a "
                    "Research Experiment."
                ),
            }
        )
    if primary_sample_size <= 0:
        blocking_reasons.append(
            {
                "code": "sample_data_missing",
                "message": "The primary analysis contains no samples.",
            }
        )
    if int(primary.get("comparisons_performed") or 0) <= 0:
        blocking_reasons.append(
            {
                "code": "feature_comparisons_missing",
                "message": (
                    "The primary analysis contains no winner/loser "
                    "feature comparisons."
                ),
            }
        )
    if not primary_features:
        blocking_reasons.append(
            {
                "code": "comparable_findings_missing",
                "message": (
                    "The primary analysis contains no comparable "
                    "directional findings."
                ),
            }
        )

    if not same_symbol_peers:
        if overlapping_same_symbol_peers:
            reasons.append(
                {
                    "code": (
                        "same_symbol_replication_period_overlap"
                    ),
                    "message": (
                        "Same-symbol analyses exist, but their Research "
                        "Experiment evaluation periods overlap the "
                        "primary period and are not independent "
                        "replications in evidence-policy-v1."
                    ),
                }
            )
        else:
            reasons.append(
                {
                    "code": "same_symbol_replication_missing",
                    "message": (
                        "No independent same-symbol Learning Analysis "
                        "replication is available yet."
                    ),
                }
            )
    if not cross_symbol_peers:
        reasons.append(
            {
                "code": "cross_symbol_confirmation_missing",
                "message": (
                    "No compatible cross-symbol Learning Analysis "
                    "confirmation is available yet."
                ),
            }
        )
    if same_symbol_peers and cross_symbol_peers and not supported_features:
        reasons.append(
            {
                "code": "replicated_feature_direction_missing",
                "message": (
                    "No feature currently reproduces the same direction "
                    "in both same-symbol replication and cross-symbol "
                    "confirmation."
                ),
            }
        )

    if blocking_reasons:
        status = "DATA_QUALITY_BLOCKED"
        reasons = blocking_reasons + reasons
    elif (
        same_symbol_peers
        and cross_symbol_peers
        and supported_features
    ):
        status = "EVIDENCE_SUPPORTED"
        reasons = [
            {
                "code": "replication_structure_satisfied",
                "message": (
                    "At least one feature direction is reproduced in an "
                    "independent same-symbol experiment and confirmed "
                    "on another symbol."
                ),
            }
        ]
    else:
        status = "NOT_ENOUGH_EVIDENCE"

    analysis_run_ids = [str(primary["id"])] + [
        str(row["id"]) for row in peers
    ]
    fingerprint = _evidence_fingerprint(
        analysis_run_ids=analysis_run_ids
    )

    policy_snapshot = {
        "policy_mode": EVIDENCE_POLICY_MODE,
        "requires_distinct_research_experiment": True,
        "same_symbol_independence_rule": (
            "non_overlapping_research_evaluation_period_v1"
        ),
        "requires_same_symbol_replication": True,
        "requires_cross_symbol_confirmation": True,
        "requires_feature_direction_match": True,
        "numeric_thresholds": {
            "sample_size": None,
            "windows_observed": None,
            "effect_size": None,
            "direction_consistency": None,
            "feature_coverage_pct": None,
            "regime_coverage": None,
        },
        "numeric_threshold_semantics": (
            "observed_not_scored_v1"
        ),
        "strategy_mutation_authority": False,
        "challenger_creation_authority": False,
        "paper_authority": False,
        "promotion_authority": False,
    }

    return {
        "learning_analysis_run_id": str(primary["id"]),
        "evidence_policy_version": EVIDENCE_POLICY_VERSION,
        "evidence_set_fingerprint": fingerprint,
        "status": status,
        "lineage": lineage,
        "strategy_version": primary.get("strategy_version"),
        "primary_symbol": primary.get("symbol"),
        "analysis_run_ids": analysis_run_ids,
        "policy_snapshot": policy_snapshot,
        "result_json": {
            "status": status,
            "reasons": reasons,
            "warnings": [
                (
                    "Numeric sample/window/effect/consistency/coverage "
                    "thresholds are intentionally unset in v1."
                ),
                (
                    "Same-symbol replication requires a non-overlapping "
                    "Research Experiment evaluation period in v1; a new "
                    "experiment ID over the same history does not count."
                ),
                (
                    "descriptive-v1 multiple-comparison outputs remain "
                    "unadjusted; v1 requires independent replication "
                    "instead of treating one large effect as sufficient."
                ),
                (
                    "EVIDENCE_SUPPORTED has no Strategy Proposal, "
                    "Challenger, PAPER, Risk Guard, Champion, promotion "
                    "or LIVE authority."
                ),
            ],
            "metrics": {
                "primary": _analysis_snapshot(primary),
                "compatible_peer_runs": len(peers),
                "same_symbol_replication_candidates": len(
                    same_symbol_candidates
                ),
                "same_symbol_replications": len(
                    same_symbol_peers
                ),
                "same_symbol_overlap_rejections": len(
                    overlapping_same_symbol_peers
                ),
                "cross_symbol_confirmations": len(
                    cross_symbol_peers
                ),
                "supported_feature_count": len(
                    supported_features
                ),
            },
            "peer_analyses": [
                _analysis_snapshot(row)
                for row in peers
            ],
            "feature_evidence": feature_evidence,
            "supported_features": supported_features,
        },
    }
