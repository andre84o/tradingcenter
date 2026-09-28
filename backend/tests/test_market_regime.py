from decimal import Decimal

from app.services.market_regime import (
    MARKET_REGIME_VERSION,
    classify_point_in_time_regime,
)


def _snapshot(
    bias: str,
    *,
    close: str = "100",
    atr: str = "1",
    volatility: str = "0.5",
    momentum: str = "1.0",
) -> dict:
    return {
        "bias": bias,
        "close_price": close,
        "atr_14": atr,
        "volatility_20_pct": volatility,
        "momentum_10_pct": momentum,
    }


def test_regime_requires_point_in_time_trend_agreement() -> None:
    result = classify_point_in_time_regime(
        {
            60: _snapshot("bullish"),
            240: _snapshot("bullish"),
        }
    )

    assert result["version"] == MARKET_REGIME_VERSION
    assert result["regime"] == "trending_up"
    assert result["primary_regime"] == "trend_up"
    assert result["local_consensus"] == "bullish"
    assert result["macro_consensus"] == "bullish"
    assert result["trend_agreement"] is True
    assert result["point_in_time_only"] is True
    assert result["decision_effect"] == "metadata_only"


def test_regime_marks_neutral_local_and_macro_as_ranging() -> None:
    result = classify_point_in_time_regime(
        {
            60: _snapshot("neutral"),
            240: _snapshot("neutral"),
        }
    )

    assert result["regime"] == "ranging"


def test_regime_marks_conflicting_timeframes_as_mixed() -> None:
    result = classify_point_in_time_regime(
        {
            60: _snapshot("bullish"),
            240: _snapshot("bearish"),
        }
    )

    assert result["regime"] == "mixed"
    assert result["primary_regime"] == "transition"


def test_macro_consensus_uses_both_4h_and_1d() -> None:
    result = classify_point_in_time_regime(
        {
            60: _snapshot("bullish"),
            240: _snapshot("bullish"),
            1440: _snapshot("bearish"),
        }
    )

    assert result["macro_consensus"] == "mixed"
    assert result["regime"] == "mixed"
    assert result["primary_regime"] == "transition"
    assert result["macro_timeframes_used"] == [240, 1440]


def test_ranging_compression_becomes_low_volatility() -> None:
    result = classify_point_in_time_regime(
        {
            15: _snapshot(
                "neutral",
                volatility="0.10",
            ),
            60: _snapshot(
                "neutral",
                volatility="0.20",
            ),
            240: _snapshot(
                "neutral",
                volatility="1.20",
            ),
        }
    )

    assert result["regime"] == "ranging"
    assert result["volatility_state"] == "compressed"
    assert result["primary_regime"] == "low_volatility"
    assert Decimal(result["volatility_ratio"]) < Decimal("0.75")


def test_ranging_expansion_becomes_volatile() -> None:
    result = classify_point_in_time_regime(
        {
            15: _snapshot(
                "neutral",
                volatility="1.20",
            ),
            60: _snapshot(
                "neutral",
                volatility="0.80",
            ),
            240: _snapshot(
                "neutral",
                volatility="0.20",
            ),
        }
    )

    assert result["regime"] == "ranging"
    assert result["volatility_state"] == "expanded"
    assert result["primary_regime"] == "volatile"
    assert Decimal(result["volatility_ratio"]) > Decimal("1.35")


def test_trend_label_is_preserved_when_volatility_expands() -> None:
    result = classify_point_in_time_regime(
        {
            15: _snapshot(
                "bullish",
                volatility="1.20",
            ),
            60: _snapshot(
                "bullish",
                volatility="0.80",
            ),
            240: _snapshot(
                "bullish",
                volatility="0.20",
            ),
            1440: _snapshot(
                "bullish",
                volatility="0.10",
            ),
        }
    )

    assert result["regime"] == "trending_up"
    assert result["volatility_state"] == "expanded"
    assert result["primary_regime"] == "trend_up"


def test_missing_volatility_context_is_explicit() -> None:
    result = classify_point_in_time_regime(
        {
            60: {
                "bias": "neutral",
                "close_price": "100",
                "atr_14": "1",
            }
        }
    )

    assert result["volatility_state"] == "unknown"
    assert result["volatility_ratio"] is None
