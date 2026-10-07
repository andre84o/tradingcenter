from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.services.clock import utc_now
LIFECYCLE_POLICY_V1 = "lifecycle-policy-v1"

ZERO = Decimal("0")
ONE = Decimal("1")

ACTIVE_WINDOW = 20
ACTIVE_RECENT_WINDOW = 10
ACTIVE_EXPECTANCY_THRESHOLD_R = ZERO
ACTIVE_DRAWDOWN_THRESHOLD = Decimal("0.15")
MINIMUM_EXPECTANCY_IMPROVEMENT_R = Decimal("0.10")

PROBATION_RECOVERY_WINDOW = 20
PROBATION_RECENT_WINDOW = 10
PROBATION_MIN_DAYS = 14
PROBATION_RECOVERY_EXPECTANCY_R = Decimal("0.10")
PROBATION_RECENT_EXPECTANCY_R = ZERO
MINIMUM_PATH_RECOVERY = Decimal("0.33")

PROBATION_RETIREMENT_WINDOW = 40
PROBATION_REPLICATION_WINDOW = 20
PROBATION_RETIREMENT_EXPECTANCY_R = Decimal("-0.10")
PROBATION_REPLICATION_EXPECTANCY_R = ZERO
MAXIMUM_PATH_RECOVERY = Decimal("0.33")

STALLED_DAYS = 30
DEATH_CAPITAL_FLOOR_PCT = Decimal("0.25")
REPRODUCTION_MULTIPLIER = Decimal("3.0")


@dataclass(frozen=True)
class LifecycleEvaluation:
    from_state: str
    to_state: str | None
    decision: str
    reason: str
    evidence_quality: str
    evidence_block_reason: str | None
    metrics_snapshot: dict[str, Any]
    evaluation_window_start_outcome_id: str | None = None
    evaluation_window_end_outcome_id: str | None = None
    evaluation_window_start_at: datetime | None = None
    evaluation_window_end_at: datetime | None = None
    probation_evidence_status: str | None = None

    @property
    def transition_applied(self) -> bool:
        return (
            self.to_state is not None
            and self.to_state != self.from_state
        )


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.00000001")))


