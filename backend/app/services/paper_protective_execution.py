from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.services.clock import utc_now
from app.domain.models import TradeAction
from app.services.execution import create_execution_venue
from app.domain.trading import MarketType
from app.services.execution_context import (
    ExecutionContext,
    VenueIntegrityError,
    assert_execution_matches_context,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.risk import RiskContext, evaluate_risk


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def protective_exit_reason(
    *,
    position: dict[str, Any],
    trigger_price: Decimal,
    now: datetime,
) -> str | None:
    stop = (
        _d(position["stop_loss_price_usd"])
        if position.get("stop_loss_price_usd")
        else None
    )
    take = (
        _d(position["take_profit_price_usd"])
        if position.get("take_profit_price_usd")
        else None
    )
    max_exit_at = datetime.fromisoformat(
        str(position["max_exit_at"]).replace("Z", "+00:00")
    )

    if stop is not None and trigger_price <= stop:
        # The ATR chandelier trail ratchets the same stop column.
        if position.get("stop_source") == "atr_trail":
            return "research_atr_trailing_stop_exit"
        return "stop_loss_exit"
    if take is not None and trigger_price >= take:
        return "take_profit_exit"
    if now >= max_exit_at:
        return "maximum_holding_time_exit"
    return None


def _free_cash_usd(account: dict[str, Any]) -> Decimal:
    """Cash not reserved as futures margin (identical without futures)."""
    cash = _d(account["cash_balance_usd"])
    reserved = _d(account.get("reserved_margin_usd"))
    deficit = _d(account.get("insolvency_deficit_usd"))
    if reserved > Decimal("0") or deficit > Decimal("0"):
        return max(Decimal("0"), cash - reserved - deficit)
    return cash


async def _risk_context(
    *,
    repository: Any,
    agent: dict[str, Any],
    symbol: str,
    price: Decimal,
    settings: Any,
) -> RiskContext:
    account = await repository.get_account(agent["id"])
    position = await repository.get_position(
        agent_id=agent["id"],
        symbol=symbol,
    )
    quantity = (
        _d(position.get("quantity"))
        if position
        else Decimal("0")
    )
    last_trade = await repository.get_last_trade_at(agent["id"])

    return RiskContext(
        agent_status=str(agent["status"]),
        net_equity_usd=_d(agent["net_equity_usd"]),
        peak_net_equity_usd=_d(agent["peak_net_equity_usd"]),
        cash_balance_usd=_free_cash_usd(account),
        position_quantity=quantity,
        market_price_usd=price,
        last_trade_at=last_trade,
        genome=agent.get("genome") or {},
        critic_high_risk_size_multiplier=_d(
            settings.critic_high_risk_size_multiplier
        ),
    )


async def execute_paper_protective_exit(
    *,
    repository: Any,
    agent: dict[str, Any],
    position: dict[str, Any],
    exchange: str,
    trigger_price: Decimal,
    execution_price: Decimal,
    settings: Any,
    now: datetime | None = None,
    source: str,
    market_reference: dict[str, Any] | None = None,
    execution_context: ExecutionContext | None,
) -> bool:
    if str(position.get("market_type") or "SPOT").upper() != "SPOT":
        # Futures positions have their own reduce/close and liquidation path
        # (futures PAPER engine); the SPOT protective exit never acts on one.
        return False
    now = now or utc_now()
    reason = protective_exit_reason(
        position=position,
        trigger_price=trigger_price,
        now=now,
    )
    if reason is None:
        return False

    symbol = str(position["symbol"])
    context = await _risk_context(
        repository=repository,
        agent=agent,
        symbol=symbol,
        price=execution_price,
        settings=settings,
    )
    confidence = Decimal("1")
    approval = evaluate_risk(
        action=TradeAction.CLOSE,
        confidence=confidence,
        context=context,
        fee_bps=_d(settings.paper_fee_bps),
        forced_exit_reason=reason,
        now=now,
    )
    if not approval.approved or not approval.approved_action:
        return False

    current_position = await repository.get_position(
        agent_id=agent["id"],
        symbol=symbol,
    )
    if (
        current_position is None
        or _d(current_position.get("quantity")) <= 0
    ):
        return False

    venue = create_execution_venue(settings)
    # Check the venue identity before persisting a forced-exit decision, so
    # a price from the wrong venue does not write one decision per ticker.
    # The venue repeats the same mandatory check before the fill.
    try:
        assert_execution_matches_context(
            execution_context,
            venue=venue.configured_market_venue(settings),
            symbol=symbol,
            market_type=MarketType.SPOT,
            action=TradeAction.CLOSE,
            execution_price=execution_price,
        )
    except VenueIntegrityError as exc:
        print(
            "[protective-exit] NO_EXECUTION venue_integrity "
            f"code={exc.code} agent={agent.get('id')} symbol={symbol} "
            f"path={source} detail={exc.message}",
            flush=True,
        )
        return False

    decision_id = await repository.save_decision(
        agent_id=agent["id"],
        symbol=symbol,
        action=TradeAction.CLOSE,
        confidence=confidence,
        rationale=reason,
        strategy_score=Decimal("0"),
        strategy_snapshot={
            "forced_exit": reason,
            "execution_path": source,
            "agent_genome": agent.get("genome") or {},
            "strategy_identity": {
                "strategy_version_id": (
                    str(agent["strategy_version_id"])
                    if agent.get("strategy_version_id") is not None
                    else None
                ),
                "genome_fingerprint": canonical_fingerprint(
                    agent.get("genome") or {}
                ),
            },
        },
        intelligence_run_id=None,
        market_snapshot={
            **(market_reference or {}),
            "price_usd": str(execution_price),
            "trigger_price_usd": str(trigger_price),
            "source": str(
                (market_reference or {}).get("source") or exchange
            ),
            "exchange": exchange,
            "execution_path": source,
            **(
                {"execution_context": execution_context.to_snapshot()}
                if isinstance(execution_context, ExecutionContext)
                else {}
            ),
        },
    )
    await repository.save_risk_evaluation(
        decision_id=decision_id,
        agent_id=agent["id"],
        symbol=symbol,
        approval=approval,
        snapshot={
            "forced_exit": reason,
            "trigger_price_usd": str(trigger_price),
            "execution_reference_price_usd": str(execution_price),
            "execution_path": source,
        },
    )

    executed = await venue.execute_approved(
        repository=repository,
        agent=agent,
        symbol=symbol,
        market_price_usd=execution_price,
        decision_id=decision_id,
        approval=approval,
        settings=settings,
        execution_context=execution_context,
    )
    if not executed:
        return False

    await repository.refresh_agent_equity(
        agent=agent,
        exchange=exchange,
    )
    return True
