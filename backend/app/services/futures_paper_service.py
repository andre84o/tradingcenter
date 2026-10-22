"""Futures PAPER service: market data -> Risk Guard -> engine -> persistence.

docs/okx-futures-long-short.md, "Phase C: execution model". This module only
wires existing parts together:

* ``FuturesMarketData`` supplies verified contract terms, a quote with an
  order book, an FX quote and published funding rates. ``OKXFuturesMarketData``
  reads OKX (phase B adapter) and the existing USDC/USD oracle;
  ``FixtureFuturesMarketData`` supplies the same data from fixtures when live
  sources are off (tests, development). Missing or failing data is reported,
  never replaced by an invented value.
* ``FuturesPaperService.place_order`` evaluates the futures Risk Guard and
  books the order through ``execute_futures_order``, which re-runs the pure
  engine on the locked account/position state.
* ``FuturesPaperService.run_maintenance_once`` marks open positions to
  market, books due funding periods and liquidates positions whose margin
  falls to maintenance. It runs regardless of the execution flag, because
  open positions must stay managed.

Nothing here grants a permission, places a LIVE order or is called by the
colony's decision loop: phase C builds the capability only.
"""
from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Callable, Mapping, Protocol
from uuid import UUID, uuid4

from app.domain.futures_paper import (
    FuturesContractTerms,
    FuturesExecutionError,
    FuturesOrderRequest,
    FuturesPositionState,
    FuturesQuote,
    FxQuote,
    BookLevel,
)
from app.domain.trading import PositionEffect
from app.services.clock import utc_now
from app.services.futures_risk import (
    FuturesRiskContext,
    FuturesRiskLimits,
    evaluate_futures_risk,
)
from app.services.market_data.okx_futures import (
    OKXFuturesError,
    OKXFuturesPublicClient,
    OKXReadOnlyAccountClient,
    assess_market_quality,
    read_only_credentials_from_settings,
)
from app.services import paper_futures

ZERO = Decimal("0")
IDENTITY_FX_SOURCE = "identity"


# Market data ---------------------------------------------------------------


class FuturesMarketData(Protocol):
    async def contract_terms(
        self, symbol: str, *, now: datetime, reduce_only: bool = False
    ) -> FuturesContractTerms: ...

    async def quote(self, symbol: str, *, now: datetime) -> FuturesQuote: ...

    async def fx(self, currency: str, *, now: datetime) -> FxQuote: ...

    async def funding_observation(
        self, symbol: str, funding_time: datetime
    ) -> "FundingRateObservation | None": ...


@dataclass(frozen=True)
class FundingRateObservation:
    """The published rate OKX applied at ``funding_time`` and the mark."""

    funding_time: datetime
    funding_rate: Decimal
    mark_price: Decimal
    mark_observed_at: datetime
    source: str


def identity_usd_quote(now: datetime) -> FxQuote:
    return FxQuote(
        currency="USD",
        bid=Decimal("1"),
        ask=Decimal("1"),
        observed_at=now,
        source=IDENTITY_FX_SOURCE,
    )


class FixtureFuturesMarketData:
    """Deterministic market data from fixtures, for tests and development.

    Holds exactly what it is given; a symbol, currency or funding time
    without a fixture raises, like an unavailable live source would.
    """

    def __init__(
        self,
        *,
        terms: Mapping[str, FuturesContractTerms],
        quotes: Mapping[str, FuturesQuote],
        fx: Mapping[str, FxQuote],
        funding: Mapping[tuple[str, datetime], FundingRateObservation]
        | None = None,
    ) -> None:
        self._terms = dict(terms)
        self._quotes = dict(quotes)
        self._fx = dict(fx)
        self._funding = dict(funding or {})

    def set_quote(self, symbol: str, quote: FuturesQuote) -> None:
        self._quotes[symbol] = quote

    def set_fx(self, currency: str, quote: FxQuote) -> None:
        self._fx[currency] = quote

    def set_funding(self, symbol: str, observation: FundingRateObservation) -> None:
        self._funding[(symbol, observation.funding_time)] = observation

    async def contract_terms(
        self, symbol: str, *, now: datetime, reduce_only: bool = False
    ) -> FuturesContractTerms:
        try:
            return self._terms[symbol]
        except KeyError as exc:
            raise FuturesExecutionError("contract_terms_unavailable", symbol) from exc

    async def quote(self, symbol: str, *, now: datetime) -> FuturesQuote:
        try:
            return self._quotes[symbol]
        except KeyError as exc:
            raise FuturesExecutionError("quote_unavailable", symbol) from exc

    async def fx(self, currency: str, *, now: datetime) -> FxQuote:
        if currency == "USD":
            return identity_usd_quote(now)
        try:
            return self._fx[currency]
        except KeyError as exc:
            raise FuturesExecutionError("fx_unavailable", currency) from exc

    async def funding_observation(
        self, symbol: str, funding_time: datetime
    ) -> FundingRateObservation | None:
        return self._funding.get((symbol, funding_time))


