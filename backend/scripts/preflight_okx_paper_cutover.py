"""Read-only preflight before replacing Kraken PAPER with OKX PAPER.

Can run against the *existing* Kraken config. NEVER changes .env,
database rows, PAPER/LIVE modes, services, positions or trading authority.
Do not switch exchange if this script reports failure.
"""
from __future__ import annotations

import asyncio

from app.config import get_settings
from app.services.market_data.okx import (
    OKXMarketDataClient,
    INSTRUMENTS,
)
from app.services.market_data.paper_usdc_fx import (
    PaperUSDQuoteConverter,
    USDCUSDOracle,
)
from app.services.postgres_repositories import PostgresColonyRepository


async def run_preflight() -> None:
    settings = get_settings()
    if settings.database_backend != "postgres":
        raise RuntimeError("Cutover preflight requires PostgreSQL")
    if settings.execution_mode.value != "paper" or settings.live_trading_enabled:
        raise RuntimeError("Cutover preflight requires LIVE disabled and PAPER")
    if settings.exchange_provider != "paper":
        raise RuntimeError("Cutover preflight requires simulated execution")

    converter = PaperUSDQuoteConverter(
        USDCUSDOracle(api_url=settings.kraken_api_url)
    )
    repo = PostgresColonyRepository(
        database_url=settings.database_url,
        paper_fx_converter=converter,
    )
    await repo.assert_okx_paper_cutover_ready()
    print("PASS: no incompatible open positions or unsettled PAPER orders")

    client = OKXMarketDataClient(settings.okx_api_url)
    for symbol in INSTRUMENTS:
        ticker = await client.fetch_ticker(symbol)
        value = await converter.normalize_market_reference(
            exchange="okx", symbol=symbol, reference=ticker,
        )
        await client.fetch_order_book(symbol, levels=5)
        print(
            f"PASS: {symbol}: bid_usd={value['bid_price']} "
            f"ask_usd={value['ask_price']} "
            f"fx_bid={value['fx_usdcusd_bid']} "
            f"source={value['fx_source']}"
        )
        # Bounded history check, NOT a historical replay.
        for interval in (1, 5, 15, 60, 240, 1440):
            candles = await client.fetch_candles(
                symbol, interval_minutes=interval, limit=60,
            )
            if len(candles) < 40:
                raise RuntimeError(
                    f"OKX candle warmup insufficient: {symbol} {interval}m"
                )
            print(f"PASS: {symbol} {interval}m {len(candles)} candles")
            await asyncio.sleep(0.2)
    print("OKX_PRECHECK_READY_FOR_CONTROLLED_PAPER_DEPLOY")


if __name__ == "__main__":
    asyncio.run(run_preflight())
