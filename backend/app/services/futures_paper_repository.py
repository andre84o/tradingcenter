"""PostgreSQL persistence of futures PAPER execution (phase C).

docs/okx-futures-long-short.md, "Phase C: execution model", in particular
"Persistence and concurrency", "Isolated margin and cash", "Funding" and
"Maintenance margin and liquidation"; migrations 107 and 108.

``PostgresFuturesPaperMixin`` is mixed into ``PostgresColonyRepository``.
It never computes economics itself: the pure engine
(``app.services.paper_futures``) is passed in as a callable and runs on the
state this module reads from rows it has locked. The repository's job is to

* lock in the same order as SPOT ``apply_fill`` (``paper_accounts`` FOR
  UPDATE, then the ``paper_positions`` row FOR UPDATE), so two orders of one
  agent serialize and each sees what the previous one committed;
* check that the engine's result belongs to exactly the locked state
  (``stale_position_state`` / ``stale_account_state``) and is internally
  consistent before anything is written;
* write one economic event (order fill, funding period, liquidation step) in
  one transaction, idempotently: an order is keyed by
  ``client_order_id = paper-futures:{decision_id}``, funding by
  ``(position_episode_id, funding_time)`` and liquidation by the decision and
  ``(position_episode_id, sequence)``.

A refusal after the decision was recorded (engine refusal, stale state, the
PAPER entry pause of migration 087) rolls back to a savepoint, so the
decision and its risk evaluation stay but no order, fill, trade, position,
account or ledger row changes.

v1 conventions that the documentation states:

* ``paper_positions.quantity`` is the base quantity (contracts x ctVal x
  ctMult); ``contract_quantity`` holds the contracts.
* ``max_exit_at`` is ``FUTURES_NO_TIME_EXIT_AT``: futures positions have no
  time exit in v1, and the sentinel keeps every SPOT time-exit reader away
  from them.
* A partially filled IOC order ends ``cancelled`` (events ``submitted`` ->
  ``partially_filled`` -> ``cancelled``): ``partially_filled`` is not a
  terminal status in ``execution_order_state`` and an IOC remainder never
  rests. The returned record says ``partially_filled``.
* ``realized_pnl_usd`` on fills, trades and the account mirrors SPOT: net of
  the fill's fee on REDUCE/CLOSE, zero on OPEN/INCREASE. The position's own
  ``realized_pnl_usd`` is gross; its fees are in ``fees_paid_usd``.
* Funding is settled in cash and never added to
  ``paper_accounts.cumulative_funding_fee_usd``.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any, Callable
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from app.domain.futures_paper import (
    ENGINE_VERSION,
    FUNDING_MODEL_VERSION,
    LIQUIDATION_MODEL_VERSION,
    FundingPayment,
    FuturesAccountState,
    FuturesContractTerms,
    FuturesExecutionError,
    FuturesFillResult,
    FuturesOrderRequest,
    FuturesPositionState,
    FuturesRiskDecision,
)
from app.domain.trading import (
    ADDING_EFFECTS,
    REDUCING_EFFECTS,
    PositionEffect,
    PositionSide,
    order_side_for,
)
from app.services.colony_repository import ColonyRepositoryError
from app.services.execution_order_state import (
    validate_execution_order_status_transition,
)
from app.services.knowledge_bank import canonical_fingerprint

logger = logging.getLogger(__name__)

ZERO = Decimal("0")
USD_QUANTUM = Decimal("0.00000001")
# Engine values are Decimal arithmetic; consistency checks allow only noise
# far below the 8-decimal USD columns.
CONSISTENCY_TOLERANCE = Decimal("0.000000001")
PAPER_EXCHANGE = "paper"
CLIENT_ORDER_PREFIX = "paper-futures"
# Futures positions have no time exit in v1. ``paper_positions.max_exit_at``
# is NOT NULL and SPOT time-exit readers select ``max_exit_at <= now``; the
# sentinel keeps them away from futures rows.
FUTURES_NO_TIME_EXIT_AT = datetime(9999, 12, 31, tzinfo=timezone.utc)
ENTRY_PAUSE_MARKER = "PAPER_ENTRY_PAUSED"

EXECUTION_STATUSES = frozenset(
    {"filled", "partially_filled", "duplicate", "refused"}
)


@dataclass(frozen=True)
class FuturesExecutionRecord:
    """Outcome of ``execute_futures_order``.

    ``status``: ``filled``, ``partially_filled`` (IOC remainder cancelled),
    ``duplicate`` (the decision was already executed or evaluated; nothing
    booked) or ``refused`` (decision and risk evaluation recorded, nothing
    else; ``reason`` is the stable code).
    """

    status: str
    decision_id: UUID
    order_id: UUID | None = None
    fill_id: UUID | None = None
    result: FuturesFillResult | None = None
    reason: str = ""
    position_episode_id: UUID | None = None

    def __post_init__(self) -> None:
        if self.status not in EXECUTION_STATUSES:
            raise ValueError(f"unknown futures execution status {self.status}")


class _Refusal(Exception):
    """Internal: abort the savepoint and report a stable refusal code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def client_order_id_for(decision_id: UUID | str) -> str:
    return f"{CLIENT_ORDER_PREFIX}:{decision_id}"


def decision_action_for(
    side: PositionSide, effect: PositionEffect
) -> str:
    """``agent_decisions.action`` (enum trade_action) for a futures intent."""

    if effect == PositionEffect.OPEN:
        return order_side_for(side, effect).value.lower()
    return {
        PositionEffect.INCREASE: "increase",
        PositionEffect.REDUCE: "reduce",
        PositionEffect.CLOSE: "close",
    }[effect]


def _q8(value: Decimal) -> Decimal:
    return Decimal(value).quantize(USD_QUANTUM, rounding=ROUND_HALF_EVEN)


def _dec(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _close(left: Decimal, right: Decimal) -> bool:
    return abs(left - right) <= CONSISTENCY_TOLERANCE


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (UUID, PositionSide, PositionEffect)):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if hasattr(value, "value") and isinstance(getattr(value, "value"), str):
        return value.value
    return value


def _jsonb(value: Any) -> Jsonb:
    return Jsonb(_json_safe(value))


def account_state_from_row(row: dict[str, Any]) -> FuturesAccountState:
    return FuturesAccountState(
        agent_id=UUID(str(row["agent_id"])),
        cash_usd=_dec(row["cash_balance_usd"]),
        reserved_margin_usd=_dec(row["reserved_margin_usd"]),
        deficit_usd=_dec(row["futures_deficit_usd"]),
    )


def position_state_from_row(row: dict[str, Any]) -> FuturesPositionState:
    return FuturesPositionState(
        agent_id=UUID(str(row["agent_id"])),
        symbol=str(row["symbol"]),
        instrument_id=str(row["instrument_id"]),
        side=PositionSide(str(row["position_side"])),
        contracts=_dec(row["contract_quantity"]),
        entry_price=_dec(row["average_entry_price_usd"]),
        leverage=_dec(row["leverage"]),
        margin_usd=_dec(row["initial_margin_usd"]),
        realized_pnl_usd=_dec(row["realized_pnl_usd"]),
        fees_paid_usd=_dec(row["fees_paid_usd"]),
        funding_net_usd=_dec(row["funding_net_usd"]),
        last_funding_at=row.get("last_funding_at"),
        position_episode_id=UUID(str(row["position_episode_id"])),
        version=int(row["futures_version"]),
        liquidation_pending=bool(row["liquidation_pending"]),
    )


