from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.services.backtest_fees import paper_spot_fee_bps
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
from app.services.paper_research_exits import (
    RESEARCH_PARTIAL_EXIT,
    paper_partial_exit,
)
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


async def research_partial_exit_due(
    *,
    repository: Any,
    agent: dict[str, Any],
    position: dict[str, Any],
    trigger_price: Decimal,
    settings: Any,
) -> dict[str, Any] | None:
    """The validated scale-out to take now, or None.

    Only with ``PAPER_RESEARCH_PARTIAL_EXIT_ENABLED``, a genome PAPER runs
    with a ``partial_exit`` and a position whose stored trigger (set at the
    BUY, migration 115) has not been taken: due when the live price is at or
    above it, like a take-profit. Columns are read only here, so nothing
    touches them while the flag is off."""
    if not bool(getattr(settings, "paper_research_partial_exit_enabled", False)):
        return None
    try:
        partial = paper_partial_exit(agent.get("genome") or {}, enabled=True)
    except ValueError:
        return None
    reader = getattr(repository, "get_research_partial_exit_state", None)
    if partial is None or reader is None:
        return None
    state = await reader(agent_id=agent["id"], symbol=str(position["symbol"]))
    if not state or state.get("research_partial_exit_at") is not None:
        return None
    price = state.get("research_partial_exit_price_usd")
    if price is None or trigger_price < _d(price):
        return None
    return {
        **partial,
        "trigger_price_usd": _d(price),
        "position_episode_id": state.get("position_episode_id"),
    }


async def attach_research_partial_exit_state(
    *,
    repository: Any,
    positions: list[dict[str, Any]],
    settings: Any,
) -> list[dict[str, Any]]:
    """Copy each scale-out position's stored trigger onto its cached row
    (realtime worker), so a tick checks it without a database read. Only
    with the flag on and for genomes PAPER runs with a ``partial_exit``."""
    if not bool(getattr(settings, "paper_research_partial_exit_enabled", False)):
        return positions
    reader = getattr(repository, "get_research_partial_exit_state", None)
    if reader is None:
        return positions
    for row in positions:
        try:
            partial = paper_partial_exit(row.get("genome") or {}, enabled=True)
        except ValueError:
            continue
        if partial is None:
            continue
        state = await reader(agent_id=row["agent_id"], symbol=str(row["symbol"]))
        if state:
            row["research_partial_exit_price_usd"] = state.get(
                "research_partial_exit_price_usd"
            )
            row["research_partial_exit_at"] = state.get("research_partial_exit_at")
    return positions


def research_partial_exit_reached(
    *,
    position: dict[str, Any],
    trigger_price: Decimal,
) -> bool:
    """The cached row's untaken scale-out trigger is at or below the price
    (the realtime pre-check; ``research_partial_exit_due`` re-reads)."""
    price = position.get("research_partial_exit_price_usd")
    return (
        price is not None
        and position.get("research_partial_exit_at") is None
        and trigger_price >= _d(price)
    )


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
    partial = None
    if reason is None:
        # Stop, take-profit and max hold come first (replay's order).
        partial = await research_partial_exit_due(
            repository=repository,
            agent=agent,
            position=position,
            trigger_price=trigger_price,
            settings=settings,
        )
        if partial is None:
            return False
        reason = RESEARCH_PARTIAL_EXIT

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
        action=TradeAction.SELL if partial else TradeAction.CLOSE,
        confidence=confidence,
        context=context,
        fee_bps=paper_spot_fee_bps(settings),
        forced_exit_reason=reason,
        now=now,
        **(
            {
                "forced_exit_fraction": partial["fraction"],
                "slippage_bps": _d(settings.paper_slippage_bps),
            }
            if partial
            else {}
        ),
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
            action=approval.approved_action,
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

    partial_snapshot = (
        {
            "research_partial_exit": {
                "version": partial["version"],
                "trigger_r": str(partial["trigger_r"]),
                "fraction": str(partial["fraction"]),
                "trigger_price_usd": str(partial["trigger_price_usd"]),
            }
        }
        if partial
        else {}
    )
    decision_id = await repository.save_decision(
        agent_id=agent["id"],
        symbol=symbol,
        action=approval.approved_action,
        confidence=confidence,
        rationale=reason,
        strategy_score=Decimal("0"),
        strategy_snapshot={
            "forced_exit": reason,
            "execution_path": source,
            **partial_snapshot,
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
            **partial_snapshot,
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
