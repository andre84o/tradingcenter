import argparse
import asyncio
import csv
import hashlib
import io
import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import httpx

from app.config import get_settings
from app.services.repository_factory import create_historical_data_repository
from app.services.market_data.kraken import KRAKEN_PAIRS
from app.services.historical_data import (
    SupabaseHistoricalDataRepository,
    iter_kraken_ohlcvt_rows,
)


FULL_ARCHIVE_NAME = "Kraken_OHLCVT_Full_2026Q2.zip"
FULL_ARCHIVE_SHA256 = (
    "fc81b54cba6e12af3e9422dde9416179e6ef76af4831d48d839fbdb43018eaa4"
)
FULL_ARCHIVE_PART_URLS = tuple(
    "https://assets.kraken.com/marketing/institutions/"
    f"{FULL_ARCHIVE_NAME}.part{index:02d}"
    for index in range(5)
)

DEFAULT_SYMBOLS = ("BTC/USD", "ETH/USD")
SUPPORTED_SYMBOLS = tuple(KRAKEN_PAIRS)
DEFAULT_INTERVALS = (5, 15, 60, 240, 1440)
SUPPORTED_INTERVALS = (1, 5, 15, 60, 240, 1440)
DEFAULT_START = datetime(2019, 1, 1, tzinfo=timezone.utc)
DEFAULT_END = datetime(2026, 7, 1, tzinfo=timezone.utc)
MIN_FREE_BYTES_FOR_DOWNLOAD = 12 * 1024**3

# Kraken uses XDG for DOGE; permit the newer DOGE spelling in archives.
KRAKEN_ARCHIVE_ALIASES = {"DOGE/USD": ("DOGEUSD",)}


def target_basenames(
    *, symbol: str, interval_minutes: int,
) -> tuple[str, ...]:
    primary = target_basename(
        symbol=symbol, interval_minutes=interval_minutes,
    )
    return (
        primary,
        *(
            f"{prefix}_{interval_minutes}.csv"
            for prefix in KRAKEN_ARCHIVE_ALIASES.get(symbol.upper(), ())
        ),
    )


def resolve_target_members(
    members: dict[str, str],
    *,
    symbols: list[str],
    intervals: list[int],
) -> list[tuple[str, int, str]]:
    """Validate all requested archive entries before any database writes."""
    targets = []
    for symbol in symbols:
        for interval in intervals:
            filenames = target_basenames(
                symbol=symbol, interval_minutes=interval,
            )
            matches = [
                members[name.upper()]
                for name in filenames
                if name.upper() in members
            ]
            if not matches:
                raise ValueError(
                    f"Missing Kraken OHLCVT file for {symbol} {interval}m; "
                    f"expected one of: {', '.join(filenames)}"
                )
            if len(matches) != 1:
                raise ValueError(
                    f"Ambiguous Kraken OHLCVT files for {symbol} {interval}m: "
                    + ", ".join(matches)
                )
            targets.append((symbol, interval, matches[0]))
    return targets



