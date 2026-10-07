from app.services.economic_surprise import (
    ECONOMIC_SURPRISE_VERSION,
    build_economic_surprise,
)


def test_economic_surprise_uses_actual_vs_consensus_magnitude() -> None:
    result = build_economic_surprise(
        actual=3.3,
        forecast=2.8,
        previous=3.0,
    )

    assert result["version"] == ECONOMIC_SURPRISE_VERSION
    assert result["status"] == "READY"
    assert result["signed_surprise"] == "0.16666667"
    assert result["surprise_magnitude"] == "0.16666667"
    assert result["directional_market_impact"] == "NOT_INFERRED"


def test_economic_surprise_preserves_negative_surprise_without_market_direction() -> None:
    result = build_economic_surprise(
        actual=175000,
        forecast=200000,
        previous=190000,
    )

    assert float(result["signed_surprise"]) < 0
    assert float(result["surprise_magnitude"]) > 0
    assert result["directional_market_impact"] == "NOT_INFERRED"


def test_economic_surprise_requires_actual_and_forecast() -> None:
    result = build_economic_surprise(
        actual=3.1,
        forecast=None,
        previous=3.0,
    )

    assert result["status"] == "UNAVAILABLE"
    assert result["surprise_magnitude"] is None
