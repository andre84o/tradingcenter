from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.domain.models import TradeAction
from app.services.risk import RiskContext, evaluate_risk


def _context(**overrides):
    values = {
        "agent_status": "active",
        "net_equity_usd": Decimal("100"),
        "peak_net_equity_usd": Decimal("100"),
        "cash_balance_usd": Decimal("100"),
        "position_quantity": Decimal("0"),
        "market_price_usd": Decimal("100"),
        "last_trade_at": None,
        "genome": {
            "min_confidence": 0.30,
            "risk_per_trade_pct": 0.01,
            "max_position_pct": 0.20,
            "stop_loss_pct": 0.02,
            "take_profit_rr": 2.0,
            "max_drawdown_pct": 0.20,
            "cooldown_minutes": 30,
        },
    }
    values.update(overrides)
    return RiskContext(**values)


def test_buy_is_sized_by_position_cap() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.70"),
        context=_context(),
    )

    assert result.approved is True
    assert result.approved_action == TradeAction.BUY
    assert result.approved_notional_usd == Decimal("20.00")
    assert result.stop_loss_price_usd == Decimal("98.00")
    assert result.take_profit_price_usd == Decimal("104.000")


def test_buy_is_limited_by_entry_cash_pct() -> None:
    genome = dict(_context().genome)
    genome["entry_cash_pct"] = 0.10
    genome["max_position_pct"] = 0.50

    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.70"),
        context=_context(
            net_equity_usd=Decimal("1000"),
            peak_net_equity_usd=Decimal("1000"),
            cash_balance_usd=Decimal("800"),
            genome=genome,
        ),
        fee_bps=Decimal("0"),
    )

    assert result.approved is True
    assert result.approved_notional_usd == Decimal("80.0")


def test_position_cap_wins_when_lower_than_entry_cash_tranche() -> None:
    genome = dict(_context().genome)
    genome["entry_cash_pct"] = 0.10
    genome["max_position_pct"] = 0.25

    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.70"),
        context=_context(
            cash_balance_usd=Decimal("81"),
            position_quantity=Decimal("0.19"),
            genome=genome,
        ),
        fee_bps=Decimal("0"),
    )

    assert result.approved is True
    assert result.approved_notional_usd == Decimal("6.00")


def test_risk_based_sizing_wins_when_lower_than_cash_tranche() -> None:
    genome = dict(_context().genome)
    genome["entry_cash_pct"] = 0.10
    genome["max_position_pct"] = 0.50
    genome["risk_per_trade_pct"] = 0.005
    genome["stop_loss_pct"] = 0.10

    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.70"),
        context=_context(
            net_equity_usd=Decimal("1000"),
            peak_net_equity_usd=Decimal("1000"),
            cash_balance_usd=Decimal("1000"),
            genome=genome,
        ),
        fee_bps=Decimal("0"),
    )

    assert result.approved is True
    assert result.approved_notional_usd == Decimal("50.00")


def test_legacy_genome_without_entry_cash_pct_keeps_current_sizing() -> None:
    genome = dict(_context().genome)
    assert "entry_cash_pct" not in genome

    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.70"),
        context=_context(genome=genome),
    )

    assert result.approved is True
    assert result.approved_notional_usd == Decimal("20.00")


def test_drawdown_guard_blocks_new_entry() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.80"),
        context=_context(
            net_equity_usd=Decimal("75"),
            peak_net_equity_usd=Decimal("100"),
        ),
    )

    assert result.approved is False
    assert result.reason == "max_drawdown_guard"


def test_cooldown_blocks_new_entry() -> None:
    now = datetime(2026, 9, 26, 1, 0, tzinfo=timezone.utc)
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.80"),
        context=_context(
            last_trade_at=now - timedelta(minutes=5),
        ),
        now=now,
    )

    assert result.approved is False
    assert result.reason == "trade_cooldown"


def test_exit_is_not_blocked_by_drawdown_or_cooldown() -> None:
    now = datetime(2026, 9, 26, 1, 0, tzinfo=timezone.utc)
    result = evaluate_risk(
        action=TradeAction.SELL,
        confidence=Decimal("0.10"),
        context=_context(
            net_equity_usd=Decimal("70"),
            peak_net_equity_usd=Decimal("100"),
            position_quantity=Decimal("0.25"),
            last_trade_at=now - timedelta(minutes=1),
        ),
        now=now,
    )

    assert result.approved is True
    assert result.approved_action == TradeAction.CLOSE
    assert result.approved_notional_usd == Decimal("25.00")


def test_critic_block_can_only_block_new_entry() -> None:
    blocked = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            critic_risk_level="high",
            critic_block_entry=True,
        ),
    )

    assert blocked.approved is False
    assert blocked.reason == "critic_entry_block"

    exit_result = evaluate_risk(
        action=TradeAction.SELL,
        confidence=Decimal("0.10"),
        context=_context(
            position_quantity=Decimal("0.25"),
            critic_risk_level="high",
            critic_block_entry=True,
        ),
    )

    assert exit_result.approved is True
    assert exit_result.approved_action == TradeAction.CLOSE


def test_critic_high_risk_halves_position_size() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            critic_risk_level="high",
            critic_high_risk_size_multiplier=Decimal("0.50"),
        ),
    )

    assert result.approved is True
    assert result.reason == "approved_entry_critic_reduced"
    assert result.approved_notional_usd == Decimal("10.000")


