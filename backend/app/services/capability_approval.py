from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from typing import Any

from app.services.capability_operationalization import (
    CAPABILITY_OPERATIONALIZATION_POLICY_VERSION,
)


CAPABILITY_APPROVAL_GATE_VERSION = "capability-approval-gate-v1"
CAPABILITY_APPROVAL_REQUEST_VERSION = (
    "capability-approval-request-v1"
)

_STATUS_AUTO_APPROVED = "AUTO_APPROVED"
_STATUS_PENDING_OPERATOR = "PENDING_OPERATOR_APPROVAL"
_STATUS_OPERATOR_APPROVED = "OPERATOR_APPROVED"
_STATUS_OPERATOR_REJECTED = "OPERATOR_REJECTED"
_STATUS_BLOCKED = "BLOCKED"
_STATUS_NO_ACTION = "NO_ACTION"

_MODE_AUTO_POLICY = "AUTO_POLICY"
_MODE_OPERATOR = "OPERATOR"
_MODE_BLOCKED = "BLOCKED"
_MODE_NONE = "NONE"

_FORBIDDEN_DOWNSTREAM_AUTHORITY_KEYS = {
    "proposal_generation",
    "capability_building",
    "strategy_mutation",
    "risk_guard_mutation",
    "paper",
    "live",
}


class CapabilityApprovalGateError(RuntimeError):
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


def _decision_contract_is_safe(
    decision: dict[str, Any],
) -> bool:
    if str(decision.get("policy_version") or "") != (
        CAPABILITY_OPERATIONALIZATION_POLICY_VERSION
    ):
        return False
    authority = _as_dict(decision.get("authority"))
    if not authority:
        return False
    if authority.get("policy_decision_generation") is not True:
        return False
    if any(
        key not in authority
        for key in _FORBIDDEN_DOWNSTREAM_AUTHORITY_KEYS
    ):
        return False
    return not any(
        bool(authority.get(key))
        for key in _FORBIDDEN_DOWNSTREAM_AUTHORITY_KEYS
    )


def _initial_event_type(status: str) -> str:
    if status == _STATUS_AUTO_APPROVED:
        return "auto_approved"
    if status == _STATUS_PENDING_OPERATOR:
        return "approval_requested"
    if status == _STATUS_BLOCKED:
        return "blocked"
    if status == _STATUS_NO_ACTION:
        return "no_action"
    return "request_created"


