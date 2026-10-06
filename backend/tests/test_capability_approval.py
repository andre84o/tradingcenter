import pytest

from app.services.capability_approval import (
    CapabilityApprovalGateError,
    approve_capability_approval_request,
    build_capability_approval_request,
    reject_capability_approval_request,
)


def _decision(
    *,
    disposition: str,
    approval_class: str,
    next_action: str,
    operator_required: bool = False,
    auto_build_eligible: bool = False,
    authority: dict | None = None,
) -> dict:
    return {
        "decision_fingerprint": "decision-fingerprint",
        "policy_version": "capability-operationalization-policy-v1",
        "candidate_id": "11111111-1111-1111-1111-111111111111",
        "source_id": "22222222-2222-2222-2222-222222222222",
        "feature_key": "test_feature",
        "build_disposition": disposition,
        "approval_class": approval_class,
        "next_action": next_action,
        "operator_required": operator_required,
        "auto_build_eligible": auto_build_eligible,
        "authority": authority
        or {
            "policy_decision_generation": True,
            "proposal_generation": False,
            "capability_building": False,
            "strategy_mutation": False,
            "risk_guard_mutation": False,
            "paper": False,
            "live": False,
        },
    }


def test_auto_buildable_contract_is_auto_approved_only_for_generator_handoff() -> None:
    request = build_capability_approval_request(
        _decision(
            disposition="AUTO_BUILDABLE",
            approval_class="AUTO_ELIGIBLE",
            next_action="GENERATE_RESEARCH_FEATURE",
            auto_build_eligible=True,
        )
    )

    assert request["status"] == "AUTO_APPROVED"
    assert request["approval_mode"] == "AUTO_POLICY"
    assert request["next_stage_authorized"] is True
    assert request["generator_eligible"] is True
    assert request["authority"]["capability_building"] is False
    assert request["authority"]["paper"] is False
    assert request["authority"]["live"] is False
    assert request["initial_event"]["event_type"] == "auto_approved"


def test_needs_approval_becomes_pending_operator_request() -> None:
    request = build_capability_approval_request(
        _decision(
            disposition="NEEDS_APPROVAL",
            approval_class="OPERATOR_REQUIRED",
            next_action="REVIEW_FEATURE_SPEC",
            operator_required=True,
        )
    )

    assert request["status"] == "PENDING_OPERATOR_APPROVAL"
    assert request["approval_mode"] == "OPERATOR"
    assert request["next_stage_authorized"] is False
    assert request["generator_eligible"] is False
    assert request["authority"]["operator_review_allowed"] is True


def test_operator_approval_does_not_bypass_b1_generator_policy() -> None:
    request = build_capability_approval_request(
        _decision(
            disposition="NEEDS_APPROVAL",
            approval_class="OPERATOR_REQUIRED",
            next_action="REVIEW_FEATURE_SPEC",
            operator_required=True,
        )
    )

    approved = approve_capability_approval_request(
        request=request,
        approved_request_fingerprint=request["request_fingerprint"],
        operator="andre",
    )

    assert approved["status"] == "OPERATOR_APPROVED"
    assert approved["next_stage_authorized"] is True
    assert approved["generator_eligible"] is False
    assert approved["review"][
        "requires_policy_re_evaluation_before_generator"
    ] is True
    assert approved["authority"]["capability_building"] is False


def test_operator_approval_requires_exact_fingerprint() -> None:
    request = build_capability_approval_request(
        _decision(
            disposition="NEEDS_APPROVAL",
            approval_class="OPERATOR_REQUIRED",
            next_action="REVIEW_FEATURE_SPEC",
            operator_required=True,
        )
    )

    with pytest.raises(
        CapabilityApprovalGateError,
        match="fingerprint",
    ):
        approve_capability_approval_request(
            request=request,
            approved_request_fingerprint="wrong",
            operator="andre",
        )


def test_operator_rejection_requires_reason_and_blocks_next_stage() -> None:
    request = build_capability_approval_request(
        _decision(
            disposition="NEEDS_APPROVAL",
            approval_class="OPERATOR_REQUIRED",
            next_action="REVIEW_FEATURE_SPEC",
            operator_required=True,
        )
    )

    rejected = reject_capability_approval_request(
        request=request,
        rejected_request_fingerprint=request["request_fingerprint"],
        operator="andre",
        reason="Spec is not source-grounded",
    )

    assert rejected["status"] == "OPERATOR_REJECTED"
    assert rejected["next_stage_authorized"] is False
    assert rejected["generator_eligible"] is False
    assert rejected["review_event"]["event_type"] == "operator_rejected"


