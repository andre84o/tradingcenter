from __future__ import annotations

from decimal import Decimal
from typing import Any

LIFECYCLE_METRIC_VERSION = "lifecycle-r-trading-only-v2"
ZERO = Decimal("0")


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _metric(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def _blocked(
    reason: str,
    *,
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    return {
        "lifecycle_planned_risk_usd": None,
        "lifecycle_pnl_usd": None,
        "lifecycle_r": None,
        "lifecycle_metric_version": LIFECYCLE_METRIC_VERSION,
        "lifecycle_evidence_reliable": False,
        "lifecycle_evidence_block_reason": reason,
        "lifecycle_evidence_snapshot": {
            **snapshot,
            "metric_version": LIFECYCLE_METRIC_VERSION,
            "evidence_reliable": False,
            "block_reason": reason,
        },
    }


def compute_lifecycle_r_evidence(
    *,
    outcome: dict[str, Any],
    entry_tranches: list[dict[str, Any]],
) -> dict[str, Any]:
    entry_trade_ids = [
        str(value)
        for value in (
            outcome.get("entry_trade_ids") or []
        )
    ]
    base_snapshot: dict[str, Any] = {
        "outcome_id": str(outcome.get("id") or ""),
        "closing_trade_id": str(
            outcome.get("closing_trade_id") or ""
        ),
        "ai_cost_scope": str(
            outcome.get("ai_cost_scope")
            or "entry_cycles_only"
        ),
        "pnl_semantics": (
            "actual_fill_cashflows_including_exchange_fees_"
            "and_realized_slippage_excluding_ai_overhead"
        ),
        "entry_trade_ids": entry_trade_ids,
    }

    if not entry_trade_ids:
        return _blocked(
            "MISSING_ENTRY_TRADES",
            snapshot=base_snapshot,
        )

    tranche_by_trade_id = {
        str(item.get("trade_id")): item
        for item in entry_tranches
        if item.get("trade_id") is not None
    }
    if set(tranche_by_trade_id) != set(entry_trade_ids):
        return _blocked(
            "MISSING_ENTRY_FILL",
            snapshot={
                **base_snapshot,
                "resolved_entry_trade_ids": sorted(
                    tranche_by_trade_id
                ),
            },
        )

    planned_risk = ZERO
    tranche_snapshot: list[dict[str, Any]] = []
    for trade_id in entry_trade_ids:
        tranche = tranche_by_trade_id[trade_id]
        decision_id = tranche.get("decision_id")
        if decision_id is None:
            return _blocked(
                "MISSING_ENTRY_DECISION_ID",
                snapshot=base_snapshot,
            )

        if not bool(tranche.get("risk_approved")):
            return _blocked(
                "UNTRUSTWORTHY_RISK_EVALUATION",
                snapshot={
                    **base_snapshot,
                    "trade_id": trade_id,
                    "decision_id": str(decision_id),
                },
            )
        if str(
            tranche.get("risk_approved_action") or ""
        ).lower() != "buy":
            return _blocked(
                "UNTRUSTWORTHY_RISK_EVALUATION",
                snapshot={
                    **base_snapshot,
                    "trade_id": trade_id,
                    "decision_id": str(decision_id),
                },
            )

        quantity = _d(tranche.get("quantity"))
        fill_price = _d(tranche.get("average_price"))
        stop_raw = tranche.get("stop_loss_price_usd")
        if stop_raw is None:
            return _blocked(
                "MISSING_RISK_STOP",
                snapshot={
                    **base_snapshot,
                    "trade_id": trade_id,
                    "decision_id": str(decision_id),
                },
            )
        stop = _d(stop_raw)
        if quantity <= ZERO or fill_price <= ZERO:
            return _blocked(
                "INVALID_ENTRY_FILL",
                snapshot={
                    **base_snapshot,
                    "trade_id": trade_id,
                    "decision_id": str(decision_id),
                },
            )

        risk_distance = fill_price - stop
        if stop <= ZERO or risk_distance <= ZERO:
            return _blocked(
                "INVALID_ENTRY_RISK_DISTANCE",
                snapshot={
                    **base_snapshot,
                    "trade_id": trade_id,
                    "decision_id": str(decision_id),
                    "fill_price_usd": _metric(fill_price),
                    "stop_loss_price_usd": _metric(stop),
                },
            )

        tranche_risk = quantity * risk_distance
        planned_risk += tranche_risk
        tranche_snapshot.append(
            {
                "trade_id": trade_id,
                "decision_id": str(decision_id),
                "quantity": _metric(quantity),
                "entry_fill_price_usd": _metric(fill_price),
                "stop_loss_price_usd": _metric(stop),
                "planned_risk_usd": _metric(tranche_risk),
            }
        )

    if planned_risk <= ZERO:
        return _blocked(
            "NON_POSITIVE_PLANNED_RISK",
            snapshot=base_snapshot,
        )

    # Use the fill-based P&L for lifecycle R. Historic AI-inclusive
    # economics are retained untouched for platform cost attribution.
    pnl_raw = outcome.get("net_trade_pnl_usd")
    if pnl_raw is None:
        return _blocked(
            "MISSING_LIFECYCLE_PNL",
            snapshot=base_snapshot,
        )
    lifecycle_pnl = _d(pnl_raw)
    lifecycle_r = lifecycle_pnl / planned_risk

    snapshot = {
        **base_snapshot,
        "metric_version": LIFECYCLE_METRIC_VERSION,
        "evidence_reliable": True,
        "entry_tranches": tranche_snapshot,
        "episode_planned_risk_usd": _metric(
            planned_risk
        ),
        "lifecycle_pnl_usd": _metric(lifecycle_pnl),
        "episode_r": _metric(lifecycle_r),
    }
    return {
        "lifecycle_planned_risk_usd": _metric(
            planned_risk
        ),
        "lifecycle_pnl_usd": _metric(lifecycle_pnl),
        "lifecycle_r": _metric(lifecycle_r),
        "lifecycle_metric_version": LIFECYCLE_METRIC_VERSION,
        "lifecycle_evidence_reliable": True,
        "lifecycle_evidence_block_reason": None,
        "lifecycle_evidence_snapshot": snapshot,
    }
