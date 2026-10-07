from decimal import Decimal

from app.services.execution_impact_calibration import (
    DepthImpactEstimate,
    estimate_depth_impact,
    implied_slippage_bps,
    summarize_impact_estimates,
)


def test_buy_walks_asks_and_calculates_vwap_impact() -> None:
    estimate = estimate_depth_impact(
        side="buy",
        quantity="2",
        bids=[{"price": "99", "volume": "10"}],
        asks=[
            {"price": "100", "volume": "1"},
            {"price": "101", "volume": "2"},
        ],
        source="kraken_order_book",
    )

    assert estimate.filled_quantity == Decimal("2")
    assert estimate.vwap_price == Decimal("100.5")
    assert estimate.impact_bps == Decimal("50.000")
    assert estimate.full_fill_available is True


def test_sell_accepts_okx_level_shape() -> None:
    estimate = estimate_depth_impact(
        side="sell",
        quantity="2",
        bids=[
            ["100", "1"],
            ["99", "2"],
        ],
        asks=[["101", "10"]],
        source="okx_books5",
    )

    assert estimate.vwap_price == Decimal("99.5")
    assert estimate.impact_bps == Decimal("50.000")
    assert estimate.full_fill_available is True


def test_depth_estimate_marks_partial_fill() -> None:
    estimate = estimate_depth_impact(
        side="buy",
        quantity="3",
        bids=[["99", "1"]],
        asks=[["100", "1"]],
        source="okx_books5",
    )

    assert estimate.filled_quantity == Decimal("1")
    assert estimate.fill_rate_pct == (
        Decimal("1")
        / Decimal("3")
        * Decimal("100")
    )
    assert estimate.full_fill_available is False


def test_implied_paper_slippage_reconstructs_quote_reference() -> None:
    assert implied_slippage_bps(
        side="buy",
        fill_price="100.05",
        quantity="1",
        slippage_cost="0.05",
    ) == Decimal("5")
    assert implied_slippage_bps(
        side="sell",
        fill_price="99.95",
        quantity="1",
        slippage_cost="0.05",
    ) == Decimal("5")


def test_summary_is_descriptive_only() -> None:
    rows = [
        DepthImpactEstimate(
            source="source",
            side="buy",
            requested_quantity=Decimal("1"),
            filled_quantity=Decimal("1"),
            fill_rate_pct=Decimal("100"),
            best_price=Decimal("100"),
            vwap_price=Decimal("100.01"),
            impact_bps=Decimal("1"),
            captured_depth_quote=Decimal("100"),
            full_fill_available=True,
        ),
        DepthImpactEstimate(
            source="source",
            side="buy",
            requested_quantity=Decimal("2"),
            filled_quantity=Decimal("1"),
            fill_rate_pct=Decimal("50"),
            best_price=Decimal("100"),
            vwap_price=Decimal("100.10"),
            impact_bps=Decimal("10"),
            captured_depth_quote=Decimal("100"),
            full_fill_available=False,
        ),
    ]

    summary = summarize_impact_estimates(
        rows,
        configured_slippage_bps="5",
    )

    assert summary["sample_count"] == 2
    assert summary["full_fill_count"] == 1
    assert summary["partial_fill_count"] == 1
    assert summary["impact_bps_p50"] == Decimal("1")
    assert summary["impact_bps_p90"] == Decimal("10")
    assert summary["execution_authority"] is False


def test_zero_size_top_level_is_not_used_as_best_price() -> None:
    estimate = estimate_depth_impact(
        side="buy",
        quantity="1",
        bids=[["99", "1"]],
        asks=[
            ["100", "0"],
            ["101", "1"],
        ],
        source="source",
    )

    assert estimate.best_price == Decimal("101")
    assert estimate.impact_bps == Decimal("0")
