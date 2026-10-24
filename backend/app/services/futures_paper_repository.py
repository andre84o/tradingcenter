"""PostgreSQL persistence of the futures PAPER execution engine (phase C).

docs/okx-futures-long-short.md, "Futures PAPER execution (phase C)";
migration 108_futures_paper_execution.sql.

``PostgresFuturesPaperRepository.lock_agent`` opens ONE connection and ONE
transaction, locks the agent's ``paper_accounts`` row and then every FUTURES
``paper_positions`` row of the agent ``FOR UPDATE`` (always account first,
like the SPOT ``apply_fill``, so the two paths never deadlock) and yields a
``LockedFuturesState``. Every writer of that state runs inside the same
transaction; a clean exit commits, any exception rolls everything back.

The repository is the single place where USD amounts are rounded to the
ledger precision (8 decimals): every ledger amount is quantized once and the
account and position deltas are the sums of the quantized entries, so the
reconciliation can compare them exactly.

No ``trades`` rows and no ``agent_decisions`` rows are written for futures in
phase C (trades feed SPOT learning; futures learning is phase D).
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any
from uuid import uuid4

from psycopg import AsyncConnection, errors

from app.domain.trading import PositionEffect, PositionSide
from app.services.execution_order_state import (
    validate_execution_order_status_transition,
)
from app.services.futures_paper_types import (
    CASH_ENTRY_TYPES,
    PAPER_FUTURES_EXCHANGE,
    PAPER_FUTURES_VENUE,
    ZERO,
    ExecutionPlan,
    ExecutionResult,
    FundingAccrual,
    FuturesAccountState,
    FuturesExecutionError,
    FuturesOrderRequest,
    FuturesPositionState,
    LedgerEntryType,
    OrderOrigin,
    RejectCode,
    request_fingerprint,
)
from app.services.market_data.okx_futures import (
    FundingObservation,
    FundingStatus,
    FuturesMarketSnapshot,
)
from app.services.postgres_repositories import (
    _PostgresBase,
    _json,
    _json_safe,
)

USD_QUANTUM = Decimal("0.00000001")
EVENT_SOURCE = "paper_futures_execution"
ADDING = (PositionEffect.OPEN.value, PositionEffect.INCREASE.value)


def _usd(value: Decimal) -> Decimal:
    return Decimal(value).quantize(USD_QUANTUM, rounding=ROUND_HALF_EVEN)


def _dec(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _opt_dec(value: Any) -> Decimal | None:
    return None if value is None else _dec(value)


def _account_from_row(row: Mapping[str, Any]) -> FuturesAccountState:
    return FuturesAccountState(
        agent_id=str(row["agent_id"]),
        cash_balance_usd=_dec(row["cash_balance_usd"]),
        reserved_margin_usd=_dec(row["reserved_margin_usd"]),
        realized_pnl_usd=_dec(row["realized_pnl_usd"]),
        insolvency_deficit_usd=_dec(row["insolvency_deficit_usd"]),
    )


def _position_from_row(row: Mapping[str, Any]) -> FuturesPositionState:
    return FuturesPositionState(
        agent_id=str(row["agent_id"]),
        symbol=row["symbol"],
        instrument_id=row["instrument_id"],
        position_episode_id=str(row["position_episode_id"]),
        side=PositionSide(row["position_side"]),
        contracts=_dec(row["contract_quantity"]),
        base_quantity=_dec(row["quantity"]),
        contract_size=_dec(row["contract_size"]),
        average_entry_price_native=_dec(row["average_entry_price_native"]),
        price_currency=row["price_currency"],
        settle_currency=row["settle_currency"],
        leverage=_dec(row["leverage"]),
        initial_margin_usd=_dec(row["initial_margin_usd"]),
        maintenance_margin_usd=_dec(row["maintenance_margin_usd"]),
        liquidation_price_native=_opt_dec(row["liquidation_price_native"]),
        instrument_metadata_fingerprint=row["instrument_metadata_fingerprint"],
        opened_at=row["opened_at"],
        last_funding_at=row["last_funding_at"],
        stop_loss_price_native=_opt_dec(row.get("stop_loss_price_native")),
        take_profit_price_native=_opt_dec(row.get("take_profit_price_native")),
    )


def _translate_db_error(exc: Exception) -> FuturesExecutionError | None:
    """Map the DB backstops to stable engine codes."""
    text = str(exc)
    if "PAPER_ENTRY_PAUSED" in text:
        return FuturesExecutionError(RejectCode.ENTRIES_PAUSED, text)
    if isinstance(exc, errors.CheckViolation):
        constraint = getattr(getattr(exc, "diag", None), "constraint_name", "")
        if constraint in {
            "paper_accounts_reserved_margin_check",
            "paper_accounts_cash_balance_usd_check",
        }:
            return FuturesExecutionError(RejectCode.INSUFFICIENT_MARGIN, text)
    return None


@dataclass(frozen=True)
class FundingSnapshot:
    """Mark and published funding rate for one funding time (read-only).

    ``mark_price_native`` is the latest mark observed in
    ``[funding_time - max_gap, funding_time]``; ``funding_rate`` is from the
    latest snapshot observed no later than ``funding_time`` that announced
    ``next_funding_at = funding_time``.
    """

    symbol: str
    instrument_id: str
    price_currency: str
    funding_time: datetime
    mark_price_native: Decimal
    mark_observed_at: datetime
    funding_rate: Decimal
    rate_observed_at: datetime


@dataclass(frozen=True)
class FundingTarget:
    """One futures position episode that may still owe funding.

    Funding times in ``(since, until]`` are due: ``since`` is the latest
    settled funding time of the episode (or its opening), ``until`` its
    closing time, or ``None`` while it is open. A closed episode stays a
    target so funding that fell due before the close is still settled.
    """

    agent_id: str
    symbol: str
    instrument_id: str
    position_episode_id: str
    side: PositionSide
    price_currency: str
    settle_currency: str
    since: datetime
    until: datetime | None


class _LockedFuturesState:
    """``LockedFuturesState`` bound to one open transaction."""

    def __init__(
        self,
        conn: AsyncConnection,
        agent_id: str,
        account_row: Mapping[str, Any],
        position_rows: Sequence[Mapping[str, Any]],
    ) -> None:
        self._conn = conn
        self.agent_id = agent_id
        self._set_state(account_row, position_rows)

    # State ----------------------------------------------------------------

    def _set_state(
        self,
        account_row: Mapping[str, Any],
        position_rows: Sequence[Mapping[str, Any]],
    ) -> None:
        self.account = _account_from_row(account_row)
        self.positions = tuple(_position_from_row(row) for row in position_rows)

    async def _refresh(self) -> None:
        # The rows are already locked by this transaction (an inserted row
        # is locked by its insert), so a plain re-read is enough.
        async with self._conn.cursor() as cur:
            await cur.execute(
                "select * from public.paper_accounts where agent_id = %s",
                (self.agent_id,),
            )
            account = await cur.fetchone()
            await cur.execute(
                """
                select * from public.paper_positions
                 where agent_id = %s and market_type = 'FUTURES'
                 order by symbol
                """,
                (self.agent_id,),
            )
            positions = await cur.fetchall()
        self._set_state(account, positions)

    def position(self, symbol: str) -> FuturesPositionState | None:
        for item in self.positions:
            if item.symbol == symbol:
                return item
        return None

    # Reads ----------------------------------------------------------------

    async def find_order(self, client_order_id: str) -> ExecutionResult | None:
        async with self._conn.cursor() as cur:
            await cur.execute(
                """
                select eo.id, eo.status, eo.position_episode_id,
                       eo.contract_quantity
                  from public.execution_orders eo
                 where eo.exchange = %s and eo.client_order_id = %s
                """,
                (PAPER_FUTURES_EXCHANGE, client_order_id),
            )
            order = await cur.fetchone()
            if order is None:
                return None
            await cur.execute(
                """
                select id, contract_quantity
                  from public.execution_fills
                 where order_id = %s
                 order by filled_at, created_at, id
                """,
                (order["id"],),
            )
            fills = await cur.fetchall()
            await cur.execute(
                """
                select details->>'code' as code
                  from public.execution_order_events
                 where order_id = %s and status = 'rejected'
                 order by event_sequence desc
                 limit 1
                """,
                (order["id"],),
            )
            rejected = await cur.fetchone()
        filled = sum((_dec(row["contract_quantity"]) for row in fills), ZERO)
        return ExecutionResult(
            order_id=str(order["id"]),
            client_order_id=client_order_id,
            status=_result_status(
                order["status"], filled, _dec(order["contract_quantity"])
            ),
            filled_contracts=filled,
            replayed=True,
            position_episode_id=(
                str(order["position_episode_id"])
                if order["position_episode_id"] is not None
                else None
            ),
            fill_ids=tuple(str(row["id"]) for row in fills),
            reject_code=rejected["code"] if rejected else None,
        )

    async def request_fingerprint(self, client_order_id: str) -> str | None:
        async with self._conn.cursor() as cur:
            await cur.execute(
                """
                select request_fingerprint from public.execution_orders
                 where exchange = %s and client_order_id = %s
                """,
                (PAPER_FUTURES_EXCHANGE, client_order_id),
            )
            row = await cur.fetchone()
        return row["request_fingerprint"] if row else None

    async def liquidation_count(self, position_episode_id: str) -> int:
        async with self._conn.cursor() as cur:
            await cur.execute(
                """
                select count(*) as n from public.futures_paper_liquidations
                 where position_episode_id = %s
                """,
                (position_episode_id,),
            )
            row = await cur.fetchone()
        return int(row["n"])

    # Writes ---------------------------------------------------------------

    async def _replay_or_conflict(
        self, request: FuturesOrderRequest
    ) -> ExecutionResult | None:
        existing = await self.find_order(request.client_order_id)
        if existing is None:
            return None
        stored = await self.request_fingerprint(request.client_order_id)
        if stored != request_fingerprint(request):
            raise FuturesExecutionError(RejectCode.IDEMPOTENCY_CONFLICT)
        return existing

    def _check_position_before(self, plan: ExecutionPlan) -> None:
        locked = self.position(plan.request.symbol)
        before = plan.position_before
        if locked is None and before is None:
            return
        if (
            locked is None
            or before is None
            or locked.side is not before.side
            or locked.contracts != before.contracts
            or locked.position_episode_id != before.position_episode_id
            or locked.initial_margin_usd != before.initial_margin_usd
        ):
            raise FuturesExecutionError(RejectCode.STALE_STATE)

    async def apply(self, plan: ExecutionPlan) -> ExecutionResult:
        try:
            return await self._apply(plan)
        except FuturesExecutionError:
            raise
        except Exception as exc:
            translated = _translate_db_error(exc)
            if translated is not None:
                raise translated from exc
            raise

    async def _apply(self, plan: ExecutionPlan) -> ExecutionResult:
        request = plan.request
        if str(request.agent_id) != self.agent_id:
            raise FuturesExecutionError("plan_agent_mismatch")
        replay = await self._replay_or_conflict(request)
        if replay is not None:
            return replay
        self._check_position_before(plan)

        effect = PositionEffect(request.effect)
        side = PositionSide(request.side)
        before = plan.position_before
        after = plan.position_after
        adding = effect.value in ADDING
        if (effect is PositionEffect.OPEN) != (before is None):
            raise FuturesExecutionError(RejectCode.STALE_STATE)
        if before is not None and before.side is not side:
            raise FuturesExecutionError(RejectCode.STALE_STATE)
        if not plan.fills or plan.filled_contracts <= ZERO:
            # A plan without fills is a rejection: record_rejection.
            raise FuturesExecutionError("empty_execution_plan")
        slice_contracts = sum((item.contracts for item in plan.fills), ZERO)
        if slice_contracts != plan.filled_contracts:
            raise FuturesExecutionError("plan_fill_mismatch")
        before_contracts = before.contracts if before else ZERO
        expected_after = (
            before_contracts + plan.filled_contracts
            if adding
            else before_contracts - plan.filled_contracts
        )
        if expected_after < ZERO or after.contracts != expected_after:
            raise FuturesExecutionError("plan_position_mismatch")
        if after.contracts > ZERO and after.side is not side:
            raise FuturesExecutionError("plan_position_mismatch")

        now = plan.planned_at
        contract_size = (
            before.contract_size
            if before is not None
            else plan.fills[0].base_quantity / plan.fills[0].contracts
        )

        fill_prices_usd = [self._slice_price_usd(plan, item) for item in plan.fills]

        # Ledger amounts, quantized once.
        ledger = [
            (entry, _usd(entry.amount_usd)) for entry in plan.ledger
        ]
        cash_delta = sum(
            (amount for entry, amount in ledger
             if LedgerEntryType(entry.entry_type) in CASH_ENTRY_TYPES),
            ZERO,
        )
        margin_delta = sum(
            (amount for entry, amount in ledger
             if LedgerEntryType(entry.entry_type) in (
                 LedgerEntryType.MARGIN_RESERVE,
                 LedgerEntryType.MARGIN_RELEASE,
             )),
            ZERO,
        )
        deficit_delta = sum(
            (amount for entry, amount in ledger
             if LedgerEntryType(entry.entry_type)
             is LedgerEntryType.INSOLVENCY_DEFICIT),
            ZERO,
        )
        realized_delta = sum(
            (amount for entry, amount in ledger
             if LedgerEntryType(entry.entry_type)
             is LedgerEntryType.REALIZED_PNL),
            ZERO,
        )
        tolerance = USD_QUANTUM * (len(ledger) + 1)
        for planned, actual in (
            (plan.cash_delta_usd, cash_delta),
            (plan.reserved_margin_delta_usd, margin_delta),
            (plan.insolvency_deficit_delta_usd, deficit_delta),
        ):
            if abs(_dec(planned) - actual) > tolerance:
                raise FuturesExecutionError("plan_ledger_mismatch")
        before_margin = before.initial_margin_usd if before else ZERO
        position_margin = before_margin + margin_delta
        if after.contracts == ZERO:
            if position_margin != ZERO:
                # A close releases exactly what the position owns.
                raise FuturesExecutionError("plan_margin_mismatch")
        elif abs(position_margin - _dec(after.initial_margin_usd)) > tolerance:
            raise FuturesExecutionError("plan_margin_mismatch")
        if position_margin < ZERO:
            raise FuturesExecutionError("plan_margin_mismatch")

        async with self._conn.cursor() as cur:
            # Episode ------------------------------------------------------
            if before is None:
                episode_id = str(uuid4())
                await cur.execute(
                    """
                    insert into public.position_episodes (
                        id, agent_id, symbol, opened_at, market_type,
                        position_side, venue, instrument_id
                    ) values (%s, %s, %s, %s, 'FUTURES', %s, %s, %s)
                    """,
                    (
                        episode_id, self.agent_id, request.symbol, now,
                        side.value, PAPER_FUTURES_VENUE, plan.instrument_id,
                    ),
                )
            else:
                episode_id = before.position_episode_id

            # Order --------------------------------------------------------
            order_id = str(uuid4())
            order_side = plan.order_side.value.lower()
            requested_base = plan.requested_contracts * contract_size
            filled_base = sum((item.base_quantity for item in plan.fills), ZERO)
            filled_notional = sum(
                (item.base_quantity * price
                 for item, price in zip(plan.fills, fill_prices_usd)),
                ZERO,
            )
            average_price_usd = filled_notional / filled_base
            requested_notional = _usd(requested_base * average_price_usd)
            leverage = after.leverage if after.contracts > ZERO else (
                before.leverage if before else after.leverage
            )
            await cur.execute(
                """
                insert into public.execution_orders (
                    id, decision_id, agent_id, position_episode_id,
                    exchange, symbol, side, execution_mode, simulated,
                    client_order_id, requested_quantity,
                    requested_notional_usd, status, created_at, updated_at,
                    market_type, position_side, position_effect,
                    reduce_only, venue, instrument_id, contract_quantity,
                    leverage, origin, request_fingerprint
                ) values (
                    %s, %s, %s, %s, %s, %s, %s, 'paper', true, %s, %s, %s,
                    'submitted', %s, %s, 'FUTURES', %s, %s, %s, %s, %s, %s,
                    %s, %s, %s
                )
                """,
                (
                    order_id, request.decision_id, self.agent_id, episode_id,
                    PAPER_FUTURES_EXCHANGE, request.symbol, order_side,
                    request.client_order_id, requested_base,
                    requested_notional, now, now, side.value, effect.value,
                    plan.reduce_only, PAPER_FUTURES_VENUE, plan.instrument_id,
                    plan.requested_contracts, leverage,
                    OrderOrigin(request.origin).value,
                    request_fingerprint(request),
                ),
            )
            await self._order_event(
                cur, order_id, request.client_order_id, "submitted", now,
                {
                    "simulated": True,
                    "origin": OrderOrigin(request.origin).value,
                    "risk": _json_safe(dict(plan.risk_snapshot)),
                    "market": _json_safe(dict(plan.market_snapshot)),
                },
            )

            # Fills --------------------------------------------------------
            fill_ids: list[str] = []
            for index, (item, price_usd) in enumerate(
                zip(plan.fills, fill_prices_usd)
            ):
                fill_id = str(uuid4())
                fill_ids.append(fill_id)
                await cur.execute(
                    """
                    insert into public.execution_fills (
                        id, order_id, decision_id, agent_id,
                        position_episode_id, exchange, symbol, side,
                        quantity, fill_price_usd, gross_notional_usd,
                        exchange_fee_usd, slippage_cost_usd,
                        realized_pnl_usd, filled_at, created_at,
                        market_type, position_side, position_effect,
                        reduce_only, venue, instrument_id, contract_quantity,
                        origin, liquidity_role, price_currency,
                        settle_currency, fill_price_native, fee_native,
                        futures_market_snapshot_id
                    ) values (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, 'FUTURES', %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s
                    )
                    """,
                    (
                        fill_id, order_id, request.decision_id,
                        self.agent_id, episode_id, PAPER_FUTURES_EXCHANGE,
                        request.symbol, order_side, item.base_quantity,
                        price_usd, _usd(item.base_quantity * price_usd),
                        # A maker rebate is stored as 0 here; the signed
                        # fee lives in fee_native and the ledger.
                        _usd(max(item.fee_usd, ZERO)),
                        _usd(item.slippage_cost_usd),
                        _usd(item.realized_pnl_usd), now, now,
                        side.value, effect.value, plan.reduce_only,
                        PAPER_FUTURES_VENUE, plan.instrument_id,
                        item.contracts, OrderOrigin(request.origin).value,
                        item.liquidity_role.value, plan.price_currency,
                        plan.settle_currency, item.price_native,
                        item.fee_settle,
                        plan.market_snapshot.get("futures_market_snapshot_id"),
                    ),
                )

            final_status = plan.order_status
            if final_status == "partially_filled":
                path = ("partially_filled", "cancelled")
            else:
                path = ("filled",)
            current = "submitted"
            for status in path:
                validate_execution_order_status_transition(current, status)
                details: dict[str, Any] = {
                    "simulated": True,
                    "filled_contracts": str(plan.filled_contracts),
                    "requested_contracts": str(plan.requested_contracts),
                    "execution_fill_ids": fill_ids,
                }
                if status == "cancelled":
                    details["reason"] = "ioc_remainder_not_filled"
                    details["cancelled_contracts"] = str(
                        plan.requested_contracts - plan.filled_contracts
                    )
                await self._order_event(
                    cur, order_id, request.client_order_id, status, now,
                    details,
                )
                current = status
            await cur.execute(
                """
                update public.execution_orders
                   set status = %s, updated_at = %s
                 where id = %s
                """,
                (current, now, order_id),
            )

            # Ledger -------------------------------------------------------
            for entry, amount in ledger:
                details = dict(entry.details)
                fill_ref = None
                if "slice_index" in details:
                    fill_ref = fill_ids[int(details["slice_index"])]
                await cur.execute(
                    """
                    insert into public.futures_paper_ledger_entries (
                        agent_id, position_episode_id, symbol, entry_type,
                        amount_usd, amount_native, currency, event_key,
                        order_id, fill_id, fx, details, occurred_at
                    ) values (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    """,
                    (
                        self.agent_id, episode_id, request.symbol,
                        LedgerEntryType(entry.entry_type).value, amount,
                        entry.amount_native, entry.currency, entry.event_key,
                        order_id, fill_ref, _json(_json_safe(dict(entry.fx))),
                        _json(_json_safe(details)), now,
                    ),
                )

            # Position -----------------------------------------------------
            if after.contracts > ZERO:
                last = plan.fills[-1]
                usd_per_native = fill_prices_usd[-1] / last.price_native
                if before is not None and not adding:
                    average_usd = None  # keep the stored value
                else:
                    average_usd = (
                        after.average_entry_price_native * usd_per_native
                    )
                liquidation_native = after.liquidation_price_native
                liquidation_usd = (
                    liquidation_native
                    if plan.price_currency == "USD"
                    else None
                )
                if before is None:
                    await cur.execute(
                        "select max_holding_minutes from public.agents where id = %s",
                        (self.agent_id,),
                    )
                    agent_row = await cur.fetchone()
                    max_exit_at = now + timedelta(
                        minutes=int(agent_row["max_holding_minutes"])
                    )
                    await cur.execute(
                        """
                        insert into public.paper_positions (
                            agent_id, symbol, quantity,
                            average_entry_price_usd, opened_at, max_exit_at,
                            updated_at, position_episode_id, market_type,
                            position_side, venue, instrument_id,
                            contract_quantity, contract_size, leverage,
                            initial_margin_usd, maintenance_margin_usd,
                            liquidation_price_usd,
                            instrument_metadata_fingerprint, price_currency,
                            settle_currency, average_entry_price_native,
                            liquidation_price_native, stop_loss_price_native,
                            take_profit_price_native
                        ) values (
                            %s, %s, %s, %s, %s, %s, %s, %s, 'FUTURES', %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s
                        )
                        """,
                        (
                            self.agent_id, request.symbol,
                            after.base_quantity, average_usd, now,
                            max_exit_at, now, episode_id, side.value,
                            PAPER_FUTURES_VENUE, plan.instrument_id,
                            after.contracts, contract_size, after.leverage,
                            position_margin,
                            _usd(after.maintenance_margin_usd),
                            liquidation_usd, plan.metadata_fingerprint,
                            plan.price_currency, plan.settle_currency,
                            after.average_entry_price_native,
                            liquidation_native,
                            after.stop_loss_price_native,
                            after.take_profit_price_native,
                        ),
                    )
                else:
                    await cur.execute(
                        """
                        update public.paper_positions
                           set quantity = %s,
                               average_entry_price_usd = coalesce(
                                   %s, average_entry_price_usd),
                               contract_quantity = %s,
                               leverage = %s,
                               initial_margin_usd = %s,
                               maintenance_margin_usd = %s,
                               liquidation_price_usd = %s,
                               liquidation_price_native = %s,
                               average_entry_price_native = %s,
                               instrument_metadata_fingerprint = %s,
                               stop_loss_price_native = %s,
                               take_profit_price_native = %s,
                               updated_at = %s
                         where agent_id = %s and symbol = %s
                           and position_episode_id = %s
                           and market_type = 'FUTURES'
                        """,
                        (
                            after.base_quantity, average_usd,
                            after.contracts, after.leverage,
                            position_margin,
                            _usd(after.maintenance_margin_usd),
                            liquidation_usd, liquidation_native,
                            after.average_entry_price_native,
                            plan.metadata_fingerprint,
                            after.stop_loss_price_native,
                            after.take_profit_price_native, now,
                            self.agent_id, request.symbol, episode_id,
                        ),
                    )
                    if cur.rowcount != 1:
                        raise FuturesExecutionError(RejectCode.STALE_STATE)
            else:
                await cur.execute(
                    """
                    delete from public.paper_positions
                     where agent_id = %s and symbol = %s
                       and position_episode_id = %s
                       and market_type = 'FUTURES'
                    """,
                    (self.agent_id, request.symbol, episode_id),
                )
                if cur.rowcount != 1:
                    raise FuturesExecutionError(RejectCode.STALE_STATE)
                await cur.execute(
                    """
                    update public.position_episodes
                       set closed_at = %s
                     where id = %s and closed_at is null
                    """,
                    (now, episode_id),
                )

            # Account ------------------------------------------------------
            positive_fees = sum(
                (_usd(max(item.fee_usd, ZERO)) for item in plan.fills), ZERO
            )
            slippage = sum(
                (_usd(item.slippage_cost_usd) for item in plan.fills), ZERO
            )
            await cur.execute(
                """
                update public.paper_accounts
                   set cash_balance_usd = cash_balance_usd + %s,
                       reserved_margin_usd = reserved_margin_usd + %s,
                       insolvency_deficit_usd = insolvency_deficit_usd + %s,
                       realized_pnl_usd = realized_pnl_usd + %s,
                       cumulative_exchange_fee_usd =
                           cumulative_exchange_fee_usd + %s,
                       cumulative_slippage_cost_usd =
                           cumulative_slippage_cost_usd + %s,
                       updated_at = %s
                 where agent_id = %s
                """,
                (
                    # The insolvency deficit absorbs the part of a loss the
                    # free cash cannot cover (docs, "Capital model").
                    cash_delta + deficit_delta, margin_delta, deficit_delta,
                    realized_delta, positive_fees, slippage, now,
                    self.agent_id,
                ),
            )

        await self._refresh()
        return ExecutionResult(
            order_id=order_id,
            client_order_id=request.client_order_id,
            status=final_status,
            filled_contracts=plan.filled_contracts,
            replayed=False,
            position_episode_id=episode_id,
            fill_ids=tuple(fill_ids),
        )

    @staticmethod
    def _slice_price_usd(plan: ExecutionPlan, item: Any) -> Decimal:
        price_usd = getattr(item, "price_usd", None)
        if price_usd is not None:
            if price_usd <= ZERO:
                raise FuturesExecutionError(RejectCode.FX_MISSING)
            return _dec(price_usd)
        if plan.price_currency == "USD":
            return item.price_native
        # Never relabel a USDC (or other) price as USD.
        raise FuturesExecutionError(RejectCode.FX_MISSING)

    async def _order_event(
        self,
        cur: Any,
        order_id: str,
        client_order_id: str,
        status: str,
        occurred_at: datetime,
        details: Mapping[str, Any],
    ) -> None:
        await cur.execute(
            """
            insert into public.execution_order_events (
                order_id, status, source, source_event_id, details,
                occurred_at
            ) values (%s, %s, %s, %s, %s, %s)
            """,
            (
                order_id, status, EVENT_SOURCE,
                f"{client_order_id}:{status}",
                _json(_json_safe(dict(details))), occurred_at,
            ),
        )

    async def record_rejection(
        self,
        request: FuturesOrderRequest,
        *,
        code: str,
        details: Mapping[str, Any],
    ) -> ExecutionResult:
        """Persist a refused request as a 'rejected' execution order.

        Only a request with a decision identity or a liquidation is
        persisted, and only when the instrument and leverage are known
        (``details['instrument_id']``; leverage from the request, the open
        position or ``details['leverage']``): the futures order CHECKs need
        them and the repository never invents them. ``requested_quantity``
        is the base quantity when ``details['contract_size']`` (or the open
        position) gives it. Otherwise nothing is written and the result has
        an empty ``order_id``. Idempotent by client_order_id.
        """
        if str(request.agent_id) != self.agent_id:
            raise FuturesExecutionError("plan_agent_mismatch")
        not_persisted = ExecutionResult(
            order_id="",
            client_order_id=request.client_order_id,
            status="rejected",
            filled_contracts=ZERO,
            replayed=False,
            position_episode_id=None,
            reject_code=str(code),
        )
        origin = OrderOrigin(request.origin)
        if request.decision_id is None and origin is not OrderOrigin.LIQUIDATION:
            return not_persisted
        replay = await self._replay_or_conflict(request)
        if replay is not None:
            return replay
        position = self.position(request.symbol)
        instrument_id = details.get("instrument_id") or (
            position.instrument_id if position else None
        )
        leverage = request.leverage or (
            position.leverage if position else None
        ) or _opt_dec(details.get("leverage"))
        contract_size = _opt_dec(details.get("contract_size")) or (
            position.contract_size if position else None
        )
        if (
            not instrument_id
            or leverage is None
            or leverage < 1
            or contract_size is None
            or contract_size <= ZERO
            or request.contracts <= ZERO
        ):
            return not_persisted
        effect = PositionEffect(request.effect)
        side = PositionSide(request.side)
        adding = effect.value in ADDING
        order_side = "buy" if (side is PositionSide.LONG) == adding else "sell"
        now = _dec_time(details.get("rejected_at"))
        order_id = str(uuid4())
        episode_id = (
            position.position_episode_id
            if position is not None and position.side is side
            else None
        )
        async with self._conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.execution_orders (
                    id, decision_id, agent_id, position_episode_id,
                    exchange, symbol, side, execution_mode, simulated,
                    client_order_id, requested_quantity,
                    requested_notional_usd, status,
                    created_at, updated_at, market_type, position_side,
                    position_effect, reduce_only, venue, instrument_id,
                    contract_quantity, leverage, origin, request_fingerprint
                ) values (
                    %s, %s, %s, %s, %s, %s, %s, 'paper', true, %s, %s, %s,
                    'submitted', coalesce(%s, now()), coalesce(%s, now()),
                    'FUTURES', %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                """,
                (
                    order_id, request.decision_id, self.agent_id, episode_id,
                    PAPER_FUTURES_EXCHANGE, request.symbol, order_side,
                    request.client_order_id,
                    request.contracts * contract_size,
                    _usd(_dec(details.get("requested_notional_usd") or 0)),
                    now, now, side.value, effect.value, not adding,
                    PAPER_FUTURES_VENUE, instrument_id, request.contracts,
                    leverage, origin.value, request_fingerprint(request),
                ),
            )
            occurred = now
            if occurred is None:
                await cur.execute("select now() as now")
                occurred = (await cur.fetchone())["now"]
            await self._order_event(
                cur, order_id, request.client_order_id, "submitted",
                occurred, {"simulated": True, "origin": origin.value},
            )
            validate_execution_order_status_transition("submitted", "rejected")
            await self._order_event(
                cur, order_id, request.client_order_id, "rejected", occurred,
                {
                    "simulated": True,
                    "code": str(code),
                    "details": _json_safe(dict(details)),
                },
            )
            await cur.execute(
                """
                update public.execution_orders
                   set status = 'rejected', updated_at = %s
                 where id = %s
                """,
                (occurred, order_id),
            )
        return ExecutionResult(
            order_id=order_id,
            client_order_id=request.client_order_id,
            status="rejected",
            filled_contracts=ZERO,
            replayed=False,
            position_episode_id=episode_id,
            reject_code=str(code),
        )

    async def apply_funding(self, entries: Sequence[FundingAccrual]) -> int:
        """Apply funding settlements once each; a repeat is a no-op.

        Payments beyond free cash never consume reserved margin: cash is
        lowered to the reserved margin and the shortfall becomes
        ``insolvency_deficit_usd`` (ledger entry ``{event_key}:insolvency``).
        """
        applied = 0
        async with self._conn.cursor() as cur:
            for accrual in entries:
                if str(accrual.agent_id) != self.agent_id:
                    raise FuturesExecutionError("funding_agent_mismatch")
                amount = _usd(accrual.amount_usd)
                await cur.execute(
                    """
                    insert into public.futures_paper_ledger_entries (
                        agent_id, position_episode_id, symbol, entry_type,
                        amount_usd, amount_native, currency, event_key, fx,
                        details, occurred_at
                    ) values (
                        %s, %s, %s, 'funding', %s, %s, %s, %s, %s, %s, %s
                    )
                    on conflict (event_key) do nothing
                    returning id
                    """,
                    (
                        self.agent_id, accrual.position_episode_id,
                        accrual.symbol, amount, accrual.amount_settle,
                        accrual.settle_currency, accrual.event_key,
                        _json(_json_safe(dict(accrual.fx))),
                        _json({
                            "funding_rate": str(accrual.funding_rate),
                            "base_quantity": str(accrual.base_quantity),
                            "mark_price_native": str(
                                accrual.mark_price_native
                            ),
                            "side": PositionSide(accrual.side).value,
                        }),
                        accrual.funding_time,
                    ),
                )
                inserted = await cur.fetchone()
                if inserted is None:
                    continue
                await cur.execute(
                    """
                    insert into public.futures_paper_funding_events (
                        agent_id, position_episode_id, symbol,
                        instrument_id, funding_time, side, base_quantity,
                        mark_price_native, funding_rate, amount_settle,
                        amount_usd, settle_currency, ledger_entry_id
                    ) values (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    """,
                    (
                        self.agent_id, accrual.position_episode_id,
                        accrual.symbol, accrual.instrument_id,
                        accrual.funding_time,
                        PositionSide(accrual.side).value,
                        accrual.base_quantity, accrual.mark_price_native,
                        accrual.funding_rate, accrual.amount_settle, amount,
                        accrual.settle_currency, inserted["id"],
                    ),
                )
                await cur.execute(
                    """
                    select cash_balance_usd, reserved_margin_usd
                      from public.paper_accounts where agent_id = %s
                    """,
                    (self.agent_id,),
                )
                account = await cur.fetchone()
                cash = _dec(account["cash_balance_usd"])
                reserved = _dec(account["reserved_margin_usd"])
                new_cash = cash + amount
                shortfall = ZERO
                if new_cash < reserved:
                    shortfall = reserved - new_cash
                    new_cash = reserved
                    await cur.execute(
                        """
                        insert into public.futures_paper_ledger_entries (
                            agent_id, position_episode_id, symbol,
                            entry_type, amount_usd, amount_native, currency,
                            event_key, details, occurred_at
                        ) values (
                            %s, %s, %s, 'insolvency_deficit', %s, %s, 'USD',
                            %s, %s, %s
                        )
                        """,
                        (
                            self.agent_id, accrual.position_episode_id,
                            accrual.symbol, shortfall, shortfall,
                            f"{accrual.event_key}:insolvency",
                            _json({"cause": "funding"}),
                            accrual.funding_time,
                        ),
                    )
                await cur.execute(
                    """
                    update public.paper_accounts
                       set cash_balance_usd = %s,
                           insolvency_deficit_usd =
                               insolvency_deficit_usd + %s,
                           futures_funding_usd = futures_funding_usd + %s,
                           updated_at = now()
                     where agent_id = %s
                    """,
                    (new_cash, shortfall, amount, self.agent_id),
                )
                await cur.execute(
                    """
                    update public.paper_positions
                       set last_funding_at = greatest(
                               coalesce(last_funding_at, %s), %s)
                     where agent_id = %s
                       and position_episode_id = %s
                       and market_type = 'FUTURES'
                    """,
                    (
                        accrual.funding_time, accrual.funding_time,
                        self.agent_id, accrual.position_episode_id,
                    ),
                )
                applied += 1
        if applied:
            await self._refresh()
        return applied

    async def record_liquidation(
        self,
        *,
        position_episode_id: str,
        symbol: str,
        sequence: int,
        kind: str,
        trigger_mark_price_native: Decimal,
        position_equity_usd: Decimal,
        maintenance_margin_usd: Decimal,
        contracts_before: Decimal,
        contracts_liquidated: Decimal,
        order_id: str,
        details: Mapping[str, Any] | None = None,
    ) -> str:
        """Insert the liquidation event in the liquidation order's transaction.

        ``(position_episode_id, sequence)`` is unique: a second liquidation
        with the same sequence fails and rolls the whole transaction back.
        """
        liquidation_id = str(uuid4())
        async with self._conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.futures_paper_liquidations (
                    id, agent_id, position_episode_id, symbol, sequence,
                    kind, trigger_mark_price_native, position_equity_usd,
                    maintenance_margin_usd, contracts_before,
                    contracts_liquidated, order_id, details
                ) values (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                """,
                (
                    liquidation_id, self.agent_id, position_episode_id,
                    symbol, int(sequence), kind, trigger_mark_price_native,
                    _usd(position_equity_usd), _usd(maintenance_margin_usd),
                    contracts_before, contracts_liquidated, order_id,
                    _json(_json_safe(dict(details or {}))),
                ),
            )
        return liquidation_id


def _dec_time(value: Any) -> datetime | None:
    return value if isinstance(value, datetime) else None


def _result_status(stored: str, filled: Decimal, requested: Decimal) -> str:
    # An IOC remainder is stored as 'cancelled' after 'partially_filled';
    # the execution result reports the fill outcome.
    if stored == "cancelled" and ZERO < filled < requested:
        return "partially_filled"
    return stored


class PostgresFuturesPaperRepository(_PostgresBase):
    """``FuturesPaperRepository`` on PostgreSQL (migration 108)."""

    @asynccontextmanager
    async def lock_agent(
        self, agent_id: str
    ) -> AsyncIterator[_LockedFuturesState]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.paper_accounts
                     where agent_id = %s
                     for update
                    """,
                    (agent_id,),
                )
                account = await cur.fetchone()
                if account is None:
                    raise FuturesExecutionError("paper_account_missing")
                await cur.execute(
                    """
                    select * from public.paper_positions
                     where agent_id = %s and market_type = 'FUTURES'
                     order by symbol
                     for update
                    """,
                    (agent_id,),
                )
                positions = await cur.fetchall()
            yield _LockedFuturesState(conn, str(agent_id), account, positions)

    async def list_open_futures_positions(
        self, agent_id: str | None = None
    ) -> list[FuturesPositionState]:
        rows = await self._fetchall(
            """
            select * from public.paper_positions
             where market_type = 'FUTURES'
               and (%s::uuid is null or agent_id = %s::uuid)
             order by agent_id, symbol
            """,
            (agent_id, agent_id),
        )
        return [_position_from_row(row) for row in rows]

    async def list_funding_targets(
        self, *, closed_since: datetime
    ) -> list[FundingTarget]:
        """Open futures episodes and those closed at or after ``closed_since``."""
        rows = await self._fetchall(
            """
            select e.id as position_episode_id, e.agent_id, e.symbol,
                   e.instrument_id, e.position_side, e.opened_at,
                   e.closed_at,
                   coalesce(p.price_currency, f.price_currency)
                       as price_currency,
                   coalesce(p.settle_currency, f.settle_currency)
                       as settle_currency,
                   (select max(fe.funding_time)
                      from public.futures_paper_funding_events fe
                     where fe.position_episode_id = e.id) as last_funding_at
              from public.position_episodes e
              left join public.paper_positions p
                on p.position_episode_id = e.id
               and p.market_type = 'FUTURES'
              left join lateral (
                select x.price_currency, x.settle_currency
                  from public.execution_fills x
                 where x.position_episode_id = e.id
                   and x.market_type = 'FUTURES'
                 order by x.filled_at, x.id
                 limit 1
              ) f on true
             where e.market_type = 'FUTURES'
               and (e.closed_at is null or e.closed_at >= %s)
             order by e.agent_id, e.symbol, e.opened_at
            """,
            (closed_since,),
        )
        targets = []
        for row in rows:
            if not row["price_currency"] or not row["settle_currency"]:
                continue
            targets.append(
                FundingTarget(
                    agent_id=str(row["agent_id"]),
                    symbol=str(row["symbol"]),
                    instrument_id=str(row["instrument_id"]),
                    position_episode_id=str(row["position_episode_id"]),
                    side=PositionSide(str(row["position_side"])),
                    price_currency=str(row["price_currency"]),
                    settle_currency=str(row["settle_currency"]),
                    since=row["last_funding_at"] or row["opened_at"],
                    until=row["closed_at"],
                )
            )
        return targets

    async def liquidation_count(self, position_episode_id: str) -> int:
        row = await self._fetchone(
            """
            select count(*) as n from public.futures_paper_liquidations
             where position_episode_id = %s
            """,
            (position_episode_id,),
        )
        return int(row["n"]) if row else 0

    async def base_quantity_at(
        self, position_episode_id: str, at: datetime
    ) -> Decimal:
        """Base quantity of the episode at ``at`` from its fills only."""
        row = await self._fetchone(
            """
            select coalesce(sum(
                     case when position_effect in ('OPEN', 'INCREASE')
                          then quantity else -quantity end
                   ), 0) as quantity
              from public.execution_fills
             where position_episode_id = %s
               and market_type = 'FUTURES'
               and filled_at <= %s
            """,
            (position_episode_id, at),
        )
        return _dec(row["quantity"]) if row else ZERO

    async def latest_market_snapshot(
        self, symbol: str, at: datetime | None = None
    ) -> FuturesMarketSnapshot | None:
        row = await self._fetchone(
            """
            select * from public.futures_market_snapshots
             where venue = 'okx' and internal_symbol = %s
               and (%s::timestamptz is null or observed_at <= %s::timestamptz)
             order by observed_at desc, id desc
             limit 1
            """,
            (symbol, at, at),
        )
        if row is None:
            return None
        return FuturesMarketSnapshot(
            internal_symbol=row["internal_symbol"],
            instrument_id=row["instrument_id"],
            price_currency=row["price_currency"],
            mark_price=_dec(row["mark_price"]),
            mark_observed_at=row["mark_observed_at"],
            index_price=_opt_dec(row["index_price"]),
            index_observed_at=row["index_observed_at"],
            last_price=_opt_dec(row["last_price"]),
            bid_price=_opt_dec(row["bid_price"]),
            ask_price=_opt_dec(row["ask_price"]),
            quote_observed_at=row["quote_observed_at"],
            funding=FundingObservation(
                FundingStatus(row["funding_status"]),
                rate=_opt_dec(row["funding_rate"]),
                next_funding_at=row["next_funding_at"],
            ),
            observed_at=row["observed_at"],
            source=row["source"],
        )

    async def funding_times_between(
        self,
        symbol: str,
        after: datetime,
        until: datetime,
    ) -> list[datetime]:
        """Funding times OKX announced for ``symbol`` in ``(after, until]``."""
        rows = await self._fetchall(
            """
            select distinct next_funding_at
              from public.futures_market_snapshots
             where venue = 'okx' and internal_symbol = %s
               and funding_status = 'rate_published'
               and next_funding_at is not null
               and next_funding_at > %s
               and next_funding_at <= %s
             order by next_funding_at
            """,
            (symbol, after, until),
        )
        return [row["next_funding_at"] for row in rows]

    async def funding_snapshot_for(
        self,
        symbol: str,
        funding_time: datetime,
        max_gap_seconds: int,
        *,
        instrument_id: str | None = None,
    ) -> FundingSnapshot | None:
        """Mark and rate for one funding time, or ``None`` (never invented)."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select instrument_id, price_currency, mark_price,
                           mark_observed_at
                      from public.futures_market_snapshots
                     where venue = 'okx' and internal_symbol = %s
                       and (%s::text is null or instrument_id = %s::text)
                       and mark_observed_at <= %s
                       and mark_observed_at >= %s
                     order by mark_observed_at desc, id desc
                     limit 1
                    """,
                    (
                        symbol, instrument_id, instrument_id, funding_time,
                        funding_time - timedelta(seconds=int(max_gap_seconds)),
                    ),
                )
                mark = await cur.fetchone()
                await cur.execute(
                    """
                    select instrument_id, funding_rate, observed_at
                      from public.futures_market_snapshots
                     where venue = 'okx' and internal_symbol = %s
                       and (%s::text is null or instrument_id = %s::text)
                       and funding_status = 'rate_published'
                       and next_funding_at = %s
                       and observed_at <= %s
                     order by observed_at desc, id desc
                     limit 1
                    """,
                    (symbol, instrument_id, instrument_id, funding_time,
                     funding_time),
                )
                rate = await cur.fetchone()
        if mark is None or rate is None:
            return None
        if mark["instrument_id"] != rate["instrument_id"]:
            return None
        return FundingSnapshot(
            symbol=symbol,
            instrument_id=mark["instrument_id"],
            price_currency=mark["price_currency"],
            funding_time=funding_time,
            mark_price_native=_dec(mark["mark_price"]),
            mark_observed_at=mark["mark_observed_at"],
            funding_rate=_dec(rate["funding_rate"]),
            rate_observed_at=rate["observed_at"],
        )

    async def reconcile(
        self, agent_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Read-only consistency check; an empty list means consistent.

        * reserved_margin_usd == sum of the agent's open futures
          initial_margin_usd;
        * each open position's contracts and base quantity == the signed sum
          of its episode's fills;
        * each open episode's margin ledger sum == its initial_margin_usd;
        * a closed futures episode keeps no residual margin;
        * every open futures episode has its position row and vice versa.
        """
        discrepancies: list[dict[str, Any]] = []
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select pa.agent_id, pa.reserved_margin_usd,
                           coalesce(sum(pp.initial_margin_usd), 0)
                             as positions_margin_usd
                      from public.paper_accounts pa
                      left join public.paper_positions pp
                        on pp.agent_id = pa.agent_id
                       and pp.market_type = 'FUTURES'
                     where (%s::uuid is null or pa.agent_id = %s::uuid)
                     group by pa.agent_id, pa.reserved_margin_usd
                    having pa.reserved_margin_usd
                           <> coalesce(sum(pp.initial_margin_usd), 0)
                    """,
                    (agent_id, agent_id),
                )
                for row in await cur.fetchall():
                    discrepancies.append({
                        "kind": "reserved_margin_mismatch",
                        "agent_id": str(row["agent_id"]),
                        "reserved_margin_usd": _dec(row["reserved_margin_usd"]),
                        "positions_margin_usd": _dec(
                            row["positions_margin_usd"]
                        ),
                    })

                await cur.execute(
                    """
                    select pp.agent_id, pp.symbol, pp.position_episode_id,
                           pp.contract_quantity, pp.quantity,
                           pp.initial_margin_usd,
                           coalesce(f.contracts, 0) as fill_contracts,
                           coalesce(f.base_quantity, 0) as fill_quantity,
                           coalesce(l.margin, 0) as ledger_margin_usd,
                           pe.closed_at
                      from public.paper_positions pp
                      join public.position_episodes pe
                        on pe.id = pp.position_episode_id
                      left join lateral (
                        select sum(case when ef.position_effect
                                            in ('OPEN', 'INCREASE')
                                        then ef.contract_quantity
                                        else -ef.contract_quantity end)
                                 as contracts,
                               sum(case when ef.position_effect
                                            in ('OPEN', 'INCREASE')
                                        then ef.quantity
                                        else -ef.quantity end)
                                 as base_quantity
                          from public.execution_fills ef
                         where ef.position_episode_id = pp.position_episode_id
                           and ef.market_type = 'FUTURES'
                      ) f on true
                      left join lateral (
                        select sum(le.amount_usd) as margin
                          from public.futures_paper_ledger_entries le
                         where le.position_episode_id = pp.position_episode_id
                           and le.entry_type in (
                             'margin_reserve', 'margin_release')
                      ) l on true
                     where pp.market_type = 'FUTURES'
                       and (%s::uuid is null or pp.agent_id = %s::uuid)
                    """,
                    (agent_id, agent_id),
                )
                for row in await cur.fetchall():
                    base = {
                        "agent_id": str(row["agent_id"]),
                        "symbol": row["symbol"],
                        "position_episode_id": str(row["position_episode_id"]),
                    }
                    if row["closed_at"] is not None:
                        discrepancies.append({
                            **base, "kind": "position_on_closed_episode",
                        })
                    if (
                        _dec(row["contract_quantity"])
                        != _dec(row["fill_contracts"])
                        or _dec(row["quantity"]) != _dec(row["fill_quantity"])
                    ):
                        discrepancies.append({
                            **base,
                            "kind": "position_fills_mismatch",
                            "contracts": _dec(row["contract_quantity"]),
                            "fill_contracts": _dec(row["fill_contracts"]),
                            "base_quantity": _dec(row["quantity"]),
                            "fill_base_quantity": _dec(row["fill_quantity"]),
                        })
                    if (
                        _dec(row["initial_margin_usd"])
                        != _dec(row["ledger_margin_usd"])
                    ):
                        discrepancies.append({
                            **base,
                            "kind": "position_margin_ledger_mismatch",
                            "initial_margin_usd": _dec(
                                row["initial_margin_usd"]
                            ),
                            "ledger_margin_usd": _dec(
                                row["ledger_margin_usd"]
                            ),
                        })

                await cur.execute(
                    """
                    select pe.id, pe.agent_id, pe.symbol, pe.closed_at,
                           coalesce((
                             select sum(le.amount_usd)
                               from public.futures_paper_ledger_entries le
                              where le.position_episode_id = pe.id
                                and le.entry_type in (
                                  'margin_reserve', 'margin_release')
                           ), 0) as ledger_margin_usd,
                           exists (
                             select 1 from public.paper_positions pp
                              where pp.position_episode_id = pe.id
                           ) as has_position
                      from public.position_episodes pe
                     where pe.market_type = 'FUTURES'
                       and (%s::uuid is null or pe.agent_id = %s::uuid)
                    """,
                    (agent_id, agent_id),
                )
                for row in await cur.fetchall():
                    base = {
                        "agent_id": str(row["agent_id"]),
                        "symbol": row["symbol"],
                        "position_episode_id": str(row["id"]),
                    }
                    if row["closed_at"] is not None:
                        if _dec(row["ledger_margin_usd"]) != ZERO:
                            discrepancies.append({
                                **base,
                                "kind": "closed_episode_residual_margin",
                                "ledger_margin_usd": _dec(
                                    row["ledger_margin_usd"]
                                ),
                            })
                    elif not row["has_position"]:
                        discrepancies.append({
                            **base, "kind": "open_episode_without_position",
                        })
        return discrepancies


__all__ = [
    "FundingSnapshot",
    "PostgresFuturesPaperRepository",
]
