"""Fail-closed preflight for autonomous loss-only historical research.

The Kraken OHLCVT archives omit intervals without trades. Such missing 1m
rows are not automatically data corruption: compare each recorded 5m candle
with the aggregated existing 1m trade count and volume instead.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.postgres_repositories import PostgresBacktestRepository


PREFLIGHT_VERSION = "loss-research-history-reconciliation-v1"
INTEGRITY_COUNTS = (
    "missing_one_minute_buckets",
    "missing_five_minute_buckets",
    "trade_count_mismatches",
    "volume_mismatches",
)


def evaluate_loss_history_audit(
    *,
    symbol: str,
    audit: dict[str, Any],
) -> dict[str, Any]:
    """Deterministic, fail-closed evaluator of persisted DB aggregates."""
    try:
        five = int(audit["five_minute_candles"])
        one = int(audit["one_minute_buckets"])
        violations = {name: int(audit[name]) for name in INTEGRITY_COUNTS}
        omitted = int(audit["absent_but_reconciled_minutes"])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        return {
            "version": PREFLIGHT_VERSION,
            "symbol": symbol,
            "status": "blocked",
            "blockers": ["historical_integrity_aggregation_missing"],
        }
    if five <= 0 or one <= 0 or omitted < 0 or any(n < 0 for n in violations.values()):
        blockers = ["historical_integrity_aggregation_invalid"]
    else:
        blockers = [
            f"{name}:{count}" for name, count in violations.items()
            if count > 0
        ]
    return {
        "version": PREFLIGHT_VERSION,
        "symbol": symbol,
        "status": "ready" if not blockers else "blocked",
        "five_minute_candles": five,
        "one_minute_buckets": one,
        "absent_but_reconciled_minutes": omitted,
        "violations": violations,
        "blockers": blockers,
    }


async def run_loss_history_preflight(
    *,
    plan: dict[str, Any],
    database_url: str,
    repository: Any | None = None,
) -> dict[str, Any]:
    """Preflight one frozen loss-only plan before running any replay."""
    if not plan.get("research_budget"):
        return {"version": PREFLIGHT_VERSION, "status": "not_applicable"}
    if not database_url and repository is None:
        return {
            "version": PREFLIGHT_VERSION,
            "status": "blocked",
            "blockers": ["historical_database_unavailable"],
            "symbols": [],
        }
    repo = repository or PostgresBacktestRepository(database_url=database_url)
    try:
        discovery = plan["periods"]["discovery"]
        holdout = plan["periods"]["holdout"]
        start = datetime.fromisoformat(str(discovery["evaluation_start"]))
        end = datetime.fromisoformat(str(holdout["evaluation_end"]))
        symbols = plan["symbols"]
        if not symbols or len(set(symbols)) != len(symbols):
            raise ValueError("invalid symbols")
    except (KeyError, TypeError, ValueError) as exc:
        return {
            "version": PREFLIGHT_VERSION,
            "status": "blocked",
            "blockers": ["historical_plan_window_invalid"],
            "symbols": [],
        }
    rows = []
    for symbol in symbols:
        try:
            audit = await repo.audit_historical_1m_5m_integrity(
                exchange="kraken",
                symbol=symbol,
                start=start,
                end=end,
            )
        except Exception as exc:
            rows.append({
                "version": PREFLIGHT_VERSION,
                "symbol": symbol,
                "status": "blocked",
                "blockers": [f"historical_audit_error:{type(exc).__name__}"],
            })
            continue
        rows.append(evaluate_loss_history_audit(symbol=symbol, audit=audit))
    blockers = [
        f"{row['symbol']}:{blocker}"
        for row in rows for blocker in row.get("blockers", [])
    ]
    return {
        "version": PREFLIGHT_VERSION,
        "status": "ready" if not blockers else "blocked",
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "symbols": rows,
        "blockers": blockers,
        "execution_authority": False,
        "live_authority": False,
    }


__all__ = [
    "PREFLIGHT_VERSION",
    "evaluate_loss_history_audit",
    "run_loss_history_preflight",
]
