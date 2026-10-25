from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from math import ceil
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.config import get_settings
from app.services.worker_health import (
    configured_worker_units,
    read_systemd_worker,
)

# The futures worker records one OKX market snapshot per symbol every 15 s
# cycle (app.workers.futures_paper); twelve missed cycles is stale.
FUTURES_SNAPSHOT_MAX_AGE_SECONDS = 180


def _as_utc(value: Any) -> datetime | None:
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


def _freshness_record(
    *,
    kind: str,
    observed_at: Any,
    max_age_seconds: int,
    now: datetime,
    symbol: str | None = None,
    interval_minutes: int | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    observed = _as_utc(observed_at)
    base = {
        "kind": kind,
        "symbol": symbol,
        "interval_minutes": interval_minutes,
        "source": source,
        "max_age_seconds": int(max_age_seconds),
    }
    if observed is None:
        return {
            **base,
            "status": "missing",
            "observed_at": None,
            "age_seconds": None,
        }

    age_seconds = max(
        0.0,
        (now - observed).total_seconds(),
    )
    return {
        **base,
        "status": (
            "healthy"
            if age_seconds <= max_age_seconds
            else "stale"
        ),
        "observed_at": observed.isoformat(),
        "age_seconds": round(age_seconds, 3),
    }


async def _runtime_freshness(
    settings: Any,
    *,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    if str(settings.database_backend).lower() != "postgres":
        return [
            {
                "kind": "runtime_data",
                "status": "skipped",
                "reason": "database_backend_not_postgres",
            }
        ]
    if not str(settings.database_url or "").strip():
        return [
            {
                "kind": "runtime_data",
                "status": "unavailable",
                "reason": "database_url_missing",
            }
        ]

    check_now = now or datetime.now(timezone.utc)
    futures_worker = bool(
        getattr(settings, "paper_futures_worker_enabled", False)
    )
    futures_symbols = (
        list(settings.okx_futures_symbol_list) if futures_worker else []
    )
    exchange = str(settings.market_data_provider).lower()
    symbols = list(settings.market_data_symbol_list)
    intervals = list(settings.analysis_timeframe_list)

    market_max_age = max(
        180,
        int(settings.market_data_poll_seconds) * 3,
    )
    quant_max_age = max(
        180,
        int(settings.quant_poll_seconds) * 3,
    )
    realtime_max_age = max(
        int(settings.entry_market_reference_max_age_seconds),
        int(settings.realtime_price_stale_seconds),
        int(ceil(settings.realtime_price_persist_seconds * 10)),
    )

    try:
        conn = await AsyncConnection.connect(
            settings.database_url,
            row_factory=dict_row,
        )
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select distinct on (symbol)
                      symbol,
                      observed_at
                    from public.market_snapshots
                    where exchange = %s
                      and symbol = any(%s)
                    order by symbol, observed_at desc
                    """,
                    (exchange, symbols),
                )
                market_rows = {
                    str(row["symbol"]): dict(row)
                    for row in await cur.fetchall()
                }

                await cur.execute(
                    """
                    select distinct on (
                      symbol,
                      interval_minutes
                    )
                      symbol,
                      interval_minutes,
                      calculated_at
                    from public.quant_snapshots
                    where exchange = %s
                      and symbol = any(%s)
                      and interval_minutes = any(%s)
                    order by
                      symbol,
                      interval_minutes,
                      calculated_at desc
                    """,
                    (exchange, symbols, intervals),
                )
                quant_rows = {
                    (
                        str(row["symbol"]),
                        int(row["interval_minutes"]),
                    ): dict(row)
                    for row in await cur.fetchall()
                }

                realtime_rows: dict[str, dict[str, Any]] = {}
                if settings.realtime_execution_enabled:
                    await cur.execute(
                        """
                        select distinct on (symbol)
                          symbol,
                          observed_at,
                          source
                        from public.realtime_market_observations
                        where exchange = %s
                          and symbol = any(%s)
                        order by symbol, observed_at desc
                        """,
                        (exchange, symbols),
                    )
                    realtime_rows = {
                        str(row["symbol"]): dict(row)
                        for row in await cur.fetchall()
                    }

                market_intel_row = None
                if settings.market_intel_snapshot_enabled:
                    await cur.execute(
                        """
                        select available_at
                        from public.market_intelligence_snapshots
                        order by available_at desc, id desc
                        limit 1
                        """
                    )
                    row = await cur.fetchone()
                    market_intel_row = (
                        dict(row) if row is not None else None
                    )

                futures_rows: dict[str, dict[str, Any]] = {}
                if futures_worker:
                    await cur.execute(
                        """
                        select distinct on (internal_symbol)
                          internal_symbol,
                          observed_at
                        from public.futures_market_snapshots
                        where venue = 'okx'
                          and internal_symbol = any(%s)
                        order by internal_symbol, observed_at desc
                        """,
                        (futures_symbols,),
                    )
                    futures_rows = {
                        str(row["internal_symbol"]): dict(row)
                        for row in await cur.fetchall()
                    }
        finally:
            await conn.close()
    except Exception as exc:
        return [
            {
                "kind": "runtime_data",
                "status": "unavailable",
                "reason": (
                    f"{type(exc).__name__}: {exc}"
                )[:300],
            }
        ]

    records: list[dict[str, Any]] = []
    for symbol in symbols:
        market = market_rows.get(symbol)
        records.append(
            _freshness_record(
                kind="market_snapshot",
                symbol=symbol,
                observed_at=(
                    market.get("observed_at")
                    if market
                    else None
                ),
                max_age_seconds=market_max_age,
                now=check_now,
            )
        )

        if settings.realtime_execution_enabled:
            realtime = realtime_rows.get(symbol)
            records.append(
                _freshness_record(
                    kind="realtime_market",
                    symbol=symbol,
                    observed_at=(
                        realtime.get("observed_at")
                        if realtime
                        else None
                    ),
                    source=(
                        str(realtime.get("source") or "")
                        if realtime
                        else None
                    ),
                    max_age_seconds=realtime_max_age,
                    now=check_now,
                )
            )

        for interval in intervals:
            quant = quant_rows.get((symbol, interval))
            records.append(
                _freshness_record(
                    kind="quant_snapshot",
                    symbol=symbol,
                    interval_minutes=interval,
                    observed_at=(
                        quant.get("calculated_at")
                        if quant
                        else None
                    ),
                    max_age_seconds=quant_max_age,
                    now=check_now,
                )
            )

    if settings.market_intel_snapshot_enabled:
        records.append(
            _freshness_record(
                kind="market_intelligence",
                observed_at=(
                    market_intel_row.get("available_at")
                    if market_intel_row
                    else None
                ),
                max_age_seconds=int(
                    settings.market_intel_snapshot_max_age_seconds
                ),
                now=check_now,
            )
        )

    for symbol in futures_symbols:
        futures = futures_rows.get(symbol)
        records.append(
            _freshness_record(
                kind="futures_market_snapshot",
                symbol=symbol,
                observed_at=(
                    futures.get("observed_at")
                    if futures
                    else None
                ),
                source="okx",
                max_age_seconds=FUTURES_SNAPSHOT_MAX_AGE_SECONDS,
                now=check_now,
            )
        )

    return records


async def _systemctl(*args: str) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        "systemctl",
        *args,
        "--no-pager",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    return (
        process.returncode,
        stdout.decode("utf-8", errors="replace").strip(),
        stderr.decode("utf-8", errors="replace").strip(),
    )


async def _recover(unit: str) -> bool:
    await _systemctl("reset-failed", unit)
    code, _, stderr = await _systemctl("restart", unit)
    if code != 0:
        print(
            "[worker-watchdog] restart_failed "
            f"unit={unit} error={stderr[:300]}",
            flush=True,
        )
        return False

    await asyncio.sleep(1)
    status = await read_systemd_worker(unit)
    recovered = status.get("status") == "healthy"
    print(
        "[worker-watchdog] recovery_result "
        f"unit={unit} status={status.get('status')} "
        f"active_state={status.get('active_state')} "
        f"sub_state={status.get('sub_state')} "
        f"pid={status.get('main_pid')} "
        f"restarts={status.get('restart_count')}",
        flush=True,
    )
    return recovered


async def run_once() -> int:
    settings = get_settings()
    failures = 0

    for unit in configured_worker_units(settings):
        health = await read_systemd_worker(unit)
        status = str(health.get("status") or "unknown")

        if status == "healthy":
            print(
                "[worker-watchdog] healthy "
                f"unit={unit} pid={health.get('main_pid')} "
                f"restarts={health.get('restart_count')}",
                flush=True,
            )
            continue

        if status == "recovering":
            print(
                "[worker-watchdog] systemd_recovering "
                f"unit={unit}",
                flush=True,
            )
            continue

        if status in {"failed", "degraded"}:
            print(
                "[worker-watchdog] recovery_attempt "
                f"unit={unit} status={status} "
                f"active_state={health.get('active_state')} "
                f"sub_state={health.get('sub_state')}",
                flush=True,
            )
            if not await _recover(unit):
                failures += 1
            continue

        print(
            "[worker-watchdog] unavailable "
            f"unit={unit} status={status} "
            f"error={health.get('error')}",
            flush=True,
        )
        failures += 1

    freshness = await _runtime_freshness(settings)
    for record in freshness:
        status = str(record.get("status") or "unknown")
        fields = " ".join(
            f"{key}={value}"
            for key, value in (
                ("kind", record.get("kind")),
                ("symbol", record.get("symbol")),
                (
                    "interval_minutes",
                    record.get("interval_minutes"),
                ),
                ("source", record.get("source")),
                ("age_seconds", record.get("age_seconds")),
                (
                    "max_age_seconds",
                    record.get("max_age_seconds"),
                ),
                ("reason", record.get("reason")),
            )
            if value is not None
        )
        if status in {"healthy", "skipped"}:
            print(
                "[worker-watchdog] freshness_ok "
                f"status={status} {fields}",
                flush=True,
            )
            continue

        print(
            "[worker-watchdog] freshness_failure "
            f"status={status} {fields} "
            "recovery_not_attempted=true",
            flush=True,
        )
        failures += 1

    return failures


def main() -> None:
    failures = asyncio.run(run_once())
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
