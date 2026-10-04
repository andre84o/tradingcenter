from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services.lifecycle_v2 import (
    LIFECYCLE_POLICY_V1,
    evaluate_lifecycle_v1,
    manual_permanent_kill_evaluation_v1,
    reproduction_eligible_v1,
)


NOW = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)


def _agent(**overrides):
    values = {
        "lifecycle_policy_version": LIFECYCLE_POLICY_V1,
        "lifecycle_state": "ACTIVE",
        "birth_capital_usd": Decimal("100"),
        "net_equity_usd": Decimal("80"),
        "peak_net_equity_usd": Decimal("100"),
        "execution_halted": False,
        "execution_halt_reason": None,
        "probation_started_at": None,
        "probation_start_net_equity_usd": None,
        "probation_start_peak_equity_usd": None,
    }
    values.update(overrides)
    return values


def _outcomes(
    values,
    *,
    start=None,
    reliable=True,
):
    start_time = start or (
        NOW - timedelta(days=len(values) + 1)
    )
    rows = []
    for index, value in enumerate(values):
        opened = start_time + timedelta(days=index)
        rows.append(
            {
                "id": f"00000000-0000-4000-8000-{index:012d}",
                "opened_at": opened,
                "closed_at": opened + timedelta(hours=1),
                "lifecycle_r": (
                    Decimal(str(value))
                    if reliable
                    else None
                ),
                "lifecycle_evidence_reliable": reliable,
                "lifecycle_evidence_block_reason": (
                    None if reliable else "MISSING_RISK_STOP"
                ),
            }
        )
    return rows


def test_active_enters_probation_only_with_negative_edge_and_drawdown() -> None:
    result = evaluate_lifecycle_v1(
        agent=_agent(),
        outcomes=_outcomes([-0.2] * 20),
        now=NOW,
    )

    assert result.transition_applied is True
    assert result.to_state == "PROBATION"
    assert result.reason == "NEGATIVE_EDGE_EVIDENCE"
    assert result.probation_evidence_status == "COLLECTING"
    assert (
        result.metrics_snapshot["full_20_expectancy_r"]
        == "-0.20000000"
    )
    assert (
        len(result.metrics_snapshot["evaluation_outcome_ids"])
        == 20
    )


def test_active_negative_edge_without_drawdown_stays_active() -> None:
    result = evaluate_lifecycle_v1(
        agent=_agent(
            net_equity_usd=Decimal("92"),
            peak_net_equity_usd=Decimal("100"),
        ),
        outcomes=_outcomes([-0.2] * 20),
        now=NOW,
    )

    assert result.transition_applied is False
    assert result.reason == "ACTIVE_CRITERIA_NOT_MET"


def test_active_window_blocks_on_unreliable_episode_without_backfill_skip() -> None:
    rows = _outcomes([-0.2] * 21)
    rows[-5]["lifecycle_evidence_reliable"] = False
    rows[-5]["lifecycle_evidence_block_reason"] = "MISSING_RISK_STOP"
    rows[-5]["lifecycle_r"] = None

    result = evaluate_lifecycle_v1(
        agent=_agent(),
        outcomes=rows,
        now=NOW,
    )

    assert result.transition_applied is False
    assert result.evidence_quality == "BLOCKED"
    assert result.evidence_block_reason == "MISSING_RISK_STOP"
    assert (
        str(rows[0]["id"])
        not in result.metrics_snapshot["evaluation_outcome_ids"]
    )
    assert (
        str(rows[-5]["id"])
        in result.metrics_snapshot["evaluation_outcome_ids"]
    )


def test_probation_recovers_after_20_new_episodes_and_14_days() -> None:
    probation_started = NOW - timedelta(days=20)
    post = _outcomes(
        [0.2] * 20,
        start=probation_started + timedelta(hours=1),
    )
    result = evaluate_lifecycle_v1(
        agent=_agent(
            lifecycle_state="PROBATION",
            net_equity_usd=Decimal("90"),
            peak_net_equity_usd=Decimal("100"),
            probation_started_at=probation_started,
            probation_start_net_equity_usd=Decimal("80"),
            probation_start_peak_equity_usd=Decimal("100"),
        ),
        outcomes=post,
        now=NOW,
    )

    assert result.transition_applied is True
    assert result.to_state == "ACTIVE"
    assert result.reason == "EDGE_RECOVERED"
    assert result.probation_evidence_status == "SUFFICIENT"
    assert (
        result.metrics_snapshot["path_recovery_fraction"]
        == "0.50000000"
    )


def test_probation_does_not_recover_before_14_days() -> None:
    probation_started = NOW - timedelta(days=10)
    post = _outcomes(
        [0.2] * 20,
        start=probation_started + timedelta(minutes=1),
    )

    result = evaluate_lifecycle_v1(
        agent=_agent(
            lifecycle_state="PROBATION",
            net_equity_usd=Decimal("90"),
            peak_net_equity_usd=Decimal("100"),
            probation_started_at=probation_started,
            probation_start_net_equity_usd=Decimal("80"),
            probation_start_peak_equity_usd=Decimal("100"),
        ),
        outcomes=post,
        now=NOW,
    )

    assert result.transition_applied is False
    assert result.reason == "RECOVERY_CRITERIA_NOT_MET"