def _ordered(
    outcomes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return sorted(
        outcomes,
        key=lambda row: (
            _time(row["closed_at"]),
            str(row["id"]),
        ),
    )


def _drawdown(agent: dict[str, Any]) -> Decimal:
    peak = max(
        ZERO,
        _d(agent.get("peak_net_equity_usd")),
    )
    current = _d(agent.get("net_equity_usd"))
    if peak <= ZERO:
        return ZERO
    return max(ZERO, (peak - current) / peak)


def _equity_reliable(agent: dict[str, Any]) -> bool:
    return not (
        bool(agent.get("execution_halted"))
        and str(
            agent.get("execution_halt_reason") or ""
        ).strip().upper()
        == "DATA_INTEGRITY_FAILURE"
    )


def _runtime_integrity_ok(agent: dict[str, Any]) -> bool:
    return not bool(agent.get("execution_halted"))


def _window_reliability(
    window: list[dict[str, Any]],
) -> tuple[bool, str | None]:
    for outcome in window:
        if not bool(
            outcome.get("lifecycle_evidence_reliable")
        ):
            return (
                False,
                str(
                    outcome.get(
                        "lifecycle_evidence_block_reason"
                    )
                    or "UNRELIABLE_LIFECYCLE_R"
                ),
            )
        if outcome.get("lifecycle_r") is None:
            return False, "MISSING_LIFECYCLE_R"
    return True, None


def _expectancy(
    window: list[dict[str, Any]],
) -> Decimal:
    if not window:
        raise ValueError("expectancy window must not be empty")
    return sum(
        (_d(item["lifecycle_r"]) for item in window),
        ZERO,
    ) / Decimal(len(window))


def _window_metadata(
    window: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "evaluation_outcome_ids": [
            str(item["id"])
            for item in window
        ],
        "evaluation_window_count": len(window),
    }


def _evaluation(
    *,
    state: str,
    decision: str,
    reason: str,
    metrics: dict[str, Any],
    evidence_quality: str,
    evidence_block_reason: str | None = None,
    to_state: str | None = None,
    window: list[dict[str, Any]] | None = None,
    probation_evidence_status: str | None = None,
) -> LifecycleEvaluation:
    selected = window or []
    start = selected[0] if selected else None
    end = selected[-1] if selected else None
    merged_metrics = {
        **metrics,
        **(
            _window_metadata(selected)
            if selected
            else {}
        ),
    }
    return LifecycleEvaluation(
        from_state=state,
        to_state=to_state,
        decision=decision,
        reason=reason,
        evidence_quality=evidence_quality,
        evidence_block_reason=evidence_block_reason,
        metrics_snapshot=merged_metrics,
        evaluation_window_start_outcome_id=(
            str(start["id"]) if start else None
        ),
        evaluation_window_end_outcome_id=(
            str(end["id"]) if end else None
        ),
        evaluation_window_start_at=(
            _time(start["closed_at"]) if start else None
        ),
        evaluation_window_end_at=(
            _time(end["closed_at"]) if end else None
        ),
        probation_evidence_status=probation_evidence_status,
    )


def _path_recovery(
    agent: dict[str, Any],
) -> tuple[Decimal | None, str | None]:
    start_net_raw = agent.get(
        "probation_start_net_equity_usd"
    )
    start_peak_raw = agent.get(
        "probation_start_peak_equity_usd"
    )
    if start_net_raw is None or start_peak_raw is None:
        return None, "MISSING_PROBATION_EQUITY_BASELINE"

    start_net = _d(start_net_raw)
    start_peak = _d(start_peak_raw)
    denominator = start_peak - start_net
    if denominator <= ZERO:
        return None, "INVALID_PROBATION_RECOVERY_DENOMINATOR"

    current = _d(agent.get("net_equity_usd"))
    raw = (current - start_net) / denominator
    return max(ZERO, min(ONE, raw)), None


def _probation_status(
    *,
    probation_started_at: datetime,
    post_probation: list[dict[str, Any]],
    now: datetime,
) -> tuple[str, int]:
    valid_count = sum(
        1
        for item in post_probation
        if (
            bool(item.get("lifecycle_evidence_reliable"))
            and item.get("lifecycle_r") is not None
        )
    )
    if valid_count >= PROBATION_RECOVERY_WINDOW:
        return "SUFFICIENT", valid_count

    last_evidence_at = (
        _time(post_probation[-1]["closed_at"])
        if post_probation
        else probation_started_at
    )
    if (
        now - last_evidence_at
        >= timedelta(days=STALLED_DAYS)
    ):
        return "STALLED", valid_count
    return "COLLECTING", valid_count


def evaluate_lifecycle_v1(
    *,
    agent: dict[str, Any],
    outcomes: list[dict[str, Any]],
    now: datetime | None = None,
) -> LifecycleEvaluation:
    policy = str(
        agent.get("lifecycle_policy_version") or ""
    )
    if policy != LIFECYCLE_POLICY_V1:
        raise ValueError(
            "Lifecycle v1 evaluator requires "
            "lifecycle-policy-v1 assignment"
        )

    state = str(
        agent.get("lifecycle_state") or ""
    ).strip().upper()
    if state not in {
        "ACTIVE",
        "PROBATION",
        "RETIRED",
        "DEAD",
    }:
        raise ValueError(
            f"Unsupported lifecycle state: {state or '<empty>'}"
        )

    current_time = now or utc_now()
    ordered = _ordered(outcomes)
    drawdown = _drawdown(agent)
    birth = _d(agent.get("birth_capital_usd"))
    net = _d(agent.get("net_equity_usd"))
    death_floor = birth * DEATH_CAPITAL_FLOOR_PCT
    equity_reliable = _equity_reliable(agent)
    runtime_ok = _runtime_integrity_ok(agent)

    base_metrics: dict[str, Any] = {
        "policy_version": LIFECYCLE_POLICY_V1,
        "total_completed_episode_count": len(ordered),
        "net_equity_usd": _metric(net),
        "peak_net_equity_usd": _metric(
            _d(agent.get("peak_net_equity_usd"))
        ),
        "current_drawdown_pct": _metric(drawdown),
        "birth_capital_usd": _metric(birth),
        "capital_floor_pct": _metric(
            DEATH_CAPITAL_FLOOR_PCT
        ),
        "calculated_death_floor_usd": _metric(
            death_floor
        ),
        "equity_reliability": equity_reliable,
        "execution_halted": bool(
            agent.get("execution_halted")
        ),
        "execution_halt_reason": agent.get(
            "execution_halt_reason"
        ),
    }

    if (
        state not in {"RETIRED", "DEAD"}
        and equity_reliable
        and birth > ZERO
        and net <= death_floor
    ):
        return _evaluation(
            state=state,
            to_state="DEAD",
            decision="MARK_DEAD",
            reason="CAPITAL_FLOOR_BREACH",
            evidence_quality="RELIABLE",
            metrics={
                **base_metrics,
                "death_reason": "CAPITAL_FLOOR_BREACH",
            },
        )

    if state in {"RETIRED", "DEAD"}:
        return _evaluation(
            state=state,
            decision="NO_TRANSITION",
            reason="TERMINAL_STATE",
            evidence_quality="NOT_APPLICABLE",
            metrics=base_metrics,
        )

    if state == "ACTIVE":
        if len(ordered) < ACTIVE_WINDOW:
            return _evaluation(
                state=state,
                decision="NO_TRANSITION",
                reason="INSUFFICIENT_EPISODES",
                evidence_quality="NOT_APPLICABLE",
                metrics={
                    **base_metrics,
                    "required_episode_count": ACTIVE_WINDOW,
                },
            )

        window = ordered[-ACTIVE_WINDOW:]
        reliable, block_reason = _window_reliability(
            window
        )
        if not reliable:
            return _evaluation(
                state=state,
                decision="NO_TRANSITION",
                reason="EVIDENCE_BLOCKED",
                evidence_quality="BLOCKED",
                evidence_block_reason=block_reason,
                metrics=base_metrics,
                window=window,
            )
        if not runtime_ok:
            return _evaluation(
                state=state,
                decision="NO_TRANSITION",
                reason="RUNTIME_INTEGRITY_BLOCK",
                evidence_quality="BLOCKED",
                evidence_block_reason="EXECUTION_HALTED",
                metrics=base_metrics,
                window=window,
            )

        full_expectancy = _expectancy(window)
        recent = window[-ACTIVE_RECENT_WINDOW:]
        recent_expectancy = _expectancy(recent)
        material_improvement = (
            recent_expectancy
            >= full_expectancy
            + MINIMUM_EXPECTANCY_IMPROVEMENT_R
        )
        metrics = {
            **base_metrics,
            "full_20_expectancy_r": _metric(
                full_expectancy
            ),
            "recent_10_expectancy_r": _metric(
                recent_expectancy
            ),
            "minimum_expectancy_improvement_r": _metric(
                MINIMUM_EXPECTANCY_IMPROVEMENT_R
            ),
            "material_improvement": material_improvement,
            "active_drawdown_threshold_pct": _metric(
                ACTIVE_DRAWDOWN_THRESHOLD
            ),
        }

        if (
            full_expectancy
            < ACTIVE_EXPECTANCY_THRESHOLD_R
            and drawdown >= ACTIVE_DRAWDOWN_THRESHOLD
            and not material_improvement
        ):
            return _evaluation(
                state=state,
                to_state="PROBATION",
                decision="ENTER_PROBATION",
                reason="NEGATIVE_EDGE_EVIDENCE",
                evidence_quality="RELIABLE",
                metrics=metrics,
                window=window,
                probation_evidence_status="COLLECTING",
            )

        return _evaluation(
            state=state,
            decision="NO_TRANSITION",
            reason="ACTIVE_CRITERIA_NOT_MET",
            evidence_quality="RELIABLE",
            metrics=metrics,
            window=window,
        )

    probation_started_raw = agent.get(
        "probation_started_at"
    )
    if probation_started_raw is None:
        return _evaluation(
            state=state,
            decision="NO_TRANSITION",
            reason="EVIDENCE_BLOCKED",
            evidence_quality="BLOCKED",
            evidence_block_reason="MISSING_PROBATION_STARTED_AT",
            metrics=base_metrics,
            probation_evidence_status="COLLECTING",
        )

    probation_started_at = _time(
        probation_started_raw
    )
    post_probation = [
        item
        for item in ordered
        if _time(item["opened_at"]) >= probation_started_at
    ]
    status, valid_count = _probation_status(
        probation_started_at=probation_started_at,
        post_probation=post_probation,
        now=current_time,
    )
    recovery, recovery_block = _path_recovery(agent)

    probation_metrics = {
        **base_metrics,
        "probation_started_at": probation_started_at.isoformat(),
        "post_probation_completed_episode_count": len(
            post_probation
        ),
        "post_probation_valid_episode_count": valid_count,
        "probation_evidence_status": status,
        "path_recovery_fraction": _metric(recovery),
        "path_recovery_block_reason": recovery_block,
        "probation_elapsed_days": (
            current_time - probation_started_at
        ).total_seconds()
        / 86400,
    }

    if not runtime_ok:
        return _evaluation(
            state=state,
            decision="NO_TRANSITION",
            reason="RUNTIME_INTEGRITY_BLOCK",
            evidence_quality="BLOCKED",
            evidence_block_reason="EXECUTION_HALTED",
            metrics=probation_metrics,
            probation_evidence_status=status,
        )

    if len(post_probation) >= PROBATION_RETIREMENT_WINDOW:
        retirement_window = post_probation[
            -PROBATION_RETIREMENT_WINDOW:
        ]
        reliable, block_reason = _window_reliability(
            retirement_window
        )
        if reliable and recovery is not None:
            full_expectancy = _expectancy(
                retirement_window
            )
            first = retirement_window[
                :PROBATION_REPLICATION_WINDOW
            ]
            second = retirement_window[
                PROBATION_REPLICATION_WINDOW:
            ]
            recent = retirement_window[
                -PROBATION_RECENT_WINDOW:
            ]
            first_expectancy = _expectancy(first)
            second_expectancy = _expectancy(second)
            recent_expectancy = _expectancy(recent)
            material_improvement = (
                recent_expectancy
                >= full_expectancy
                + MINIMUM_EXPECTANCY_IMPROVEMENT_R
            )
            retirement_metrics = {
                **probation_metrics,
                "full_40_expectancy_r": _metric(
                    full_expectancy
                ),
                "first_20_expectancy_r": _metric(
                    first_expectancy
                ),
                "second_20_expectancy_r": _metric(
                    second_expectancy
                ),
                "recent_10_expectancy_r": _metric(
                    recent_expectancy
                ),
                "material_improvement": material_improvement,
            }
            if (
                full_expectancy
                <= PROBATION_RETIREMENT_EXPECTANCY_R
                and first_expectancy
                < PROBATION_REPLICATION_EXPECTANCY_R
                and second_expectancy
                < PROBATION_REPLICATION_EXPECTANCY_R
                and not material_improvement
                and recovery < MAXIMUM_PATH_RECOVERY
                and status == "SUFFICIENT"
            ):
                return _evaluation(
                    state=state,
                    to_state="RETIRED",
                    decision="RETIRE_AGENT",
                    reason="PERSISTENT_NEGATIVE_EDGE",
                    evidence_quality="RELIABLE",
                    metrics=retirement_metrics,
                    window=retirement_window,
                    probation_evidence_status=status,
                )
        elif not reliable:
            probation_metrics[
                "retirement_window_block_reason"
            ] = block_reason
        else:
            probation_metrics[
                "retirement_window_block_reason"
            ] = recovery_block

    if len(post_probation) >= PROBATION_RECOVERY_WINDOW:
        recovery_window = post_probation[
            -PROBATION_RECOVERY_WINDOW:
        ]
        reliable, block_reason = _window_reliability(
            recovery_window
        )
        if not reliable:
            return _evaluation(
                state=state,
                decision="NO_TRANSITION",
                reason="EVIDENCE_BLOCKED",
                evidence_quality="BLOCKED",
                evidence_block_reason=block_reason,
                metrics=probation_metrics,
                window=recovery_window,
                probation_evidence_status=status,
            )
        if recovery is None:
            return _evaluation(
                state=state,
                decision="NO_TRANSITION",
                reason="EVIDENCE_BLOCKED",
                evidence_quality="BLOCKED",
                evidence_block_reason=recovery_block,
                metrics=probation_metrics,
                window=recovery_window,
                probation_evidence_status=status,
            )

        expectancy = _expectancy(recovery_window)
        recent = recovery_window[-PROBATION_RECENT_WINDOW:]
        recent_expectancy = _expectancy(recent)
        recovery_metrics = {
            **probation_metrics,
            "full_20_expectancy_r": _metric(expectancy),
            "recent_10_expectancy_r": _metric(
                recent_expectancy
            ),
        }
        elapsed = current_time - probation_started_at
        if (
            elapsed >= timedelta(days=PROBATION_MIN_DAYS)
            and expectancy >= PROBATION_RECOVERY_EXPECTANCY_R
            and recent_expectancy
            > PROBATION_RECENT_EXPECTANCY_R
            and recovery >= MINIMUM_PATH_RECOVERY
        ):
            return _evaluation(
                state=state,
                to_state="ACTIVE",
                decision="RECOVER_ACTIVE",
                reason="EDGE_RECOVERED",
                evidence_quality="RELIABLE",
                metrics=recovery_metrics,
                window=recovery_window,
                probation_evidence_status=status,
            )

        return _evaluation(
            state=state,
            decision="NO_TRANSITION",
            reason="RECOVERY_CRITERIA_NOT_MET",
            evidence_quality="RELIABLE",
            metrics=recovery_metrics,
            window=recovery_window,
            probation_evidence_status=status,
        )

    return _evaluation(
        state=state,
        decision="NO_TRANSITION",
        reason=(
            "PROBATION_STALLED"
            if status == "STALLED"
            else "COLLECTING_EVIDENCE"
        ),
        evidence_quality="NOT_APPLICABLE",
        metrics=probation_metrics,
        probation_evidence_status=status,
    )



def manual_permanent_kill_evaluation_v1(
    *,
    agent: dict[str, Any],
) -> LifecycleEvaluation:
    if (
        str(agent.get("lifecycle_policy_version") or "")
        != LIFECYCLE_POLICY_V1
    ):
        raise ValueError(
            "Manual permanent kill requires lifecycle-policy-v1"
        )
    state = str(
        agent.get("lifecycle_state") or ""
    ).strip().upper()
    if state not in {"ACTIVE", "PROBATION"}:
        raise ValueError(
            "Manual permanent kill requires ACTIVE or PROBATION"
        )
    birth = _d(agent.get("birth_capital_usd"))
    net = _d(agent.get("net_equity_usd"))
    return _evaluation(
        state=state,
        to_state="DEAD",
        decision="MARK_DEAD",
        reason="MANUAL_PERMANENT_KILL",
        evidence_quality="NOT_APPLICABLE",
        metrics={
            "policy_version": LIFECYCLE_POLICY_V1,
            "death_reason": "MANUAL_PERMANENT_KILL",
            "birth_capital_usd": _metric(birth),
            "net_equity_usd": _metric(net),
            "capital_floor_pct": _metric(
                DEATH_CAPITAL_FLOOR_PCT
            ),
            "calculated_death_floor_usd": _metric(
                birth * DEATH_CAPITAL_FLOOR_PCT
            ),
            "equity_reliability": _equity_reliable(agent),
            "operator_initiated": True,
        },
    )

def reproduction_eligible_v1(
    *,
    agent: dict[str, Any],
) -> bool:
    if (
        str(agent.get("lifecycle_policy_version") or "")
        != LIFECYCLE_POLICY_V1
    ):
        return False
    if (
        str(agent.get("lifecycle_state") or "").upper()
        != "ACTIVE"
    ):
        return False
    if bool(agent.get("execution_halted")):
        return False
    birth = _d(agent.get("birth_capital_usd"))
    net = _d(agent.get("net_equity_usd"))
    return (
        birth > ZERO
        and net >= birth * REPRODUCTION_MULTIPLIER
    )