def _is_entry_pause(exc: BaseException) -> bool:
    return ENTRY_PAUSE_MARKER in str(exc)


async def _lock_account(cur: Any, agent_id: str) -> dict[str, Any]:
    await cur.execute(
        """
        select *
          from public.paper_accounts
         where agent_id = %s
         for update
        """,
        (agent_id,),
    )
    account = await cur.fetchone()
    if account is None:
        raise ColonyRepositoryError(
            f"Paper account missing for agent {agent_id}"
        )
    return dict(account)


async def _lock_position(
    cur: Any, agent_id: str, symbol: str
) -> dict[str, Any] | None:
    await cur.execute(
        """
        select *
          from public.paper_positions
         where agent_id = %s and symbol = %s
         for update
        """,
        (agent_id, symbol),
    )
    row = await cur.fetchone()
    if row is None:
        return None
    row = dict(row)
    if row["market_type"] != "FUTURES":
        # Futures symbols carry ``:KIND`` and the 107 CHECKs keep spot rows
        # away from them; a non-FUTURES row here is an integrity failure.
        raise ColonyRepositoryError(
            f"paper position {symbol} for agent {agent_id} is not FUTURES"
        )
    return row


def _require_genome_provenance(
    action: str, decision: dict[str, Any]
) -> tuple[UUID | None, str | None]:
    snapshot = decision.get("strategy_snapshot") or {}
    identity = (
        snapshot.get("strategy_identity")
        if isinstance(snapshot, dict)
        else None
    )
    identity = identity if isinstance(identity, dict) else {}
    raw_version = decision.get("strategy_version_id") or identity.get(
        "strategy_version_id"
    )
    strategy_version_id = UUID(str(raw_version)) if raw_version else None
    fingerprint = str(
        decision.get("genome_fingerprint")
        or identity.get("genome_fingerprint")
        or ""
    ).strip() or None
    # Same rule as SPOT ``save_decision`` for a real runtime entry.
    if (
        action in {"buy", "sell", "increase"}
        and isinstance(snapshot, dict)
        and "runtime_decision_context" in snapshot
    ):
        genome = snapshot.get("agent_genome")
        if (
            not isinstance(genome, dict)
            or not genome
            or fingerprint != canonical_fingerprint(genome)
        ):
            raise ColonyRepositoryError(
                "futures entry decision requires frozen matching genome "
                "provenance"
            )
    return strategy_version_id, fingerprint


async def _insert_decision(
    cur: Any,
    *,
    decision_id: UUID,
    agent_id: str,
    symbol: str,
    action: str,
    decision: dict[str, Any],
) -> bool:
    """Insert the decision row; False when that id already existed."""

    strategy_version_id, fingerprint = _require_genome_provenance(
        action, decision
    )
    market_snapshot = decision.get("market_snapshot") or {}
    raw_observation = decision.get("market_observation_id")
    if raw_observation is None and isinstance(market_snapshot, dict):
        raw_observation = market_snapshot.get("market_observation_id")
    await cur.execute(
        """
        insert into public.agent_decisions (
            id, agent_id, symbol, action, confidence,
            rationale_summary, market_snapshot,
            intelligence_run_id, strategy_score,
            strategy_snapshot, strategy_version_id,
            genome_fingerprint, market_observation_id
        )
        values (
            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
        )
        on conflict (id) do nothing
        returning id
        """,
        (
            decision_id,
            agent_id,
            symbol,
            action,
            decision.get("confidence"),
            str(
                decision.get("rationale")
                or decision.get("rationale_summary")
                or ""
            )[:2000],
            _jsonb(market_snapshot),
            decision.get("intelligence_run_id"),
            decision.get("strategy_score"),
            _jsonb(decision.get("strategy_snapshot") or {}),
            strategy_version_id,
            fingerprint,
            int(raw_observation) if raw_observation is not None else None,
        ),
    )
    inserted = await cur.fetchone() is not None
    if not inserted:
        await cur.execute(
            "select agent_id, symbol from public.agent_decisions where id = %s",
            (decision_id,),
        )
        existing = await cur.fetchone()
        if existing is None or str(existing["agent_id"]) != agent_id or (
            existing["symbol"] != symbol
        ):
            raise ColonyRepositoryError(
                f"decision {decision_id} belongs to another agent or symbol"
            )
    return inserted


async def _existing_order(
    cur: Any, decision_id: UUID
) -> dict[str, Any] | None:
    await cur.execute(
        """
        select o.id as order_id, o.position_episode_id,
               (select f.id
                  from public.execution_fills f
                 where f.order_id = o.id
                 order by f.filled_at, f.id
                 limit 1) as fill_id
          from public.execution_orders o
         where o.exchange = %s and o.client_order_id = %s
        """,
        (PAPER_EXCHANGE, client_order_id_for(decision_id)),
    )
    row = await cur.fetchone()
    return dict(row) if row is not None else None


def _check_fill_result(
    *,
    result: FuturesFillResult,
    request: FuturesOrderRequest | None,
    agent_id: str,
    terms: FuturesContractTerms,
    venue: str,
    instrument_id: str,
    locked_position: FuturesPositionState | None,
    locked_account: FuturesAccountState,
) -> None:
    """Fail closed unless the engine result belongs to the locked state."""

    actual = result.request
    if request is not None and (
        actual.symbol != request.symbol
        or actual.side != request.side
        or actual.effect != request.effect
        or actual.contracts != request.contracts
        or actual.liquidation != request.liquidation
    ):
        raise _Refusal("request_mismatch")
    if str(actual.agent_id) != agent_id:
        raise _Refusal("request_mismatch")
    if (
        actual.symbol != terms.internal_symbol
        or terms.instrument_id != instrument_id
        or terms.venue != venue
    ):
        raise _Refusal("instrument_mismatch")
    if terms.price_currency != "USD":
        # Price columns are *_usd; another price currency needs its own
        # conversion of every price field first.
        raise _Refusal("unsupported_price_currency")
    if result.order_side != order_side_for(actual.side, actual.effect):
        raise _Refusal("order_side_mismatch")
    if not (ZERO < result.filled_contracts <= result.requested_contracts):
        raise _Refusal("inconsistent_fill_result")
    if result.avg_fill_price <= ZERO:
        raise _Refusal("inconsistent_fill_result")

    before = result.position_before
    if (before is None) != (locked_position is None):
        raise _Refusal("stale_position_state")
    if before is not None and locked_position is not None and (
        before.contracts != locked_position.contracts
        or before.version != locked_position.version
        or before.side != locked_position.side
    ):
        raise _Refusal("stale_position_state")
    if actual.effect == PositionEffect.OPEN and locked_position is not None:
        raise _Refusal("stale_position_state")
    if actual.effect != PositionEffect.OPEN and (
        locked_position is None or locked_position.side != actual.side
    ):
        raise _Refusal("stale_position_state")

    account_before = result.account_before
    if (
        account_before.cash_usd != locked_account.cash_usd
        or account_before.reserved_margin_usd
        != locked_account.reserved_margin_usd
        or account_before.deficit_usd != locked_account.deficit_usd
    ):
        raise _Refusal("stale_account_state")

    after = result.position_after
    if after is not None and after.contracts <= ZERO:
        after = None
    margin_before = locked_position.margin_usd if locked_position else ZERO
    margin_after = after.margin_usd if after is not None else ZERO
    account_after = result.account_after
    if not _close(
        account_after.reserved_margin_usd - locked_account.reserved_margin_usd,
        margin_after - margin_before,
    ):
        raise _Refusal("inconsistent_fill_result")
    if not _close(
        account_after.cash_usd - locked_account.cash_usd,
        result.cash_delta_usd,
    ) or not _close(
        account_after.deficit_usd - locked_account.deficit_usd,
        result.deficit_delta_usd,
    ):
        raise _Refusal("inconsistent_fill_result")
    if (
        account_after.cash_usd < ZERO
        or account_after.deficit_usd < ZERO
        or margin_after < ZERO
        or account_after.reserved_margin_usd > account_after.cash_usd
    ):
        raise _Refusal("inconsistent_fill_result")
    if result.fee_usd < ZERO or result.fee_settle < ZERO:
        raise _Refusal("inconsistent_fill_result")

    if actual.effect in ADDING_EFFECTS:
        if after is None:
            raise _Refusal("inconsistent_fill_result")
        expected = (
            locked_position.contracts if locked_position else ZERO
        ) + result.filled_contracts
    else:
        expected = locked_position.contracts - result.filled_contracts
    if (after.contracts if after is not None else ZERO) != expected:
        raise _Refusal("inconsistent_fill_result")
    if after is not None:
        if after.side != actual.side or after.entry_price <= ZERO:
            raise _Refusal("inconsistent_fill_result")
        if result.maintenance_margin_after_usd is None or (
            result.maintenance_margin_after_usd < ZERO
        ):
            raise _Refusal("inconsistent_fill_result")
        if (
            result.liquidation_price_after is not None
            and result.liquidation_price_after <= ZERO
        ):
            raise _Refusal("inconsistent_fill_result")


