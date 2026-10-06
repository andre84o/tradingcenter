from __future__ import annotations

import asyncio
import re
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from app.config import Settings


FRED_API_URL = "https://api.stlouisfed.org/fred/series/observations"
FRED_SCHEMA_VERSION = "fred-macro-pit-v1"
FRED_REQUEST_TIMEOUT_SECONDS = 20.0
FRED_OBSERVATION_LIMIT = 8
FRED_MAX_CONCURRENCY = 4

FRED_SERIES_LABELS = {
    "FEDFUNDS": "Federal funds rate",
    "DGS2": "2-year Treasury yield",
    "DGS10": "10-year Treasury yield",
    "T10Y2Y": "10-year minus 2-year Treasury spread",
    "CPIAUCSL": "Consumer Price Index",
    "PCEPILFE": "Core PCE price index",
    "T10YIE": "10-year breakeven inflation rate",
    "GDPC1": "Real GDP",
    "UNRATE": "Unemployment rate",
    "PAYEMS": "Nonfarm payroll employment",
    "M2SL": "M2 money stock",
    "VIXCLS": "VIX",
    "DTWEXBGS": "Trade-weighted U.S. dollar index",
}

_SERIES_ID_RE = re.compile(r"^[A-Z0-9_]{1,32}$")


class FredMacroError(RuntimeError):
    pass


def resolve_fred_vintage_date(
    as_of_date: str,
    *,
    fred_today: str | None = None,
) -> str:
    """Return the point-in-time FRED vintage date for an analysis date."""

    try:
        requested = date.fromisoformat(as_of_date)
    except ValueError as exc:
        raise ValueError("as_of_date must use YYYY-MM-DD") from exc

    if fred_today is None:
        try:
            central = ZoneInfo("America/Chicago")
            current_fred_date = datetime.now(central).date()
        except ZoneInfoNotFoundError:
            current_fred_date = datetime.now(timezone.utc).date()
    else:
        try:
            current_fred_date = date.fromisoformat(fred_today)
        except ValueError as exc:
            raise ValueError("fred_today must use YYYY-MM-DD") from exc

    return min(requested, current_fred_date).isoformat()


def normalize_fred_series_ids(series_ids: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in series_ids:
        series_id = str(raw or "").strip().upper()
        if not series_id:
            continue
        if not _SERIES_ID_RE.fullmatch(series_id):
            raise ValueError(f"Invalid FRED series id: {series_id}")
        if series_id not in seen:
            normalized.append(series_id)
            seen.add(series_id)
    return normalized


def fred_observation_params(
    *,
    series_id: str,
    vintage_date: str,
    api_key: str,
) -> dict[str, str | int]:
    return {
        "series_id": series_id,
        "api_key": api_key,
        "file_type": "json",
        "realtime_start": vintage_date,
        "realtime_end": vintage_date,
        "observation_end": vintage_date,
        "sort_order": "desc",
        "limit": FRED_OBSERVATION_LIMIT,
    }


def parse_fred_observations(
    observations: Any,
) -> dict[str, Any] | None:
    if not isinstance(observations, list):
        return None

    points: list[tuple[str, float]] = []
    for item in observations:
        if not isinstance(item, dict):
            continue
        raw_value = item.get("value")
        if raw_value in (None, "", "."):
            continue
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            continue
        observation_date = str(item.get("date") or "").strip()
        if not observation_date:
            continue
        points.append((observation_date, value))
        if len(points) == 2:
            break

    if not points:
        return None

    latest_date, latest_value = points[0]
    previous_date: str | None = None
    previous_value: float | None = None
    change: float | None = None
    if len(points) > 1:
        previous_date, previous_value = points[1]
        change = round(latest_value - previous_value, 8)

    return {
        "date": latest_date,
        "value": latest_value,
        "previous_date": previous_date,
        "previous_value": previous_value,
        "change": change,
    }


class FredMacroClient:
    """Fetch deterministic FRED snapshots with an explicit vintage pin."""

    def __init__(self, settings: Settings) -> None:
        self.api_key = settings.fred_api_key.strip()

    async def _fetch_series(
        self,
        *,
        client: httpx.AsyncClient,
        series_id: str,
        vintage_date: str,
    ) -> dict[str, Any] | None:
        response = await client.get(
            FRED_API_URL,
            params=fred_observation_params(
                series_id=series_id,
                vintage_date=vintage_date,
                api_key=self.api_key,
            ),
        )
        if response.status_code >= 400:
            raise FredMacroError(
                f"FRED series {series_id} returned HTTP {response.status_code}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise FredMacroError(
                f"FRED series {series_id} returned invalid JSON"
            ) from exc
        if not isinstance(payload, dict):
            raise FredMacroError(
                f"FRED series {series_id} returned unexpected JSON"
            )

        parsed = parse_fred_observations(payload.get("observations"))
        if parsed is None:
            return None

        return {
            "series_id": series_id,
            "label": FRED_SERIES_LABELS.get(series_id, series_id),
            **parsed,
            "source_url": f"https://fred.stlouisfed.org/series/{series_id}",
        }

    async def fetch_context(
        self,
        *,
        as_of_date: str,
        series_ids: list[str],
    ) -> dict[str, Any]:
        if not self.api_key:
            raise FredMacroError("FRED_API_KEY is not configured")

        vintage_date = resolve_fred_vintage_date(as_of_date)
        normalized_series = normalize_fred_series_ids(series_ids)
        semaphore = asyncio.Semaphore(FRED_MAX_CONCURRENCY)

        async with httpx.AsyncClient(
            timeout=FRED_REQUEST_TIMEOUT_SECONDS
        ) as client:
            async def fetch_one(series_id: str):
                async with semaphore:
                    return await self._fetch_series(
                        client=client,
                        series_id=series_id,
                        vintage_date=vintage_date,
                    )

            results = await asyncio.gather(
                *(fetch_one(series_id) for series_id in normalized_series),
                return_exceptions=True,
            )

        series: dict[str, Any] = {}
        errors: dict[str, str] = {}
        for series_id, result in zip(
            normalized_series,
            results,
            strict=True,
        ):
            if isinstance(result, Exception):
                errors[series_id] = type(result).__name__
                continue
            if result is None:
                errors[series_id] = "no_observations"
                continue
            series[series_id] = result

        return {
            "schema_version": FRED_SCHEMA_VERSION,
            "provider": "fred",
            "point_in_time": True,
            "requested_as_of_date": as_of_date,
            "vintage_date": vintage_date,
            "available": bool(series),
            "partial": bool(errors),
            "series_count": len(series),
            "series": series,
            "errors": errors,
        }
