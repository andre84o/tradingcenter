from __future__ import annotations

import asyncio
import html
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from xml.etree import ElementTree as ET

import httpx

from app.config import Settings
from app.services.economic_surprise import build_economic_surprise


class MarketEventFeedError(RuntimeError):
    pass


SOURCE_QUALITY = {
    "federal_reserve": "primary",
    "sec": "primary",
    "bls": "primary",
    "bea": "primary",
    "alpha_vantage": "high",
    "trading_economics": "high",
    "gdelt": "medium",
}

SOURCE_QUALITY_RANK = {
    "low": 0,
    "medium": 1,
    "high": 2,
    "primary": 3,
}

SEVERITY_RANK = {
    "low": 0,
    "medium": 1,
    "high": 2,
    "critical": 3,
}

CATEGORY_RANK = {
    "low_signal": 0,
    "market_industry": 1,
    "infrastructure": 2,
    "regulation": 3,
    "geopolitics": 4,
    "macro": 5,
}

CRITICAL_TERMS = (
    "nuclear",
    "invasion",
    "market closure",
    "market closed",
    "systemic default",
    "banking crisis",
    "stablecoin depeg",
    "exchange insolvency",
)

HIGH_TERMS = (
    "missile",
    "airstrike",
    "sanctions",
    "ceasefire collapsed",
    "emergency rate",
    "rate hike",
    "rate cut",
    "cyberattack",
    "exploit",
    "hack",
    "trading halt",
    "bankruptcy",
    "default",
    "etf approval",
    "etf rejection",
    "acquisition",
    "merger",
    "major contract",
    "material agreement",
)

GEOPOLITICAL_TERMS = (
    "war",
    "missile",
    "airstrike",
    "invasion",
    "ceasefire",
    "sanctions",
    "nuclear",
    "military",
    "geopolitical",
    "shipping disruption",
    "strait of hormuz",
    "red sea",
)

MACRO_TERMS = (
    "federal reserve",
    "fomc",
    "interest rate",
    "rate hike",
    "rate cut",
    "inflation",
    "cpi",
    "pce",
    "payroll",
    "nonfarm",
    "unemployment",
    "gdp",
    "recession",
    "treasury yield",
    "tariff",
    "trade war",
)

REGULATION_TERMS = (
    "sec",
    "cftc",
    "regulator",
    "regulation",
    "regulatory",
    "lawsuit",
    "court",
    "enforcement",
    "etf approval",
    "etf rejection",
    "securities law",
)

INFRASTRUCTURE_TERMS = (
    "hack",
    "exploit",
    "cyberattack",
    "outage",
    "depeg",
    "exchange halt",
    "trading halt",
    "bridge attack",
    "wallet breach",
)

MARKET_INDUSTRY_TERMS = (
    "contract",
    "deal",
    "acquisition",
    "merger",
    "earnings",
    "guidance",
    "bankruptcy",
    "default",
    "ipo",
    "buyback",
    "restructuring",
    "liquidity",
    "nasdaq",
    "s&p 500",
    "s&p500",
    "nvidia",
    "coinbase",
    "microstrategy",
)

BEARISH_TERMS = (
    "war",
    "invasion",
    "missile",
    "airstrike",
    "sanctions",
    "rate hike",
    "hot inflation",
    "inflation rises",
    "recession",
    "default",
    "bankruptcy",
    "hack",
    "exploit",
    "outage",
    "depeg",
    "rejection",
    "trading halt",
    "cyberattack",
)

BULLISH_TERMS = (
    "ceasefire",
    "rate cut",
    "inflation cools",
    "inflation falls",
    "approval",
    "adoption",
    "record inflow",
    "major contract",
    "material agreement",
)

CRYPTO_TERMS = (
    "bitcoin",
    "btc",
    "ethereum",
    "ether",
    "eth",
    "crypto",
    "cryptocurrency",
    "stablecoin",
    "coinbase",
    "blockchain",
)