async def _book_fill(
    cur: Any,
    *,
    agent_id: str,
    decision_id: UUID,
    result: FuturesFillResult,
    locked_row: dict[str, Any] | None,
    locked_account_row: dict[str, Any],
    terms: FuturesContractTerms,
    venue: str,
    instrument_id: str,
    now: datetime,
    liquidation: bool,
) -> tuple[UUID, UUID, UUID, str]:
    """Write one checked engine fill. Returns (order, fill, episode, status)."""

    request = result.request
    effect = request.effect
    side = request.side
    order_side = result.order_side.value.lower()
    contract_size = terms.contract_value * terms.contract_multiplier
    if contract_size <= ZERO:
        raise _Refusal("inconsistent_contract_terms")
    if locked_row is not None and _dec(locked_row["contract_size"]) != (
        contract_size
    ):
        # The open position was booked under other contract terms; mixing
        # them would corrupt base quantity, PnL and margin.
        raise _Refusal("contract_terms_changed")

    filled = result.filled_contracts
    base_filled = filled * contract_size
    base_requested = result.requested_contracts * contract_size
    reducing = effect in REDUCING_EFFECTS
    partial = result.partial
    fee_usd = result.fee_usd
    slippage_usd = max(result.slippage_cost_usd, ZERO)
    gross_pnl_usd = result.realized_pnl_usd if reducing else ZERO
    # SPOT convention: realized on fills/trades/account is net of the
    # fill's own fee for a reducing fill and zero for an adding one.
    realized_net_usd = gross_pnl_usd - fee_usd if reducing else ZERO
    settle_pnl = result.realized_pnl_settle if reducing else ZERO
    fx = result.pnl_fx if (reducing and result.pnl_fx is not None) else (
        result.fee_fx
    )

    if effect == PositionEffect.OPEN:
        episode_id = uuid4()
        await cur.execute(
            """
            insert into public.position_episodes (
                id, agent_id, symbol, opened_at,
                market_type, position_side, venue, instrument_id
            )
            values (%s, %s, %s, %s, 'FUTURES', %s, %s, %s)
            """,
            (
                episode_id,
                agent_id,
                request.symbol,
                now,
                side.value,
                venue,
                instrument_id,
            ),
        )
    else:
        episode_id = UUID(str(locked_row["position_episode_id"]))

    await cur.execute(
        "select market_observation_id from public.agent_decisions where id = %s",
        (decision_id,),
    )
    decision_row = await cur.fetchone()
    market_observation_id = (
        decision_row["market_observation_id"] if decision_row else None
    )

    order_id = uuid4()
    fill_id = uuid4()
    client_order_id = client_order_id_for(decision_id)
    # Requested notional at the average fill price (the IOC remainder had no
    # price); for a full fill it equals the filled notional.
    requested_notional_usd = (
        result.notional_usd * result.requested_contracts / filled
    )
    await cur.execute(
        """
        insert into public.execution_orders (
            id, decision_id, agent_id, position_episode_id,
            exchange, symbol, side, execution_mode, simulated,
            client_order_id, exchange_order_id,
            requested_quantity, requested_notional_usd,
            status, created_at, updated_at,
            market_type, position_side, position_effect, reduce_only,
            venue, instrument_id, contract_quantity, leverage,
            time_in_force
        )
        values (
            %s, %s, %s, %s,
            %s, %s, %s, 'paper', true,
            %s, null,
            %s, %s,
            'submitted', %s, %s,
            'FUTURES', %s, %s, %s,
            %s, %s, %s, %s,
            'IOC'
        )
        """,
        (
            order_id,
            decision_id,
            agent_id,
            episode_id,
            PAPER_EXCHANGE,
            request.symbol,
            order_side,
            client_order_id,
            base_requested,
            _q8(requested_notional_usd),
            now,
            now,
            side.value,
            effect.value,
            reducing,
            venue,
            instrument_id,
            result.requested_contracts,
            request.leverage,
        ),
    )

    async def order_event(status: str, details: dict[str, Any]) -> None:
        await cur.execute(
            """
            insert into public.execution_order_events (
                order_id, status, source, source_event_id, details,
                occurred_at
            )
            values (%s, %s, 'paper_futures_execution', %s, %s, %s)
            """,
            (
                order_id,
                status,
                f"{client_order_id}:{status}",
                _jsonb({"simulated": True, **details}),
                now,
            ),
        )

    await order_event(
        "submitted",
        {
            "time_in_force": "IOC",
            "requested_contracts": result.requested_contracts,
            "liquidation": liquidation,
        },
    )

    await cur.execute(
        """
        insert into public.execution_fills (
            id, order_id, decision_id, agent_id, position_episode_id,
            exchange, symbol, side,
            quantity, fill_price_usd, gross_notional_usd,
            exchange_fee_usd, slippage_cost_usd, realized_pnl_usd,
            exchange_trade_id, market_observation_id,
            filled_at, created_at,
            market_type, position_side, position_effect, reduce_only,
            venue, instrument_id, contract_quantity,
            liquidity, fee_bps, settle_currency, settle_realized_pnl,
            settle_fee, fx_rate_to_usd, fx_side, fx_observed_at, fx_source,
            liquidation
        )
        values (
            %s, %s, %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s,
            null, %s,
            %s, %s,
            'FUTURES', %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s
        )
        """,
        (
            fill_id,
            order_id,
            decision_id,
            agent_id,
            episode_id,
            PAPER_EXCHANGE,
            request.symbol,
            order_side,
            base_filled,
            result.avg_fill_price,
            _q8(result.notional_usd),
            _q8(fee_usd),
            _q8(slippage_usd),
            _q8(realized_net_usd),
            market_observation_id,
            now,
            now,
            side.value,
            effect.value,
            reducing,
            venue,
            instrument_id,
            filled,
            request.liquidity,
            result.fee_bps,
            terms.settle_currency,
            settle_pnl,
            result.fee_settle,
            fx.rate,
            fx.side,
            fx.observed_at,
            fx.source,
            liquidation,
        ),
    )

    fill_status = "partially_filled" if partial else "filled"
    validate_execution_order_status_transition("submitted", fill_status)
    await order_event(
        fill_status,
        {
            "execution_fill_id": fill_id,
            "filled_contracts": filled,
            "avg_fill_price": result.avg_fill_price,
        },
    )
    final_status = fill_status
    if partial:
        # IOC: the unfilled remainder is cancelled at once and never rests.
        validate_execution_order_status_transition(fill_status, "cancelled")
        await order_event(
            "cancelled",
            {
                "reason": "ioc_remainder",
                "cancelled_contracts": result.requested_contracts - filled,
            },
        )
        final_status = "cancelled"
    await cur.execute(
        """
        update public.execution_orders
           set status = %s, updated_at = %s
         where id = %s
        """,
        (final_status, now, order_id),
    )

    await cur.execute(
        """
        insert into public.trades (
            agent_id, decision_id, exchange, symbol, side, quantity,
            average_price, realized_pnl_usd, exchange_fee_usd,
            slippage_cost_usd, execution_mode, simulated,
            gross_notional_usd, opened_at, closed_at,
            position_episode_id, market_observation_id,
            execution_order_id, execution_fill_id,
            market_type, position_side, position_effect, reduce_only,
            venue, instrument_id, contract_quantity,
            liquidity, fee_bps, settle_currency, settle_realized_pnl,
            settle_fee, fx_rate_to_usd, fx_side, fx_observed_at, fx_source,
            liquidation
        )
        values (
            %s, %s, %s, %s, %s, %s,
            %s, %s, %s,
            %s, 'paper', true,
            %s, %s, %s,
            %s, %s,
            %s, %s,
            'FUTURES', %s, %s, %s,
            %s, %s, %s,
            %s, %s, %s, %s,
            %s, %s, %s, %s, %s,
            %s
        )
        """,
        (
            agent_id,
            decision_id,
            PAPER_EXCHANGE,
            request.symbol,
            order_side,
            base_filled,
            result.avg_fill_price,
            _q8(realized_net_usd),
            _q8(fee_usd),
            _q8(slippage_usd),
            _q8(result.notional_usd),
            now,
            now if reducing else None,
            episode_id,
            market_observation_id,
            order_id,
            fill_id,
            side.value,
            effect.value,
            reducing,
            venue,
            instrument_id,
            filled,
            request.liquidity,
            result.fee_bps,
            terms.settle_currency,
            settle_pnl,
            result.fee_settle,
            fx.rate,
            fx.side,
            fx.observed_at,
            fx.source,
            liquidation,
        ),
    )

    # Position ---------------------------------------------------------------
    after = result.position_after
    if after is not None and after.contracts <= ZERO:
        after = None
    margin_before = (
        _dec(locked_row["initial_margin_usd"]) if locked_row else ZERO
    )
    margin_after_db = _q8(after.margin_usd) if after is not None else ZERO
    margin_delta_db = margin_after_db - margin_before

    if after is not None:
        realized_cum = (
            _dec(locked_row["realized_pnl_usd"]) if locked_row else ZERO
        ) + gross_pnl_usd
        fees_cum = (
            _dec(locked_row["fees_paid_usd"]) if locked_row else ZERO
        ) + fee_usd
        if locked_row is None:
            await cur.execute(
                """
                insert into public.paper_positions (
                    agent_id, symbol, quantity, average_entry_price_usd,
                    opened_at, max_exit_at, updated_at, position_episode_id,
                    market_type, position_side, venue, instrument_id,
                    contract_quantity, contract_size, leverage,
                    initial_margin_usd, maintenance_margin_usd,
                    liquidation_price_usd, instrument_metadata_fingerprint,
                    price_currency, settle_currency, realized_pnl_usd,
                    fees_paid_usd, funding_net_usd, liquidation_pending,
                    futures_version
                )
                values (
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    'FUTURES', %s, %s, %s,
                    %s, %s, %s,
                    %s, %s,
                    %s, %s,
                    %s, %s, %s,
                    %s, 0, false,
                    1
                )
                """,
                (
                    agent_id,
                    request.symbol,
                    after.contracts * contract_size,
                    after.entry_price,
                    now,
                    FUTURES_NO_TIME_EXIT_AT,
                    now,
                    episode_id,
                    side.value,
                    venue,
                    instrument_id,
                    after.contracts,
                    contract_size,
                    after.leverage,
                    margin_after_db,
                    _q8(result.maintenance_margin_after_usd),
                    result.liquidation_price_after,
                    terms.metadata_fingerprint,
                    terms.price_currency,
                    terms.settle_currency,
                    _q8(realized_cum),
                    _q8(fees_cum),
                ),
            )
        else:
            await cur.execute(
                """
                update public.paper_positions
                   set quantity = %s,
                       contract_quantity = %s,
                       average_entry_price_usd = %s,
                       leverage = %s,
                       initial_margin_usd = %s,
                       maintenance_margin_usd = %s,
                       liquidation_price_usd = %s,
                       realized_pnl_usd = %s,
                       fees_paid_usd = %s,
                       liquidation_pending = %s,
                       futures_version = futures_version + 1,
                       updated_at = %s
                 where agent_id = %s and symbol = %s
                """,
                (
                    after.contracts * contract_size,
                    after.contracts,
                    after.entry_price,
                    after.leverage,
                    margin_after_db,
                    _q8(result.maintenance_margin_after_usd),
                    result.liquidation_price_after,
                    _q8(realized_cum),
                    _q8(fees_cum),
                    True if liquidation else bool(
                        locked_row["liquidation_pending"]
                    ),
                    now,
                    agent_id,
                    request.symbol,
                ),
            )
    else:
        await cur.execute(
            """
            update public.position_episodes
               set closed_at = %s
             where id = %s and closed_at is null
            """,
            (now, episode_id),
        )
        await cur.execute(
            """
            delete from public.paper_positions
             where agent_id = %s and symbol = %s
            """,
            (agent_id, request.symbol),
        )

    # Account ----------------------------------------------------------------
    reserved_after_db = (
        _dec(locked_account_row["reserved_margin_usd"]) + margin_delta_db
    )
    deficit_after_db = _dec(locked_account_row["futures_deficit_usd"]) + _q8(
        result.deficit_delta_usd
    )
    cash_after_db = _q8(result.account_after.cash_usd)
    if cash_after_db < reserved_after_db or reserved_after_db < ZERO:
        raise _Refusal("inconsistent_fill_result")
    await cur.execute(
        """
        update public.paper_accounts
           set cash_balance_usd = %s,
               reserved_margin_usd = %s,
               futures_deficit_usd = %s,
               realized_pnl_usd = realized_pnl_usd + %s,
               cumulative_exchange_fee_usd = cumulative_exchange_fee_usd + %s,
               cumulative_slippage_cost_usd =
                   cumulative_slippage_cost_usd + %s,
               updated_at = %s
         where agent_id = %s
        """,
        (
            cash_after_db,
            reserved_after_db,
            deficit_after_db,
            _q8(realized_net_usd),
            _q8(fee_usd),
            _q8(slippage_usd),
            now,
            agent_id,
        ),
    )

    # Ledger (same categories and signs as SPOT apply_fill) ------------------
    metadata = {
        "market_type": "FUTURES",
        "symbol": request.symbol,
        "position_side": side.value,
        "position_effect": effect.value,
        "execution_fill_id": fill_id,
        "liquidation": liquidation,
    }
    ledger_rows: list[tuple[Any, ...]] = []
    if fee_usd > ZERO:
        ledger_rows.append(
            (agent_id, "exchange_fee", -_q8(fee_usd), str(decision_id))
        )
    if slippage_usd > ZERO:
        ledger_rows.append(
            (agent_id, "slippage_cost", -_q8(slippage_usd), str(decision_id))
        )
    if gross_pnl_usd != ZERO:
        ledger_rows.append(
            (agent_id, "trading_pnl", _q8(gross_pnl_usd), str(decision_id))
        )
    for row in ledger_rows:
        await cur.execute(
            """
            insert into public.agent_ledger (
                agent_id, category, amount_usd, reference_id, metadata
            )
            values (%s, %s, %s, %s, %s)
            """,
            (*row, _jsonb(metadata)),
        )
    return order_id, fill_id, episode_id, fill_status


