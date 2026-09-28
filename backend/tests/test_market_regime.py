from app.services.market_regime import (
    classify_point_in_time_regime,
)


def _snapshot(
    bias: str,
    *,
    close: str = "100",
    atr: str = "1",
) -> dict:
    return {
        "bias": bias,
        "close_price": close,
        "atr_14": atr,
        "volatility_20_pct": "0.5",
        "momentum_10_pct": "1.0",
    }


def test_regime_requires_point_in_time_trend_agreement() -> None:
    result = classify_point_in_time_regime(
        {
            60: _snapshot("bullish"),
            240: _snapshot("bullish"),
        }
    )

    assert result["regime"] == "trending_up"
    assert result["point_in_time_only"] is True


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
