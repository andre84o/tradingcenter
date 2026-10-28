from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, AsyncIterator
from uuid import UUID, uuid4

from psycopg import AsyncConnection, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.ai.providers import ProviderResult
from app.domain.models import PaperFill, TradeAction
from app.services.paper_research_exits import (
    RESEARCH_PARTIAL_EXIT,
    partial_exit_trigger_price,
    research_trail_active,
)
from app.services.backtest_repository import BacktestRepositoryError
from app.services.colony_repository import ColonyRepositoryError
from app.services.dashboard_repository import DashboardRepositoryError
from app.services.execution_context import (
    decision_venue_columns,
    spot_symbol_venue_compatible,
)
from app.services.historical_data import HistoricalDataRepositoryError, _utc
from app.services.paper_capital import underlying_asset
from app.services.intelligence_repository import IntelligenceRepositoryError
from app.services.execution_order_state import (
    validate_execution_order_status_transition,
)
from app.services.market_data.repository import MarketDataRepositoryError
from app.services.quant_repository import QuantRepositoryError
from app.services.risk import RiskApproval
from app.services.futures_paper_types import SpotExposure
from app.services.futures_risk_guard import (
    FuturesAgentFacts,
    FuturesPositionValuation,
    fetch_futures_agent_facts,
    value_futures_position,
)
from app.services.trading_permissions import (
    AgentTradingPermissions,
    permissions_from_row,
)
from app.services.lifecycle_v2 import LifecycleEvaluation
from app.services.knowledge_bank import canonical_fingerprint
from app.services.agent_names import (
    FIRST_NAME_REUSE_GAP,
    choose_first_name,
    choose_last_name,
)


logger = logging.getLogger(__name__)


def _json(value: Any) -> Jsonb:
    return Jsonb(value)


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {
            key: _json_safe(item)
            for key, item in value.items()
        }
    return value


def _rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


AGENT_NAME_LOCK_KEY = "tradingcenter:agent_human_names"


async def _assign_agent_human_name(cur: Any, agent_id: UUID | str) -> None:
    """Name a just-born agent inside the caller's transaction.

    Presentation metadata only: the last name is inherited from the parent
    (a seed starts a new family) and the first name avoids the names of the
    ``FIRST_NAME_REUSE_GAP`` agents on either side in ``agent_number``
    order. An unnamed parent (before the backfill ran) leaves the child
    unnamed for ``backfill_agent_names.py`` instead of starting a family.
    """

    await cur.execute(
        "select pg_advisory_xact_lock(hashtext(%s))",
        (AGENT_NAME_LOCK_KEY,),
    )
    await cur.execute(
        """
        select a.id, a.agent_number, a.parent_id, a.first_name,
               a.last_name, p.last_name as parent_last_name
          from public.agents a
          left join public.agents p on p.id = a.parent_id
         where a.id = %s
        """,
        (agent_id,),
    )
    agent = await cur.fetchone()
    if agent is None or agent.get("first_name"):
        return

    if agent.get("parent_id") is not None:
        last_name = agent.get("parent_last_name")
        if not last_name:
            return
    else:
        await cur.execute(
            """
            select distinct last_name
              from public.agents
             where last_name is not null
            """
        )
        last_name = choose_last_name(
            used=[row["last_name"] for row in await cur.fetchall()],
            seed=str(agent["id"]),
        )

    await cur.execute(
        """
        (
          select first_name
            from public.agents
           where agent_number < %(number)s
           order by agent_number desc
           limit %(gap)s
        )
        union all
        (
          select first_name
            from public.agents
           where agent_number > %(number)s
           order by agent_number asc
           limit %(gap)s
        )
        """,
        {"number": agent["agent_number"], "gap": FIRST_NAME_REUSE_GAP},
    )
    first_name = choose_first_name(
        blocked=[row["first_name"] for row in await cur.fetchall()],
        seed=str(agent["id"]),
    )
    await cur.execute(
        """
        update public.agents
           set first_name = %s,
               last_name = %s
         where id = %s
        """,
        (first_name, last_name, agent["id"]),
    )


async def _name_agent_best_effort(conn: Any, agent_id: UUID | str) -> None:
    # A naming failure must never block a birth: it runs in a savepoint and
    # leaves the agent unnamed (the backfill script can name it later).
    try:
        async with conn.transaction():
            async with conn.cursor() as cur:
                await _assign_agent_human_name(cur, agent_id)
    except Exception:
        logger.warning(
            "Agent naming skipped for %s", agent_id, exc_info=True
        )


class _PostgresBase:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for postgres backend")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url,
            row_factory=dict_row,
        )
        try:
            yield conn
            await conn.commit()
        except BaseException:
            # asyncio.CancelledError is a BaseException: roll back before
            # propagating cancellation, just as for ordinary failures.
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def _fetchall(
        self,
        query: str,
        params: tuple[Any, ...] = (),
    ) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, params)
                return _rows(await cur.fetchall())

    async def _fetchone(
        self,
        query: str,
        params: tuple[Any, ...] = (),
    ) -> dict[str, Any] | None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, params)
                row = await cur.fetchone()
                return dict(row) if row is not None else None

    async def _execute(
        self,
        query: str,
        params: tuple[Any, ...] = (),
    ) -> None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(query, params)


