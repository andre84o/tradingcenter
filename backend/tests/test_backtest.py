from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services.backtest import run_backtest


def _candles(count: int = 120) -> list[dict[str, str | int]]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows: list[dict[str, str | int]] = []
    for index in range(count):
        price = Decimal("100") + Decimal(index) * Decimal("0.5")
        rows.append(
            {
                "open_time": (
                    start + timedelta(minutes=15 * index)
                ).isoformat(),
                "open": str(price),
                "high": str(price + Decimal("0.8")),
                "low": str(price - Decimal("0.4")),
                "close": str(price + Decimal("0.4")),
                "vwap": str(price + Decimal("0.2")),
                "volume_base": str(100 + index),
                "trade_count": 100 + index,
            }
        )
    return rows


def _genome() -> dict:
    return {
        "trading_style": "day",
        "entry_threshold": 0.10,
        "exit_threshold": 0.10,
        "min_confidence": 0.10,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.25,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 4.0,
        "max_drawdown_pct": 0.50,
        "cooldown_minutes": 5,
    }


def test_backtest_runs_same_risk_and_paper_execution() -> None:
    result = run_backtest(
        candles=_candles(),
        genome=_genome(),
        symbol="BTC/USD",
        interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        assumed_ai_cost_per_15m_usd=Decimal("0"),
    )

    assert result["signal_source"] == "historical_quant_only"
    assert result["trade_count"] >= 1
    assert Decimal(result["ending_net_equity_usd"]) > Decimal("100")


def test_backtest_includes_assumed_ai_cost() -> None:
    without_cost = run_backtest(
        candles=_candles(),
        genome=_genome(),
        symbol="BTC/USD",
        interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        assumed_ai_cost_per_15m_usd=Decimal("0"),
    )
    with_cost = run_backtest(
        candles=_candles(),
        genome=_genome(),
        symbol="BTC/USD",
        interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
        assumed_ai_cost_per_15m_usd=Decimal("0.001"),
    )

    assert Decimal(with_cost["ai_cost_usd"]) > 0
    assert Decimal(with_cost["ending_net_equity_usd"]) < Decimal(
        without_cost["ending_net_equity_usd"]
    )
