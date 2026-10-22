from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from app.domain.models import (
    ExecutionMode,
    PaperOrderRequest,
    TradeAction,
)
from app.domain.trading import MarketType
from app.services.paper import execute_paper_order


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
    ) -> bool:
        if not approval.approved or not approval.approved_action:
            return False

        self.capabilities.validate(
            action=approval.approved_action,
            order_type="market",
        )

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
                * _d(settings.paper_fee_bps)
                / Decimal("10000")
            )
            # An insolvency deficit is owed before cash backs a new buy.
            if required_cash > cash_balance - reserved_margin - deficit:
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
                fee_bps=_d(settings.paper_fee_bps),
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
        return PaperExecutionVenue()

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
