from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services.profit_protection_research import (
    replay_profit_protection_episode,
    summarize_profit_protection_variant,
)


START = datetime(
    2026,
    10,
    4,
    8,
    0,
    tzinfo=timezone.utc,
)


def _episode(
    *,
    symbol: str = "BTC/USD",
    actual_pnl: str = "-1",
    sell_price: str = "99",
    entry_regime: str = "trend_up",
) -> dict:
    buy = {
        "id": f"{symbol}-buy",
        "agent_id": "agent-1",
        "decision_id": f"{symbol}-buy-decision",
        "symbol": symbol,
        "side": "buy",
        "quantity": "1",
        "average_price": "100",
        "exchange_fee_usd": "0",
        "gross_notional_usd": "100",
        "created_at": START,
        "lineage": "momentum-day",
        "decision_strategy_snapshot": {
            "deterministic_market_regime": {
                "primary_regime": entry_regime,
            }
        },
    }
    sell = {
        "id": f"{symbol}-sell",
        "agent_id": "agent-1",
        "decision_id": f"{symbol}-sell-decision",
        "symbol": symbol,
        "side": "sell",
        "quantity": "1",
        "average_price": sell_price,
        "exchange_fee_usd": "0",
        "gross_notional_usd": sell_price,
        "created_at": START + timedelta(minutes=10),
        "lineage": "momentum-day",
        "exit_reason": "approved_exit",
    }
    return {
        "agent_id": "agent-1",
        "symbol": symbol,
        "parent_entry_trade_id": buy["id"],
        "opened_at": START,
        "closed_at": START + timedelta(minutes=10),
        "status": "closed",
        "trade_rows": [buy, sell],
        "entry_trade_ids": [buy["id"]],
        "exit_trade_ids": [sell["id"]],
        "entry_decision_ids": [buy["decision_id"]],
        "exit_decision_ids": [sell["decision_id"]],
        "actual_net_pnl_usd": Decimal(actual_pnl),
    }


def _candle(
    minute: int,
    *,
    open_price: str,
    high: str,
    low: str,
) -> dict:
    return {
        "open_time": START + timedelta(minutes=minute),
        "open": open_price,
        "high": high,
        "low": low,
        "close": open_price,
    }


