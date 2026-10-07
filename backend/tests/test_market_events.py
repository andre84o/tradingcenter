import asyncio
from datetime import datetime, timedelta, timezone

from app.config import Settings
from app.services.market_events import (
    GDELT_RETRY_DELAYS_SECONDS,
    MarketEventFeedClient,
    classify_market_event,
    deduplicate_events,
    filter_fresh_market_events,
    infer_market_regime,
)


def test_geopolitical_escalation_is_market_wide_and_bearish() -> None:
    event = classify_market_event(
        headline="Missile strike expands regional war",
        summary="New sanctions are also announced.",
        source="gdelt",
        symbols=["BTC/USD", "ETH/USD"],
    )

    assert event["category"] == "geopolitics"
    assert event["severity"] == "high"
    assert event["impact"] == "bearish"
    assert event["symbols"] == ["BTC/USD", "ETH/USD"]


def test_primary_source_wins_exact_headline_deduplication() -> None:
    events = [
        {
            "headline": "Federal Reserve announces rate decision",
            "severity": "high",
            "category": "macro",
            "source_quality": "medium",
            "impact": "neutral",
            "event_time": "2026-09-28T10:00:00+00:00",
        },
        {
            "headline": "Federal Reserve announces rate decision",
            "severity": "high",
            "category": "macro",
            "source_quality": "primary",
            "impact": "neutral",
            "event_time": "2026-09-28T10:00:00+00:00",
        },
    ]

    deduped = deduplicate_events(events)

    assert len(deduped) == 1
    assert deduped[0]["source_quality"] == "primary"


def test_market_regime_uses_direction_and_event_weight() -> None:
    events = [
        {
            "severity": "critical",
            "source_quality": "primary",
            "impact": "bearish",
        },
        {
            "severity": "low",
            "source_quality": "medium",
            "impact": "bullish",
        },
    ]

    assert infer_market_regime(events) == "risk_off"


def test_alpha_vantage_sentiment_can_set_direction() -> None:
    event = classify_market_event(
        headline="Technology shares rally after earnings",
        summary="Nasdaq companies report results.",
        source="alpha_vantage",
        symbols=["BTC/USD", "ETH/USD"],
        sentiment_score=0.35,
    )

    assert event["category"] == "market_industry"
    assert event["impact"] == "bullish"
    assert event["source_quality"] == "high"


def test_official_macro_sources_are_primary() -> None:
    event = classify_market_event(
        headline="BLS CPI all items: 321.5",
        source="bls",
        symbols=["BTC/USD", "ETH/USD"],
    )

    assert event["category"] == "macro"
    assert event["source_quality"] == "primary"
    assert event["symbols"] == ["BTC/USD", "ETH/USD"]


def test_feed_client_keeps_credentials_in_settings_only() -> None:
    settings = Settings(
        bea_api_key="bea-secret",
        bls_api_key="bls-secret",
        alpha_vantage_api_key="alpha-secret",
    )

    client = MarketEventFeedClient(settings)

    assert client.settings.bea_api_key == "bea-secret"
    assert client.settings.bls_api_key == "bls-secret"
    assert client.settings.alpha_vantage_api_key == "alpha-secret"



def test_freshness_filter_drops_stale_and_untimed_directional_events() -> None:
    now = datetime(2026, 10, 6, 12, 0, tzinfo=timezone.utc)
    events = [
        {
            "headline": "Fresh",
            "event_time": (now - timedelta(hours=2)).isoformat(),
            "impact": "bullish",
        },
        {
            "headline": "Stale",
            "event_time": (now - timedelta(hours=30)).isoformat(),
            "impact": "bearish",
        },
        {
            "headline": "Untimed",
            "event_time": None,
            "impact": "bullish",
        },
        {
            "headline": "Observation",
            "event_time": None,
            "impact": "neutral",
            "is_observation": True,
        },
    ]

    fresh = filter_fresh_market_events(
        events,
        max_age_hours=24,
        now=now,
    )

    assert [item["headline"] for item in fresh] == [
        "Fresh",
        "Observation",
    ]


