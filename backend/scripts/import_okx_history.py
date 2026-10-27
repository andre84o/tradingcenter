"""Import OKX history for research (P7).

docs/multi-venue-inventory.md, "OKX-historik (P7)". Reads closed OKX candles
(SPOT trade prices; FUTURES trade, mark and index prices) or published
funding rates from the public OKX API into ``venue_historical_candles`` /
``venue_funding_history`` (migration 111). Never touches
``historical_candles`` (Kraken).

Dry-run by default: it reads and counts, writes nothing. ``--apply`` writes
(insert-only, idempotent). A range longer than 31 days needs
``--long-range-approved``, which the owner gives per run: no multi-year
import without that decision.

Archive mode (``--archive``, docs/self-improving-system-plan.md, S0b):
reads every archived OKX target (SPOT BTC/USDC and ETH/USDC trade candles;
FUTURES trade, mark and index candles and funding of each configured
X-Perps contract; intervals in ``app.services.okx_candle_archive``) from the
newest stored row up to now, so the history OKX only keeps for a few months
is not lost. Started by ``tradingcenter-okx-candle-archive.timer`` with
``--archive --apply``. A target with no rows starts two days back. The
owner's one-time ``--backfill-days N`` reads the last N days of every target
(what OKX still has; stored candles are skipped; over 31 days with
``--long-range-approved``); a catch-up over 31 days also needs
``--long-range-approved``. Exit code 3 when any target errored or
needs that approval (the others still ran).

Examples (from backend/):

    python scripts/import_okx_history.py --symbol BTC/USDC --kind trade \\
        --interval 60 --start 2026-09-01 --end 2026-10-01
    python scripts/import_okx_history.py --symbol BTC/USD:XPERP --kind mark \\
        --interval 60 --start 2026-09-01 --end 2026-10-01 --apply
    python scripts/import_okx_history.py --symbol BTC/USD:XPERP --kind funding \\
        --start 2026-09-01 --end 2026-10-01 --apply
    python scripts/import_okx_history.py --archive            # dry-run
    python scripts/import_okx_history.py --archive --apply
    python scripts/import_okx_history.py --archive --apply \\
        --backfill-days 400 --long-range-approved   # owner's one-time backfill
"""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config import get_settings
from app.services.market_data.okx import INSTRUMENTS as OKX_SPOT_INSTRUMENTS
from app.services.market_data.okx_futures import (
    OKXFuturesPublicClient,
    index_id_for,
)
from app.services.market_data.okx_history import HistoryTarget, OKXHistoryClient
from app.services.okx_candle_archive import BOOTSTRAP_DAYS, run_archive

MAX_DAYS_WITHOUT_APPROVAL = 31
KINDS = ("trade", "mark", "index", "funding")


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def check_range(
    start: datetime, end: datetime, *, long_range_approved: bool
) -> None:
    if start >= end:
        raise SystemExit("--start must be before --end")
    if end > datetime.now(timezone.utc) + timedelta(minutes=1):
        raise SystemExit("--end may not be in the future")
    if end - start > timedelta(days=MAX_DAYS_WITHOUT_APPROVAL) and not long_range_approved:
        raise SystemExit(
            f"a range over {MAX_DAYS_WITHOUT_APPROVAL} days needs "
            "--long-range-approved (the owner's decision for this run)"
        )


async def resolve_target(
    *, settings: Any, symbol: str, kind: str, interval: int | None
) -> tuple[HistoryTarget | None, dict[str, str]]:
    """The OKX instrument a symbol and kind read (target None for funding)."""
    symbol = symbol.strip().upper()
    if ":" not in symbol:
        if kind != "trade":
            raise SystemExit("SPOT has trade candles only")
        try:
            instrument_id = OKX_SPOT_INSTRUMENTS[symbol]
        except KeyError as exc:
            raise SystemExit(f"unsupported OKX SPOT symbol: {symbol}") from exc
        quote = symbol.split("/", 1)[1]
        return HistoryTarget(
            market_type="SPOT", internal_symbol=symbol,
            instrument_id=instrument_id, price_kind="trade",
            price_currency=quote, interval_minutes=int(interval),
        ), {"instrument_id": instrument_id}
    spec = await OKXFuturesPublicClient(
        base_url=settings.okx_api_url,
        user_agent=settings.okx_http_user_agent,
    ).resolve(
        symbol,
        pinned_instrument_id=settings.okx_futures_instrument_pin_map.get(symbol),
    )
    if kind == "funding":
        return None, {"instrument_id": spec.instrument_id}
    instrument_id = index_id_for(spec) if kind == "index" else spec.instrument_id
    return HistoryTarget(
        market_type="FUTURES", internal_symbol=symbol,
        instrument_id=instrument_id, price_kind=kind,
        price_currency=spec.price_currency, interval_minutes=int(interval),
    ), {"instrument_id": instrument_id, "contract_instrument_id": spec.instrument_id}


