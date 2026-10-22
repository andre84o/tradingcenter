"""Futures PAPER maintenance worker: mark-to-market, funding, liquidation.

docs/okx-futures-long-short.md, "Phase C: execution model". Reads OKX EEA
public data (and the read-only account view for settlement currency and fee
group), persists every snapshot, and runs ``run_maintenance_once`` on an
interval. It places no new risk-increasing order and has no LIVE authority.
It must run while any FUTURES PAPER position is open, whatever the value of
``PAPER_FUTURES_EXECUTION_ENABLED``.
"""
from __future__ import annotations

import asyncio
import json

from app.config import get_settings
from app.services.futures_paper_service import (
    FuturesPaperService,
    OKXFuturesMarketData,
)
from app.services.market_data.paper_usdc_fx import USDCUSDOracle
from app.services.postgres_repositories import (
    PostgresColonyRepository,
    PostgresFuturesMarketRepository,
)


def build_service(settings) -> FuturesPaperService:
    if not settings.paper_futures_maintenance_enabled:
        raise RuntimeError(
            "Futures PAPER maintenance requires "
            "PAPER_FUTURES_MAINTENANCE_ENABLED=true"
        )
    if settings.database_backend != "postgres":
        raise RuntimeError("Futures PAPER maintenance requires PostgreSQL")
    market_repository = PostgresFuturesMarketRepository(
        database_url=settings.database_url,
    )
    market_data = OKXFuturesMarketData.from_settings(
        settings,
        market_repository=market_repository,
        usdc_oracle=USDCUSDOracle(api_url=settings.kraken_api_url),
    )
    return FuturesPaperService(
        settings=settings,
        repository=PostgresColonyRepository(database_url=settings.database_url),
        market_data=market_data,
    )


async def poll_market(service: FuturesPaperService, symbols: list[str]) -> list[str]:
    """Persist a snapshot per symbol so funding rates are on record even
    while no position is open. Returns the problems, if any."""
    problems = []
    now = service.clock()
    for symbol in symbols:
        try:
            await service.market_data.quote(symbol, now=now)
        except Exception as exc:  # noqa: BLE001 - reported and retried
            problems.append(f"{symbol}:{getattr(exc, 'code', type(exc).__name__)}")
    return problems


async def run_forever() -> None:
    settings = get_settings()
    service = build_service(settings)
    symbols = settings.okx_futures_symbol_list
    interval = float(settings.paper_futures_maintenance_interval_seconds)
    print(
        "[futures-paper] started "
        f"symbols={','.join(symbols)} interval_seconds={interval} "
        f"execution_enabled={settings.paper_futures_execution_enabled} "
        "live_authority=false",
        flush=True,
    )
    while True:
        try:
            problems = await poll_market(service, symbols)
            summary = await service.run_maintenance_once()
            if problems or summary["unmanaged"] or summary["liquidations"] or (
                summary["funding_applied"] or summary["funding_deferred"]
            ):
                print(
                    "[futures-paper] cycle "
                    + json.dumps(
                        {"market_problems": problems, **summary},
                        default=str,
                        sort_keys=True,
                    ),
                    flush=True,
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the loop must survive
            print(
                f"[futures-paper] cycle_error error={type(exc).__name__}: {exc}",
                flush=True,
            )
        await asyncio.sleep(interval)


if __name__ == "__main__":
    asyncio.run(run_forever())
