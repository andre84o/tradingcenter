"""Bounded prospective OHLCV integrity probe for frozen research candidates.

No historical backfill or validation run. This examines at most ONE complete,
post-precommit UTC day of 1m/5m Kraken historical_candles with range-indexed
queries; a clean day NEVER proves the whole multi-year prospective interval.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any


PROBE_VERSION = "prospective-candle-day-integrity-v1"
REQUIRED_INTERVALS = (1, 5)
MAX_CANDLES_PER_INTERVAL = {1: 1440, 5: 288}


def _number(value: Any) -> Decimal | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        result = Decimal(str(value))
    except (TypeError, ValueError, InvalidOperation):
        return None
    return result if result.is_finite() else None


def audit_complete_utc_day(
    *, day_start: datetime,
    rows_by_interval: dict[int, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Prove one day aligned and complete, with cross-timeframe OHLCV."""
    report = {
        "version": PROBE_VERSION,
        "day_start": day_start.isoformat() if isinstance(day_start, datetime) else None,
        "status": "blocked",
        "reason": "invalid_or_incomplete_market_data",
        "complete_days_certified": 0,
        "full_period_integrity_proven": False,
        "queue_authority": False,
        "execution_authority": False,
        "interval_counts": {},
    }
    if (
        not isinstance(day_start, datetime)
        or day_start.tzinfo is None
        or day_start.astimezone(timezone.utc) != day_start
        or day_start.hour != 0 or day_start.minute != 0
        or day_start.second != 0 or day_start.microsecond != 0
    ):
        return {**report, "reason": "non_utc_day_boundary"}

    normalized: dict[int, list[dict[str, Any]]] = {}
    for interval in REQUIRED_INTERVALS:
        rows = rows_by_interval.get(interval)
        expected = MAX_CANDLES_PER_INTERVAL[interval]
        if not isinstance(rows, list) or len(rows) != expected:
            return {**report, "reason": f"missing_or_excess_{interval}m_candles"}
        candles: list[dict[str, Any]] = []
        for index, row in enumerate(rows):
            stamp = row.get("open_time")
            if (
                not isinstance(stamp, datetime)
                or stamp.tzinfo is None
                or stamp.astimezone(timezone.utc)
                != day_start + timedelta(minutes=index * interval)
            ):
                return {**report, "reason": f"missing_duplicate_or_unaligned_{interval}m"}
            values = [_number(row.get(name)) for name in (
                "open", "high", "low", "close", "volume_base",
            )]
            if any(value is None for value in values):
                return {**report, "reason": f"invalid_numeric_{interval}m"}
            op, high, low, close, volume = values
            if (
                min(op, high, low, close) <= 0 or volume < 0
                or low > min(op, close) or high < max(op, close)
                or low > high
            ):
                return {**report, "reason": f"invalid_ohlcv_{interval}m"}
            candles.append({
                "open": op, "high": high, "low": low,
                "close": close, "volume_base": volume,
            })
        normalized[interval] = candles
        report["interval_counts"][str(interval)] = len(candles)

    for index, candle in enumerate(normalized[5]):
        members = normalized[1][index * 5:(index + 1) * 5]
        if (
            candle["open"] != members[0]["open"]
            or candle["close"] != members[-1]["close"]
            or candle["high"] != max(item["high"] for item in members)
            or candle["low"] != min(item["low"] for item in members)
            or candle["volume_base"] != sum(
                (item["volume_base"] for item in members),
                Decimal("0"),
            )
        ):
            return {**report, "reason": "one_minute_five_minute_aggregation_mismatch"}

    return {
        **report,
        "status": "day_sample_passed",
        "reason": "one_completed_day_verified_not_full_period",
        "complete_days_certified": 1,
    }