def test_same_candle_cannot_activate_and_stop() -> None:
    row = replay_profit_protection_episode(
        episode=_episode(),
        candles=[
            _candle(
                1,
                open_price="100",
                high="101.5",
                low="99.5",
            )
        ],
        activation_pct=Decimal("0.01"),
        trail_pct=Decimal("0.005"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    assert row["evaluation_status"] == "RULE_TESTED"
    assert row["triggered"] is False
    assert row["counterfactual_net_pnl_usd"] == "-1.00000000"


def test_next_candle_trailing_stop_improves_loss() -> None:
    row = replay_profit_protection_episode(
        episode=_episode(),
        candles=[
            _candle(
                1,
                open_price="100.8",
                high="101.5",
                low="100.8",
            ),
            _candle(
                2,
                open_price="101.1",
                high="101.2",
                low="100.5",
            ),
        ],
        activation_pct=Decimal("0.01"),
        trail_pct=Decimal("0.005"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    assert row["triggered"] is True
    assert row["trigger_stop_price"] == "100.99250000"
    assert row["counterfactual_fill_price"] == "100.99250000"
    assert row["counterfactual_net_pnl_usd"] == "0.99250000"
    assert row["improvement_usd"] == "1.99250000"


def test_gap_below_stop_uses_worse_candle_open() -> None:
    row = replay_profit_protection_episode(
        episode=_episode(),
        candles=[
            _candle(
                1,
                open_price="100.8",
                high="101.5",
                low="100.8",
            ),
            _candle(
                2,
                open_price="100.4",
                high="100.6",
                low="100.2",
            ),
        ],
        activation_pct=Decimal("0.01"),
        trail_pct=Decimal("0.005"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    assert row["triggered"] is True
    assert row["trigger_stop_price"] == "100.99250000"
    assert row["counterfactual_fill_price"] == "100.40000000"
    assert row["counterfactual_net_pnl_usd"] == "0.40000000"


def test_missing_winner_cohort_fails_closed() -> None:
    rows = []
    for index in range(2):
        rows.append(
            {
                "parent_entry_trade_id": f"entry-{index}",
                "opened_at": (
                    START + timedelta(hours=index)
                ).isoformat(),
                "symbol": "BTC/USD",
                "lineage": "momentum-day",
                "entry_regime": "trend_up",
                "evaluation_status": "RULE_TESTED",
                "evaluation_reason": None,
                "triggered": True,
                "actual_net_pnl_usd": "-1.00000000",
                "counterfactual_net_pnl_usd": "0.50000000",
                "improvement_usd": "1.50000000",
            }
        )

    summary = summarize_profit_protection_variant(rows)

    assert (
        summary["evaluation_status"]
        == "RULE_CANNOT_BE_RELIABLY_EVALUATED"
    )
    assert (
        summary["evaluation_reason"]
        == "MISSING_WINNER_OR_LOSER_COHORT"
    )


def test_beneficial_requires_temporal_and_cross_symbol_replication() -> None:
    rows = [
        {
            "parent_entry_trade_id": "a",
            "opened_at": START.isoformat(),
            "symbol": "BTC/USD",
            "lineage": "momentum-day",
            "entry_regime": "trend_up",
            "evaluation_status": "RULE_TESTED",
            "evaluation_reason": None,
            "triggered": True,
            "actual_net_pnl_usd": "-1",
            "counterfactual_net_pnl_usd": "0.2",
            "improvement_usd": "1.2",
        },
        {
            "parent_entry_trade_id": "b",
            "opened_at": (
                START + timedelta(hours=1)
            ).isoformat(),
            "symbol": "ETH/USD",
            "lineage": "momentum-day",
            "entry_regime": "trend_up",
            "evaluation_status": "RULE_TESTED",
            "evaluation_reason": None,
            "triggered": True,
            "actual_net_pnl_usd": "1",
            "counterfactual_net_pnl_usd": "1.1",
            "improvement_usd": "0.1",
        },
        {
            "parent_entry_trade_id": "c",
            "opened_at": (
                START + timedelta(hours=2)
            ).isoformat(),
            "symbol": "BTC/USD",
            "lineage": "momentum-day",
            "entry_regime": "transition",
            "evaluation_status": "RULE_TESTED",
            "evaluation_reason": None,
            "triggered": True,
            "actual_net_pnl_usd": "-0.5",
            "counterfactual_net_pnl_usd": "0.1",
            "improvement_usd": "0.6",
        },
        {
            "parent_entry_trade_id": "d",
            "opened_at": (
                START + timedelta(hours=3)
            ).isoformat(),
            "symbol": "ETH/USD",
            "lineage": "momentum-day",
            "entry_regime": "transition",
            "evaluation_status": "RULE_TESTED",
            "evaluation_reason": None,
            "triggered": True,
            "actual_net_pnl_usd": "0.5",
            "counterfactual_net_pnl_usd": "0.6",
            "improvement_usd": "0.1",
        },
    ]

    summary = summarize_profit_protection_variant(rows)

    assert summary["evaluation_status"] == "RULE_TESTED_BENEFICIAL"
    assert summary["evaluation_reason"] is None
    assert summary["triggered"] == 4
    assert summary["by_symbol"]["BTC/USD"]["triggered"] == 2
    assert summary["by_symbol"]["ETH/USD"]["triggered"] == 2
    assert (
        summary["temporal_halves"]["early_half"]["triggered"]
        == 2
    )
    assert (
        summary["temporal_halves"]["late_half"]["triggered"]
        == 2
    )
