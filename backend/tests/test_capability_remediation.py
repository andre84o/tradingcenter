from app.services.capability_remediation import (
    CAPABILITY_REMEDIATION_POLICY_VERSION,
    build_capability_remediation_event,
    evaluate_capability_remediation,
)


def _row(**overrides):
    row = {
        "request_fingerprint": "r" * 64,
        "candidate_id": "11111111-1111-4111-8111-111111111111",
        "research_source_id": "22222222-2222-4222-8222-222222222222",
        "candidate_source_id": "22222222-2222-4222-8222-222222222222",
        "candidate_status": "rejected",
        "candidate_validation_summary": {
            "rejection_reason": "insufficient_source_evidence",
        },
        "requested_action": "REVIEW_FEATURE_SPEC",
        "status": "OPERATOR_APPROVED",
        "approval_mode": "OPERATOR",
        "next_stage_authorized": True,
        "generator_eligible": False,
        "reviewed_by": "andre",
        "authority": {
            "capability_building": False,
            "strategy_mutation": False,
            "risk_guard_mutation": False,
            "paper": False,
            "live": False,
        },
    }
    row.update(overrides)
    return row


def test_operator_approved_rejected_candidate_can_reopen() -> None:
    result = evaluate_capability_remediation(_row())

    assert result["policy_version"] == CAPABILITY_REMEDIATION_POLICY_VERSION
    assert result["decision"] == "REOPEN_AND_REEXTRACT"
    assert result["reopen_required"] is True
    assert result["reextraction_required"] is True
    assert len(result["decision_fingerprint"]) == 64
    assert not any(result["authority"].values())


def test_existing_needs_feature_candidate_does_not_need_reopen() -> None:
    result = evaluate_capability_remediation(
        _row(
            candidate_status="needs_feature",
            candidate_validation_summary={"final_status": "needs_feature"},
        )
    )

    assert result["decision"] == "REOPEN_AND_REEXTRACT"
    assert result["reopen_required"] is False
    assert result["reextraction_required"] is True


def test_external_data_approval_does_not_fake_reextraction_remediation() -> None:
    result = evaluate_capability_remediation(
        _row(requested_action="CONNECT_EXTERNAL_DATA")
    )

    assert result["decision"] == "BLOCKED"
    assert result["reason_code"] == "action_not_reextraction_remediable"


def test_non_insufficient_rejection_cannot_reopen() -> None:
    result = evaluate_capability_remediation(
        _row(
            candidate_validation_summary={
                "rejection_reason": "historical_validation_failed",
            }
        )
    )

    assert result["decision"] == "BLOCKED"
    assert result["reason_code"] == "rejected_candidate_not_remediable"


def test_forbidden_authority_fails_closed() -> None:
    result = evaluate_capability_remediation(
        _row(
            authority={
                "capability_building": False,
                "strategy_mutation": False,
                "risk_guard_mutation": False,
                "paper": True,
                "live": False,
            }
        )
    )

    assert result["decision"] == "BLOCKED"
    assert result["reason_code"] == "approval_carries_forbidden_authority"


def test_remediation_event_is_deterministic() -> None:
    decision = evaluate_capability_remediation(_row())
    queue_result = {
        "queued": True,
        "reason": "feature_spec_reextract",
        "feature_key": "higher_low",
        "status": "queued",
    }

    first = build_capability_remediation_event(
        decision=decision,
        event_type="remediation_queued",
        result=queue_result,
    )
    second = build_capability_remediation_event(
        decision=decision,
        event_type="remediation_queued",
        result=queue_result,
    )

    assert first == second
    assert len(first["event_fingerprint"]) == 64
    assert first["payload"]["authority"]["paper"] is False
    assert first["payload"]["authority"]["live"] is False