def test_cannot_build_is_blocked() -> None:
    request = build_capability_approval_request(
        _decision(
            disposition="CANNOT_BUILD",
            approval_class="REEXTRACTION_REQUIRED",
            next_action="REEXTRACT_SOURCE",
        )
    )

    assert request["status"] == "BLOCKED"
    assert request["approval_mode"] == "BLOCKED"
    assert request["generator_eligible"] is False


def test_internal_fix_is_blocked() -> None:
    request = build_capability_approval_request(
        _decision(
            disposition="INTERNAL_FIX",
            approval_class="INTERNAL_FIX_REQUIRED",
            next_action="FIX_INTERNAL_DEFECT",
            operator_required=True,
        )
    )

    assert request["status"] == "BLOCKED"
    assert request["gate_reason"] == "internal_defect_requires_fix"


def test_no_action_remains_no_action() -> None:
    request = build_capability_approval_request(
        _decision(
            disposition="NO_ACTION",
            approval_class="NOT_APPLICABLE",
            next_action="NONE",
        )
    )

    assert request["status"] == "NO_ACTION"
    assert request["approval_mode"] == "NONE"
    assert request["generator_eligible"] is False


def test_unsafe_b1_authority_fails_closed() -> None:
    unsafe = {
        "policy_decision_generation": True,
        "proposal_generation": False,
        "capability_building": True,
        "strategy_mutation": False,
        "risk_guard_mutation": False,
        "paper": False,
        "live": False,
    }
    request = build_capability_approval_request(
        _decision(
            disposition="AUTO_BUILDABLE",
            approval_class="AUTO_ELIGIBLE",
            next_action="GENERATE_RESEARCH_FEATURE",
            auto_build_eligible=True,
            authority=unsafe,
        )
    )

    assert request["status"] == "BLOCKED"
    assert request["generator_eligible"] is False
    assert request["gate_reason"] == (
        "unsafe_or_incomplete_b1_authority"
    )


def test_invalid_auto_contract_fails_closed() -> None:
    request = build_capability_approval_request(
        _decision(
            disposition="AUTO_BUILDABLE",
            approval_class="AUTO_ELIGIBLE",
            next_action="GENERATE_RESEARCH_FEATURE",
            auto_build_eligible=False,
        )
    )

    assert request["status"] == "BLOCKED"
    assert request["gate_reason"] == "invalid_auto_build_contract"


def test_persisted_b1_database_shape_is_supported() -> None:
    decision = _decision(
        disposition="NEEDS_APPROVAL",
        approval_class="OPERATOR_REQUIRED",
        next_action="REVIEW_FEATURE_SPEC",
        operator_required=True,
    )
    decision["research_source_id"] = decision.pop("source_id")
    decision["normalized_feature_key"] = decision.pop("feature_key")

    request = build_capability_approval_request(decision)

    assert request["source_id"] == (
        "22222222-2222-2222-2222-222222222222"
    )
    assert request["feature_key"] == "test_feature"

    persisted_shape = dict(request)
    persisted_shape["normalized_feature_key"] = (
        persisted_shape.pop("feature_key")
    )
    approved = approve_capability_approval_request(
        request=persisted_shape,
        approved_request_fingerprint=request["request_fingerprint"],
        operator="andre",
    )
    assert approved["review_event"]["feature_key"] == "test_feature"


def test_missing_b1_authority_fails_closed() -> None:
    decision = _decision(
        disposition="AUTO_BUILDABLE",
        approval_class="AUTO_ELIGIBLE",
        next_action="GENERATE_RESEARCH_FEATURE",
        auto_build_eligible=True,
    )
    decision.pop("authority")

    request = build_capability_approval_request(decision)

    assert request["status"] == "BLOCKED"
    assert request["generator_eligible"] is False
    assert request["gate_reason"] == (
        "unsafe_or_incomplete_b1_authority"
    )


def test_unknown_b1_policy_version_fails_closed() -> None:
    decision = _decision(
        disposition="AUTO_BUILDABLE",
        approval_class="AUTO_ELIGIBLE",
        next_action="GENERATE_RESEARCH_FEATURE",
        auto_build_eligible=True,
    )
    decision["policy_version"] = "future-unknown-policy"

    request = build_capability_approval_request(decision)

    assert request["status"] == "BLOCKED"
    assert request["generator_eligible"] is False
    assert request["gate_reason"] == "unsupported_b1_policy_version"
