"""PAPER/Shadow quant snapshots on a rule-spec genome's research history.

Decision 2026-10-20: PAPER and PAPER Shadow evaluate a
``research_rule_spec_v1`` genome on the closed-candle window it was validated
with (``research_history_candles``, e.g. 240 so EMA200 warms up), not the
runtime ``QUANT_HISTORY_CANDLES`` (120). Snapshots use the same
``compute_quant_snapshot`` as the quant worker and replay, on the genome's
required timeframes only; every other genome and timeframe keeps the
runtime snapshot.

Fail-safe: when fewer than the required closed candles are available after
a bootstrap, the runtime snapshot stays for that timeframe. Entries that
need the longer warm-up then stay blocked, while exit rules still evaluate.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.services.quant import QuantComputationError, compute_quant_snapshot
from app.services.strategy_registry import (
    RESEARCH_RULE_SPEC_V1,
    required_timeframes_for_genome,
    research_history_candles_for_genome,
)

PAPER_RESEARCH_HISTORY_VERSION = "paper-research-history-v1"


def research_history_requirement(
    genome: dict[str, Any],
    *,
    runtime_history_candles: int,
) -> dict[str, Any] | None:
    """The longer history a rule-spec genome needs, or None.

    Raises ValueError for an invalid ``research_history_candles``.
    """
    if (
        str((genome or {}).get("strategy_type") or "")
        != RESEARCH_RULE_SPEC_V1.strategy_type
    ):
        return None
    history = research_history_candles_for_genome(
        genome, default=runtime_history_candles
    )
    if history <= runtime_history_candles:
        return None
    timeframes = tuple(sorted(required_timeframes_for_genome(genome)))
    if not timeframes:
        return None
    return {"history_candles": history, "timeframes": timeframes}


def _open_time(candle: dict[str, Any]) -> datetime:
    value = candle["open_time"]
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _closed(
    candles: list[dict[str, Any]],
    *,
    interval_minutes: int,
    as_of: datetime,
) -> list[dict[str, Any]]:
    step = timedelta(minutes=interval_minutes)
    return [
        candle for candle in candles if _open_time(candle) + step <= as_of
    ]


async def research_history_snapshots(
    *,
    requirement: dict[str, Any],
    symbol: str,
    exchange: str,
    runtime_snapshots: dict[str, Any],
    quant_repository: Any,
    min_candles: int,
    as_of: datetime,
    market_data: Any = None,
    market_repository: Any = None,
    cache: dict[tuple[Any, ...], Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Runtime snapshots with the genome's timeframes recomputed.

    Returns ``(snapshots, audit)``. ``cache`` (per cycle) shares the
    computation between agents with the same history and timeframe.
    """
    history = int(requirement["history_candles"])
    snapshots = dict(runtime_snapshots or {})
    audit: dict[str, Any] = {
        "version": PAPER_RESEARCH_HISTORY_VERSION,
        "history_candles": history,
        "as_of": as_of.isoformat(),
        "timeframes": {},
    }
    for interval in requirement["timeframes"]:
        key = (exchange, symbol, int(interval), history, as_of)
        if cache is not None and key in cache:
            snapshot, status = cache[key]
        else:
            snapshot, status = await _snapshot_for(
                symbol=symbol,
                exchange=exchange,
                interval=int(interval),
                history=history,
                runtime_snapshot=(
                    snapshots.get(str(interval))
                    or snapshots.get(interval)
                    or {}
                ),
                quant_repository=quant_repository,
                min_candles=min_candles,
                as_of=as_of,
                market_data=market_data,
                market_repository=market_repository,
            )
            if cache is not None:
                cache[key] = (snapshot, status)
        audit["timeframes"][str(interval)] = status
        if snapshot is not None:
            # Readers look up int keys first: drop one so ours wins.
            snapshots.pop(int(interval), None)
            snapshots[str(interval)] = snapshot
    return snapshots, audit


async def _snapshot_for(
    *,
    symbol: str,
    exchange: str,
    interval: int,
    history: int,
    runtime_snapshot: dict[str, Any],
    quant_repository: Any,
    min_candles: int,
    as_of: datetime,
    market_data: Any,
    market_repository: Any,
) -> tuple[dict[str, Any] | None, str]:
    async def load() -> list[dict[str, Any]]:
        # Two extra rows cover the forming candle and one written late.
        candles = await quant_repository.get_candles(
            exchange=exchange,
            symbol=symbol,
            interval_minutes=interval,
            limit=history + 2,
        )
        return _closed(candles, interval_minutes=interval, as_of=as_of)[
            -history:
        ]

    closed = await load()
    if (
        len(closed) < history
        and market_data is not None
        and market_repository is not None
    ):
        # Same bootstrap as the quant worker, to the genome's window.
        bootstrap = await market_data.fetch_candles(
            symbol, interval_minutes=interval, limit=history + 2
        )
        await market_repository.upsert_candles(bootstrap)
        closed = await load()
    if len(closed) < history:
        return None, f"insufficient_history:{len(closed)}/{history}"
    try:
        snapshot = compute_quant_snapshot(
            candles=closed,
            order_book_imbalance=float(
                runtime_snapshot.get("order_book_imbalance") or 0.0
            ),
            exchange=exchange,
            symbol=symbol,
            interval_minutes=interval,
            min_candles=min_candles,
            as_of=as_of,
        )
    except QuantComputationError as exc:
        return None, f"quant_error:{exc}"
    return snapshot, "computed"
