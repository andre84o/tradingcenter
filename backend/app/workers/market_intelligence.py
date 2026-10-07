from __future__ import annotations

import asyncio
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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


# systemd treats this as a configuration failure when the unit sets
# RestartPreventExitStatus=78 (EX_CONFIG), so a unit whose effective runtime
# environment has the snapshot worker disabled becomes visibly "failed"
# instead of looping silently as "active" while producing no snapshots.
EXIT_CONFIG_DISABLED = 78

EFFECTIVE_CONFIG_KEYS = (
    "MARKET_INTEL_SNAPSHOT_ENABLED",
    "MARKET_INTEL_SNAPSHOT_POLL_SECONDS",
    "MARKET_INTEL_SNAPSHOT_MAX_AGE_SECONDS",
    "MARKET_EVENT_FEEDS_ENABLED",
    "FRED_MACRO_ENABLED",
    "DATABASE_BACKEND",
)


def _dotenv_keys(path: Path) -> set[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    keys: set[str] = set()
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key = stripped.split("=", 1)[0].strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        keys.add(key.upper())
    return keys


def effective_config_provenance(
    settings: Any,
    *,
    environ: dict[str, str] | None = None,
    dotenv_path: Path | None = None,
) -> dict[str, Any]:
    """Describe where each snapshot-relevant setting came from.

    pydantic-settings precedence is process environment (systemd
    EnvironmentFile) > working-directory ``.env`` > code default. A key
    missing from /etc/tradingcenter/.env is silently filled from
    ``backend/.env`` or the default, which is how two services can run with
    different effective configuration from the same nominal env file.
    Secrets are never included; only non-secret flags and their source.
    """
    env = {
        key.upper(): value
        for key, value in (
            os.environ if environ is None else environ
        ).items()
    }
    dotenv = dotenv_path or Path(".env")
    dotenv_keys = _dotenv_keys(dotenv)
    keys: dict[str, Any] = {}
    for key in EFFECTIVE_CONFIG_KEYS:
        if key in env:
            source = "process_env"
        elif key in dotenv_keys:
            source = "working_directory_dotenv"
        else:
            source = "code_default"
        keys[key] = {
            "value": getattr(settings, key.lower(), None),
            "source": source,
        }
    return {
        "working_directory_dotenv_present": dotenv.is_file(),
        "fred_api_key_configured": bool(
            str(getattr(settings, "fred_api_key", "") or "").strip()
        ),
        "keys": keys,
    }


def _format_provenance(provenance: dict[str, Any]) -> str:
    parts = [
        f"{key}={item['value']}({item['source']})"
        for key, item in provenance["keys"].items()
    ]
    parts.append(
        "dotenv_present="
        f"{provenance['working_directory_dotenv_present']}"
    )
    parts.append(
        "fred_api_key_configured="
        f"{provenance['fred_api_key_configured']}"
    )
    return " ".join(parts)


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
    provenance = effective_config_provenance(settings)
    print(
        "[market-intel] started "
        f"enabled={settings.market_intel_snapshot_enabled} "
        f"poll_seconds={settings.market_intel_snapshot_poll_seconds} "
        "effective_config "
        f"{_format_provenance(provenance)}",
        flush=True,
    )
    if not settings.market_intel_snapshot_enabled:
        print(
            "[market-intel] configuration_error "
            "worker started with MARKET_INTEL_SNAPSHOT_ENABLED=false in its "
            "effective runtime environment; refusing to idle as an active "
            "service that persists no snapshots. Check "
            "/etc/tradingcenter/.env, systemd drop-ins and backend/.env, then "
            "restart the unit.",
            flush=True,
        )
        raise SystemExit(EXIT_CONFIG_DISABLED)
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