async def archive(
    args: argparse.Namespace,
    *,
    settings: Any,
    client: Any,
    repository: Any,
    resolve_futures: Any,
    now: datetime | None = None,
) -> dict[str, Any]:
    """``--archive``: every archived target from its newest stored row."""
    for name in ("symbol", "kind", "interval", "start", "end"):
        if getattr(args, name, None) is not None:
            raise SystemExit(f"--archive takes no --{name}")
    backfill = getattr(args, "backfill_days", None)
    if backfill is not None and backfill <= 0:
        raise SystemExit("--backfill-days must be positive")
    return await run_archive(
        spot_instruments=OKX_SPOT_INSTRUMENTS,
        futures_symbols=list(settings.okx_futures_symbol_list),
        resolve_futures=resolve_futures,
        client=client,
        repository=repository,
        now=now or datetime.now(timezone.utc),
        apply=bool(args.apply),
        long_range_approved=bool(args.long_range_approved),
        backfill_days=backfill,
    )


async def run(args: argparse.Namespace, *, settings: Any, client: Any, repository: Any) -> dict[str, Any]:
    for name in ("symbol", "kind", "start", "end"):
        if getattr(args, name, None) is None:
            raise SystemExit(f"--{name} is required (or use --archive)")
    if getattr(args, "backfill_days", None) is not None:
        raise SystemExit("--backfill-days is for --archive only")
    start, end = _utc(args.start), _utc(args.end)
    check_range(start, end, long_range_approved=args.long_range_approved)
    if args.kind != "funding" and args.interval is None:
        raise SystemExit("--interval is required for candles")
    target, ids = await resolve_target(
        settings=settings, symbol=args.symbol, kind=args.kind, interval=args.interval,
    )
    report: dict[str, Any] = {
        "symbol": args.symbol.upper(), "kind": args.kind, **ids,
        "start": start.isoformat(), "end": end.isoformat(),
        "apply": bool(args.apply), "read": 0, "inserted": 0,
    }
    if target is None:
        async for page in client.funding(
            instrument_id=ids["instrument_id"],
            internal_symbol=args.symbol.upper(),
            start=start, end=end,
        ):
            report["read"] += len(page)
            if args.apply:
                report["inserted"] += await repository.save_funding(page)
        return report
    stats: dict[str, int] = {}
    report["interval_minutes"] = target.interval_minutes
    async for page in client.candles(target, start=start, end=end, stats=stats):
        report["read"] += len(page)
        if args.apply:
            report["inserted"] += await repository.save_candles(page)
    report["skipped_unfinished_or_invalid"] = stats.get("skipped", 0)
    if args.apply:
        report["coverage"] = {
            key: (value.isoformat() if isinstance(value, datetime) else value)
            for key, value in (
                await repository.candle_coverage(
                    internal_symbol=target.internal_symbol,
                    price_kind=target.price_kind,
                    interval_minutes=target.interval_minutes,
                )
            ).items()
        }
    return report


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    result.add_argument(
        "--archive", action="store_true",
        help="archive every OKX target from its newest stored row (S0b)",
    )
    result.add_argument(
        "--backfill-days", type=int,
        help="--archive only: read the last N days of every target once "
             f"(default: resume; an empty target starts {BOOTSTRAP_DAYS} days back; "
             f"over {MAX_DAYS_WITHOUT_APPROVAL} needs --long-range-approved)",
    )
    result.add_argument("--symbol")
    result.add_argument("--kind", choices=KINDS)
    result.add_argument("--interval", type=int, help="candle minutes (not for funding)")
    result.add_argument("--start", help="UTC date or datetime")
    result.add_argument("--end", help="UTC date or datetime (exclusive)")
    result.add_argument("--apply", action="store_true", help="write (default: dry-run)")
    result.add_argument(
        "--long-range-approved", action="store_true",
        help=f"allow more than {MAX_DAYS_WITHOUT_APPROVAL} days (owner's decision)",
    )
    return result


async def main() -> None:
    args = parser().parse_args()
    settings = get_settings()
    if settings.database_backend != "postgres":
        raise SystemExit("OKX history import requires DATABASE_BACKEND=postgres")
    from app.services.postgres_repositories import PostgresVenueHistoryRepository

    client = OKXHistoryClient(
        base_url=settings.okx_api_url,
        user_agent=settings.okx_http_user_agent,
    )
    repository = PostgresVenueHistoryRepository(database_url=settings.database_url)
    if args.archive:
        futures = OKXFuturesPublicClient(
            base_url=settings.okx_api_url,
            user_agent=settings.okx_http_user_agent,
        )
        pins = settings.okx_futures_instrument_pin_map

        async def resolve_futures(symbol: str) -> Any:
            return await futures.resolve(symbol, pinned_instrument_id=pins.get(symbol))

        report = await archive(
            args, settings=settings, client=client,
            repository=repository, resolve_futures=resolve_futures,
        )
        print(json.dumps(report, sort_keys=True))
        if not report["ok"]:
            raise SystemExit(3)
        return
    report = await run(args, settings=settings, client=client, repository=repository)
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
