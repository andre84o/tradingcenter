from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.services.scale_in_research import (
    build_blocked_signal_diagnostics,
    capacity_diagnostic,
    reconstruct_position_episodes,
    replay_scale_in_episode,
    run_scale_in_counterfactuals,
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
    notional = (
        Decimal(quantity)
        * Decimal(price)
    )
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
            notional
        ),
        "decision_market_snapshot": {
            "price_usd": price,
        },
    }


def _signal(
    *,
    decision_id: str,
    at: datetime,
    market_price: str,
    cash: str,
    net_equity: str,
    position_quantity: str,
    risk_reason: str,
    max_position_pct: str = "0.25",
    risk_per_trade_pct: str = "0.10",
    stop_loss_pct: str = "0.10",
    cooldown_minutes: int = 10,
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
                "max_position_pct": (
                    max_position_pct
                ),
                "risk_per_trade_pct": (
                    risk_per_trade_pct
                ),
                "stop_loss_pct": (
                    stop_loss_pct
                ),
                "min_notional_usd": "1",
                "cooldown_minutes": (
                    cooldown_minutes
                ),
            }
        },
        "risk_reason": risk_reason,
        "risk_approved": (
            risk_reason
            == "approved_entry"
        ),
        "risk_snapshot": {
            "net_equity_usd": net_equity,
            "cash_balance_usd": cash,
            "position_quantity": (
                position_quantity
            ),
            "critic_risk_level": "low",
            "critic_high_risk_size_multiplier": (
                "0.50"
            ),
            "colony_current_net_equity_usd": (
                "0"
            ),
            "colony_total_exposure_usd": "0",
            "colony_max_total_exposure_pct": (
                "0"
            ),
        },
    }


def test_capacity_diagnostic_identifies_position_cap() -> None:
    signal = _signal(
        decision_id="blocked-1",
        at=START,
        market_price="100",
        cash="70",
        net_equity="88",
        position_quantity="0.22",
        risk_reason=(
            "insufficient_risk_capacity"
        ),
        max_position_pct="0.25",
        risk_per_trade_pct="0.01",
        stop_loss_pct="0.02",
    )

    result = capacity_diagnostic(
        signal,
        fee_bps=Decimal("0"),
    )

    assert (
        result["position_capacity_remaining_usd"]
        == "0.00000000"
    )
    assert (
        result["risk_based_notional_usd"]
        == "44.00000000"
    )
    assert (
        result["cash_capacity_usd"]
        == "70.00000000"
    )
    assert (
        result["capacity_bottleneck"]
        == "POSITION_CAP"
    )


def test_blocked_signal_sample_size_is_position_episode() -> None:
    entry_time = START + timedelta(seconds=1)
    trades = [
        _trade(
            trade_id="entry-trade",
            decision_id="entry-decision",
            side="buy",
            quantity="0.25",
            price="100",
            at=entry_time,
        )
    ]
    episodes = (
        reconstruct_position_episodes(
            trades
        )
    )
    signals = [
        _signal(
            decision_id="blocked-1",
            at=START + timedelta(minutes=15),
            market_price="101",
            cash="75",
            net_equity="100",
            position_quantity="0.25",
            risk_reason="trade_cooldown",
        ),
        _signal(
            decision_id="blocked-2",
            at=START + timedelta(minutes=30),
            market_price="102",
            cash="75",
            net_equity="100",
            position_quantity="0.25",
            risk_reason=(
                "insufficient_risk_capacity"
            ),
        ),
    ]

    rows, summary = (
        build_blocked_signal_diagnostics(
            signals=signals,
            episodes=episodes,
            forward_outcomes={},
            fee_bps=Decimal("0"),
        )
    )

    assert len(rows) == 2
    assert (
        summary["total_blocked_signals"]
        == 2
    )
    assert (
        summary["unique_position_episodes"]
        == 1
    )
    assert summary["unique_agents"] == 1