async def reconcile_futures_paper_state_on(
    cur: Any, agent_id: UUID | str
) -> dict[str, Any]:
    """Compare stored futures state with what the fills imply. Never repairs.

    Runs on the caller's cursor so it can also check a state inside an open
    transaction.
    """

    agent = str(agent_id)
    differences: list[dict[str, Any]] = []
    await cur.execute(
        """
        select cash_balance_usd, reserved_margin_usd, futures_deficit_usd
          from public.paper_accounts
         where agent_id = %s
        """,
        (agent,),
    )
    account = await cur.fetchone()
    if account is None:
        return {
            "agent_id": agent,
            "clean": False,
            "differences": [{"kind": "account_missing"}],
            "positions": [],
        }
    await cur.execute(
        """
        select p.*,
               e.closed_at as episode_closed_at,
               e.market_type as episode_market_type,
               e.position_side as episode_position_side,
               e.instrument_id as episode_instrument_id,
               coalesce((
                 select sum(case
                              when f.position_effect in ('OPEN', 'INCREASE')
                              then f.contract_quantity
                              else -f.contract_quantity
                            end)
                   from public.execution_fills f
                  where f.position_episode_id = p.position_episode_id
                    and f.market_type = 'FUTURES'
               ), 0) as fill_contracts
          from public.paper_positions p
          join public.position_episodes e on e.id = p.position_episode_id
         where p.agent_id = %s and p.market_type = 'FUTURES'
         order by p.symbol
        """,
        (agent,),
    )
    positions = [dict(row) for row in await cur.fetchall()]
    margin_sum = sum(
        (_dec(row["initial_margin_usd"]) for row in positions), ZERO
    )
    reserved = _dec(account["reserved_margin_usd"])
    if reserved != margin_sum:
        differences.append({
            "kind": "reserved_margin_mismatch",
            "stored_usd": reserved,
            "expected_usd": margin_sum,
            "difference_usd": reserved - margin_sum,
        })
    if reserved > _dec(account["cash_balance_usd"]):
        differences.append({
            "kind": "reserved_exceeds_cash",
            "reserved_usd": reserved,
            "cash_usd": _dec(account["cash_balance_usd"]),
        })
    report_positions: list[dict[str, Any]] = []
    for row in positions:
        contracts = _dec(row["contract_quantity"])
        from_fills = _dec(row["fill_contracts"])
        base = contracts * _dec(row["contract_size"])
        entry = {
            "symbol": row["symbol"],
            "position_episode_id": row["position_episode_id"],
            "contract_quantity": contracts,
            "contracts_from_fills": from_fills,
            "initial_margin_usd": _dec(row["initial_margin_usd"]),
        }
        report_positions.append(entry)
        if contracts != from_fills:
            differences.append({
                "kind": "contracts_mismatch",
                "symbol": row["symbol"],
                "stored_contracts": contracts,
                "contracts_from_fills": from_fills,
            })
        if _dec(row["quantity"]) != base:
            differences.append({
                "kind": "base_quantity_mismatch",
                "symbol": row["symbol"],
                "stored_quantity": _dec(row["quantity"]),
                "expected_quantity": base,
            })
        if (
            row["episode_closed_at"] is not None
            or row["episode_market_type"] != "FUTURES"
            or row["episode_position_side"] != row["position_side"]
            or row["episode_instrument_id"] != row["instrument_id"]
        ):
            differences.append({
                "kind": "episode_mismatch",
                "symbol": row["symbol"],
                "position_episode_id": row["position_episode_id"],
            })
    await cur.execute(
        """
        select e.id, e.symbol,
               coalesce(sum(case
                              when f.position_effect in ('OPEN', 'INCREASE')
                              then f.contract_quantity
                              else -f.contract_quantity
                            end), 0) as net_contracts
          from public.position_episodes e
          left join public.execution_fills f
            on f.position_episode_id = e.id and f.market_type = 'FUTURES'
         where e.agent_id = %s
           and e.market_type = 'FUTURES'
           and e.closed_at is not null
         group by e.id, e.symbol
        having coalesce(sum(case
                              when f.position_effect in ('OPEN', 'INCREASE')
                              then f.contract_quantity
                              else -f.contract_quantity
                            end), 0) <> 0
        """,
        (agent,),
    )
    for row in await cur.fetchall():
        differences.append({
            "kind": "closed_episode_not_flat",
            "symbol": row["symbol"],
            "position_episode_id": row["id"],
            "net_contracts": _dec(row["net_contracts"]),
        })
    await cur.execute(
        """
        select e.id, e.symbol
          from public.position_episodes e
         where e.agent_id = %s
           and e.market_type = 'FUTURES'
           and e.closed_at is null
           and not exists (
             select 1 from public.paper_positions p
              where p.position_episode_id = e.id
           )
        """,
        (agent,),
    )
    for row in await cur.fetchall():
        differences.append({
            "kind": "open_episode_without_position",
            "symbol": row["symbol"],
            "position_episode_id": row["id"],
        })
    return {
        "agent_id": agent,
        "clean": not differences,
        "cash_balance_usd": _dec(account["cash_balance_usd"]),
        "reserved_margin_usd": reserved,
        "expected_reserved_margin_usd": margin_sum,
        "futures_deficit_usd": _dec(account["futures_deficit_usd"]),
        "positions": report_positions,
        "differences": differences,
    }


