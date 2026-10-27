from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from app.services.backtest_fees import paper_spot_fee
from app.domain.models import (
    ExecutionMode,
    PaperOrderRequest,
    TradeAction,
)
from app.domain.trading import MarketType
from app.services.execution_context import (
    ExecutionContext,
    VenueIntegrityError,
    assert_execution_matches_context,
)
from app.services.paper import execute_paper_order
from app.services.paper_capital import account_free_cash_usd


class ExecutionModeError(RuntimeError):
    pass


class ExecutionVenueError(ExecutionModeError):
    pass


class ExecutionVenueCapabilityError(ExecutionVenueError):
    pass


@dataclass(frozen=True)
class ExecutionVenueCapabilities:
    supported_order_types: frozenset[str]
    supported_actions: frozenset[TradeAction]
    supports_cancel: bool
    supports_update: bool
    supports_partial_fills: bool
    # Futures PAPER execution is phase C (docs/okx-futures-long-short.md);
    # until a venue declares FUTURES, futures orders fail closed here.
    supported_market_types: frozenset[MarketType] = frozenset(
        {MarketType.SPOT}
    )

    def validate(
        self,
        *,
        action: TradeAction,
        order_type: str,
        market_type: MarketType = MarketType.SPOT,
    ) -> None:
        if market_type not in self.supported_market_types:
            raise ExecutionVenueCapabilityError(
                "Execution venue does not support market type: "
                f"{market_type.value}"
            )
        normalized_order_type = str(order_type).strip().lower()
        if normalized_order_type not in self.supported_order_types:
            raise ExecutionVenueCapabilityError(
                "Execution venue does not support order type: "
                f"{normalized_order_type or '<empty>'}"
            )
        if action not in self.supported_actions:
            raise ExecutionVenueCapabilityError(
                "Execution venue does not support action: "
                f"{action.value}"
            )


class ExecutionVenue(Protocol):
    provider: str
    execution_mode: ExecutionMode
    simulated: bool
    capabilities: ExecutionVenueCapabilities

    async def execute_approved(
        self,
        *,
        repository: Any,
        agent: dict[str, Any],
        symbol: str,
        market_price_usd: Decimal,
        decision_id: Any,
        approval: Any,
        settings: Any,
        execution_context: ExecutionContext | None,
    ) -> bool:
        ...


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


