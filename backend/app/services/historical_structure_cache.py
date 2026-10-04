from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from app.services.backtest import PreparedMultitimeframeBacktest
from app.services.market_structure import (
    MARKET_STRUCTURE_VERSION,
    rebase_market_structure_levels,
)

DEFAULT_HISTORICAL_STRUCTURE_INTERVALS = (
    15,
    60,
    240,
    1440,
)


@dataclass(frozen=True)
class HistoricalStructureCacheStats:
    mode: str
    eligible_intervals: tuple[int, ...]
    eligible_snapshots: int
    cache_hits: int
    cache_misses: int
    invalid_rows: int
    fallback_snapshots: int
    by_interval: dict[str, dict[str, int]]

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "eligible_intervals": list(self.eligible_intervals),
            "eligible_snapshots": self.eligible_snapshots,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "invalid_rows": self.invalid_rows,
            "fallback_snapshots": self.fallback_snapshots,
            "hit_rate_pct": (
                round(
                    self.cache_hits
                    / self.eligible_snapshots
                    * 100,
                    4,
                )
                if self.eligible_snapshots
                else 100.0
            ),
            "by_interval": self.by_interval,
        }


def _utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _valid_row(
    row: dict[str, Any],
    *,
    interval: int,
    expected_version: str,
    expected_history_candles: int,
) -> bool:
    try:
        return (
            int(row.get("interval_minutes")) == interval
            and str(row.get("market_structure_version"))
            == expected_version
            and int(row.get("history_candles"))
            == expected_history_candles
            and isinstance(row.get("levels"), list)
        )
    except (TypeError, ValueError):
        return False


def _index_rows(
    *,
    rows_by_interval: dict[int, list[dict[str, Any]]],
    eligible_intervals: tuple[int, ...],
    expected_version: str,
    expected_history_candles: int,
) -> tuple[
    dict[int, dict[datetime, dict[str, Any]]],
    int,
]:
    indexes: dict[int, dict[datetime, dict[str, Any]]] = {}
    invalid_rows = 0

    for interval in eligible_intervals:
        by_time: dict[datetime, dict[str, Any]] = {}
        for row in rows_by_interval.get(interval) or []:
            if not _valid_row(
                row,
                interval=interval,
                expected_version=expected_version,
                expected_history_candles=(
                    expected_history_candles
                ),
            ):
                invalid_rows += 1
                continue
            try:
                source_time = _utc(
                    row["source_candle_open_time"]
                )
            except Exception:
                invalid_rows += 1
                continue
            by_time[source_time] = row
        indexes[interval] = by_time

    return indexes, invalid_rows


