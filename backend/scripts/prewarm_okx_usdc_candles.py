"""Opt-in warm-up of OKX USDC candles under separate market-data identity.

No position/strategy updates, no Kraken mutation, no order endpoints.
The default is a dry run. Use --apply only during approved migration.
"""
from __future__ import annotations

import argparse
import asyncio

from app.config import get_settings
from app.services.market_data.okx import OKXMarketDataClient
from app.services.repository_factory import create_market_data_repository


SYMBOLS = ("BTC/USDC", "ETH/USDC")
TIMEFRAMES = (1, 5, 15, 60, 240, 1440)


async def main(*, apply: bool) -> None:
    settings = get_settings()
    client = OKXMarketDataClient(settings.okx_api_url)
    repo = create_market_data_repository(settings) if apply else None

    print(
        f"OKX USDC candle warm-up: apply={apply}; "
        "Kraken data and PAPER execution unchanged"
    )
    for symbol in SYMBOLS:
        for interval in TIMEFRAMES:
            candles = await client.fetch_candles(
                symbol, interval_minutes=interval, limit=300
            )
            if not candles:
                raise RuntimeError(
                    f"OKX warm-up missing data for {symbol} {interval}m"
                )
            print(
                f"{symbol} {interval}m candles={len(candles)} "
                f"first={candles[0]['open_time']} "
                f"last={candles[-1]['open_time']}"
            )
            if repo is not None:
                await repo.upsert_candles(candles)
            # Avoid bursts and keep the process bounded.
            await asyncio.sleep(0.25)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--apply", action="store_true",
        help="Write OKX/USDC candles; default only checks prices",
    )
    args = parser.parse_args()
    asyncio.run(main(apply=args.apply))
