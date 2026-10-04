from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any, Iterable

from app.services.scale_in_research import (
    reconstruct_position_episodes,
    replay_scale_in_episode,
)

ZERO = Decimal("0")


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        if value is None:
            return Decimal(default)
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(
        value.quantize(Decimal("0.00000001")),
        "f",
    )


def _buy_rows(
    episode: dict[str, Any],
) -> list[dict[str, Any]]:
    return [
        row
        for row in episode.get("trade_rows", [])
        if str(row.get("side") or "").lower() == "buy"
    ]


def _entry_notional(
    trade: dict[str, Any],
) -> Decimal:
    notional = _d(trade.get("gross_notional_usd"))
    if notional > ZERO:
        return notional
    return (
        _d(trade.get("quantity"))
        * _d(trade.get("average_price"))
    )


def _not_evaluable_row(
    *,
    episode: dict[str, Any],
    tranche_pct: Decimal,
    reason: str,
) -> dict[str, Any]:
    return {
        "parent_entry_trade_id": (
            episode["parent_entry_trade_id"]
        ),
        "agent_id": episode["agent_id"],
        "symbol": episode["symbol"],
        "episode_status": episode["status"],
        "opened_at": episode["opened_at"].isoformat(),
        "closed_at": (
            episode["closed_at"].isoformat()
            if episode.get("closed_at") is not None
            else None
        ),
        "tranche_pct": _metric(tranche_pct),
        "mode": "staged_initial_entry_only",
        "evaluation_status": (
            "RULE_CANNOT_BE_RELIABLY_EVALUATED"
        ),
        "evaluation_reason": reason,
        "actual_buy_count": len(_buy_rows(episode)),
        "actual_net_pnl_usd": (
            _metric(_d(episode["actual_net_pnl_usd"]))
            if episode.get("actual_net_pnl_usd")
            is not None
            else None
        ),
        "counterfactual_net_pnl_usd": None,
        "improvement_usd": None,
        "actual_initial_notional_usd": None,
        "counterfactual_initial_notional_usd": None,
        "counterfactual_fills": 0,
        "fills": [],
        "frozen_actual_exit": None,
    }


