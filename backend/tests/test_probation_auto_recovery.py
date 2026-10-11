"""PROBATION recovery: evidence-grounded auto path with no execution authority."""
from datetime import datetime, timedelta, timezone

from app.services.probation_auto_recovery import plan_probation_recovery

NOW = datetime(2026, 10, 12, tzinfo=timezone.utc)
AGENT = {
    "lifecycle_state": "PROBATION",
    "net_equity_usd": "84.06859516",
    "genome": {"max_position_pct": "0.25"},
}
REJECTION = {
    "symbol": "BTC/USD",
    "created_at": NOW - timedelta(minutes=2),
    "snapshot": {
        "base_notional_bottleneck": "POSITION_CAPACITY",
        "remaining_position_capacity_usd": "15.75",
        "post_cap_notional_usd": "3.9388792358",
        "min_notional_usd": "5",
        "effective_sizing_multiplier": "0.25",
    },
}


def _plan(agent=None, rejection=None, positions=(), now=NOW):
    return plan_probation_recovery(
        agent=agent if agent is not None else AGENT,
        rejection=rejection if rejection is not None else REJECTION,
        positions=list(positions) if positions is not None else None,
        now=now,
    )


def test_open_position_waits_for_existing_protective_exit() -> None:
    result = _plan(positions=[{
        "symbol": "BTC/USD", "quantity": "0.0001",
        "max_exit_at": NOW + timedelta(hours=1),
    }])
    assert result["status"] == "auto_recovering"
    assert result["reason"] == "waiting_for_scheduled_protective_exit"
    assert result["action"] == "await_existing_protective_exit_then_fresh_buy"
    assert result["evidence"]["position_count"] == 1
    assert result["execution_authority"] is False
    assert result["can_force_trade"] is False


def test_overdue_position_escalates_instead_of_opening_new_trade() -> None:
    result = _plan(positions=[{
        "symbol": "BTC/USD", "quantity": "0.0001",
        "max_exit_at": NOW - timedelta(minutes=3),
    }])
    assert result["status"] == "blocked"
    assert result["reason"] == "protective_exit_overdue"
    assert result["requires_operator_review"] is True
    assert result["action"] == "check_existing_protective_exit_worker"


def test_closed_position_triggers_fresh_normal_risk_recheck() -> None:
    result = _plan(positions=[])
    assert result["status"] == "auto_recovering"
    assert result["reason"] == "flat_capacity_released"
    assert result["action"] == "reassess_with_next_fresh_buy"
    assert result["can_modify_risk_policy"] is False


def test_mathematically_insufficient_flat_account_remains_blocked() -> None:
    result = _plan(
        agent={**AGENT, "net_equity_usd": "70"},
        positions=[],
    )
    assert result["status"] == "blocked"
    assert result["reason"] == "flat_policy_min_notional_unreachable"
    assert result["requires_operator_review"] is True
    assert result["can_modify_risk_policy"] is False


def test_missing_positions_never_invents_recovery() -> None:
    result = _plan(positions=None)
    assert result["status"] == "incomplete"
    assert result["reason"] == "open_positions_unavailable"


def test_missing_minimum_size_audit_never_invents_capacity() -> None:
    result = _plan(rejection={**REJECTION, "snapshot": {}}, positions=[])
    assert result["status"] == "incomplete"
    assert result["reason"] == "flat_capacity_evidence_missing"


def test_missing_expiry_is_not_treated_as_safe_to_wait() -> None:
    result = _plan(positions=[{
        "symbol": "BTC/USD", "quantity": "0.0001",
        "max_exit_at": None,
    }])
    assert result["status"] == "incomplete"
    assert result["reason"] == "position_expiry_missing"


def test_unrelated_position_does_not_block_btc_recheck() -> None:
    result = _plan(positions=[{
        "symbol": "ETH/USD", "quantity": "0.01",
        "max_exit_at": NOW + timedelta(hours=5),
    }])
    assert result["status"] == "auto_recovering"
    assert result["evidence"]["position_count"] == 0


def test_non_probation_is_not_reclassified() -> None:
    result = _plan(agent={**AGENT, "lifecycle_state": "ACTIVE"})
    assert result["status"] == "not_applicable"


def test_only_fresh_strategy_denial_is_intended_input() -> None:
    assert _plan()["current_strategy_only"] is True
    assert _plan()["automatic_path"] == "existing_colony_entry_and_protective_exit_workers"


def test_timezone_aware_datetime_required() -> None:
    import pytest
    with pytest.raises(ValueError, match="timezone aware"):
        _plan(now=datetime(2026, 10, 12))


def test_no_recovery_claim_when_last_rejection_was_already_flat() -> None:
    rejected_while_flat = {
        **REJECTION,
        "snapshot": {
            **REJECTION["snapshot"],
            "remaining_position_capacity_usd": "21.01714879",
        },
    }
    result = _plan(rejection=rejected_while_flat, positions=[])
    assert result["status"] == "blocked"
    assert result["reason"] == "flat_sizing_still_below_minimum"
    assert result["requires_operator_review"] is True


def test_missing_capacity_release_evidence_never_claims_healed() -> None:
    missing_capacity = {
        **REJECTION,
        "snapshot": {
            key: value for key, value in REJECTION["snapshot"].items()
            if key != "remaining_position_capacity_usd"
        },
    }
    result = _plan(rejection=missing_capacity, positions=[])
    assert result["status"] == "incomplete"
    assert result["reason"] == "capacity_release_evidence_missing"
