from decimal import Decimal

from app.domain.models import PaperFill, PaperOrderRequest, TradeAction

BPS = Decimal("10000")
ZERO = Decimal("0")


class PaperTradeError(ValueError):
    pass


def _fee(notional_usd: Decimal, fee_bps: Decimal) -> Decimal:
    return notional_usd * fee_bps / BPS


def paper_fill_price(
    market_price_usd: Decimal,
    action: TradeAction,
    slippage_bps: Decimal,
) -> Decimal:
    ratio = slippage_bps / BPS

    if action == TradeAction.BUY:
        return market_price_usd * (Decimal("1") + ratio)

    return market_price_usd * (Decimal("1") - ratio)


def execute_paper_order(order: PaperOrderRequest) -> PaperFill:
    if order.action == TradeAction.HOLD:
        return PaperFill(
            agent_id=order.agent_id,
            symbol=order.symbol,
            action=order.action,
            filled=False,
            quantity=ZERO,
            market_price_usd=order.market_price_usd,
            fill_price_usd=order.market_price_usd,
            gross_notional_usd=ZERO,
            exchange_fee_usd=ZERO,
            slippage_cost_usd=ZERO,
            realized_pnl_usd=ZERO,
            cash_balance_before_usd=order.cash_balance_usd,
            cash_balance_after_usd=order.cash_balance_usd,
            position_quantity_before=order.position_quantity,
            position_quantity_after=order.position_quantity,
            average_entry_price_before_usd=order.average_entry_price_usd,
            average_entry_price_after_usd=order.average_entry_price_usd,
        )

    fill_price = paper_fill_price(
        order.market_price_usd,
        order.action,
        order.slippage_bps,
    )

    if order.action == TradeAction.BUY:
        quantity = order.notional_usd / fill_price
        fee_usd = _fee(order.notional_usd, order.fee_bps)
        required_cash = order.notional_usd + fee_usd

        if required_cash > order.cash_balance_usd:
            raise PaperTradeError("Insufficient paper cash for BUY")
        # Futures isolated margin stays in cash but is not spendable.
        available_cash = order.cash_balance_usd - order.reserved_margin_usd
        if required_cash > available_cash:
            raise PaperTradeError(
                "Insufficient available paper cash for BUY: "
                f"{order.reserved_margin_usd} USD is reserved as futures margin"
            )

        new_quantity = order.position_quantity + quantity
        previous_cost_basis = (
            order.position_quantity * order.average_entry_price_usd
        )
        new_cost_basis = previous_cost_basis + (quantity * fill_price)
        new_average = new_cost_basis / new_quantity

        slippage_cost = quantity * (
            fill_price - order.market_price_usd
        )

        return PaperFill(
            agent_id=order.agent_id,
            symbol=order.symbol,
            action=order.action,
            filled=True,
            quantity=quantity,
            market_price_usd=order.market_price_usd,
            fill_price_usd=fill_price,
            gross_notional_usd=order.notional_usd,
            exchange_fee_usd=fee_usd,
            slippage_cost_usd=slippage_cost,
            realized_pnl_usd=ZERO,
            cash_balance_before_usd=order.cash_balance_usd,
            cash_balance_after_usd=order.cash_balance_usd - required_cash,
            position_quantity_before=order.position_quantity,
            position_quantity_after=new_quantity,
            average_entry_price_before_usd=order.average_entry_price_usd,
            average_entry_price_after_usd=new_average,
        )

    if order.action == TradeAction.CLOSE:
        quantity = order.position_quantity
        gross_notional = quantity * fill_price
    else:
        quantity = order.notional_usd / fill_price
        gross_notional = order.notional_usd

        if quantity > order.position_quantity:
            raise PaperTradeError("SELL exceeds the open paper position")

    fee_usd = _fee(gross_notional, order.fee_bps)
    proceeds = gross_notional - fee_usd
    realized_pnl = (
        (fill_price - order.average_entry_price_usd) * quantity
        - fee_usd
    )
    slippage_cost = quantity * (
        order.market_price_usd - fill_price
    )
    remaining_quantity = order.position_quantity - quantity
    remaining_average = (
        order.average_entry_price_usd
        if remaining_quantity > ZERO
        else ZERO
    )

    return PaperFill(
        agent_id=order.agent_id,
        symbol=order.symbol,
        action=order.action,
        filled=True,
        quantity=quantity,
        market_price_usd=order.market_price_usd,
        fill_price_usd=fill_price,
        gross_notional_usd=gross_notional,
        exchange_fee_usd=fee_usd,
        slippage_cost_usd=slippage_cost,
        realized_pnl_usd=realized_pnl,
        cash_balance_before_usd=order.cash_balance_usd,
        cash_balance_after_usd=order.cash_balance_usd + proceeds,
        position_quantity_before=order.position_quantity,
        position_quantity_after=remaining_quantity,
        average_entry_price_before_usd=order.average_entry_price_usd,
        average_entry_price_after_usd=remaining_average,
    )
