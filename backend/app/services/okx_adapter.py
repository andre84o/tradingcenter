from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any


BPS = Decimal("10000")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")
ZERO = Decimal("0")


class VenueShadowError(ValueError):
    pass


@dataclass(frozen=True)
class VenueProfile:
    venue: str
    profile_version: str
    liquidity_mode: str
    fee_bps: Decimal
    slippage_bps: Decimal
    fee_source: str
    slippage_source: str

    def __post_init__(self) -> None:
        if self.liquidity_mode not in {"maker", "taker"}:
            raise VenueShadowError(
                "liquidity_mode must be maker or taker"
            )
        if self.fee_bps < ZERO or self.slippage_bps < ZERO:
            raise VenueShadowError(
                "fee_bps and slippage_bps cannot be negative"
            )


@dataclass(frozen=True)
class OKXAdapter:
    """Non-executing OKX EEA PAPER venue-economics adapter."""

    maker_fee_bps: Decimal = Decimal("10")
    taker_fee_bps: Decimal = Decimal("20")
    slippage_bps: Decimal = Decimal("5")
    profile_version: str = (
        "okx-eea-spot-regular-2026-09-25-v1"
    )
    fee_source: str = (
        "OKX Europe EEA regular spot-only fee schedule "
        "effective 2026-09-25"
    )
    slippage_source: str = (
        "TradingCenter provisional PAPER assumption; "
        "replace with OKX BBO/depth evidence before execution use"
    )

    @property
    def venue(self) -> str:
        return "okx"

    @property
    def execution_authority(self) -> bool:
        return False

    def profile(
        self,
        *,
        liquidity_mode: str = "taker",
    ) -> VenueProfile:
        normalized = liquidity_mode.strip().lower()
        if normalized == "maker":
            fee_bps = self.maker_fee_bps
        elif normalized == "taker":
            fee_bps = self.taker_fee_bps
        else:
            raise VenueShadowError(
                "OKX liquidity_mode must be maker or taker"
            )
        return VenueProfile(
            venue=self.venue,
            profile_version=self.profile_version,
            liquidity_mode=normalized,
            fee_bps=fee_bps,
            slippage_bps=self.slippage_bps,
            fee_source=self.fee_source,
            slippage_source=self.slippage_source,
        )


