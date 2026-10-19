from decimal import Decimal

from app.domain.models import AgentStatus, LifecycleRequest
from app.services.equity import lifecycle_snapshot


def test_ai_cost_is_separate_from_agent_trading_equity() -> None:
    snapshot = lifecycle_snapshot(
        LifecycleRequest(
            birth_capital_usd=Decimal("100"),
            gross_equity_usd=Decimal("300"),
            ai_cost_usd=Decimal("5"),
        )
    )
    assert snapshot.net_equity_usd == Decimal("300")
    assert snapshot.total_cost_usd == Decimal("0")
    assert snapshot.status == AgentStatus.REPRODUCE


def test_clone_uses_trading_equity_after_exchange_fees() -> None:
    snapshot = lifecycle_snapshot(
        LifecycleRequest(
            birth_capital_usd=Decimal("100"),
            gross_equity_usd=Decimal("307"),
            ai_cost_usd=Decimal("5"),
            exchange_fee_usd=Decimal("2"),
        )
    )
    assert snapshot.net_equity_usd == Decimal("305")
    assert snapshot.status == AgentStatus.REPRODUCE


def test_death_uses_trade_costs_not_ai_overhead() -> None:
    snapshot = lifecycle_snapshot(
        LifecycleRequest(
            birth_capital_usd=Decimal("100"),
            gross_equity_usd=Decimal("55"),
            ai_cost_usd=Decimal("3"),
            exchange_fee_usd=Decimal("2"),
        )
    )
    assert snapshot.net_equity_usd == Decimal("53")
    assert snapshot.status == AgentStatus.ACTIVE