SEC_MARKET_RELEVANCE_TERMS = (
    *CRYPTO_TERMS,
    "digital asset",
    "exchange-traded",
    "etf",
    "market structure",
    "broker-dealer",
    "clearing agency",
    "custody",
    "trading markets",
)

RISK_WIDE_CATEGORIES = {"macro", "geopolitics", "regulation"}
EVENT_FUTURE_TOLERANCE = timedelta(minutes=5)
GDELT_RETRY_DELAYS_SECONDS = (6.0,)


def _clean_text(value: Any) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _contains_any(text: str, terms: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(term in lowered for term in terms)


def _float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed != parsed or parsed in {float("inf"), float("-inf")}:
        return None
    return parsed


def _parse_event_time(value: Any) -> str | None:
    raw = _clean_text(value)
    if not raw:
        return None

    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        parsed = None

    if parsed is None:
        for fmt in ("%Y%m%dT%H%M%S", "%Y%m%d%H%M%S"):
            try:
                parsed = datetime.strptime(raw, fmt)
                parsed = parsed.replace(tzinfo=timezone.utc)
                break
            except ValueError:
                continue

    if parsed is None:
        try:
            parsed = parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()



def _event_time_datetime(value: Any) -> datetime | None:
    normalized = _parse_event_time(value)
    if normalized is None:
        return None
    return datetime.fromisoformat(normalized)


def filter_fresh_market_events(
    events: list[dict[str, Any]],
    *,
    max_age_hours: int,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    if max_age_hours <= 0:
        raise ValueError("max_age_hours must be positive")

    reference = (now or datetime.now(timezone.utc)).astimezone(
        timezone.utc
    )
    cutoff = reference - timedelta(hours=max_age_hours)
    future_limit = reference + EVENT_FUTURE_TOLERANCE

    fresh: list[dict[str, Any]] = []
    for event in events:
        if not isinstance(event, dict):
            continue

        if event.get("is_observation") is True:
            fresh.append(event)
            continue

        event_time = _event_time_datetime(event.get("event_time"))
        if event_time is None:
            continue
        if event_time < cutoff or event_time > future_limit:
            continue
        fresh.append(event)

    return fresh


def _symbol_scope(
    text: str,
    *,
    category: str,
    symbols: list[str],
) -> list[str]:
    if category in RISK_WIDE_CATEGORIES:
        return list(symbols)

    lowered = text.lower()
    selected: list[str] = []
    if any(term in lowered for term in ("bitcoin", "btc", "crypto", "cryptocurrency")):
        if "BTC/USD" in symbols:
            selected.append("BTC/USD")
    if any(term in lowered for term in ("ethereum", "ether", "eth", "crypto", "cryptocurrency")):
        if "ETH/USD" in symbols:
            selected.append("ETH/USD")

    return selected


def classify_market_event(
    *,
    headline: str,
    summary: str = "",
    source: str,
    symbols: list[str],
    sentiment_score: float | None = None,
) -> dict[str, Any]:
    text = f"{headline} {summary}".lower()

    if source in {"federal_reserve", "bls", "bea"}:
        category = "macro"
    elif source == "sec":
        category = "regulation"
    elif _contains_any(text, INFRASTRUCTURE_TERMS):
        category = "infrastructure"
    elif _contains_any(text, GEOPOLITICAL_TERMS):
        category = "geopolitics"
    elif _contains_any(text, REGULATION_TERMS):
        category = "regulation"
    elif _contains_any(text, MACRO_TERMS):
        category = "macro"
    elif _contains_any(text, MARKET_INDUSTRY_TERMS):
        category = "market_industry"
    else:
        category = "low_signal"

    if _contains_any(text, CRITICAL_TERMS):
        severity = "critical"
    elif _contains_any(text, HIGH_TERMS):
        severity = "high"
    elif category in {"macro", "geopolitics", "regulation", "infrastructure"}:
        severity = "medium"
    elif category == "market_industry":
        severity = "medium"
    else:
        severity = "low"

    if sentiment_score is not None and sentiment_score >= 0.15:
        impact = "bullish"
    elif sentiment_score is not None and sentiment_score <= -0.15:
        impact = "bearish"
    elif _contains_any(text, BEARISH_TERMS):
        impact = "bearish"
    elif _contains_any(text, BULLISH_TERMS):
        impact = "bullish"
    else:
        impact = "neutral"

    source_quality = SOURCE_QUALITY.get(source, "low")
    confidence = {
        "primary": 0.95,
        "high": 0.80,
        "medium": 0.65,
        "low": 0.45,
    }[source_quality]

    event_symbols = _symbol_scope(
        text,
        category=category,
        symbols=symbols,
    )

    return {
        "category": category,
        "severity": severity,
        "impact": impact,
        "confidence": confidence,
        "source_quality": source_quality,
        "symbols": event_symbols,
        "surprise": 0.0,
    }


def _headline_key(headline: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", " ", headline.lower())
    return re.sub(r"\s+", " ", normalized).strip()


def deduplicate_events(
    events: list[dict[str, Any]],
    *,
    limit: int = 20,
) -> list[dict[str, Any]]:
    selected: dict[str, dict[str, Any]] = {}

    for event in events:
        headline = _clean_text(event.get("headline"))
        if not headline:
            continue

        key = _headline_key(headline)
        if not key:
            continue

        current = selected.get(key)
        if current is None:
            selected[key] = event
            continue

        candidate_rank = (
            SOURCE_QUALITY_RANK.get(str(event.get("source_quality")), 0),
            SEVERITY_RANK.get(str(event.get("severity")), 0),
        )
        current_rank = (
            SOURCE_QUALITY_RANK.get(str(current.get("source_quality")), 0),
            SEVERITY_RANK.get(str(current.get("severity")), 0),
        )
        if candidate_rank > current_rank:
            selected[key] = event

    def sort_key(event: dict[str, Any]) -> tuple[int, int, int, str]:
        return (
            SEVERITY_RANK.get(str(event.get("severity")), 0),
            CATEGORY_RANK.get(str(event.get("category")), 0),
            SOURCE_QUALITY_RANK.get(str(event.get("source_quality")), 0),
            str(event.get("event_time") or ""),
        )

    return sorted(
        selected.values(),
        key=sort_key,
        reverse=True,
    )[:limit]


def infer_market_regime(events: list[dict[str, Any]]) -> str:
    signed_score = 0.0
    for event in events:
        severity = {
            "low": 0.25,
            "medium": 0.50,
            "high": 0.75,
            "critical": 1.00,
        }.get(str(event.get("severity")), 0.25)
        quality = {
            "low": 0.35,
            "medium": 0.65,
            "high": 0.90,
            "primary": 1.00,
        }.get(str(event.get("source_quality")), 0.35)
        direction = {
            "bullish": 1.0,
            "neutral": 0.0,
            "bearish": -1.0,
        }.get(str(event.get("impact")), 0.0)
        signed_score += severity * quality * direction

    if signed_score >= 0.75:
        return "risk_on"
    if signed_score <= -0.75:
        return "risk_off"
    return "neutral"


class MarketEventFeedClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def _get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 20.0,
        retry_statuses: set[int] | None = None,
        retry_delays: tuple[float, ...] = (),
    ) -> dict[str, Any]:
        statuses = retry_statuses or set()
        attempts = (0.0, *retry_delays)
        response: httpx.Response | None = None

        for attempt, delay in enumerate(attempts):
            if delay > 0:
                await asyncio.sleep(delay)

            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.get(
                    url,
                    params=params,
                    headers=headers,
                )

            if response.status_code < 400:
                break
            if (
                response.status_code in statuses
                and attempt < len(attempts) - 1
            ):
                continue
            raise MarketEventFeedError(
                f"HTTP {response.status_code} from market-event source"
            )

        if response is None:
            raise MarketEventFeedError(
                "Market-event source returned no response"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise MarketEventFeedError(
                "Market-event source returned invalid JSON"
            ) from exc

        if not isinstance(payload, dict):
            raise MarketEventFeedError(
                "Market-event source returned unexpected JSON"
            )
        return payload

    async def _get_json_list(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        timeout: float = 20.0,
    ) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url, params=params)

        if response.status_code >= 400:
            raise MarketEventFeedError(
                f"HTTP {response.status_code} from market-event source"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise MarketEventFeedError(
                "Market-event source returned invalid JSON"
            ) from exc
        if not isinstance(payload, list):
            raise MarketEventFeedError(
                "Market-event source returned unexpected JSON"
            )
        return [
            dict(item)
            for item in payload
            if isinstance(item, dict)
        ]

    async def _post_json(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                url,
                json=json_body,
                headers={"Content-Type": "application/json"},
            )

        if response.status_code >= 400:
            raise MarketEventFeedError(
                f"HTTP {response.status_code} from market-event source"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise MarketEventFeedError(
                "Market-event source returned invalid JSON"
            ) from exc
        if not isinstance(payload, dict):
            raise MarketEventFeedError(
                "Market-event source returned unexpected JSON"
            )
        return payload

    async def _get_text(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float = 20.0,
    ) -> str:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
        ) as client:
            response = await client.get(url, headers=headers)

        if response.status_code >= 400:
            raise MarketEventFeedError(
                f"HTTP {response.status_code} from market-event source"
            )
        return response.text

    def _build_event(
        self,
        *,
        source: str,
        headline: str,
        summary: str = "",
        url: str | None = None,
        event_time: Any = None,
        symbols: list[str],
        sentiment_score: float | None = None,
        surprise: float | None = None,
    ) -> dict[str, Any]:
        headline = _clean_text(headline)[:400]
        summary = _clean_text(summary)[:1200]
        classified = classify_market_event(
            headline=headline,
            summary=summary,
            source=source,
            symbols=symbols,
            sentiment_score=sentiment_score,
        )
        if surprise is not None:
            classified["surprise"] = max(0.0, min(1.0, float(surprise)))

        return {
            "headline": headline,
            "summary": summary,
            "source": source,
            "url": _clean_text(url) or None,
            "event_time": _parse_event_time(event_time),
            **classified,
        }

    async def _fetch_alpha_vantage(
        self,
        *,
        symbols: list[str],
    ) -> list[dict[str, Any]]:
        if not self.settings.alpha_vantage_news_enabled:
            return []
        if not self.settings.alpha_vantage_api_key:
            return []

        payload = await self._get_json(
            "https://www.alphavantage.co/query",
            params={
                "function": "NEWS_SENTIMENT",
                "sort": "LATEST",
                "limit": "50",
                "apikey": self.settings.alpha_vantage_api_key,
            },
        )
        if payload.get("Note") or payload.get("Information"):
            raise MarketEventFeedError(
                "Alpha Vantage rate limit or service message returned"
            )

        events: list[dict[str, Any]] = []
        for item in payload.get("feed") or []:
            if not isinstance(item, dict):
                continue
            try:
                sentiment = float(item.get("overall_sentiment_score"))
            except (TypeError, ValueError):
                sentiment = None
            event = self._build_event(
                source="alpha_vantage",
                headline=str(item.get("title") or ""),
                summary=str(item.get("summary") or ""),
                url=item.get("url"),
                event_time=item.get("time_published"),
                symbols=symbols,
                sentiment_score=sentiment,
            )
            if (
                event["category"] != "low_signal"
                or _contains_any(
                    f"{event['headline']} {event['summary']}",
                    CRYPTO_TERMS,
                )
            ):
                events.append(event)
        return events

    async def _fetch_gdelt(
        self,
        *,
        symbols: list[str],
    ) -> list[dict[str, Any]]:
        payload = await self._get_json(
            "https://api.gdeltproject.org/api/v2/doc/doc",
            params={
                "query": (
                    '("war" OR "military strike" OR sanctions OR ceasefire '
                    'OR tariff OR "trade war" OR "shipping disruption" '
                    'OR "energy supply" OR "cyber attack")'
                ),
                "mode": "artlist",
                "format": "json",
                "sort": "datedesc",
                "timespan": "1h",
                "maxrecords": "50",
            },
            retry_statuses={429},
            retry_delays=GDELT_RETRY_DELAYS_SECONDS,
        )

        events: list[dict[str, Any]] = []
        for item in payload.get("articles") or []:
            if not isinstance(item, dict):
                continue
            event = self._build_event(
                source="gdelt",
                headline=str(item.get("title") or ""),
                summary="",
                url=item.get("url"),
                event_time=item.get("seendate"),
                symbols=symbols,
            )
            if event["category"] != "low_signal":
                events.append(event)
        return events

    async def _fetch_trading_economics_calendar(
        self,
        *,
        symbols: list[str],
    ) -> list[dict[str, Any]]:
        if not self.settings.trading_economics_calendar_enabled:
            return []
        if not self.settings.trading_economics_api_key.strip():
            return []

        now = datetime.now(timezone.utc)
        start = (
            now - timedelta(
                hours=self.settings.market_event_max_age_hours
            )
        ).date().isoformat()
        end = now.date().isoformat()
        payload = await self._get_json_list(
            (
                "https://api.tradingeconomics.com/calendar/country/"
                f"united%20states/{start}/{end}"
            ),
            params={
                "c": self.settings.trading_economics_api_key,
                "values": "true",
                "f": "json",
            },
        )

        events: list[dict[str, Any]] = []
        for item in payload:
            actual = _float_or_none(item.get("ActualValue"))
            forecast = _float_or_none(item.get("ForecastValue"))
            previous = _float_or_none(item.get("PreviousValue"))
            surprise = build_economic_surprise(
                actual=actual,
                forecast=forecast,
                previous=previous,
            )
            if surprise["status"] != "READY":
                continue

            try:
                importance = int(item.get("Importance") or 1)
            except (TypeError, ValueError):
                importance = 1
            if importance < 2:
                continue

            event_name = _clean_text(
                item.get("Event")
                or item.get("Category")
                or "Economic release"
            )
            country = _clean_text(item.get("Country")) or "United States"
            actual_text = _clean_text(item.get("Actual"))
            forecast_text = _clean_text(item.get("Forecast"))
            previous_text = _clean_text(item.get("Previous"))
            headline = (
                f"{country} {event_name}: "
                f"{actual_text or actual} vs "
                f"{forecast_text or forecast} forecast"
            )
            summary = (
                f"Previous: {previous_text or previous}. "
                "Consensus surprise magnitude is normalized "
                "deterministically; directional market impact is not inferred."
            )
            event = self._build_event(
                source="trading_economics",
                headline=headline,
                summary=summary,
                url=item.get("SourceURL"),
                event_time=item.get("Date"),
                symbols=symbols,
                surprise=float(surprise["surprise_magnitude"]),
            )
            event["category"] = "macro"
            event["severity"] = {
                1: "low",
                2: "medium",
                3: "high",
            }.get(importance, "medium")
            event["impact"] = "neutral"
            event["source_quality"] = "high"
            event["confidence"] = 0.80
            event["symbols"] = list(symbols)
            event["economic_release"] = {
                "calendar_id": _clean_text(item.get("CalendarId")) or None,
                "country": country,
                "category": _clean_text(item.get("Category")) or None,
                "event": event_name,
                "reference": _clean_text(item.get("Reference")) or None,
                "importance": importance,
                "actual": actual_text or None,
                "forecast": forecast_text or None,
                "previous": previous_text or None,
                "ticker": _clean_text(item.get("Ticker")) or None,
                "surprise": surprise,
            }
            events.append(event)
        return events

    async def _fetch_federal_reserve(
        self,
        *,
        symbols: list[str],
    ) -> list[dict[str, Any]]:
        xml_text = await self._get_text(
            "https://www.federalreserve.gov/feeds/press_monetary.xml",
        )
        root = ET.fromstring(xml_text)
        events: list[dict[str, Any]] = []
        for item in root.findall(".//item")[:20]:
            event = self._build_event(
                source="federal_reserve",
                headline=item.findtext("title") or "",
                summary=item.findtext("description") or "",
                url=item.findtext("link"),
                event_time=item.findtext("pubDate"),
                symbols=symbols,
            )
            events.append(event)
        return events

    async def _fetch_sec(
        self,
        *,
        symbols: list[str],
    ) -> list[dict[str, Any]]:
        if not self.settings.sec_user_agent:
            raise MarketEventFeedError(
                "SEC_USER_AGENT must identify the application and contact"
            )

        xml_text = await self._get_text(
            "https://www.sec.gov/news/pressreleases.rss",
            headers={"User-Agent": self.settings.sec_user_agent},
        )
        root = ET.fromstring(xml_text)
        events: list[dict[str, Any]] = []
        for item in root.findall(".//item")[:20]:
            headline = item.findtext("title") or ""
            summary = item.findtext("description") or ""
            if not _contains_any(
                f"{headline} {summary}",
                SEC_MARKET_RELEVANCE_TERMS,
            ):
                continue
            event = self._build_event(
                source="sec",
                headline=headline,
                summary=summary,
                url=item.findtext("link"),
                event_time=item.findtext("pubDate"),
                symbols=symbols,
            )
            events.append(event)
        return events

    async def _fetch_bls(
        self,
        *,
        symbols: list[str],
    ) -> list[dict[str, Any]]:
        if not self.settings.bls_api_key:
            return []

        now = datetime.now(timezone.utc)
        series_names = {
            "CUSR0000SA0": "CPI all items, seasonally adjusted",
            "LNS14000000": "Unemployment rate",
            "CES0000000001": "Total nonfarm payroll employment",
        }
        payload = await self._post_json(
            "https://api.bls.gov/publicAPI/v2/timeseries/data/",
            json_body={
                "seriesid": list(series_names),
                "startyear": str(now.year - 1),
                "endyear": str(now.year),
                "registrationkey": self.settings.bls_api_key,
            },
        )

        if payload.get("status") != "REQUEST_SUCCEEDED":
            raise MarketEventFeedError("BLS API request did not succeed")

        events: list[dict[str, Any]] = []
        results = payload.get("Results")
        series_list = results.get("series") if isinstance(results, dict) else []
        for series in series_list or []:
            if not isinstance(series, dict):
                continue
            series_id = str(series.get("seriesID") or "")
            data = [
                row
                for row in (series.get("data") or [])
                if isinstance(row, dict)
                and str(row.get("period") or "").startswith("M")
                and row.get("period") != "M13"
            ]
            if not data:
                continue
            latest = data[0]
            prior = data[1] if len(data) > 1 else None
            label = series_names.get(series_id, series_id)
            period = (
                f"{latest.get('periodName') or latest.get('period')} "
                f"{latest.get('year') or ''}"
            ).strip()
            summary = f"Latest published value: {latest.get('value')}."
            if prior:
                summary += (
                    f" Previous published value: {prior.get('value')} "
                    f"({prior.get('periodName') or prior.get('period')} "
                    f"{prior.get('year') or ''})."
                )
            event = self._build_event(
                source="bls",
                headline=f"BLS {label}: {latest.get('value')} ({period})",
                summary=summary,
                url="https://www.bls.gov/developers/",
                event_time=None,
                symbols=symbols,
            )
            event["severity"] = "low"
            event["impact"] = "neutral"
            event["surprise"] = 0.0
            event["is_observation"] = True
            events.append(event)
        return events

    async def _fetch_bea_table(
        self,
        *,
        table_name: str,
        year: int,
    ) -> list[dict[str, Any]]:
        return (
            await self._get_json(
                "https://apps.bea.gov/api/data",
                params={
                    "UserID": self.settings.bea_api_key,
                    "Method": "GetData",
                    "DatasetName": "NIPA",
                    "TableName": table_name,
                    "Frequency": "Q",
                    "Year": str(year),
                    "ResultFormat": "JSON",
                },
            )
        ).get("BEAAPI", {}).get("Results", {}).get("Data", []) or []

    async def _fetch_bea(
        self,
        *,
        symbols: list[str],
    ) -> list[dict[str, Any]]:
        if not self.settings.bea_api_key:
            return []

        year = datetime.now(timezone.utc).year
        gdp_rows, pce_rows = await asyncio.gather(
            self._fetch_bea_table(table_name="T10101", year=year),
            self._fetch_bea_table(table_name="T20304", year=year),
        )

        specs = [
            ("Gross domestic product", gdp_rows),
            ("PCE price index", pce_rows),
        ]
        events: list[dict[str, Any]] = []
        for label, rows in specs:
            line_one = [
                row
                for row in rows
                if isinstance(row, dict)
                and str(row.get("LineNumber") or "") == "1"
            ]
            if not line_one:
                continue
            latest = sorted(
                line_one,
                key=lambda row: str(row.get("TimePeriod") or ""),
                reverse=True,
            )[0]
            value = _clean_text(latest.get("DataValue"))
            period = _clean_text(latest.get("TimePeriod"))
            event = self._build_event(
                source="bea",
                headline=f"BEA {label}: {value} ({period})",
                summary=_clean_text(latest.get("LineDescription")),
                url="https://apps.bea.gov/api/",
                event_time=None,
                symbols=symbols,
            )
            event["severity"] = "low"
            event["impact"] = "neutral"
            event["surprise"] = 0.0
            event["is_observation"] = True
            events.append(event)
        return events

    async def fetch_news_payload(
        self,
        *,
        symbols: list[str],
    ) -> dict[str, Any]:
        fetchers = [
            (
                "federal_reserve",
                self._fetch_federal_reserve(symbols=symbols),
            ),
            ("sec", self._fetch_sec(symbols=symbols)),
            ("bls", self._fetch_bls(symbols=symbols)),
            ("bea", self._fetch_bea(symbols=symbols)),
        ]
        if self.settings.trading_economics_calendar_enabled:
            fetchers.insert(
                0,
                (
                    "trading_economics",
                    self._fetch_trading_economics_calendar(
                        symbols=symbols
                    ),
                ),
            )
        if self.settings.gdelt_news_enabled:
            fetchers.insert(
                0,
                (
                    "gdelt",
                    self._fetch_gdelt(symbols=symbols),
                ),
            )
        if self.settings.alpha_vantage_news_enabled:
            fetchers.insert(
                0,
                (
                    "alpha_vantage",
                    self._fetch_alpha_vantage(symbols=symbols),
                ),
            )

        results = await asyncio.gather(
            *(coroutine for _, coroutine in fetchers),
            return_exceptions=True,
        )

        source_status: dict[str, Any] = {}
        all_events: list[dict[str, Any]] = []
        for (source, _), result in zip(fetchers, results, strict=True):
            if isinstance(result, Exception):
                source_status[source] = {
                    "ok": False,
                    "events": 0,
                    "raw_events": 0,
                    "stale_events": 0,
                    "error": type(result).__name__,
                }
                continue

            fresh_events = filter_fresh_market_events(
                result,
                max_age_hours=self.settings.market_event_max_age_hours,
            )
            source_status[source] = {
                "ok": True,
                "events": len(fresh_events),
                "raw_events": len(result),
                "stale_events": len(result) - len(fresh_events),
            }
            all_events.extend(fresh_events)

        events = deduplicate_events(all_events, limit=20)
        ok_sources = [
            source
            for source, status in source_status.items()
            if status["ok"]
        ]
        failed_sources = [
            source
            for source, status in source_status.items()
            if not status["ok"]
        ]

        summary = (
            f"{len(events)} deduplicated market events from "
            f"{len(ok_sources)} available sources."
        )
        if failed_sources:
            summary += (
                " Unavailable sources: "
                + ", ".join(failed_sources)
                + "."
            )

        return {
            "market_regime": infer_market_regime(events),
            "summary": summary,
            "events": events,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_status": source_status,
            "source_urls": list(
                dict.fromkeys(
                    str(event["url"])
                    for event in events
                    if event.get("url")
                )
            ),
        }
