from decimal import Decimal

from app.services.portfolio_heat import (
    build_portfolio_heat,
    project_portfolio_heat,
)


def test_portfolio_heat_uses_current_marks_and_persisted_stops() -> None:
    result = build_portfolio_heat(
        positions=[
            {
                "symbol": "BTC/USD",
                "quantity": "0.10",
                "stop_loss_price_usd": "90",
            },
            {
                "symbol": "ETH/USD",
                "quantity": "1",
                "stop_loss_price_usd": "45",
            },
        ],
        marks_by_symbol={
            "BTC/USD": Decimal("100"),
            "ETH/USD": Decimal("50"),
        },
        net_equity_usd=Decimal("200"),
    )

    assert result["status"] == "READY"
    assert result["stop_risk_usd"] == Decimal("6.00")
    assert result["portfolio_heat_pct"] == Decimal("3.00")
    assert result["authority"]["risk_guard_effect"] is False


def test_portfolio_heat_reports_partial_coverage_without_inventing_risk() -> None:
    result = build_portfolio_heat(
        positions=[
            {
                "symbol": "BTC/USD",
                "quantity": "0.10",
                "stop_loss_price_usd": None,
            },
            {
                "symbol": "ETH/USD",
                "quantity": "1",
                "stop_loss_price_usd": "45",
            },
        ],
        marks_by_symbol={"ETH/USD": Decimal("50")},
        net_equity_usd=Decimal("200"),
    )

    assert result["status"] == "PARTIAL"
    assert result["stop_risk_usd"] == Decimal("5")
    assert result["missing_stop_count"] == 1


def test_projected_heat_is_observational_math_only() -> None:
    result = project_portfolio_heat(
        current_stop_risk_usd=Decimal("6"),
        approved_notional_usd=Decimal("20"),
        stop_loss_pct=Decimal("0.02"),
        net_equity_usd=Decimal("200"),
    )

    assert result["incremental_stop_risk_usd"] == Decimal("0.40")
    assert result["projected_stop_risk_usd"] == Decimal("6.40")
    assert result["projected_portfolio_heat_pct"] == Decimal("3.200")


def test_projected_heat_reprices_existing_scale_in_stop() -> None:
    result = project_portfolio_heat(
        current_stop_risk_usd=Decimal("3"),
        approved_notional_usd=Decimal("20"),
        stop_loss_pct=Decimal("0.02"),
        net_equity_usd=Decimal("100"),
        current_position_quantity=Decimal("0.10"),
        current_position_mark_usd=Decimal("100"),
        current_position_stop_loss_usd=Decimal("95"),
    )

    assert result["current_position_stop_risk_usd"] == Decimal("0.50")
    assert result["projected_position_stop_risk_usd"] == Decimal("0.6000")
    assert result["incremental_stop_risk_usd"] == Decimal("0.1000")
    assert result["projected_stop_risk_usd"] == Decimal("3.1000")
    assert result["projected_portfolio_heat_pct"] == Decimal("3.1000")
