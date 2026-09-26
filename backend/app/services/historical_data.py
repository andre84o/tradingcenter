import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterator

import httpx


class HistoricalDataError(ValueError):
    pass


class HistoricalDataRepositoryError(RuntimeError):
    pass


def parse_kraken_ohlcvt_row(
    row: list[str],
    *,
    exchange: str,
    symbol: str,
    interval_minutes: int,
) -> dict[str, Any]:
    if len(row) < 7:
        raise HistoricalDataError(
            "Kraken OHLCVT row must contain 7 columns"
        )
    if interval_minutes <= 0:
        raise HistoricalDataError(
            "interval_minutes must be positive"
        )

    try:
        timestamp = Decimal(row[0])
        open_price = Decimal(row[1])
        high = Decimal(row[2])
        low = Decimal(row[3])
        close = Decimal(row[4])
        volume = Decimal(row[5])
        trades = int(row[6])
    except (InvalidOperation, ValueError) as exc:
        raise HistoricalDataError(
            "Invalid Kraken OHLCVT numeric value"
        ) from exc

    if min(open_price, high, low, close) <= 0:
        raise HistoricalDataError(
            "Kraken OHLCVT prices must be positive"
        )
    if volume < 0 or trades < 0:
        raise HistoricalDataError(
            "Kraken OHLCVT volume/trades cannot be negative"
        )

    open_time = datetime.fromtimestamp(
        float(timestamp),
        tz=timezone.utc,
    )

    return {
        "exchange": exchange.lower(),
        "symbol": symbol.upper(),
        "interval_minutes": interval_minutes,
        "open_time": open_time.isoformat(),
        "open": str(open_price),
        "high": str(high),
        "low": str(low),
        "close": str(close),
        "volume_base": str(volume),
        "trade_count": trades,
        "source": "kraken_ohlcvt_csv",
    }


def iter_kraken_ohlcvt_file(
    path: str | Path,
    *,
    exchange: str,
    symbol: str,
    interval_minutes: int,
) -> Iterator[dict[str, Any]]:
    with Path(path).open(
        "r",
        encoding="utf-8",
        newline="",
    ) as handle:
        reader = csv.reader(handle)
        for line_number, row in enumerate(reader, start=1):
            if not row:
                continue
            try:
                yield parse_kraken_ohlcvt_row(
                    row,
                    exchange=exchange,
                    symbol=symbol,
                    interval_minutes=interval_minutes,
                )
            except HistoricalDataError as exc:
                raise HistoricalDataError(
                    f"{path}:{line_number}: {exc}"
                ) from exc


class SupabaseHistoricalDataRepository:
    def __init__(
        self,
        *,
        supabase_url: str,
        secret_key: str,
    ) -> None:
        if not supabase_url or not secret_key:
            raise HistoricalDataRepositoryError(
                "Supabase server credentials are missing"
            )
        self.rest_url = f"{supabase_url.rstrip('/')}/rest/v1"
        self.headers = {
            "apikey": secret_key,
            "Content-Type": "application/json",
        }

    async def upsert_candles(
        self,
        rows: list[dict[str, Any]],
    ) -> None:
        if not rows:
            return

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{self.rest_url}/historical_candles",
                params={
                    "on_conflict": (
                        "exchange,symbol,interval_minutes,open_time"
                    )
                },
                headers={
                    **self.headers,
                    "Prefer": (
                        "resolution=merge-duplicates,return=minimal"
                    ),
                },
                json=rows,
            )

        if response.status_code not in (200, 201):
            raise HistoricalDataRepositoryError(
                "Supabase historical candle upsert failed: "
                f"{response.status_code} {response.text[:400]}"
            )
