from decimal import Decimal

from app.domain.models import AgentStatus, LifecycleRequest, LifecycleSnapshot

DEATH_MULTIPLIER = Decimal("0.50")
CLONE_MULTIPLIER = Decimal("3.00")


def lifecycle_snapshot(payload: LifecycleRequest) -> LifecycleSnapshot:
    total_cost = (
        payload.ai_cost_usd
        + payload.exchange_fee_usd
        + payload.funding_fee_usd
        + payload.slippage_cost_usd
        + payload.data_cost_usd
    )

    net_equity = max(Decimal("0"), payload.gross_equity_usd - total_cost)
    death_threshold = payload.birth_capital_usd * DEATH_MULTIPLIER
    clone_threshold = payload.birth_capital_usd * CLONE_MULTIPLIER

    if net_equity <= death_threshold:
        status = AgentStatus.DEAD
    elif net_equity >= clone_threshold:
        status = AgentStatus.REPRODUCE
    else:
        status = AgentStatus.ACTIVE

    return LifecycleSnapshot(
        birth_capital_usd=payload.birth_capital_usd,
        gross_equity_usd=payload.gross_equity_usd,
        total_cost_usd=total_cost,
        net_equity_usd=net_equity,
        death_threshold_usd=death_threshold,
        clone_threshold_usd=clone_threshold,
        status=status,
    )
