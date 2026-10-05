from __future__ import annotations

from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
from typing import Any
from uuid import UUID


INDEPENDENCE_VALIDATOR_VERSION = "data-independence-v1"
EVIDENCE_SET_MANIFEST_VERSION = "evidence-set-manifest-v1"
CALIBRATION_VERSION = "evidence-calibration-v1"

USAGE_ROLES = {
    "DISCOVERY",
    "CALIBRATION",
    "REPLICATION",
    "POLICY_VALIDATION",
    "FORWARD_SHADOW",
}

CALIBRATION_STATUSES = {
    "INSUFFICIENT_EVIDENCE",
    "CANDIDATE_THRESHOLDS",
    "UNSTABLE_THRESHOLDS",
    "CALIBRATION_READY",
}


class EvidenceCalibrationError(RuntimeError):
    pass


def _json_safe(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {
            str(key): _json_safe(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _canonical_json(value: Any) -> str:
    return json.dumps(
        _json_safe(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def _fingerprint(value: Any) -> str:
    return sha256(
        _canonical_json(value).encode("utf-8")
    ).hexdigest()


def _usage_id(value: dict[str, Any]) -> int:
    try:
        return int(value["id"])
    except (KeyError, TypeError, ValueError) as exc:
        raise EvidenceCalibrationError(
            "Data usage row requires an integer id"
        ) from exc


def _timestamp(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )
        except ValueError as exc:
            raise EvidenceCalibrationError(
                f"{field} must be an ISO timestamp"
            ) from exc
    else:
        raise EvidenceCalibrationError(
            f"{field} must be a datetime"
        )
    if parsed.tzinfo is None:
        raise EvidenceCalibrationError(
            f"{field} must include timezone information"
        )
    return parsed


def canonical_pair(
    left: dict[str, Any],
    right: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], str]:
    left_id = _usage_id(left)
    right_id = _usage_id(right)
    if left_id == right_id:
        raise EvidenceCalibrationError(
            "A data usage row cannot be compared with itself"
        )
    subject, reference = (
        (left, right)
        if left_id < right_id
        else (right, left)
    )
    subject_id = _usage_id(subject)
    reference_id = _usage_id(reference)
    return (
        subject,
        reference,
        f"{subject_id}:{reference_id}",
    )


def _relation(
    *,
    subject_start: datetime,
    subject_end: datetime,
    reference_start: datetime,
    reference_end: datetime,
) -> tuple[
    str,
    datetime | None,
    datetime | None,
    int,
    Decimal,
]:
    overlap_start = max(subject_start, reference_start)
    overlap_end = min(subject_end, reference_end)
    if overlap_end <= overlap_start:
        return (
            "INDEPENDENT",
            None,
            None,
            0,
            Decimal("0"),
        )

    overlap_seconds = int(
        (overlap_end - overlap_start).total_seconds()
    )
    subject_seconds = int(
        (subject_end - subject_start).total_seconds()
    )
    reference_seconds = int(
        (reference_end - reference_start).total_seconds()
    )
    if min(subject_seconds, reference_seconds) <= 0:
        raise EvidenceCalibrationError(
            "Data usage periods must have positive duration"
        )

    if (
        subject_start == reference_start
        and subject_end == reference_end
    ):
        relation = "IDENTICAL_PERIOD"
    elif (
        subject_start <= reference_start
        and subject_end >= reference_end
    ):
        relation = "CONTAINS"
    elif (
        subject_start >= reference_start
        and subject_end <= reference_end
    ):
        relation = "CONTAINED_BY"
    else:
        relation = "OVERLAPS"

    overlap_pct = (
        Decimal(overlap_seconds)
        / Decimal(
            min(subject_seconds, reference_seconds)
        )
        * Decimal("100")
    ).quantize(
        Decimal("0.000001"),
        rounding=ROUND_HALF_UP,
    )
    return (
        relation,
        overlap_start,
        overlap_end,
        overlap_seconds,
        overlap_pct,
    )


def _overlap_reason(roles: set[str]) -> str:
    if "POLICY_VALIDATION" in roles:
        return "policy_validation_overlap"
    for role, code in (
        ("CALIBRATION", "overlaps_with_calibration"),
        ("DISCOVERY", "overlaps_with_discovery"),
        (
            "FORWARD_SHADOW",
            "overlaps_with_forward_shadow",
        ),
        ("REPLICATION", "overlaps_with_replication"),
    ):
        if role in roles:
            return code
    return "overlapping_market_period"


def evaluate_data_independence(
    left: dict[str, Any],
    right: dict[str, Any],
    *,
    validator_version: str = (
        INDEPENDENCE_VALIDATOR_VERSION
    ),
) -> dict[str, Any]:
    subject, reference, pair_key = canonical_pair(
        left,
        right,
    )

    subject_start = _timestamp(
        subject.get("period_start"),
        "period_start",
    )
    subject_end = _timestamp(
        subject.get("period_end"),
        "period_end",
    )
    reference_start = _timestamp(
        reference.get("period_start"),
        "period_start",
    )
    reference_end = _timestamp(
        reference.get("period_end"),
        "period_end",
    )
    if (
        subject_end <= subject_start
        or reference_end <= reference_start
    ):
        raise EvidenceCalibrationError(
            "Data usage periods must end after they start"
        )

    (
        relation,
        overlap_start,
        overlap_end,
        overlap_seconds,
        overlap_pct,
    ) = _relation(
        subject_start=subject_start,
        subject_end=subject_end,
        reference_start=reference_start,
        reference_end=reference_end,
    )

    subject_symbol = str(
        subject.get("symbol") or ""
    ).upper()
    reference_symbol = str(
        reference.get("symbol") or ""
    ).upper()
    subject_role = str(
        subject.get("usage_role") or ""
    ).upper()
    reference_role = str(
        reference.get("usage_role") or ""
    ).upper()
    roles = {subject_role, reference_role}

    if subject_role not in USAGE_ROLES:
        raise EvidenceCalibrationError(
            f"Unsupported usage_role={subject_role}"
        )
    if reference_role not in USAGE_ROLES:
        raise EvidenceCalibrationError(
            f"Unsupported usage_role={reference_role}"
        )

    if subject_symbol != reference_symbol:
        result = "NOT_APPLICABLE"
        reason_code = "different_symbol"
    elif relation == "INDEPENDENT":
        result = "INDEPENDENT"
        reason_code = "non_overlapping_periods"
    elif "POLICY_VALIDATION" in roles:
        result = "NOT_UNTOUCHED"
        reason_code = "policy_validation_overlap"
    else:
        result = "NOT_INDEPENDENT"
        reason_code = _overlap_reason(roles)

    return {
        "subject_data_usage_id": _usage_id(subject),
        "reference_data_usage_id": _usage_id(reference),
        "canonical_pair_key": pair_key,
        "validator_version": validator_version,
        "relation": relation,
        "overlap_start": overlap_start,
        "overlap_end": overlap_end,
        "overlap_duration_seconds": overlap_seconds,
        "overlap_pct": overlap_pct,
        "independence_result": result,
        "reason_code": reason_code,
        "reason_details": {
            "subject_symbol": subject_symbol,
            "reference_symbol": reference_symbol,
            "subject_usage_role": subject_role,
            "reference_usage_role": reference_role,
            "subject_data_source": (
                subject.get("data_source")
            ),
            "reference_data_source": (
                reference.get("data_source")
            ),
            "overlap_pct_basis": "shorter_period",
        },
    }


def build_evidence_set_manifest(
    *,
    purpose: str,
    policy_version: str,
    strategy_version: str,
    members: list[dict[str, Any]],
    independence_evaluations: list[dict[str, Any]],
) -> tuple[dict[str, Any], str]:
    normalized_purpose = purpose.strip().upper()
    if normalized_purpose not in {
        "CALIBRATION",
        "POLICY_VALIDATION",
    }:
        raise EvidenceCalibrationError(
            f"Unsupported evidence-set purpose={purpose}"
        )
    if not policy_version.strip():
        raise EvidenceCalibrationError(
            "policy_version is required"
        )
    if not strategy_version.strip():
        raise EvidenceCalibrationError(
            "strategy_version is required"
        )

    member_rows: list[dict[str, Any]] = []
    seen_usage_ids: set[int] = set()
    for item in members:
        usage = item.get("data_usage")
        if not isinstance(usage, dict):
            raise EvidenceCalibrationError(
                "Evidence-set member requires data_usage"
            )
        usage_id = _usage_id(usage)
        if usage_id in seen_usage_ids:
            raise EvidenceCalibrationError(
                f"Duplicate data_usage_id={usage_id}"
            )
        seen_usage_ids.add(usage_id)

        inclusion_status = str(
            item.get("inclusion_status") or ""
        ).upper()
        exclusion_reason = item.get(
            "exclusion_reason"
        )
        if inclusion_status not in {
            "INCLUDED",
            "EXCLUDED",
        }:
            raise EvidenceCalibrationError(
                "inclusion_status must be "
                "INCLUDED or EXCLUDED"
            )
        if (
            inclusion_status == "EXCLUDED"
            and not str(
                exclusion_reason or ""
            ).strip()
        ):
            raise EvidenceCalibrationError(
                "EXCLUDED members require "
                "exclusion_reason"
            )
        if (
            inclusion_status == "INCLUDED"
            and exclusion_reason is not None
        ):
            raise EvidenceCalibrationError(
                "INCLUDED members cannot have "
                "exclusion_reason"
            )

        member_rows.append(
            {
                "data_usage_id": usage_id,
                "experiment_id": str(
                    usage.get("experiment_id") or ""
                ),
                "strategy_version_id": (
                    str(
                        usage[
                            "strategy_version_id"
                        ]
                    )
                    if usage.get(
                        "strategy_version_id"
                    )
                    else None
                ),
                "symbol": usage.get("symbol"),
                "data_source": usage.get(
                    "data_source"
                ),
                "period_start": usage.get(
                    "period_start"
                ),
                "period_end": usage.get(
                    "period_end"
                ),
                "usage_role": usage.get(
                    "usage_role"
                ),
                "inclusion_status": (
                    inclusion_status
                ),
                "exclusion_reason": (
                    exclusion_reason
                ),
            }
        )

    evaluation_rows: list[dict[str, Any]] = []
    for row in independence_evaluations:
        evaluation_id = row.get("id")
        if evaluation_id is None:
            raise EvidenceCalibrationError(
                "Persisted independence evaluation "
                "id is required"
            )
        evaluation_rows.append(
            {
                "id": int(evaluation_id),
                "canonical_pair_key": row.get(
                    "canonical_pair_key"
                ),
                "evaluation_sequence_number": int(
                    row[
                        "evaluation_sequence_number"
                    ]
                ),
                "validator_version": row.get(
                    "validator_version"
                ),
                "relation": row.get("relation"),
                "independence_result": row.get(
                    "independence_result"
                ),
                "reason_code": row.get(
                    "reason_code"
                ),
            }
        )

    member_rows.sort(
        key=lambda row: row["data_usage_id"]
    )
    evaluation_rows.sort(
        key=lambda row: row["id"]
    )

    manifest = _json_safe(
        {
            "manifest_version": (
                EVIDENCE_SET_MANIFEST_VERSION
            ),
            "purpose": normalized_purpose,
            "policy_version": policy_version,
            "strategy_version": strategy_version,
            "members": member_rows,
            "independence_evaluations": (
                evaluation_rows
            ),
        }
    )
    return manifest, _fingerprint(manifest)


def build_calibration_result(
    *,
    evidence_set_id: UUID | str,
    evidence_set_fingerprint: str,
    evidence_sufficient: bool,
    candidate_thresholds: (
        dict[str, Any] | None
    ) = None,
    stability_assessed: bool = False,
    thresholds_stable: bool | None = None,
    stability_metrics: (
        dict[str, Any] | None
    ) = None,
    calibration_version: str = CALIBRATION_VERSION,
) -> dict[str, Any]:
    thresholds = dict(
        candidate_thresholds or {}
    )
    stability = dict(stability_metrics or {})

    if len(evidence_set_fingerprint) != 64:
        raise EvidenceCalibrationError(
            "evidence_set_fingerprint must "
            "be SHA-256"
        )

    if not evidence_sufficient:
        if thresholds:
            raise EvidenceCalibrationError(
                "Insufficient evidence cannot "
                "publish candidate thresholds"
            )
        status = "INSUFFICIENT_EVIDENCE"
        thresholds_stable = None
        stability_assessed = False
    else:
        if not thresholds:
            raise EvidenceCalibrationError(
                "Sufficient evidence requires "
                "candidate thresholds"
            )
        if not stability_assessed:
            if thresholds_stable is not None:
                raise EvidenceCalibrationError(
                    "thresholds_stable requires "
                    "stability_assessed=true"
                )
            status = "CANDIDATE_THRESHOLDS"
        elif thresholds_stable is False:
            status = "UNSTABLE_THRESHOLDS"
        elif thresholds_stable is True:
            status = "CALIBRATION_READY"
        else:
            raise EvidenceCalibrationError(
                "Stability assessment requires "
                "thresholds_stable"
            )

    if status not in CALIBRATION_STATUSES:
        raise EvidenceCalibrationError(
            f"Unsupported calibration status={status}"
        )

    return {
        "evidence_set_id": str(
            evidence_set_id
        ),
        "evidence_set_fingerprint": (
            evidence_set_fingerprint
        ),
        "calibration_version": (
            calibration_version
        ),
        "status": status,
        "evidence_sufficient": (
            evidence_sufficient
        ),
        "stability_assessed": (
            stability_assessed
        ),
        "thresholds_stable": (
            thresholds_stable
        ),
        "candidate_thresholds": thresholds,
        "stability_metrics": stability,
        "result_snapshot": {
            "observation_only": True,
            "policy_mutation_authority": False,
            "promotion_policy_mutation_authority": (
                False
            ),
            "paper_mutation_authority": False,
            "risk_guard_mutation_authority": (
                False
            ),
            "genome_mutation_authority": False,
            "live_execution_authority": False,
        },
    }
