from app.services.champion_rollback import (
    BLOCKED,
    NO_ACTION,
    ROLLBACK_REQUIRED,
    evaluate_automatic_rollback_policy,
)


def _snapshot(**overrides):
    value = {
        "champion_action": "promoted",
        "previous_champion_version_id": (
            "11111111-1111-4111-8111-111111111111"
        ),
        "execution_authority_status": "ACTIVE",
        "agent_id": "22222222-2222-4222-8222-222222222222",
        "execution_halted": True,
        "execution_halt_reason": "DATA_INTEGRITY_FAILURE",
        "strategy_version_id": (
            "33333333-3333-4333-8333-333333333333"
        ),
        "agent_strategy_version_id": (
            "33333333-3333-4333-8333-333333333333"
        ),
        "target_restore_mode": "prior_activation",
        "seeded_target_healthy": False,
    }
    value.update(overrides)
    return value


def test_halted_active_promoted_champion_requires_rollback() -> None:
    result = evaluate_automatic_rollback_policy(_snapshot())

    assert result["decision"] == ROLLBACK_REQUIRED
    assert result["reason_code"] == "champion_execution_halted"
    assert result["execution_authority"] is False
    assert result["automatic_activation"] is False
    assert result["risk_guard_bypassed"] is False


def test_healthy_champion_is_noop() -> None:
    result = evaluate_automatic_rollback_policy(
        _snapshot(
            execution_halted=False,
            execution_halt_reason=None,
        )
    )

    assert result["decision"] == NO_ACTION
    assert result["reason_code"] == "execution_not_halted"


def test_only_promoted_champion_can_auto_rollback() -> None:
    result = evaluate_automatic_rollback_policy(
        _snapshot(champion_action="rollback")
    )

    assert result["decision"] == NO_ACTION
    assert result["reason_code"] == "current_champion_not_promoted"


def test_missing_previous_champion_fails_closed() -> None:
    result = evaluate_automatic_rollback_policy(
        _snapshot(previous_champion_version_id=None)
    )

    assert result["decision"] == BLOCKED
    assert result["reason_code"] == "previous_champion_missing"


def test_strategy_binding_mismatch_fails_closed() -> None:
    result = evaluate_automatic_rollback_policy(
        _snapshot(
            agent_strategy_version_id=(
                "44444444-4444-4444-8444-444444444444"
            )
        )
    )

    assert result["decision"] == BLOCKED
    assert result["reason_code"] == "strategy_binding_mismatch"


def test_seeded_incumbent_must_be_healthy() -> None:
    blocked = evaluate_automatic_rollback_policy(
        _snapshot(
            target_restore_mode="seeded_incumbent",
            seeded_target_healthy=False,
        )
    )
    allowed = evaluate_automatic_rollback_policy(
        _snapshot(
            target_restore_mode="seeded_incumbent",
            seeded_target_healthy=True,
        )
    )

    assert blocked["decision"] == BLOCKED
    assert blocked["reason_code"] == "seeded_rollback_target_unhealthy"
    assert allowed["decision"] == ROLLBACK_REQUIRED


def test_unrestorable_target_fails_closed() -> None:
    result = evaluate_automatic_rollback_policy(
        _snapshot(target_restore_mode="")
    )

    assert result["decision"] == BLOCKED
    assert result["reason_code"] == "rollback_target_not_restorable"
