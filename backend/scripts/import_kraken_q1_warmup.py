import argparse
import asyncio
import csv
from datetime import datetime, timezone
from io import TextIOWrapper
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import httpx

from app.config import get_settings
from app.services.historical_data import (
    HistoricalDataError,
    SupabaseHistoricalDataRepository,
    iter_kraken_ohlcvt_rows,
)

KRAKEN_Q1_2026_URL = (
    "https://assets.kraken.com/marketing/institutions/"
    "Kraken_OHLCVT_2026Q1.zip"
)

TARGET_FILES = (
    ("BTC/USD", 1, "XBTUSD_1.csv"),
    ("BTC/USD", 5, "XBTUSD_5.csv"),
    ("BTC/USD", 15, "XBTUSD_15.csv"),
    ("BTC/USD", 60, "XBTUSD_60.csv"),
    ("ETH/USD", 1, "ETHUSD_1.csv"),
    ("ETH/USD", 5, "ETHUSD_5.csv"),
    ("ETH/USD", 15, "ETHUSD_15.csv"),
    ("ETH/USD", 60, "ETHUSD_60.csv"),
)


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _find_member(
    archive: ZipFile,
    expected_name: str,
) -> str:
    matches = [
        name
        for name in archive.namelist()
        if Path(name).name.upper()
        == expected_name.upper()
    ]
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected exactly one {expected_name} "
            f"in archive, found {len(matches)}"
        )
    return matches[0]


async def _download_archive(
    *,
    url: str,
    destination: Path,
) -> None:
    destination.parent.mkdir(
        parents=True,
        exist_ok=True,
    )
    temporary = destination.with_suffix(
        destination.suffix + ".part"
    )
    downloaded = 0
    report_every = 25 * 1024 * 1024
    next_report = report_every

    print(
        f"downloading Kraken Q1 OHLCVT -> {destination}",
        flush=True,
    )
    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=None,
        ) as client:
            async with client.stream(
                "GET",
                url,
            ) as response:
                response.raise_for_status()
                with temporary.open("wb") as handle:
                    async for chunk in response.aiter_bytes():
                        if not chunk:
                            continue
                        handle.write(chunk)
                        downloaded += len(chunk)
                        if downloaded >= next_report:
                            print(
                                "downloaded_mb="
                                f"{downloaded / 1024 / 1024:.1f}",
                                flush=True,
                            )
                            next_report += report_every
        temporary.replace(destination)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise

    print(
        "download complete "
        f"size_mb={downloaded / 1024 / 1024:.1f}",
        flush=True,
    )


async def _import_member(
    *,
    archive: ZipFile,
    member_name: str,
    repository: SupabaseHistoricalDataRepository,
    exchange: str,
    symbol: str,
    interval_minutes: int,
    start: datetime,
    end: datetime,
    batch_size: int,
) -> int:
    imported = 0
    batch: list[dict] = []

    with archive.open(member_name, "r") as raw:
        with TextIOWrapper(
            raw,
            encoding="utf-8",
            newline="",
        ) as text_handle:
            reader = csv.reader(text_handle)
            for candle in iter_kraken_ohlcvt_rows(
                reader,
                exchange=exchange,
                symbol=symbol,
                interval_minutes=interval_minutes,
                start=start,
                end=end,
                source_name=member_name,
            ):
                batch.append(candle)
                if len(batch) >= batch_size:
                    await repository.upsert_candles(batch)
                    imported += len(batch)
                    batch.clear()

    if batch:
        await repository.upsert_candles(batch)
        imported += len(batch)

    return imported


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Download Kraken Q1 2026 OHLCVT data and "
            "import only the late-March warm-up candles "
            "needed for exact April research."
        )
    )
    parser.add_argument(
        "--archive",
        default="/tmp/Kraken_OHLCVT_2026Q1.zip",
    )
    parser.add_argument(
        "--start",
        default="2026-03-15T00:00:00Z",
    )
    parser.add_argument(
        "--end",
        default="2026-04-01T00:00:00Z",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=1000,
    )
    parser.add_argument(
        "--url",
        default=KRAKEN_Q1_2026_URL,
    )
    args = parser.parse_args()

    if not 1 <= args.batch_size <= 5000:
        raise SystemExit(
            "--batch-size must be between 1 and 5000"
        )

    start = _parse_utc(args.start)
    end = _parse_utc(args.end)
    if end <= start:
        raise SystemExit("--end must be after --start")

    settings = get_settings()
    unsupported = [
        interval
        for _, interval, _ in TARGET_FILES
        if interval
        not in settings.quant_timeframe_list
    ]
    if unsupported:
        raise SystemExit(
            "Required intervals are missing from "
            "QUANT_TIMEFRAMES: "
            + ",".join(map(str, sorted(set(unsupported))))
        )

    archive_path = Path(args.archive)
    if not archive_path.is_file():
        await _download_archive(
            url=args.url,
            destination=archive_path,
        )
    else:
        print(
            f"using existing archive={archive_path}",
            flush=True,
        )

    repository = SupabaseHistoricalDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )

    try:
        with ZipFile(archive_path, "r") as archive:
            total = 0
            print(
                "AI provider calls=0 "
                "(historical import only)",
                flush=True,
            )
            print(
                f"warmup_window={start.isoformat()} "
                f"-> {end.isoformat()}",
                flush=True,
            )

            for (
                symbol,
                interval,
                expected_name,
            ) in TARGET_FILES:
                member = _find_member(
                    archive,
                    expected_name,
                )
                imported = await _import_member(
                    archive=archive,
                    member_name=member,
                    repository=repository,
                    exchange=(
                        settings.market_data_provider
                    ),
                    symbol=symbol,
                    interval_minutes=interval,
                    start=start,
                    end=end,
                    batch_size=args.batch_size,
                )
                total += imported
                print(
                    f"imported {symbol} {interval}m "
                    f"rows={imported}",
                    flush=True,
                )

    except BadZipFile as exc:
        raise SystemExit(
            f"Invalid ZIP archive: {archive_path}"
        ) from exc
    except HistoricalDataError as exc:
        raise SystemExit(str(exc)) from exc

    print(
        f"complete rows={total} "
        "source=Kraken_OHLCVT_2026Q1",
        flush=True,
    )
    print(
        "next: python scripts/run_runup_sweep.py",
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