class PostgresMarketDataRepository(_PostgresBase):
    async def upsert_realtime_price(
        self,
        price: dict[str, Any],
    ) -> int:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    values = (
                        price["exchange"],
                        price["symbol"],
                        price["observed_at"],
                        price["last_price"],
                        price["bid_price"],
                        price["ask_price"],
                        price.get("source", "kraken_ws_v2"),
                    )
                    await cur.execute(
                        """
                        insert into public.realtime_market_observations (
                            exchange, symbol, observed_at, last_price,
                            bid_price, ask_price, source, received_at
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s,
                            coalesce(%s, now())
                        )
                        on conflict (exchange, symbol, observed_at)
                        do nothing
                        returning id
                        """,
                        (*values, price.get("received_at")),
                    )
                    observation = await cur.fetchone()
                    if observation is None:
                        await cur.execute(
                            """
                            select id
                              from public.realtime_market_observations
                             where exchange = %s
                               and symbol = %s
                               and observed_at = %s
                             limit 1
                            """,
                            (
                                price["exchange"],
                                price["symbol"],
                                price["observed_at"],
                            ),
                        )
                        observation = await cur.fetchone()
                    if observation is None:
                        raise MarketDataRepositoryError(
                            "Realtime observation id was not persisted"
                        )

                    await cur.execute(
                        """
                        insert into public.realtime_market_prices (
                            exchange, symbol, observed_at, last_price,
                            bid_price, ask_price, source
                        )
                        values (%s, %s, %s, %s, %s, %s, %s)
                        on conflict (exchange, symbol)
                        do update set
                            observed_at = excluded.observed_at,
                            last_price = excluded.last_price,
                            bid_price = excluded.bid_price,
                            ask_price = excluded.ask_price,
                            source = excluded.source
                        where excluded.observed_at >=
                              public.realtime_market_prices.observed_at
                        """,
                        values,
                    )
                    return int(observation["id"])
        except MarketDataRepositoryError:
            raise
        except Exception as exc:
            raise MarketDataRepositoryError(
                f"Postgres realtime-price persistence failed: {exc}"
            ) from exc

    async def upsert_candles(
        self,
        candles: list[dict[str, Any]],
    ) -> None:
        if not candles:
            return
        query = """
            insert into public.market_candles (
                exchange, symbol, interval_minutes, open_time,
                open, high, low, close, vwap, volume_base,
                trade_count, updated_at
            )
            values (
                %(exchange)s, %(symbol)s, %(interval_minutes)s,
                %(open_time)s, %(open)s, %(high)s, %(low)s,
                %(close)s, %(vwap)s, %(volume_base)s,
                %(trade_count)s, coalesce(%(updated_at)s, now())
            )
            on conflict (
                exchange, symbol, interval_minutes, open_time
            ) do update set
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                vwap = excluded.vwap,
                volume_base = excluded.volume_base,
                trade_count = excluded.trade_count,
                updated_at = excluded.updated_at
        """
        prepared = [
            {**row, "updated_at": row.get("updated_at")}
            for row in candles
        ]
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.executemany(query, prepared)
        except Exception as exc:
            raise MarketDataRepositoryError(
                f"Postgres candle upsert failed: {exc}"
            ) from exc

    async def save_market_data(
        self,
        *,
        ticker: dict[str, Any],
        candles: list[dict[str, Any]],
        order_book: dict[str, Any],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.market_snapshots (
                            exchange, symbol, observed_at, last_price,
                            bid_price, ask_price, volume_24h_base,
                            vwap_24h, low_24h, high_24h, open_24h,
                            source, received_at
                        )
                        values (
                            %(exchange)s, %(symbol)s,
                            coalesce(%(observed_at)s, now()),
                            %(last_price)s, %(bid_price)s, %(ask_price)s,
                            %(volume_24h_base)s, %(vwap_24h)s,
                            %(low_24h)s, %(high_24h)s, %(open_24h)s,
                            %(source)s, now()
                        )
                        """,
                        {
                            **ticker,
                            "observed_at": ticker.get("observed_at"),
                            # REST snapshots are identified by their venue
                            # (the P1 price-source table: ``kraken``, ``okx``).
                            "source": ticker.get("source") or ticker["exchange"],
                        },
                    )
                    if candles:
                        candle_query = """
                            insert into public.market_candles (
                                exchange, symbol, interval_minutes,
                                open_time, open, high, low, close, vwap,
                                volume_base, trade_count, updated_at
                            )
                            values (
                                %(exchange)s, %(symbol)s,
                                %(interval_minutes)s, %(open_time)s,
                                %(open)s, %(high)s, %(low)s, %(close)s,
                                %(vwap)s, %(volume_base)s, %(trade_count)s,
                                coalesce(%(updated_at)s, now())
                            )
                            on conflict (
                                exchange, symbol, interval_minutes, open_time
                            ) do update set
                                open = excluded.open,
                                high = excluded.high,
                                low = excluded.low,
                                close = excluded.close,
                                vwap = excluded.vwap,
                                volume_base = excluded.volume_base,
                                trade_count = excluded.trade_count,
                                updated_at = excluded.updated_at
                        """
                        await cur.executemany(
                            candle_query,
                            [
                                {
                                    **row,
                                    "updated_at": row.get("updated_at"),
                                }
                                for row in candles
                            ],
                        )
                    await cur.execute(
                        """
                        insert into public.market_order_book_snapshots (
                            exchange, symbol, observed_at, best_bid,
                            best_ask, spread_usd, bid_depth_usd,
                            ask_depth_usd, imbalance, levels, bids, asks
                        )
                        values (
                            %(exchange)s, %(symbol)s,
                            coalesce(%(observed_at)s, now()),
                            %(best_bid)s, %(best_ask)s, %(spread_usd)s,
                            %(bid_depth_usd)s, %(ask_depth_usd)s,
                            %(imbalance)s, %(levels)s, %(bids)s, %(asks)s
                        )
                        """,
                        {
                            **order_book,
                            "observed_at": order_book.get("observed_at"),
                            "bids": _json(order_book.get("bids") or []),
                            "asks": _json(order_book.get("asks") or []),
                        },
                    )
        except Exception as exc:
            raise MarketDataRepositoryError(
                f"Postgres market-data write failed: {exc}"
            ) from exc


class PostgresFuturesMarketRepository(_PostgresBase):
    """OKX futures metadata and mark/index/funding observations (107)."""

    async def save_futures_instrument_snapshot(
        self,
        row: dict[str, Any],
    ) -> int:
        """Idempotent per (venue, instrument, metadata fingerprint)."""
        columns = (
            "venue", "internal_symbol", "instrument_id",
            "instrument_family", "rule_type", "state", "contract_type",
            "contract_value", "contract_value_currency",
            "contract_multiplier", "settle_currency", "tick_size",
            "lot_size", "min_size", "max_leverage", "listed_at",
            "expires_at", "metadata_fingerprint", "raw", "observed_at",
        )
        values = tuple(
            _json(row[name]) if name == "raw" else row[name]
            for name in columns
        )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        f"""
                        insert into public.futures_instrument_snapshots (
                            {", ".join(columns)}
                        )
                        values ({", ".join(["%s"] * len(columns))})
                        on conflict (venue, instrument_id, metadata_fingerprint)
                        do nothing
                        returning id
                        """,
                        values,
                    )
                    inserted = await cur.fetchone()
                    if inserted is not None:
                        return int(inserted["id"])
                    await cur.execute(
                        """
                        select id
                          from public.futures_instrument_snapshots
                         where venue = %s
                           and instrument_id = %s
                           and metadata_fingerprint = %s
                        """,
                        (
                            row["venue"],
                            row["instrument_id"],
                            row["metadata_fingerprint"],
                        ),
                    )
                    existing = await cur.fetchone()
                    return int(existing["id"])
        except Exception as exc:
            raise RuntimeError(
                f"Postgres futures instrument snapshot failed: {exc}"
            ) from exc

    async def save_futures_market_snapshot(
        self,
        row: dict[str, Any],
    ) -> int:
        columns = (
            "venue", "internal_symbol", "instrument_id", "price_currency",
            "mark_price", "mark_observed_at", "index_price",
            "index_observed_at", "last_price", "bid_price", "ask_price",
            "quote_observed_at", "funding_status", "funding_rate",
            "next_funding_at", "source", "quality", "observed_at",
        )
        values = tuple(
            _json(row[name]) if name == "quality" else row[name]
            for name in columns
        )
        try:
            row_id = await self._fetchone(
                f"""
                insert into public.futures_market_snapshots (
                    {", ".join(columns)}
                )
                values ({", ".join(["%s"] * len(columns))})
                returning id
                """,
                values,
            )
        except Exception as exc:
            raise RuntimeError(
                f"Postgres futures market snapshot failed: {exc}"
            ) from exc
        assert row_id is not None
        return int(row_id["id"])


class PostgresFuturesResearchRepository(_PostgresBase):
    """Futures research validations (migration 113): one row per stored
    ``validate_futures_candidate.py`` result.

    Kept apart from ``research_experiments`` so no Kraken SPOT reader
    (Challenger gate, calibration, learning, Knowledge Bank, discovery) ever
    sees a futures result. Written only by the validation script, read only
    by Strategy Lab (``tests/test_futures_research_records.py``).
    """

    async def record_validation(self, row: dict[str, Any]) -> dict[str, Any]:
        """Store one result; the same candidate, fingerprint and version is
        one row, so a re-run returns the stored row (``created`` false)."""
        columns = tuple(row)
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        f"insert into public.futures_research_validations "
                        f"({', '.join(columns)}) "
                        f"values ({', '.join(['%s'] * len(columns))}) "
                        "on conflict (candidate_id, checkpoint_fingerprint, "
                        "validation_version) do nothing returning id",
                        tuple(
                            Jsonb(_json_safe(row[name])) if name == "result" else row[name]
                            for name in columns
                        ),
                    )
                    inserted = await cur.fetchone()
                    if inserted is not None:
                        return {"id": str(inserted["id"]), "created": True}
                    await cur.execute(
                        "select id from public.futures_research_validations "
                        "where candidate_id = %s and checkpoint_fingerprint = %s "
                        "and validation_version = %s",
                        (row["candidate_id"], row["checkpoint_fingerprint"],
                         row["validation_version"]),
                    )
                    existing = await cur.fetchone()
        except Exception as exc:
            raise RuntimeError(
                f"Postgres futures research validation insert failed: {exc}"
            ) from exc
        return {"id": str(existing["id"]), "created": False}

    async def list_for_candidates(
        self, candidate_ids: list[str], *, limit_per_candidate: int = 10
    ) -> dict[str, list[dict[str, Any]]]:
        """Newest validations per candidate, without the full result."""
        if not candidate_ids:
            return {}
        rows = await self._fetchall(
            """
            select * from (
              select id, candidate_id, venue, market_type, symbol, direction,
                     leverage, initial_capital, accounting_currency,
                     period_start, period_end, test_days, walk_forward_anchor,
                     window_count, trade_count, mean_return_pct, profit_factor,
                     gate_eligible, validation_version, engine_version, source,
                     recorded_at,
                     result #> '{walk_forward,buy_and_hold,mean_return_pct}'
                       as buy_and_hold_mean_return_pct,
                     result #> '{walk_forward,sma_trend,mean_return_pct}'
                       as sma_trend_mean_return_pct,
                     result #> '{walk_forward,strategy,total_execution_cost_usd}'
                       as total_execution_cost,
                     row_number() over (
                       partition by candidate_id order by recorded_at desc, id
                     ) as position
              from public.futures_research_validations
              where candidate_id = any(%s::uuid[])
            ) ranked
            where position <= %s
            order by candidate_id, recorded_at desc, id
            """,
            (list(candidate_ids), limit_per_candidate),
        )
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            row.pop("position", None)
            grouped.setdefault(str(row["candidate_id"]), []).append(row)
        return grouped


class PostgresVenueHistoryRepository(_PostgresBase):
    """OKX research history (P7, migration 111): candles and funding.

    Insert-only and idempotent: a closed candle or a published funding rate
    that is already stored is never overwritten (``on conflict do
    nothing``), so a re-run or an overlapping import changes nothing.
    ``historical_candles`` (Kraken) is never touched.
    """

    _CANDLE_COLUMNS = (
        "venue", "market_type", "instrument_id", "internal_symbol",
        "price_kind", "price_currency", "interval_minutes", "open_time",
        "open", "high", "low", "close", "volume_base", "volume_quote",
        "volume_contracts", "source",
    )
    _FUNDING_COLUMNS = (
        "venue", "instrument_id", "internal_symbol", "funding_time",
        "funding_rate", "realized_rate", "method", "source",
    )

    async def _insert(
        self, table: str, columns: tuple[str, ...], rows: list[dict[str, Any]]
    ) -> int:
        if not rows:
            return 0
        query = (
            f"insert into public.{table} ({', '.join(columns)}) "
            f"values ({', '.join(['%s'] * len(columns))}) "
            "on conflict do nothing"
        )
        inserted = 0
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    for row in rows:
                        await cur.execute(
                            query, tuple(row[name] for name in columns)
                        )
                        inserted += max(cur.rowcount, 0)
        except Exception as exc:
            raise RuntimeError(f"Postgres {table} insert failed: {exc}") from exc
        return inserted

    async def save_candles(self, rows: list[dict[str, Any]]) -> int:
        """Store closed candles; returns how many were new."""
        return await self._insert(
            "venue_historical_candles", self._CANDLE_COLUMNS, rows
        )

    async def save_funding(self, rows: list[dict[str, Any]]) -> int:
        """Store published funding rates; returns how many were new."""
        return await self._insert(
            "venue_funding_history", self._FUNDING_COLUMNS, rows
        )

    async def candle_coverage(
        self,
        *,
        internal_symbol: str,
        price_kind: str,
        interval_minutes: int,
    ) -> dict[str, Any]:
        row = await self._fetchone(
            """
            select count(*)::bigint as candles,
                   min(open_time) as first_open_time,
                   max(open_time) as last_open_time
              from public.venue_historical_candles
             where venue = 'okx'
               and internal_symbol = %s
               and price_kind = %s
               and interval_minutes = %s
            """,
            (internal_symbol, price_kind, interval_minutes),
        )
        return dict(row or {})

    async def funding_coverage(self, *, internal_symbol: str) -> dict[str, Any]:
        """Stored funding rates of one contract (the archive resumes after
        ``last_funding_time``, docs/self-improving-system-plan.md, S0b)."""
        row = await self._fetchone(
            """
            select count(*)::bigint as rates,
                   min(funding_time) as first_funding_time,
                   max(funding_time) as last_funding_time
              from public.venue_funding_history
             where venue = 'okx'
               and internal_symbol = %s
            """,
            (internal_symbol,),
        )
        return dict(row or {})

    async def get_candles_between(
        self,
        *,
        internal_symbol: str,
        price_kind: str,
        interval_minutes: int,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        """Stored closed candles with ``start <= open_time < end``, ascending
        (P8c2). Gaps stay gaps; nothing is filled."""
        rows = await self._fetchall(
            """
            select open_time, open, high, low, close, volume_base,
                   price_currency, instrument_id, source
              from public.venue_historical_candles
             where venue = 'okx'
               and internal_symbol = %s
               and price_kind = %s
               and interval_minutes = %s
               and open_time >= %s
               and open_time < %s
             order by open_time
            """,
            (internal_symbol, price_kind, interval_minutes, start, end),
        )
        return [{**row, "open_time": _venue_utc(row["open_time"])} for row in rows]

    async def get_funding_between(
        self,
        *,
        internal_symbol: str,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        """Published funding rates with ``start <= funding_time <= end``."""
        rows = await self._fetchall(
            """
            select funding_time, funding_rate, instrument_id, source
              from public.venue_funding_history
             where venue = 'okx'
               and internal_symbol = %s
               and funding_time >= %s
               and funding_time <= %s
             order by funding_time
            """,
            (internal_symbol, start, end),
        )
        return [{**row, "funding_time": _venue_utc(row["funding_time"])} for row in rows]


def _venue_utc(value: datetime) -> datetime:
    """A stored time in UTC. The session's time zone may be local: aware
    times sharing one zone subtract and step by wall clock, so a funding
    spacing across a DST change read 7 or 9 hours (2026-10-25)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class PostgresEquitySnapshotRepository(_PostgresBase):
    """Append-only equity snapshots (S1-lite, migration 116).

    Reads every agent with its PAPER account as the system stored it and
    inserts one row per subject and ``captured_at``; the database computes
    the hash chain and refuses UPDATE, DELETE and TRUNCATE. A subject that
    already has a row at or after ``captured_at`` is skipped, so a rerun in
    the same hour writes nothing.
    """

    _COLUMNS = (
        "snapshot_run_id", "snapshot_version", "captured_at", "subject_kind",
        "subject_key", "agent_id", "agent_number", "lineage", "agent_status",
        "execution_role", "strategy_version_id", "strategy_type",
        "genome_fingerprint", "birth_capital_usd", "gross_equity_usd",
        "net_equity_usd", "peak_net_equity_usd", "cash_balance_usd",
        "reserved_margin_usd", "insolvency_deficit_usd", "realized_pnl_usd",
        "cumulative_exchange_fee_usd", "cumulative_slippage_cost_usd",
        "cumulative_funding_fee_usd", "cumulative_ai_cost_usd",
        "open_positions", "equity_source_updated_at", "venue", "symbol",
        "price_bid", "price_ask", "price_last", "price_observed_at",
        "price_source", "currency",
    )

    async def snapshot_agents(self) -> list[dict[str, Any]]:
        """Every agent, every status (no survivorship), with its account."""
        rows = await self._fetchall(
            """
            select a.id, a.agent_number, a.lineage, a.status::text as status,
                   a.execution_role, a.strategy_version_id, a.genome,
                   a.birth_capital_usd, a.gross_equity_usd, a.net_equity_usd,
                   a.peak_net_equity_usd, a.updated_at,
                   p.cash_balance_usd, p.reserved_margin_usd,
                   p.insolvency_deficit_usd, p.realized_pnl_usd,
                   p.cumulative_exchange_fee_usd,
                   p.cumulative_slippage_cost_usd,
                   p.cumulative_funding_fee_usd, p.cumulative_ai_cost_usd,
                   (select count(*)
                      from public.paper_positions pp
                     where pp.agent_id = a.id and pp.quantity > 0
                   )::integer as open_positions
              from public.agents a
              left join public.paper_accounts p on p.agent_id = a.id
             order by a.agent_number nulls last, a.id
            """
        )
        return [dict(row) for row in rows]

    async def insert_snapshots(self, rows: list[dict[str, Any]]) -> int:
        """Insert rows whose subject has nothing at or after captured_at."""
        if not rows:
            return 0
        columns = ", ".join(self._COLUMNS)
        placeholders = ", ".join(["%s"] * len(self._COLUMNS))
        insert = (
            f"insert into public.equity_snapshots ({columns}) "
            f"values ({placeholders})"
        )
        exists = (
            "select 1 from public.equity_snapshots "
            "where subject_kind = %s and subject_key = %s and captured_at >= %s "
            "limit 1"
        )
        inserted = 0
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    for row in rows:
                        await cur.execute(
                            exists,
                            (row["subject_kind"], row["subject_key"], row["captured_at"]),
                        )
                        if await cur.fetchone() is not None:
                            continue
                        await cur.execute(
                            insert, tuple(row.get(name) for name in self._COLUMNS),
                        )
                        inserted += max(cur.rowcount, 0)
        except Exception as exc:
            raise RuntimeError(f"Postgres equity_snapshots insert failed: {exc}") from exc
        return inserted

    async def chain_status(self) -> list[dict[str, Any]]:
        """Per subject: rows, newest capture and hash, and broken links
        (a stored hash or prev_hash that the canonical recomputation does
        not reproduce)."""
        rows = await self._fetchall(
            """
            with c as (
              select e.subject_kind, e.subject_key, e.id, e.captured_at,
                     e.row_hash, e.prev_hash,
                     lag(e.row_hash) over w as expected_prev,
                     encode(sha256(convert_to(
                       coalesce(e.prev_hash, '') || '|'
                       || public.equity_snapshot_canonical(e), 'UTF8')), 'hex')
                       as expected_hash
                from public.equity_snapshots e
              window w as (partition by e.subject_kind, e.subject_key order by e.id)
            )
            select subject_kind, subject_key, count(*)::bigint as rows,
                   max(captured_at) as last_captured_at,
                   (array_agg(row_hash order by id desc))[1] as last_hash,
                   count(*) filter (
                     where row_hash <> expected_hash
                        or prev_hash is distinct from expected_prev
                   )::bigint as broken
              from c
             group by subject_kind, subject_key
             order by subject_kind, subject_key
            """
        )
        return [dict(row) for row in rows]


class PostgresQuantRepository(_PostgresBase):
    async def get_candles(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        try:
            rows = await self._fetchall(
                """
                select open_time, open, high, low, close, vwap,
                       volume_base, trade_count
                  from public.market_candles
                 where exchange = %s
                   and symbol = %s
                   and interval_minutes = %s
                 order by open_time desc
                 limit %s
                """,
                (exchange, symbol, interval_minutes, limit),
            )
            return list(reversed(rows))
        except Exception as exc:
            raise QuantRepositoryError(
                f"Postgres candle read failed: {exc}"
            ) from exc

    async def get_latest_order_book(
        self,
        *,
        exchange: str,
        symbol: str,
    ) -> dict[str, Any] | None:
        try:
            return await self._fetchone(
                """
                select observed_at, imbalance, best_bid, best_ask
                  from public.market_order_book_snapshots
                 where exchange = %s and symbol = %s
                 order by observed_at desc
                 limit 1
                """,
                (exchange, symbol),
            )
        except Exception as exc:
            raise QuantRepositoryError(
                f"Postgres order-book read failed: {exc}"
            ) from exc

    async def save_snapshot(self, snapshot: dict[str, Any]) -> None:
        columns = [
            "exchange", "symbol", "interval_minutes", "calculated_at",
            "source_candle_open_time", "input_candle_count", "close_price",
            "rsi_14", "ema_200", "ema_200_distance_pct",
            "ema_200_warmup_complete",
            "bollinger_middle_20", "bollinger_upper_20",
            "bollinger_lower_20", "bollinger_bandwidth_pct",
            "bollinger_breakout_up", "bollinger_breakout_down",
            "volume_ratio_20",
            "macd", "macd_signal", "macd_histogram", "atr_14",
            "vwap_20", "momentum_10_pct", "volatility_20_pct",
            "support_20", "resistance_20", "order_book_imbalance",
            "score", "bias", "market_structure_version", "support_levels",
            "resistance_levels", "nearest_support",
            "nearest_support_strength", "nearest_support_distance_pct",
            "nearest_resistance", "nearest_resistance_strength",
            "nearest_resistance_distance_pct",
        ]
        values = dict(snapshot)
        for optional_research_field in (
            "ema_200",
            "ema_200_distance_pct",
            "ema_200_warmup_complete",
            "bollinger_middle_20",
            "bollinger_upper_20",
            "bollinger_lower_20",
            "bollinger_bandwidth_pct",
            "bollinger_breakout_up",
            "bollinger_breakout_down",
            "volume_ratio_20",
        ):
            values.setdefault(optional_research_field, None)
        values.setdefault("calculated_at", datetime.now(timezone.utc))
        values.setdefault("market_structure_version", "pivot-cluster-v1")
        values.setdefault("support_levels", [])
        values.setdefault("resistance_levels", [])
        values["support_levels"] = _json(values["support_levels"])
        values["resistance_levels"] = _json(values["resistance_levels"])
        placeholders = ", ".join(f"%({name})s" for name in columns)
        updates = ", ".join(
            f"{name}=excluded.{name}"
            for name in columns
            if name not in {
                "exchange",
                "symbol",
                "interval_minutes",
                "source_candle_open_time",
            }
        )
        query = f"""
            insert into public.quant_snapshots ({", ".join(columns)})
            values ({placeholders})
            on conflict (
                exchange, symbol, interval_minutes, source_candle_open_time
            ) do update set {updates}
        """
        try:
            await self._execute(query, values)
        except Exception as exc:
            raise QuantRepositoryError(
                f"Postgres quant snapshot upsert failed: {exc}"
            ) from exc

    async def get_latest_snapshot(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
    ) -> dict[str, Any] | None:
        try:
            return await self._fetchone(
                """
                select *
                  from public.quant_snapshots
                 where exchange = %s
                   and symbol = %s
                   and interval_minutes = %s
                 order by calculated_at desc
                 limit 1
                """,
                (exchange, symbol, interval_minutes),
            )
        except Exception as exc:
            raise QuantRepositoryError(
                f"Postgres quant snapshot read failed: {exc}"
            ) from exc




class PostgresBacktestRepository(_PostgresBase):
    async def audit_historical_1m_5m_integrity(
        self,
        *,
        exchange: str,
        symbol: str,
        start: datetime,
        end: datetime,
    ) -> dict[str, Any]:
        """Read-only candle conservation audit; missing no-trade minutes are OK.

        Every 5m candle must equal the sum of the existing 1m trades and
        volume in that bucket. There is no expectation of five 1m rows when
        Kraken reports no executions in some of those minutes.
        """
        if end <= start:
            raise ValueError("Historical audit end must follow start")
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                # Fail closed if the audit cannot finish in a bounded time.
                await cur.execute("SET LOCAL statement_timeout = '120s'")
                await cur.execute(
                    """
                    with one_minute as (
                      select
                        date_bin(
                          '5 minutes', open_time,
                          '2000-01-01 00:00+00'::timestamptz
                        ) as bucket,
                        sum(trade_count) as trades,
                        sum(volume_base) as volume,
                        count(*) as source_rows
                      from public.historical_candles
                      where exchange = %s and symbol = %s
                        and interval_minutes = 1
                        and open_time >= %s and open_time < %s
                      group by 1
                    ), five_minute as (
                      select open_time as bucket, trade_count as trades,
                             volume_base as volume
                      from public.historical_candles
                      where exchange = %s and symbol = %s
                        and interval_minutes = 5
                        and open_time >= %s and open_time < %s
                    )
                    select
                      count(f.bucket)::bigint as five_minute_candles,
                      count(m.bucket)::bigint as one_minute_buckets,
                      count(*) filter (
                        where f.bucket is not null and m.bucket is null
                      )::bigint as missing_one_minute_buckets,
                      count(*) filter (
                        where m.bucket is not null and f.bucket is null
                      )::bigint as missing_five_minute_buckets,
                      count(*) filter (
                        where m.bucket is not null and f.bucket is not null
                          and m.trades is distinct from f.trades
                      )::bigint as trade_count_mismatches,
                      count(*) filter (
                        where m.bucket is not null and f.bucket is not null
                          and abs(m.volume - f.volume) > 0.00000001
                      )::bigint as volume_mismatches,
                      coalesce(sum(
                        case when f.bucket is not null and m.bucket is not null
                             then 5 - m.source_rows
                             else 0 end
                      ), 0)::bigint as absent_but_reconciled_minutes
                    from five_minute f
                    full outer join one_minute m using (bucket)
                    """,
                    (exchange, symbol, start, end,
                     exchange, symbol, start, end),
                )
                row = await cur.fetchone()
                return dict(row) if row is not None else {}

    @staticmethod
    def _add_estimated_vwap(
        rows: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        for row in rows:
            high = Decimal(str(row["high"]))
            low = Decimal(str(row["low"]))
            close = Decimal(str(row["close"]))
            row["vwap"] = str(
                (high + low + close) / Decimal("3")
            )
            row["_vwap_estimated"] = True
        return rows

    async def get_candles(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        try:
            rows = await self._fetchall(
                """
                select open_time, open, high, low, close, vwap,
                       volume_base, trade_count
                  from public.market_candles
                 where exchange = %s
                   and symbol = %s
                   and interval_minutes = %s
                 order by open_time desc
                 limit %s
                """,
                (exchange, symbol, interval_minutes, limit),
            )
            return list(reversed(rows))
        except Exception as exc:
            raise BacktestRepositoryError(
                f"Postgres candle read failed: {exc}"
            ) from exc

    async def get_historical_candles(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        limit: int,
    ) -> list[dict[str, Any]]:
        try:
            rows = await self._fetchall(
                """
                select open_time, open, high, low, close,
                       volume_base, trade_count, source
                  from public.historical_candles
                 where exchange = %s
                   and symbol = %s
                   and interval_minutes = %s
                 order by open_time desc
                 limit %s
                """,
                (exchange, symbol, interval_minutes, limit),
            )
            return self._add_estimated_vwap(list(reversed(rows)))
        except Exception as exc:
            raise BacktestRepositoryError(
                f"Postgres historical candle read failed: {exc}"
            ) from exc

    async def get_historical_candles_between(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        if end <= start:
            raise ValueError("Historical range end must be after start")
        try:
            rows = await self._fetchall(
                """
                select open_time, open, high, low, close,
                       volume_base, trade_count, source
                  from public.historical_candles
                 where exchange = %s
                   and symbol = %s
                   and interval_minutes = %s
                   and open_time >= %s
                   and open_time < %s
                 order by open_time asc
                """,
                (exchange, symbol, interval_minutes, start, end),
            )
            return self._add_estimated_vwap(rows)
        except Exception as exc:
            raise BacktestRepositoryError(
                f"Postgres historical range read failed: {exc}"
            ) from exc

    async def get_historical_candle_bounds(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
    ) -> dict[str, Any] | None:
        try:
            row = await self._fetchone(
                """
                select min(open_time) as first_open_time,
                       max(open_time) as last_open_time,
                       count(*) as candle_count
                  from public.historical_candles
                 where exchange = %s
                   and symbol = %s
                   and interval_minutes = %s
                """,
                (exchange, symbol, interval_minutes),
            )
            if (
                row is None
                or row.get("first_open_time") is None
                or row.get("last_open_time") is None
            ):
                return None
            return row
        except Exception as exc:
            raise BacktestRepositoryError(
                f"Postgres historical bounds read failed: {exc}"
            ) from exc

    async def save_run(
        self,
        *,
        agent_id: UUID | None,
        lineage: str,
        result: dict[str, Any],
    ) -> UUID:
        try:
            row = await self._fetchone(
                """
                insert into public.backtest_runs (
                    agent_id, lineage, symbol, interval_minutes,
                    signal_source, candle_count, initial_capital_usd,
                    ending_net_equity_usd, return_pct, max_drawdown_pct,
                    trade_count, wins, losses, exchange_fee_usd,
                    slippage_cost_usd, ai_cost_usd, result
                )
                values (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, %s, %s
                )
                returning id
                """,
                (
                    agent_id,
                    lineage,
                    result["symbol"],
                    result["interval_minutes"],
                    result["signal_source"],
                    result["candle_count"],
                    result["initial_capital_usd"],
                    result["ending_net_equity_usd"],
                    result["return_pct"],
                    result["max_drawdown_pct"],
                    result["trade_count"],
                    result["wins"],
                    result["losses"],
                    result["exchange_fee_usd"],
                    result["slippage_cost_usd"],
                    result["ai_cost_usd"],
                    _json(_json_safe(result)),
                ),
            )
            if row is None:
                raise BacktestRepositoryError(
                    "Postgres did not return backtest id"
                )
            return UUID(str(row["id"]))
        except BacktestRepositoryError:
            raise
        except Exception as exc:
            raise BacktestRepositoryError(
                f"Postgres backtest insert failed: {exc}"
            ) from exc


class PostgresHistoricalDataRepository(_PostgresBase):
    async def upsert_candles(
        self,
        rows: list[dict[str, Any]],
    ) -> None:
        if not rows:
            return
        query = """
            insert into public.historical_candles (
                exchange, symbol, interval_minutes, open_time,
                open, high, low, close, volume_base, trade_count,
                source, imported_at
            )
            values (
                %(exchange)s, %(symbol)s, %(interval_minutes)s,
                %(open_time)s, %(open)s, %(high)s, %(low)s,
                %(close)s, %(volume_base)s, %(trade_count)s,
                %(source)s, coalesce(%(imported_at)s, now())
            )
            on conflict (
                exchange, symbol, interval_minutes, open_time
            ) do update set
                open = excluded.open,
                high = excluded.high,
                low = excluded.low,
                close = excluded.close,
                volume_base = excluded.volume_base,
                trade_count = excluded.trade_count,
                source = excluded.source,
                imported_at = excluded.imported_at
        """
        prepared = [
            {**row, "imported_at": row.get("imported_at")}
            for row in rows
        ]
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.executemany(query, prepared)
        except Exception as exc:
            raise HistoricalDataRepositoryError(
                f"Postgres historical candle upsert failed: {exc}"
            ) from exc

    async def upsert_market_structure(
        self,
        rows: list[dict[str, Any]],
    ) -> None:
        if not rows:
            return
        query = """
            insert into public.historical_market_structure (
                exchange, symbol, interval_minutes,
                source_candle_open_time, reference_close_price,
                atr_14, market_structure_version, history_candles,
                input_candle_count, levels, level_count, source,
                generated_at
            )
            values (
                %(exchange)s, %(symbol)s, %(interval_minutes)s,
                %(source_candle_open_time)s, %(reference_close_price)s,
                %(atr_14)s, %(market_structure_version)s,
                %(history_candles)s, %(input_candle_count)s,
                %(levels)s, %(level_count)s, %(source)s,
                coalesce(%(generated_at)s, now())
            )
            on conflict (
                exchange, symbol, interval_minutes,
                source_candle_open_time, market_structure_version,
                history_candles
            ) do update set
                reference_close_price = excluded.reference_close_price,
                atr_14 = excluded.atr_14,
                input_candle_count = excluded.input_candle_count,
                levels = excluded.levels,
                level_count = excluded.level_count,
                source = excluded.source,
                generated_at = excluded.generated_at
        """
        prepared = []
        for row in rows:
            item = dict(row)
            item["levels"] = _json(item.get("levels") or [])
            item["generated_at"] = item.get("generated_at")
            prepared.append(item)
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.executemany(query, prepared)
        except Exception as exc:
            raise HistoricalDataRepositoryError(
                f"Postgres historical structure upsert failed: {exc}"
            ) from exc

    async def get_market_structure_between(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        start: datetime,
        end: datetime,
        market_structure_version: str,
        history_candles: int,
    ) -> list[dict[str, Any]]:
        start_utc = _utc(start)
        end_utc = _utc(end)
        if (
            start_utc is None
            or end_utc is None
            or end_utc <= start_utc
        ):
            raise ValueError(
                "Historical structure range end must be after start"
            )
        try:
            return await self._fetchall(
                """
                select exchange, symbol, interval_minutes,
                       source_candle_open_time, reference_close_price,
                       atr_14, market_structure_version, history_candles,
                       input_candle_count, levels, level_count, source
                  from public.historical_market_structure
                 where exchange = %s
                   and symbol = %s
                   and interval_minutes = %s
                   and market_structure_version = %s
                   and history_candles = %s
                   and source_candle_open_time >= %s
                   and source_candle_open_time < %s
                 order by source_candle_open_time asc
                """,
                (
                    exchange.lower(),
                    symbol.upper(),
                    interval_minutes,
                    market_structure_version,
                    history_candles,
                    start_utc,
                    end_utc,
                ),
            )
        except Exception as exc:
            raise HistoricalDataRepositoryError(
                f"Postgres historical structure read failed: {exc}"
            ) from exc

    async def get_latest_market_structure_time(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        market_structure_version: str,
        history_candles: int,
    ) -> datetime | None:
        try:
            row = await self._fetchone(
                """
                select source_candle_open_time
                  from public.historical_market_structure
                 where exchange = %s
                   and symbol = %s
                   and interval_minutes = %s
                   and market_structure_version = %s
                   and history_candles = %s
                 order by source_candle_open_time desc
                 limit 1
                """,
                (
                    exchange.lower(),
                    symbol.upper(),
                    interval_minutes,
                    market_structure_version,
                    history_candles,
                ),
            )
            if row is None:
                return None
            value = row["source_candle_open_time"]
            if value.tzinfo is None:
                return value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc)
        except Exception as exc:
            raise HistoricalDataRepositoryError(
                f"Postgres historical structure resume read failed: {exc}"
            ) from exc


class PostgresIntelligenceRepository(_PostgresBase):
    async def get_fresh_news_cache(self) -> dict[str, Any] | None:
        try:
            return await self._fetchone(
                """
                select *
                  from public.news_intelligence_cache
                 where expires_at > now()
                 order by created_at desc
                 limit 1
                """
            )
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres news cache read failed: {exc}"
            ) from exc

    async def save_news_cache(
        self,
        *,
        result: ProviderResult,
        parsed_output: dict[str, Any],
        ttl_seconds: int,
    ) -> UUID:
        expires_at = (
            datetime.now(timezone.utc)
            + timedelta(seconds=ttl_seconds)
        )
        try:
            row = await self._fetchone(
                """
                insert into public.news_intelligence_cache (
                    provider, model, output, raw_text, source_urls,
                    input_tokens, output_tokens, cached_tokens,
                    search_queries, estimated_cost_usd, expires_at
                )
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                returning id
                """,
                (
                    result.provider,
                    result.model,
                    _json(parsed_output),
                    result.text,
                    _json(result.source_urls),
                    result.input_tokens,
                    result.output_tokens,
                    result.cached_tokens,
                    result.search_queries,
                    result.estimated_cost_usd,
                    expires_at,
                ),
            )
            if row is None:
                raise IntelligenceRepositoryError(
                    "Postgres did not return news cache id"
                )
            return UUID(str(row["id"]))
        except IntelligenceRepositoryError:
            raise
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres news cache insert failed: {exc}"
            ) from exc

    async def save_cached_news_output(
        self,
        *,
        run_id: UUID,
        cache: dict[str, Any],
    ) -> None:
        try:
            await self._execute(
                """
                insert into public.intelligence_outputs (
                    run_id, role, provider, model, output, raw_text,
                    source_urls, input_tokens, output_tokens,
                    cached_tokens, search_queries, estimated_cost_usd,
                    reused_cache, news_cache_id
                )
                values (
                    %s, 'news', %s, %s, %s, %s, %s,
                    0, 0, 0, 0, 0, true, %s
                )
                """,
                (
                    run_id,
                    str(cache["provider"]),
                    str(cache["model"]),
                    _json(cache["output"]),
                    str(cache["raw_text"]),
                    _json(cache.get("source_urls") or []),
                    cache["id"],
                ),
            )
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres cached news output insert failed: {exc}"
            ) from exc

    async def get_fresh_role_output(
        self,
        *,
        role: str,
        ttl_seconds: int,
    ) -> dict[str, Any] | None:
        try:
            return await self._fetchone(
                """
                select role, provider, model, output, raw_text,
                       source_urls, created_at
                  from public.intelligence_outputs
                 where role = %s
                   and reused_cache = false
                   and created_at >= now() - (%s * interval '1 second')
                 order by created_at desc
                 limit 1
                """,
                (role, ttl_seconds),
            )
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres role cache read failed: {exc}"
            ) from exc

    async def save_cached_role_output(
        self,
        *,
        run_id: UUID,
        role: str,
        cache: dict[str, Any],
    ) -> None:
        try:
            await self._execute(
                """
                insert into public.intelligence_outputs (
                    run_id, role, provider, model, output, raw_text,
                    source_urls, input_tokens, output_tokens,
                    cached_tokens, search_queries, estimated_cost_usd,
                    reused_cache
                )
                values (
                    %s, %s, %s, %s, %s, %s, %s,
                    0, 0, 0, 0, 0, true
                )
                """,
                (
                    run_id,
                    role,
                    str(cache["provider"]),
                    str(cache["model"]),
                    _json(cache["output"]),
                    str(cache.get("raw_text") or ""),
                    _json(cache.get("source_urls") or []),
                ),
            )
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres cached role output insert failed: {exc}"
            ) from exc

    async def get_latest_quant_snapshots(
        self,
        *,
        exchange: str,
        symbols: list[str],
        interval_minutes: list[int],
    ) -> dict[str, dict[str, dict[str, Any]]]:
        snapshots: dict[str, dict[str, dict[str, Any]]] = {}
        try:
            for symbol in symbols:
                symbol_snapshots: dict[str, dict[str, Any]] = {}
                for interval in interval_minutes:
                    row = await self._fetchone(
                        """
                        select *
                          from public.quant_snapshots
                         where exchange = %s
                           and symbol = %s
                           and interval_minutes = %s
                         order by calculated_at desc
                         limit 1
                        """,
                        (exchange, symbol, interval),
                    )
                    if row is not None:
                        symbol_snapshots[str(interval)] = _json_safe(row)
                if symbol_snapshots:
                    snapshots[symbol] = symbol_snapshots
            return snapshots
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres quant context read failed: {exc}"
            ) from exc

    async def create_run(
        self,
        *,
        exchange: str,
        symbols: list[str],
        quant_snapshot_ids: list[int],
        quant_context: dict[str, Any],
    ) -> UUID:
        try:
            row = await self._fetchone(
                """
                insert into public.intelligence_runs (
                    exchange, symbols, quant_snapshot_ids,
                    quant_context, status
                )
                values (%s, %s, %s, %s, 'running')
                returning id
                """,
                (
                    exchange,
                    symbols,
                    quant_snapshot_ids,
                    _json(quant_context),
                ),
            )
            if row is None:
                raise IntelligenceRepositoryError(
                    "Postgres did not return intelligence run id"
                )
            return UUID(str(row["id"]))
        except IntelligenceRepositoryError:
            raise
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres intelligence run insert failed: {exc}"
            ) from exc

    async def record_usage(
        self,
        *,
        run_id: UUID,
        result: ProviderResult,
        purpose: str,
    ) -> None:
        try:
            await self._execute(
                """
                insert into public.ai_usage (
                    intelligence_run_id, provider, model,
                    input_tokens, output_tokens, cached_tokens,
                    cost_usd, purpose
                )
                values (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    run_id,
                    result.provider,
                    result.model,
                    result.input_tokens,
                    result.output_tokens,
                    result.cached_tokens,
                    result.estimated_cost_usd,
                    purpose,
                ),
            )
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres AI usage insert failed: {exc}"
            ) from exc

    async def save_output(
        self,
        *,
        run_id: UUID,
        result: ProviderResult,
        parsed_output: dict[str, Any],
    ) -> None:
        try:
            await self._execute(
                """
                insert into public.intelligence_outputs (
                    run_id, role, provider, model, output, raw_text,
                    source_urls, input_tokens, output_tokens,
                    cached_tokens, search_queries, estimated_cost_usd
                )
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    run_id,
                    result.role,
                    result.provider,
                    result.model,
                    _json(parsed_output),
                    result.text,
                    _json(result.source_urls),
                    result.input_tokens,
                    result.output_tokens,
                    result.cached_tokens,
                    result.search_queries,
                    result.estimated_cost_usd,
                ),
            )
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres intelligence output insert failed: {exc}"
            ) from exc

    async def get_run_cost(self, *, run_id: UUID) -> Decimal:
        try:
            row = await self._fetchone(
                """
                select coalesce(sum(cost_usd), 0) as total
                  from public.ai_usage
                 where intelligence_run_id = %s
                """,
                (run_id,),
            )
            return Decimal(str(row["total"] if row else 0)).quantize(
                Decimal("0.00000001")
            )
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres run cost read failed: {exc}"
            ) from exc

    async def complete_run(
        self,
        *,
        run_id: UUID,
        final_decisions: dict[str, Any],
    ) -> Decimal:
        total_cost = await self.get_run_cost(run_id=run_id)
        try:
            await self._execute(
                """
                update public.intelligence_runs
                   set status = 'completed',
                       final_decisions = %s,
                       total_ai_cost_usd = %s,
                       completed_at = now(),
                       error = null
                 where id = %s
                """,
                (_json(final_decisions), total_cost, run_id),
            )
            return total_cost
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres intelligence run completion failed: {exc}"
            ) from exc

    async def fail_run(self, *, run_id: UUID, error: str) -> None:
        total_cost = await self.get_run_cost(run_id=run_id)
        try:
            await self._execute(
                """
                update public.intelligence_runs
                   set status = 'failed',
                       error = %s,
                       total_ai_cost_usd = %s,
                       completed_at = now()
                 where id = %s
                """,
                (error[:2000], total_cost, run_id),
            )
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres intelligence run failure update failed: {exc}"
            ) from exc

    async def get_latest_completed_run(self) -> dict[str, Any] | None:
        try:
            run = await self._fetchone(
                """
                select *
                  from public.intelligence_runs
                 where status = 'completed'
                 order by completed_at desc
                 limit 1
                """
            )
            if run is None:
                return None
            outputs = await self._fetchall(
                """
                select role, provider, model, output, source_urls,
                       input_tokens, output_tokens, cached_tokens,
                       search_queries, estimated_cost_usd, reused_cache,
                       news_cache_id, created_at
                  from public.intelligence_outputs
                 where run_id = %s
                 order by created_at asc
                """,
                (run["id"],),
            )
            return {**run, "outputs": outputs}
        except Exception as exc:
            raise IntelligenceRepositoryError(
                f"Postgres latest intelligence read failed: {exc}"
            ) from exc


