"""Bounded append-only prospective candle capture from existing immutable provenance.

Source: finalized_candle_versions written by the existing Kraken market-data
worker, NOT a second API fetch. Source selection is post-frozen, post-close,
bounded to recent minutes. NO history replays, updates, auto-tests or trades.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row

CAPTURE_VERSION = "prospective-finalized-market-candle-capture-v1"
SOURCE = "kraken_market_finalized_prospective_v1"
INTERVALS = (1, 5)
RECENT_MINUTES = 15
MAX_ROWS_PER_SYMBOL = 128
SETTLE_MINUTES = 2
MAX_SYMBOLS_PER_CYCLE = 2


def _utc(value: Any) -> datetime | None:
    if not isinstance(value, datetime) or value.tzinfo is None:
        return None
    return value.astimezone(timezone.utc)


def plan_prospective_capture(*, protocols: list[dict[str, Any]],
                             now: datetime) -> dict[str, datetime]:
    """Derive boundaries ONLY from a verified frozen preflight+contract."""
    stamp = _utc(now)
    if stamp is None:
        return {}
    result: dict[str, datetime] = {}
    for item in protocols:
        contract = item.get("source_pinned_contract") or {}
        if (
            item.get("reason") != "waiting_for_new_independent_history"
            and item.get("reason") != "fresh_timestamps_not_continuity_or_candidate_proof"
        ):
            continue
        if (
            item.get("status") != "blocked"
            or contract.get("status") != "prospective_contract_frozen_not_admitted"
            or contract.get("can_queue") is not False
            or contract.get("full_period_data_quality_proven") is not False
            or item.get("source_window_reuse_forbidden") is not True
            or not item.get("candidate_precommit_fingerprint")
            or not contract.get("contract_fingerprint")
        ):
            continue
        symbol = item.get("symbol")
        start = item.get("independent_start")
        try:
            future_start = datetime.fromisoformat(str(start))
        except (ValueError, TypeError):
            continue
        future_start = _utc(future_start)
        if (
            symbol not in {"BTC/USD", "ETH/USD"} or future_start is None
            or future_start > stamp
            or symbol in result
        ):
            continue
        result[symbol] = future_start
    if not 0 < len(result) <= MAX_SYMBOLS_PER_CYCLE:
        return {}
    return result


def _finite(value: Any) -> Decimal | None:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return result if result.is_finite() else None


def eligible_finalized_rows(*, rows: list[dict[str, Any]],
                            symbol: str, independent_start: datetime,
                            now: datetime) -> list[dict[str, Any]]:
    """Fail-closed sanitization of versioned finalized candle candidates."""
    now_utc = _utc(now)
    start_utc = _utc(independent_start)
    if (
        now_utc is None or start_utc is None
        or symbol not in {"BTC/USD", "ETH/USD"}
        or len(rows) > MAX_ROWS_PER_SYMBOL
    ):
        raise ValueError("unbounded_or_unverified_prospective_source")
    result = []
    seen = set()
    for row in rows:
        interval = row.get("interval_minutes")
        opened = _utc(row.get("open_time"))
        observed = _utc(row.get("source_observed_at"))
        recorded = _utc(row.get("recorded_at"))
        if (
            row.get("source_table") != "market_candles"
            or row.get("exchange") != "kraken"
            or row.get("symbol") != symbol
            or type(interval) is not int or interval not in INTERVALS
            or opened is None or observed is None or recorded is None
            or opened < start_utc
            or opened < now_utc - timedelta(minutes=RECENT_MINUTES)
            or opened >= now_utc
            or recorded > now_utc or observed > recorded
            or observed < opened + timedelta(minutes=interval)
            or now_utc < opened + timedelta(minutes=interval + SETTLE_MINUTES)
            or recorded < start_utc
            or opened.timestamp() % (interval * 60) != 0
        ):
            raise ValueError("invalid_prospective_candle_provenance")
        values = [_finite(row.get(name)) for name in (
            "open", "high", "low", "close", "volume_base",
        )]
        if any(value is None for value in values):
            raise ValueError("invalid_prospective_candle_numeric")
        op, high, low, close, volume = values
        if (
            min(op, high, low, close) <= 0 or volume < 0
            or low > min(op, close) or high < max(op, close)
        ):
            raise ValueError("invalid_prospective_candle_ohlcv")
        trades = row.get("trade_count")
        if type(trades) is not int or trades < 0:
            raise ValueError("invalid_prospective_candle_trades")
        key = (interval, opened)
        if key in seen:
            raise ValueError("duplicated_prospective_candle_identity")
        seen.add(key)
        result.append({
            "exchange": "kraken",
            "symbol": symbol,
            "interval_minutes": interval,
            "open_time": opened,
            "open": op, "high": high, "low": low,
            "close": close, "volume_base": volume,
            "trade_count": trades,
        })
    return result


class PostgresProspectiveCandleCaptureRepository:
    def __init__(self, *, database_url: str):
        if not database_url:
            raise ValueError("database_url_required")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        async with await AsyncConnection.connect(
            self.database_url, row_factory=dict_row,
        ) as conn:
            yield conn

    async def capture_recent(self, *, symbol: str, independent_start: datetime,
                             now: datetime) -> dict[str, int]:
        """One transaction, two bounded interval scans, no mutable rewrites.

        On conflict with historical data, abort all writes for the symbol.
        The immutable source is selected with latest observed version for
        each candle; any existing differing OHLCV blocks the transaction.
        """
        start = _utc(independent_start)
        stamp = _utc(now)
        if (
            start is None or stamp is None
            or symbol not in {"BTC/USD", "ETH/USD"}
            or start > stamp
        ):
            raise ValueError("invalid_capture_scope")
        left = max(start, stamp - timedelta(minutes=RECENT_MINUTES))
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                # Serialize all capture workers. No long-lived advisory lock.
                await cur.execute(
                    "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (CAPTURE_VERSION,),
                )
                await cur.execute(
                    """
                    select distinct on (interval_minutes, open_time)
                           source_table, exchange, symbol,
                           interval_minutes, open_time, open, high,
                           low, close, volume_base, trade_count,
                           source_observed_at, recorded_at
                    from public.finalized_candle_versions
                    where source_table = 'market_candles'
                      and exchange = 'kraken' and symbol = %s
                      and interval_minutes = any(%s)
                      and open_time >= %s and open_time < %s
                      and source_observed_at >= %s
                      and recorded_at >= %s
                      and open_time + make_interval(
                          mins => interval_minutes + %s
                      ) <= %s
                    order by interval_minutes, open_time,
                             source_observed_at desc, id desc
                    limit %s
                    """,
                    (symbol, list(INTERVALS), left, stamp, start, start,
                     SETTLE_MINUTES, stamp, MAX_ROWS_PER_SYMBOL + 1),
                )
                raw = [dict(r) for r in await cur.fetchall()]
                rows = eligible_finalized_rows(
                    rows=raw, symbol=symbol,
                    independent_start=start, now=stamp,
                )
                if not rows:
                    return {"seen": 0, "inserted": 0, "existing": 0}
                # Prevent future corrections from silently changing the
                # frozen research dataset. Existing rows are NEVER updated.
                for row in rows:
                    await cur.execute(
                        """
                        select open, high, low, close, volume_base, trade_count
                        from public.historical_candles
                        where exchange = %s and symbol = %s
                          and interval_minutes = %s and open_time = %s
                        """,
                        ("kraken", symbol, row["interval_minutes"],
                         row["open_time"]),
                    )
                    existing = await cur.fetchone()
                    if existing is not None and any(
                        existing[k] != row[k] for k in (
                            "open", "high", "low", "close",
                            "volume_base", "trade_count",
                        )
                    ):
                        raise ValueError("prospective_candle_version_conflict")
                inserted = 0
                for row in rows:
                    await cur.execute(
                        """
                        insert into public.historical_candles (
                            exchange, symbol, interval_minutes, open_time,
                            open, high, low, close, volume_base,
                            trade_count, source
                        ) values (
                            %(exchange)s, %(symbol)s, %(interval_minutes)s,
                            %(open_time)s, %(open)s, %(high)s, %(low)s,
                            %(close)s, %(volume_base)s, %(trade_count)s,
                            %(source)s
                        )
                        on conflict (exchange, symbol, interval_minutes,
                                     open_time) do nothing
                        returning open_time
                        """,
                        {**row, "source": SOURCE},
                    )
                    if await cur.fetchone() is not None:
                        inserted += 1
                return {
                    "seen": len(rows),
                    "inserted": inserted,
                    "existing": len(rows) - inserted,
                }


async def capture_independent_candles_once(
    *, enabled: bool, protocols: list[dict[str, Any]],
    repository: Any, now: datetime,
) -> dict[str, int]:
    report = {"symbols": 0, "seen": 0, "inserted": 0,
              "existing": 0, "errors": 0, "jobs_started": 0}
    if not enabled:
        return report
    targets = plan_prospective_capture(protocols=protocols, now=now)
    for symbol, start in targets.items():
        try:
            result = await repository.capture_recent(
                symbol=symbol, independent_start=start, now=now,
            )
            report["symbols"] += 1
            for key in ("seen", "inserted", "existing"):
                report[key] += int(result[key])
        except Exception as exc:
            report["errors"] += 1
            print(
                f"[learning] prospective_candle_capture_error "
                f"symbol={symbol} type={type(exc).__name__}: {exc}",
                flush=True,
            )
    return report