def test_freshness_filter_rejects_implausible_future_event() -> None:
    now = datetime(2026, 10, 6, 12, 0, tzinfo=timezone.utc)

    fresh = filter_fresh_market_events(
        [
            {
                "headline": "Future",
                "event_time": (now + timedelta(minutes=10)).isoformat(),
                "impact": "bullish",
            }
        ],
        max_age_hours=24,
        now=now,
    )

    assert fresh == []


def test_get_json_retries_bounded_429(monkeypatch) -> None:
    statuses = [429, 429, 200]
    calls = 0

    class FakeResponse:
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code

        def json(self):
            return {"articles": []}

    class FakeClient:
        def __init__(self, *, timeout: float) -> None:
            self.timeout = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def get(self, url, *, params=None, headers=None):
            nonlocal calls
            calls += 1
            return FakeResponse(statuses.pop(0))

    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(
        "app.services.market_events.httpx.AsyncClient",
        FakeClient,
    )
    monkeypatch.setattr(
        "app.services.market_events.asyncio.sleep",
        no_sleep,
    )

    client = MarketEventFeedClient(Settings())
    payload = asyncio.run(
        client._get_json(
            "https://example.test",
            retry_statuses={429},
            retry_delays=(1.0, 3.0),
        )
    )

    assert payload == {"articles": []}
    assert calls == 3



def test_alpha_vantage_news_flag_skips_premium_endpoint(monkeypatch) -> None:
    settings = Settings(
        alpha_vantage_api_key="configured-key",
        alpha_vantage_news_enabled=False,
    )
    client = MarketEventFeedClient(settings)

    async def fail_get_json(*args, **kwargs):
        raise AssertionError(
            "Alpha Vantage premium endpoint must not be called while disabled"
        )

    monkeypatch.setattr(client, "_get_json", fail_get_json)

    events = asyncio.run(
        client._fetch_alpha_vantage(
            symbols=["BTC/USD", "ETH/USD"],
        )
    )

    assert events == []


def test_gdelt_retry_respects_five_second_provider_limit() -> None:
    assert GDELT_RETRY_DELAYS_SECONDS == (6.0,)



def test_fetch_news_payload_skips_disabled_gdelt(monkeypatch) -> None:
    settings = Settings(gdelt_news_enabled=False)
    client = MarketEventFeedClient(settings)

    async def fail_gdelt(*args, **kwargs):
        raise AssertionError(
            "GDELT must not be called while GDELT_NEWS_ENABLED=false"
        )

    async def empty_source(*args, **kwargs):
        return []

    monkeypatch.setattr(client, "_fetch_gdelt", fail_gdelt)
    monkeypatch.setattr(client, "_fetch_federal_reserve", empty_source)
    monkeypatch.setattr(client, "_fetch_sec", empty_source)
    monkeypatch.setattr(client, "_fetch_bls", empty_source)
    monkeypatch.setattr(client, "_fetch_bea", empty_source)

    payload = asyncio.run(
        client.fetch_news_payload(
            symbols=["BTC/USD", "ETH/USD"],
        )
    )

    assert "gdelt" not in payload["source_status"]