def build_capability_approval_request(
    decision: dict[str, Any],
) -> dict[str, Any]:
    decision_fingerprint = str(
        decision.get("decision_fingerprint") or ""
    ).strip()
    if not decision_fingerprint:
        raise CapabilityApprovalGateError(
            "Approval Gate requires a B1 decision fingerprint"
        )

    candidate_id = str(decision.get("candidate_id") or "").strip()
    feature_key = str(
        decision.get("feature_key")
        or decision.get("normalized_feature_key")
        or ""
    ).strip()
    if not candidate_id or not feature_key:
        raise CapabilityApprovalGateError(
            "Approval Gate requires candidate_id and feature_key"
        )

    disposition = str(
        decision.get("build_disposition") or ""
    ).strip()
    approval_class = str(
        decision.get("approval_class") or ""
    ).strip()
    next_action = str(decision.get("next_action") or "").strip()
    operator_required = bool(decision.get("operator_required"))
    auto_build_eligible = bool(
        decision.get("auto_build_eligible")
    )
    policy_supported = (
        str(decision.get("policy_version") or "")
        == CAPABILITY_OPERATIONALIZATION_POLICY_VERSION
    )
    contract_safe = _decision_contract_is_safe(decision)

    status: str
    approval_mode: str
    gate_reason: str
    next_stage_authorized = False
    generator_eligible = False

    if not policy_supported:
        status = _STATUS_BLOCKED
        approval_mode = _MODE_BLOCKED
        gate_reason = "unsupported_b1_policy_version"
    elif not contract_safe:
        status = _STATUS_BLOCKED
        approval_mode = _MODE_BLOCKED
        gate_reason = "unsafe_or_incomplete_b1_authority"
    elif disposition == "AUTO_BUILDABLE":
        if (
            auto_build_eligible
            and not operator_required
            and approval_class == "AUTO_ELIGIBLE"
            and next_action == "GENERATE_RESEARCH_FEATURE"
        ):
            status = _STATUS_AUTO_APPROVED
            approval_mode = _MODE_AUTO_POLICY
            gate_reason = "b1_auto_build_contract_satisfied"
            next_stage_authorized = True
            generator_eligible = True
        else:
            status = _STATUS_BLOCKED
            approval_mode = _MODE_BLOCKED
            gate_reason = "invalid_auto_build_contract"
    elif disposition == "NEEDS_APPROVAL":
        if (
            operator_required
            and approval_class == "OPERATOR_REQUIRED"
        ):
            status = _STATUS_PENDING_OPERATOR
            approval_mode = _MODE_OPERATOR
            gate_reason = "explicit_operator_approval_required"
        else:
            status = _STATUS_BLOCKED
            approval_mode = _MODE_BLOCKED
            gate_reason = "invalid_operator_approval_contract"
    elif disposition in {"CANNOT_BUILD", "INTERNAL_FIX"}:
        status = _STATUS_BLOCKED
        approval_mode = _MODE_BLOCKED
        gate_reason = (
            "b1_policy_blocks_generation"
            if disposition == "CANNOT_BUILD"
            else "internal_defect_requires_fix"
        )
    elif disposition == "NO_ACTION":
        status = _STATUS_NO_ACTION
        approval_mode = _MODE_NONE
        gate_reason = "already_resolved"
    else:
        status = _STATUS_BLOCKED
        approval_mode = _MODE_BLOCKED
        gate_reason = "unsupported_b1_disposition"

    request_core = {
        "request_version": CAPABILITY_APPROVAL_REQUEST_VERSION,
        "gate_version": CAPABILITY_APPROVAL_GATE_VERSION,
        "decision_fingerprint": decision_fingerprint,
        "candidate_id": candidate_id,
        "source_id": (
            str(
                decision.get("source_id")
                or decision.get("research_source_id")
            )
            if (
                decision.get("source_id") is not None
                or decision.get("research_source_id") is not None
            )
            else None
        ),
        "feature_key": feature_key,
        "build_disposition": disposition,
        "requested_action": next_action,
        "approval_class": approval_class,
        "approval_mode": approval_mode,
        "status": status,
        "operator_required": operator_required,
        "next_stage_authorized": next_stage_authorized,
        "generator_eligible": generator_eligible,
        "gate_reason": gate_reason,
        "decision_snapshot": deepcopy(decision),
        "authority": {
            "approval_request_generation": True,
            "operator_review_allowed": (
                status == _STATUS_PENDING_OPERATOR
            ),
            "next_stage_authorized": next_stage_authorized,
            "generator_handoff_eligible": generator_eligible,
            "capability_building": False,
            "strategy_mutation": False,
            "risk_guard_mutation": False,
            "paper": False,
            "live": False,
        },
    }
    request_fingerprint = _fingerprint(
        {
            "gate_version": request_core["gate_version"],
            "decision_fingerprint": decision_fingerprint,
            "candidate_id": candidate_id,
            "feature_key": feature_key,
            "build_disposition": disposition,
            "requested_action": next_action,
            "approval_mode": approval_mode,
            "initial_status": status,
        }
    )
    request = {
        **request_core,
        "request_fingerprint": request_fingerprint,
    }
    request["initial_event"] = build_capability_approval_event(
        request=request,
        event_type=_initial_event_type(status),
        actor="system",
        reason=gate_reason,
    )
    return request


def build_capability_approval_requests(
    decisions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        build_capability_approval_request(decision)
        for decision in decisions
        if isinstance(decision, dict)
        and str(decision.get("decision_fingerprint") or "").strip()
    ]


def build_capability_approval_event(
    *,
    request: dict[str, Any],
    event_type: str,
    actor: str,
    reason: str | None = None,
) -> dict[str, Any]:
    request_fingerprint = str(
        request.get("request_fingerprint") or ""
    ).strip()
    if not request_fingerprint:
        raise CapabilityApprovalGateError(
            "Approval event requires request fingerprint"
        )
    normalized_actor = str(actor or "").strip()
    if not normalized_actor:
        raise CapabilityApprovalGateError(
            "Approval event requires actor"
        )
    normalized_reason = str(reason or "").strip() or None
    event = {
        "gate_version": CAPABILITY_APPROVAL_GATE_VERSION,
        "request_fingerprint": request_fingerprint,
        "decision_fingerprint": str(
            request.get("decision_fingerprint") or ""
        ),
        "candidate_id": str(request.get("candidate_id") or ""),
        "feature_key": str(
            request.get("feature_key")
            or request.get("normalized_feature_key")
            or ""
        ),
        "event_type": str(event_type or "").strip(),
        "status": str(request.get("status") or ""),
        "actor": normalized_actor,
        "reason": normalized_reason,
        "payload": {
            "requested_action": request.get("requested_action"),
            "approval_mode": request.get("approval_mode"),
            "next_stage_authorized": bool(
                request.get("next_stage_authorized")
            ),
            "generator_eligible": bool(
                request.get("generator_eligible")
            ),
            "authority": deepcopy(
                _as_dict(request.get("authority"))
            ),
        },
    }
    event["event_fingerprint"] = _fingerprint(
        {
            "request_fingerprint": request_fingerprint,
            "event_type": event["event_type"],
            "status": event["status"],
            "actor": normalized_actor,
            "reason": normalized_reason,
        }
    )
    return event


