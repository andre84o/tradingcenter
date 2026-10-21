"""Pre-run data check for the Research Test-Robot (fail-soft).

Before a queued entry is validated, the robot checks that
``historical_candles`` covers the entry's test period for every symbol and
every timeframe the genome needs (a synthesized research timeframe is checked
on its source timeframe). An entry that fails is marked
``skipped_insufficient_data`` with the reason, and the robot moves on to the
next entry instead of starting a validation that cannot have data (for
example DOGE/USD in 2020). The check only reads; it never imports or changes
candles.

Coverage rule (``data-check-v1``), per symbol and timeframe: the first
candle in the period opens at most one day (or two candles, if longer) after
the period start, the last one at most that long before the period end, and
at least ``MIN_COVERAGE`` of the expected candles exist.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable

DATA_CHECK_VERSION = "data-check-v1"
MIN_COVERAGE = 0.9


def check_timeframes(timeframes: Iterable[int]) -> list[int]:
    """The stored timeframes behind the genome's timeframes."""
    from app.services.research_timeframe_synthesis import (
        SYNTHETIC_TIMEFRAME_SOURCES,
    )

    return sorted({SYNTHETIC_TIMEFRAME_SOURCES.get(int(t), int(t)) for t in timeframes})


def period_bounds(start: str, end: str) -> tuple[datetime, datetime]:
    """[start 00:00 UTC, day after end 00:00 UTC)."""
    first = datetime.combine(date.fromisoformat(start), time(), tzinfo=timezone.utc)
    last = datetime.combine(
        date.fromisoformat(end) + timedelta(days=1), time(), tzinfo=timezone.utc
    )
    return first, last


def assess(
    *,
    interval_minutes: int,
    start: datetime,
    end: datetime,
    first: datetime | None,
    last: datetime | None,
    count: int,
) -> dict[str, Any]:
    """One symbol and timeframe: ok, or the reason it is not."""
    step = timedelta(minutes=interval_minutes)
    tolerance = max(timedelta(days=1), 2 * step)
    expected = int((end - start) / step)
    row: dict[str, Any] = {
        "interval_minutes": interval_minutes,
        "first": first.isoformat() if first else None,
        "last": last.isoformat() if last else None,
        "count": count,
        "expected": expected,
    }
    if not count or first is None or last is None:
        return {**row, "ok": False, "reason": "no_candles"}
    if first > start + tolerance:
        return {**row, "ok": False, "reason": "starts_after_period_start"}
    if last + step < end - tolerance:
        return {**row, "ok": False, "reason": "ends_before_period_end"}
    if expected and count < MIN_COVERAGE * expected:
        return {**row, "ok": False, "reason": "too_many_missing_candles"}
    return {**row, "ok": True, "reason": None}


async def check_entry_data(
    *,
    database_url: str,
    exchange: str,
    symbols: list[str],
    timeframes: Iterable[int],
    start: str,
    end: str,
) -> dict[str, Any]:
    """Coverage of every symbol and stored timeframe for one entry."""
    from psycopg import AsyncConnection
    from psycopg.rows import dict_row

    first_at, end_at = period_bounds(start, end)
    stored = check_timeframes(timeframes)
    per_symbol: dict[str, dict[str, Any]] = {}
    conn = await AsyncConnection.connect(database_url, row_factory=dict_row)
    try:
        async with conn.cursor() as cur:
            for symbol in symbols:
                rows = {}
                for interval in stored:
                    await cur.execute(
                        """
                        select min(open_time) as first,
                               max(open_time) as last,
                               count(*)::bigint as n
                          from public.historical_candles
                         where exchange = %s
                           and symbol = %s
                           and interval_minutes = %s
                           and open_time >= %s
                           and open_time < %s
                        """,
                        (exchange, symbol, interval, first_at, end_at),
                    )
                    found = await cur.fetchone() or {}
                    rows[str(interval)] = assess(
                        interval_minutes=interval,
                        start=first_at,
                        end=end_at,
                        first=found.get("first"),
                        last=found.get("last"),
                        count=int(found.get("n") or 0),
                    )
                per_symbol[symbol] = rows
    finally:
        await conn.close()
    missing = [
        f"{symbol} {interval}m: {row['reason']}"
        for symbol, rows in per_symbol.items()
        for interval, row in rows.items()
        if not row["ok"]
    ]
    return {
        "version": DATA_CHECK_VERSION,
        "exchange": exchange,
        "period": {"start": start, "end": end},
        "ok": not missing,
        "missing": missing,
        "per_symbol": per_symbol,
    }
