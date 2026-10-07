from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable


EXPERIENCE_RECALL_VERSION = "runtime-experience-recall-v1"
EXPERIENCE_RECALL_RANKING_POLICY = (
    "exact_strategy_then_genome_then_regime_then_loss_then_recency_v1"
)
DEFAULT_RECALL_LIMIT = 5
DEFAULT_CANDIDATE_LIMIT = 100


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _timestamp(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _primary_regime(value: Any) -> str:
    if not isinstance(value, dict):
        return "unknown"
    return str(
        value.get("primary_regime")
        or value.get("regime")
        or value.get("trend_regime")
        or "unknown"
    ).strip().lower() or "unknown"


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.00000001")))


def _mean(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, Decimal("0")) / Decimal(len(values))


def unavailable_runtime_experience_recall(
    *,
    lineage: str,
    symbol: str,
    as_of: datetime,
    reason: str,
) -> dict[str, Any]:
    return {
        "version": EXPERIENCE_RECALL_VERSION,
        "ranking_policy": EXPERIENCE_RECALL_RANKING_POLICY,
        "status": "unavailable",
        "reason": reason,
        "lineage": lineage,
        "symbol": symbol,
        "as_of": as_of.astimezone(timezone.utc).isoformat(),
        "candidate_count": 0,
        "recalled_count": 0,
        "recalled_outcomes": [],
        "summary": {
            "wins": 0,
            "losses": 0,
            "flats": 0,
            "mean_net_return_pct": None,
            "mean_economic_pnl_usd": None,
        },
        "authority": {
            "decision_effect": "none_observational_v1",
            "risk_guard_mutation_allowed": False,
            "paper_mutation_allowed": False,
            "live_authority": False,
        },
    }


def build_runtime_experience_recall(
    outcomes: Iterable[dict[str, Any]],
    *,
    lineage: str,
    symbol: str,
    as_of: datetime,
    current_strategy_version_id: str | None,
    current_genome_fingerprint: str | None,
    current_regime: dict[str, Any] | None,
    limit: int = DEFAULT_RECALL_LIMIT,
) -> dict[str, Any]:
    if limit <= 0:
        raise ValueError("Experience recall limit must be positive")

    cutoff = as_of
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=timezone.utc)
    cutoff = cutoff.astimezone(timezone.utc)

    normalized_strategy_id = str(
        current_strategy_version_id or ""
    ).strip()
    normalized_genome = str(
        current_genome_fingerprint or ""
    ).strip()
    regime = _primary_regime(current_regime)

    candidates: list[dict[str, Any]] = []
    for raw in outcomes:
        row = dict(raw)
        closed_at = _timestamp(row.get("closed_at"))
        if closed_at is None or closed_at >= cutoff:
            continue

        outcome_id = str(row.get("id") or "").strip()
        if not outcome_id:
            continue

        entry_strategy_id = str(
            row.get("entry_strategy_version_id") or ""
        ).strip()
        entry_genome = str(
            row.get("entry_genome_fingerprint") or ""
        ).strip()
        row_regime = _primary_regime(
            row.get("entry_market_regime")
        )
        outcome = str(
            row.get("outcome") or "flat"
        ).strip().lower()
        if outcome not in {"win", "loss", "flat"}:
            outcome = "flat"

        strategy_match = bool(
            normalized_strategy_id
            and entry_strategy_id == normalized_strategy_id
        )
        genome_match = bool(
            normalized_genome
            and entry_genome == normalized_genome
        )
        regime_match = (
            regime != "unknown"
            and row_regime == regime
        )

        candidates.append(
            {
                "outcome_id": outcome_id,
                "agent_id": (
                    str(row["agent_id"])
                    if row.get("agent_id") is not None
                    else None
                ),
                "closed_at": closed_at.isoformat(),
                "outcome": outcome,
                "net_return_pct": _metric(
                    _decimal(row.get("net_return_pct"))
                ),
                "economic_pnl_usd": _metric(
                    _decimal(
                        row.get(
                            "economic_pnl_after_entry_ai_cost_usd"
                        )
                    )
                ),
                "mfe_pct": _metric(
                    _decimal(row.get("mfe_pct"))
                ),
                "mae_pct": _metric(
                    _decimal(row.get("mae_pct"))
                ),
                "entry_strategy_version_id": (
                    entry_strategy_id or None
                ),
                "entry_genome_fingerprint": (
                    entry_genome or None
                ),
                "entry_primary_regime": row_regime,
                "matches": {
                    "strategy_version": strategy_match,
                    "genome_fingerprint": genome_match,
                    "primary_regime": regime_match,
                },
                "_sort_key": (
                    int(strategy_match),
                    int(genome_match),
                    int(regime_match),
                    int(outcome == "loss"),
                    closed_at.timestamp(),
                ),
            }
        )

    candidates.sort(
        key=lambda row: row["_sort_key"],
        reverse=True,
    )
    recalled = candidates[:limit]
    for row in recalled:
        row.pop("_sort_key", None)

    wins = sum(
        1 for row in recalled
        if row["outcome"] == "win"
    )
    losses = sum(
        1 for row in recalled
        if row["outcome"] == "loss"
    )
    flats = len(recalled) - wins - losses
    net_returns = [
        value
        for row in recalled
        if (
            value := _decimal(row.get("net_return_pct"))
        ) is not None
    ]
    economic_pnl = [
        value
        for row in recalled
        if (
            value := _decimal(row.get("economic_pnl_usd"))
        ) is not None
    ]

    return {
        "version": EXPERIENCE_RECALL_VERSION,
        "ranking_policy": EXPERIENCE_RECALL_RANKING_POLICY,
        "status": "ready" if recalled else "no_history",
        "reason": None if recalled else "no_eligible_closed_outcomes",
        "lineage": lineage,
        "symbol": symbol,
        "as_of": cutoff.isoformat(),
        "current_context": {
            "strategy_version_id": (
                normalized_strategy_id or None
            ),
            "genome_fingerprint": (
                normalized_genome or None
            ),
            "primary_regime": regime,
        },
        "candidate_count": len(candidates),
        "recalled_count": len(recalled),
        "recalled_outcomes": recalled,
        "summary": {
            "wins": wins,
            "losses": losses,
            "flats": flats,
            "mean_net_return_pct": _metric(
                _mean(net_returns)
            ),
            "mean_economic_pnl_usd": _metric(
                _mean(economic_pnl)
            ),
        },
        "authority": {
            "decision_effect": "none_observational_v1",
            "risk_guard_mutation_allowed": False,
            "paper_mutation_allowed": False,
            "live_authority": False,
        },
    }


__all__ = [
    "DEFAULT_CANDIDATE_LIMIT",
    "DEFAULT_RECALL_LIMIT",
    "EXPERIENCE_RECALL_RANKING_POLICY",
    "EXPERIENCE_RECALL_VERSION",
    "build_runtime_experience_recall",
    "unavailable_runtime_experience_recall",
]
