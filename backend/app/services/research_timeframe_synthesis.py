from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any


TIMEFRAME_SYNTHESIS_VERSION = "research-timeframe-synthesis-v1"

# Explicit research-only synthesis policy. Targets are intentionally
# allow-listed rather than inferred from arbitrary integer multiples.
SYNTHETIC_TIMEFRAME_SOURCES: dict[int, int] = {
    30: 15,
    180: 60,
}

ZERO = Decimal("0")


def utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def candle_open_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        return utc_datetime(value)
    parsed = datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    )
    return utc_datetime(parsed)


def floor_to_interval(
    value: datetime,
    *,
    interval_minutes: int,
) -> datetime:
    if interval_minutes <= 0:
        raise ValueError("interval_minutes must be positive")
    current = utc_datetime(value)
    seconds = interval_minutes * 60
    epoch = int(current.timestamp())
    return datetime.fromtimestamp(
        epoch - (epoch % seconds),
        tz=timezone.utc,
    )


def ceil_to_interval(
    value: datetime,
    *,
    interval_minutes: int,
) -> datetime:
    current = utc_datetime(value)
    floor = floor_to_interval(
        current,
        interval_minutes=interval_minutes,
    )
    if current == floor:
        return floor
    return floor + timedelta(minutes=interval_minutes)


def source_interval_for(
    target_interval_minutes: int,
) -> int:
    target = int(target_interval_minutes)
    if target <= 0:
        raise ValueError(
            "target_interval_minutes must be positive"
        )
    return SYNTHETIC_TIMEFRAME_SOURCES.get(target, target)


def is_synthetic_timeframe(
    target_interval_minutes: int,
) -> bool:
    target = int(target_interval_minutes)
    return source_interval_for(target) != target


def synthesis_plan(
    target_interval_minutes: int,
) -> dict[str, Any]:
    target = int(target_interval_minutes)
    source = source_interval_for(target)
    synthetic = source != target
    return {
        "version": TIMEFRAME_SYNTHESIS_VERSION,
        "target_interval_minutes": target,
        "source_interval_minutes": source,
        "synthetic": synthetic,
        "required_source_candles": (
            target // source
            if synthetic
            else 1
        ),
        "bucket_alignment": "utc_epoch",
        "closed_candles_only": True,
        "incomplete_bucket_policy": "drop",
        "persistence": "in_memory_only",
        "execution_authority": False,
        "paper_authority": False,
        "live_authority": False,
    }


def aggregate_synthetic_candles(
    rows: list[dict[str, Any]],
    *,
    source_interval_minutes: int,
    target_interval_minutes: int,
) -> list[dict[str, Any]]:
    source = int(source_interval_minutes)
    target = int(target_interval_minutes)
    if (
        source <= 0
        or target <= source
        or target % source != 0
    ):
        raise ValueError(
            "Synthetic timeframe must be an integer multiple "
            "of its positive source timeframe"
        )
    expected_source = SYNTHETIC_TIMEFRAME_SOURCES.get(target)
    if expected_source != source:
        raise ValueError(
            "Synthetic timeframe pair is not allow-listed"
        )

    required = target // source
    groups: dict[
        datetime,
        list[tuple[datetime, dict[str, Any]]],
    ] = {}
    for row in rows:
        opened = candle_open_time(row.get("open_time"))
        bucket = floor_to_interval(
            opened,
            interval_minutes=target,
        )
        groups.setdefault(bucket, []).append(
            (opened, row)
        )

    output: list[dict[str, Any]] = []
    source_step = timedelta(minutes=source)
    for bucket in sorted(groups):
        group = sorted(
            groups[bucket],
            key=lambda item: item[0],
        )
        expected = [
            bucket + source_step * index
            for index in range(required)
        ]
        actual = [opened for opened, _ in group]
        if len(group) != required or actual != expected:
            continue

        candles = [row for _, row in group]
        open_value = Decimal(str(candles[0]["open"]))
        high_value = max(
            Decimal(str(row["high"]))
            for row in candles
        )
        low_value = min(
            Decimal(str(row["low"]))
            for row in candles
        )
        close_value = Decimal(str(candles[-1]["close"]))

        volume_values = [
            Decimal(str(row["volume_base"]))
            for row in candles
            if row.get("volume_base") is not None
        ]
        volume_base = (
            str(sum(volume_values, ZERO))
            if volume_values
            else None
        )
        trade_count = sum(
            int(row.get("trade_count") or 0)
            for row in candles
        )
        vwap = (
            high_value + low_value + close_value
        ) / Decimal("3")

        output.append(
            {
                "open_time": bucket,
                "open": str(open_value),
                "high": str(high_value),
                "low": str(low_value),
                "close": str(close_value),
                "volume_base": volume_base,
                "trade_count": trade_count,
                "source": (
                    f"synthetic_{target}m_from_{source}m"
                ),
                "vwap": str(vwap),
                "_vwap_estimated": True,
                "_timeframe_synthesis_version": (
                    TIMEFRAME_SYNTHESIS_VERSION
                ),
            }
        )
    return output


async def load_research_timeframe_candles(
    *,
    repository: Any,
    exchange: str,
    symbol: str,
    target_interval_minutes: int,
    start: datetime,
    end: datetime,
) -> dict[str, Any]:
    target = int(target_interval_minutes)
    source = source_interval_for(target)
    synthetic = source != target
    source_start = (
        floor_to_interval(
            start,
            interval_minutes=target,
        )
        if synthetic
        else utc_datetime(start)
    )
    rows = await repository.get_historical_candles_between(
        exchange=exchange,
        symbol=symbol,
        interval_minutes=source,
        start=source_start,
        end=utc_datetime(end),
    )
    if synthetic:
        rows = aggregate_synthetic_candles(
            rows,
            source_interval_minutes=source,
            target_interval_minutes=target,
        )
        normalized_start = utc_datetime(start)
        normalized_end = utc_datetime(end)
        rows = [
            row
            for row in rows
            if normalized_start
            <= candle_open_time(row["open_time"])
            < normalized_end
        ]

    return {
        "target_interval_minutes": target,
        "source_interval_minutes": source,
        "synthetic": synthetic,
        "source_start": source_start,
        "synthesis_version": (
            TIMEFRAME_SYNTHESIS_VERSION
            if synthetic
            else None
        ),
        "rows": rows,
    }
