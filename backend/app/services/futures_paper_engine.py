"""Futures PAPER execution engine: orders, funding and liquidation (phase C).

docs/okx-futures-long-short.md, "Futures PAPER execution (phase C)".

The engine composes the pure model (``futures_paper_model``), the futures
Risk Guard (``futures_risk_guard``) and the transactional repository
(``futures_paper_repository``):

1. cheap gates outside the lock (flag, LIVE, agent state, permission,
   market inputs);
2. inside one transaction that locks the agent's PAPER account and every
   futures position (``lock_agent``): idempotent replay by client order id,
   the plan computed from the *locked* state, the plan-level Risk Guard,
   and the atomic apply. A crash before commit leaves nothing behind; a
   retry with the same idempotency key either replays the stored result or
   executes cleanly.

Nothing here is called by the colony: agent decisions cannot produce a
futures order in phase C, no agent has a futures permission by default, and
there is no LIVE venue. Risk-increasing operations need
``PAPER_FUTURES_EXECUTION_ENABLED``; reducing, closing, funding and
liquidation of an existing position never depend on that flag or on a
permission, so a position is never trapped.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Mapping

from app.domain.models import ExecutionMode
from app.domain.trading import PositionEffect, PositionSide
from app.services.futures_paper_model import (
    FuturesExecutionParams,
    build_execution_plan,
    funding_payment,
    plan_liquidation,
    position_health,
)
from app.services.futures_paper_types import (
    ExecutionResult,
    FundingAccrual,
    FuturesExecutionError,
    FuturesMarketDataProvider,
    FuturesMarketInputs,
    FuturesOrderRequest,
    FuturesPaperRepository,
    FuturesPositionState,
    OrderOrigin,
    RejectCode,
    SpotExposure,
    ZERO,
    request_fingerprint,
)
from app.services.futures_risk_guard import (
    FuturesAgentFacts,
    FuturesMarketLimits,
    evaluate_futures_plan,
    evaluate_futures_pre_trade,
)
from app.services.market_data.okx_futures import FundingModel


# A closed episode keeps owing the funding that fell due while it was open;
# it is settled as soon as the mark and rate for that time are recorded.
FUNDING_SETTLEMENT_LOOKBACK_DAYS = 7


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _adds(request: FuturesOrderRequest) -> bool:
    return PositionEffect(request.effect) in {
        PositionEffect.OPEN,
        PositionEffect.INCREASE,
    }


def _rejection_details(
    request: FuturesOrderRequest,
    inputs: FuturesMarketInputs | None,
    position: FuturesPositionState | None,
    snapshot: Mapping[str, Any] | None,
) -> dict[str, Any]:
    details: dict[str, Any] = {
        "reason": request.reason,
        "snapshot": dict(snapshot or {}),
    }
    spec = inputs.instrument if inputs is not None else None
    if position is not None:
        details["instrument_id"] = position.instrument_id
        details["contract_size"] = str(position.contract_size)
        details["leverage"] = str(position.leverage)
    elif spec is not None:
        details["instrument_id"] = spec.instrument_id
        details["contract_size"] = str(
            spec.contract_value * spec.contract_multiplier
        )
    if request.leverage is not None:
        details.setdefault("leverage", str(request.leverage))
    return details


def _protective_trigger(
    position: FuturesPositionState,
    inputs: FuturesMarketInputs | None,
    params: FuturesExecutionParams,
    now: datetime,
) -> dict[str, Any] | None:
    """``{"reason", "mark", ...}`` when mark reached a level, ``None`` when
    not, ``{"unknown": code}`` when the mark is missing or stale."""
    market = inputs.market if inputs is not None else None
    if market is None or market.mark_price is None or market.mark_observed_at is None:
        return {"unknown": RejectCode.MARKET_MISSING.value}
    age = Decimal(str((now - market.mark_observed_at).total_seconds()))
    if age > Decimal(params.reduce_fallback_max_age_seconds):
        return {"unknown": RejectCode.MARKET_STALE.value}
    mark = market.mark_price
    stop, take = position.stop_loss_price_native, position.take_profit_price_native
    long = PositionSide(position.side) is PositionSide.LONG
    reason = None
    if stop is not None and (mark <= stop if long else mark >= stop):
        reason = "stop_loss"
    elif take is not None and (mark >= take if long else mark <= take):
        reason = "take_profit"
    if reason is None:
        return None
    return {
        "reason": reason,
        "mark": str(mark),
        "mark_observed_at": market.mark_observed_at.isoformat(),
        "stop_loss_price_native": str(stop) if stop is not None else None,
        "take_profit_price_native": str(take) if take is not None else None,
    }


class FuturesPaperExecutionEngine:
    def __init__(
        self,
        *,
        settings: Any,
        repository: FuturesPaperRepository,
        colony_repository: Any,
        market_data: FuturesMarketDataProvider,
        spot_exchange: str,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.colony_repository = colony_repository
        self.market_data = market_data
        self.spot_exchange = spot_exchange
        self.clock = clock

    # Guards ---------------------------------------------------------------

    def _assert_paper_only(self) -> None:
        mode = self.settings.execution_mode
        if not isinstance(mode, ExecutionMode):
            mode = ExecutionMode(str(mode).strip().lower())
        if (
            mode is not ExecutionMode.PAPER
            or bool(self.settings.live_trading_enabled)
            or str(self.settings.exchange_provider).strip().lower() != "paper"
        ):
            raise FuturesExecutionError(
                RejectCode.LIVE_NOT_SUPPORTED,
                "Futures execution exists only as PAPER simulation",
            )

    @property
    def params(self) -> FuturesExecutionParams:
        return FuturesExecutionParams.from_settings(self.settings)

    async def _inputs(
        self, symbol: str, now: datetime
    ) -> tuple[FuturesMarketInputs | None, str | None]:
        try:
            return await self.market_data.market_inputs(symbol, now=now), None
        except FuturesExecutionError as exc:
            return None, exc.code

    async def _entry_context(self, request: FuturesOrderRequest) -> Any:
        """The SPOT Risk Guard context of the agent, built exactly as the
        colony builds it for an entry (``_risk_context`` with the colony risk
        snapshot), so a futures add sees the same daily-loss, drawdown,
        cooldown, lifecycle and exposure facts as a SPOT BUY."""
        from app.workers.colony import _colony_risk_snapshot, _risk_context

        agent_row = await self.colony_repository.get_agent(request.agent_id)
        colony_risk = await _colony_risk_snapshot(
            repository=self.colony_repository,
            settings=self.settings,
            exchange=self.spot_exchange,
        )
        context, _ = await _risk_context(
            repository=self.colony_repository,
            agent=agent_row,
            symbol=request.symbol,
            price=ZERO,
            colony_risk=colony_risk,
        )
        return context

    # Orders ---------------------------------------------------------------

    async def execute(self, request: FuturesOrderRequest) -> ExecutionResult:
        self._assert_paper_only()
        if OrderOrigin(request.origin) in {
            OrderOrigin.LIQUIDATION,
            OrderOrigin.PROTECTIVE_EXIT,
        }:
            raise FuturesExecutionError(
                RejectCode.INVALID_INTENT,
                "Liquidations and protective exits are created only by "
                "their monitors",
            )
        now = self.clock()
        adds = _adds(request)
        inputs, inputs_error = await self._inputs(request.symbol, now)
        permissions = await self.colony_repository.get_agent_trading_permissions(
            request.agent_id
        )
        agent: FuturesAgentFacts = (
            await self.colony_repository.get_futures_agent_facts(
                request.agent_id
            )
        )
        pre = evaluate_futures_pre_trade(
            request=request,
            inputs=inputs,
            permissions=permissions,
            agent=agent,
            flag_enabled=bool(self.settings.paper_futures_execution_enabled),
            now=now,
            max_market_age_seconds=self.params.max_market_age_seconds,
        )
        async with self.repository.lock_agent(request.agent_id) as state:
            existing = await state.find_order(request.client_order_id)
            if existing is not None:
                stored = await state.request_fingerprint(
                    request.client_order_id
                )
                if stored is not None and stored != request_fingerprint(request):
                    raise FuturesExecutionError(
                        RejectCode.IDEMPOTENCY_CONFLICT,
                        "Idempotency key reused with a different request",
                    )
                return existing

            position = state.position(request.symbol)

            # Valued only once the agent is locked: a position another
            # request opened while this one waited for the lock must be
            # valued too (a pre-lock read would miss it and refuse a valid
            # add as market_data_missing). The reads use their own
            # connection and never wait on the locked rows.
            valuations = []
            spot = SpotExposure(gross_notional_usd=ZERO)
            entry_context = None
            if adds and pre.approved:
                # The agent's SPOT entry protections (P3), read after the
                # lock so a fill another request just made counts toward
                # the cooldown.
                entry_context = await self._entry_context(request)
                valuations = await (
                    self.colony_repository.get_futures_position_valuations(
                        request.agent_id,
                        now=now,
                        # A risk-increasing add values the other positions
                        # no staler than its own FX limit (the 120 s reduce
                        # fallback age is for reducing only).
                        max_age_seconds=self.params.fx_max_age_seconds,
                    )
                )
                spot = await self.colony_repository.get_agent_spot_exposure(
                    request.agent_id, exchange=self.spot_exchange
                )

            async def reject(
                code: str, snapshot: Mapping[str, Any] | None = None
            ) -> ExecutionResult:
                result = await state.record_rejection(
                    request,
                    code=str(code),
                    details=_rejection_details(
                        request, inputs, position, snapshot
                    ),
                )
                return replace(result, reject_code=str(code))

            if not pre.approved:
                return await reject(pre.reason, pre.snapshot)
            if inputs is None:
                return await reject(
                    inputs_error
                    or (
                        RejectCode.MARKET_MISSING
                        if adds
                        else RejectCode.REDUCE_PRICE_UNAVAILABLE
                    )
                )

            other_upnl = ZERO
            marks: dict[str, Decimal] = {}
            for valuation in valuations:
                marks[valuation.symbol] = (
                    valuation.notional_usd
                    if valuation.notional_usd is not None
                    else valuation.conservative_notional_usd
                )
                if valuation.symbol == request.symbol:
                    continue
                if valuation.unrealized_pnl_usd is None:
                    # An unknown loss elsewhere must not free margin here.
                    return await reject(RejectCode.MARKET_MISSING)
                other_upnl += valuation.unrealized_pnl_usd

            try:
                plan = build_execution_plan(
                    request=request,
                    account=state.account,
                    position=position,
                    inputs=inputs,
                    params=self.params,
                    now=now,
                    unrealized_pnl_usd_other=other_upnl,
                )
            except FuturesExecutionError as exc:
                return await reject(exc.code)

            if adds:
                own = next(
                    (v for v in valuations if v.symbol == request.symbol),
                    None,
                )
                futures_upnl = other_upnl + (
                    own.unrealized_pnl_usd
                    if own is not None and own.unrealized_pnl_usd is not None
                    else ZERO
                )
                decision = evaluate_futures_plan(
                    plan=plan,
                    permissions=permissions,
                    account=state.account,
                    positions=state.positions,
                    position_marks_usd=marks,
                    spot_exposure=spot,
                    agent=agent,
                    params_max_combined_exposure_pct=Decimal(
                        str(self.settings.paper_futures_max_combined_exposure_pct)
                    ),
                    inputs=inputs,
                    added_notional_usd=Decimal(
                        str(plan.risk_snapshot.get("notional_usd", "0"))
                    ),
                    futures_unrealized_pnl_usd=futures_upnl,
                    entry_context=entry_context,
                    now=now,
                    market_limits=FuturesMarketLimits.from_settings(
                        self.settings
                    ),
                )
                if not decision.approved:
                    return await reject(decision.reason, decision.snapshot)
            else:
                decision = None

            # P4: the approved risk evaluation is stored with the order (its
            # ``submitted`` event), not only the refusals.
            plan = replace(
                plan,
                risk_snapshot={
                    **plan.risk_snapshot,
                    "risk_guard": {
                        "approved": True,
                        "pre_trade": dict(pre.snapshot),
                        "plan": (
                            dict(decision.snapshot)
                            if decision is not None
                            else None
                        ),
                    },
                },
            )
            return await state.apply(plan)

    # Funding --------------------------------------------------------------

    async def accrue_funding(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Settle every announced funding time once per position episode.

        Runs only for a verified periodic funding model. A funding time
        without a recorded mark and rate is reported and retried later; it
        is never priced from a guess. The ledger's unique event key makes a
        repeat or a concurrent run a no-op.
        """
        self._assert_paper_only()
        now = now or self.clock()
        params = self.params
        report: dict[str, Any] = {"applied": 0, "pending": [], "skipped": []}
        if str(self.settings.okx_futures_funding_model) != "periodic":
            report["skipped"].append(
                {"reason": "funding_model_not_periodic"}
            )
            return report
        closed_since = now - timedelta(
            days=FUNDING_SETTLEMENT_LOOKBACK_DAYS
        )
        inputs_by_symbol: dict[str, tuple[Any, str | None]] = {}
        for position in await self.repository.list_funding_targets(
            closed_since=closed_since
        ):
            try:
                await self._accrue_target(
                    position, now, params, inputs_by_symbol, report
                )
            except Exception as exc:
                # Rolled back; one episode never blocks the others.
                report["pending"].append(
                    {
                        "position_episode_id": position.position_episode_id,
                        "reason": getattr(exc, "code", type(exc).__name__),
                    }
                )
        return report


    async def _accrue_target(
        self,
        position: Any,
        now: datetime,
        params: FuturesExecutionParams,
        inputs_by_symbol: dict[str, tuple[Any, str | None]],
        report: dict[str, Any],
    ) -> None:
        if position.symbol not in inputs_by_symbol:
            inputs_by_symbol[position.symbol] = await self._inputs(
                position.symbol, now
            )
        inputs, error = inputs_by_symbol[position.symbol]
        if inputs is None or inputs.funding_model is not (
            FundingModel.PERIODIC_VERIFIED
        ):
            report["pending"].append(
                {
                    "position_episode_id": position.position_episode_id,
                    "reason": error or "funding_model_not_verified",
                }
            )
            return
        since = position.since
        until = min(position.until, now) if position.until else now
        times = await self.repository.funding_times_between(
            position.symbol, since, until
        )
        accruals: list[FundingAccrual] = []
        for funding_time in times:
            snapshot = await self.repository.funding_snapshot_for(
                position.symbol,
                funding_time,
                params.funding_mark_max_gap_seconds,
                instrument_id=position.instrument_id,
            )
            if snapshot is None:
                report["pending"].append(
                    {
                        "position_episode_id": position.position_episode_id,
                        "funding_time": funding_time.isoformat(),
                        "reason": "funding_mark_or_rate_missing",
                    }
                )
                break  # keep funding in order; retry later
            quantity = await self.repository.base_quantity_at(
                position.position_episode_id, funding_time
            )
            if quantity <= ZERO:
                continue
            try:
                amount_settle, amount_usd, fx = funding_payment(
                    side=position.side,
                    base_quantity=quantity,
                    mark_price_native=snapshot.mark_price_native,
                    funding_rate=snapshot.funding_rate,
                    price_currency=position.price_currency,
                    settle_currency=position.settle_currency,
                    fx_map=inputs.fx,
                    now=now,
                    params=params,
                )
            except FuturesExecutionError as exc:
                report["pending"].append(
                    {
                        "position_episode_id": position.position_episode_id,
                        "funding_time": funding_time.isoformat(),
                        "reason": exc.code,
                    }
                )
                break
            accruals.append(
                FundingAccrual(
                    agent_id=position.agent_id,
                    position_episode_id=position.position_episode_id,
                    symbol=position.symbol,
                    instrument_id=position.instrument_id,
                    funding_time=funding_time,
                    side=position.side,
                    base_quantity=quantity,
                    mark_price_native=snapshot.mark_price_native,
                    funding_rate=snapshot.funding_rate,
                    amount_settle=amount_settle,
                    amount_usd=amount_usd,
                    settle_currency=position.settle_currency,
                    fx=fx,
                )
            )
        if accruals:
            async with self.repository.lock_agent(position.agent_id) as state:
                report["applied"] += await state.apply_funding(accruals)

    # Stop-loss / take-profit (P5) ------------------------------------------

    async def run_protective_exits(
        self, *, now: datetime | None = None
    ) -> dict[str, Any]:
        """Close positions whose mark reached their stop-loss or take-profit.

        Like liquidation it needs no flag, permission or agent decision: a
        position is never trapped. The trigger is re-checked inside the
        agent lock on the locked position; the close is idempotent per
        episode and remaining size (``protective_exit:{episode}:{contracts}``),
        so a restart never closes twice and a partial fill is finished in a
        later cycle. A missing or stale mark is reported, never a trigger.
        """
        self._assert_paper_only()
        now = now or self.clock()
        params = self.params
        report: dict[str, Any] = {
            "checked": 0, "closed": [], "unknown": [], "failed": [],
        }
        for candidate in await self.repository.list_open_futures_positions():
            if (
                candidate.stop_loss_price_native is None
                and candidate.take_profit_price_native is None
            ):
                continue
            report["checked"] += 1
            inputs, error = await self._inputs(candidate.symbol, now)
            trigger = _protective_trigger(candidate, inputs, params, now)
            if trigger is None:
                continue
            if trigger.get("unknown"):
                report["unknown"].append(
                    {
                        "position_episode_id": candidate.position_episode_id,
                        "reason": error or trigger["unknown"],
                    }
                )
                continue
            try:
                result = await self._protective_close(
                    candidate, inputs, params, now
                )
            except Exception as exc:
                report["failed"].append(
                    {
                        "position_episode_id": candidate.position_episode_id,
                        "reason": getattr(exc, "code", type(exc).__name__),
                    }
                )
                continue
            if result is not None:
                report["closed"].append(result)
        return report

    async def _protective_close(
        self,
        candidate: FuturesPositionState,
        inputs: FuturesMarketInputs,
        params: FuturesExecutionParams,
        now: datetime,
    ) -> dict[str, Any] | None:
        async with self.repository.lock_agent(candidate.agent_id) as state:
            position = state.position(candidate.symbol)
            if (
                position is None
                or position.position_episode_id
                != candidate.position_episode_id
            ):
                return None
            trigger = _protective_trigger(position, inputs, params, now)
            if trigger is None or trigger.get("unknown"):
                return None
            request = FuturesOrderRequest(
                agent_id=position.agent_id,
                symbol=position.symbol,
                side=position.side,
                effect=PositionEffect.CLOSE,
                contracts=position.contracts,
                idempotency_key=(
                    f"protective_exit:{position.position_episode_id}:"
                    f"{position.contracts.normalize()}"
                ),
                decision_id=None,
                origin=OrderOrigin.PROTECTIVE_EXIT,
                reason=f"{trigger['reason']} at mark {trigger['mark']}",
            )
            if await state.find_order(request.client_order_id) is not None:
                return None
            plan = build_execution_plan(
                request=request,
                account=state.account,
                position=position,
                inputs=inputs,
                params=params,
                now=now,
            )
            plan = replace(
                plan,
                risk_snapshot={**plan.risk_snapshot, "protective_exit": trigger},
            )
            result = await state.apply(plan)
            return {
                "position_episode_id": position.position_episode_id,
                "symbol": position.symbol,
                "reason": trigger["reason"],
                "order_id": result.order_id,
                "filled_contracts": str(plan.filled_contracts),
            }

    # Liquidation ----------------------------------------------------------

    async def run_liquidations(
        self, *, now: datetime | None = None
    ) -> dict[str, Any]:
        """Check margin health and liquidate under maintenance margin.

        The decision is re-made inside the agent lock from the locked
        position, and the liquidation order and its event row commit in one
        transaction with the idempotency key ``liquidation:{episode}:{n}``,
        so a restart never liquidates twice. Unknown health (missing mark,
        tiers, fees or FX) is reported, never treated as healthy.
        """
        self._assert_paper_only()
        now = now or self.clock()
        params = self.params
        report: dict[str, Any] = {
            "checked": 0, "liquidated": [], "unknown": [], "failed": [],
        }
        for candidate in await self.repository.list_open_futures_positions():
            report["checked"] += 1
            inputs, error = await self._inputs(candidate.symbol, now)
            if inputs is None:
                report["unknown"].append(
                    {
                        "position_episode_id": candidate.position_episode_id,
                        "reason": error,
                    }
                )
                continue
            health = position_health(candidate, inputs, params, now)
            if health.get("status") == "unknown":
                report["unknown"].append(
                    {
                        "position_episode_id": candidate.position_episode_id,
                        "reason": health.get("code") or health.get("reason"),
                    }
                )
                continue
            if not health.get("liquidatable"):
                continue
            try:
                result = await self._liquidate(candidate, inputs, params, now)
            except Exception as exc:
                # One position's failure (rolled back) never stops the
                # check of the others.
                report["failed"].append(
                    {
                        "position_episode_id": candidate.position_episode_id,
                        "reason": getattr(exc, "code", type(exc).__name__),
                    }
                )
                continue
            if result is not None:
                report["liquidated"].append(result)
        return report

    async def _liquidate(
        self,
        candidate: FuturesPositionState,
        inputs: FuturesMarketInputs,
        params: FuturesExecutionParams,
        now: datetime,
    ) -> dict[str, Any] | None:
        async with self.repository.lock_agent(candidate.agent_id) as state:
            position = state.position(candidate.symbol)
            if (
                position is None
                or position.position_episode_id
                != candidate.position_episode_id
            ):
                return None
            decision = plan_liquidation(
                position=position, inputs=inputs, params=params, now=now
            )
            if decision is None:
                return None
            kind, contracts = decision
            health = position_health(position, inputs, params, now)
            sequence = await state.liquidation_count(
                position.position_episode_id
            )
            effect = (
                PositionEffect.CLOSE
                if contracts >= position.contracts
                else PositionEffect.REDUCE
            )
            request = FuturesOrderRequest(
                agent_id=position.agent_id,
                symbol=position.symbol,
                side=position.side,
                effect=effect,
                contracts=min(contracts, position.contracts),
                idempotency_key=(
                    f"liquidation:{position.position_episode_id}:{sequence}"
                ),
                decision_id=None,
                origin=OrderOrigin.LIQUIDATION,
                reason=f"{kind} liquidation below maintenance margin",
            )
            plan = build_execution_plan(
                request=request,
                account=state.account,
                position=position,
                inputs=inputs,
                params=params,
                now=now,
            )
            result = await state.apply(plan)
            if plan.filled_contracts < position.contracts:
                # The book (or fallback) filled less than the whole
                # position: what happened is a partial liquidation; the
                # rest is liquidated in a later cycle with the next sequence.
                kind = "partial"
            await state.record_liquidation(
                position_episode_id=position.position_episode_id,
                symbol=position.symbol,
                sequence=sequence,
                kind=kind,
                trigger_mark_price_native=Decimal(
                    str(health["mark_price_native"])
                ),
                position_equity_usd=Decimal(str(health["equity_usd"])),
                maintenance_margin_usd=Decimal(str(health["maintenance_usd"])),
                contracts_before=position.contracts,
                contracts_liquidated=plan.filled_contracts,
                order_id=result.order_id,
                details={
                    "health": {k: str(v) for k, v in health.items()},
                    "insolvency_deficit_usd": str(
                        plan.insolvency_deficit_delta_usd
                    ),
                },
            )
            return {
                "position_episode_id": position.position_episode_id,
                "kind": kind,
                "contracts": str(plan.filled_contracts),
                "order_id": result.order_id,
            }


__all__ = ["FuturesPaperExecutionEngine"]