def test_trading_economics_calendar_builds_consensus_surprise(monkeypatch) -> None:
    settings = Settings(
        trading_economics_api_key="test-key",
        trading_economics_calendar_enabled=True,
    )
    client = MarketEventFeedClient(settings)

    async def fake_get_json_list(*args, **kwargs):
        return [
            {
                "CalendarId": "123",
                "Date": datetime.now(timezone.utc).isoformat(),
                "Country": "United States",
                "Category": "Inflation Rate",
                "Event": "CPI YoY",
                "Reference": "Sep",
                "SourceURL": "https://www.bls.gov/cpi/",
                "Actual": "3.3%",
                "Previous": "3.0%",
                "Forecast": "2.8%",
                "ActualValue": 3.3,
                "PreviousValue": 3.0,
                "ForecastValue": 2.8,
                "Importance": 3,
                "Ticker": "CPI YOY",
            },
            {
                "CalendarId": "low",
                "Date": datetime.now(timezone.utc).isoformat(),
                "Country": "United States",
                "Category": "Low importance",
                "Event": "Low importance",
                "Actual": "1",
                "Previous": "1",
                "Forecast": "1",
                "ActualValue": 1,
                "PreviousValue": 1,
                "ForecastValue": 1,
                "Importance": 1,
            },
        ]

    monkeypatch.setattr(client, "_get_json_list", fake_get_json_list)

    events = asyncio.run(
        client._fetch_trading_economics_calendar(
            symbols=["BTC/USD", "ETH/USD"],
        )
    )

    assert len(events) == 1
    event = events[0]
    assert event["source"] == "trading_economics"
    assert event["category"] == "macro"
    assert event["severity"] == "high"
    assert event["impact"] == "neutral"
    assert event["symbols"] == ["BTC/USD", "ETH/USD"]
    assert event["surprise"] > 0
    assert event["economic_release"]["surprise"]["status"] == "READY"
    assert event["economic_release"]["surprise"][
        "directional_market_impact"
    ] == "NOT_INFERRED"


def test_fetch_news_payload_skips_disabled_economic_calendar(monkeypatch) -> None:
    settings = Settings(trading_economics_calendar_enabled=False)
    client = MarketEventFeedClient(settings)

    async def fail_calendar(*args, **kwargs):
        raise AssertionError(
            "Economic calendar must not run while disabled"
        )

    async def empty_source(*args, **kwargs):
        return []

    monkeypatch.setattr(
        client,
        "_fetch_trading_economics_calendar",
        fail_calendar,
    )
    monkeypatch.setattr(client, "_fetch_federal_reserve", empty_source)
    monkeypatch.setattr(client, "_fetch_sec", empty_source)
    monkeypatch.setattr(client, "_fetch_bls", empty_source)
    monkeypatch.setattr(client, "_fetch_bea", empty_source)

    payload = asyncio.run(
        client.fetch_news_payload(
            symbols=["BTC/USD", "ETH/USD"],
        )
    )

    assert "trading_economics" not in payload["source_status"]



def test_get_text_follows_redirects(monkeypatch) -> None:
    observed = {}

    class FakeResponse:
        status_code = 200
        text = "<rss><channel /></rss>"

    class FakeClient:
        def __init__(
            self,
            *,
            timeout: float,
            follow_redirects: bool,
        ) -> None:
            observed["timeout"] = timeout
            observed["follow_redirects"] = follow_redirects

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def get(self, url, *, headers=None):
            observed["url"] = url
            return FakeResponse()

    monkeypatch.setattr(
        "app.services.market_events.httpx.AsyncClient",
        FakeClient,
    )

    client = MarketEventFeedClient(Settings())
    text = asyncio.run(
        client._get_text("https://example.test/redirecting-feed")
    )

    assert text == "<rss><channel /></rss>"
    assert observed["follow_redirects"] is True


def test_sec_uses_canonical_press_release_rss(monkeypatch) -> None:
    settings = Settings(
        sec_user_agent="TradingCenter/1.0 contact=test@example.com"
    )
    client = MarketEventFeedClient(settings)
    observed = {}

    async def fake_get_text(url, *, headers=None, timeout=20.0):
        observed["url"] = url
        observed["headers"] = headers
        return "<rss><channel /></rss>"

    monkeypatch.setattr(client, "_get_text", fake_get_text)

    events = asyncio.run(
        client._fetch_sec(
            symbols=["BTC/USD", "ETH/USD"],
        )
    )

    assert events == []
    assert observed["url"] == (
        "https://www.sec.gov/news/pressreleases.rss"
    )
    assert observed["headers"]["User-Agent"] == settings.sec_user_agent