def test_probation_retires_on_replicated_negative_edge() -> None:
    probation_started = NOW - timedelta(days=60)
    post = _outcomes(
        [-0.2] * 40,
        start=probation_started + timedelta(hours=1),
    )

    result = evaluate_lifecycle_v1(
        agent=_agent(
            lifecycle_state="PROBATION",
            net_equity_usd=Decimal("82"),
            peak_net_equity_usd=Decimal("100"),
            probation_started_at=probation_started,
            probation_start_net_equity_usd=Decimal("80"),
            probation_start_peak_equity_usd=Decimal("100"),
        ),
        outcomes=post,
        now=NOW,
    )

    assert result.transition_applied is True
    assert result.to_state == "RETIRED"
    assert result.reason == "PERSISTENT_NEGATIVE_EDGE"
    assert (
        result.metrics_snapshot["first_20_expectancy_r"]
        == "-0.20000000"
    )
    assert (
        result.metrics_snapshot["second_20_expectancy_r"]
        == "-0.20000000"
    )


def test_probation_stalled_is_diagnostic_only() -> None:
    probation_started = NOW - timedelta(days=31)

    result = evaluate_lifecycle_v1(
        agent=_agent(
            lifecycle_state="PROBATION",
            probation_started_at=probation_started,
            probation_start_net_equity_usd=Decimal("80"),
            probation_start_peak_equity_usd=Decimal("100"),
        ),
        outcomes=[],
        now=NOW,
    )

    assert result.transition_applied is False
    assert result.reason == "PROBATION_STALLED"
    assert result.probation_evidence_status == "STALLED"


def test_capital_floor_death_uses_birth_capital_not_peak() -> None:
    result = evaluate_lifecycle_v1(
        agent=_agent(
            birth_capital_usd=Decimal("100"),
            net_equity_usd=Decimal("25"),
            peak_net_equity_usd=Decimal("400"),
        ),
        outcomes=[],
        now=NOW,
    )

    assert result.transition_applied is True
    assert result.to_state == "DEAD"
    assert result.reason == "CAPITAL_FLOOR_BREACH"
    assert (
        result.metrics_snapshot["calculated_death_floor_usd"]
        == "25.00000000"
    )


def test_data_integrity_halt_blocks_automatic_capital_floor_death() -> None:
    result = evaluate_lifecycle_v1(
        agent=_agent(
            net_equity_usd=Decimal("10"),
            execution_halted=True,
            execution_halt_reason="DATA_INTEGRITY_FAILURE",
        ),
        outcomes=[],
        now=NOW,
    )

    assert result.transition_applied is False
    assert result.to_state is None


def test_reproduction_requires_active_unhalted_v1_agent_at_3x() -> None:
    base = _agent(
        net_equity_usd=Decimal("300"),
        peak_net_equity_usd=Decimal("300"),
    )
    assert reproduction_eligible_v1(agent=base) is True
    assert reproduction_eligible_v1(
        agent={**base, "lifecycle_state": "PROBATION"}
    ) is False
    assert reproduction_eligible_v1(
        agent={**base, "execution_halted": True}
    ) is False
    assert reproduction_eligible_v1(
        agent={**base, "net_equity_usd": Decimal("299.99")}
    ) is False


def test_pre_probation_opened_episode_does_not_count_as_new_evidence() -> None:
    probation_started = NOW - timedelta(days=20)
    before = _outcomes(
        [1.0],
        start=probation_started - timedelta(hours=2),
    )[0]
    before["closed_at"] = probation_started + timedelta(hours=2)
    post = _outcomes(
        [0.2] * 19,
        start=probation_started + timedelta(hours=3),
    )

    result = evaluate_lifecycle_v1(
        agent=_agent(
            lifecycle_state="PROBATION",
            net_equity_usd=Decimal("90"),
            peak_net_equity_usd=Decimal("100"),
            probation_started_at=probation_started,
            probation_start_net_equity_usd=Decimal("80"),
            probation_start_peak_equity_usd=Decimal("100"),
        ),
        outcomes=[before, *post],
        now=NOW,
    )

    assert result.transition_applied is False
    assert (
        result.metrics_snapshot[
            "post_probation_completed_episode_count"
        ]
        == 19
    )


def test_high_path_recovery_cannot_override_bad_recovery_expectancy() -> None:
    probation_started = NOW - timedelta(days=20)
    result = evaluate_lifecycle_v1(
        agent=_agent(
            lifecycle_state="PROBATION",
            net_equity_usd=Decimal("100"),
            peak_net_equity_usd=Decimal("100"),
            probation_started_at=probation_started,
            probation_start_net_equity_usd=Decimal("80"),
            probation_start_peak_equity_usd=Decimal("100"),
        ),
        outcomes=_outcomes(
            [-0.05] * 20,
            start=probation_started + timedelta(hours=1),
        ),
        now=NOW,
    )

    assert result.transition_applied is False
    assert result.reason == "RECOVERY_CRITERIA_NOT_MET"
    assert (
        result.metrics_snapshot["path_recovery_fraction"]
        == "1.00000000"
    )


def test_recent_material_improvement_prevents_retirement() -> None:
    probation_started = NOW - timedelta(days=60)
    values = [-0.30] * 30 + [0.20] * 10
    result = evaluate_lifecycle_v1(
        agent=_agent(
            lifecycle_state="PROBATION",
            net_equity_usd=Decimal("82"),
            peak_net_equity_usd=Decimal("100"),
            probation_started_at=probation_started,
            probation_start_net_equity_usd=Decimal("80"),
            probation_start_peak_equity_usd=Decimal("100"),
        ),
        outcomes=_outcomes(
            values,
            start=probation_started + timedelta(hours=1),
        ),
        now=NOW,
    )

    assert result.to_state != "RETIRED"


def test_manual_permanent_kill_builds_terminal_dead_evaluation() -> None:
    result = manual_permanent_kill_evaluation_v1(
        agent=_agent()
    )

    assert result.transition_applied is True
    assert result.to_state == "DEAD"
    assert result.reason == "MANUAL_PERMANENT_KILL"
    assert result.metrics_snapshot["operator_initiated"] is True