def apply_historical_structure_cache(
    *,
    prepared: PreparedMultitimeframeBacktest,
    rows_by_interval: dict[int, list[dict[str, Any]]],
    mode: str = "prefer",
    eligible_intervals: tuple[int, ...] = (
        DEFAULT_HISTORICAL_STRUCTURE_INTERVALS
    ),
    expected_version: str = MARKET_STRUCTURE_VERSION,
    expected_history_candles: int | None = None,
) -> tuple[
    PreparedMultitimeframeBacktest,
    HistoricalStructureCacheStats,
]:
    """
    Overlay persisted absolute market-structure zones onto prepared snapshots.

    Matching is exact on each Quant snapshot's source candle open time. A cache
    row is never allowed to come from a candle that had not closed at the
    evaluation timestamp. Missing or invalid rows fall back to the structure
    already computed from candles unless mode='require'.
    """

    normalized_mode = mode.strip().lower()
    if normalized_mode not in {"off", "prefer", "require"}:
        raise ValueError(
            "Historical structure cache mode must be off, prefer or require"
        )

    history_candles = (
        prepared.history_candles
        if expected_history_candles is None
        else expected_history_candles
    )
    intervals = tuple(
        sorted(
            interval
            for interval in set(eligible_intervals)
            if interval in prepared.ordered_sets
        )
    )
    counters = {
        str(interval): {
            "eligible": 0,
            "hits": 0,
            "misses": 0,
            "fallbacks": 0,
        }
        for interval in intervals
    }

    if normalized_mode == "off" or not intervals:
        stats = HistoricalStructureCacheStats(
            mode=normalized_mode,
            eligible_intervals=intervals,
            eligible_snapshots=0,
            cache_hits=0,
            cache_misses=0,
            invalid_rows=0,
            fallback_snapshots=0,
            by_interval=counters,
        )
        return prepared, stats

    indexes, invalid_rows = _index_rows(
        rows_by_interval=rows_by_interval,
        eligible_intervals=intervals,
        expected_version=expected_version,
        expected_history_candles=history_candles,
    )

    evaluation_points: list[
        tuple[
            dict[str, Any],
            datetime,
            dict[int, dict[str, Any]],
        ]
    ] = []
    eligible_snapshots = 0
    cache_hits = 0
    cache_misses = 0
    fallback_snapshots = 0

    for current, now, prepared_snapshots in (
        prepared.evaluation_points
    ):
        decision_price = float(current.get("close") or 0)
        if decision_price <= 0:
            raise ValueError(
                "Prepared base candle must have a positive close"
            )

        snapshots = dict(prepared_snapshots)

        for interval in intervals:
            snapshot = prepared_snapshots.get(interval)
            if not isinstance(snapshot, dict):
                continue

            eligible_snapshots += 1
            counters[str(interval)]["eligible"] += 1

            try:
                source_time = _utc(
                    snapshot["source_candle_open_time"]
                )
            except Exception:
                cache_misses += 1
                fallback_snapshots += 1
                counters[str(interval)]["misses"] += 1
                counters[str(interval)]["fallbacks"] += 1
                if normalized_mode == "require":
                    raise ValueError(
                        "Prepared snapshot is missing a valid "
                        f"source candle time for {interval}m"
                    )
                continue

            # A structure row describes a source candle including its close.
            # It is eligible only once that candle is fully closed.
            if (
                source_time
                + timedelta(minutes=interval)
                > now
            ):
                raise ValueError(
                    "Historical structure lookup would use "
                    f"future {interval}m data"
                )

            row = indexes.get(interval, {}).get(
                source_time
            )
            if row is None:
                cache_misses += 1
                fallback_snapshots += 1
                counters[str(interval)]["misses"] += 1
                counters[str(interval)]["fallbacks"] += 1
                if normalized_mode == "require":
                    raise ValueError(
                        "Historical market-structure cache miss "
                        f"for {interval}m at "
                        f"{source_time.isoformat()}"
                    )
                continue

            rebased = rebase_market_structure_levels(
                levels=row["levels"],
                current_price=decision_price,
            )
            has_support = (
                rebased.get("nearest_support") is not None
            )
            has_resistance = (
                rebased.get("nearest_resistance") is not None
            )
            support_resistance = (
                "both"
                if has_support and has_resistance
                else (
                    "support_only"
                    if has_support
                    else (
                        "resistance_only"
                        if has_resistance
                        else "none"
                    )
                )
            )
            restored_snapshot = {
                **snapshot,
                **rebased,
                "market_structure_source": (
                    "historical_market_structure_cache"
                ),
                "market_structure_version": (
                    row["market_structure_version"]
                ),
                "market_structure_history_candles": int(
                    row["history_candles"]
                ),
                "market_structure_source_candle_open_time": (
                    source_time.isoformat()
                ),
                "market_structure_reference_close_price": (
                    row.get("reference_close_price")
                ),
                "market_structure_level_count": int(
                    row.get("level_count") or len(row["levels"])
                ),
                "market_structure_rebased_to_price": (
                    decision_price
                ),
            }
            if (
                "support_resistance" not in restored_snapshot
                and "candle_direction" in restored_snapshot
            ):
                restored_snapshot["support_resistance"] = (
                    support_resistance
                )
            snapshots[interval] = restored_snapshot
            cache_hits += 1
            counters[str(interval)]["hits"] += 1

        evaluation_points.append(
            (current, now, snapshots)
        )

    stats = HistoricalStructureCacheStats(
        mode=normalized_mode,
        eligible_intervals=intervals,
        eligible_snapshots=eligible_snapshots,
        cache_hits=cache_hits,
        cache_misses=cache_misses,
        invalid_rows=invalid_rows,
        fallback_snapshots=fallback_snapshots,
        by_interval=counters,
    )

    return (
        PreparedMultitimeframeBacktest(
            symbol=prepared.symbol,
            base_interval_minutes=(
                prepared.base_interval_minutes
            ),
            evaluation_interval_minutes=(
                prepared.evaluation_interval_minutes
            ),
            history_candles=prepared.history_candles,
            min_candles=prepared.min_candles,
            ordered_sets=prepared.ordered_sets,
            evaluation_points=evaluation_points,
            quant_snapshot_computations=(
                prepared.quant_snapshot_computations
            ),
            vwap_estimated=prepared.vwap_estimated,
            evaluation_start=prepared.evaluation_start,
            evaluation_end=prepared.evaluation_end,
        ),
        stats,
    )