def _utc_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(
        value.strip().replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _parse_csv_list(
    value: str,
    *,
    allowed: Iterable[str] | None = None,
) -> list[str]:
    items = list(
        dict.fromkeys(
            item.strip().upper()
            for item in value.split(",")
            if item.strip()
        )
    )
    if allowed is not None:
        allowed_set = set(allowed)
        unknown = [
            item
            for item in items
            if item not in allowed_set
        ]
        if unknown:
            raise ValueError(
                "Unsupported values: " + ",".join(unknown)
            )
    if not items:
        raise ValueError("At least one value is required")
    return items


def _parse_intervals(value: str) -> list[int]:
    try:
        intervals = [
            int(item.strip())
            for item in value.split(",")
            if item.strip()
        ]
    except ValueError as exc:
        raise ValueError(
            "Intervals must be comma-separated integers"
        ) from exc

    intervals = list(dict.fromkeys(intervals))
    if not intervals:
        raise ValueError("At least one interval is required")

    unsupported = [
        value
        for value in intervals
        if value not in SUPPORTED_INTERVALS
    ]
    if unsupported:
        raise ValueError(
            "Unsupported intervals: "
            + ",".join(map(str, unsupported))
        )
    return intervals


def target_basename(
    *,
    symbol: str,
    interval_minutes: int,
) -> str:
    normalized = symbol.upper()
    if normalized not in KRAKEN_PAIRS:
        raise ValueError(
            f"Unsupported Kraken full-history symbol: {symbol}"
        )
    if interval_minutes not in SUPPORTED_INTERVALS:
        raise ValueError(
            f"Unsupported interval: {interval_minutes}"
        )
    return (
        f"{KRAKEN_PAIRS[normalized]}_"
        f"{interval_minutes}.csv"
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(8 * 1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _remove_download_state(path: Path) -> None:
    for candidate in (
        path,
        path.with_name(path.name + ".assembling"),
        path.with_name(path.name + ".state.json"),
        path.with_name(path.name + ".part.tmp"),
    ):
        candidate.unlink(missing_ok=True)


async def download_full_archive(
    *,
    path: Path,
    restart: bool = False,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)

    if restart:
        _remove_download_state(path)

    if path.is_file():
        print(
            f"archive_exists={path} verifying_sha256=true",
            flush=True,
        )
        digest = _sha256(path)
        if digest != FULL_ARCHIVE_SHA256:
            raise SystemExit(
                "Existing full archive failed SHA-256. "
                "Re-run with --restart-download."
            )
        return path

    free_bytes = shutil.disk_usage(path.parent).free
    if free_bytes < MIN_FREE_BYTES_FOR_DOWNLOAD:
        raise SystemExit(
            "Insufficient free space for Kraken full archive. "
            f"free_gib={free_bytes / 1024**3:.2f} "
            "required_gib>=12"
        )

    assembling = path.with_name(
        path.name + ".assembling"
    )
    state_path = path.with_name(
        path.name + ".state.json"
    )
    temp_part = path.with_name(
        path.name + ".part.tmp"
    )

    next_part = 0
    expected_size = 0
    if state_path.is_file():
        state = json.loads(
            state_path.read_text(encoding="utf-8")
        )
        next_part = int(state.get("next_part", 0))
        expected_size = int(
            state.get("assembled_size", 0)
        )
        if (
            not assembling.is_file()
            or assembling.stat().st_size
            != expected_size
        ):
            raise SystemExit(
                "Kraken download resume state is inconsistent. "
                "Re-run with --restart-download."
            )
        print(
            f"resume_download next_part={next_part:02d} "
            f"assembled_bytes={expected_size}",
            flush=True,
        )
    elif assembling.exists():
        raise SystemExit(
            "Found partial Kraken archive without resume state. "
            "Re-run with --restart-download."
        )

    timeout = httpx.Timeout(
        connect=30.0,
        read=None,
        write=30.0,
        pool=30.0,
    )

    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=True,
    ) as client:
        for index in range(
            next_part,
            len(FULL_ARCHIVE_PART_URLS),
        ):
            url = FULL_ARCHIVE_PART_URLS[index]
            temp_part.unlink(missing_ok=True)
            print(
                f"download_part={index:02d} url={url}",
                flush=True,
            )

            async with client.stream(
                "GET",
                url,
            ) as response:
                response.raise_for_status()
                with temp_part.open("wb") as handle:
                    downloaded = 0
                    async for chunk in response.aiter_bytes(
                        8 * 1024 * 1024
                    ):
                        handle.write(chunk)
                        downloaded += len(chunk)

            print(
                f"download_part_complete={index:02d} "
                f"bytes={downloaded}",
                flush=True,
            )

            with assembling.open("ab") as output:
                with temp_part.open("rb") as source:
                    shutil.copyfileobj(
                        source,
                        output,
                        length=8 * 1024 * 1024,
                    )
            temp_part.unlink(missing_ok=True)

            assembled_size = assembling.stat().st_size
            state_path.write_text(
                json.dumps(
                    {
                        "next_part": index + 1,
                        "assembled_size": assembled_size,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

    assembling.replace(path)
    state_path.unlink(missing_ok=True)

    print(
        f"archive_complete={path} verifying_sha256=true",
        flush=True,
    )
    digest = _sha256(path)
    if digest != FULL_ARCHIVE_SHA256:
        raise SystemExit(
            "Downloaded Kraken archive failed final SHA-256. "
            f"actual={digest} expected={FULL_ARCHIVE_SHA256}. "
            "Re-run with --restart-download."
        )

    print(
        f"archive_sha256_ok={digest}",
        flush=True,
    )
    return path


def _member_map(
    archive: zipfile.ZipFile,
) -> dict[str, str]:
    members: dict[str, str] = {}
    for name in archive.namelist():
        basename = Path(name).name
        if basename:
            key = basename.upper()
            if key in members:
                raise ValueError(
                    f"Duplicate Kraken archive filename: {basename}"
                )
            members[key] = name
    return members


async def _import_member(
    *,
    archive: zipfile.ZipFile,
    member: str,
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

    with archive.open(member, "r") as raw:
        with io.TextIOWrapper(
            raw,
            encoding="utf-8",
            newline="",
        ) as text_handle:
            reader = csv.reader(text_handle)
            candles = iter_kraken_ohlcvt_rows(
                reader,
                exchange=exchange,
                symbol=symbol,
                interval_minutes=interval_minutes,
                start=start,
                end=end,
                source_name=member,
            )
            for candle in candles:
                batch.append(candle)
                if len(batch) >= batch_size:
                    await repository.upsert_candles(
                        batch
                    )
                    imported += len(batch)
                    batch.clear()
                    if imported % 50000 == 0:
                        print(
                            f"progress symbol={symbol} "
                            f"interval={interval_minutes} "
                            f"rows={imported}",
                            flush=True,
                        )

    if batch:
        await repository.upsert_candles(batch)
        imported += len(batch)

    return imported


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Download Kraken's verified full OHLCVT archive "
            "and selectively import USD pair history "
            "into TradingCenter for research and backtests."
        )
    )
    parser.add_argument(
        "--archive",
        default=f"/tmp/{FULL_ARCHIVE_NAME}",
    )
    parser.add_argument(
        "--download",
        action="store_true",
        help=(
            "Download the official five-part Kraken archive "
            "when --archive is missing."
        ),
    )
    parser.add_argument(
        "--restart-download",
        action="store_true",
        help=(
            "Discard partial/full download state and start "
            "the multipart download again."
        ),
    )
    parser.add_argument(
        "--symbols",
        default=",".join(DEFAULT_SYMBOLS),
        help="Research symbols BTC/USD,ETH/USD,XRP/USD,DOGE/USD.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Verify checksum and archive files without database writes.",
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
        "--batch-size",
        type=int,
        default=1000,
    )
    args = parser.parse_args()

    try:
        symbols = _parse_csv_list(
            args.symbols,
            allowed=SUPPORTED_SYMBOLS,
        )
        intervals = _parse_intervals(
            args.intervals
        )
        start = _utc_datetime(args.start)
        end = _utc_datetime(args.end)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    if end <= start:
        raise SystemExit("--end must be after --start")
    if not 1 <= args.batch_size <= 5000:
        raise SystemExit(
            "--batch-size must be between 1 and 5000"
        )

    archive_path = Path(args.archive)
    if args.download or args.restart_download:
        archive_path = await download_full_archive(
            path=archive_path,
            restart=args.restart_download,
        )
    elif not archive_path.is_file():
        raise SystemExit(
            f"Archive not found: {archive_path}. "
            "Use --download to fetch the official Kraken "
            "multipart archive."
        )

    digest = _sha256(archive_path)
    if digest != FULL_ARCHIVE_SHA256:
        raise SystemExit(
            "Kraken archive SHA-256 mismatch. "
            f"actual={digest} expected={FULL_ARCHIVE_SHA256}"
        )

    settings = get_settings()
    configured = set(
        settings.analysis_timeframe_list
    )
    unconfigured = [
        interval
        for interval in intervals
        if interval not in configured
    ]
    if unconfigured:
        raise SystemExit(
            "Requested intervals are not configured for "
            "analysis: "
            + ",".join(map(str, unconfigured))
        )

    print(
        "AI provider calls=0 "
        "PAPER strategy changed=false",
        flush=True,
    )
    print(
        f"history_window={start.isoformat()}.."
        f"{end.isoformat()} "
        f"symbols={','.join(symbols)} "
        f"intervals={','.join(map(str, intervals))}",
        flush=True,
    )
    if 1 not in intervals:
        print(
            "1m_excluded=true reason=structure-first "
            "(add --intervals 1,5,15,60,240,1440 "
            "only when full intrabar history is required)",
            flush=True,
        )

    with zipfile.ZipFile(
        archive_path, "r", allowZip64=True,
    ) as archive:
        try:
            targets = resolve_target_members(
                _member_map(archive),
                symbols=symbols,
                intervals=intervals,
            )
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc

        print(
            f"archive_preflight_ok=true files={len(targets)}",
            flush=True,
        )
        for symbol, interval, member in targets:
            print(
                f"archive_target symbol={symbol} "
                f"interval={interval} member={member}",
                flush=True,
            )
        if args.dry_run:
            print("dry_run=true database_writes=0", flush=True)
            return

        repository = create_historical_data_repository(settings)
        total = 0
        for symbol, interval, member in targets:
            print(
                f"import_start symbol={symbol} "
                f"interval={interval} member={member}",
                flush=True,
            )
            imported = await _import_member(
                archive=archive,
                member=member,
                repository=repository,
                exchange="kraken",
                symbol=symbol,
                interval_minutes=interval,
                start=start,
                end=end,
                batch_size=args.batch_size,
            )
            total += imported
            print(
                f"import_complete symbol={symbol} "
                f"interval={interval} rows={imported}",
                flush=True,
            )
    print(
        f"complete total_rows_processed={total} "
        "upsert_idempotent=true",
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