class OKXFuturesMarketData:
    """Live OKX EEA data (phase B adapter) plus the USDC/USD oracle.

    Contract terms are rebuilt at most every ``OKX_FUTURES_TERMS_REFRESH_SECONDS``
    from the public instrument, the signed account view (settlement currency,
    fee group), the position tiers, the account trade fee and the funding
    observation, then validated by ``paper_futures.build_contract_terms``.
    Every snapshot read is persisted for audit and for the funding ledger.
    """

    def __init__(
        self,
        *,
        settings: Any,
        public: OKXFuturesPublicClient,
        account: OKXReadOnlyAccountClient | None,
        usdc_oracle: Any,
        market_repository: Any,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.public = public
        self.account = account
        self.usdc_oracle = usdc_oracle
        self.market_repository = market_repository
        self._monotonic = monotonic
        self._terms: dict[str, tuple[float, FuturesContractTerms]] = {}

    @classmethod
    def from_settings(
        cls,
        settings: Any,
        *,
        market_repository: Any,
        usdc_oracle: Any,
    ) -> "OKXFuturesMarketData":
        common = {
            "base_url": settings.okx_api_url,
            "user_agent": settings.okx_http_user_agent,
        }
        account = None
        if settings.okx_futures_account_read_enabled:
            account = OKXReadOnlyAccountClient(
                credentials=read_only_credentials_from_settings(settings),
                **common,
            )
        return cls(
            settings=settings,
            public=OKXFuturesPublicClient(**common),
            account=account,
            usdc_oracle=usdc_oracle,
            market_repository=market_repository,
        )

    async def contract_terms(
        self, symbol: str, *, now: datetime, reduce_only: bool = False
    ) -> FuturesContractTerms:
        """``reduce_only`` tolerates only the blockers that must never trap an
        open position (near expiry, unknown funding); see
        ``paper_futures.build_contract_terms``."""
        key = f"{symbol}|reduce_only={reduce_only}"
        cached = self._terms.get(key)
        refresh = float(self.settings.okx_futures_terms_refresh_seconds)
        if cached is not None and self._monotonic() - cached[0] < refresh:
            return cached[1]
        if self.account is None:
            raise FuturesExecutionError(
                "account_instrument_view_missing",
                "OKX_FUTURES_ACCOUNT_READ_ENABLED is required for settlement "
                "currency and fee group",
            )
        try:
            pin = self.settings.okx_futures_instrument_pin_map.get(symbol)
            public = await self.public.resolve(symbol, pinned_instrument_id=pin)
            account = await self.account.fetch_account_instrument(public)
            tiers = await self.public.fetch_position_tiers(public)
            fees = await self.account.fetch_trade_fee_rows(public)
            snapshot = await self.public.fetch_market_snapshot(public, now=lambda: now)
        except OKXFuturesError as exc:
            raise FuturesExecutionError(exc.code, str(exc)) from exc
        terms = paper_futures.build_contract_terms(
            public,
            account,
            tiers,
            fees,
            snapshot.funding,
            operator_funding_model=self.settings.okx_futures_funding_model,
            verified_settle_currencies=(
                self.settings.okx_futures_verified_settle_currency_set
            ),
            now=now,
            reduce_only=reduce_only,
        )
        await self.market_repository.save_futures_instrument_snapshot(
            account.snapshot_row(observed_at=now)
        )
        self._terms[key] = (self._monotonic(), terms)
        return terms

    async def quote(self, symbol: str, *, now: datetime) -> FuturesQuote:
        terms = await self.contract_terms(symbol, now=now, reduce_only=True)
        try:
            spec = await self.public.resolve(
                symbol,
                pinned_instrument_id=terms.instrument_id,
            )
            snapshot = await self.public.fetch_market_snapshot(spec, now=lambda: now)
            book = await self.public.fetch_order_book(
                spec, levels=int(self.settings.paper_futures_book_levels),
            )
        except OKXFuturesError as exc:
            raise FuturesExecutionError(exc.code, str(exc)) from exc
        quality = assess_market_quality(
            snapshot,
            now=now,
            max_age_seconds=Decimal(str(self.settings.okx_futures_max_market_age_seconds)),
        )
        await self.market_repository.save_futures_market_snapshot(
            snapshot.snapshot_row(quality=quality)
        )
        if snapshot.bid_price is None or snapshot.ask_price is None:
            raise FuturesExecutionError("bid_ask_missing", symbol)
        return FuturesQuote(
            instrument_id=spec.instrument_id,
            bid=snapshot.bid_price,
            ask=snapshot.ask_price,
            quote_observed_at=snapshot.quote_observed_at or snapshot.observed_at,
            mark=snapshot.mark_price,
            mark_observed_at=snapshot.mark_observed_at,
            bids=tuple(BookLevel(level["price"], level["contracts"]) for level in book["bids"]),
            asks=tuple(BookLevel(level["price"], level["contracts"]) for level in book["asks"]),
            book_observed_at=book["observed_at"],
            index=snapshot.index_price,
            index_observed_at=snapshot.index_observed_at,
        )

    async def fx(self, currency: str, *, now: datetime) -> FxQuote:
        if currency == "USD":
            return identity_usd_quote(now)
        if currency != "USDC":
            raise FuturesExecutionError("fx_unavailable", currency)
        try:
            quote = await self.usdc_oracle.get_quote()
        except Exception as exc:
            raise FuturesExecutionError("fx_unavailable", type(exc).__name__) from exc
        return FxQuote(
            currency="USDC",
            bid=quote.bid,
            ask=quote.ask,
            observed_at=quote.observed_at,
            source=quote.source,
        )

    async def funding_observation(
        self, symbol: str, funding_time: datetime
    ) -> FundingRateObservation | None:
        row = await self.market_repository.funding_rate_for(
            internal_symbol=symbol, funding_time=funding_time,
        )
        if row is None:
            return None
        return FundingRateObservation(
            funding_time=funding_time,
            funding_rate=Decimal(str(row["funding_rate"])),
            mark_price=Decimal(str(row["mark_price"])),
            mark_observed_at=row["mark_observed_at"],
            source=f"futures_market_snapshots:{row['id']}",
        )


# Service -------------------------------------------------------------------


def risk_limits_from_settings(settings: Any) -> FuturesRiskLimits:
    return FuturesRiskLimits(
        execution_enabled=bool(settings.paper_futures_execution_enabled),
        max_gross_exposure_multiple=Decimal(
            str(settings.paper_futures_max_gross_exposure_multiple)
        ),
        min_liquidation_distance_pct=Decimal(
            str(settings.paper_futures_min_liquidation_distance_pct)
        ),
        stress_move_pct=Decimal(str(settings.paper_futures_stress_move_pct)),
        market_max_age_seconds=Decimal(
            str(settings.okx_futures_max_market_age_seconds)
        ),
        reduce_max_quote_age_seconds=Decimal(
            str(settings.paper_futures_reduce_max_quote_age_seconds)
        ),
        fx_max_age_seconds=Decimal(str(settings.paper_futures_fx_max_age_seconds)),
        max_book_participation=Decimal(
            str(settings.paper_futures_max_book_participation)
        ),
        colony_max_total_exposure_pct=Decimal(
            str(settings.colony_max_total_exposure_pct)
        ),
        colony_max_daily_loss_pct=Decimal(str(settings.colony_max_daily_loss_pct)),
    )


def _d(value: Any) -> Decimal:
    return Decimal(str(value if value is not None else "0"))


class FuturesPaperService:
    def __init__(
        self,
        *,
        settings: Any,
        repository: Any,
        market_data: FuturesMarketData,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.market_data = market_data
        self.clock = clock
        self.limits = risk_limits_from_settings(settings)

    # -- data collection -------------------------------------------------

    async def _market(
        self, symbol: str, *, now: datetime, reduce_only: bool = False
    ) -> tuple[FuturesContractTerms | None, str | None, FuturesQuote | None, FxQuote | None, list[str]]:
        problems: list[str] = []
        terms = quote = fx = None
        terms_error = None
        try:
            terms = await self.market_data.contract_terms(
                symbol, now=now, reduce_only=reduce_only,
            )
        except (FuturesExecutionError, OKXFuturesError) as exc:
            terms_error = exc.code
            problems.append(f"terms:{exc.code}")
        try:
            quote = await self.market_data.quote(symbol, now=now)
        except (FuturesExecutionError, OKXFuturesError) as exc:
            problems.append(f"quote:{exc.code}")
        if terms is not None:
            try:
                fx = await self.market_data.fx(terms.settle_currency, now=now)
            except (FuturesExecutionError, OKXFuturesError) as exc:
                problems.append(f"fx:{exc.code}")
        return terms, terms_error, quote, fx, problems

    async def _spot_market_value_usd(self, agent_id: Any) -> Decimal:
        exchange = self.settings.market_data_provider
        total = ZERO
        for position in await self.repository.get_open_positions(agent_id):
            if str(position.get("market_type") or "SPOT") != "SPOT":
                continue
            price = await self.repository.get_latest_market_price(
                exchange=exchange, symbol=str(position["symbol"]),
            )
            total += _d(position["quantity"]) * price
        return total

    async def _futures_book(
        self, agent_id: Any, *, exclude_symbol: str | None, now: datetime
    ) -> tuple[Decimal, Decimal, list[str]]:
        """(unrealized PnL of all futures, notional of the others, problems)."""
        unrealized = ZERO
        notional = ZERO
        problems: list[str] = []
        for position in await self.repository.list_open_futures_positions(agent_id):
            terms, _, quote, fx, missing = await self._market(
                position.symbol, now=now, reduce_only=True,
            )
            if terms is None or quote is None or fx is None:
                problems.extend(f"{position.symbol}:{item}" for item in missing)
                continue
            try:
                health = paper_futures.margin_health(
                    position, terms, quote, fx,
                    now=now,
                    fx_max_age_seconds=self.limits.fx_max_age_seconds,
                    mark_max_age_seconds=self.limits.market_max_age_seconds,
                )
            except FuturesExecutionError as exc:
                problems.append(f"{position.symbol}:{exc.code}")
                continue
            unrealized += health.unrealized_pnl_usd
            if position.symbol != exclude_symbol:
                base = paper_futures.base_quantity(terms, position.contracts)
                notional += base * quote.mark * fx.ask
        return unrealized, notional, problems

    async def _colony_risk(self) -> dict[str, Decimal]:
        result = {"start": ZERO, "current": ZERO, "exposure": ZERO}
        if self.limits.colony_max_daily_loss_pct <= 0 and self.limits.colony_max_total_exposure_pct <= 0:
            return result
        risk_date = self.clock().date()
        current = await self.repository.get_colony_risk_net_equity(risk_date=risk_date)
        result["current"] = current
        result["start"] = current
        if self.limits.colony_max_daily_loss_pct > 0:
            result["start"] = await self.repository.get_or_create_colony_daily_baseline(
                risk_date=risk_date, starting_net_equity_usd=current,
            )
        if self.limits.colony_max_total_exposure_pct > 0:
            result["exposure"] = await self.repository.get_colony_total_exposure_usd(
                exchange=self.settings.market_data_provider,
            )
        return result

    # -- orders ----------------------------------------------------------

    async def place_order(
        self,
        *,
        agent_id: UUID,
        request: FuturesOrderRequest,
        decision_id: UUID,
        rationale: str = "",
        strategy_snapshot: Mapping[str, Any] | None = None,
    ) -> Any:
        """Risk-check and book one IOC order. Idempotent per ``decision_id``."""
        now = self.clock()
        if request.agent_id != agent_id:
            raise FuturesExecutionError("agent_mismatch")
        # Execution parameters come from settings, never from the caller.
        request = dataclasses.replace(
            request,
            max_book_participation=self.limits.max_book_participation,
            extra_slippage_bps=_d(self.settings.paper_futures_extra_slippage_bps),
            liquidity="taker",
            liquidation=False,
        )
        agent = await self.repository.get_agent(agent_id)
        permissions = await self.repository.get_agent_trading_permissions(agent_id)
        account = await self.repository.get_futures_account_state(agent_id)
        position = await self.repository.get_futures_position(agent_id, request.symbol)
        reducing = request.effect in (PositionEffect.REDUCE, PositionEffect.CLOSE)
        terms, terms_error, quote, fx, problems = await self._market(
            request.symbol, now=now, reduce_only=reducing,
        )
        spot_value = await self._spot_market_value_usd(agent_id)
        unrealized, other_notional, book_problems = await self._futures_book(
            agent_id, exclude_symbol=request.symbol, now=now,
        )
        colony = await self._colony_risk()
        if book_problems and terms_error is None and request.effect not in (
            PositionEffect.REDUCE, PositionEffect.CLOSE,
        ):
            # Equity of other futures positions cannot be valued: fail closed
            # for risk-increasing orders.
            terms_error = "other_futures_positions_unvalued"
        context = FuturesRiskContext(
            request=request,
            permissions=permissions,
            limits=self.limits,
            agent_status=str(agent.get("status")),
            lifecycle_state=str(agent.get("lifecycle_state") or "ACTIVE"),
            execution_halted=bool(agent.get("execution_halted")),
            account=account,
            position=position,
            spot_market_value_usd=spot_value,
            futures_unrealized_pnl_usd=unrealized,
            futures_notional_usd=other_notional,
            colony_total_exposure_usd=colony["exposure"],
            colony_start_equity_usd=colony["start"],
            colony_current_equity_usd=colony["current"],
            terms=terms,
            terms_error=terms_error,
            quote=quote,
            fx=fx,
            now=now,
        )
        risk = evaluate_futures_risk(context)
        decision = {
            "symbol": request.symbol,
            "position_side": request.side.value,
            "position_effect": request.effect.value,
            "contracts": str(request.contracts),
            "leverage": str(request.leverage),
            "rationale": rationale,
            "market_snapshot": {
                "instrument_id": terms.instrument_id if terms else None,
                "bid": str(quote.bid) if quote else None,
                "ask": str(quote.ask) if quote else None,
                "mark": str(quote.mark) if quote else None,
                "mark_observed_at": quote.mark_observed_at.isoformat() if quote else None,
                "fx_currency": fx.currency if fx else None,
                "fx_bid": str(fx.bid) if fx else None,
                "fx_ask": str(fx.ask) if fx else None,
                "fx_source": fx.source if fx else None,
                "data_problems": problems + book_problems,
            },
            "strategy_snapshot": dict(strategy_snapshot or {}),
        }

        def simulate(locked_position, locked_account):
            if terms is None or quote is None or fx is None:
                raise FuturesExecutionError("market_data_missing")
            return paper_futures.simulate_futures_order(
                locked_position,
                locked_account,
                request,
                terms,
                quote,
                fx,
                now=now,
                fx_max_age_seconds=self.limits.fx_max_age_seconds,
                quote_max_age_seconds=(
                    self.limits.reduce_max_quote_age_seconds
                    if request.effect in (PositionEffect.REDUCE, PositionEffect.CLOSE)
                    else self.limits.market_max_age_seconds
                ),
            )

        return await self.repository.execute_futures_order(
            agent=agent,
            decision_id=decision_id,
            decision=decision,
            risk=risk,
            request=request,
            simulate=simulate,
            terms=terms,
            venue="okx",
            instrument_id=terms.instrument_id if terms else "",
            now=now,
        )

    # -- maintenance -----------------------------------------------------

    async def run_maintenance_once(self) -> dict[str, Any]:
        """Mark, fund and (if needed) liquidate every open futures position.

        Each economic step is its own idempotent transaction in the
        repository, so a crash between steps is resumed on the next run.
        """
        now = self.clock()
        summary: dict[str, Any] = {
            "positions": 0,
            "marked": 0,
            "funding_applied": 0,
            "funding_deferred": [],
            "liquidations": [],
            "unmanaged": [],
        }
        for position in await self.repository.list_open_futures_positions(None):
            summary["positions"] += 1
            terms, _, quote, fx, problems = await self._market(
                position.symbol, now=now, reduce_only=True,
            )
            if terms is None or quote is None or fx is None:
                summary["unmanaged"].append(
                    {"agent_id": str(position.agent_id), "symbol": position.symbol, "problems": problems}
                )
                continue
            await self._apply_due_funding(position, terms, fx, now=now, summary=summary)
            refreshed = await self.repository.get_futures_position(
                position.agent_id, position.symbol,
            )
            if refreshed is None:
                continue
            try:
                health = paper_futures.margin_health(
                    refreshed, terms, quote, fx,
                    now=now,
                    fx_max_age_seconds=self.limits.fx_max_age_seconds,
                    mark_max_age_seconds=self.limits.market_max_age_seconds,
                )
            except FuturesExecutionError as exc:
                summary["unmanaged"].append(
                    {"agent_id": str(position.agent_id), "symbol": position.symbol, "problems": [exc.code]}
                )
                continue
            await self.repository.update_futures_mark(
                agent_id=refreshed.agent_id,
                symbol=refreshed.symbol,
                mark_price=health.mark_price,
                marked_at=health.mark_observed_at,
                unrealized_pnl_usd=health.unrealized_pnl_usd,
            )
            summary["marked"] += 1
            if health.liquidatable or refreshed.liquidation_pending:
                outcome = await self._liquidate(refreshed, terms, quote, fx, health, now=now)
                summary["liquidations"].append(
                    {"agent_id": str(refreshed.agent_id), "symbol": refreshed.symbol, "outcome": outcome}
                )
        return summary

    async def _apply_due_funding(
        self,
        position: FuturesPositionState,
        terms: FuturesContractTerms,
        fx: FxQuote,
        *,
        now: datetime,
        summary: dict[str, Any],
    ) -> None:
        if terms.funding_model != "periodic":
            return
        row = await self.repository.get_futures_position_row(position.agent_id, position.symbol)
        if row is None:
            return
        since = position.last_funding_at or row["opened_at"]
        for funding_time in paper_futures.due_funding_times(since, now):
            observation = await self.market_data.funding_observation(
                position.symbol, funding_time,
            )
            if observation is None:
                # Never guess a rate: periods are booked strictly in order,
                # so the rest waits until the observation exists.
                summary["funding_deferred"].append(
                    {
                        "agent_id": str(position.agent_id),
                        "symbol": position.symbol,
                        "funding_time": funding_time.isoformat(),
                        "reason": "funding_rate_not_observed",
                    }
                )
                return

            def compute(locked_position, locked_account, *, _obs=observation):
                return paper_futures.funding_payment(
                    locked_position,
                    locked_account,
                    terms,
                    funding_time=_obs.funding_time,
                    funding_rate=_obs.funding_rate,
                    mark=_obs.mark_price,
                    mark_observed_at=_obs.mark_observed_at,
                    fx=fx,
                    now=now,
                    fx_max_age_seconds=self.limits.fx_max_age_seconds,
                )

            outcome = await self.repository.apply_futures_funding(
                agent_id=position.agent_id,
                symbol=position.symbol,
                funding_time=funding_time,
                compute=compute,
                venue="okx",
                instrument_id=terms.instrument_id,
                now=now,
                mark_observed_at=observation.mark_observed_at,
            )
            if outcome == "applied":
                summary["funding_applied"] += 1
            elif outcome == "no_position":
                return

    async def _liquidate(
        self,
        position: FuturesPositionState,
        terms: FuturesContractTerms,
        quote: FuturesQuote,
        fx: FxQuote,
        health: Any,
        *,
        now: datetime,
    ) -> str:
        agent = await self.repository.get_agent(position.agent_id)

        def simulate(locked_position, locked_account):
            if locked_position is None:
                return None
            return paper_futures.simulate_liquidation(
                locked_position,
                locked_account,
                terms,
                quote,
                fx,
                now=now,
                fx_max_age_seconds=self.limits.fx_max_age_seconds,
                mark_max_age_seconds=self.limits.market_max_age_seconds,
                quote_max_age_seconds=self.limits.reduce_max_quote_age_seconds,
            )

        return await self.repository.apply_futures_liquidation(
            agent=agent,
            symbol=position.symbol,
            decision_id=uuid4(),
            decision={
                "symbol": position.symbol,
                "position_side": position.side.value,
                "position_effect": PositionEffect.CLOSE.value,
                "contracts": str(position.contracts),
                "rationale": "futures_paper_liquidation",
                "market_snapshot": {
                    "mark": str(quote.mark),
                    "mark_observed_at": quote.mark_observed_at.isoformat(),
                    "bid": str(quote.bid),
                    "ask": str(quote.ask),
                },
                "strategy_snapshot": {},
            },
            simulate=simulate,
            terms=terms,
            trigger={
                "mark": health.mark_price,
                "mark_observed_at": health.mark_observed_at,
                "margin_balance_usd": health.margin_balance_usd,
                "unrealized_pnl_usd": health.unrealized_pnl_usd,
                "maintenance_margin_usd": health.maintenance_margin_usd,
                "estimated_liquidation_price": health.liquidation_price,
            },
            venue="okx",
            instrument_id=terms.instrument_id,
            now=now,
        )


__all__ = [
    "FixtureFuturesMarketData",
    "FundingRateObservation",
    "FuturesMarketData",
    "FuturesPaperService",
    "OKXFuturesMarketData",
    "identity_usd_quote",
    "risk_limits_from_settings",
]
