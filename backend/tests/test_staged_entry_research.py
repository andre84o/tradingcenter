from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services.staged_entry_research import (
    reconstruct_position_episodes,
    run_staged_entry_population_counterfactuals,
)


START = datetime(
    2026,
    10,
    4,
    2,
    0,
    tzinfo=timezone.utc,
)


def _trade(
    *,
    trade_id: str,
    decision_id: str,
    side: str,
    quantity: str,
    price: str,
    at: datetime,
) -> dict:
    return {
        "id": trade_id,
        "agent_id": "agent-1",
        "decision_id": decision_id,
        "exchange": "paper",
        "symbol": "BTC/USD",
        "side": side,
        "quantity": quantity,
        "average_price": price,
        "realized_pnl_usd": "0",
        "exchange_fee_usd": "0",
        "funding_fee_usd": "0",
        "slippage_cost_usd": "0",
        "opened_at": at,
        "closed_at": (
            at if side == "sell" else None
        ),
        "created_at": at,
        "execution_mode": "paper",
        "simulated": True,
        "gross_notional_usd": str(
            Decimal(quantity) * Decimal(price)
        ),
        "decision_market_snapshot": {
            "price_usd": price,
        },
    }


def _signal(
    *,
    decision_id: str,
    at: datetime,
    market_price: str = "100",
    cash: str = "100",
    net_equity: str = "100",
    position_quantity: str = "0",
) -> dict:
    return {
        "decision_id": decision_id,
        "agent_id": "agent-1",
        "symbol": "BTC/USD",
        "action": "buy",
        "decision_timestamp": at,
        "market_snapshot": {
            "price_usd": market_price,
        },
        "strategy_snapshot": {
            "agent_genome": {
                "max_position_pct": "0.50",
                "risk_per_trade_pct": "0.10",
                "stop_loss_pct": "0.10",
                "min_notional_usd": "1",
                "cooldown_minutes": 10,
            }
        },
        "risk_reason": "approved_entry",
        "risk_approved": True,
        "risk_snapshot": {
            "net_equity_usd": net_equity,
            "cash_balance_usd": cash,
            "position_quantity": position_quantity,
            "critic_risk_level": "low",
            "critic_high_risk_size_multiplier": "0.50",
            "colony_current_net_equity_usd": "0",
            "colony_total_exposure_usd": "0",
            "colony_max_total_exposure_pct": "0",
        },
    }


def test_whole_population_includes_winner_and_loser() -> None:
    win_open = START
    win_close = START + timedelta(hours=1)
    loss_open = START + timedelta(hours=2)
    loss_close = START + timedelta(hours=3)

    trades = [
        _trade(
            trade_id="win-entry",
            decision_id="win-decision",
            side="buy",
            quantity="0.25",
            price="100",
            at=win_open + timedelta(seconds=1),
        ),
        _trade(
            trade_id="win-exit",
            decision_id="win-exit-decision",
            side="sell",
            quantity="0.25",
            price="120",
            at=win_close,
        ),
        _trade(
            trade_id="loss-entry",
            decision_id="loss-decision",
            side="buy",
            quantity="0.25",
            price="100",
            at=loss_open + timedelta(seconds=1),
        ),
        _trade(
            trade_id="loss-exit",
            decision_id="loss-exit-decision",
            side="sell",
            quantity="0.25",
            price="80",
            at=loss_close,
        ),
    ]
    episodes = reconstruct_position_episodes(trades)
    signals = [
        _signal(
            decision_id="win-decision",
            at=win_open,
        ),
        _signal(
            decision_id="loss-decision",
            at=loss_open,
        ),
    ]

    result = run_staged_entry_population_counterfactuals(
        episodes=episodes,
        signals=signals,
        tranche_pcts=(Decimal("0.10"),),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )
    summary = result["variants"]["10.00pct"][
        "summary"
    ]

    assert summary["evaluation_status"] == "RULE_TESTED"
    assert summary["episodes_closed_evaluated"] == 2
    assert summary["actual_winning_episodes"] == 1
    assert summary["actual_losing_episodes"] == 1
    assert summary["actual_total_net_pnl_usd"] == "0.00000000"
    assert (
        summary["counterfactual_total_net_pnl_usd"]
        == "0.00000000"
    )
    assert summary["loser_loss_reduction_usd"] == "3.00000000"
    assert summary["winner_profit_change_usd"] == "-3.00000000"
    assert summary["initial_exposure_ratio"] == "0.40000000"


def test_multiple_actual_buys_fail_closed() -> None:
    exit_at = START + timedelta(hours=1)
    trades = [
        _trade(
            trade_id="entry-1",
            decision_id="decision-1",
            side="buy",
            quantity="0.10",
            price="100",
            at=START + timedelta(seconds=1),
        ),
        _trade(
            trade_id="entry-2",
            decision_id="decision-2",
            side="buy",
            quantity="0.10",
            price="90",
            at=START + timedelta(minutes=20),
        ),
        _trade(
            trade_id="exit",
            decision_id="exit-decision",
            side="sell",
            quantity="0.20",
            price="110",
            at=exit_at,
        ),
    ]
    episodes = reconstruct_position_episodes(trades)
    signals = [
        _signal(
            decision_id="decision-1",
            at=START,
        ),
        _signal(
            decision_id="decision-2",
            at=START + timedelta(minutes=20),
            market_price="90",
            position_quantity="0.10",
        ),
    ]

    result = run_staged_entry_population_counterfactuals(
        episodes=episodes,
        signals=signals,
        tranche_pcts=(Decimal("0.10"),),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )
    variant = result["variants"]["10.00pct"]
    row = variant["episodes"][0]

    assert (
        row["evaluation_status"]
        == "RULE_CANNOT_BE_RELIABLY_EVALUATED"
    )
    assert (
        row["evaluation_reason"]
        == "MULTIPLE_ACTUAL_BUYS_NOT_INITIAL_ONLY_COMPARABLE"
    )
    assert (
        variant["summary"]["episodes_not_evaluable"]
        == 1
    )


def test_missing_initial_snapshot_fails_closed() -> None:
    trades = [
        _trade(
            trade_id="entry",
            decision_id="missing-decision",
            side="buy",
            quantity="0.25",
            price="100",
            at=START + timedelta(seconds=1),
        ),
        _trade(
            trade_id="exit",
            decision_id="exit-decision",
            side="sell",
            quantity="0.25",
            price="110",
            at=START + timedelta(hours=1),
        ),
    ]
    episodes = reconstruct_position_episodes(trades)

    result = run_staged_entry_population_counterfactuals(
        episodes=episodes,
        signals=[],
        tranche_pcts=(Decimal("0.10"),),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )
    row = result["variants"]["10.00pct"][
        "episodes"
    ][0]

    assert (
        row["evaluation_reason"]
        == "INITIAL_ENTRY_RISK_SNAPSHOT_MISSING"
    )
