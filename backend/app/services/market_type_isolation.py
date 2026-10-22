"""SPOT/FUTURES isolation and the shared PAPER capital base.

Migration 107/108 put FUTURES rows (``BTC/USD:XPERP``) into the same
``paper_positions``, ``position_episodes``, ``execution_orders``,
``execution_fills`` and ``trades`` tables as SPOT. Every reader with SPOT
semantics (long-only episode reconstruction, protective exits, learning,
replay) must ignore them; readers of the shared capital base (equity, colony
exposure, available cash) must count them correctly
(docs/okx-futures-long-short.md, "Isolated margin and cash").

Pure helpers only: no I/O, no execution. A row without ``market_type`` is a
legacy/Supabase SPOT row unless its symbol carries the futures ``:KIND``
suffix, which is never a SPOT symbol (migration 107 CHECKs).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Iterable, Mapping

SPOT = "SPOT"
FUTURES = "FUTURES"
ZERO = Decimal("0")


class CapitalBaseError(ValueError):
    """The stored capital base is inconsistent; callers must fail closed."""


def _d(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def is_futures_symbol(symbol: Any) -> bool:
    return ":" in str(symbol or "")


def is_futures_row(row: Mapping[str, Any]) -> bool:
    market_type = str(row.get("market_type") or "").strip().upper()
    return market_type == FUTURES or is_futures_symbol(row.get("symbol"))


def spot_rows_only(
    rows: Iterable[Mapping[str, Any]] | None,
) -> list[Any]:
    return [row for row in rows or [] if not is_futures_row(row)]


def futures_rows_only(
    rows: Iterable[Mapping[str, Any]] | None,
) -> list[Any]:
    return [row for row in rows or [] if is_futures_row(row)]


def spot_symbol_items(values: Mapping[str, Any]) -> dict[str, Any]:
    """Drop futures symbol keys from a ``{symbol: value}`` mapping."""
    return {
        symbol: value
        for symbol, value in values.items()
        if not is_futures_symbol(symbol)
    }


def futures_position_notional_usd(row: Mapping[str, Any]) -> Decimal:
    """|base quantity| × last mark, or × entry price while unmarked."""
    quantity = abs(_d(row.get("quantity")) or ZERO)
    mark = _d(row.get("last_mark_price"))
    price = (
        mark
        if mark is not None and mark > ZERO
        else _d(row.get("average_entry_price_usd")) or ZERO
    )
    if price < ZERO:
        raise CapitalBaseError(
            f"Negative futures price for {row.get('symbol')}"
        )
    return quantity * price


@dataclass(frozen=True)
class FuturesCapitalSummary:
    positions: int
    unrealized_pnl_usd: Decimal
    notional_usd: Decimal
    initial_margin_usd: Decimal
    # Open positions without a stored unrealized PnL (never marked yet);
    # they count as 0 in equity and are reported, never hidden.
    unmarked_positions: int

    def as_audit(self) -> dict[str, Any]:
        return {
            "futures_positions": self.positions,
            "futures_unrealized_pnl_usd": str(self.unrealized_pnl_usd),
            "futures_notional_usd": str(self.notional_usd),
            "futures_initial_margin_usd": str(self.initial_margin_usd),
            "futures_unmarked_positions": self.unmarked_positions,
        }


EMPTY_FUTURES_SUMMARY = FuturesCapitalSummary(
    positions=0,
    unrealized_pnl_usd=ZERO,
    notional_usd=ZERO,
    initial_margin_usd=ZERO,
    unmarked_positions=0,
)


def summarize_futures_positions(
    rows: Iterable[Mapping[str, Any]] | None,
) -> FuturesCapitalSummary:
    positions = 0
    unrealized = ZERO
    notional = ZERO
    margin = ZERO
    unmarked = 0
    for row in futures_rows_only(rows):
        if (_d(row.get("quantity")) or ZERO) == ZERO:
            continue
        positions += 1
        value = _d(row.get("unrealized_pnl_usd"))
        if value is None:
            unmarked += 1
        else:
            unrealized += value
        notional += futures_position_notional_usd(row)
        margin += _d(row.get("initial_margin_usd")) or ZERO
    return FuturesCapitalSummary(
        positions=positions,
        unrealized_pnl_usd=unrealized,
        notional_usd=notional,
        initial_margin_usd=margin,
        unmarked_positions=unmarked,
    )


def available_cash_usd(
    *,
    cash_balance_usd: Decimal,
    reserved_margin_usd: Decimal | None,
) -> Decimal:
    """Cash a SPOT buy (or new futures margin) may use: cash − reserved.

    Reserved margin is already inside cash (decision 3, no double
    counting). An inconsistent account (reserved < 0 or > cash, which the
    database forbids) is refused instead of being clamped.
    """
    reserved = reserved_margin_usd or ZERO
    if reserved < ZERO or reserved > cash_balance_usd:
        raise CapitalBaseError(
            "reserved_margin_usd outside [0, cash_balance_usd]: "
            f"reserved={reserved} cash={cash_balance_usd}"
        )
    return cash_balance_usd - reserved


def agent_equity_usd(
    *,
    cash_balance_usd: Decimal,
    spot_market_value_usd: Decimal,
    futures_unrealized_pnl_usd: Decimal,
    cumulative_funding_fee_usd: Decimal,
    cumulative_data_cost_usd: Decimal,
    futures_deficit_usd: Decimal,
) -> tuple[Decimal, Decimal]:
    """(gross, net) agent equity on the shared capital base.

    gross = cash + Σ spot market value + Σ futures unrealized PnL
    net   = max(0, gross − funding fees − data cost − futures deficit)

    Futures notional is never equity; isolated margin is already in cash.
    Futures funding is settled in cash and is not part of
    ``cumulative_funding_fee_usd``. AI cost never reduces trading equity.
    With no futures rows and no deficit this is exactly the SPOT formula.
    """
    if futures_deficit_usd < ZERO:
        raise CapitalBaseError("futures_deficit_usd must not be negative")
    gross = (
        cash_balance_usd
        + spot_market_value_usd
        + futures_unrealized_pnl_usd
    )
    net = max(
        ZERO,
        gross
        - cumulative_funding_fee_usd
        - cumulative_data_cost_usd
        - futures_deficit_usd,
    )
    return gross, net