def test_critic_high_risk_holds_when_reduced_size_is_too_small() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            net_equity_usd=Decimal("40"),
            peak_net_equity_usd=Decimal("40"),
            cash_balance_usd=Decimal("40"),
            critic_risk_level="high",
            critic_high_risk_size_multiplier=Decimal("0.50"),
        ),
    )

    assert result.approved is False
    assert result.reason == "critic_high_risk_below_min_notional"


def test_event_risk_guard_blocks_at_calibrated_default_threshold() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            event_risk=Decimal("0.40"),
        ),
    )

    assert result.approved is False
    assert result.reason == "event_risk_guard"


def test_event_risk_below_calibrated_threshold_keeps_normal_sizing() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            event_risk=Decimal("0.3999"),
        ),
    )

    assert result.approved is True
    assert result.reason == "approved_entry"


def test_genome_can_override_default_event_risk_threshold() -> None:
    genome = dict(_context().genome)
    genome["max_event_risk"] = 0.75

    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            genome=genome,
            event_risk=Decimal("0.50"),
        ),
    )

    assert result.approved is True
    assert result.reason == "approved_entry"


def test_colony_daily_loss_guard_blocks_new_entry() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            colony_starting_net_equity_usd=Decimal("500"),
            colony_current_net_equity_usd=Decimal("450"),
            colony_max_daily_loss_pct=Decimal("0.10"),
        ),
    )
    assert result.approved is False
    assert result.reason == "colony_daily_loss_guard"


def test_colony_total_exposure_guard_uses_projected_entry() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            colony_current_net_equity_usd=Decimal("500"),
            colony_total_exposure_usd=Decimal("285"),
            colony_max_total_exposure_pct=Decimal("0.60"),
        ),
    )
    assert result.approved is False
    assert result.reason == "colony_total_exposure_guard"


def test_colony_guard_allows_entry_at_exact_exposure_cap() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            colony_current_net_equity_usd=Decimal("500"),
            colony_total_exposure_usd=Decimal("280"),
            colony_max_total_exposure_pct=Decimal("0.60"),
        ),
    )
    assert result.approved is True
    assert result.approved_notional_usd == Decimal("20.00")


def test_colony_guards_never_block_exit() -> None:
    result = evaluate_risk(
        action=TradeAction.SELL,
        confidence=Decimal("0.10"),
        context=_context(
            position_quantity=Decimal("0.25"),
            colony_starting_net_equity_usd=Decimal("500"),
            colony_current_net_equity_usd=Decimal("400"),
            colony_total_exposure_usd=Decimal("450"),
            colony_max_daily_loss_pct=Decimal("0.05"),
            colony_max_total_exposure_pct=Decimal("0.50"),
        ),
    )
    assert result.approved is True
    assert result.approved_action == TradeAction.CLOSE


def test_stale_market_reference_blocks_new_buy() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            market_reference_age_seconds=Decimal("12.5"),
            entry_market_reference_max_age_seconds=Decimal("10"),
            market_reference_source="kraken_ws_v2",
        ),
    )

    assert result.approved is False
    assert result.reason == "market_data_stale"
    assert result.audit_snapshot["entry_market_freshness_gate"] == {
        "version": "entry-market-freshness-gate-v1",
        "source": "kraken_ws_v2",
        "age_seconds": "12.5",
        "max_age_seconds": "10",
        "exit_authority_affected": False,
    }


def test_unknown_market_reference_age_blocks_new_buy() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            market_reference_age_seconds=None,
            entry_market_reference_max_age_seconds=Decimal("10"),
            market_reference_source="kraken",
        ),
    )

    assert result.approved is False
    assert result.reason == "market_data_freshness_unknown"


def test_fresh_market_reference_keeps_buy_eligible() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.90"),
        context=_context(
            market_reference_age_seconds=Decimal("1.2"),
            entry_market_reference_max_age_seconds=Decimal("10"),
            market_reference_source="kraken_ws_v2",
        ),
    )

    assert result.approved is True
    assert result.approved_action == TradeAction.BUY


def test_stale_market_reference_never_blocks_exit() -> None:
    result = evaluate_risk(
        action=TradeAction.SELL,
        confidence=Decimal("0.10"),
        context=_context(
            position_quantity=Decimal("0.25"),
            market_reference_age_seconds=Decimal("999"),
            entry_market_reference_max_age_seconds=Decimal("10"),
            market_reference_source="kraken",
        ),
    )

    assert result.approved is True
    assert result.approved_action == TradeAction.CLOSE
    assert result.reason == "approved_exit"


def test_projected_portfolio_heat_is_audit_only() -> None:
    result = evaluate_risk(
        action=TradeAction.BUY,
        confidence=Decimal("0.70"),
        context=_context(
            colony_current_net_equity_usd=Decimal("100"),
            colony_stop_risk_usd=Decimal("3"),
            colony_portfolio_heat_pct=Decimal("3"),
        ),
        fee_bps=Decimal("0"),
    )

    assert result.approved is True
    heat = result.audit_snapshot["portfolio_heat"]
    assert heat["current_stop_risk_usd"] == "3"
    assert heat["current_portfolio_heat_pct"] == "3"
    assert heat["incremental_stop_risk_usd"] == "0.4000"
    assert heat["projected_stop_risk_usd"] == "3.4000"
    assert heat["projected_portfolio_heat_pct"] == "3.4000"
    assert heat["authority"] == {
        "observational_only": True,
        "risk_guard_effect": False,
    }
