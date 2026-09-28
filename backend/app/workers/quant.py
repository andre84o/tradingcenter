import asyncio
import time

from app.config import get_settings
from app.services.market_data.kraken import KrakenMarketDataClient
from app.services.market_data.repository import SupabaseMarketDataRepository
from app.services.quant import QuantComputationError, compute_quant_snapshot
from app.services.quant_repository import (
    QuantRepositoryError,
    SupabaseQuantRepository,
)


async def analyze_symbol(
    *,
    symbol: str,
    exchange: str,
    interval_minutes: int,
    history_candles: int,
    min_candles: int,
    kraken: KrakenMarketDataClient,
    market_repository: SupabaseMarketDataRepository,
    quant_repository: SupabaseQuantRepository,
) -> None:
    candles = await quant_repository.get_candles(
        exchange=exchange,
        symbol=symbol,
        interval_minutes=interval_minutes,
        limit=history_candles,
    )

    if len(candles) < history_candles:
        bootstrap = await kraken.fetch_candles(
            symbol,
            interval_minutes=interval_minutes,
            limit=history_candles,
        )
        await market_repository.upsert_candles(bootstrap)

        candles = await quant_repository.get_candles(
            exchange=exchange,
            symbol=symbol,
            interval_minutes=interval_minutes,
            limit=history_candles,
        )

    order_book = await quant_repository.get_latest_order_book(
        exchange=exchange,
        symbol=symbol,
    )

    if order_book is None:
        raise QuantRepositoryError(
            f"No order-book snapshot available for {symbol}"
        )

    snapshot = compute_quant_snapshot(
        candles=candles,
        order_book_imbalance=float(order_book["imbalance"]),
        exchange=exchange,
        symbol=symbol,
        interval_minutes=interval_minutes,
        min_candles=min_candles,
    )

    await quant_repository.save_snapshot(snapshot)

    print(
        "[quant] stored "
        f"symbol={symbol} "
        f"rsi={snapshot['rsi_14']:.2f} "
        f"macd_hist={snapshot['macd_histogram']:.6f} "
        f"score={snapshot['score']:.4f} "
        f"bias={snapshot['bias']}",
        flush=True,
    )


async def run_once() -> None:
    settings = get_settings()
    exchange = settings.market_data_provider.lower()

    if exchange != "kraken":
        raise RuntimeError(
            f"Unsupported quant market-data provider: {exchange}"
        )

    kraken = KrakenMarketDataClient(settings.kraken_api_url)
    market_repository = SupabaseMarketDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    quant_repository = SupabaseQuantRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )

    jobs = [
        (symbol, interval)
        for symbol in settings.market_data_symbol_list
        for interval in settings.analysis_timeframe_list
    ]
    results = await asyncio.gather(
        *[
            analyze_symbol(
                symbol=symbol,
                exchange=exchange,
                interval_minutes=interval,
                history_candles=settings.quant_history_candles,
                min_candles=settings.quant_min_candles,
                kraken=kraken,
                market_repository=market_repository,
                quant_repository=quant_repository,
            )
            for symbol, interval in jobs
        ],
        return_exceptions=True,
    )

    failures = [
        (job, result)
        for job, result in zip(jobs, results)
        if isinstance(result, Exception)
    ]

    for (symbol, interval), error in failures:
        print(
            f"[quant] failed symbol={symbol} interval={interval}m "
            f"error={type(error).__name__}: {error}",
            flush=True,
        )

    if len(failures) == len(results):
        raise RuntimeError("Quant analysis failed for every symbol/timeframe")


async def run_forever() -> None:
    settings = get_settings()

    print(
        "[quant] started "
        f"symbols={','.join(settings.market_data_symbol_list)} "
        f"trading_timeframes="
        f"{','.join(map(str, settings.quant_timeframe_list))} "
        f"macro_structure_timeframes="
        f"{','.join(map(str, settings.macro_structure_timeframe_list))} "
        f"poll_seconds={settings.quant_poll_seconds}",
        flush=True,
    )

    while True:
        started = time.monotonic()

        try:
            await run_once()
        except (QuantComputationError, QuantRepositoryError, RuntimeError) as exc:
            print(
                f"[quant] cycle failed "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )
        except Exception as exc:
            print(
                f"[quant] unexpected error "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )

        elapsed = time.monotonic() - started
        delay = max(1.0, settings.quant_poll_seconds - elapsed)
        await asyncio.sleep(delay)


if __name__ == "__main__":
    asyncio.run(run_forever())