def replay_staged_initial_entry_episode(
    *,
    episode: dict[str, Any],
    signals_by_id: dict[str, dict[str, Any]],
    tranche_pct: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> dict[str, Any]:
    """Replay exactly one staged initial BUY and freeze the actual exit.

    Episodes with multiple historical BUY fills are excluded from the primary
    initial-entry sizing comparison because removing later actual fills would
    otherwise mix staged-entry research with scale-in research.
    """

    buys = _buy_rows(episode)
    if len(buys) != 1:
        return _not_evaluable_row(
            episode=episode,
            tranche_pct=tranche_pct,
            reason=(
                "MULTIPLE_ACTUAL_BUYS_NOT_INITIAL_ONLY_COMPARABLE"
                if len(buys) > 1
                else "NO_ACTUAL_BUY"
            ),
        )

    decision_ids = episode.get("entry_decision_ids") or []
    if not decision_ids:
        return _not_evaluable_row(
            episode=episode,
            tranche_pct=tranche_pct,
            reason="INITIAL_ENTRY_DECISION_MISSING",
        )

    initial_decision_id = str(decision_ids[0])
    signal = signals_by_id.get(initial_decision_id)
    if signal is None:
        return _not_evaluable_row(
            episode=episode,
            tranche_pct=tranche_pct,
            reason="INITIAL_ENTRY_RISK_SNAPSHOT_MISSING",
        )

    result = replay_scale_in_episode(
        episode=episode,
        signals=[signal],
        tranche_pct=tranche_pct,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        include_blocked_scale_ins=False,
    )
    result["mode"] = "staged_initial_entry_only"
    result["actual_buy_count"] = 1
    result["actual_initial_notional_usd"] = _metric(
        _entry_notional(buys[0])
    )

    initial_fill = next(
        (
            fill
            for fill in result.get("fills", [])
            if (
                fill.get("decision_id")
                == initial_decision_id
                and fill.get("filled") is True
            )
        ),
        None,
    )
    result["counterfactual_initial_notional_usd"] = (
        initial_fill.get("notional_usd")
        if initial_fill is not None
        else None
    )
    return result


def _profit_factor(
    values: Iterable[Decimal],
) -> str | None:
    items = list(values)
    gross_profit = sum(
        (value for value in items if value > ZERO),
        ZERO,
    )
    gross_loss = -sum(
        (value for value in items if value < ZERO),
        ZERO,
    )
    if gross_loss <= ZERO:
        return None
    return _metric(gross_profit / gross_loss)


def summarize_staged_entry_variant(
    rows: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    items = list(rows)
    evaluable = [
        row
        for row in items
        if row.get("evaluation_status") == "RULE_TESTED"
    ]
    closed = [
        row
        for row in evaluable
        if (
            row.get("actual_net_pnl_usd") is not None
            and row.get("counterfactual_net_pnl_usd")
            is not None
        )
    ]

    actual_values = [
        _d(row["actual_net_pnl_usd"])
        for row in closed
    ]
    staged_values = [
        _d(row["counterfactual_net_pnl_usd"])
        for row in closed
    ]
    actual_total = sum(actual_values, ZERO)
    staged_total = sum(staged_values, ZERO)

    winners = [
        (actual, staged)
        for actual, staged
        in zip(actual_values, staged_values)
        if actual > ZERO
    ]
    losers = [
        (actual, staged)
        for actual, staged
        in zip(actual_values, staged_values)
        if actual < ZERO
    ]
    flats = [
        (actual, staged)
        for actual, staged
        in zip(actual_values, staged_values)
        if actual == ZERO
    ]

    actual_exposure = sum(
        (
            _d(row.get("actual_initial_notional_usd"))
            for row in closed
        ),
        ZERO,
    )
    staged_exposure = sum(
        (
            _d(
                row.get(
                    "counterfactual_initial_notional_usd"
                )
            )
            for row in closed
        ),
        ZERO,
    )

    reasons = Counter(
        str(row.get("evaluation_reason"))
        for row in items
        if row.get("evaluation_status")
        != "RULE_TESTED"
    )

    winner_profit_change = sum(
        (staged - actual for actual, staged in winners),
        ZERO,
    )
    loser_loss_reduction = sum(
        (staged - actual for actual, staged in losers),
        ZERO,
    )
    flat_change = sum(
        (staged - actual for actual, staged in flats),
        ZERO,
    )

    if not closed:
        status = "RULE_CANNOT_BE_RELIABLY_EVALUATED"
        status_reason = "NO_CLOSED_EVALUABLE_EPISODES"
    elif not winners or not losers:
        status = "RULE_CANNOT_BE_RELIABLY_EVALUATED"
        status_reason = "MISSING_WINNER_OR_LOSER_COHORT"
    else:
        status = "RULE_TESTED"
        status_reason = None

    return {
        "evaluation_status": status,
        "evaluation_reason": status_reason,
        "episodes_total": len(items),
        "episodes_evaluable": len(evaluable),
        "episodes_not_evaluable": (
            len(items) - len(evaluable)
        ),
        "not_evaluable_reasons": dict(
            sorted(reasons.items())
        ),
        "episodes_closed_evaluated": len(closed),
        "episodes_open_incomplete": (
            len(evaluable) - len(closed)
        ),
        "actual_winning_episodes": len(winners),
        "actual_losing_episodes": len(losers),
        "actual_flat_episodes": len(flats),
        "counterfactual_winning_episodes": sum(
            1 for value in staged_values if value > ZERO
        ),
        "counterfactual_losing_episodes": sum(
            1 for value in staged_values if value < ZERO
        ),
        "actual_total_net_pnl_usd": _metric(
            actual_total
        ),
        "counterfactual_total_net_pnl_usd": _metric(
            staged_total
        ),
        "total_pnl_change_usd": _metric(
            staged_total - actual_total
        ),
        "winner_profit_change_usd": _metric(
            winner_profit_change
        ),
        "loser_loss_reduction_usd": _metric(
            loser_loss_reduction
        ),
        "flat_episode_change_usd": _metric(
            flat_change
        ),
        "actual_profit_factor": _profit_factor(
            actual_values
        ),
        "counterfactual_profit_factor": _profit_factor(
            staged_values
        ),
        "actual_initial_exposure_usd": _metric(
            actual_exposure
        ),
        "counterfactual_initial_exposure_usd": _metric(
            staged_exposure
        ),
        "initial_exposure_ratio": (
            _metric(staged_exposure / actual_exposure)
            if actual_exposure > ZERO
            else None
        ),
        "actual_worst_episode_pnl_usd": (
            _metric(min(actual_values))
            if actual_values
            else None
        ),
        "counterfactual_worst_episode_pnl_usd": (
            _metric(min(staged_values))
            if staged_values
            else None
        ),
        "episodes_improved_usd": sum(
            1
            for actual, staged
            in zip(actual_values, staged_values)
            if staged > actual
        ),
        "episodes_worsened_usd": sum(
            1
            for actual, staged
            in zip(actual_values, staged_values)
            if staged < actual
        ),
        "episodes_unchanged_usd": sum(
            1
            for actual, staged
            in zip(actual_values, staged_values)
            if staged == actual
        ),
    }


def run_staged_entry_population_counterfactuals(
    *,
    episodes: Iterable[dict[str, Any]],
    signals: Iterable[dict[str, Any]],
    tranche_pcts: Iterable[Decimal],
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> dict[str, Any]:
    population = list(episodes)
    signals_by_id = {
        str(row["decision_id"]): row
        for row in signals
    }

    variants: dict[str, Any] = {}
    for tranche_pct in tranche_pcts:
        rows = [
            replay_staged_initial_entry_episode(
                episode=episode,
                signals_by_id=signals_by_id,
                tranche_pct=tranche_pct,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
            )
            for episode in population
        ]
        key = (
            f"{format(tranche_pct * Decimal('100'), 'f')}pct"
        )
        variants[key] = {
            "summary": summarize_staged_entry_variant(rows),
            "episodes": rows,
        }

    return {
        "scope": "all_reconstructed_paper_position_episodes",
        "primary_comparable_cohort": (
            "episodes_with_exactly_one_actual_buy"
        ),
        "counterfactual": (
            "staged_initial_entry_only_actual_exit_frozen"
        ),
        "interpretation_scope": (
            "capital_preservation_and_exposure_tradeoff_"
            "not_entry_signal_edge"
        ),
        "evidence_unit": "position_episode",
        "variants": variants,
    }


__all__ = [
    "reconstruct_position_episodes",
    "replay_staged_initial_entry_episode",
    "run_staged_entry_population_counterfactuals",
    "summarize_staged_entry_variant",
]
