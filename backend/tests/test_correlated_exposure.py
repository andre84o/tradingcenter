from decimal import Decimal

from app.services.correlated_exposure import (
    build_correlated_exposure_context,
)


def _series(values: list[str]) -> list[dict]:
    return [
        {
            "open_time": f"2026-01-{index + 1:02d}T00:00:00+00:00",
            "close": value,
        }
        for index, value in enumerate(values)
    ]


def test_correlated_exposure_detects_highly_correlated_cluster() -> None:
    btc = [str(100 + index * 2) for index in range(20)]
    eth = [str(50 + index) for index in range(20)]

    result = build_correlated_exposure_context(
        exposures_by_symbol={
            "BTC/USD": Decimal("300"),
            "ETH/USD": Decimal("200"),
        },
        price_series_by_symbol={
            "BTC/USD": _series(btc),
            "ETH/USD": _series(eth),
        },
    )

    assert result["status"] == "READY"
    assert result["valid_pair_count"] == 1
    assert result["largest_correlated_cluster"] == [
        "BTC/USD",
        "ETH/USD",
    ]
    assert Decimal(
        result["effective_correlated_exposure_usd"]
    ) > Decimal(result["raw_total_exposure_usd"])
    assert result["authority"]["risk_guard_effect"] is False


def test_correlated_exposure_is_observational_with_one_symbol() -> None:
    result = build_correlated_exposure_context(
        exposures_by_symbol={"BTC/USD": Decimal("300")},
        price_series_by_symbol={"BTC/USD": _series(["100", "101"])},
    )

    assert result["status"] == "INSUFFICIENT_SYMBOLS"
    assert result["effective_correlated_exposure_usd"] == "300.00000000"
