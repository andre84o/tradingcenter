from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

from app.config import get_settings
from app.services.fred_macro import FredMacroClient
from app.services.intelligence import (
    neutral_news_context,
    normalize_news_output,
)
from app.services.market_events import MarketEventFeedClient
from app.services.market_intelligence_snapshot import (
    build_market_intelligence_snapshot,
)
from app.services.market_intelligence_snapshot_repository import (
    PostgresMarketIntelligenceSnapshotRepository,
)


def _disabled_macro_context(
    *,
    enabled: bool,
    as_of_date: str,
) -> dict:
    return {
        "schema_version": "fred-macro-pit-v1",
        "provider": "fred",
        "enabled": enabled,
        "point_in_time": True,
        "requested_as_of_date": as_of_date,
        "available": False,
        "partial": False,
        "series_count": 0,
        "series": {},
        "errors": {},
    }


async def run_once() -> None:
    settings = get_settings()
    if not settings.market_intel_snapshot_enabled:
        print(
            "[market-intel] snapshot worker disabled "
            "MARKET_INTEL_SNAPSHOT_ENABLED=false",
            flush=True,
        )
        return

    now = datetime.now(timezone.utc)
    symbols = settings.market_data_symbol_list

    news = neutral_news_context()
    if settings.market_event_feeds_enabled:
        raw_news = await MarketEventFeedClient(
            settings
        ).fetch_news_payload(symbols=symbols)
        news = normalize_news_output(
            raw_news,
            symbols=symbols,
        )

    macro = _disabled_macro_context(
        enabled=settings.fred_macro_enabled,
        as_of_date=now.date().isoformat(),
    )
    if (
        settings.fred_macro_enabled
        and settings.fred_api_key.strip()
    ):
        macro = await FredMacroClient(
            settings
        ).fetch_context(
            as_of_date=now.date().isoformat(),
            series_ids=settings.fred_macro_series_list,
        )
        macro["enabled"] = True

    snapshot = build_market_intelligence_snapshot(
        symbols=symbols,
        news_context=news,
        macro_context=macro,
        observed_at=now,
        available_at=datetime.now(timezone.utc),
    )
    repository = PostgresMarketIntelligenceSnapshotRepository(
        database_url=settings.database_url
    )
    persisted, created = await repository.save_snapshot(
        snapshot=snapshot
    )
    print(
        "[market-intel] snapshot "
        f"id={persisted['id']} "
        f"created={created} "
        f"sources={len(persisted['source_manifest'])} "
        f"fingerprint={persisted['snapshot_fingerprint']}",
        flush=True,
    )


async def run_forever() -> None:
    settings = get_settings()
    print(
        "[market-intel] started "
        f"enabled={settings.market_intel_snapshot_enabled} "
        f"poll_seconds={settings.market_intel_snapshot_poll_seconds}",
        flush=True,
    )
    while True:
        started = time.monotonic()
        try:
            await run_once()
        except Exception as exc:
            print(
                "[market-intel] cycle failed "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )
        elapsed = time.monotonic() - started
        await asyncio.sleep(
            max(
                1.0,
                settings.market_intel_snapshot_poll_seconds
                - elapsed,
            )
        )


if __name__ == "__main__":
    asyncio.run(run_forever())
