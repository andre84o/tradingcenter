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


ARCHIVE_SPECS = {
    "2025Q4": {
        "url": (
            "https://assets.kraken.com/marketing/institutions/"
            "Kraken_OHLCVT_2025Q4.zip"
        ),
        "filename": "Kraken_OHLCVT_2025Q4.zip",
        "start": "2025-10-01T00:00:00Z",
        "end": "2026-01-01T00:00:00Z",
    },
    "2026Q1": {
        "url": (
            "https://assets.kraken.com/marketing/institutions/"
            "Kraken_OHLCVT_2026Q1.zip"
        ),
        "filename": "Kraken_OHLCVT_2026Q1.zip",
        "start": "2026-01-01T00:00:00Z",
        "end": "2026-04-01T00:00:00Z",
    },
    "2026Q2": {
        "url": (
            "https://assets.kraken.com/marketing/institutions/"
            "Kraken_OHLCVT_2026Q2.zip"
        ),
        "filename": "Kraken_OHLCVT_2026Q2.zip",
        "start": "2026-04-01T00:00:00Z",
        "end": "2026-07-01T00:00:00Z",
    },
}

TARGET_FILES = (
    ("BTC/USD", 240, "XBTUSD_240.csv"),
    ("BTC/USD", 1440, "XBTUSD_1440.csv"),
    ("ETH/USD", 240, "ETHUSD_240.csv"),
    ("ETH/USD", 1440, "ETHUSD_1440.csv"),
)


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_quarters(value: str) -> list[str]:
    requested: list[str] = []
    for raw in value.split(","):
        quarter = raw.strip().upper()
        if not quarter:
            continue
        if quarter not in ARCHIVE_SPECS:
            allowed = ",".join(ARCHIVE_SPECS)
            raise ValueError(
                f"Unsupported quarter {quarter}. Allowed: {allowed}"
            )
        if quarter not in requested:
            requested.append(quarter)

    if not requested:
        raise ValueError("At least one quarter is required")

    return requested


def _find_member(
    archive: ZipFile,
    expected_name: str,
) -> str:
    matches = [
        name
        for name in archive.namelist()
        if Path(name).name.upper() == expected_name.upper()
    ]
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected exactly one {expected_name} "
            f"in archive, found {len(matches)}"
        )
    return matches[0]


async def _download_archive(
    *,
    label: str,
    url: str,
    destination: Path,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    downloaded = 0
    report_every = 25 * 1024 * 1024
    next_report = report_every

    print(
        f"downloading Kraken {label} OHLCVT -> {destination}",
        flush=True,
    )

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=None,
        ) as client:
            async with client.stream("GET", url) as response:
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
        f"quarter={label} "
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
            "Import Kraken 4h/1d BTC/USD + ETH/USD OHLCVT "
            "history for TradingCenter macro-structure research."
        )
    )
    parser.add_argument(
        "--quarters",
        default="2026Q1,2026Q2",
        help="Comma-separated archive quarters to import.",
    )
    parser.add_argument(
        "--cache-dir",
        default="/tmp",
        help="Directory used for downloaded Kraken ZIP archives.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=1000,
    )
    args = parser.parse_args()

    if not 1 <= args.batch_size <= 5000:
        raise SystemExit("--batch-size must be between 1 and 5000")

    try:
        quarters = _parse_quarters(args.quarters)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    settings = get_settings()
    required_intervals = sorted(
        {interval for _, interval, _ in TARGET_FILES}
    )
    configured_macro = set(settings.macro_structure_timeframe_list)
    missing_intervals = [
        interval
        for interval in required_intervals
        if interval not in configured_macro
    ]
    if missing_intervals:
        raise SystemExit(
            "Required intervals are missing from "
            "MACRO_STRUCTURE_TIMEFRAMES: "
            + ",".join(map(str, missing_intervals))
        )

    repository = SupabaseHistoricalDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    cache_dir = Path(args.cache_dir)

    print(
        "AI provider calls=0 (historical macro import only)",
        flush=True,
    )
    print(
        "targets=BTC/USD:240m,1440m;ETH/USD:240m,1440m",
        flush=True,
    )

    grand_total = 0
    totals: dict[tuple[str, int], int] = {
        (symbol, interval): 0
        for symbol, interval, _ in TARGET_FILES
    }

    for quarter in quarters:
        spec = ARCHIVE_SPECS[quarter]
        archive_path = cache_dir / str(spec["filename"])

        if archive_path.is_file():
            print(
                f"using existing archive={archive_path}",
                flush=True,
            )
        else:
            await _download_archive(
                label=quarter,
                url=str(spec["url"]),
                destination=archive_path,
            )

        start = _parse_utc(str(spec["start"]))
        end = _parse_utc(str(spec["end"]))

        try:
            with ZipFile(archive_path, "r") as archive:
                print(
                    f"importing quarter={quarter} "
                    f"window={start.isoformat()}->{end.isoformat()}",
                    flush=True,
                )

                for symbol, interval, expected_name in TARGET_FILES:
                    member = _find_member(archive, expected_name)
                    imported = await _import_member(
                        archive=archive,
                        member_name=member,
                        repository=repository,
                        exchange=settings.market_data_provider,
                        symbol=symbol,
                        interval_minutes=interval,
                        start=start,
                        end=end,
                        batch_size=args.batch_size,
                    )
                    totals[(symbol, interval)] += imported
                    grand_total += imported
                    print(
                        f"imported quarter={quarter} "
                        f"symbol={symbol} interval={interval}m "
                        f"rows={imported}",
                        flush=True,
                    )
        except BadZipFile as exc:
            raise SystemExit(
                f"Invalid ZIP archive: {archive_path}"
            ) from exc
        except HistoricalDataError as exc:
            raise SystemExit(str(exc)) from exc

    for (symbol, interval), rows in totals.items():
        print(
            f"summary symbol={symbol} interval={interval}m rows={rows}",
            flush=True,
        )

    print(
        f"complete rows={grand_total} "
        f"quarters={','.join(quarters)}",
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
