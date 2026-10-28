import gzip
import hashlib
import json
import os
import pickle
from datetime import datetime
from pathlib import Path
from typing import Any

from functools import lru_cache

from app.services.backtest import PreparedMultitimeframeBacktest

CACHE_VERSION = "prepared-quant-v1"


@lru_cache(maxsize=1)
def quant_snapshot_schema() -> str:
    """The set of keys a Quant snapshot carries today, as a short hash.

    A prepared cache stores whole snapshots, so a file built before a
    feature existed lacks it, and a rule reading that feature never fires
    (2026-10-28: SMA200 v4 took 0 trades on every block that reused a
    pre-#517 file). The schema is part of the fingerprint and of the stored
    version, so a file whose snapshots have another key set is never
    reused. Derived from the code itself, so a new feature invalidates the
    cache without anyone remembering to bump a version.
    """
    from datetime import datetime, timedelta, timezone

    from app.services.quant import compute_quant_snapshot

    start = datetime(2020, 1, 1, tzinfo=timezone.utc)
    candles = []
    for index in range(60):
        close = 100.0 + (index % 7) - (index % 3) * 0.5 + index * 0.1
        candles.append({
            "open_time": start + timedelta(hours=index),
            "open": close - 0.2, "high": close + 1.0, "low": close - 1.0,
            "close": close, "vwap": close, "volume_base": 10.0, "trade_count": 1,
        })
    snapshot = compute_quant_snapshot(
        exchange="schema", symbol="SCHEMA/USD", interval_minutes=60,
        candles=candles, order_book_imbalance=0.0, min_candles=40,
        as_of=candles[-1]["open_time"] + timedelta(hours=2),
    )
    return hashlib.sha256(
        ",".join(sorted(snapshot)).encode("utf-8")
    ).hexdigest()[:16]


def _stored_version() -> str:
    return f"{CACHE_VERSION}:{quant_snapshot_schema()}"


def prepared_backtest_fingerprint(
    *,
    symbol: str,
    candle_sets: dict[int, list[dict[str, Any]]],
    base_interval_minutes: int,
    evaluation_interval_minutes: int,
    history_candles: int,
    min_candles: int,
    evaluation_start: datetime,
    evaluation_end: datetime,
    profile: str = "full",
) -> str:
    digest = hashlib.sha256()
    header = {
        "version": CACHE_VERSION,
        "quant_snapshot_schema": quant_snapshot_schema(),
        "symbol": symbol,
        "base_interval_minutes": base_interval_minutes,
        "evaluation_interval_minutes": evaluation_interval_minutes,
        "history_candles": history_candles,
        "min_candles": min_candles,
        "evaluation_start": evaluation_start.isoformat(),
        "evaluation_end": evaluation_end.isoformat(),
        "profile": profile,
        "timeframes": sorted(candle_sets),
    }
    digest.update(
        json.dumps(
            header,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )

    fields = (
        "open_time",
        "open",
        "high",
        "low",
        "close",
        "vwap",
        "volume_base",
        "trade_count",
    )
    for interval in sorted(candle_sets):
        digest.update(f"|tf={interval}|".encode("utf-8"))
        for row in candle_sets[interval]:
            for field in fields:
                digest.update(
                    str(row.get(field, "")).encode("utf-8")
                )
                digest.update(b"\x1f")
            digest.update(b"\x1e")

    return digest.hexdigest()


def prepared_cache_path(
    *,
    cache_dir: Path,
    symbol: str,
    fingerprint: str,
) -> Path:
    safe_symbol = (
        symbol.lower()
        .replace("/", "-")
        .replace(":", "-")
    )
    return cache_dir / (
        f"{safe_symbol}-{fingerprint[:20]}.pkl.gz"
    )


def save_prepared_backtest_cache(
    *,
    path: Path,
    fingerprint: str,
    prepared: PreparedMultitimeframeBacktest,
) -> None:
    path.parent.mkdir(
        parents=True,
        exist_ok=True,
        mode=0o700,
    )
    payload = {
        "version": _stored_version(),
        "fingerprint": fingerprint,
        "symbol": prepared.symbol,
        "base_interval_minutes": (
            prepared.base_interval_minutes
        ),
        "evaluation_interval_minutes": (
            prepared.evaluation_interval_minutes
        ),
        "history_candles": prepared.history_candles,
        "min_candles": prepared.min_candles,
        "evaluation_points": prepared.evaluation_points,
        "quant_snapshot_computations": (
            prepared.quant_snapshot_computations
        ),
        "vwap_estimated": prepared.vwap_estimated,
        "evaluation_start": prepared.evaluation_start,
        "evaluation_end": prepared.evaluation_end,
    }

    temporary = path.with_suffix(
        path.suffix + ".tmp"
    )
    try:
        with gzip.open(
            temporary,
            "wb",
            compresslevel=3,
        ) as handle:
            pickle.dump(
                payload,
                handle,
                protocol=pickle.HIGHEST_PROTOCOL,
            )
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def load_prepared_backtest_cache(
    *,
    path: Path,
    fingerprint: str,
    ordered_sets: dict[int, list[dict[str, Any]]],
) -> PreparedMultitimeframeBacktest | None:
    if not path.exists():
        return None

    try:
        with gzip.open(path, "rb") as handle:
            payload = pickle.load(handle)
    except Exception:
        return None

    if not isinstance(payload, dict):
        return None
    if payload.get("version") != _stored_version():
        return None
    if payload.get("fingerprint") != fingerprint:
        return None

    try:
        return PreparedMultitimeframeBacktest(
            symbol=str(payload["symbol"]),
            base_interval_minutes=int(
                payload["base_interval_minutes"]
            ),
            evaluation_interval_minutes=int(
                payload[
                    "evaluation_interval_minutes"
                ]
            ),
            history_candles=int(
                payload["history_candles"]
            ),
            min_candles=int(payload["min_candles"]),
            ordered_sets=ordered_sets,
            evaluation_points=list(
                payload["evaluation_points"]
            ),
            quant_snapshot_computations=int(
                payload[
                    "quant_snapshot_computations"
                ]
            ),
            vwap_estimated=bool(
                payload["vwap_estimated"]
            ),
            evaluation_start=payload.get(
                "evaluation_start"
            ),
            evaluation_end=payload.get(
                "evaluation_end"
            ),
        )
    except Exception:
        return None
