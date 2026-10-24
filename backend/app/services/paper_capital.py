"""The one free-capital rule of the PAPER account (P3).

docs/multi-venue-inventory.md, "Gemensamt kapital och skydd (P3)", and
docs/okx-futures-long-short.md, "Capital model". SPOT and FUTURES draw on the
same ``paper_accounts.cash_balance_usd``; futures margin is reserved from it,
an insolvency deficit is owed before cash backs anything new, and an
unrealized futures LOSS reduces what a new entry may use (a gain never adds).

With nothing reserved, no deficit and no futures loss the result is exactly
``cash_balance_usd``, so a SPOT-only agent sees the same number as before.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

ZERO = Decimal("0")


def _d(value: Any) -> Decimal:
    if value is None:
        return ZERO
    return value if isinstance(value, Decimal) else Decimal(str(value))


def free_cash_usd(
    *,
    cash_balance_usd: Any,
    reserved_margin_usd: Any = ZERO,
    insolvency_deficit_usd: Any = ZERO,
    futures_unrealized_pnl_usd: Any = ZERO,
) -> Decimal:
    """Cash a new entry may use: cash - margin - deficit + futures loss."""
    cash = _d(cash_balance_usd)
    reserved = _d(reserved_margin_usd)
    deficit = _d(insolvency_deficit_usd)
    futures_loss = min(ZERO, _d(futures_unrealized_pnl_usd))
    if reserved <= ZERO and deficit <= ZERO and futures_loss == ZERO:
        return cash
    return max(ZERO, cash - max(ZERO, reserved) - max(ZERO, deficit) + futures_loss)


def account_free_cash_usd(
    account: dict[str, Any],
    *,
    futures_unrealized_pnl_usd: Any = ZERO,
) -> Decimal:
    """``free_cash_usd`` of a ``paper_accounts`` row."""
    return free_cash_usd(
        cash_balance_usd=account["cash_balance_usd"],
        reserved_margin_usd=account.get("reserved_margin_usd"),
        insolvency_deficit_usd=account.get("insolvency_deficit_usd"),
        futures_unrealized_pnl_usd=futures_unrealized_pnl_usd,
    )


def underlying_asset(symbol: Any) -> str:
    """The traded asset of a SPOT or FUTURES symbol (``BTC/USD:XPERP`` -> BTC).

    ``max_position_pct`` applies per underlying asset: a BTC SPOT position
    and a BTC futures position share one cap.
    """
    base = str(symbol or "").split(":", 1)[0].split("/", 1)[0].strip().upper()
    return "BTC" if base == "XBT" else base


__all__ = [
    "account_free_cash_usd",
    "free_cash_usd",
    "underlying_asset",
]
