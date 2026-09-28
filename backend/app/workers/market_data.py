import asyncio
import time

from app.config import get_settings
from app.services.market_data.kraken import (
    KrakenMarketDataClient,
    MarketDataError,
)
from app.services.market_data.repository import (
    MarketDataRepositoryError,
    SupabaseMarketDataRepository,
)


async def ingest_symbol(
    *,
    symbol: str,
    client: KrakenMarketDataClient,
    repository: SupabaseMarketDataRepository,
    candle_intervals: list[int],
    candle_write_limit: int,
    order_book_levels: int,
) -> None:
    ticker, order_book = await asyncio.gather(
        client.fetch_ticker(symbol),
        client.fetch_order_book(
            symbol,
            levels=order_book_levels,
        ),
    )
    candle_sets = await asyncio.gather(
        *[
            client.fetch_candles(
                symbol,
                interval_minutes=interval,
                limit=candle_write_limit,
            )
            for interval in candle_intervals
        ]
    )
    candles = [
        candle
        for candle_set in candle_sets
        for candle in candle_set
    ]

    await repository.save_market_data(
        ticker=ticker,
        candles=candles,
        order_book=order_book,
    )

    print(
        "[market-data] stored "
        f"symbol={symbol} "
        f"price={ticker['last_price']} "
        f"timeframes={','.join(map(str, candle_intervals))} "
        f"candles={len(candles)} "
        f"imbalance={order_book['imbalance']}",
        flush=True,
    )


async def run_once() -> None:
    settings = get_settings()

    if settings.market_data_provider.lower() != "kraken":
        raise RuntimeError(
            f"Unsupported market data provider: {settings.market_data_provider}"
        )

    client = KrakenMarketDataClient(settings.kraken_api_url)
    repository = SupabaseMarketDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )

    results = await asyncio.gather(
        *[
            ingest_symbol(
                symbol=symbol,
                client=client,
                repository=repository,
                candle_intervals=settings.analysis_timeframe_list,
                candle_write_limit=settings.market_data_candle_write_limit,
                order_book_levels=settings.market_data_order_book_levels,
            )
            for symbol in settings.market_data_symbol_list
        ],
        return_exceptions=True,
    )

    failures = [
        (symbol, result)
        for symbol, result in zip(settings.market_data_symbol_list, results)
        if isinstance(result, Exception)
    ]

    for symbol, error in failures:
        print(
            f"[market-data] failed symbol={symbol} "
            f"error={type(error).__name__}: {error}",
            flush=True,
        )

    if len(failures) == len(results):
        raise RuntimeError("Market data ingestion failed for every symbol")


async def run_forever() -> None:
    settings = get_settings()

    print(
        "[market-data] started "
        f"provider={settings.market_data_provider} "
        f"symbols={','.join(settings.market_data_symbol_list)} "
        f"timeframes={','.join(map(str, settings.analysis_timeframe_list))} "
        f"poll_seconds={settings.market_data_poll_seconds}",
        flush=True,
    )

    while True:
        started = time.monotonic()

        try:
            await run_once()
        except (MarketDataError, MarketDataRepositoryError, RuntimeError) as exc:
            print(
                f"[market-data] cycle failed "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )
        except Exception as exc:
            print(
                f"[market-data] unexpected error "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )

        elapsed = time.monotonic() - started
        delay = max(1.0, settings.market_data_poll_seconds - elapsed)
        await asyncio.sleep(delay)


if __name__ == "__main__":
    asyncio.run(run_forever())