class PostgresFuturesPaperMixin:
    """Futures PAPER persistence for ``PostgresColonyRepository``.

    Relies on ``_PostgresBase._connection``.
    """

    # Reads ----------------------------------------------------------------

    async def get_futures_account_state(
        self, agent_id: UUID | str
    ) -> FuturesAccountState:
        async with self._connection() as conn:  # type: ignore[attr-defined]
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select agent_id, cash_balance_usd, reserved_margin_usd,
                           futures_deficit_usd
                      from public.paper_accounts
                     where agent_id = %s
                    """,
                    (str(agent_id),),
                )
                row = await cur.fetchone()
        if row is None:
            raise ColonyRepositoryError(
                f"Paper account missing for agent {agent_id}"
            )
        return account_state_from_row(dict(row))

    async def get_futures_position_row(
        self, agent_id: UUID | str, symbol: str
    ) -> dict[str, Any] | None:
        async with self._connection() as conn:  # type: ignore[attr-defined]
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select *
                      from public.paper_positions
                     where agent_id = %s and symbol = %s
                       and market_type = 'FUTURES'
                       and contract_quantity > 0
                    """,
                    (str(agent_id), symbol),
                )
                row = await cur.fetchone()
        return dict(row) if row is not None else None

    async def get_futures_position(
        self, agent_id: UUID | str, symbol: str
    ) -> FuturesPositionState | None:
        row = await self.get_futures_position_row(agent_id, symbol)
        return position_state_from_row(row) if row is not None else None

    async def list_open_futures_positions(
        self, agent_id: UUID | str | None = None
    ) -> list[FuturesPositionState]:
        async with self._connection() as conn:  # type: ignore[attr-defined]
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select *
                      from public.paper_positions
                     where market_type = 'FUTURES'
                       and contract_quantity > 0
                       and (%s::uuid is null or agent_id = %s::uuid)
                     order by agent_id, symbol
                    """,
                    (
                        str(agent_id) if agent_id is not None else None,
                        str(agent_id) if agent_id is not None else None,
                    ),
                )
                rows = await cur.fetchall()
        return [position_state_from_row(dict(row)) for row in rows]

    # Orders ---------------------------------------------------------------

    async def execute_futures_order(
        self,
        *,
        agent: dict[str, Any],
        decision_id: UUID,
        decision: dict[str, Any],
        risk: FuturesRiskDecision,
        request: FuturesOrderRequest,
        simulate: Callable[
            [FuturesPositionState | None, FuturesAccountState],
            FuturesFillResult,
        ],
        terms: FuturesContractTerms,
        venue: str,
        instrument_id: str,
        now: datetime,
    ) -> FuturesExecutionRecord:
        agent_id = str(agent["id"])
        if str(request.agent_id) != agent_id:
            raise ColonyRepositoryError(
                "futures order request belongs to another agent"
            )
        if request.liquidation:
            raise ColonyRepositoryError(
                "liquidation fills go through apply_futures_liquidation"
            )
        action = decision_action_for(request.side, request.effect)
        try:
            async with self._connection() as conn:  # type: ignore[attr-defined]
                async with conn.cursor() as cur:
                    await _insert_decision(
                        cur,
                        decision_id=decision_id,
                        agent_id=agent_id,
                        symbol=request.symbol,
                        action=action,
                        decision=decision,
                    )
                    account_row = await _lock_account(cur, agent_id)

                    existing = await _existing_order(cur, decision_id)
                    if existing is not None:
                        return FuturesExecutionRecord(
                            status="duplicate",
                            decision_id=decision_id,
                            order_id=existing["order_id"],
                            fill_id=existing["fill_id"],
                            reason="already_executed",
                            position_episode_id=existing[
                                "position_episode_id"
                            ],
                        )
                    await cur.execute(
                        """
                        select approved, reason
                          from public.risk_evaluations
                         where decision_id = %s
                        """,
                        (decision_id,),
                    )
                    evaluated = await cur.fetchone()
                    if evaluated is not None:
                        return FuturesExecutionRecord(
                            status="duplicate",
                            decision_id=decision_id,
                            reason="already_evaluated",
                        )

                    await self._insert_futures_risk_evaluation(
                        cur,
                        decision_id=decision_id,
                        agent_id=agent_id,
                        action=action,
                        decision=decision,
                        risk=risk,
                        request=request,
                    )
                    if not risk.approved:
                        return FuturesExecutionRecord(
                            status="refused",
                            decision_id=decision_id,
                            reason=risk.reason or "risk_refused",
                        )
                    if request.contracts > risk.approved_contracts:
                        return FuturesExecutionRecord(
                            status="refused",
                            decision_id=decision_id,
                            reason="exceeds_risk_approval",
                        )

                    locked_row = await _lock_position(
                        cur, agent_id, request.symbol
                    )
                    try:
                        async with conn.transaction():
                            booked = await self._simulate_and_book(
                                cur,
                                agent_id=agent_id,
                                decision_id=decision_id,
                                request=request,
                                simulate=simulate,
                                locked_row=locked_row,
                                account_row=account_row,
                                terms=terms,
                                venue=venue,
                                instrument_id=instrument_id,
                                now=now,
                                liquidation=False,
                            )
                    except _Refusal as refusal:
                        return FuturesExecutionRecord(
                            status="refused",
                            decision_id=decision_id,
                            reason=refusal.code,
                        )
                    result, order_id, fill_id, episode_id, status = booked
                    return FuturesExecutionRecord(
                        status=status,
                        decision_id=decision_id,
                        order_id=order_id,
                        fill_id=fill_id,
                        result=result,
                        reason="ioc_remainder_cancelled"
                        if status == "partially_filled"
                        else "",
                        position_episode_id=episode_id,
                    )
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres futures order transaction failed: {exc}"
            ) from exc

    async def _simulate_and_book(
        self,
        cur: Any,
        *,
        agent_id: str,
        decision_id: UUID,
        request: FuturesOrderRequest | None,
        simulate: Callable[..., FuturesFillResult | None],
        locked_row: dict[str, Any] | None,
        account_row: dict[str, Any],
        terms: FuturesContractTerms,
        venue: str,
        instrument_id: str,
        now: datetime,
        liquidation: bool,
    ) -> tuple[FuturesFillResult, UUID, UUID, UUID, str]:
        """Engine on the locked state, checks, writes. Raises ``_Refusal``."""

        position_state = (
            position_state_from_row(locked_row) if locked_row else None
        )
        account_state = account_state_from_row(account_row)
        try:
            result = simulate(position_state, account_state)
        except FuturesExecutionError as exc:
            raise _Refusal(exc.code) from exc
        if result is None:
            raise _Refusal("no_liquidity")
        if liquidation and result.request.effect not in REDUCING_EFFECTS:
            raise _Refusal("liquidation_must_reduce")
        _check_fill_result(
            result=result,
            request=request,
            agent_id=agent_id,
            terms=terms,
            venue=venue,
            instrument_id=instrument_id,
            locked_position=position_state,
            locked_account=account_state,
        )
        try:
            order_id, fill_id, episode_id, status = await _book_fill(
                cur,
                agent_id=agent_id,
                decision_id=decision_id,
                result=result,
                locked_row=locked_row,
                locked_account_row=account_row,
                terms=terms,
                venue=venue,
                instrument_id=instrument_id,
                now=now,
                liquidation=liquidation,
            )
        except psycopg.Error as exc:
            if _is_entry_pause(exc):
                raise _Refusal("paper_entry_paused") from exc
            raise
        return result, order_id, fill_id, episode_id, status

    async def _insert_futures_risk_evaluation(
        self,
        cur: Any,
        *,
        decision_id: UUID,
        agent_id: str,
        action: str,
        decision: dict[str, Any],
        risk: FuturesRiskDecision,
        request: FuturesOrderRequest,
    ) -> None:
        checks = dict(risk.checks or {})

        def money(key: str) -> Decimal:
            value = checks.get(key)
            return _dec(value) if value is not None else ZERO

        await cur.execute(
            """
            insert into public.risk_evaluations (
                decision_id, agent_id, symbol, requested_action,
                approved_action, approved, reason, confidence,
                drawdown_pct, requested_notional_usd,
                approved_notional_usd, stop_loss_price_usd,
                take_profit_price_usd, snapshot
            )
            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, null, null, %s)
            """,
            (
                decision_id,
                agent_id,
                request.symbol,
                action,
                action if risk.approved else None,
                risk.approved,
                risk.reason or ("approved" if risk.approved else "refused"),
                _dec(decision.get("confidence") or ZERO),
                money("drawdown_pct"),
                _q8(money("requested_notional_usd")),
                _q8(money("approved_notional_usd")),
                _jsonb({
                    "market_type": "FUTURES",
                    "guard": "futures_risk",
                    "position_side": request.side.value,
                    "position_effect": request.effect.value,
                    "requested_contracts": request.contracts,
                    "approved_contracts": risk.approved_contracts,
                    "leverage": request.leverage,
                    "engine_version": ENGINE_VERSION,
                    "checks": checks,
                }),
            ),
        )

    # Funding --------------------------------------------------------------

    async def apply_futures_funding(
        self,
        *,
        agent_id: UUID | str,
        symbol: str,
        funding_time: datetime,
        compute: Callable[
            [FuturesPositionState, FuturesAccountState], FundingPayment
        ],
        venue: str,
        instrument_id: str,
        now: datetime,
        mark_observed_at: datetime | None = None,
    ) -> str:
        """Book one funding period. Returns ``applied``, ``duplicate``,
        ``no_position`` or ``not_due`` (funding time not after the position's
        open time / funding watermark, or in the future).

        ``mark_observed_at`` is when the mark used for the period was
        observed; it defaults to ``funding_time``.
        """

        agent = str(agent_id)
        try:
            async with self._connection() as conn:  # type: ignore[attr-defined]
                async with conn.cursor() as cur:
                    account_row = await _lock_account(cur, agent)
                    row = await _lock_position(cur, agent, symbol)
                    if row is None:
                        return "no_position"
                    if (
                        row["venue"] != venue
                        or row["instrument_id"] != instrument_id
                    ):
                        raise ColonyRepositoryError(
                            "funding instrument does not match the position"
                        )
                    episode_id = row["position_episode_id"]
                    await cur.execute(
                        """
                        select 1
                          from public.futures_funding_events
                         where position_episode_id = %s
                           and funding_time = %s
                        """,
                        (episode_id, funding_time),
                    )
                    if await cur.fetchone() is not None:
                        return "duplicate"
                    watermark = row["last_funding_at"] or row["opened_at"]
                    if funding_time <= watermark or funding_time > now:
                        return "not_due"

                    position = position_state_from_row(row)
                    account = account_state_from_row(account_row)
                    payment = compute(position, account)
                    after = payment.position_after
                    if (
                        payment.funding_time != funding_time
                        or payment.contracts != position.contracts
                        or after.contracts != position.contracts
                        or payment.margin_before_usd != position.margin_usd
                        or not _close(after.margin_usd, payment.margin_after_usd)
                    ):
                        raise ColonyRepositoryError(
                            "stale_position_state: funding computed on "
                            "another position state"
                        )
                    account_after = payment.account_after
                    margin_after_db = _q8(payment.margin_after_usd)
                    margin_delta_db = margin_after_db - position.margin_usd
                    if not (
                        _close(
                            account_after.reserved_margin_usd
                            - account.reserved_margin_usd,
                            payment.margin_after_usd - position.margin_usd,
                        )
                        and _close(
                            account_after.cash_usd - account.cash_usd,
                            account_after.reserved_margin_usd
                            - account.reserved_margin_usd,
                        )
                        and _close(
                            account_after.deficit_usd - account.deficit_usd,
                            payment.deficit_delta_usd,
                        )
                        and payment.margin_after_usd >= ZERO
                        and payment.deficit_delta_usd >= ZERO
                    ):
                        raise ColonyRepositoryError(
                            "inconsistent funding result"
                        )
                    await cur.execute(
                        """
                        insert into public.futures_funding_events (
                            agent_id, position_episode_id, symbol, venue,
                            instrument_id, position_side, funding_time,
                            funding_rate, contracts, mark_price,
                            mark_observed_at, settle_currency,
                            notional_settle, amount_settle, fx_rate_to_usd,
                            fx_side, fx_observed_at, fx_source, amount_usd,
                            margin_before_usd, margin_after_usd, deficit_usd,
                            model_version
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        on conflict (position_episode_id, funding_time)
                        do nothing
                        returning id
                        """,
                        (
                            agent,
                            episode_id,
                            symbol,
                            venue,
                            instrument_id,
                            row["position_side"],
                            funding_time,
                            payment.funding_rate,
                            payment.contracts,
                            payment.mark_price,
                            mark_observed_at or funding_time,
                            row["settle_currency"],
                            payment.notional_settle,
                            payment.amount_settle,
                            payment.fx.rate,
                            payment.fx.side,
                            payment.fx.observed_at,
                            payment.fx.source,
                            _q8(payment.amount_usd),
                            position.margin_usd,
                            margin_after_db,
                            _q8(payment.deficit_delta_usd),
                            FUNDING_MODEL_VERSION,
                        ),
                    )
                    if await cur.fetchone() is None:
                        return "duplicate"
                    await cur.execute(
                        """
                        update public.paper_positions
                           set initial_margin_usd = %s,
                               funding_net_usd = funding_net_usd + %s,
                               last_funding_at = %s,
                               futures_version = futures_version + 1,
                               updated_at = %s
                         where agent_id = %s and symbol = %s
                        """,
                        (
                            margin_after_db,
                            _q8(payment.amount_usd),
                            funding_time,
                            now,
                            agent,
                            symbol,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.paper_accounts
                           set cash_balance_usd = cash_balance_usd + %s,
                               reserved_margin_usd = reserved_margin_usd + %s,
                               futures_deficit_usd = futures_deficit_usd + %s,
                               updated_at = %s
                         where agent_id = %s
                        """,
                        (
                            margin_delta_db,
                            margin_delta_db,
                            _q8(payment.deficit_delta_usd),
                            now,
                            agent,
                        ),
                    )
                    if _q8(payment.amount_usd) != ZERO:
                        await cur.execute(
                            """
                            insert into public.agent_ledger (
                                agent_id, category, amount_usd,
                                reference_id, metadata
                            )
                            values (%s, 'funding_fee', %s, %s, %s)
                            """,
                            (
                                agent,
                                _q8(payment.amount_usd),
                                f"futures-funding:{episode_id}:"
                                f"{funding_time.isoformat()}",
                                _jsonb({
                                    "market_type": "FUTURES",
                                    "symbol": symbol,
                                    "funding_rate": payment.funding_rate,
                                    "deficit_usd": payment.deficit_delta_usd,
                                }),
                            ),
                        )
                    return "applied"
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres futures funding transaction failed: {exc}"
            ) from exc

    # Liquidation ----------------------------------------------------------

    async def apply_futures_liquidation(
        self,
        *,
        agent: dict[str, Any],
        symbol: str,
        decision_id: UUID,
        decision: dict[str, Any],
        simulate: Callable[..., FuturesFillResult | None],
        trigger: dict[str, Any],
        terms: FuturesContractTerms,
        venue: str,
        instrument_id: str,
        now: datetime,
    ) -> str:
        """One liquidation step. Returns ``filled``, ``partially_filled``,
        ``deferred`` (no liquidity; ``deferred_no_liquidity`` event, no
        order), ``duplicate``, ``no_position`` or ``refused`` (engine
        refusal or stale state; only the decision row stays).

        ``simulate(position_state, account_state)`` returns the liquidation
        fill (a reduce-only CLOSE/REDUCE of the locked state) or ``None`` when
        the book cannot absorb anything.
        """

        agent_id = str(agent["id"])
        try:
            async with self._connection() as conn:  # type: ignore[attr-defined]
                async with conn.cursor() as cur:
                    await _insert_decision(
                        cur,
                        decision_id=decision_id,
                        agent_id=agent_id,
                        symbol=symbol,
                        action="close",
                        decision=decision,
                    )
                    account_row = await _lock_account(cur, agent_id)
                    await cur.execute(
                        """
                        select 1
                          from public.futures_liquidation_events
                         where decision_id = %s
                        """,
                        (decision_id,),
                    )
                    if await cur.fetchone() is not None:
                        return "duplicate"
                    if await _existing_order(cur, decision_id) is not None:
                        return "duplicate"
                    row = await _lock_position(cur, agent_id, symbol)
                    if row is None:
                        return "no_position"
                    if (
                        row["venue"] != venue
                        or row["instrument_id"] != instrument_id
                    ):
                        raise ColonyRepositoryError(
                            "liquidation instrument does not match the position"
                        )
                    episode_id = row["position_episode_id"]
                    await cur.execute(
                        """
                        select coalesce(max(sequence), 0) + 1 as next_sequence
                          from public.futures_liquidation_events
                         where position_episode_id = %s
                        """,
                        (episode_id,),
                    )
                    sequence = int((await cur.fetchone())["next_sequence"])
                    contracts_before = _dec(row["contract_quantity"])

                    async def liquidation_event(
                        *,
                        status: str,
                        order_id: UUID | None,
                        contracts: Decimal,
                        realized: Decimal,
                        fee: Decimal,
                        deficit: Decimal,
                        details: dict[str, Any],
                    ) -> None:
                        await cur.execute(
                            """
                            insert into public.futures_liquidation_events (
                                agent_id, position_episode_id, sequence,
                                decision_id, order_id, symbol, instrument_id,
                                position_side, trigger_mark_price,
                                trigger_mark_observed_at, margin_balance_usd,
                                unrealized_pnl_usd, maintenance_margin_usd,
                                estimated_liquidation_price, contracts_before,
                                contracts_liquidated, realized_pnl_usd,
                                fee_usd, deficit_usd, status, model_version,
                                details
                            )
                            values (
                                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                            )
                            """,
                            (
                                agent_id,
                                episode_id,
                                sequence,
                                decision_id,
                                order_id,
                                symbol,
                                instrument_id,
                                row["position_side"],
                                trigger["mark"],
                                trigger["mark_observed_at"],
                                _q8(_dec(trigger["margin_balance_usd"])),
                                _q8(_dec(trigger["unrealized_pnl_usd"])),
                                _q8(_dec(trigger["maintenance_margin_usd"])),
                                trigger.get("estimated_liquidation_price"),
                                contracts_before,
                                contracts,
                                _q8(realized),
                                _q8(fee),
                                _q8(deficit),
                                status,
                                LIQUIDATION_MODEL_VERSION,
                                _jsonb(details),
                            ),
                        )

                    position_state = position_state_from_row(row)
                    account_state = account_state_from_row(account_row)
                    try:
                        async with conn.transaction():
                            try:
                                preview = simulate(
                                    position_state, account_state
                                )
                            except FuturesExecutionError as exc:
                                raise _Refusal(exc.code) from exc
                            if preview is None:
                                await liquidation_event(
                                    status="deferred_no_liquidity",
                                    order_id=None,
                                    contracts=ZERO,
                                    realized=ZERO,
                                    fee=ZERO,
                                    deficit=ZERO,
                                    details={"reason": "no_liquidity"},
                                )
                                await cur.execute(
                                    """
                                    update public.paper_positions
                                       set liquidation_pending = true,
                                           updated_at = %s
                                     where agent_id = %s and symbol = %s
                                    """,
                                    (now, agent_id, symbol),
                                )
                                return "deferred"
                            booked = await self._simulate_and_book(
                                cur,
                                agent_id=agent_id,
                                decision_id=decision_id,
                                request=None,
                                simulate=lambda *_: preview,
                                locked_row=row,
                                account_row=account_row,
                                terms=terms,
                                venue=venue,
                                instrument_id=instrument_id,
                                now=now,
                                liquidation=True,
                            )
                            result, order_id, _fill, _episode, status = booked
                            await liquidation_event(
                                status=status,
                                order_id=order_id,
                                contracts=result.filled_contracts,
                                realized=result.realized_pnl_usd,
                                fee=result.fee_usd,
                                deficit=result.deficit_delta_usd,
                                details={
                                    "avg_fill_price": result.avg_fill_price,
                                    "contracts_after": (
                                        contracts_before
                                        - result.filled_contracts
                                    ),
                                    "audit": result.audit,
                                },
                            )
                            return status
                    except _Refusal as refusal:
                        logger.warning(
                            "Futures liquidation refused for agent %s %s: %s",
                            agent_id,
                            symbol,
                            refusal.code,
                        )
                        return "refused"
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres futures liquidation transaction failed: {exc}"
            ) from exc

    # Mark-to-market cache ---------------------------------------------------

    async def update_futures_mark(
        self,
        *,
        agent_id: UUID | str,
        symbol: str,
        mark_price: Decimal,
        marked_at: datetime,
        unrealized_pnl_usd: Decimal,
        liquidation_pending: bool | None = None,
        maintenance_margin_usd: Decimal | None = None,
        liquidation_price_usd: Decimal | None = None,
    ) -> bool:
        """Cache the latest mark on the position. Never changes economics
        (no margin, cash, quantity or version change) and never moves the
        mark back in time. Returns whether a row was updated."""

        if mark_price <= ZERO:
            raise ColonyRepositoryError("mark price must be positive")
        try:
            async with self._connection() as conn:  # type: ignore[attr-defined]
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.paper_positions
                           set last_mark_price = %s,
                               last_marked_at = %s,
                               unrealized_pnl_usd = %s,
                               liquidation_pending =
                                   coalesce(%s, liquidation_pending),
                               maintenance_margin_usd =
                                   coalesce(%s, maintenance_margin_usd),
                               liquidation_price_usd =
                                   coalesce(%s, liquidation_price_usd)
                         where agent_id = %s and symbol = %s
                           and market_type = 'FUTURES'
                           and (last_marked_at is null or last_marked_at <= %s)
                        """,
                        (
                            mark_price,
                            marked_at,
                            _q8(unrealized_pnl_usd),
                            liquidation_pending,
                            (
                                _q8(maintenance_margin_usd)
                                if maintenance_margin_usd is not None
                                else None
                            ),
                            liquidation_price_usd,
                            str(agent_id),
                            symbol,
                            marked_at,
                        ),
                    )
                    return cur.rowcount > 0
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres futures mark update failed: {exc}"
            ) from exc

    # Reconciliation ---------------------------------------------------------

    async def reconcile_futures_paper_state(
        self, agent_id: UUID | str
    ) -> dict[str, Any]:
        async with self._connection() as conn:  # type: ignore[attr-defined]
            async with conn.cursor() as cur:
                # One snapshot for the account, positions and fills.
                await cur.execute(
                    "set transaction isolation level repeatable read"
                )
                return await reconcile_futures_paper_state_on(cur, agent_id)


__all__ = [
    "CLIENT_ORDER_PREFIX",
    "FUTURES_NO_TIME_EXIT_AT",
    "FuturesExecutionRecord",
    "PostgresFuturesPaperMixin",
    "account_state_from_row",
    "client_order_id_for",
    "decision_action_for",
    "position_state_from_row",
    "reconcile_futures_paper_state_on",
]
