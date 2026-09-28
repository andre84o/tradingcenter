import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Iterator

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


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def iter_kraken_ohlcvt_rows(
    rows: Iterable[list[str]],
    *,
    exchange: str,
    symbol: str,
    interval_minutes: int,
    start: datetime | None = None,
    end: datetime | None = None,
    source_name: str = "<rows>",
) -> Iterator[dict[str, Any]]:
    start_utc = _utc(start)
    end_utc = _utc(end)
    if (
        start_utc is not None
        and end_utc is not None
        and end_utc <= start_utc
    ):
        raise HistoricalDataError(
            "Historical filter end must be after start"
        )

    for line_number, row in enumerate(rows, start=1):
        if not row:
            continue
        try:
            candle = parse_kraken_ohlcvt_row(
                row,
                exchange=exchange,
                symbol=symbol,
                interval_minutes=interval_minutes,
            )
        except HistoricalDataError as exc:
            raise HistoricalDataError(
                f"{source_name}:{line_number}: {exc}"
            ) from exc

        open_time = datetime.fromisoformat(
            str(candle["open_time"]).replace(
                "Z",
                "+00:00",
            )
        ).astimezone(timezone.utc)

        if (
            start_utc is not None
            and open_time < start_utc
        ):
            continue
        if (
            end_utc is not None
            and open_time >= end_utc
        ):
            continue

        yield candle


def iter_kraken_ohlcvt_file(
    path: str | Path,
    *,
    exchange: str,
    symbol: str,
    interval_minutes: int,
    start: datetime | None = None,
    end: datetime | None = None,
) -> Iterator[dict[str, Any]]:
    with Path(path).open(
        "r",
        encoding="utf-8",
        newline="",
    ) as handle:
        reader = csv.reader(handle)
        yield from iter_kraken_ohlcvt_rows(
            reader,
            exchange=exchange,
            symbol=symbol,
            interval_minutes=interval_minutes,
            start=start,
            end=end,
            source_name=str(path),
        )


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

    async def upsert_market_structure(
        self,
        rows: list[dict[str, Any]],
    ) -> None:
        if not rows:
            return

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{self.rest_url}/historical_market_structure",
                params={
                    "on_conflict": (
                        "exchange,symbol,interval_minutes,"
                        "source_candle_open_time,"
                        "market_structure_version,history_candles"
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
                "Supabase historical market-structure "
                "upsert failed: "
                f"{response.status_code} {response.text[:400]}"
            )

    async def get_market_structure_between(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        start: datetime,
        end: datetime,
        market_structure_version: str,
        history_candles: int,
    ) -> list[dict[str, Any]]:
        start_utc = _utc(start)
        end_utc = _utc(end)
        if (
            start_utc is None
            or end_utc is None
            or end_utc <= start_utc
        ):
            raise ValueError(
                "Historical structure range end must be after start"
            )

        rows: list[dict[str, Any]] = []
        offset = 0
        page_size = 1000

        async with httpx.AsyncClient(timeout=30.0) as client:
            while True:
                response = await client.get(
                    f"{self.rest_url}/historical_market_structure",
                    headers=self.headers,
                    params={
                        "select": (
                            "exchange,symbol,interval_minutes,"
                            "source_candle_open_time,"
                            "reference_close_price,atr_14,"
                            "market_structure_version,"
                            "history_candles,input_candle_count,"
                            "levels,level_count,source"
                        ),
                        "exchange": f"eq.{exchange.lower()}",
                        "symbol": f"eq.{symbol.upper()}",
                        "interval_minutes": f"eq.{interval_minutes}",
                        "market_structure_version": (
                            f"eq.{market_structure_version}"
                        ),
                        "history_candles": f"eq.{history_candles}",
                        "and": (
                            "(source_candle_open_time.gte."
                            f"{start_utc.isoformat()},"
                            "source_candle_open_time.lt."
                            f"{end_utc.isoformat()})"
                        ),
                        "order": "source_candle_open_time.asc",
                        "limit": str(page_size),
                        "offset": str(offset),
                    },
                )

                if response.status_code != 200:
                    raise HistoricalDataRepositoryError(
                        "Supabase historical market-structure "
                        "range read failed: "
                        f"{response.status_code} "
                        f"{response.text[:400]}"
                    )

                page = response.json() or []
                rows.extend(page)
                if len(page) < page_size:
                    break
                offset += len(page)

        return rows

    async def get_latest_market_structure_time(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        market_structure_version: str,
        history_candles: int,
    ) -> datetime | None:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                f"{self.rest_url}/historical_market_structure",
                headers=self.headers,
                params={
                    "select": "source_candle_open_time",
                    "exchange": f"eq.{exchange.lower()}",
                    "symbol": f"eq.{symbol.upper()}",
                    "interval_minutes": f"eq.{interval_minutes}",
                    "market_structure_version": (
                        f"eq.{market_structure_version}"
                    ),
                    "history_candles": f"eq.{history_candles}",
                    "order": "source_candle_open_time.desc",
                    "limit": "1",
                },
            )

        if response.status_code != 200:
            raise HistoricalDataRepositoryError(
                "Supabase historical market-structure "
                "resume lookup failed: "
                f"{response.status_code} {response.text[:400]}"
            )

        rows = response.json() or []
        if not rows:
            return None

        return datetime.fromisoformat(
            str(
                rows[0]["source_candle_open_time"]
            ).replace("Z", "+00:00")
        ).astimezone(timezone.utc)

