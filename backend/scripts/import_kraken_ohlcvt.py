import argparse
import asyncio
from pathlib import Path

from app.config import get_settings
from app.services.historical_data import (
    SupabaseHistoricalDataRepository,
    iter_kraken_ohlcvt_file,
)


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Import one extracted Kraken OHLCVT CSV into "
            "TradingCenter historical storage."
        )
    )
    parser.add_argument("--file", required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--interval", type=int, required=True)
    parser.add_argument("--batch-size", type=int, default=1000)
    args = parser.parse_args()

    path = Path(args.file)
    if not path.is_file():
        raise SystemExit(f"CSV file not found: {path}")
    if args.batch_size < 1 or args.batch_size > 5000:
        raise SystemExit("--batch-size must be between 1 and 5000")

    settings = get_settings()
    if args.interval not in settings.analysis_timeframe_list:
        raise SystemExit(
            f"Interval {args.interval} is not configured for analysis"
        )

    repository = SupabaseHistoricalDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )

    batch = []
    imported = 0
    for candle in iter_kraken_ohlcvt_file(
        path,
        exchange=settings.market_data_provider,
        symbol=args.symbol,
        interval_minutes=args.interval,
    ):
        batch.append(candle)
        if len(batch) >= args.batch_size:
            await repository.upsert_candles(batch)
            imported += len(batch)
            print(f"imported={imported}")
            batch.clear()

    if batch:
        await repository.upsert_candles(batch)
        imported += len(batch)

    print(
        f"complete symbol={args.symbol.upper()} "
        f"interval={args.interval} rows={imported}"
    )


if __name__ == "__main__":
    asyncio.run(main())
