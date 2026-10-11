"""Automatic, risk-preserving recovery plan for PROBATION minimum-order locks.

The colony and realtime-execution workers already close positions on
stop/take/max-hold and evaluate *fresh* entries. This planner observes their
progress; it never places an order, closes early, edits capital or changes
Risk Guard. It distinguishes temporary position occupancy, an overdue exit,
and a mathematical minimum-notional deadlock when flat.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

VERSION = "probation-auto-recovery-v1"


def _d(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (ValueError, TypeError, InvalidOperation):
        return None


def _utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def plan_probation_recovery(
    *,
    agent: dict[str, Any],
    rejection: dict[str, Any] | None,
    positions: list[dict[str, Any]] | None,
    now: datetime,
) -> dict[str, Any]:
    """Return a bounded, machine-readable plan. None means missing evidence.

    `rejection` must be the latest verified, current-strategy,
    min-notional rejection from a *fresh* BUY. Never use a previous genome.
    An empty positions list is credible only when the query succeeded.
    """
    base: dict[str, Any] = {
        "version": VERSION,
        "status": "not_applicable",
        "reason": "no_current_probation_rejection",
        "action": "none",
        "automatic_path": "existing_colony_entry_and_protective_exit_workers",
        "requires_operator_review": False,
        "can_modify_risk_policy": False,
        "can_force_trade": False,
        "execution_authority": False,
        "current_strategy_only": True,
        "evidence": {},
    }
    if str(agent.get("lifecycle_state") or "").upper() != "PROBATION" or rejection is None:
        return base

    if positions is None:
        return {
            **base,
            "status": "incomplete",
            "reason": "open_positions_unavailable",
            "action": "restore_position_evidence",
        }
    snapshot = rejection.get("snapshot") or {}
    if not isinstance(snapshot, dict):
        snapshot = {}
    symbol = str(rejection.get("symbol") or "")
    if not symbol:
        return {
            **base, "status": "incomplete",
            "reason": "rejection_symbol_missing",
            "action": "restore_risk_evidence",
        }
    if now.tzinfo is None:
        raise ValueError("now must be timezone aware")

    current = [
        item for item in positions
        if str(item.get("symbol") or "") == symbol
        and (_d(item.get("quantity")) or Decimal("0")) > 0
    ]
    max_hold = [_utc(p.get("max_exit_at")) for p in current]
    if current and any(dt is None for dt in max_hold):
        status, reason, action, review = (
            "incomplete", "position_expiry_missing", "restore_position_expiry", False,
        )
    elif current and any(now >= dt for dt in max_hold if dt is not None):
        status, reason, action, review = (
            "blocked", "protective_exit_overdue",
            "check_existing_protective_exit_worker", True,
        )
    elif current:
        status, reason, action, review = (
            "auto_recovering", "waiting_for_scheduled_protective_exit",
            "await_existing_protective_exit_then_fresh_buy", False,
        )
    else:
        # A flat agent still below the minimum allowed notional cannot
        # recover by waiting for positions to close. This is a fundamental
        # policy/capital constraint, not permission to override Risk Guard.
        genome = agent.get("genome") or {}
        equity = _d(agent.get("net_equity_usd"))
        max_pct = _d(genome.get("max_position_pct")) if isinstance(genome, dict) else None
        multiplier = _d(snapshot.get("effective_sizing_multiplier"))
        minimum = _d(snapshot.get("min_notional_usd"))
        if any(v is None for v in (equity, max_pct, multiplier, minimum)):
            status, reason, action, review = (
                "incomplete", "flat_capacity_evidence_missing",
                "restore_risk_sizing_evidence", False,
            )
        elif equity * max_pct * multiplier < minimum:
            status, reason, action, review = (
                "blocked", "flat_policy_min_notional_unreachable",
                "require_validated_successor_or_policy_review", True,
            )
        else:
            # A rejection observed while *already flat* cannot magically
            # be healed by another fresh BUY. Evidence that position
            # capacity was occupied at rejection time is necessary before
            # treating a now-flat account as automatically recoverable.
            remaining_at_rejection = _d(
                snapshot.get("remaining_position_capacity_usd")
            )
            full_position_capacity = equity * max_pct
            if remaining_at_rejection is None:
                status, reason, action, review = (
                    "incomplete", "capacity_release_evidence_missing",
                    "restore_risk_sizing_evidence", False,
                )
            elif remaining_at_rejection < full_position_capacity - Decimal("0.01"):
                status, reason, action, review = (
                    "auto_recovering", "flat_capacity_released",
                    "reassess_with_next_fresh_buy", False,
                )
            else:
                status, reason, action, review = (
                    "blocked", "flat_sizing_still_below_minimum",
                    "investigate_cash_risk_or_policy_capacity", True,
                )

    return {
        **base,
        "status": status,
        "reason": reason,
        "action": action,
        "requires_operator_review": review,
        "evidence": {
            "symbol": symbol,
            "rejected_at": rejection.get("created_at"),
            "position_count": len(current),
            "earliest_max_exit_at": min((dt for dt in max_hold if dt is not None), default=None),
            "latest_post_cap_notional_usd": snapshot.get("post_cap_notional_usd"),
            "latest_min_notional_usd": snapshot.get("min_notional_usd"),
            "effective_sizing_multiplier": snapshot.get("effective_sizing_multiplier"),
            "capacity_bottleneck": snapshot.get("base_notional_bottleneck"),
        },
    }


__all__ = ["VERSION", "plan_probation_recovery"]
