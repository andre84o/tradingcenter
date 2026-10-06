from __future__ import annotations

from hashlib import sha256
import json
from typing import Any


CAPABILITY_REMEDIATION_POLICY_VERSION = "capability-remediation-v1"
_ALLOWED_REEXTRACTION_ACTIONS = {"REVIEW_FEATURE_SPEC"}

_FORBIDDEN_AUTHORITY_KEYS = {
    "capability_building",
    "strategy_mutation",
    "risk_guard_mutation",
    "paper",
    "live",
}


class CapabilityRemediationError(RuntimeError):
    pass


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def evaluate_capability_remediation(
    row: dict[str, Any] | None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "policy_version": CAPABILITY_REMEDIATION_POLICY_VERSION,
        "decision": "NO_ACTION",
        "reason_code": "no_operator_approved_request",
        "reopen_required": False,
        "reextraction_required": False,
        "authority": {
            "capability_building": False,
            "strategy_mutation": False,
            "risk_guard_mutation": False,
            "paper": False,
            "live": False,
        },
    }
    if not isinstance(row, dict):
        return result

    request_fingerprint = str(
        row.get("request_fingerprint") or ""
    ).strip()
    candidate_id = str(row.get("candidate_id") or "").strip()
    source_id = str(
        row.get("research_source_id")
        or row.get("candidate_source_id")
        or ""
    ).strip()
    candidate_source_id = str(
        row.get("candidate_source_id") or ""
    ).strip()
    candidate_status = str(
        row.get("candidate_status")
        or row.get("status_candidate")
        or ""
    ).strip()
    requested_action = str(
        row.get("requested_action") or ""
    ).strip()
    approval_status = str(row.get("status") or "").strip()
    approval_mode = str(
        row.get("approval_mode") or ""
    ).strip()
    authority = _as_dict(row.get("authority"))

    result.update(
        {
            "request_fingerprint": request_fingerprint or None,
            "candidate_id": candidate_id or None,
            "source_id": source_id or None,
            "candidate_status": candidate_status or None,
            "requested_action": requested_action or None,
            "source_decision_fingerprint": str(
                row.get("decision_fingerprint") or ""
            ).strip() or None,
            "feature_key": str(
                row.get("normalized_feature_key")
                or row.get("feature_key")
                or ""
            ).strip() or None,
        }
    )

    if (
        not request_fingerprint
        or not candidate_id
        or not source_id
        or not candidate_source_id
    ):
        result["decision"] = "BLOCKED"
        result["reason_code"] = "remediation_identity_incomplete"
        return result
    if source_id != candidate_source_id:
        result["decision"] = "BLOCKED"
        result["reason_code"] = "approval_candidate_source_mismatch"
        return result
    if (
        approval_status != "OPERATOR_APPROVED"
        or approval_mode != "OPERATOR"
        or row.get("next_stage_authorized") is not True
        or row.get("generator_eligible") is True
    ):
        result["decision"] = "BLOCKED"
        result["reason_code"] = "approval_not_remediation_authorized"
        return result
    if not str(row.get("reviewed_by") or "").strip():
        result["decision"] = "BLOCKED"
        result["reason_code"] = "operator_provenance_missing"
        return result
    if any(bool(authority.get(key)) for key in _FORBIDDEN_AUTHORITY_KEYS):
        result["decision"] = "BLOCKED"
        result["reason_code"] = "approval_carries_forbidden_authority"
        return result
    if requested_action not in _ALLOWED_REEXTRACTION_ACTIONS:
        result["decision"] = "BLOCKED"
        result["reason_code"] = "action_not_reextraction_remediable"
        return result

    validation_summary = _as_dict(
        row.get("candidate_validation_summary")
        or row.get("validation_summary")
    )
    rejection_reason = str(
        validation_summary.get("rejection_reason") or ""
    ).strip()

    if candidate_status == "rejected":
        if rejection_reason != "insufficient_source_evidence":
            result["decision"] = "BLOCKED"
            result["reason_code"] = "rejected_candidate_not_remediable"
            return result
        reopen_required = True
    elif candidate_status == "needs_feature":
        reopen_required = False
    else:
        result["decision"] = "BLOCKED"
        result["reason_code"] = "candidate_lifecycle_not_remediable"
        return result

    decision_fingerprint = _fingerprint(
        {
            "policy_version": CAPABILITY_REMEDIATION_POLICY_VERSION,
            "request_fingerprint": request_fingerprint,
            "candidate_id": candidate_id,
            "source_id": source_id,
            "candidate_status": candidate_status,
            "requested_action": requested_action,
            "reopen_required": reopen_required,
        }
    )
    result.update(
        {
            "decision": "REOPEN_AND_REEXTRACT",
            "reason_code": "operator_approved_feature_spec_remediation",
            "reopen_required": reopen_required,
            "reextraction_required": True,
            "decision_fingerprint": decision_fingerprint,
        }
    )
    return result


def build_capability_remediation_event(
    *,
    decision: dict[str, Any],
    event_type: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    normalized_type = str(event_type or "").strip()
    if normalized_type not in {
        "remediation_queued",
        "remediation_blocked",
        "remediation_noop",
    }:
        raise CapabilityRemediationError(
            "Unsupported capability remediation event type"
        )
    request_fingerprint = str(
        decision.get("request_fingerprint") or ""
    ).strip()
    remediation_decision_fingerprint = str(
        decision.get("decision_fingerprint") or ""
    ).strip()
    source_decision_fingerprint = str(
        decision.get("source_decision_fingerprint") or ""
    ).strip()
    candidate_id = str(
        decision.get("candidate_id") or ""
    ).strip()
    if not request_fingerprint or not candidate_id:
        raise CapabilityRemediationError(
            "Capability remediation event identity is incomplete"
        )

    event_core = {
        "request_fingerprint": request_fingerprint,
        "decision_fingerprint": (
            source_decision_fingerprint
            or remediation_decision_fingerprint
            or _fingerprint(
                {
                    "policy_version": decision.get("policy_version"),
                    "request_fingerprint": request_fingerprint,
                    "candidate_id": candidate_id,
                    "decision": decision.get("decision"),
                    "reason_code": decision.get("reason_code"),
                }
            )
        ),
        "candidate_id": candidate_id,
        "feature_key": str(
            result.get("feature_key")
            or decision.get("feature_key")
            or ""
        ),
        "event_type": normalized_type,
        "status": str(result.get("status") or decision.get("decision") or ""),
        "actor": "system:capability-remediation-v1",
        "reason": str(
            result.get("reason")
            or result.get("reason_code")
            or decision.get("reason_code")
            or ""
        ),
        "payload": {
            "policy_version": CAPABILITY_REMEDIATION_POLICY_VERSION,
            "remediation_decision_fingerprint": (
                remediation_decision_fingerprint or None
            ),
            "requested_action": decision.get("requested_action"),
            "reopen_required": bool(decision.get("reopen_required")),
            "reextraction_required": bool(
                decision.get("reextraction_required")
            ),
            "queue_result": result,
            "authority": decision.get("authority") or {},
        },
    }
    event_core["event_fingerprint"] = _fingerprint(
        {
            "request_fingerprint": request_fingerprint,
            "event_type": normalized_type,
            "reason": event_core["reason"],
            "queue_result_reason": result.get("reason"),
        }
    )
    return event_core