class PaperExecutionVenue:
    provider = "paper"
    execution_mode = ExecutionMode.PAPER
    simulated = True
    capabilities = ExecutionVenueCapabilities(
        supported_order_types=frozenset({"market"}),
        supported_actions=frozenset(
            {
                TradeAction.BUY,
                TradeAction.SELL,
                TradeAction.CLOSE,
            }
        ),
        supports_cancel=False,
        supports_update=False,
        supports_partial_fills=False,
    )

    def __init__(self, *, market_venue: str | None = None) -> None:
        # The market-data venue whose prices this PAPER venue may fill at.
        # Spot PAPER bookkeeping still writes exchange='paper' (P1 changes no
        # rows); the venue only gates which price identity is accepted.
        self.market_venue = (
            str(market_venue).strip().lower() if market_venue else None
        )

    def configured_market_venue(self, settings: Any) -> str:
        if self.market_venue:
            return self.market_venue
        return str(
            getattr(settings, "market_data_provider", "") or ""
        ).strip().lower()

    async def execute_approved(
        self,
        *,
        repository: Any,
        agent: dict[str, Any],
        symbol: str,
        market_price_usd: Decimal,
        decision_id: Any,
        approval: Any,
        settings: Any,
        execution_context: ExecutionContext | None,
    ) -> bool:
        if not approval.approved or not approval.approved_action:
            return False

        self.capabilities.validate(
            action=approval.approved_action,
            order_type="market",
        )

        # Mandatory venue integrity check before any SPOT PAPER fill
        # (docs/multi-venue-masterplan.md section 2). A missing or
        # inconsistent context is NO_EXECUTION, never a default and never a
        # price from another exchange. Refusal returns False (the caller's
        # "not executed" path) and is logged with a stable code.
        venue = self.configured_market_venue(settings)
        try:
            assert_execution_matches_context(
                execution_context,
                venue=venue,
                symbol=symbol,
                market_type=MarketType.SPOT,
                action=approval.approved_action,
                execution_price=market_price_usd,
            )
        except VenueIntegrityError as exc:
            print(
                "[execution] NO_EXECUTION venue_integrity "
                f"code={exc.code} agent={agent.get('id')} "
                f"decision_id={decision_id} symbol={symbol} "
                f"venue={venue or '<none>'} "
                f"context_venue="
                f"{getattr(execution_context, 'venue', None) or '<none>'} "
                f"detail={exc.message}",
                flush=True,
            )
            return False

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
        average_entry = (
            _d(position.get("average_entry_price_usd"))
            if position
            else Decimal("0")
        )

        cash_balance = _d(account["cash_balance_usd"])
        fee = paper_spot_fee(settings)
        reserved_margin = _d(account.get("reserved_margin_usd"))
        deficit = _d(account.get("insolvency_deficit_usd"))
        if (
            approval.approved_action == TradeAction.BUY
            and (reserved_margin > Decimal("0") or deficit > Decimal("0"))
        ):
            # Futures margin is reserved from the same cash pool
            # (docs/okx-futures-long-short.md, "Capital model"). A SPOT BUY
            # may only spend free cash; with nothing reserved this check is
            # skipped and SPOT behaves exactly as before. The DB CHECK
            # reserved_margin_usd <= cash_balance_usd is the backstop.
            required_cash = approval.approved_notional_usd + (
                approval.approved_notional_usd
                * fee.fee_bps
                / Decimal("10000")
            )
            # An insolvency deficit is owed before cash backs a new buy
            # (the one free-capital rule, app.services.paper_capital).
            if required_cash > account_free_cash_usd(account):
                return False

        fill = execute_paper_order(
            PaperOrderRequest(
                agent_id=agent["id"],
                symbol=symbol,
                action=approval.approved_action,
                market_price_usd=market_price_usd,
                notional_usd=approval.approved_notional_usd,
                cash_balance_usd=cash_balance,
                position_quantity=quantity,
                average_entry_price_usd=average_entry,
                fee_bps=fee.fee_bps,
                fee_source=fee.source,
                slippage_bps=_d(settings.paper_slippage_bps),
                trading_style=str(agent["trading_style"]),
            )
        )
        if not fill.filled:
            return False

        await repository.apply_fill(
            decision_id=decision_id,
            agent=agent,
            fill=fill,
            approval=approval,
        )
        return True


def create_execution_venue(settings: Any) -> ExecutionVenue:
    provider = str(settings.exchange_provider).strip().lower()
    mode = settings.execution_mode
    if not isinstance(mode, ExecutionMode):
        mode = ExecutionMode(str(mode).strip().lower())

    if mode == ExecutionMode.PAPER:
        if provider != "paper":
            raise ExecutionVenueError(
                "PAPER execution provider is not implemented: "
                f"{provider or '<empty>'}"
            )
        return PaperExecutionVenue(
            market_venue=str(
                getattr(settings, "market_data_provider", "") or ""
            ).strip().lower()
            or None
        )

    raise ExecutionVenueError(
        f"{mode.value.upper()} execution provider is not implemented: "
        f"{provider or '<empty>'}"
    )


def require_paper_mode(mode: ExecutionMode) -> None:
    if mode != ExecutionMode.PAPER:
        raise ExecutionModeError(
            f"Paper execution is unavailable while execution mode is {mode.value}"
        )


__all__ = [
    "ExecutionModeError",
    "ExecutionVenue",
    "ExecutionVenueCapabilities",
    "ExecutionVenueCapabilityError",
    "ExecutionVenueError",
    "PaperExecutionVenue",
    "create_execution_venue",
    "require_paper_mode",
]