def _d(value: Any, *, field: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise VenueShadowError(
            f"Invalid decimal for {field}"
        ) from exc
    if not parsed.is_finite():
        raise VenueShadowError(
            f"Non-finite decimal for {field}"
        )
    return parsed


def simulate_closed_long_episode(
    *,
    trade_learning_outcome_id: str,
    symbol: str,
    source_market_exchange: str,
    market_entry_price_usd: Any,
    market_exit_price_usd: Any,
    entry_notional_usd: Any,
    entry_ai_cost_usd: Any,
    actual_entry_cash_out_usd: Any,
    actual_economic_pnl_usd: Any,
    profile: VenueProfile,
) -> dict[str, Any]:
    market_entry = _d(
        market_entry_price_usd,
        field="market_entry_price_usd",
    )
    market_exit = _d(
        market_exit_price_usd,
        field="market_exit_price_usd",
    )
    entry_notional = _d(
        entry_notional_usd,
        field="entry_notional_usd",
    )
    ai_cost = _d(
        entry_ai_cost_usd,
        field="entry_ai_cost_usd",
    )
    actual_entry_cash = _d(
        actual_entry_cash_out_usd,
        field="actual_entry_cash_out_usd",
    )
    actual_economic_pnl = _d(
        actual_economic_pnl_usd,
        field="actual_economic_pnl_usd",
    )

    if (
        market_entry <= ZERO
        or market_exit <= ZERO
        or entry_notional <= ZERO
        or actual_entry_cash <= ZERO
        or ai_cost < ZERO
    ):
        raise VenueShadowError(
            "Venue shadow requires positive market prices, "
            "entry notional and actual entry cash, with non-negative AI cost"
        )

    fee_ratio = profile.fee_bps / BPS
    slippage_ratio = profile.slippage_bps / BPS

    simulated_entry_fill = market_entry * (
        ONE + slippage_ratio
    )
    gross_entry_quantity = (
        entry_notional / simulated_entry_fill
    )
    # OKX Spot feeType=0 is the default: buy fees are taken
    # from the received base asset, not as extra quote cash.
    simulated_buy_fee_quantity = (
        gross_entry_quantity * fee_ratio
    )
    simulated_quantity = (
        gross_entry_quantity - simulated_buy_fee_quantity
    )
    simulated_entry_cash = entry_notional

    simulated_exit_fill = market_exit * (
        ONE - slippage_ratio
    )
    if simulated_exit_fill <= ZERO:
        raise VenueShadowError(
            "Venue shadow produced non-positive exit fill"
        )
    simulated_exit_notional = (
        simulated_quantity * simulated_exit_fill
    )
    simulated_exit_fee = (
        simulated_exit_notional * fee_ratio
    )
    simulated_exit_cash = (
        simulated_exit_notional - simulated_exit_fee
    )

    simulated_net_pnl = (
        simulated_exit_cash - simulated_entry_cash
    )
    simulated_net_return = (
        simulated_net_pnl
        / simulated_entry_cash
        * ONE_HUNDRED
    )
    simulated_economic_pnl = (
        simulated_net_pnl - ai_cost
    )
    simulated_economic_return = (
        simulated_economic_pnl
        / simulated_entry_cash
        * ONE_HUNDRED
    )

    market_reference_return = (
        market_exit / market_entry - ONE
    ) * ONE_HUNDRED
    total_friction = (
        market_reference_return
        - simulated_economic_return
    )
    actual_economic_return = (
        actual_economic_pnl
        / actual_entry_cash
        * ONE_HUNDRED
    )
    improvement = (
        simulated_economic_return
        - actual_economic_return
    )

    return {
        "trade_learning_outcome_id": trade_learning_outcome_id,
        "symbol": symbol,
        "venue": profile.venue,
        "profile_version": profile.profile_version,
        "liquidity_mode": profile.liquidity_mode,
        "source_market_exchange": source_market_exchange,
        "fee_bps": profile.fee_bps,
        "slippage_bps": profile.slippage_bps,
        "market_entry_price_usd": market_entry,
        "market_exit_price_usd": market_exit,
        "entry_notional_usd": entry_notional,
        "simulated_entry_fill_price_usd": (
            simulated_entry_fill
        ),
        "simulated_exit_fill_price_usd": (
            simulated_exit_fill
        ),
        "simulated_entry_cash_out_usd": (
            simulated_entry_cash
        ),
        "simulated_exit_cash_in_usd": (
            simulated_exit_cash
        ),
        "simulated_net_pnl_usd": simulated_net_pnl,
        "simulated_net_return_pct": simulated_net_return,
        "entry_ai_cost_usd": ai_cost,
        "simulated_economic_pnl_usd": (
            simulated_economic_pnl
        ),
        "simulated_economic_return_pct": (
            simulated_economic_return
        ),
        "market_reference_return_pct": (
            market_reference_return
        ),
        "simulated_total_friction_pct": total_friction,
        "actual_economic_return_pct": (
            actual_economic_return
        ),
        "improvement_vs_actual_economic_pct": improvement,
        "provenance": {
            "descriptive_only": True,
            "fee_semantics": (
                "okx_spot_fee_type_0_receive_currency"
            ),
            "execution_authority": False,
            "source_market_exchange": source_market_exchange,
            "market_path_semantics": (
                "reconstructed_pre_slippage_prices_from_"
                "persisted_source_exchange_fills"
            ),
            "fee_source": profile.fee_source,
            "slippage_source": profile.slippage_source,
            "same_signal_same_market_path": True,
            "alternative_venue_orderbook_replayed": False,
        },
    }


__all__ = [
    "OKXAdapter",
    "VenueProfile",
    "VenueShadowError",
    "simulate_closed_long_episode",
]
