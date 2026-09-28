from app.config import Settings
from app.services.market_events import (
    MarketEventFeedClient,
    classify_market_event,
    deduplicate_events,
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