def _normalize_baseline_rows(rows: Any) -> list[dict[str, Any]]:
    """Coerce ``colony_daily_risk`` rows to date + Decimal."""

    baselines: list[dict[str, Any]] = []
    for row in rows or []:
        risk_date = row.get("risk_date")
        if isinstance(risk_date, datetime):
            risk_date = risk_date.date()
        elif not isinstance(risk_date, date):
            try:
                risk_date = date.fromisoformat(str(risk_date))
            except ValueError:
                continue
        baselines.append(
            {
                "risk_date": risk_date,
                "starting_net_equity_usd": Decimal(
                    str(row["starting_net_equity_usd"])
                ),
                "created_at": row.get("created_at"),
            }
        )
    return baselines


class PostgresColonyRepository(_PostgresBase):
    def __init__(
        self, *, database_url: str, paper_fx_converter: Any | None = None,
    ) -> None:
        super().__init__(database_url=database_url)
        self.paper_fx_converter = paper_fx_converter
        # Optional async (base, quote) -> FxQuote | None for valuing futures
        # positions whose price/settle currency is not USD. Without it only
        # USD-priced, USD-settled futures can be valued; others fail closed.
        self.futures_fx_resolver: Any | None = None

    async def normalize_paper_market_reference(
        self, *, exchange: str, symbol: str, reference: dict[str, Any],
    ) -> dict[str, Any]:
        if exchange != "okx":
            return reference
        if self.paper_fx_converter is None:
            raise ColonyRepositoryError(
                "Unconverted OKX USDC price cannot enter USD PAPER accounting"
            )
        converted = await self.paper_fx_converter.normalize_market_reference(
            exchange=exchange, symbol=symbol, reference=reference
        )
        # The exact FX quote behind this USD reference is stored once and
        # referenced from the decision's execution context (migration 109).
        if converted.get("fx_usdcusd_bid") is not None:
            converted = {
                **converted,
                "fx_observation_id": await self.save_fx_observation(
                    base_currency="USDC",
                    quote_currency="USD",
                    bid=Decimal(str(converted["fx_usdcusd_bid"])),
                    ask=Decimal(str(converted["fx_usdcusd_ask"])),
                    observed_at=converted["fx_observed_at"],
                    source=str(converted["fx_source"]),
                    quality={
                        "conversion_version": converted.get(
                            "quote_conversion_version"
                        ),
                    },
                ),
            }
        return converted

    async def save_fx_observation(
        self,
        *,
        base_currency: str,
        quote_currency: str,
        bid: Decimal,
        ask: Decimal,
        observed_at: Any,
        source: str,
        quality: dict[str, Any] | None = None,
    ) -> int:
        """Store one FX quote (idempotent per source, pair and time)."""
        try:
            row = await self._fetchone(
                """
                with inserted as (
                    insert into public.fx_observations (
                        base_currency, quote_currency, bid, ask,
                        observed_at, received_at, source, quality
                    )
                    values (%s, %s, %s, %s, %s, now(), %s, %s)
                    on conflict (
                        source, base_currency, quote_currency, observed_at
                    ) do nothing
                    returning id
                )
                select id from inserted
                union all
                select id
                  from public.fx_observations
                 where source = %s
                   and base_currency = %s
                   and quote_currency = %s
                   and observed_at = %s
                limit 1
                """,
                (
                    base_currency,
                    quote_currency,
                    bid,
                    ask,
                    observed_at,
                    source,
                    _json(quality or {}),
                    source,
                    base_currency,
                    quote_currency,
                    observed_at,
                ),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres FX observation write failed: {exc}"
            ) from exc
        if row is None or row.get("id") is None:
            raise ColonyRepositoryError("Postgres FX observation write returned no id")
        return int(row["id"])

    async def assert_okx_paper_cutover_ready(self) -> None:
        """Block legacy/open non-USDC SPOT positions and unfinished SPOT orders.

        Only SPOT rows count: FUTURES positions and orders (phase C, own
        engine, own OKX futures prices) are not priced by the spot provider
        and must not block the spot cutover (docs/multi-venue-inventory.md).
        """
        if self.paper_fx_converter is None:
            raise ColonyRepositoryError("OKX PAPER conversion not configured")
        try:
            result = await self._fetchone(
                """
                select
                  (select count(*) from public.paper_positions
                   where quantity > 0
                     and market_type = 'SPOT'
                     and symbol not in ('BTC/USDC', 'ETH/USDC'))
                    as incompatible_positions,
                  (select count(*) from public.execution_orders
                   where execution_mode = 'paper'
                     and market_type = 'SPOT'
                     and status not in ('filled', 'cancelled',
                                        'canceled', 'rejected', 'expired'))
                    as unsettled_orders
                """
            )
            if result is None:
                raise ColonyRepositoryError("OKX cutover preflight unavailable")
            if int(result["incompatible_positions"]) > 0:
                raise ColonyRepositoryError(
                    "OKX PAPER cutover blocked: legacy or unknown "
                    "open positions must be reconciled first"
                )
            if int(result["unsettled_orders"]) > 0:
                raise ColonyRepositoryError(
                    "OKX PAPER cutover blocked: unsettled orders"
                )
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"OKX PAPER cutover preflight failed: {exc}"
            ) from exc

    async def assert_spot_positions_venue_compatible(
        self, *, venue: str,
    ) -> None:
        """Refuse a provider whose venue cannot price an open SPOT position.

        Two-way provider-switch preflight (P1): USDC symbols while Kraken is
        active, non-OKX symbols while OKX is active. FUTURES rows are
        ignored; they have their own engine and prices.
        """
        try:
            rows = await self._fetchall(
                """
                select symbol, count(*) as open_positions
                  from public.paper_positions
                 where quantity > 0
                   and market_type = 'SPOT'
                 group by symbol
                 order by symbol
                """
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"SPOT venue preflight failed: {exc}"
            ) from exc
        incompatible = [
            str(row["symbol"])
            for row in rows
            if not spot_symbol_venue_compatible(venue, row["symbol"])
        ]
        if incompatible:
            raise ColonyRepositoryError(
                f"SPOT PAPER venue preflight blocked for {venue}: open "
                "positions in symbols this venue cannot price: "
                + ",".join(incompatible)
                + "; drain them on their own venue first"
            )

    async def ensure_seed_agents(
        self,
        *,
        seed_genomes: list[dict[str, Any]],
        birth_capital_usd: Decimal,
        day_max_hold_minutes: int,
        swing_max_hold_minutes: int,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    for genome in seed_genomes:
                        lineage = str(genome["lineage"])
                        await cur.execute(
                            """
                            select
                                id,
                                genome,
                                birth_capital_usd,
                                execution_role,
                                strategy_version_id
                              from public.agents
                             where lineage = %s
                               and generation = 0
                               and status <> 'dead'
                             order by
                               (status = 'active') desc,
                               born_at desc
                             limit 1
                            """,
                            (lineage,),
                        )
                        existing = await cur.fetchone()
                        style = str(
                            genome.get("trading_style") or "day"
                        )
                        max_hold = (
                            swing_max_hold_minutes
                            if style == "swing"
                            else day_max_hold_minutes
                        )
                        if existing:
                            agent_id = existing["id"]
                            strategy_bound = (
                                existing.get("strategy_version_id")
                                is not None
                            )
                            champion_bound = (
                                str(
                                    existing.get("execution_role")
                                    or "evolution"
                                )
                                == "champion"
                            )
                            if not (strategy_bound or champion_bound):
                                existing_genome = (
                                    existing.get("genome") or {}
                                )
                                synced_genome = dict(genome)
                                if "entry_cash_pct" in existing_genome:
                                    synced_genome["entry_cash_pct"] = (
                                        existing_genome["entry_cash_pct"]
                                    )
                                else:
                                    synced_genome.pop(
                                        "entry_cash_pct",
                                        None,
                                    )
                                await cur.execute(
                                    """
                                    update public.agents
                                       set genome = %s,
                                           trading_style = %s,
                                           max_holding_minutes = %s,
                                           updated_at = now()
                                     where id = %s
                                    """,
                                    (
                                        _json(synced_genome),
                                        style,
                                        max_hold,
                                        agent_id,
                                    ),
                                )
                            await cur.execute(
                                """
                                insert into public.paper_accounts (
                                    agent_id, cash_balance_usd
                                )
                                values (%s, %s)
                                on conflict (agent_id) do nothing
                                """,
                                (agent_id, existing["birth_capital_usd"]),
                            )
                            continue

                        await cur.execute(
                            """
                            insert into public.agents (
                                lineage, model_provider, model_name,
                                birth_capital_usd, gross_equity_usd,
                                net_equity_usd, peak_net_equity_usd,
                                status, genome, execution_mode,
                                trading_style, max_holding_minutes
                            )
                            values (
                                %s, 'shared-ai', 'intelligence-v1',
                                %s, %s, %s, %s, 'active', %s,
                                'paper', %s, %s
                            )
                            returning id
                            """,
                            (
                                lineage,
                                birth_capital_usd,
                                birth_capital_usd,
                                birth_capital_usd,
                                birth_capital_usd,
                                _json(genome),
                                style,
                                max_hold,
                            ),
                        )
                        created = await cur.fetchone()
                        await cur.execute(
                            """
                            insert into public.paper_accounts (
                                agent_id, cash_balance_usd
                            )
                            values (%s, %s)
                            """,
                            (created["id"], birth_capital_usd),
                        )
                        await _name_agent_best_effort(conn, created["id"])
            return await self.get_active_agents()
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres seed-agent initialization failed: {exc}"
            ) from exc

    async def get_active_agents(self) -> list[dict[str, Any]]:
        try:
            return await self._fetchall(
                """
                select
                    a.*,
                    current_activation.activation_id
                      as paper_activation_id,
                    current_activation.execution_authority_status
                      as paper_activation_status,
                    current_activation.activation_reason
                      as paper_activation_reason,
                    current_activation.activation_evidence_fingerprint
                      as paper_activation_evidence_fingerprint,
                    current_activation.champion_history_id
                      as paper_activation_champion_history_id,
                    current_activation.strategy_version_id
                      as paper_activation_strategy_version_id,
                    latest_champion.id as current_champion_history_id,
                    (
                      current_activation.champion_history_id
                      = latest_champion.id
                    ) as paper_activation_is_current_champion,
                    sv.config_snapshot
                      as strategy_version_config_snapshot
                  from public.agents a
                  left join public.strategy_versions sv
                    on sv.id = a.strategy_version_id
                  left join lateral (
                    select current_activation.*
                    from public.paper_strategy_activation_agents aa
                    join public.current_paper_strategy_activations
                      current_activation
                      on current_activation.activation_id = aa.activation_id
                    where aa.agent_id = a.id
                    order by aa.created_at desc, aa.activation_id desc
                    limit 1
                  ) current_activation on true
                  left join lateral (
                    select ch.id
                    from public.champion_history ch
                    order by ch.created_at desc, ch.id desc
                    limit 1
                  ) latest_champion on true
                 where a.status = 'active'
                   and a.execution_mode = 'paper'
                 order by a.born_at asc
                """
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres active-agent read failed: {exc}"
            ) from exc

    async def get_colony_risk_net_equity(
        self,
        *,
        risk_date: date,
    ) -> Decimal:
        try:
            day_start = datetime.combine(
                risk_date,
                datetime.min.time(),
                tzinfo=timezone.utc,
            )
            row = await self._fetchone(
                """
                select coalesce(sum(net_equity_usd), 0) as total
                  from public.agents
                 where execution_mode = 'paper'
                   and (
                     (
                       coalesce(execution_role, 'evolution') = 'champion'
                       and status = 'active'
                     )
                     or (
                       coalesce(execution_role, 'evolution') <> 'champion'
                       and (
                         status <> 'dead'
                         or died_at >= %s
                       )
                     )
                   )
                """,
                (day_start,),
            )
            return Decimal(
                str(row["total"] if row else 0)
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres colony net-equity read failed: {exc}"
            ) from exc

    async def get_colony_total_exposure_usd(
        self,
        *,
        exchange: str,
    ) -> Decimal:
        try:
            rows = await self._fetchall(
                """
                select symbol, sum(quantity) as quantity
                  from public.paper_positions
                 where quantity > 0
                   and market_type = 'SPOT'
                 group by symbol
                """
            )
            exposure = Decimal("0")
            for row in rows:
                price = await self.get_latest_market_price(
                    exchange=exchange,
                    symbol=str(row["symbol"]),
                )
                exposure += (
                    Decimal(str(row["quantity"]))
                    * price
                )
            # One common capital base: open futures count with their
            # |notional| at mark; an unavailable or stale mark counts with
            # its conservative (never zero) notional.
            for valuation in await self.get_futures_position_valuations():
                exposure += valuation.conservative_notional_usd
            return exposure
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres colony exposure read failed: {exc}"
            ) from exc

    async def get_stale_spot_exposure_symbols(
        self,
        *,
        exchange: str,
        max_age_seconds: int,
    ) -> list[str]:
        """Open SPOT symbols whose latest price is too old to value exposure.

        P2 age gate (docs/multi-venue-inventory.md): the colony's total
        exposure must not be valued at a stale price. A symbol without any
        price counts as stale. Futures have their own conservative valuation.
        """
        try:
            rows = await self._fetchall(
                """
                select distinct symbol
                  from public.paper_positions
                 where quantity > 0
                   and market_type = 'SPOT'
                 order by symbol
                """
            )
            stale: list[str] = []
            now = datetime.now(timezone.utc)
            for row in rows:
                symbol = str(row["symbol"])
                try:
                    reference = await self.get_latest_market_reference(
                        exchange=exchange, symbol=symbol,
                    )
                except ColonyRepositoryError:
                    stale.append(symbol)
                    continue
                observed_at = reference.get("observed_at")
                if (
                    not isinstance(observed_at, datetime)
                    or (now - observed_at).total_seconds() > max_age_seconds
                ):
                    stale.append(symbol)
            return stale
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres exposure price-age read failed: {exc}"
            ) from exc

    async def get_colony_exposure_by_symbol_usd(
        self,
        *,
        exchange: str,
    ) -> dict[str, Decimal]:
        try:
            # SPOT only: the correlation context pairs these with SPOT
            # closes (observational, no Risk Guard effect).
            rows = await self._fetchall(
                """
                select symbol, sum(quantity) as quantity
                  from public.paper_positions
                 where quantity > 0
                   and market_type = 'SPOT'
                 group by symbol
                """
            )
            result: dict[str, Decimal] = {}
            for row in rows:
                symbol = str(row["symbol"])
                price = await self.get_latest_market_price(
                    exchange=exchange,
                    symbol=symbol,
                )
                result[symbol] = (
                    Decimal(str(row["quantity"])) * price
                )
            return result
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres symbol exposure read failed: {exc}"
            ) from exc

    async def get_recent_market_closes(
        self,
        *,
        exchange: str,
        symbols: list[str],
        interval_minutes: int = 60,
        limit_per_symbol: int = 72,
    ) -> dict[str, list[dict[str, Any]]]:
        unique_symbols = sorted({
            str(symbol).strip()
            for symbol in symbols
            if str(symbol).strip()
        })
        if not unique_symbols:
            return {}
        if interval_minutes < 1 or not 3 <= limit_per_symbol <= 500:
            raise ValueError("invalid correlation candle request")
        try:
            rows = await self._fetchall(
                """
                select symbol, open_time, close
                from (
                    select
                      symbol,
                      open_time,
                      close,
                      row_number() over (
                        partition by symbol
                        order by open_time desc
                      ) as row_number
                    from public.market_candles
                    where exchange = %s
                      and interval_minutes = %s
                      and symbol = any(%s::text[])
                ) ranked
                where row_number <= %s
                order by symbol asc, open_time asc
                """,
                (
                    exchange,
                    interval_minutes,
                    unique_symbols,
                    limit_per_symbol,
                ),
            )
            result = {symbol: [] for symbol in unique_symbols}
            for row in rows:
                result.setdefault(str(row["symbol"]), []).append(
                    dict(row)
                )
            return result
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres correlation candle read failed: {exc}"
            ) from exc

    async def get_or_create_colony_daily_baseline(
        self,
        *,
        risk_date: date,
        starting_net_equity_usd: Decimal,
    ) -> Decimal:
        try:
            starting = max(
                Decimal("0"),
                starting_net_equity_usd,
            )
            row = await self._fetchone(
                """
                insert into public.colony_daily_risk (
                    risk_date,
                    starting_net_equity_usd
                )
                values (%s, %s)
                on conflict (risk_date) do nothing
                returning starting_net_equity_usd
                """,
                (risk_date, starting),
            )
            if row is not None:
                return Decimal(
                    str(row["starting_net_equity_usd"])
                )

            row = await self._fetchone(
                """
                select starting_net_equity_usd
                  from public.colony_daily_risk
                 where risk_date = %s
                """,
                (risk_date,),
            )
            if row is None:
                raise ColonyRepositoryError(
                    "Colony daily risk baseline was not persisted"
                )
            return Decimal(
                str(row["starting_net_equity_usd"])
            )
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres colony daily baseline failed: {exc}"
            ) from exc

    async def list_colony_daily_baselines(
        self,
        *,
        start_date: date,
        end_date: date,
    ) -> list[dict[str, Any]]:
        """Persisted start-of-day colony equity rows, ascending by date.

        Read-only view over the same ``colony_daily_risk`` baselines the
        daily loss guard uses, for dashboard period P&L.
        """

        try:
            rows = await self._fetchall(
                """
                select risk_date, starting_net_equity_usd, created_at
                  from public.colony_daily_risk
                 where risk_date >= %s
                   and risk_date <= %s
                 order by risk_date asc
                 limit 400
                """,
                (start_date, end_date),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres colony daily baselines failed: {exc}"
            ) from exc
        return _normalize_baseline_rows(rows)

    async def list_paper_trades_until(
        self,
        *,
        end_at: datetime,
        limit: int = 50000,
    ) -> list[dict[str, Any]]:
        """PAPER fills from the ``trades`` ledger up to ``end_at``, oldest first.

        Every PAPER fill is written here (see ``apply_fill``), so replaying
        the rows reconstructs open quantity and entry cost at any time.
        """

        try:
            rows = await self._fetchall(
                """
                select agent_id, symbol, side, quantity, average_price,
                       gross_notional_usd, opened_at
                  from public.trades
                 where execution_mode = 'paper'
                   -- P6: replay assumes SPOT (a buy opens).
                   and market_type = 'SPOT'
                   and opened_at <= %s
                 order by opened_at asc, created_at asc
                 limit %s
                """,
                (end_at, limit),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres paper trades read failed: {exc}"
            ) from exc
        return [dict(row) for row in rows or []]

    async def get_ai_cost_usd_between(
        self,
        *,
        start_at: datetime,
        end_at: datetime,
    ) -> Decimal:
        """Sum of ``ai_usage.cost_usd`` with ``start_at <= created_at < end_at``."""

        try:
            row = await self._fetchone(
                """
                select coalesce(sum(cost_usd), 0) as total
                  from public.ai_usage
                 where created_at >= %s
                   and created_at < %s
                """,
                (start_at, end_at),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres AI cost read failed: {exc}"
            ) from exc
        return Decimal(str((row or {}).get("total") or 0))

    async def get_agent(self, agent_id: UUID | str) -> dict[str, Any]:
        try:
            row = await self._fetchone(
                "select * from public.agents where id = %s limit 1",
                (agent_id,),
            )
            if row is None:
                raise ColonyRepositoryError(
                    f"Agent not found: {agent_id}"
                )
            return row
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres agent read failed: {exc}"
            ) from exc

    async def mark_agent_dead(
        self,
        *,
        agent_id: UUID | str,
    ) -> None:
        try:
            await self._execute(
                """
                update public.agents
                   set status = 'dead',
                       died_at = now(),
                       updated_at = now()
                 where id = %s
                """,
                (agent_id,),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres agent death update failed: {exc}"
            ) from exc

    async def clone_agent(
        self,
        *,
        parent_id: UUID | str,
        child_genome: dict[str, Any],
    ) -> UUID | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select public.clone_paper_agent(%s, %s) as child_id
                        """,
                        (parent_id, _json(child_genome)),
                    )
                    row = await cur.fetchone()
                value = row["child_id"] if row else None
                if value is None:
                    return None
                await _name_agent_best_effort(conn, value)
                return UUID(str(value))
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres clone_paper_agent failed: {exc}"
            ) from exc

    async def get_account(self, agent_id: UUID | str) -> dict[str, Any]:
        try:
            row = await self._fetchone(
                """
                select *
                  from public.paper_accounts
                 where agent_id = %s
                 limit 1
                """,
                (agent_id,),
            )
            if row is None:
                raise ColonyRepositoryError(
                    f"Paper account missing for agent {agent_id}"
                )
            return row
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres paper account read failed: {exc}"
            ) from exc

    async def get_position(
        self,
        *,
        agent_id: UUID | str,
        symbol: str,
    ) -> dict[str, Any] | None:
        try:
            return await self._fetchone(
                """
                select *
                  from public.paper_positions
                 where agent_id = %s and symbol = %s
                   and market_type = 'SPOT'
                 limit 1
                """,
                (agent_id, symbol),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres position read failed: {exc}"
            ) from exc

    async def get_agent_trading_permissions(
        self,
        agent_id: UUID | str,
    ) -> AgentTradingPermissions:
        """Operator-owned permissions (migration 107); no row = SPOT/LONG."""
        try:
            row = await self._fetchone(
                """
                select *
                  from public.agent_trading_permissions
                 where agent_id = %s
                """,
                (agent_id,),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres trading permissions read failed: {exc}"
            ) from exc
        return permissions_from_row(agent_id, row)

    async def list_agent_trading_permissions(self) -> list[dict[str, Any]]:
        try:
            return await self._fetchall(
                """
                select p.*, a.agent_number, a.full_name, a.lineage
                  from public.agent_trading_permissions p
                  join public.agents a on a.id = p.agent_id
                 order by a.agent_number
                """
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres trading permissions list failed: {exc}"
            ) from exc

    async def set_agent_trading_permissions(
        self,
        *,
        permissions: AgentTradingPermissions,
        expected_version: int,
        actor: str,
        reason: str,
    ) -> dict[str, Any]:
        """Write one permissions version; the table trigger audits it.

        ``expected_version`` is the version the operator reviewed (0 for a
        new row); a concurrent change makes the write fail instead of
        overwriting it.
        """
        values = (
            permissions.futures_enabled,
            sorted(item.value for item in permissions.allowed_market_types),
            sorted(item.value for item in permissions.allowed_directions),
            sorted(permissions.allowed_futures_symbols),
            permissions.max_leverage,
            permissions.max_position_notional_usd,
            permissions.max_margin_utilization_pct,
            actor,
            reason,
        )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    if expected_version == 0:
                        await cur.execute(
                            """
                            insert into public.agent_trading_permissions (
                                futures_enabled, allowed_market_types,
                                allowed_directions, allowed_futures_symbols,
                                max_leverage, max_position_notional_usd,
                                max_margin_utilization_pct, updated_by,
                                reason, agent_id, version
                            )
                            values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1)
                            on conflict (agent_id) do nothing
                            returning *
                            """,
                            (*values, permissions.agent_id),
                        )
                    else:
                        await cur.execute(
                            """
                            update public.agent_trading_permissions
                               set futures_enabled = %s,
                                   allowed_market_types = %s,
                                   allowed_directions = %s,
                                   allowed_futures_symbols = %s,
                                   max_leverage = %s,
                                   max_position_notional_usd = %s,
                                   max_margin_utilization_pct = %s,
                                   updated_by = %s,
                                   reason = %s,
                                   version = version + 1
                             where agent_id = %s and version = %s
                            returning *
                            """,
                            (*values, permissions.agent_id, expected_version),
                        )
                    row = await cur.fetchone()
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres trading permissions write failed: {exc}"
            ) from exc
        if row is None:
            raise ColonyRepositoryError(
                "Trading permissions changed since they were reviewed "
                f"(expected version {expected_version})"
            )
        return dict(row)

    async def get_open_positions(
        self,
        agent_id: UUID | str,
    ) -> list[dict[str, Any]]:
        try:
            return await self._fetchall(
                """
                select *
                  from public.paper_positions
                 where agent_id = %s and quantity > 0
                   and market_type = 'SPOT'
                """,
                (agent_id,),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres open-position read failed: {exc}"
            ) from exc

    async def get_open_futures_positions(
        self,
        agent_id: UUID | str | None = None,
    ) -> list[dict[str, Any]]:
        """Open FUTURES rows (phase C); SPOT readers never see these."""
        try:
            if agent_id is None:
                return await self._fetchall(
                    """
                    select *
                      from public.paper_positions
                     where quantity > 0
                       and market_type = 'FUTURES'
                     order by agent_id, symbol
                    """
                )
            return await self._fetchall(
                """
                select *
                  from public.paper_positions
                 where agent_id = %s and quantity > 0
                   and market_type = 'FUTURES'
                 order by symbol
                """,
                (agent_id,),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres open futures-position read failed: {exc}"
            ) from exc

    async def get_futures_position_valuations(
        self,
        agent_id: UUID | str | None = None,
        *,
        now: datetime | None = None,
        max_age_seconds: Decimal | None = None,
    ) -> list[FuturesPositionValuation]:
        """Open futures positions valued at the latest OKX mark in USD.

        docs/okx-futures-long-short.md, "Futures in equity and exposure".
        A mark (or FX) older than PAPER_FUTURES_REDUCE_FALLBACK_MAX_AGE_SECONDS
        leaves ``unrealized_pnl_usd``/``notional_usd`` None; nothing is
        valued at its entry price to hide a loss.
        """
        rows = await self.get_open_futures_positions(agent_id)
        if not rows:
            return []
        current = now or datetime.now(timezone.utc)
        from app.config import get_settings

        max_age = (
            Decimal(str(max_age_seconds))
            if max_age_seconds is not None
            else Decimal(
                str(get_settings().paper_futures_reduce_fallback_max_age_seconds)
            )
        )
        symbols = sorted({str(row["symbol"]) for row in rows})
        try:
            marks = await self._fetchall(
                """
                select distinct on (internal_symbol, instrument_id)
                       internal_symbol, instrument_id, price_currency,
                       mark_price, mark_observed_at
                  from public.futures_market_snapshots
                 where venue = 'okx'
                   and internal_symbol = any(%s::text[])
                 order by internal_symbol, instrument_id,
                          mark_observed_at desc
                """,
                (symbols,),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres futures mark read failed: {exc}"
            ) from exc
        # Keyed by instrument too: a re-pinned symbol never values an old
        # position with another contract's mark.
        mark_by_symbol = {
            (str(row["internal_symbol"]), str(row["instrument_id"])): row
            for row in marks
        }
        fx: dict[tuple[str, str], Any] = {}
        resolver = getattr(self, "futures_fx_resolver", None)
        if resolver is not None:
            pairs: set[tuple[str, str]] = set()
            for row in rows:
                price_ccy = str(row.get("price_currency") or "").upper()
                settle_ccy = str(row.get("settle_currency") or "").upper()
                if price_ccy and settle_ccy and price_ccy != settle_ccy:
                    pairs.add((price_ccy, settle_ccy))
                if settle_ccy and settle_ccy != "USD":
                    pairs.add((settle_ccy, "USD"))
            for base, quote in sorted(pairs):
                try:
                    quote_row = await resolver(base, quote)
                except Exception as exc:
                    logger.warning(
                        "futures FX %s/%s unavailable: %s", base, quote, exc
                    )
                    quote_row = None
                if quote_row is not None:
                    fx[(base, quote)] = quote_row
        return [
            value_futures_position(
                position=row,
                mark=mark_by_symbol.get(
                    (str(row["symbol"]), str(row.get("instrument_id")))
                ),
                fx=fx,
                now=current,
                max_age_seconds=max_age,
            )
            for row in rows
        ]

    async def get_agent_spot_exposure(
        self,
        agent_id: UUID | str,
        *,
        exchange: str,
    ) -> SpotExposure:
        """Open SPOT positions of one agent at the latest SPOT price."""
        total = Decimal("0")
        by_underlying: dict[str, Decimal] = {}
        for position in await self.get_open_positions(agent_id):
            symbol = str(position["symbol"])
            price = await self.get_latest_market_price(
                exchange=exchange,
                symbol=symbol,
            )
            notional = Decimal(str(position["quantity"])) * price
            total += notional
            asset = underlying_asset(symbol)
            by_underlying[asset] = by_underlying.get(asset, Decimal("0")) + notional
        return SpotExposure(
            gross_notional_usd=total,
            valued_at=datetime.now(timezone.utc),
            by_underlying=by_underlying,
        )

    async def get_futures_agent_facts(
        self,
        agent_id: UUID | str,
    ) -> FuturesAgentFacts:
        """Agent status, halt and PAPER entry pause for the futures guard."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    return await fetch_futures_agent_facts(cur, agent_id)
        except LookupError as exc:
            raise ColonyRepositoryError(str(exc)) from exc
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres futures agent facts read failed: {exc}"
            ) from exc

    async def raise_research_atr_trailing_stop(
        self,
        *,
        agent_id: UUID | str,
        symbol: str,
        exchange: str,
        base_interval_minutes: int,
        atr_value: Decimal,
        atr_multiple: Decimal,
        now: datetime,
        activation_r: Decimal | None = None,
    ) -> dict[str, Any] | None:
        """Ratchet an open position's stop to high-water − k × ATR.

        High water is the highest high of base candles that closed after
        the position opened and by ``now`` (replay's
        stop_from_prior_closed_base_candles_only). The stop only rises.
        With ``activation_r`` the trail starts only once the high water is
        that many R above the entry, R = entry − initial stop (replay's
        rule); until then the high water is recorded and the initial stop
        stays. Before the trail starts the stored stop is still the initial
        one; once it ran (``stop_source = 'atr_trail'``) it stays active, as
        the high water never falls. Without a valid R it never starts.
        Returns the update, or None when nothing changed.
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select p.stop_loss_price_usd,
                               p.research_high_water_usd,
                               p.position_episode_id,
                               p.average_entry_price_usd,
                               p.stop_source,
                               (
                                 select max(c.high)
                                   from public.market_candles c
                                  where c.exchange = %s
                                    and c.symbol = p.symbol
                                    and c.interval_minutes = %s
                                    and c.open_time
                                        + make_interval(mins => %s)
                                        > p.opened_at
                                    and c.open_time
                                        + make_interval(mins => %s)
                                        <= %s
                               ) as candle_high_water
                          from public.paper_positions p
                         where p.agent_id = %s
                           and p.symbol = %s
                           and p.quantity > 0
                           and p.market_type = 'SPOT'
                         for update of p
                        """,
                        (
                            exchange,
                            base_interval_minutes,
                            base_interval_minutes,
                            base_interval_minutes,
                            now,
                            agent_id,
                            symbol,
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None
                    high_water = max(
                        (
                            Decimal(str(value))
                            for value in (
                                row["research_high_water_usd"],
                                row["candle_high_water"],
                            )
                            if value is not None
                        ),
                        default=None,
                    )
                    if high_water is None or high_water <= 0:
                        return None
                    candidate = high_water - atr_multiple * atr_value
                    current = (
                        Decimal(str(row["stop_loss_price_usd"]))
                        if row["stop_loss_price_usd"] is not None
                        else None
                    )
                    trail_active = research_trail_active(
                        activation_r=activation_r,
                        stop_source=row["stop_source"],
                        entry_price=row["average_entry_price_usd"],
                        initial_stop=current,
                        high_water=high_water,
                    )
                    raised = trail_active and candidate > 0 and (
                        current is None or candidate > current
                    )
                    previous_high = row["research_high_water_usd"]
                    if not raised and previous_high is not None and (
                        Decimal(str(previous_high)) == high_water
                    ):
                        return None
                    await cur.execute(
                        """
                        update public.paper_positions
                           set research_high_water_usd = %s,
                               stop_loss_price_usd = %s,
                               stop_source = coalesce(%s, stop_source),
                               updated_at = now()
                         where agent_id = %s
                           and symbol = %s
                           and market_type = 'SPOT'
                           and position_episode_id
                               is not distinct from %s
                        """,
                        (
                            high_water,
                            candidate if raised else current,
                            "atr_trail" if raised else None,
                            agent_id,
                            symbol,
                            row["position_episode_id"],
                        ),
                    )
                    return {
                        "high_water_usd": high_water,
                        "stop_loss_price_usd": (
                            candidate if raised else current
                        ),
                        "previous_stop_loss_price_usd": current,
                        "stop_raised": raised,
                        "trail_active": trail_active,
                    }
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres research trailing-stop update failed: {exc}"
            ) from exc

    async def get_research_partial_exit_state(
        self,
        *,
        agent_id: UUID | str,
        symbol: str,
    ) -> dict[str, Any] | None:
        """The open SPOT position's scale-out trigger and whether it was
        taken (migration 115); None without an open position. Read only
        with ``PAPER_RESEARCH_PARTIAL_EXIT_ENABLED`` (paper_protective_execution)."""
        try:
            rows = await self._fetchall(
                """
                select research_partial_exit_price_usd,
                       research_partial_exit_at,
                       position_episode_id
                  from public.paper_positions
                 where agent_id = %s
                   and symbol = %s
                   and quantity > 0
                   and market_type = 'SPOT'
                """,
                (agent_id, symbol),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres research partial-exit read failed: {exc}"
            ) from exc
        return rows[0] if rows else None

    async def get_realtime_open_positions(
        self,
        *,
        symbol: str,
    ) -> list[dict[str, Any]]:
        try:
            return await self._fetchall(
                """
                select
                    p.agent_id, p.symbol, p.quantity,
                    p.average_entry_price_usd, p.opened_at,
                    p.max_exit_at, p.stop_loss_price_usd,
                    p.take_profit_price_usd,
                    p.stop_source,
                    p.position_episode_id,
                    p.updated_at as position_updated_at,
                    a.id, a.lineage, a.generation,
                    a.net_equity_usd, a.peak_net_equity_usd,
                    a.status, a.genome, a.trading_style,
                    a.max_holding_minutes
                  from public.paper_positions p
                  join public.agents a on a.id = p.agent_id
                 where p.symbol = %s
                   and p.quantity > 0
                   and p.market_type = 'SPOT'
                   and a.status = 'active'
                   and a.execution_mode = 'paper'
                 order by p.opened_at asc
                """,
                (symbol,),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres realtime-position read failed: {exc}"
            ) from exc

    async def realtime_prices_fresh(
        self,
        *,
        exchange: str,
        symbols: list[str],
        max_age_seconds: int,
    ) -> bool:
        unique_symbols = list(dict.fromkeys(symbols))
        if not unique_symbols:
            return False
        try:
            row = await self._fetchone(
                """
                select count(*) as fresh_count
                  from public.realtime_market_prices
                 where exchange = %s
                   and symbol = any(%s::text[])
                   and observed_at >= (
                       now() - make_interval(secs => %s)
                   )
                """,
                (exchange, unique_symbols, max_age_seconds),
            )
            return int(row["fresh_count"] if row else 0) == len(unique_symbols)
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres realtime-price freshness read failed: {exc}"
            ) from exc

    async def get_latest_market_reference(
        self,
        *,
        exchange: str,
        symbol: str,
    ) -> dict[str, Any]:
        try:
            row = await self._fetchone(
                """
                select *
                  from (
                        select
                            last_price,
                            bid_price,
                            ask_price,
                            observed_at,
                            source,
                            id as market_observation_id,
                            2 as source_priority
                          from public.realtime_market_observations
                         where exchange = %s and symbol = %s
                        union all
                        select
                            last_price,
                            bid_price,
                            ask_price,
                            observed_at,
                            coalesce(source, exchange) as source,
                            null::bigint as market_observation_id,
                            1 as source_priority
                          from public.market_snapshots
                         where exchange = %s and symbol = %s
                  ) prices
                 order by observed_at desc, source_priority desc
                 limit 1
                """,
                (exchange, symbol, exchange, symbol),
            )
            if row is None:
                raise ColonyRepositoryError(
                    f"No market price for {exchange} {symbol}"
                )
            return await self.normalize_paper_market_reference(
                exchange=exchange, symbol=symbol, reference=row
            )
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres market-reference read failed: {exc}"
            ) from exc

    async def get_latest_market_price(
        self,
        *,
        exchange: str,
        symbol: str,
    ) -> Decimal:
        reference = await self.get_latest_market_reference(
            exchange=exchange,
            symbol=symbol,
        )
        return Decimal(str(reference["last_price"]))

    async def get_feature_history_source_candles(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        cutoff_open_time: Any,
        limit: int,
    ) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        try:
            rows = await self._fetchall(
                """
                with candidates as (
                    select
                        open_time,
                        open,
                        high,
                        low,
                        close,
                        vwap,
                        volume_base,
                        trade_count,
                        'market_candles'::text as source_kind,
                        ''::text as source_label,
                        2 as source_priority
                    from public.market_candles
                    where exchange = %s
                      and symbol = %s
                      and interval_minutes = %s
                      and open_time <= %s
                    union all
                    select
                        open_time,
                        open,
                        high,
                        low,
                        close,
                        null::numeric as vwap,
                        volume_base,
                        trade_count,
                        'historical_candles'::text as source_kind,
                        source::text as source_label,
                        1 as source_priority
                    from public.historical_candles
                    where exchange = %s
                      and symbol = %s
                      and interval_minutes = %s
                      and open_time <= %s
                ),
                deduplicated as (
                    select distinct on (open_time)
                        open_time,
                        open,
                        high,
                        low,
                        close,
                        vwap,
                        volume_base,
                        trade_count,
                        source_kind,
                        source_label
                    from candidates
                    order by open_time, source_priority desc
                )
                select *
                from deduplicated
                order by open_time desc
                limit %s
                """,
                (
                    exchange,
                    symbol,
                    interval_minutes,
                    cutoff_open_time,
                    exchange,
                    symbol,
                    interval_minutes,
                    cutoff_open_time,
                    limit,
                ),
            )
            rows.reverse()
            return rows
        except Exception as exc:
            raise ColonyRepositoryError(
                "Postgres feature-history source read failed: "
                f"{exc}"
            ) from exc

    async def finalize_feature_history_candles(
        self,
        *,
        candles: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not candles:
            return []
        finalized: list[dict[str, Any]] = []
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    for item in candles:
                        await cur.execute(
                            """
                            select public.record_finalized_candle_version(
                                %s::text,
                                %s::text,
                                %s::text,
                                %s::text,
                                %s::integer,
                                %s::timestamptz,
                                %s::numeric,
                                %s::numeric,
                                %s::numeric,
                                %s::numeric,
                                %s::numeric,
                                %s::numeric,
                                %s::integer,
                                clock_timestamp()::timestamptz
                            ) as finalized_candle_version_id
                            """,
                            (
                                item["source_kind"],
                                item.get("source_label") or "",
                                item["exchange"],
                                item["symbol"],
                                item["interval_minutes"],
                                item["open_time"],
                                item["open"],
                                item["high"],
                                item["low"],
                                item["close"],
                                item.get("vwap"),
                                item.get("volume_base", 0),
                                item.get("trade_count", 0),
                            ),
                        )
                        version_row = await cur.fetchone()
                        if (
                            version_row is None
                            or version_row.get(
                                "finalized_candle_version_id"
                            )
                            is None
                        ):
                            raise ColonyRepositoryError(
                                "Finalized candle version id was not returned"
                            )

                        await cur.execute(
                            """
                            select *
                            from public.finalized_candle_versions
                            where id = %s
                            limit 1
                            """,
                            (
                                version_row[
                                    "finalized_candle_version_id"
                                ],
                            ),
                        )
                        row = await cur.fetchone()
                        if row is None:
                            raise ColonyRepositoryError(
                                "Finalized candle version was not found"
                            )
                        finalized.append(dict(row))
            return finalized
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                "Postgres feature-history finalization failed: "
                f"{exc}"
            ) from exc

    async def save_feature_history_audit(
        self,
        *,
        decision_id: UUID | str,
        audit: dict[str, Any],
    ) -> None:
        try:
            await self._execute(
                """
                insert into public.paper_feature_history_audits (
                    decision_id,
                    activation_id,
                    strategy_version_id,
                    runtime_contract_version,
                    feature_engine_version,
                    feature_history_schema_version,
                    history_requirement_fingerprint,
                    feature_history_fingerprint,
                    feature_history_source,
                    feature_history_build_duration_ms,
                    timeframes
                )
                values (
                    %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s
                )
                """,
                (
                    decision_id,
                    audit["activation_id"],
                    audit["strategy_version_id"],
                    audit["runtime_contract_version"],
                    audit["feature_engine_version"],
                    audit["feature_history_schema_version"],
                    audit["history_requirement_fingerprint"],
                    audit["feature_history_fingerprint"],
                    audit["feature_history_source"],
                    audit["feature_history_build_duration_ms"],
                    _json(audit["timeframes"]),
                ),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                "Postgres feature-history audit insert failed: "
                f"{exc}"
            ) from exc

    async def get_feature_history_audit(
        self,
        *,
        decision_id: UUID | str,
    ) -> dict[str, Any] | None:
        try:
            return await self._fetchone(
                """
                select *
                from public.paper_feature_history_audits
                where decision_id = %s
                limit 1
                """,
                (decision_id,),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                "Postgres feature-history audit read failed: "
                f"{exc}"
            ) from exc

    async def get_last_trade_at(
        self,
        agent_id: UUID | str,
    ) -> datetime | None:
        try:
            # The cooldown is per agent: a FUTURES fill (which writes no
            # ``trades`` row) counts as a trade too (P3).
            row = await self._fetchone(
                """
                select greatest(
                    (select max(created_at)
                       from public.trades
                      where agent_id = %s),
                    (select max(filled_at)
                       from public.execution_fills
                      where agent_id = %s
                        and market_type = 'FUTURES')
                ) as created_at
                """,
                (agent_id, agent_id),
            )
            return row["created_at"] if row else None
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres last-trade read failed: {exc}"
            ) from exc

    async def claim_cycle(
        self,
        *,
        agent_id: UUID | str,
        intelligence_run_id: UUID | str,
        decision_context_fingerprint: str,
        allocated_ai_cost_usd: Decimal,
    ) -> dict[str, Any] | None:
        try:
            row = await self._fetchone(
                """
                insert into public.agent_cycles (
                    agent_id, intelligence_run_id, status,
                    allocated_ai_cost_usd,
                    decision_context_fingerprint
                )
                select
                    %s,
                    %s,
                    'processing',
                    case
                      when exists (
                        select 1
                          from public.agent_cycles prior
                         where prior.agent_id = %s
                           and prior.intelligence_run_id is not distinct from %s
                           and prior.allocated_ai_cost_usd > 0
                      )
                      then 0
                      else %s
                    end,
                    %s
                on conflict (
                    agent_id,
                    decision_context_fingerprint
                )
                do nothing
                returning id, allocated_ai_cost_usd
                """,
                (
                    agent_id,
                    intelligence_run_id,
                    agent_id,
                    intelligence_run_id,
                    allocated_ai_cost_usd,
                    decision_context_fingerprint,
                ),
            )
            return dict(row) if row is not None else None
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres cycle claim failed: {exc}"
            ) from exc

    async def complete_cycle(
        self,
        *,
        agent_id: UUID | str,
        decision_context_fingerprint: str,
    ) -> None:
        try:
            await self._execute(
                """
                update public.agent_cycles
                   set status = 'completed',
                       completed_at = now(),
                       error = null
                 where agent_id = %s
                   and decision_context_fingerprint = %s
                """,
                (agent_id, decision_context_fingerprint),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres cycle completion failed: {exc}"
            ) from exc

    async def fail_cycle(
        self,
        *,
        agent_id: UUID | str,
        decision_context_fingerprint: str,
        error: str,
    ) -> None:
        try:
            await self._execute(
                """
                update public.agent_cycles
                   set status = 'failed',
                       completed_at = now(),
                       error = %s
                 where agent_id = %s
                   and decision_context_fingerprint = %s
                """,
                (
                    error[:1500],
                    agent_id,
                    decision_context_fingerprint,
                ),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres cycle failure update failed: {exc}"
            ) from exc

    async def allocate_ai_cost(
        self,
        *,
        agent_id: UUID | str,
        amount_usd: Decimal,
        intelligence_run_id: UUID | str,
    ) -> None:
        if amount_usd <= 0:
            return
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.paper_accounts
                           set cumulative_ai_cost_usd =
                                   cumulative_ai_cost_usd + %s,
                               updated_at = now()
                         where agent_id = %s
                        """,
                        (amount_usd, agent_id),
                    )
                    await cur.execute(
                        """
                        insert into public.agent_ledger (
                            agent_id, category, amount_usd,
                            reference_id, metadata
                        )
                        values (%s, 'ai_cost', %s, %s, %s)
                        """,
                        (
                            agent_id,
                            -amount_usd,
                            str(intelligence_run_id),
                            _json({
                                "allocation": "equal_share",
                                "shared_intelligence": True,
                            }),
                        ),
                    )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres AI-cost allocation failed: {exc}"
            ) from exc

    async def save_decision(
        self,
        *,
        agent_id: UUID | str,
        symbol: str,
        action: TradeAction,
        confidence: Decimal,
        rationale: str,
        strategy_score: Decimal,
        strategy_snapshot: dict[str, Any],
        intelligence_run_id: UUID | str | None,
        market_snapshot: dict[str, Any],
    ) -> UUID:
        identity = (
            strategy_snapshot.get("strategy_identity")
            if isinstance(strategy_snapshot, dict)
            else {}
        )
        identity = identity if isinstance(identity, dict) else {}
        raw_strategy_version_id = identity.get("strategy_version_id")
        strategy_version_id = (
            UUID(str(raw_strategy_version_id))
            if raw_strategy_version_id
            else None
        )
        genome_fingerprint = str(
            identity.get("genome_fingerprint") or ""
        ).strip() or None
        # Real Colony runtime decisions carry this stable context key.
        # Low-level synthetic/test decisions may not have a runtime identity.
        if (
            action == TradeAction.BUY
            and isinstance(strategy_snapshot, dict)
            and "runtime_decision_context" in strategy_snapshot
        ):
            entry_genome = (
                strategy_snapshot.get("agent_genome")
                if isinstance(strategy_snapshot, dict)
                else None
            )
            if (
                not isinstance(entry_genome, dict)
                or not entry_genome
                or genome_fingerprint != canonical_fingerprint(entry_genome)
            ):
                raise ColonyRepositoryError(
                    "BUY decision requires frozen matching genome provenance"
                )
        raw_market_observation_id = (
            market_snapshot.get("market_observation_id")
            if isinstance(market_snapshot, dict)
            else None
        )
        market_observation_id = (
            int(raw_market_observation_id)
            if raw_market_observation_id is not None
            else None
        )
        venue_columns = decision_venue_columns(market_snapshot)

        try:
            row = await self._fetchone(
                """
                insert into public.agent_decisions (
                    agent_id, symbol, action, confidence,
                    rationale_summary, market_snapshot,
                    intelligence_run_id, strategy_score,
                    strategy_snapshot, strategy_version_id,
                    genome_fingerprint, market_observation_id,
                    venue, market_type, instrument_id,
                    execution_protocol_version
                )
                values (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, %s
                )
                returning id
                """,
                (
                    agent_id,
                    symbol,
                    action.value,
                    confidence,
                    rationale[:2000],
                    _json(market_snapshot),
                    intelligence_run_id,
                    strategy_score,
                    _json(strategy_snapshot),
                    strategy_version_id,
                    genome_fingerprint,
                    market_observation_id,
                    venue_columns["venue"],
                    venue_columns["market_type"],
                    venue_columns["instrument_id"],
                    venue_columns["execution_protocol_version"],
                ),
            )
            if row is None:
                raise ColonyRepositoryError(
                    "Postgres did not return decision id"
                )
            return UUID(str(row["id"]))
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres decision insert failed: {exc}"
            ) from exc

    async def save_risk_evaluation(
        self,
        *,
        decision_id: UUID,
        agent_id: UUID | str,
        symbol: str,
        approval: RiskApproval,
        snapshot: dict[str, Any],
    ) -> None:
        try:
            await self._execute(
                """
                insert into public.risk_evaluations (
                    decision_id, agent_id, symbol, requested_action,
                    approved_action, approved, reason, confidence,
                    drawdown_pct, requested_notional_usd,
                    approved_notional_usd, stop_loss_price_usd,
                    take_profit_price_usd, snapshot,
                    venue, market_type, instrument_id,
                    execution_protocol_version
                )
                select
                    %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s,
                    -- The evaluation shares its decision's venue identity
                    -- (migration 109); legacy decisions give NULLs.
                    d.venue, d.market_type, d.instrument_id,
                    d.execution_protocol_version
                  from (select 1) as one
                  left join public.agent_decisions d on d.id = %s
                """,
                (
                    decision_id,
                    agent_id,
                    symbol,
                    approval.requested_action.value,
                    (
                        approval.approved_action.value
                        if approval.approved_action
                        else None
                    ),
                    approval.approved,
                    approval.reason,
                    approval.confidence,
                    approval.drawdown_pct,
                    approval.requested_notional_usd,
                    approval.approved_notional_usd,
                    approval.stop_loss_price_usd,
                    approval.take_profit_price_usd,
                    _json({**snapshot, **approval.audit_snapshot}),
                    decision_id,
                ),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres risk evaluation insert failed: {exc}"
            ) from exc

    async def apply_fill(
        self,
        *,
        decision_id: UUID,
        agent: dict[str, Any],
        fill: PaperFill,
        approval: RiskApproval,
    ) -> None:
        agent_id = str(agent["id"])
        now = datetime.now(timezone.utc)
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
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

                    realized = (
                        Decimal(str(account["realized_pnl_usd"]))
                        + fill.realized_pnl_usd
                    )
                    cumulative_fee = (
                        Decimal(str(
                            account["cumulative_exchange_fee_usd"]
                        ))
                        + fill.exchange_fee_usd
                    )
                    cumulative_slippage = (
                        Decimal(str(
                            account["cumulative_slippage_cost_usd"]
                        ))
                        + fill.slippage_cost_usd
                    )
                    # The fill was computed from an earlier read. When the
                    # locked cash still equals it (always, without futures)
                    # the fill's cash is written unchanged; when futures
                    # fees/PnL/funding moved the shared cash pool meanwhile,
                    # the fill's cash change is applied to the locked value
                    # so no futures ledger effect is overwritten. The CHECK
                    # reserved_margin_usd <= cash_balance_usd still refuses
                    # a BUY that would spend reserved margin.
                    locked_cash = Decimal(str(account["cash_balance_usd"]))
                    cash_after = fill.cash_balance_after_usd
                    if locked_cash != fill.cash_balance_before_usd:
                        cash_after = locked_cash + (
                            fill.cash_balance_after_usd
                            - fill.cash_balance_before_usd
                        )
                    await cur.execute(
                        """
                        update public.paper_accounts
                           set cash_balance_usd = %s,
                               realized_pnl_usd = %s,
                               cumulative_exchange_fee_usd = %s,
                               cumulative_slippage_cost_usd = %s,
                               updated_at = %s
                         where agent_id = %s
                        """,
                        (
                            cash_after,
                            realized,
                            cumulative_fee,
                            cumulative_slippage,
                            now,
                            agent_id,
                        ),
                    )

                    await cur.execute(
                        """
                        select *
                          from public.paper_positions
                         where agent_id = %s and symbol = %s
                           and market_type = 'SPOT'
                         for update
                        """,
                        (agent_id, fill.symbol),
                    )
                    existing = await cur.fetchone()
                    position_episode_id = (
                        existing["position_episode_id"]
                        if existing is not None
                        else uuid4()
                    )

                    if (
                        existing is None
                        and fill.position_quantity_after > 0
                    ):
                        await cur.execute(
                            """
                            insert into public.position_episodes (
                                id, agent_id, symbol, opened_at
                            )
                            values (%s, %s, %s, %s)
                            """,
                            (
                                position_episode_id,
                                agent_id,
                                fill.symbol,
                                now,
                            ),
                        )

                    if fill.action in {
                        TradeAction.SELL,
                        TradeAction.CLOSE,
                    }:
                        if existing is None:
                            raise ColonyRepositoryError(
                                "Stale paper fill: position is already closed"
                            )
                        current_quantity = Decimal(
                            str(existing["quantity"])
                        )
                        if (
                            current_quantity != fill.position_quantity_before
                            or fill.quantity > current_quantity
                        ):
                            raise ColonyRepositoryError(
                                "Stale paper fill: position quantity changed"
                            )

                    if fill.position_quantity_after > 0:
                        opened_at = (
                            existing["opened_at"]
                            if existing
                            else now
                        )
                        max_exit_at = (
                            existing["max_exit_at"]
                            if existing
                            else now
                            + timedelta(
                                minutes=int(
                                    agent["max_holding_minutes"]
                                )
                            )
                        )
                        stop_loss = (
                            approval.stop_loss_price_usd
                            if approval.stop_loss_price_usd
                            else (
                                existing["stop_loss_price_usd"]
                                if existing
                                else None
                            )
                        )
                        take_profit = (
                            approval.take_profit_price_usd
                            if approval.take_profit_price_usd
                            else (
                                existing["take_profit_price_usd"]
                                if existing
                                else None
                            )
                        )
                        await cur.execute(
                            """
                            insert into public.paper_positions (
                                agent_id, symbol, quantity,
                                average_entry_price_usd, opened_at,
                                max_exit_at, stop_loss_price_usd,
                                take_profit_price_usd, updated_at,
                                position_episode_id
                            )
                            values (
                                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                            )
                            on conflict (agent_id, symbol)
                            do update set
                                quantity = excluded.quantity,
                                average_entry_price_usd =
                                    excluded.average_entry_price_usd,
                                stop_loss_price_usd =
                                    excluded.stop_loss_price_usd,
                                take_profit_price_usd =
                                    excluded.take_profit_price_usd,
                                updated_at = excluded.updated_at
                            """,
                            (
                                agent_id,
                                fill.symbol,
                                fill.position_quantity_after,
                                fill.average_entry_price_after_usd,
                                opened_at,
                                max_exit_at,
                                stop_loss,
                                take_profit,
                                now,
                                position_episode_id,
                            ),
                        )
                        partial_plan = (
                            (approval.audit_snapshot or {}).get(
                                "research_entry_risk_plan"
                            )
                            or {}
                        ).get("partial_exit")
                        if (
                            existing is None
                            and fill.action == TradeAction.BUY
                            and isinstance(partial_plan, dict)
                        ):
                            # A validated scale-out (migration 115): its
                            # trigger is fixed now, entry + trigger_r × R,
                            # because the trail later moves the stop. Only
                            # in the plan with PAPER partial exits enabled.
                            trigger = partial_exit_trigger_price(
                                entry_price=fill.average_entry_price_after_usd,
                                initial_stop=stop_loss,
                                trigger_r=partial_plan.get("trigger_r"),
                            )
                            if trigger is not None:
                                await cur.execute(
                                    """
                                    update public.paper_positions
                                       set research_partial_exit_price_usd = %s
                                     where agent_id = %s
                                       and symbol = %s
                                       and market_type = 'SPOT'
                                    """,
                                    (trigger, agent_id, fill.symbol),
                                )
                        if (
                            fill.action == TradeAction.SELL
                            and approval.reason == RESEARCH_PARTIAL_EXIT
                        ):
                            # Taken once per position episode; a second
                            # attempt (realtime and colony fallback) fails
                            # the whole fill instead of selling again.
                            await cur.execute(
                                """
                                update public.paper_positions
                                   set research_partial_exit_at = %s
                                 where agent_id = %s
                                   and symbol = %s
                                   and market_type = 'SPOT'
                                   and position_episode_id
                                       is not distinct from %s
                                   and research_partial_exit_price_usd
                                       is not null
                                   and research_partial_exit_at is null
                                """,
                                (now, agent_id, fill.symbol, position_episode_id),
                            )
                            if cur.rowcount != 1:
                                raise ColonyRepositoryError(
                                    "Stale research partial exit: already taken"
                                )
                    elif existing:
                        await cur.execute(
                            """
                            update public.position_episodes
                               set closed_at = %s
                             where id = %s
                               and closed_at is null
                            """,
                            (
                                now,
                                existing["position_episode_id"],
                            ),
                        )
                        await cur.execute(
                            """
                            delete from public.paper_positions
                             where agent_id = %s and symbol = %s
                            """,
                            (agent_id, fill.symbol),
                        )

                    side = (
                        "buy"
                        if fill.action == TradeAction.BUY
                        else "sell"
                    )
                    await cur.execute(
                        """
                        select market_observation_id
                          from public.agent_decisions
                         where id = %s
                        """,
                        (decision_id,),
                    )
                    decision_row = await cur.fetchone()
                    market_observation_id = (
                        decision_row["market_observation_id"]
                        if decision_row is not None
                        else None
                    )
                    execution_order_id = uuid4()
                    execution_fill_id = uuid4()
                    client_order_id = (
                        f"paper-decision:{decision_id}"
                    )

                    await cur.execute(
                        """
                        insert into public.execution_orders (
                            id, decision_id, agent_id,
                            position_episode_id,
                            exchange, symbol, side,
                            execution_mode, simulated,
                            client_order_id, exchange_order_id,
                            requested_quantity,
                            requested_notional_usd,
                            status, created_at, updated_at,
                            risk_evaluation_id
                        )
                        values (
                            %s, %s, %s, %s,
                            'paper', %s, %s,
                            'paper', true,
                            %s, null,
                            %s, %s,
                            'submitted', %s, %s,
                            -- The approving evaluation (migration 109).
                            (
                                select id
                                  from public.risk_evaluations
                                 where decision_id = %s
                                 order by id desc
                                 limit 1
                            )
                        )
                        """,
                        (
                            execution_order_id,
                            decision_id,
                            agent_id,
                            position_episode_id,
                            fill.symbol,
                            side,
                            client_order_id,
                            fill.quantity,
                            fill.gross_notional_usd,
                            now,
                            now,
                            decision_id,
                        ),
                    )

                    await cur.execute(
                        """
                        insert into public.execution_order_events (
                            order_id, status, source,
                            source_event_id, details, occurred_at
                        )
                        values (
                            %s, 'submitted', 'paper_execution',
                            %s, %s, %s
                        )
                        """,
                        (
                            execution_order_id,
                            f"{client_order_id}:submitted",
                            _json(
                                {
                                    "simulated": True,
                                    **(
                                        {
                                            "fee_bps": str(fill.fee_bps),
                                            "fee_source": fill.fee_source,
                                        }
                                        if getattr(fill, "fee_source", None)
                                        else {}
                                    ),
                                }
                            ),
                            now,
                        ),
                    )

                    await cur.execute(
                        """
                        insert into public.execution_fills (
                            id, order_id, decision_id, agent_id,
                            position_episode_id,
                            exchange, symbol, side,
                            quantity, fill_price_usd,
                            gross_notional_usd,
                            exchange_fee_usd,
                            slippage_cost_usd,
                            realized_pnl_usd,
                            exchange_trade_id,
                            market_observation_id,
                            filled_at, created_at
                        )
                        values (
                            %s, %s, %s, %s, %s,
                            'paper', %s, %s,
                            %s, %s, %s, %s, %s, %s,
                            null, %s, %s, %s
                        )
                        """,
                        (
                            execution_fill_id,
                            execution_order_id,
                            decision_id,
                            agent_id,
                            position_episode_id,
                            fill.symbol,
                            side,
                            fill.quantity,
                            fill.fill_price_usd,
                            fill.gross_notional_usd,
                            fill.exchange_fee_usd,
                            fill.slippage_cost_usd,
                            fill.realized_pnl_usd,
                            market_observation_id,
                            now,
                            now,
                        ),
                    )

                    validate_execution_order_status_transition(
                        "submitted",
                        "filled",
                    )
                    await cur.execute(
                        """
                        insert into public.execution_order_events (
                            order_id, status, source,
                            source_event_id, details, occurred_at
                        )
                        values (
                            %s, 'filled', 'paper_execution',
                            %s, %s, %s
                        )
                        """,
                        (
                            execution_order_id,
                            f"{client_order_id}:filled",
                            _json({
                                "simulated": True,
                                "execution_fill_id": str(
                                    execution_fill_id
                                ),
                            }),
                            now,
                        ),
                    )
                    await cur.execute(
                        """
                        update public.execution_orders
                           set status = 'filled',
                               updated_at = %s
                         where id = %s
                        """,
                        (
                            now,
                            execution_order_id,
                        ),
                    )

                    await cur.execute(
                        """
                        insert into public.trades (
                            agent_id, decision_id, exchange, symbol,
                            side, quantity, average_price,
                            realized_pnl_usd, exchange_fee_usd,
                            slippage_cost_usd, execution_mode,
                            simulated, gross_notional_usd,
                            opened_at, closed_at,
                            position_episode_id,
                            market_observation_id,
                            execution_order_id,
                            execution_fill_id
                        )
                        values (
                            %s, %s, 'paper', %s, %s, %s, %s,
                            %s, %s, %s, 'paper', true, %s, %s, %s,
                            %s, %s, %s, %s
                        )
                        """,
                        (
                            agent_id,
                            decision_id,
                            fill.symbol,
                            side,
                            fill.quantity,
                            fill.fill_price_usd,
                            fill.realized_pnl_usd,
                            fill.exchange_fee_usd,
                            fill.slippage_cost_usd,
                            fill.gross_notional_usd,
                            now,
                            now if side == "sell" else None,
                            position_episode_id,
                            market_observation_id,
                            execution_order_id,
                            execution_fill_id,
                        ),
                    )

                    ledger_rows: list[tuple[Any, ...]] = []
                    if fill.exchange_fee_usd > 0:
                        ledger_rows.append((
                            agent_id,
                            "exchange_fee",
                            -fill.exchange_fee_usd,
                            str(decision_id),
                        ))
                    if fill.slippage_cost_usd > 0:
                        ledger_rows.append((
                            agent_id,
                            "slippage_cost",
                            -fill.slippage_cost_usd,
                            str(decision_id),
                        ))
                    if fill.realized_pnl_usd != 0:
                        ledger_rows.append((
                            agent_id,
                            "trading_pnl",
                            (
                                fill.realized_pnl_usd
                                + fill.exchange_fee_usd
                            ),
                            str(decision_id),
                        ))
                    if ledger_rows:
                        await cur.executemany(
                            """
                            insert into public.agent_ledger (
                                agent_id, category, amount_usd,
                                reference_id
                            )
                            values (%s, %s, %s, %s)
                            """,
                            ledger_rows,
                        )
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres paper fill transaction failed: {exc}"
            ) from exc

    async def refresh_agent_equity(
        self,
        *,
        agent: dict[str, Any],
        exchange: str,
    ) -> None:
        agent_id = str(agent["id"])
        try:
            account = await self.get_account(agent_id)
            positions = await self.get_open_positions(agent_id)
            position_value = Decimal("0")
            for position in positions:
                price = await self.get_latest_market_price(
                    exchange=exchange,
                    symbol=str(position["symbol"]),
                )
                position_value += (
                    Decimal(str(position["quantity"])) * price
                )

            gross_equity = (
                Decimal(str(account["cash_balance_usd"]))
                + position_value
            )
            # Futures (phase C): unrealized PnL at mark joins the common
            # capital base, and an insolvency deficit stays visible. An
            # unavailable or stale mark/FX never values a position at its
            # entry price: the refresh is skipped and the previous equity
            # stays until a usable mark arrives.
            valuations = await self.get_futures_position_valuations(
                agent_id
            )
            unavailable = [
                valuation
                for valuation in valuations
                if valuation.unrealized_pnl_usd is None
            ]
            if unavailable:
                logger.warning(
                    "agent equity refresh skipped agent=%s: futures "
                    "valuation unavailable %s",
                    agent_id,
                    [
                        f"{item.symbol}:{item.reason}"
                        for item in unavailable
                    ],
                )
                return
            futures_upnl = sum(
                (
                    valuation.unrealized_pnl_usd
                    for valuation in valuations
                    if valuation.unrealized_pnl_usd is not None
                ),
                Decimal("0"),
            )
            if valuations:
                gross_equity += futures_upnl
            deficit = Decimal(
                str(account.get("insolvency_deficit_usd") or 0)
            )
            if deficit != 0:
                gross_equity -= deficit
            # AI spending remains in the account cost ledger but cannot
            # reduce agent trading equity, drawdown, or lifecycle capital.
            external_costs = (
                Decimal(str(
                    account["cumulative_funding_fee_usd"]
                ))
                + Decimal(str(
                    account["cumulative_data_cost_usd"]
                ))
            )
            net_equity = max(
                Decimal("0"),
                gross_equity - external_costs,
            )
            peak = max(
                Decimal(str(agent["peak_net_equity_usd"])),
                net_equity,
            )
            await self._execute(
                """
                update public.agents
                   set gross_equity_usd = %s,
                       net_equity_usd = %s,
                       peak_net_equity_usd = %s,
                       updated_at = now()
                 where id = %s
                """,
                (gross_equity, net_equity, peak, agent_id),
            )
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Postgres agent equity update failed: {exc}"
            ) from exc

    async def migrate_agent_to_lifecycle_v1(
        self,
        *,
        agent_id: UUID | str,
        migrated_by: str,
        reason: str,
    ) -> None:
        if not migrated_by.strip():
            raise ValueError("migrated_by is required")
        if not reason.strip():
            raise ValueError("migration reason is required")

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                          from public.agents
                         where id = %s
                         for update
                        """,
                        (agent_id,),
                    )
                    agent = await cur.fetchone()
                    if agent is None:
                        raise ColonyRepositoryError(
                            f"Agent not found: {agent_id}"
                        )
                    if (
                        str(agent["lifecycle_policy_version"])
                        != "legacy-lifecycle-v0"
                        or str(agent["risk_policy_version"])
                        != "legacy-risk-v0"
                        or agent["lifecycle_state"] is not None
                    ):
                        raise ColonyRepositoryError(
                            "Agent is not an unmigrated legacy agent"
                        )
                    if (
                        str(agent["status"]) != "active"
                        or str(agent["execution_mode"]) != "paper"
                    ):
                        raise ColonyRepositoryError(
                            "Only active PAPER agents can migrate "
                            "to Lifecycle v1"
                        )
                    if bool(agent["execution_halted"]):
                        raise ColonyRepositoryError(
                            "Execution-halted agents cannot migrate "
                            "to Lifecycle v1"
                        )

                    snapshot = {
                        "status": str(agent["status"]),
                        "birth_capital_usd": str(
                            agent["birth_capital_usd"]
                        ),
                        "net_equity_usd": str(
                            agent["net_equity_usd"]
                        ),
                        "peak_net_equity_usd": str(
                            agent["peak_net_equity_usd"]
                        ),
                        "generation": int(agent["generation"]),
                    }
                    await cur.execute(
                        """
                        insert into public.agent_policy_migrations (
                            agent_id,
                            policy_domain,
                            from_policy_version,
                            to_policy_version,
                            migrated_by,
                            reason,
                            lifecycle_state_at_migration,
                            snapshot
                        )
                        values (
                            %s,
                            'lifecycle',
                            'legacy-lifecycle-v0',
                            'lifecycle-policy-v1',
                            %s,
                            %s,
                            null,
                            %s
                        )
                        """,
                        (
                            agent_id,
                            migrated_by.strip(),
                            reason.strip(),
                            _json(snapshot),
                        ),
                    )
                    await cur.execute(
                        """
                        insert into public.agent_policy_migrations (
                            agent_id,
                            policy_domain,
                            from_policy_version,
                            to_policy_version,
                            migrated_by,
                            reason,
                            lifecycle_state_at_migration,
                            snapshot
                        )
                        values (
                            %s,
                            'risk_guard',
                            'legacy-risk-v0',
                            'risk-guard-recovery-v1',
                            %s,
                            %s,
                            null,
                            %s
                        )
                        """,
                        (
                            agent_id,
                            migrated_by.strip(),
                            reason.strip(),
                            _json(snapshot),
                        ),
                    )
                    await cur.execute(
                        """
                        update public.agents
                           set lifecycle_policy_version =
                                   'lifecycle-policy-v1',
                               lifecycle_state = 'ACTIVE',
                               risk_policy_version =
                                   'risk-guard-recovery-v1',
                               lifecycle_updated_at = now(),
                               updated_at = now()
                         where id = %s
                        """,
                        (agent_id,),
                    )
                    if cur.rowcount != 1:
                        raise ColonyRepositoryError(
                            "Lifecycle policy migration did not "
                            "update exactly one agent"
                        )
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Lifecycle policy migration failed: {exc}"
            ) from exc


    async def get_lifecycle_outcomes(
        self,
        *,
        agent_id: UUID | str,
    ) -> list[dict[str, Any]]:
        try:
            return await self._fetchall(
                """
                select
                    id,
                    closing_trade_id,
                    opened_at,
                    closed_at,
                    lifecycle_r,
                    lifecycle_metric_version,
                    lifecycle_evidence_reliable,
                    lifecycle_evidence_block_reason
                  from public.trade_learning_outcomes
                 where agent_id = %s
                 order by closed_at asc, id asc
                """,
                (agent_id,),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Lifecycle outcome read failed: {exc}"
            ) from exc

    async def get_reactivation_completed_episode_count(
        self,
        *,
        agent_id: UUID | str,
        reactivated_at: datetime,
    ) -> int:
        try:
            row = await self._fetchone(
                """
                select count(*) as total
                  from public.trade_learning_outcomes
                 where agent_id = %s
                   and opened_at >= %s
                """,
                (agent_id, reactivated_at),
            )
            return int(row["total"] if row else 0)
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Reactivation episode count failed: {exc}"
            ) from exc

    async def update_probation_evidence_status(
        self,
        *,
        agent_id: UUID | str,
        evidence_status: str,
    ) -> None:
        if evidence_status not in {
            "COLLECTING",
            "SUFFICIENT",
            "STALLED",
        }:
            raise ValueError(
                f"Unsupported probation evidence status: {evidence_status}"
            )
        try:
            await self._execute(
                """
                update public.agents
                   set probation_evidence_status = %s,
                       lifecycle_updated_at = now(),
                       updated_at = now()
                 where id = %s
                   and lifecycle_policy_version = 'lifecycle-policy-v1'
                   and lifecycle_state = 'PROBATION'
                   and probation_evidence_status is distinct from %s
                """,
                (
                    evidence_status,
                    agent_id,
                    evidence_status,
                ),
            )
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Probation evidence status update failed: {exc}"
            ) from exc

    # Risk classes (S2, migration 117, app/services/risk_classes.py) -------

    async def get_risk_class_state(
        self,
        *,
        agent_id: UUID | str,
    ) -> dict[str, Any] | None:
        """The agent's latest class event with its peak, or None."""
        return await self._fetchone(
            """
            select e.*, p.peak_net_equity_usd
              from public.agent_risk_class_events e
              left join public.agent_risk_class_peaks p
                on p.agent_id = e.agent_id and p.class_event_id = e.id
             where e.agent_id = %s
             order by e.id desc
             limit 1
            """,
            (agent_id,),
        )

    async def count_closed_trades_since(
        self,
        *,
        agent_id: UUID | str,
        since: datetime,
    ) -> int:
        row = await self._fetchone(
            """
            select count(*) as closed
              from public.trades
             where agent_id = %s
               and side = 'sell'
               and created_at >= %s
            """,
            (agent_id, since),
        )
        return int((row or {}).get("closed") or 0)

    async def get_strategy_probation_inputs(
        self,
        *,
        agent_id: UUID | str,
        strategy_version_id: UUID | str,
        window_start: datetime,
    ) -> dict[str, Any]:
        """What the S4 step C probation reads (strategy_probation): the
        version's frozen contract (migration 121, written on first use),
        when the agent started trading it (its first risk class event on
        that version), its net equity at ``window_start`` from the S1
        equity snapshots and the trades it closed since then."""
        from app.services.strategy_contract import ensure_strategy_contract

        async with self._connection() as conn:
            async with conn.cursor() as cur:
                contract = await ensure_strategy_contract(cur, strategy_version_id)
                await cur.execute(
                    """
                    select min(created_at) as started_at
                      from public.agent_risk_class_events
                     where agent_id = %s and strategy_version_id = %s
                    """,
                    (agent_id, strategy_version_id),
                )
                started = await cur.fetchone()
                await cur.execute(
                    """
                    select net_equity_usd, captured_at
                      from public.equity_snapshots
                     where subject_kind = 'agent'
                       and agent_id = %s
                       and captured_at <= %s
                     order by captured_at desc
                     limit 1
                    """,
                    (agent_id, window_start),
                )
                snapshot = await cur.fetchone()
                await cur.execute(
                    """
                    select count(*) as closed
                      from public.trades
                     where agent_id = %s
                       and market_type = 'SPOT'
                       and side = 'sell'
                       and created_at >= %s
                    """,
                    (agent_id, window_start),
                )
                closed = await cur.fetchone()
        return {
            "contract": contract,
            "version_started_at": (started or {}).get("started_at"),
            "net_equity_window_start_usd": (snapshot or {}).get("net_equity_usd"),
            "window_start_snapshot_at": (snapshot or {}).get("captured_at"),
            "closed_trades_in_window": int((closed or {}).get("closed") or 0),
        }

    async def record_risk_class_event(
        self,
        *,
        agent_id: UUID | str,
        risk_class: str,
        previous_class: str | None,
        reason: str,
        policy_version: str,
        strategy_version_id: UUID | str | None,
        baseline_net_equity_usd: Decimal,
        evidence: dict[str, Any],
    ) -> dict[str, Any]:
        """Append a class event and start its peak at the baseline."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.agent_risk_class_events (
                      agent_id, risk_class, previous_class, reason,
                      policy_version, strategy_version_id,
                      baseline_net_equity_usd, evidence
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s)
                    returning *
                    """,
                    (
                        agent_id, risk_class, previous_class, reason,
                        policy_version, strategy_version_id,
                        baseline_net_equity_usd, _json(evidence),
                    ),
                )
                event = dict(await cur.fetchone())
                await cur.execute(
                    """
                    insert into public.agent_risk_class_peaks (
                      agent_id, class_event_id, peak_net_equity_usd
                    )
                    values (%s, %s, %s)
                    on conflict (agent_id) do update
                      set class_event_id = excluded.class_event_id,
                          peak_net_equity_usd = excluded.peak_net_equity_usd,
                          updated_at = now()
                    """,
                    (agent_id, event["id"], baseline_net_equity_usd),
                )
                return event

    async def raise_risk_class_peak(
        self,
        *,
        agent_id: UUID | str,
        class_event_id: int,
        net_equity_usd: Decimal,
    ) -> None:
        if net_equity_usd <= 0:
            return
        await self._execute(
            """
            insert into public.agent_risk_class_peaks (
              agent_id, class_event_id, peak_net_equity_usd
            )
            values (%s, %s, %s)
            on conflict (agent_id) do update
              set peak_net_equity_usd = greatest(
                    public.agent_risk_class_peaks.peak_net_equity_usd,
                    excluded.peak_net_equity_usd
                  ),
                  updated_at = now()
            where public.agent_risk_class_peaks.class_event_id
                  = excluded.class_event_id
            """,
            (agent_id, class_event_id, net_equity_usd),
        )

    async def pause_agent_for_risk_class(
        self,
        *,
        agent_id: UUID | str,
        reason: str,
        evidence: dict[str, Any],
        policy_version: str,
        transitioned_at: datetime,
    ) -> None:
        """The class drawdown was reached: pause the agent (not terminal).

        Records a lifecycle decision without a state transition and sets
        ``status = 'paused'``; the lifecycle state is untouched so the agent
        can trade again once it gets a new validated strategy.
        """
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.lifecycle_decisions (
                      agent_id, from_state, to_state, transition_applied,
                      decision, reason, policy_version, metrics_snapshot,
                      evidence_quality, created_at
                    )
                    select a.id, a.lifecycle_state, null, false,
                           'pause', %s, %s, %s, 'NOT_APPLICABLE', %s
                      from public.agents a
                     where a.id = %s and a.status = 'active'
                    """,
                    (
                        reason, policy_version, _json(evidence),
                        transitioned_at, agent_id,
                    ),
                )
                await cur.execute(
                    """
                    update public.agents
                       set status = 'paused',
                           lifecycle_updated_at = %s,
                           updated_at = now()
                     where id = %s and status = 'active'
                    """,
                    (transitioned_at, agent_id),
                )
                if cur.rowcount != 1:
                    raise ColonyRepositoryError(
                        "Agent was not active when the risk class paused it"
                    )

    async def record_strategy_paper_verdict(
        self,
        *,
        strategy_version_id: UUID | str,
        agent_id: UUID | str,
        verdict: str,
        policy_version: str,
        evidence: dict[str, Any],
    ) -> dict[str, Any]:
        """Append a PAPER verdict on a strategy version (migration 118)."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.strategy_paper_verdicts (
                      strategy_version_id, candidate_id, agent_id, verdict,
                      policy_version, evidence
                    )
                    select sv.id, sv.source_candidate_id, %s, %s, %s, %s
                      from public.strategy_versions sv
                     where sv.id = %s
                    returning *
                    """,
                    (agent_id, verdict, policy_version, _json(evidence),
                     strategy_version_id),
                )
                row = await cur.fetchone()
                if row is None:
                    raise ColonyRepositoryError(
                        "Strategy version not found for the PAPER verdict"
                    )
                return dict(row)

    async def apply_lifecycle_transition(
        self,
        *,
        agent_id: UUID | str,
        evaluation: LifecycleEvaluation,
        transitioned_at: datetime,
    ) -> None:
        if not evaluation.transition_applied:
            raise ValueError(
                "Lifecycle transition must change state"
            )
        if evaluation.to_state is None:
            raise ValueError(
                "Lifecycle transition requires to_state"
            )

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.lifecycle_decisions (
                            agent_id,
                            from_state,
                            to_state,
                            transition_applied,
                            decision,
                            reason,
                            policy_version,
                            evaluation_window_start_outcome_id,
                            evaluation_window_end_outcome_id,
                            evaluation_window_start_at,
                            evaluation_window_end_at,
                            metrics_snapshot,
                            evidence_quality,
                            evidence_block_reason,
                            created_at
                        )
                        values (
                            %s, %s, %s, true, %s, %s,
                            'lifecycle-policy-v1',
                            %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            agent_id,
                            evaluation.from_state,
                            evaluation.to_state,
                            evaluation.decision,
                            evaluation.reason,
                            evaluation.evaluation_window_start_outcome_id,
                            evaluation.evaluation_window_end_outcome_id,
                            evaluation.evaluation_window_start_at,
                            evaluation.evaluation_window_end_at,
                            _json(evaluation.metrics_snapshot),
                            evaluation.evidence_quality,
                            evaluation.evidence_block_reason,
                            transitioned_at,
                        ),
                    )

                    if evaluation.to_state == "PROBATION":
                        await cur.execute(
                            """
                            update public.agents
                               set lifecycle_state = 'PROBATION',
                                   probation_started_at = %s,
                                   probation_start_completed_episode_count = %s,
                                   probation_start_net_equity_usd = %s,
                                   probation_start_peak_equity_usd = %s,
                                   probation_start_drawdown_pct = %s,
                                   probation_trigger_reason = %s,
                                   probation_trigger_metrics = %s,
                                   probation_evidence_status = %s,
                                   lifecycle_updated_at = %s,
                                   updated_at = now()
                             where id = %s
                               and lifecycle_policy_version =
                                   'lifecycle-policy-v1'
                               and lifecycle_state = %s
                            """,
                            (
                                transitioned_at,
                                int(
                                    evaluation.metrics_snapshot.get(
                                        "total_completed_episode_count",
                                        0,
                                    )
                                ),
                                evaluation.metrics_snapshot.get(
                                    "net_equity_usd"
                                ),
                                evaluation.metrics_snapshot.get(
                                    "peak_net_equity_usd"
                                ),
                                evaluation.metrics_snapshot.get(
                                    "current_drawdown_pct"
                                ),
                                evaluation.reason,
                                _json(evaluation.metrics_snapshot),
                                (
                                    evaluation.probation_evidence_status
                                    or "COLLECTING"
                                ),
                                transitioned_at,
                                agent_id,
                                evaluation.from_state,
                            ),
                        )
                    elif evaluation.to_state == "ACTIVE":
                        await cur.execute(
                            """
                            update public.agents
                               set lifecycle_state = 'ACTIVE',
                                   status = 'active',
                                   reactivated_at = %s,
                                   reactivation_start_completed_episode_count = %s,
                                   probation_evidence_status = %s,
                                   lifecycle_updated_at = %s,
                                   updated_at = now()
                             where id = %s
                               and lifecycle_policy_version =
                                   'lifecycle-policy-v1'
                               and lifecycle_state = %s
                            """,
                            (
                                transitioned_at,
                                int(
                                    evaluation.metrics_snapshot.get(
                                        "total_completed_episode_count",
                                        0,
                                    )
                                ),
                                evaluation.probation_evidence_status,
                                transitioned_at,
                                agent_id,
                                evaluation.from_state,
                            ),
                        )
                    elif evaluation.to_state == "RETIRED":
                        await cur.execute(
                            """
                            update public.agents
                               set lifecycle_state = 'RETIRED',
                                   status = 'paused',
                                   retired_at = %s,
                                   probation_evidence_status = %s,
                                   lifecycle_updated_at = %s,
                                   updated_at = now()
                             where id = %s
                               and lifecycle_policy_version =
                                   'lifecycle-policy-v1'
                               and lifecycle_state = %s
                            """,
                            (
                                transitioned_at,
                                evaluation.probation_evidence_status,
                                transitioned_at,
                                agent_id,
                                evaluation.from_state,
                            ),
                        )
                    elif evaluation.to_state == "DEAD":
                        await cur.execute(
                            """
                            update public.agents
                               set lifecycle_state = 'DEAD',
                                   status = 'dead',
                                   died_at = %s,
                                   death_reason = %s,
                                   lifecycle_updated_at = %s,
                                   updated_at = now()
                             where id = %s
                               and lifecycle_policy_version =
                                   'lifecycle-policy-v1'
                               and lifecycle_state = %s
                            """,
                            (
                                transitioned_at,
                                evaluation.reason,
                                transitioned_at,
                                agent_id,
                                evaluation.from_state,
                            ),
                        )
                    else:
                        raise ValueError(
                            "Unsupported lifecycle target state: "
                            f"{evaluation.to_state}"
                        )

                    if cur.rowcount != 1:
                        raise ColonyRepositoryError(
                            "Lifecycle state changed before transition "
                            "could be committed"
                        )
        except ColonyRepositoryError:
            raise
        except Exception as exc:
            raise ColonyRepositoryError(
                f"Lifecycle transition persistence failed: {exc}"
            ) from exc


class PostgresDashboardRepository(_PostgresBase):
    async def get_overview(self) -> dict[str, Any]:
        try:
            agents = await self._fetchall(
                """
                select id, agent_number, parent_id, generation, lineage,
                       first_name, last_name, full_name,
                       birth_capital_usd, gross_equity_usd,
                       net_equity_usd, peak_net_equity_usd,
                       status, trading_style, reproduction_count,
                       lifecycle_state, lifecycle_policy_version,
                       risk_policy_version, probation_started_at,
                       probation_evidence_status, retired_at,
                       death_reason, reactivated_at,
                       execution_halted, execution_halt_reason,
                       born_at, died_at, updated_at
                  from public.agents
                 order by agent_number asc
                """
            )
            accounts = await self._fetchall(
                """
                select agent_id, cash_balance_usd, realized_pnl_usd,
                       cumulative_ai_cost_usd,
                       cumulative_exchange_fee_usd,
                       cumulative_slippage_cost_usd, updated_at
                  from public.paper_accounts
                """
            )
            positions = await self._fetchall(
                """
                select agent_id, symbol, quantity,
                       average_entry_price_usd, stop_loss_price_usd,
                       take_profit_price_usd, opened_at, max_exit_at,
                       updated_at
                  from public.paper_positions
                 where quantity > 0
                   and market_type = 'SPOT'
                 order by updated_at desc
                """
            )
            decisions = await self._fetchall(
                """
                select id, agent_id, symbol, action, confidence,
                       strategy_score, rationale_summary, created_at
                  from public.agent_decisions
                 order by created_at desc
                 limit 20
                """
            )
            trades = await self._fetchall(
                """
                select id, agent_id, symbol, side, quantity,
                       average_price, realized_pnl_usd,
                       exchange_fee_usd, slippage_cost_usd, created_at
                  from public.trades
                 -- P6: the dashboard's trade list is SPOT-only (futures: P9).
                 where market_type = 'SPOT'
                 order by created_at desc
                 limit 20
                """
            )
            latest_trades = await self._fetchall(
                """
                select distinct on (agent_id)
                       agent_id, side, created_at
                  from public.trades
                 where side in ('buy', 'sell')
                   and market_type = 'SPOT'
                 order by agent_id, created_at desc, id desc
                """
            )
            intelligence = await self._fetchall(
                """
                select id, status, total_ai_cost_usd,
                       final_decisions, started_at, completed_at, error
                  from public.intelligence_runs
                 order by started_at desc
                 limit 1
                """
            )
            quant_rows = await self._fetchall(
                """
                select symbol, interval_minutes, close_price,
                       rsi_14, score, bias, calculated_at
                  from public.quant_snapshots
                 order by calculated_at desc
                 limit 100
                """
            )
            backtests = await self._fetchall(
                """
                select id, lineage, symbol, interval_minutes,
                       signal_source, ending_net_equity_usd,
                       return_pct, max_drawdown_pct, trade_count,
                       wins, losses, created_at
                  from public.backtest_runs
                 order by created_at desc
                 limit 5
                """
            )
            lifecycle_outcomes = await self._fetchall(
                """
                select id, agent_id, opened_at, closed_at,
                       lifecycle_r, lifecycle_evidence_reliable,
                       lifecycle_evidence_block_reason,
                       net_trade_pnl_usd
                  from public.trade_learning_outcomes
                 order by agent_id asc, closed_at desc, id desc
                """
            )
            lifecycle_decisions = await self._fetchall(
                """
                select id, agent_id, created_at, from_state,
                       to_state, reason, metrics_snapshot
                  from public.lifecycle_decisions
                 order by created_at desc, id desc
                 limit 200
                """
            )

            account_map = {
                str(row["agent_id"]): row
                for row in accounts
            }
            latest_trade_map = {
                str(row["agent_id"]): row
                for row in latest_trades
            }
            agent_name = {
                str(row["id"]): (
                    f"{row['lineage']} · G{row['generation']}"
                )
                for row in agents
            }
            outcome_map: dict[str, list[dict[str, Any]]] = {}
            for row in lifecycle_outcomes:
                outcome_map.setdefault(
                    str(row["agent_id"]), []
                ).append(row)

            lifecycle_decision_map: dict[
                str, list[dict[str, Any]]
            ] = {}
            for row in lifecycle_decisions:
                lifecycle_decision_map.setdefault(
                    str(row["agent_id"]), []
                ).append(row)

            def expectancy_r(
                rows: list[dict[str, Any]],
                window: int | None = None,
            ) -> str | None:
                selected = (
                    rows
                    if window is None
                    else rows[:window]
                )
                if window is not None and len(selected) < window:
                    return None
                if not selected:
                    return None
                if any(
                    not bool(
                        row.get("lifecycle_evidence_reliable")
                    )
                    or row.get("lifecycle_r") is None
                    for row in selected
                ):
                    return None
                total = sum(
                    (
                        Decimal(str(row["lifecycle_r"]))
                        for row in selected
                    ),
                    Decimal("0"),
                )
                return str(
                    (
                        total / Decimal(len(selected))
                    ).quantize(Decimal("0.0001"))
                )

            def expectancy_usd(
                rows: list[dict[str, Any]],
                window: int | None = None,
            ) -> str | None:
                # The same episodes as expectancy_r (None whenever it is
                # None), averaged in USD: net trade PnL per closed episode.
                if expectancy_r(rows, window) is None:
                    return None
                selected = rows if window is None else rows[:window]
                if any(row.get("net_trade_pnl_usd") is None for row in selected):
                    return None
                total = sum(
                    (Decimal(str(row["net_trade_pnl_usd"])) for row in selected),
                    Decimal("0"),
                )
                return str(
                    (total / Decimal(len(selected))).quantize(Decimal("0.0001"))
                )

            enriched_agents = []
            now = datetime.now(timezone.utc)
            for agent in agents:
                agent_id = str(agent["id"])
                account = account_map.get(agent_id) or {}
                latest_trade = latest_trade_map.get(agent_id)
                outcomes = outcome_map.get(agent_id, [])
                decisions_for_agent = lifecycle_decision_map.get(
                    agent_id, []
                )

                net_equity = Decimal(
                    str(agent.get("net_equity_usd") or "0")
                )
                peak_equity = max(
                    Decimal(
                        str(
                            agent.get(
                                "peak_net_equity_usd"
                            )
                            or "0"
                        )
                    ),
                    Decimal("0"),
                )
                drawdown = (
                    Decimal("0")
                    if peak_equity <= Decimal("0")
                    else max(
                        Decimal("0"),
                        (
                            peak_equity - net_equity
                        )
                        / peak_equity,
                    )
                )

                lifecycle_state = str(
                    agent.get("lifecycle_state") or ""
                ).upper()
                risk_multiplier: Decimal | None = None
                reactivation_completed_episodes: int | None = None

                if (
                    str(agent.get("risk_policy_version"))
                    == "risk-guard-recovery-v1"
                ):
                    if drawdown < Decimal("0.10"):
                        drawdown_cap = Decimal("1")
                    elif drawdown < Decimal("0.15"):
                        drawdown_cap = Decimal("0.75")
                    elif drawdown < Decimal("0.25"):
                        drawdown_cap = Decimal("0.50")
                    else:
                        drawdown_cap = Decimal("0.25")

                    lifecycle_cap = {
                        "ACTIVE": Decimal("1"),
                        "PROBATION": Decimal("0.25"),
                        "RETIRED": Decimal("0"),
                        "DEAD": Decimal("0"),
                    }.get(
                        lifecycle_state,
                        Decimal("0"),
                    )

                    reactivation_cap = Decimal("1")
                    reactivated_at = agent.get("reactivated_at")
                    if (
                        lifecycle_state == "ACTIVE"
                        and reactivated_at is not None
                    ):
                        reactivation_completed_episodes = sum(
                            1
                            for row in outcomes
                            if row.get("opened_at") is not None
                            and row["opened_at"] >= reactivated_at
                        )
                        if reactivation_completed_episodes < 10:
                            reactivation_cap = Decimal("0.50")
                        elif reactivation_completed_episodes < 20:
                            reactivation_cap = Decimal("0.75")

                    risk_multiplier = (
                        Decimal("0")
                        if bool(agent.get("execution_halted"))
                        else min(
                            drawdown_cap,
                            lifecycle_cap,
                            reactivation_cap,
                        )
                    )

                stalled = False
                probation_started_at = agent.get(
                    "probation_started_at"
                )
                if (
                    lifecycle_state == "PROBATION"
                    and probation_started_at is not None
                ):
                    probation_rows = [
                        row
                        for row in outcomes
                        if row.get("opened_at") is not None
                        and row["opened_at"]
                        >= probation_started_at
                    ]
                    last_evidence_at = probation_started_at
                    if probation_rows:
                        closed_times = [
                            row["closed_at"]
                            for row in probation_rows
                            if row.get("closed_at") is not None
                        ]
                        if closed_times:
                            last_evidence_at = max(closed_times)
                    stalled = (
                        now - last_evidence_at
                        >= timedelta(days=30)
                    )

                enriched_agents.append({
                    **agent,
                    "cash_balance_usd": account.get(
                        "cash_balance_usd", "0"
                    ),
                    "realized_pnl_usd": account.get(
                        "realized_pnl_usd", "0"
                    ),
                    "cumulative_ai_cost_usd": account.get(
                        "cumulative_ai_cost_usd", "0"
                    ),
                    "last_trade_at": (
                        latest_trade["created_at"].isoformat()
                        if latest_trade is not None
                        and isinstance(
                            latest_trade.get("created_at"), datetime
                        )
                        else str(latest_trade["created_at"])
                        if latest_trade is not None
                        and latest_trade.get("created_at") is not None
                        else None
                    ),
                    "last_trade_side": (
                        str(latest_trade["side"]).upper()
                        if latest_trade is not None
                        and latest_trade.get("side") is not None
                        else None
                    ),
                    "current_drawdown_pct": str(
                        (
                            drawdown * Decimal("100")
                        ).quantize(Decimal("0.01"))
                    ),
                    "risk_multiplier": (
                        str(risk_multiplier)
                        if risk_multiplier is not None
                        else None
                    ),
                    "completed_episodes": len(outcomes),
                    "reliable_lifecycle_episodes": sum(
                        1
                        for row in outcomes
                        if bool(
                            row.get(
                                "lifecycle_evidence_reliable"
                            )
                        )
                    ),
                    "expectancy_r": expectancy_r(outcomes),
                    "expectancy_r_10": expectancy_r(
                        outcomes, 10
                    ),
                    "expectancy_r_20": expectancy_r(
                        outcomes, 20
                    ),
                    "expectancy_r_40": expectancy_r(
                        outcomes, 40
                    ),
                    "expectancy_usd": expectancy_usd(outcomes),
                    "expectancy_usd_10": expectancy_usd(outcomes, 10),
                    "expectancy_usd_20": expectancy_usd(outcomes, 20),
                    "expectancy_usd_40": expectancy_usd(outcomes, 40),
                    "reactivation_completed_episodes": (
                        reactivation_completed_episodes
                    ),
                    "stalled": stalled,
                    "latest_lifecycle_reason": (
                        decisions_for_agent[0].get("reason")
                        if decisions_for_agent
                        else None
                    ),
                    "lifecycle_history": decisions_for_agent[:6],
                })

            latest_quant: list[dict[str, Any]] = []
            seen: set[tuple[str, int]] = set()
            for row in quant_rows:
                key = (
                    str(row["symbol"]),
                    int(row["interval_minutes"]),
                )
                if key in seen:
                    continue
                seen.add(key)
                latest_quant.append(row)

            total_net = sum(
                (
                    Decimal(str(
                        row.get("net_equity_usd") or "0"
                    ))
                    for row in agents
                    if str(row.get("status")) != "dead"
                ),
                Decimal("0"),
            )
            total_ai = sum(
                (
                    Decimal(str(
                        row.get("cumulative_ai_cost_usd") or "0"
                    ))
                    for row in accounts
                ),
                Decimal("0"),
            )

            return {
                "summary": {
                    "active_agents": sum(
                        1
                        for row in agents
                        if str(row.get("status")) == "active"
                    ),
                    "dead_agents": sum(
                        1
                        for row in agents
                        if str(row.get("status")) == "dead"
                    ),
                    "total_agents_created": max(
                        (
                            int(row.get("agent_number") or 0)
                            for row in agents
                        ),
                        default=0,
                    ),
                    "generations": (
                        max(
                            (
                                int(row["generation"])
                                for row in agents
                            ),
                            default=0,
                        )
                        + 1
                    ),
                    "total_net_equity_usd": str(
                        total_net.quantize(
                            Decimal("0.00000001")
                        )
                    ),
                    "total_ai_cost_usd": str(
                        total_ai.quantize(
                            Decimal("0.00000001")
                        )
                    ),
                    "open_positions": len(positions),
                    "reproductions": sum(
                        int(row.get("reproduction_count") or 0)
                        for row in agents
                    ),
                },
                "agents": enriched_agents,
                "positions": positions,
                "recent_decisions": [
                    {
                        **row,
                        "agent_name": agent_name.get(
                            str(row["agent_id"]),
                            "Unknown agent",
                        ),
                    }
                    for row in decisions
                ],
                "recent_trades": [
                    {
                        **row,
                        "agent_name": agent_name.get(
                            str(row["agent_id"]),
                            "Unknown agent",
                        ),
                    }
                    for row in trades
                ],
                "latest_intelligence": (
                    intelligence[0] if intelligence else None
                ),
                "latest_quant": latest_quant,
                "recent_backtests": backtests,
            }
        except Exception as exc:
            raise DashboardRepositoryError(
                f"Postgres dashboard read failed: {exc}"
            ) from exc
