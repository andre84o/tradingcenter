"""Futures PAPER maintenance: market snapshots, funding and liquidation.

docs/okx-futures-long-short.md, "Futures PAPER execution (phase C)".

    python -m app.workers.futures_paper

Each cycle records an OKX public market snapshot per configured futures
symbol (the funding and equity valuation read these rows), settles funding
once per announced funding time and liquidates positions under maintenance
margin. It places no order of its own except a liquidation of an existing
PAPER position, and it never opens or increases a position.

It refuses to start without PAPER mode, PostgreSQL,
``OKX_FUTURES_MARKET_DATA_ENABLED`` and ``PAPER_FUTURES_WORKER_ENABLED``. It
runs the funding and liquidation steps whenever futures positions are open,
even with ``PAPER_FUTURES_EXECUTION_ENABLED=false``, so a position is never
left unmonitored. Its unit, ``tradingcenter-futures-paper.service`` (P10), is
installed by ``deploy/setup-futures-paper-worker.sh`` without being enabled or
started; the worker watchdog restarts it only while the worker flag is set.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from app.config import get_settings
from app.services.futures_paper_engine import FuturesPaperExecutionEngine
from app.services.futures_paper_market_data import (
    OKXFuturesMarketDataProvider,
    usdc_fx_resolver,
)
from app.services.futures_paper_repository import (
    PostgresFuturesPaperRepository,
)
from app.services.market_data.okx_futures import (
    OKXFuturesPublicClient,
    OKXReadOnlyAccountClient,
    read_only_credentials_from_settings,
)
from app.services.market_data.paper_usdc_fx import USDCUSDOracle
from app.services.postgres_repositories import (
    PostgresColonyRepository,
    PostgresFuturesMarketRepository,
)

CYCLE_SECONDS = 15.0


def _log(message: str) -> None:
    print(f"[futures-paper] {message}", flush=True)


async def run_cycle(
    *,
    settings: Any,
    engine: FuturesPaperExecutionEngine,
    market_data: Any,
    now: datetime,
) -> dict[str, Any]:
    report: dict[str, Any] = {
        "snapshots": [], "funding": None, "protective_exits": None,
        "liquidation": None,
    }
    for symbol in settings.okx_futures_symbol_list:
        try:
            await market_data.market_inputs(symbol, now=now)
            report["snapshots"].append(symbol)
        except Exception as exc:  # recorded, retried next cycle
            _log(f"snapshot_failed symbol={symbol} error={type(exc).__name__}: {exc}")
    # Funding also settles episodes closed before their due funding was
    # recorded, so it runs even when nothing is open. Each step is isolated:
    # a failing funding run never skips the liquidation check.
    try:
        funding = await engine.accrue_funding(now=now)
        if funding.get("applied") or funding.get("pending"):
            report["funding"] = funding
    except Exception as exc:
        _log(f"funding_failed error={type(exc).__name__}: {exc}")
        report["funding"] = {"error": type(exc).__name__}
    # P5: stop-loss / take-profit before the liquidation check (a stop-loss
    # lies above the liquidation price); each step isolated as above.
    try:
        if await engine.repository.list_open_futures_positions():
            report["protective_exits"] = await engine.run_protective_exits(
                now=now
            )
    except Exception as exc:
        _log(f"protective_exit_failed error={type(exc).__name__}: {exc}")
        report["protective_exits"] = {"error": type(exc).__name__}
    try:
        if await engine.repository.list_open_futures_positions():
            report["liquidation"] = await engine.run_liquidations(now=now)
    except Exception as exc:
        _log(f"liquidation_failed error={type(exc).__name__}: {exc}")
        report["liquidation"] = {"error": type(exc).__name__}
    return report


async def run_forever() -> None:
    settings = get_settings()
    if settings.database_backend != "postgres":
        raise RuntimeError("Futures PAPER worker requires PostgreSQL")
    if not settings.okx_futures_market_data_enabled:
        raise RuntimeError(
            "Futures PAPER worker requires OKX_FUTURES_MARKET_DATA_ENABLED=true"
        )
    if not settings.paper_futures_worker_enabled:
        raise RuntimeError(
            "Futures PAPER worker requires PAPER_FUTURES_WORKER_ENABLED=true"
        )
    client = OKXFuturesPublicClient(
        base_url=settings.okx_api_url,
        user_agent=settings.okx_http_user_agent,
    )
    oracle = USDCUSDOracle(api_url=settings.kraken_api_url)
    # Settlement currency and fee group come from the account view; without
    # it every futures add stays blocked (reduces and liquidation do not).
    account_client = None
    if settings.okx_futures_account_read_enabled:
        account_client = OKXReadOnlyAccountClient(
            credentials=read_only_credentials_from_settings(settings),
            base_url=settings.okx_api_url,
            user_agent=settings.okx_http_user_agent,
        )
    market_data = OKXFuturesMarketDataProvider(
        account_client=account_client,
        settings=settings,
        client=client,
        fx_oracle=oracle,
        snapshot_repository=PostgresFuturesMarketRepository(
            database_url=settings.database_url
        ),
    )
    colony_repository = PostgresColonyRepository(
        database_url=settings.database_url
    )
    colony_repository.futures_fx_resolver = usdc_fx_resolver(oracle)
    engine = FuturesPaperExecutionEngine(
        settings=settings,
        repository=PostgresFuturesPaperRepository(
            database_url=settings.database_url
        ),
        colony_repository=colony_repository,
        market_data=market_data,
        spot_exchange=settings.market_data_provider,
    )
    _log(
        "started "
        f"symbols={','.join(settings.okx_futures_symbol_list)} "
        f"execution_enabled={settings.paper_futures_execution_enabled} "
        "live_authority=false"
    )
    while True:
        try:
            report = await run_cycle(
                settings=settings,
                engine=engine,
                market_data=market_data,
                now=datetime.now(timezone.utc),
            )
            if report["funding"] or report["liquidation"]:
                _log(f"cycle {report}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _log(f"cycle_failed error={type(exc).__name__}: {exc}")
        await asyncio.sleep(CYCLE_SECONDS)


if __name__ == "__main__":
    asyncio.run(run_forever())
