"""Append-only equity snapshots (S1-lite).

docs/self-improving-system-plan.md, "S1. Oföränderlig mätning"; table and
hash chain: migration 116. Once per run (hourly, at a whole UTC hour) every
agent, whatever its status, gets one row with the equity and PAPER account
the system itself stored, and every benchmark symbol gets one row with the
latest market price. Retired and paused agents stay in the record, so a
colony curve cannot be read from survivors only.

Nothing is re-priced, filled or estimated here: an agent row copies
``agents`` and ``paper_accounts`` (with the time the agent row was last
updated, so a stale equity is visible), and a benchmark row is refused
when its price is older than ``MAX_BENCHMARK_PRICE_AGE`` or missing. The
database computes the hash chain. Measurement only: no PAPER, Risk Guard,
genome, Champion, permission or LIVE change.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable, Iterable, Mapping, Sequence
from uuid import UUID, uuid4

SNAPSHOT_VERSION = "equity-snapshot-v1"
BENCHMARK_SYMBOLS: tuple[str, ...] = ("BTC/USD", "ETH/USD")
MAX_BENCHMARK_PRICE_AGE = timedelta(minutes=15)
LEDGER_CURRENCY = "USD"


def captured_hour(now: datetime) -> datetime:
    """The whole UTC hour a run belongs to (a rerun lands on the same one)."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(timezone.utc)
    return now.replace(minute=0, second=0, microsecond=0)


def genome_fingerprint(genome: Any) -> str:
    """sha256 of the genome as stored (sorted keys, compact)."""
    if isinstance(genome, str):
        genome = json.loads(genome)
    canonical = json.dumps(
        genome or {}, sort_keys=True, separators=(",", ":"), default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _strategy_type(genome: Any) -> str:
    if isinstance(genome, str):
        genome = json.loads(genome)
    if isinstance(genome, Mapping):
        return str(genome.get("strategy_type") or "weighted_signal_v1")
    return "weighted_signal_v1"


def _dec(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def agent_row(
    agent: Mapping[str, Any], *, run_id: UUID, captured_at: datetime,
) -> dict[str, Any]:
    """One agent's snapshot row, copied from what the system stored."""
    agent_id = str(agent["id"])
    return {
        "snapshot_run_id": run_id,
        "snapshot_version": SNAPSHOT_VERSION,
        "captured_at": captured_at,
        "subject_kind": "agent",
        "subject_key": agent_id,
        "agent_id": agent_id,
        "agent_number": agent.get("agent_number"),
        "lineage": agent.get("lineage"),
        "agent_status": agent.get("status"),
        "execution_role": agent.get("execution_role"),
        "strategy_version_id": agent.get("strategy_version_id"),
        "strategy_type": _strategy_type(agent.get("genome")),
        "genome_fingerprint": genome_fingerprint(agent.get("genome")),
        "birth_capital_usd": _dec(agent.get("birth_capital_usd")),
        "gross_equity_usd": _dec(agent.get("gross_equity_usd")),
        "net_equity_usd": _dec(agent.get("net_equity_usd")),
        "peak_net_equity_usd": _dec(agent.get("peak_net_equity_usd")),
        "cash_balance_usd": _dec(agent.get("cash_balance_usd")),
        "reserved_margin_usd": _dec(agent.get("reserved_margin_usd")),
        "insolvency_deficit_usd": _dec(agent.get("insolvency_deficit_usd")),
        "realized_pnl_usd": _dec(agent.get("realized_pnl_usd")),
        "cumulative_exchange_fee_usd": _dec(agent.get("cumulative_exchange_fee_usd")),
        "cumulative_slippage_cost_usd": _dec(agent.get("cumulative_slippage_cost_usd")),
        "cumulative_funding_fee_usd": _dec(agent.get("cumulative_funding_fee_usd")),
        "cumulative_ai_cost_usd": _dec(agent.get("cumulative_ai_cost_usd")),
        "open_positions": agent.get("open_positions"),
        "equity_source_updated_at": agent.get("updated_at"),
        "currency": LEDGER_CURRENCY,
    }


def benchmark_row(
    *,
    venue: str,
    symbol: str,
    reference: Mapping[str, Any],
    run_id: UUID,
    captured_at: datetime,
) -> dict[str, Any]:
    """One benchmark price row from the latest market reference."""
    return {
        "snapshot_run_id": run_id,
        "snapshot_version": SNAPSHOT_VERSION,
        "captured_at": captured_at,
        "subject_kind": "benchmark",
        "subject_key": f"{venue}:{symbol}",
        "venue": venue,
        "symbol": symbol,
        "price_bid": _dec(reference.get("bid_price")),
        "price_ask": _dec(reference.get("ask_price")),
        "price_last": _dec(reference.get("last_price")),
        "price_observed_at": reference.get("observed_at"),
        "price_source": reference.get("source"),
        "currency": symbol.split("/", 1)[1],
    }


def benchmark_refusal(
    reference: Mapping[str, Any] | None, *, now: datetime,
) -> str | None:
    """Why a benchmark price may not be recorded (None = usable)."""
    if not reference:
        return "price_missing"
    last = reference.get("last_price")
    if last is None or Decimal(str(last)) <= 0:
        return "price_missing"
    observed = reference.get("observed_at")
    if not isinstance(observed, datetime) or observed.tzinfo is None:
        return "price_time_missing"
    if now - observed > MAX_BENCHMARK_PRICE_AGE:
        return "price_stale"
    return None


async def run_snapshot(
    *,
    agents: Sequence[Mapping[str, Any]],
    latest_reference: Callable[[str], Awaitable[Mapping[str, Any] | None]],
    repository: Any,
    venue: str,
    now: datetime,
    apply: bool,
    symbols: Iterable[str] = BENCHMARK_SYMBOLS,
) -> dict[str, Any]:
    """One snapshot run; returns the report. ``ok`` is false when a
    benchmark price was refused (the agent rows are still written)."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now = now.astimezone(timezone.utc)
    run_id = uuid4()
    captured_at = captured_hour(now)
    rows = [agent_row(agent, run_id=run_id, captured_at=captured_at) for agent in agents]
    refused: list[dict[str, str]] = []
    for symbol in symbols:
        try:
            reference = await latest_reference(symbol)
        except Exception as exc:  # a missing price is refused, never guessed
            reference = None
            reason = f"price_unavailable:{type(exc).__name__}"
        else:
            reason = benchmark_refusal(reference, now=now)
        if reason:
            refused.append({"symbol": symbol, "reason": reason})
            continue
        rows.append(benchmark_row(
            venue=venue, symbol=symbol, reference=reference,
            run_id=run_id, captured_at=captured_at,
        ))
    inserted = await repository.insert_snapshots(rows) if apply else 0
    return {
        "snapshot_version": SNAPSHOT_VERSION,
        "snapshot_run_id": str(run_id),
        "captured_at": captured_at.isoformat(),
        "apply": bool(apply),
        "agents": sum(1 for row in rows if row["subject_kind"] == "agent"),
        "benchmarks": sum(1 for row in rows if row["subject_kind"] == "benchmark"),
        "inserted": inserted,
        "refused_benchmarks": refused,
        "ok": not refused,
    }


__all__ = [
    "BENCHMARK_SYMBOLS",
    "MAX_BENCHMARK_PRICE_AGE",
    "SNAPSHOT_VERSION",
    "agent_row",
    "benchmark_refusal",
    "benchmark_row",
    "captured_hour",
    "genome_fingerprint",
    "run_snapshot",
]