def approve_capability_approval_request(
    *,
    request: dict[str, Any],
    approved_request_fingerprint: str,
    operator: str,
) -> dict[str, Any]:
    expected = str(
        request.get("request_fingerprint") or ""
    ).strip()
    supplied = str(
        approved_request_fingerprint or ""
    ).strip()
    if not expected or supplied != expected:
        raise CapabilityApprovalGateError(
            "Approval fingerprint does not match current request"
        )
    if str(request.get("status") or "") != _STATUS_PENDING_OPERATOR:
        raise CapabilityApprovalGateError(
            "Only a pending operator request can be approved"
        )
    if str(request.get("approval_mode") or "") != _MODE_OPERATOR:
        raise CapabilityApprovalGateError(
            "Request is not operator-approval gated"
        )
    normalized_operator = str(operator or "").strip()
    if not normalized_operator:
        raise CapabilityApprovalGateError(
            "Operator identity is required"
        )

    approved = {
        **deepcopy(request),
        "status": _STATUS_OPERATOR_APPROVED,
        "next_stage_authorized": True,
        "generator_eligible": False,
        "review": {
            "decision": "APPROVE",
            "operator": normalized_operator,
            "approved_request_fingerprint": expected,
            "requires_policy_re_evaluation_before_generator": True,
        },
        "authority": {
            **deepcopy(_as_dict(request.get("authority"))),
            "operator_review_allowed": False,
            "next_stage_authorized": True,
            "generator_handoff_eligible": False,
            "capability_building": False,
            "paper": False,
            "live": False,
        },
    }
    approved["review_event"] = build_capability_approval_event(
        request=approved,
        event_type="operator_approved",
        actor=normalized_operator,
        reason=(
            "operator approved requested remediation; "
            "B1 re-evaluation required before generator handoff"
        ),
    )
    return approved


def reject_capability_approval_request(
    *,
    request: dict[str, Any],
    rejected_request_fingerprint: str,
    operator: str,
    reason: str,
) -> dict[str, Any]:
    expected = str(
        request.get("request_fingerprint") or ""
    ).strip()
    supplied = str(
        rejected_request_fingerprint or ""
    ).strip()
    if not expected or supplied != expected:
        raise CapabilityApprovalGateError(
            "Rejection fingerprint does not match current request"
        )
    if str(request.get("status") or "") != _STATUS_PENDING_OPERATOR:
        raise CapabilityApprovalGateError(
            "Only a pending operator request can be rejected"
        )
    normalized_operator = str(operator or "").strip()
    normalized_reason = str(reason or "").strip()
    if not normalized_operator:
        raise CapabilityApprovalGateError(
            "Operator identity is required"
        )
    if not normalized_reason:
        raise CapabilityApprovalGateError(
            "Rejection reason is required"
        )

    rejected = {
        **deepcopy(request),
        "status": _STATUS_OPERATOR_REJECTED,
        "next_stage_authorized": False,
        "generator_eligible": False,
        "review": {
            "decision": "REJECT",
            "operator": normalized_operator,
            "rejected_request_fingerprint": expected,
            "reason": normalized_reason,
        },
        "authority": {
            **deepcopy(_as_dict(request.get("authority"))),
            "operator_review_allowed": False,
            "next_stage_authorized": False,
            "generator_handoff_eligible": False,
            "capability_building": False,
            "paper": False,
            "live": False,
        },
    }
    rejected["review_event"] = build_capability_approval_event(
        request=rejected,
        event_type="operator_rejected",
        actor=normalized_operator,
        reason=normalized_reason,
    )
    return rejected
