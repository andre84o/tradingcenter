"""Continuous OKX candle archive (S0b).

docs/self-improving-system-plan.md, "S0b. OKX-candlearkiv";
docs/multi-venue-inventory.md, "OKX-historik (P7)" and "Ägarens beslut
2026-10-27". OKX publishes only a few months of candles, so OKX history that
is not stored while it is available is lost. The archive keeps the P7 tables
(migration 111) growing: every run reads the closed candles and published
funding rates since the newest stored row and inserts them, idempotently.

It runs as ``backend/scripts/import_okx_history.py --archive`` (the one
writer of ``venue_historical_candles`` / ``venue_funding_history``), started
by ``tradingcenter-okx-candle-archive.timer``. Same contract as the manual
import: public endpoints only, closed candles only, nothing filled,
interpolated or converted, a gap stays a gap. A target with no stored rows
starts ``BOOTSTRAP_DAYS`` back. The owner's one-time
``--backfill-days N --long-range-approved`` reads the last N days for every
target (OKX simply returns less when it keeps less; stored candles are
skipped), so it does not matter whether the timer already ran. A catch-up longer than
``MAX_DAYS_WITHOUT_APPROVAL`` is refused without that decision, like the
manual import.

Research data only: nothing here prices a PAPER order, touches Kraken's
``historical_candles``, a research checkpoint, Risk Guard, a permission, a
Champion or LIVE.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Mapping, Sequence

from app.services.market_data.okx_futures import OKXFuturesError, index_id_for
from app.services.market_data.okx_history import HistoryTarget

ARCHIVE_VERSION = "okx-candle-archive-v1"
SPOT_SYMBOLS: tuple[str, ...] = ("BTC/USDC", "ETH/USDC")
INTERVALS: tuple[int, ...] = (1, 5, 15, 30, 60, 240, 1440)
FUTURES_KINDS: tuple[str, ...] = ("trade", "mark", "index")
BOOTSTRAP_DAYS = 2
MAX_DAYS_WITHOUT_APPROVAL = 31
FUNDING_RESUME_STEP = timedelta(seconds=1)

STATUS_FETCH = "fetch"
STATUS_UP_TO_DATE = "up_to_date"
STATUS_NEEDS_APPROVAL = "needs_long_range_approval"
STATUS_ERROR = "error"


@dataclass(frozen=True)
class ArchiveWindow:
    """What one target reads this run: ``start <= time < end``."""

    status: str
    start: datetime | None
    end: datetime
    reason: str = ""


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("archive times must be timezone-aware")
    return value.astimezone(timezone.utc)


def closed_end(now: datetime, interval_minutes: int) -> datetime:
    """The open time of the first candle that has not closed at ``now``.

    Every candle with ``open_time < closed_end`` closed at or before
    ``now``. OKX bars (``1H``, ``4H``, ``1Dutc`` ...) are aligned to the
    Unix epoch in UTC for the archived intervals."""
    if interval_minutes <= 0:
        raise ValueError("interval_minutes must be positive")
    now = _utc(now)
    step = interval_minutes * 60
    seconds = int(now.timestamp())
    return datetime.fromtimestamp(seconds - seconds % step, tz=timezone.utc)


def _window(
    *,
    resume_at: datetime | None,
    end: datetime,
    long_range_approved: bool,
    bootstrap_days: int,
    max_days: int,
) -> ArchiveWindow:
    start = end - timedelta(days=bootstrap_days) if resume_at is None else _utc(resume_at)
    if start >= end:
        return ArchiveWindow(STATUS_UP_TO_DATE, None, end)
    if end - start > timedelta(days=max_days) and not long_range_approved:
        return ArchiveWindow(
            STATUS_NEEDS_APPROVAL, start, end,
            f"catch-up over {max_days} days needs --long-range-approved",
        )
    return ArchiveWindow(STATUS_FETCH, start, end)


def candle_window(
    *,
    last_open_time: datetime | None,
    interval_minutes: int,
    now: datetime,
    long_range_approved: bool = False,
    bootstrap_days: int = BOOTSTRAP_DAYS,
    max_days: int = MAX_DAYS_WITHOUT_APPROVAL,
) -> ArchiveWindow:
    """Closed candles after the newest stored one, up to ``now``."""
    resume = (
        None if last_open_time is None
        else _utc(last_open_time) + timedelta(minutes=interval_minutes)
    )
    return _window(
        resume_at=resume,
        end=closed_end(now, interval_minutes),
        long_range_approved=long_range_approved,
        bootstrap_days=bootstrap_days,
        max_days=max_days,
    )


def funding_window(
    *,
    last_funding_time: datetime | None,
    now: datetime,
    long_range_approved: bool = False,
    bootstrap_days: int = BOOTSTRAP_DAYS,
    max_days: int = MAX_DAYS_WITHOUT_APPROVAL,
) -> ArchiveWindow:
    """Published funding rates after the newest stored one, up to ``now``."""
    resume = (
        None if last_funding_time is None
        else _utc(last_funding_time) + FUNDING_RESUME_STEP
    )
    return _window(
        resume_at=resume,
        end=_utc(now),
        long_range_approved=long_range_approved,
        bootstrap_days=bootstrap_days,
        max_days=max_days,
    )


def spot_targets(
    instruments: Mapping[str, str],
    *,
    symbols: Sequence[str] = SPOT_SYMBOLS,
    intervals: Sequence[int] = INTERVALS,
) -> list[HistoryTarget]:
    """SPOT trade candles; the price currency is the quote (USDC)."""
    targets = []
    for symbol in symbols:
        instrument_id = instruments[symbol]
        quote = symbol.split("/", 1)[1]
        for interval in intervals:
            targets.append(HistoryTarget(
                market_type="SPOT", internal_symbol=symbol,
                instrument_id=instrument_id, price_kind="trade",
                price_currency=quote, interval_minutes=interval,
            ))
    return targets


def futures_targets(
    symbol: str,
    spec: Any,
    *,
    intervals: Sequence[int] = INTERVALS,
    kinds: Sequence[str] = FUTURES_KINDS,
) -> list[HistoryTarget]:
    """FUTURES trade, mark and index candles of one resolved contract."""
    targets = []
    for kind in kinds:
        instrument_id = index_id_for(spec) if kind == "index" else spec.instrument_id
        for interval in intervals:
            targets.append(HistoryTarget(
                market_type="FUTURES", internal_symbol=symbol,
                instrument_id=instrument_id, price_kind=kind,
                price_currency=spec.price_currency, interval_minutes=interval,
            ))
    return targets


def _iso(value: Any) -> Any:
    return value.isoformat() if isinstance(value, datetime) else value


async def run_archive(
    *,
    spot_instruments: Mapping[str, str],
    futures_symbols: Sequence[str],
    resolve_futures: Callable[[str], Awaitable[Any]],
    client: Any,
    repository: Any,
    now: datetime,
    apply: bool,
    long_range_approved: bool = False,
    intervals: Sequence[int] = INTERVALS,
    spot_symbols: Sequence[str] = SPOT_SYMBOLS,
    bootstrap_days: int = BOOTSTRAP_DAYS,
    backfill_days: int | None = None,
) -> dict[str, Any]:
    """One archive pass over every target; returns the report.

    An OKX error on one target or one contract is recorded and the pass
    continues with the others; ``ok`` is false when any target errored or
    needs the owner's approval. A database error is not caught: it stops
    the run (the unit fails visibly). ``bootstrap_days`` is how far back a
    target with no stored rows starts. ``backfill_days`` (the owner's
    one-time backfill) reads that whole period for every target, stored or
    not, so it works in any order with the timer; stored candles are skipped
    by the primary key. Over ``MAX_DAYS_WITHOUT_APPROVAL`` either needs
    ``long_range_approved``."""
    if bootstrap_days <= 0 or (backfill_days is not None and backfill_days <= 0):
        raise ValueError("bootstrap_days and backfill_days must be positive")
    if backfill_days is not None:
        bootstrap_days = backfill_days
    now = _utc(now)
    report: dict[str, Any] = {
        "archive_version": ARCHIVE_VERSION,
        "now": now.isoformat(),
        "apply": bool(apply),
        "bootstrap_days": bootstrap_days,
        "backfill": backfill_days is not None,
        "targets": [],
        "funding": [],
    }

    targets: list[HistoryTarget] = spot_targets(
        spot_instruments, symbols=spot_symbols, intervals=intervals,
    )
    funding: list[tuple[str, str]] = []
    for symbol in futures_symbols:
        try:
            spec = await resolve_futures(symbol)
        except OKXFuturesError as exc:
            report["targets"].append({
                "symbol": symbol, "kind": "futures_contract",
                "status": STATUS_ERROR, "reason": exc.code,
            })
            continue
        targets.extend(futures_targets(symbol, spec, intervals=intervals))
        funding.append((spec.instrument_id, symbol))

    for target in targets:
        coverage = await repository.candle_coverage(
            internal_symbol=target.internal_symbol,
            price_kind=target.price_kind,
            interval_minutes=target.interval_minutes,
        )
        window = candle_window(
            last_open_time=None if backfill_days else coverage.get("last_open_time"),
            interval_minutes=target.interval_minutes,
            now=now,
            long_range_approved=long_range_approved,
            bootstrap_days=bootstrap_days,
        )
        entry: dict[str, Any] = {
            "symbol": target.internal_symbol,
            "instrument_id": target.instrument_id,
            "kind": target.price_kind,
            "interval_minutes": target.interval_minutes,
            "status": window.status,
            "start": _iso(window.start),
            "end": window.end.isoformat(),
            "read": 0,
            "inserted": 0,
            "skipped": 0,
        }
        if window.reason:
            entry["reason"] = window.reason
        if window.status == STATUS_FETCH:
            stats: dict[str, int] = {}
            try:
                async for page in client.candles(
                    target, start=window.start, end=window.end, stats=stats,
                ):
                    entry["read"] += len(page)
                    if apply:
                        entry["inserted"] += await repository.save_candles(page)
            except OKXFuturesError as exc:
                entry["status"] = STATUS_ERROR
                entry["reason"] = exc.code
            entry["skipped"] = stats.get("skipped", 0)
        report["targets"].append(entry)

    for instrument_id, symbol in funding:
        coverage = await repository.funding_coverage(internal_symbol=symbol)
        window = funding_window(
            last_funding_time=None if backfill_days else coverage.get("last_funding_time"),
            now=now,
            long_range_approved=long_range_approved,
            bootstrap_days=bootstrap_days,
        )
        entry = {
            "symbol": symbol,
            "instrument_id": instrument_id,
            "kind": "funding",
            "status": window.status,
            "start": _iso(window.start),
            "end": window.end.isoformat(),
            "read": 0,
            "inserted": 0,
        }
        if window.reason:
            entry["reason"] = window.reason
        if window.status == STATUS_FETCH:
            try:
                async for page in client.funding(
                    instrument_id=instrument_id, internal_symbol=symbol,
                    start=window.start, end=window.end,
                ):
                    entry["read"] += len(page)
                    if apply:
                        entry["inserted"] += await repository.save_funding(page)
            except OKXFuturesError as exc:
                entry["status"] = STATUS_ERROR
                entry["reason"] = exc.code
        report["funding"].append(entry)

    entries = report["targets"] + report["funding"]
    report["read"] = sum(item.get("read", 0) for item in entries)
    report["inserted"] = sum(item.get("inserted", 0) for item in entries)
    report["blocked"] = [
        f"{item['symbol']}:{item['kind']}:{item.get('interval_minutes', '')}"
        for item in entries
        if item["status"] in (STATUS_ERROR, STATUS_NEEDS_APPROVAL)
    ]
    report["ok"] = not report["blocked"]
    return report


__all__ = [
    "ARCHIVE_VERSION",
    "BOOTSTRAP_DAYS",
    "INTERVALS",
    "MAX_DAYS_WITHOUT_APPROVAL",
    "ArchiveWindow",
    "candle_window",
    "closed_end",
    "funding_window",
    "futures_targets",
    "run_archive",
    "spot_targets",
]
