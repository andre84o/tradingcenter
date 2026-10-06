from app.services.automatic_champion_rollback import (
    AUTOMATIC_ROLLBACK_POLICY_VERSION,
    evaluate_automatic_rollback,
)


def _snapshot(**overrides):
    row = {
        "champion_history_id": 12,
        "action": "promoted",
        "strategy_version_id": (
            "11111111-1111-4111-8111-111111111111"
        ),
        "previous_champion_version_id": (
            "22222222-2222-4222-8222-222222222222"
        ),
        "challenger_id": (
            "33333333-3333-4333-8333-333333333333"
        ),
        "activation_id": 7,
        "execution_authority_status": "ACTIVE",
        "activation_evidence_fingerprint": "a" * 64,
        "agent_id": (
            "44444444-4444-4444-8444-444444444444"
        ),
        "agent_strategy_version_id": (
            "11111111-1111-4111-8111-111111111111"
        ),
        "agent_execution_role": "champion",
        "agent_execution_mode": "paper",
        "agent_status": "active",
        "execution_halted": True,
        "execution_halt_reason": "DATA_INTEGRITY_FAILURE",
        "target_activation_id": 3,
        "target_seed_champion_history_id": None,
    }
    row.update(overrides)
    return row


def test_data_integrity_halt_requires_rollback() -> None:
    result = evaluate_automatic_rollback(_snapshot())

    assert result["policy_version"] == AUTOMATIC_ROLLBACK_POLICY_VERSION
    assert result["decision"] == "ROLLBACK_REQUIRED"
    assert result["rollback_required"] is True
    assert result["reason_code"] == (
        "active_champion_data_integrity_failure"
    )
    assert result["rollback_target_strategy_version_id"] == (
        "22222222-2222-4222-8222-222222222222"
    )
    assert len(result["rollback_evidence_fingerprint"]) == 64
    assert not any(result["authority"].values())


def test_seeded_target_is_eligible_without_prior_activation() -> None:
    result = evaluate_automatic_rollback(
        _snapshot(
            target_activation_id=None,
            target_seed_champion_history_id=5,
        )
    )

    assert result["decision"] == "ROLLBACK_REQUIRED"
    assert result["rollback_required"] is True


def test_manual_and_technical_halts_do_not_auto_rollback() -> None:
    for reason in ("MANUAL_SAFETY_STOP", "TECHNICAL_FAILURE"):
        result = evaluate_automatic_rollback(
            _snapshot(execution_halt_reason=reason)
        )
        assert result["decision"] == "NO_ACTION"
        assert result["rollback_required"] is False
        assert result["reason_code"] == (
            "halt_reason_not_auto_rollback_eligible"
        )


def test_non_active_or_non_promoted_champion_does_not_rollback() -> None:
    pending = evaluate_automatic_rollback(
        _snapshot(execution_authority_status="PENDING")
    )
    assert pending["decision"] == "NO_ACTION"
    assert pending["reason_code"] == (
        "current_champion_activation_not_active"
    )

    seeded = evaluate_automatic_rollback(
        _snapshot(action="seeded")
    )
    assert seeded["decision"] == "NO_ACTION"
    assert seeded["reason_code"] == "current_champion_not_promoted"


def test_missing_target_provenance_fails_closed() -> None:
    result = evaluate_automatic_rollback(
        _snapshot(
            target_activation_id=None,
            target_seed_champion_history_id=None,
        )
    )

    assert result["decision"] == "BLOCKED"
    assert result["rollback_required"] is False
    assert result["reason_code"] == "rollback_target_provenance_missing"


def test_strategy_identity_mismatch_fails_closed() -> None:
    result = evaluate_automatic_rollback(
        _snapshot(
            agent_strategy_version_id=(
                "99999999-9999-4999-8999-999999999999"
            )
        )
    )

    assert result["decision"] == "BLOCKED"
    assert result["reason_code"] == (
        "activation_strategy_version_mismatch"
    )
