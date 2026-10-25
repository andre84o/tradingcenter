"""Backtest fee per venue and market type (P8b).

docs/multi-venue-inventory.md, "Avgifter per börs i backtest (P8b)". One
owner for the fee a research backtest charges per side:

* Kraken SPOT history (the default, and every strategy version recorded
  before venue identity: NULL is Kraken SPOT) charges ``PAPER_FEE_BPS``,
  unless ``RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES``: then it charges the
  OKX FUTURES taker fee ``PAPER_FUTURES_TAKER_FEE_RATE`` (owner's decision
  2026-10-25: research tests whether a strategy works on Kraken's long
  history, but costs what PAPER and LIVE will pay on OKX, LONG and SHORT
  alike) and refuses while that rate is unset. The fee is part of the
  checkpoint fingerprint, so switching never reuses a checkpoint;
* OKX SPOT charges the operator-verified ``RESEARCH_OKX_SPOT_TAKER_FEE_RATE``;
* OKX FUTURES charges the operator-verified ``PAPER_FUTURES_TAKER_FEE_RATE``,
  the same rate futures PAPER fills use.

An unverified (unset) OKX rate refuses the backtest; there is no fallback to
the Kraken fee or to a guessed OKX schedule. Backtests fill as takers, the
conservative side, so maker rates are not used here.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

BPS_PER_RATE = Decimal("10000")


class BacktestFeeUnavailable(ValueError):
    """No verified fee for this venue and market type: fail closed."""

    def __init__(self, reason_code: str, market: str) -> None:
        super().__init__(f"{reason_code}: {market}")
        self.reason_code = reason_code
        self.market = market


@dataclass(frozen=True)
class BacktestFee:
    fee_bps: Decimal
    market: str
    source: str


def _market(venue: str | None, market_type: str | None) -> tuple[str, str]:
    if venue is None and market_type is None:
        return "kraken", "SPOT"
    return (
        str(venue or "").strip().lower(),
        str(market_type or "").strip().upper(),
    )


def backtest_fee(
    settings: Any,
    *,
    venue: str | None = None,
    market_type: str | None = None,
) -> BacktestFee:
    venue_name, market_name = _market(venue, market_type)
    market = f"{venue_name}:{market_name}"
    if market == "kraken:SPOT":
        if getattr(settings, "research_backtest_fee_market", "kraken:SPOT") != "okx:FUTURES":
            return BacktestFee(
                fee_bps=Decimal(str(settings.paper_fee_bps)),
                market=market,
                source="PAPER_FEE_BPS",
            )
        # Kraken prices, OKX costs; PAPER on Kraken still charges
        # PAPER_FEE_BPS in its own ledger, never through this function.
        rate = settings.paper_futures_taker_fee_rate
        source = "PAPER_FUTURES_TAKER_FEE_RATE (RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES)"
    elif market == "okx:SPOT":
        rate = settings.research_okx_spot_taker_fee_rate
        source = "RESEARCH_OKX_SPOT_TAKER_FEE_RATE"
    elif market == "okx:FUTURES":
        rate = settings.paper_futures_taker_fee_rate
        source = "PAPER_FUTURES_TAKER_FEE_RATE"
    else:
        raise BacktestFeeUnavailable("backtest_market_unsupported", market)
    if rate is None:
        raise BacktestFeeUnavailable(
            "backtest_fee_unverified",
            "okx:FUTURES" if market == "kraken:SPOT" else market,
        )
    return BacktestFee(
        fee_bps=Decimal(str(rate)) * BPS_PER_RATE,
        market=market,
        source=source,
    )


def backtest_fee_bps(
    settings: Any,
    *,
    venue: str | None = None,
    market_type: str | None = None,
) -> Decimal:
    return backtest_fee(settings, venue=venue, market_type=market_type).fee_bps


def _bps_text(value: Decimal) -> str:
    return format(value.normalize(), "f").replace(".", ",")


def research_cost_text(settings: Any) -> str:
    """The research backtest's cost per side and round trip, in Swedish, for
    the AI and explanation payloads: the same fee ``backtest_fee`` charges
    on Kraken SPOT history (OKX FUTURES taker with
    ``RESEARCH_BACKTEST_FEE_MARKET=okx:FUTURES``) plus ``PAPER_SLIPPAGE_BPS``.
    Never a hard-coded figure; an unverified fee says so instead of a guess."""
    slippage = Decimal(str(settings.paper_slippage_bps))
    try:
        fee = backtest_fee(settings)
    except BacktestFeeUnavailable:
        return f"avgift ej verifierad (OKX FUTURES); {_bps_text(slippage)} bps slippage per sida"
    label = "OKX FUTURES taker" if fee.source != "PAPER_FEE_BPS" else "Kraken PAPER"
    round_trip = ((fee.fee_bps + slippage) * 2 / Decimal(100)).quantize(Decimal("0.01"))
    return (
        f"{_bps_text(fee.fee_bps)} bps avgift ({label}) + {_bps_text(slippage)} bps slippage "
        f"per sida ({format(round_trip, "f").replace(".", ",")} % tur och retur)"
    )
