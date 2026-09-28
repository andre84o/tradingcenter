import argparse
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pandas as pd

from app.config import get_settings
from app.services.backtest_repository import (
    SupabaseBacktestRepository,
)
from app.services.historical_data import (
    SupabaseHistoricalDataRepository,
)
from app.services.market_structure import (
    MARKET_STRUCTURE_VERSION,
    compact_market_structure_levels,
    compute_market_structure,
)


DEFAULT_SYMBOLS = ("BTC/USD", "ETH/USD")
DEFAULT_INTERVALS = (15, 60, 240, 1440)
DEFAULT_START = datetime(2019, 1, 1, tzinfo=timezone.utc)
DEFAULT_END = datetime(2026, 7, 1, tzinfo=timezone.utc)
DEFAULT_HISTORY_CANDLES = 120


def _utc_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(
        value.strip().replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_symbols(value: str) -> list[str]:
    symbols = list(
        dict.fromkeys(
            item.strip().upper()
            for item in value.split(",")
            if item.strip()
        )
    )
    unsupported = [
        symbol
        for symbol in symbols
        if symbol not in DEFAULT_SYMBOLS
    ]
    if unsupported:
        raise ValueError(
            "Unsupported symbols: " + ",".join(unsupported)
        )
    if not symbols:
        raise ValueError("At least one symbol is required")
    return symbols


def _parse_intervals(value: str) -> list[int]:
    try:
        intervals = list(
            dict.fromkeys(
                int(item.strip())
                for item in value.split(",")
                if item.strip()
            )
        )
    except ValueError as exc:
        raise ValueError(
            "Intervals must be comma-separated integers"
        ) from exc

    allowed = {5, 15, 60, 240, 1440}
    unsupported = [
        interval
        for interval in intervals
        if interval not in allowed
    ]
    if unsupported:
        raise ValueError(
            "Unsupported intervals: "
            + ",".join(map(str, unsupported))
        )
    if not intervals:
        raise ValueError("At least one interval is required")
    return intervals


def _frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    frame = pd.DataFrame(rows).copy()
    if frame.empty:
        return frame

    frame["open_time"] = pd.to_datetime(
        frame["open_time"],
        utc=True,
        errors="coerce",
        format="mixed",
    )
    for column in (
        "open",
        "high",
        "low",
        "close",
        "vwap",
        "volume_base",
    ):
        frame[column] = pd.to_numeric(
            frame[column],
            errors="coerce",
        )

    return (
        frame.dropna(
            subset=[
                "open_time",
                "open",
                "high",
                "low",
                "close",
                "vwap",
                "volume_base",
            ]
        )
        .sort_values("open_time")
        .drop_duplicates(
            subset=["open_time"],
            keep="last",
        )
        .reset_index(drop=True)
    )


def _atr_series(frame: pd.DataFrame) -> pd.Series:
    close = frame["close"].astype(float)
    high = frame["high"].astype(float)
    low = frame["low"].astype(float)
    previous_close = close.shift(1)
    true_range = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return true_range.ewm(
        alpha=1 / 14,
        adjust=False,
        min_periods=14,
    ).mean()


async def _precompute_one(
    *,
    symbol: str,
    interval: int,
    start: datetime,
    end: datetime,
    history_candles: int,
    batch_size: int,
    progress_every: int,
    exchange: str,
    read_repository: SupabaseBacktestRepository,
    write_repository: SupabaseHistoricalDataRepository,
) -> dict[str, int]:
    latest = await (
        write_repository.get_latest_market_structure_time(
            exchange=exchange,
            symbol=symbol,
            interval_minutes=interval,
            market_structure_version=(
                MARKET_STRUCTURE_VERSION
            ),
            history_candles=history_candles,
        )
    )
    effective_start = start
    if latest is not None:
        effective_start = max(
            start,
            latest + timedelta(minutes=interval),
        )

    if effective_start >= end:
        print(
            f"cache_complete symbol={symbol} "
            f"interval={interval} already_up_to_date=true",
            flush=True,
        )
        return {
            "computed": 0,
            "written": 0,
            "skipped_warmup": 0,
        }

    warmup_start = max(
        start,
        effective_start
        - timedelta(
            minutes=interval * history_candles * 2
        ),
    )
    print(
        f"load_history symbol={symbol} interval={interval} "
        f"from={warmup_start.isoformat()} "
        f"to={end.isoformat()}",
        flush=True,
    )
    rows = await read_repository.get_historical_candles_between(
        exchange=exchange,
        symbol=symbol,
        interval_minutes=interval,
        start=warmup_start,
        end=end,
    )
    frame = _frame(rows)
    if frame.empty:
        raise RuntimeError(
            f"No historical candles for {symbol} {interval}m"
        )

    atr = _atr_series(frame)
    batch: list[dict[str, Any]] = []
    computed = 0
    written = 0
    skipped_warmup = 0

    for index in range(len(frame)):
        source_time = (
            frame.loc[index, "open_time"]
            .to_pydatetime()
            .astimezone(timezone.utc)
        )
        if source_time < effective_start:
            continue
        if source_time >= end:
            break

        window_start_index = index + 1 - history_candles
        if window_start_index < 0:
            skipped_warmup += 1
            continue

        atr_14 = float(atr.iloc[index])
        if pd.isna(atr_14):
            skipped_warmup += 1
            continue

        window = frame.iloc[
            window_start_index : index + 1
        ]
        structure = compute_market_structure(
            frame=window,
            atr_14=atr_14,
            interval_minutes=interval,
        )
        levels = compact_market_structure_levels(
            structure
        )
        reference_close = Decimal(
            str(frame.loc[index, "close"])
        )

        batch.append(
            {
                "exchange": exchange.lower(),
                "symbol": symbol.upper(),
                "interval_minutes": interval,
                "source_candle_open_time": (
                    source_time.isoformat()
                ),
                "reference_close_price": str(
                    reference_close
                ),
                "atr_14": str(Decimal(str(atr_14))),
                "market_structure_version": (
                    MARKET_STRUCTURE_VERSION
                ),
                "history_candles": history_candles,
                "input_candle_count": len(window),
                "levels": levels,
                "level_count": len(levels),
                "source": (
                    "kraken_ohlcvt_precomputed"
                ),
            }
        )
        computed += 1

        if len(batch) >= batch_size:
            await write_repository.upsert_market_structure(
                batch
            )
            written += len(batch)
            batch.clear()

        if (
            computed % progress_every == 0
            and computed > 0
        ):
            print(
                f"progress symbol={symbol} "
                f"interval={interval} "
                f"computed={computed} written={written}",
                flush=True,
            )

    if batch:
        await write_repository.upsert_market_structure(
            batch
        )
        written += len(batch)

    print(
        f"cache_complete symbol={symbol} "
        f"interval={interval} "
        f"computed={computed} written={written} "
        f"skipped_warmup={skipped_warmup}",
        flush=True,
    )
    return {
        "computed": computed,
        "written": written,
        "skipped_warmup": skipped_warmup,
    }


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Precompute deterministic historical support/"
            "resistance zones once and persist compact "
            "absolute levels in Supabase."
        )
    )
    parser.add_argument(
        "--symbols",
        default=",".join(DEFAULT_SYMBOLS),
    )
    parser.add_argument(
        "--intervals",
        default=",".join(
            map(str, DEFAULT_INTERVALS)
        ),
    )
    parser.add_argument(
        "--start",
        default=DEFAULT_START.isoformat(),
    )
    parser.add_argument(
        "--end",
        default=DEFAULT_END.isoformat(),
    )
    parser.add_argument(
        "--history-candles",
        type=int,
        default=DEFAULT_HISTORY_CANDLES,
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=250,
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=1000,
    )
    args = parser.parse_args()

    try:
        symbols = _parse_symbols(args.symbols)
        intervals = _parse_intervals(args.intervals)
        start = _utc_datetime(args.start)
        end = _utc_datetime(args.end)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    if end <= start:
        raise SystemExit("--end must be after --start")
    if args.history_candles < 40:
        raise SystemExit(
            "--history-candles must be at least 40"
        )
    if not 1 <= args.batch_size <= 1000:
        raise SystemExit(
            "--batch-size must be between 1 and 1000"
        )
    if args.progress_every < 1:
        raise SystemExit(
            "--progress-every must be positive"
        )

    settings = get_settings()
    exchange = settings.market_data_provider.lower()
    read_repository = SupabaseBacktestRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    write_repository = SupabaseHistoricalDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )

    print(
        "AI provider calls=0 PAPER strategy changed=false "
        f"market_structure_version={MARKET_STRUCTURE_VERSION}",
        flush=True,
    )
    print(
        f"symbols={','.join(symbols)} "
        f"intervals={','.join(map(str, intervals))} "
        f"history_candles={args.history_candles} "
        f"window={start.isoformat()}..{end.isoformat()}",
        flush=True,
    )
    if 5 not in intervals:
        print(
            "5m_cache_excluded=true reason=storage-first "
            "(add --intervals 5,15,60,240,1440 "
            "if 5m persistent structure is needed)",
            flush=True,
        )

    total = 0
    for symbol in symbols:
        for interval in intervals:
            result = await _precompute_one(
                symbol=symbol,
                interval=interval,
                start=start,
                end=end,
                history_candles=args.history_candles,
                batch_size=args.batch_size,
                progress_every=args.progress_every,
                exchange=exchange,
                read_repository=read_repository,
                write_repository=write_repository,
            )
            total += result["written"]

    print(
        f"complete rows_written={total} "
        "resume_safe=true distances_persisted=false",
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