def test_stateful_replay_uses_remaining_cash_for_next_tranche() -> None:
    entry_decision_at = START
    entry_trade_at = (
        START + timedelta(seconds=1)
    )
    blocked_at = (
        START + timedelta(minutes=15)
    )
    exit_at = (
        START + timedelta(hours=1)
    )

    trades = [
        _trade(
            trade_id="entry-trade",
            decision_id="entry-decision",
            side="buy",
            quantity="0.25",
            price="100",
            at=entry_trade_at,
        ),
        _trade(
            trade_id="exit-trade",
            decision_id="exit-decision",
            side="sell",
            quantity="0.25",
            price="120",
            at=exit_at,
        ),
    ]
    episode = (
        reconstruct_position_episodes(
            trades
        )[0]
    )
    signals = [
        _signal(
            decision_id="entry-decision",
            at=entry_decision_at,
            market_price="100",
            cash="100",
            net_equity="100",
            position_quantity="0",
            risk_reason="approved_entry",
            max_position_pct="0.50",
            cooldown_minutes=10,
        ),
        _signal(
            decision_id="blocked-1",
            at=blocked_at,
            market_price="110",
            cash="75",
            net_equity="102.5",
            position_quantity="0.25",
            risk_reason=(
                "insufficient_risk_capacity"
            ),
            max_position_pct="0.50",
            cooldown_minutes=10,
        ),
    ]

    result = replay_scale_in_episode(
        episode=episode,
        signals=signals,
        tranche_pct=Decimal("0.10"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    filled = [
        row
        for row in result["fills"]
        if row.get("filled") is True
    ]
    assert len(filled) == 2
    assert (
        filled[0]["notional_usd"]
        == "10.00000000"
    )
    assert (
        filled[1]["notional_usd"]
        == "9.00000000"
    )
    assert (
        result["extra_scale_in_fills"]
        == 1
    )
    assert (
        result["actual_net_pnl_usd"]
        == "5.00000000"
    )
    assert (
        result["counterfactual_net_pnl_usd"]
        == "2.81818182"
    )


def test_counterfactual_rechecks_cooldown_after_simulated_fill() -> None:
    entry_trade_at = (
        START + timedelta(seconds=1)
    )
    blocked_at = (
        START + timedelta(minutes=5)
    )
    exit_at = (
        START + timedelta(hours=1)
    )
    trades = [
        _trade(
            trade_id="entry-trade",
            decision_id="entry-decision",
            side="buy",
            quantity="0.25",
            price="100",
            at=entry_trade_at,
        ),
        _trade(
            trade_id="exit-trade",
            decision_id="exit-decision",
            side="sell",
            quantity="0.25",
            price="110",
            at=exit_at,
        ),
    ]
    episode = (
        reconstruct_position_episodes(
            trades
        )[0]
    )
    signals = [
        _signal(
            decision_id="entry-decision",
            at=START,
            market_price="100",
            cash="100",
            net_equity="100",
            position_quantity="0",
            risk_reason="approved_entry",
            max_position_pct="0.50",
            cooldown_minutes=10,
        ),
        _signal(
            decision_id="blocked-cooldown",
            at=blocked_at,
            market_price="101",
            cash="75",
            net_equity="100",
            position_quantity="0.25",
            risk_reason="trade_cooldown",
            max_position_pct="0.50",
            cooldown_minutes=10,
        ),
    ]

    result = replay_scale_in_episode(
        episode=episode,
        signals=signals,
        tranche_pct=Decimal("0.10"),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    blocked = next(
        row
        for row in result["fills"]
        if row["decision_id"]
        == "blocked-cooldown"
    )
    assert blocked["filled"] is False
    assert (
        blocked["skip_reason"]
        == "counterfactual_trade_cooldown"
    )



def test_paired_counterfactual_isolates_scale_in_effect() -> None:
    entry_trade_at = START + timedelta(seconds=1)
    blocked_at = START + timedelta(minutes=15)
    exit_at = START + timedelta(hours=1)
    trades = [
        _trade(
            trade_id="entry-trade",
            decision_id="entry-decision",
            side="buy",
            quantity="0.25",
            price="100",
            at=entry_trade_at,
        ),
        _trade(
            trade_id="exit-trade",
            decision_id="exit-decision",
            side="sell",
            quantity="0.25",
            price="120",
            at=exit_at,
        ),
    ]
    episodes = reconstruct_position_episodes(trades)
    signals = [
        _signal(
            decision_id="entry-decision",
            at=START,
            market_price="100",
            cash="100",
            net_equity="100",
            position_quantity="0",
            risk_reason="approved_entry",
            max_position_pct="0.50",
            cooldown_minutes=10,
        ),
        _signal(
            decision_id="blocked-1",
            at=blocked_at,
            market_price="110",
            cash="75",
            net_equity="102.5",
            position_quantity="0.25",
            risk_reason="insufficient_risk_capacity",
            max_position_pct="0.50",
            cooldown_minutes=10,
        ),
    ]
    diagnostics = [{
        "parent_entry_trade_id": "entry-trade",
    }]

    result = run_scale_in_counterfactuals(
        episodes=episodes,
        signals=signals,
        blocked_diagnostics=diagnostics,
        tranche_pcts=(Decimal("0.10"),),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    variant = result["variants"]["10.00pct"]
    assert variant["evaluation_status"] == "RULE_TESTED"
    assert (
        variant["staged_only"]["summary"][
            "total_extra_scale_in_fills"
        ]
        == 0
    )
    assert (
        variant["staged_plus_scale_in"]["summary"][
            "total_extra_scale_in_fills"
        ]
        == 1
    )
    assert (
        variant["attribution"][
            "pure_scale_in_effect_total_usd"
        ]
        == "0.81818182"
    )


def test_variant_is_not_evaluable_when_initial_entry_is_below_minimum() -> None:
    entry_trade_at = START + timedelta(seconds=1)
    exit_at = START + timedelta(hours=1)
    trades = [
        _trade(
            trade_id="entry-trade",
            decision_id="entry-decision",
            side="buy",
            quantity="0.25",
            price="100",
            at=entry_trade_at,
        ),
        _trade(
            trade_id="exit-trade",
            decision_id="exit-decision",
            side="sell",
            quantity="0.25",
            price="90",
            at=exit_at,
        ),
    ]
    episodes = reconstruct_position_episodes(trades)
    signal = _signal(
        decision_id="entry-decision",
        at=START,
        market_price="100",
        cash="100",
        net_equity="100",
        position_quantity="0",
        risk_reason="approved_entry",
        max_position_pct="0.50",
        cooldown_minutes=10,
    )
    signal["strategy_snapshot"]["agent_genome"][
        "min_notional_usd"
    ] = "5"

    result = run_scale_in_counterfactuals(
        episodes=episodes,
        signals=[signal],
        blocked_diagnostics=[{
            "parent_entry_trade_id": "entry-trade",
        }],
        tranche_pcts=(Decimal("0.049"),),
        fee_bps=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    variant = result["variants"]["4.900pct"]
    assert (
        variant["evaluation_status"]
        == "RULE_CANNOT_BE_RELIABLY_EVALUATED"
    )
    assert (
        variant["evaluation_reason"]
        == "INITIAL_ENTRY_BELOW_MIN_NOTIONAL"
    )
    assert (
        variant["staged_only"]["summary"][
            "counterfactual_total_net_pnl_usd"
        ]
        == "0.00000000"
    )
    assert (
        variant["attribution"]["paired_closed_episodes"]
        == 0
    )
