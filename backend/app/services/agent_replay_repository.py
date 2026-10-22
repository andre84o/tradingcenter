from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row


class AgentReplayRepositoryError(RuntimeError):
    pass


class PostgresAgentReplayRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for agent replay")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url,
            row_factory=dict_row,
        )
        try:
            yield conn
        finally:
            await conn.close()

    async def list_closed_episodes(
        self,
        *,
        lineage: str | None = None,
        agent_id: UUID | None = None,
        symbol: str | None = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        clauses = ["1 = 1"]
        params: list[Any] = []
        if agent_id is not None:
            clauses.append("t.agent_id = %s")
            params.append(agent_id)
        if lineage:
            clauses.append("a.lineage = %s")
            params.append(lineage)
        if symbol:
            clauses.append("t.symbol = %s")
            params.append(symbol)
        params.append(limit)

        query = f"""
            select
                t.id,
                t.agent_id,
                a.lineage,
                a.generation,
                t.symbol,
                t.opened_at,
                t.closed_at,
                t.holding_minutes,
                t.average_entry_price_usd,
                t.average_exit_price_usd,
                t.net_trade_pnl_usd,
                t.net_return_pct,
                t.outcome,
                t.exit_reason
              from public.trade_learning_outcomes t
              join public.agents a
                on a.id = t.agent_id
             where {" and ".join(clauses)}
             order by t.closed_at desc, t.id desc
             limit %s
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(query, tuple(params))
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise AgentReplayRepositoryError(
                f"Replay episode list read failed: {exc}"
            ) from exc

    async def get_closed_episode(
        self,
        *,
        episode_id: UUID,
    ) -> dict[str, Any] | None:
        query = """
            select
                t.id,
                t.closing_trade_id,
                t.agent_id,
                a.lineage,
                a.generation,
                t.symbol,
                t.opened_at,
                t.closed_at,
                t.holding_minutes,
                t.average_entry_price_usd,
                t.average_exit_price_usd,
                t.net_trade_pnl_usd,
                t.net_return_pct,
                t.exchange_fee_usd,
                t.slippage_cost_usd,
                t.mfe_pct,
                t.mae_pct,
                t.path_data_available,
                t.outcome,
                t.exit_reason,
                t.entry_market_regime,
                t.entry_strategy_snapshot,
                t.entry_genome,
                d_entry.id as entry_decision_id,
                d_entry.created_at as entry_decision_at,
                d_entry.action as entry_action,
                d_entry.strategy_score as entry_strategy_score,
                d_entry.confidence as entry_confidence,
                d_entry.rationale_summary as entry_rationale_summary,
                d_entry.market_snapshot as entry_market_snapshot,
                d_entry.quant_context as entry_quant_context,
                r_entry.approved as entry_risk_approved,
                r_entry.reason as entry_risk_reason,
                r_entry.approved_notional_usd as entry_approved_notional_usd,
                r_entry.stop_loss_price_usd as entry_stop_loss_price_usd,
                r_entry.take_profit_price_usd as entry_take_profit_price_usd,
                d_exit.id as exit_decision_id,
                d_exit.created_at as exit_decision_at,
                d_exit.action as exit_action,
                d_exit.strategy_score as exit_strategy_score,
                d_exit.confidence as exit_confidence,
                d_exit.rationale_summary as exit_rationale_summary
              from public.trade_learning_outcomes t
              join public.agents a
                on a.id = t.agent_id
              left join lateral (
                    select ad.id, ad.created_at, ad.action,
                           ad.strategy_score, ad.confidence,
                           ad.rationale_summary, ad.market_snapshot,
                           ir.quant_context
                      from public.agent_decisions ad
                      left join public.intelligence_runs ir
                        on ir.id = ad.intelligence_run_id
                     where ad.id = any(t.entry_decision_ids)
                     order by ad.created_at asc, ad.id asc
                     limit 1
              ) d_entry on true
              left join public.risk_evaluations r_entry
                on r_entry.decision_id = d_entry.id
              left join lateral (
                    select ad.id, ad.created_at, ad.action,
                           ad.strategy_score, ad.confidence,
                           ad.rationale_summary
                      from public.agent_decisions ad
                     where ad.id = any(t.exit_decision_ids)
                     order by ad.created_at desc, ad.id desc
                     limit 1
              ) d_exit on true
             where t.id = %s
             limit 1
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(query, (episode_id,))
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise AgentReplayRepositoryError(
                f"Replay episode read failed: {exc}"
            ) from exc

    async def get_candles(
        self,
        *,
        exchange: str,
        symbol: str,
        interval_minutes: int,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        """
        Read one continuous chart window from both candle stores.

        market_candles wins on overlapping timestamps because it is the
        live/current source. historical_candles fills older gaps without
        fabricating any missing market data between the two stores.
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            open_time,
                            open,
                            high,
                            low,
                            close,
                            volume_base,
                            trade_count,
                            source_kind
                          from (
                                select distinct on (open_time)
                                    open_time,
                                    open,
                                    high,
                                    low,
                                    close,
                                    volume_base,
                                    trade_count,
                                    source_kind,
                                    source_priority
                                  from (
                                        select
                                            open_time,
                                            open,
                                            high,
                                            low,
                                            close,
                                            volume_base,
                                            trade_count,
                                            'live'::text as source_kind,
                                            2 as source_priority
                                          from public.market_candles
                                         where exchange = %s
                                           and symbol = %s
                                           and interval_minutes = %s
                                           and open_time >= %s
                                           and open_time < %s

                                        union all

                                        select
                                            open_time,
                                            open,
                                            high,
                                            low,
                                            close,
                                            volume_base,
                                            trade_count,
                                            'historical'::text as source_kind,
                                            1 as source_priority
                                          from public.historical_candles
                                         where exchange = %s
                                           and symbol = %s
                                           and interval_minutes = %s
                                           and open_time >= %s
                                           and open_time < %s
                                  ) source_rows
                                 order by open_time asc, source_priority desc
                          ) merged
                         order by open_time asc
                        """,
                        (
                            exchange.lower(),
                            symbol.upper(),
                            interval_minutes,
                            start,
                            end,
                            exchange.lower(),
                            symbol.upper(),
                            interval_minutes,
                            start,
                            end,
                        ),
                    )
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise AgentReplayRepositoryError(
                f"Replay candle read failed: {exc}"
            ) from exc

    async def get_decisions(
        self,
        *,
        agent_id: UUID | str,
        symbol: str,
        start: datetime,
        end: datetime,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            d.id,
                            d.agent_id,
                            d.symbol,
                            d.action,
                            d.confidence,
                            d.strategy_score,
                            d.rationale_summary,
                            d.market_snapshot,
                            d.strategy_snapshot,
                            d.created_at,
                            r.approved as risk_approved,
                            r.reason as risk_reason,
                            r.stop_loss_price_usd,
                            r.take_profit_price_usd,
                            x.id as executed_trade_id,
                            x.side as executed_side,
                            x.quantity as execution_quantity,
                            x.average_price as execution_price_usd,
                            x.gross_notional_usd as execution_gross_notional_usd,
                            x.exchange_fee_usd as execution_fee_usd,
                            x.slippage_cost_usd as execution_slippage_cost_usd,
                            x.opened_at as execution_at,
                            x.realized_pnl_usd as execution_realized_pnl_usd
                          from public.agent_decisions d
                          left join public.risk_evaluations r
                            on r.decision_id = d.id
                          left join public.trades x
                            on x.decision_id = d.id
                           and x.market_type = 'SPOT'
                         where d.agent_id = %s
                           and d.symbol = %s
                           and d.created_at >= %s
                           and d.created_at <= %s
                         order by d.created_at asc, d.id asc
                         limit %s
                        """,
                        (
                            UUID(str(agent_id)),
                            symbol.upper(),
                            start,
                            end,
                            limit,
                        ),
                    )
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise AgentReplayRepositoryError(
                f"Replay decision history read failed: {exc}"
            ) from exc

    async def get_latest_correlated_exposure(
        self,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            r.decision_id,
                            r.symbol,
                            r.created_at,
                            r.snapshot
                              -> 'correlated_exposure_context' as context
                          from public.risk_evaluations r
                         where jsonb_typeof(
                             r.snapshot -> 'correlated_exposure_context'
                           ) = 'object'
                           and coalesce(
                             r.snapshot
                               -> 'correlated_exposure_context'
                               ->> 'status',
                             ''
                           ) <> 'NOT_EVALUATED'
                         order by r.created_at desc, r.id desc
                         limit 1
                        """
                    )
                    row = await cur.fetchone()
                    return dict(row) if row else None
        except Exception as exc:
            raise AgentReplayRepositoryError(
                f"correlated exposure read failed: {exc}"
            ) from exc

    async def get_latest_market_regime(
        self,
        *,
        symbol: str,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            d.id as decision_id,
                            d.created_at,
                            d.strategy_snapshot
                              -> 'deterministic_market_regime' as regime
                          from public.agent_decisions d
                         where d.symbol = %s
                           and jsonb_typeof(
                             d.strategy_snapshot
                               -> 'deterministic_market_regime'
                           ) = 'object'
                         order by d.created_at desc, d.id desc
                         limit 1
                        """,
                        (symbol.upper(),),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row else None
        except Exception as exc:
            raise AgentReplayRepositoryError(
                f"market regime read failed: {exc}"
            ) from exc

    async def get_recent_executions(
        self,
        *,
        symbol: str,
        start: datetime,
        end: datetime,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """Actual PAPER fills, including protective exits without a signal."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            t.id,
                            t.agent_id,
                            a.lineage,
                            a.generation,
                            t.symbol,
                            t.side,
                            t.quantity,
                            t.average_price,
                            t.exchange_fee_usd,
                            t.slippage_cost_usd,
                            t.realized_pnl_usd,
                            t.opened_at
                          from public.trades t
                          join public.agents a on a.id = t.agent_id
                         where t.symbol = %s
                           and t.market_type = 'SPOT'
                           and t.opened_at >= %s
                           and t.opened_at < %s
                         order by t.opened_at desc, t.id desc
                         limit %s
                        """,
                        (symbol.upper(), start, end, limit),
                    )
                    rows = [dict(row) for row in await cur.fetchall()]
                    return list(reversed(rows))
        except Exception as exc:
            raise AgentReplayRepositoryError(
                f"Live executed trades read failed: {exc}"
            ) from exc

    async def get_recent_decisions(
        self,
        *,
        symbol: str,
        start: datetime,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            d.id,
                            d.agent_id,
                            a.lineage,
                            a.generation,
                            d.symbol,
                            d.action,
                            d.confidence,
                            d.strategy_score,
                            d.rationale_summary,
                            d.market_snapshot,
                            d.strategy_snapshot,
                            d.created_at,
                            r.approved as risk_approved,
                            r.reason as risk_reason,
                            r.stop_loss_price_usd,
                            r.take_profit_price_usd,
                            x.id as executed_trade_id,
                            x.side as executed_side,
                            x.quantity as execution_quantity,
                            x.average_price as execution_price_usd,
                            x.gross_notional_usd as execution_gross_notional_usd,
                            x.exchange_fee_usd as execution_fee_usd,
                            x.slippage_cost_usd as execution_slippage_cost_usd,
                            x.opened_at as execution_at,
                            x.realized_pnl_usd as execution_realized_pnl_usd
                          from public.agent_decisions d
                          join public.agents a
                            on a.id = d.agent_id
                          left join public.risk_evaluations r
                            on r.decision_id = d.id
                          left join public.trades x
                            on x.decision_id = d.id
                           and x.market_type = 'SPOT'
                         where d.symbol = %s
                           and d.created_at >= %s
                         order by
                           case
                             when d.action in (
                               'buy'::public.trade_action,
                               'sell'::public.trade_action
                             ) then 0
                             else 1
                           end asc,
                           d.created_at desc,
                           d.id desc
                         limit %s
                        """,
                        (symbol.upper(), start, limit),
                    )
                    rows = [dict(row) for row in await cur.fetchall()]
                    return sorted(
                        rows,
                        key=lambda row: (
                            row["created_at"],
                            str(row["id"]),
                        ),
                    )
        except Exception as exc:
            raise AgentReplayRepositoryError(
                f"Live decision history read failed: {exc}"
            ) from exc

    async def get_timeline_decisions(
        self,
        *,
        symbol: str,
        start: datetime,
        action: str | None = None,
        agent_id: UUID | str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        actions = (action,) if action else ("buy", "sell", "hold")
        rows: list[dict[str, Any]] = []

        select_sql = """
            select
                d.id,
                d.agent_id,
                a.lineage,
                a.generation,
                d.symbol,
                d.action,
                d.confidence,
                d.strategy_score,
                d.rationale_summary,
                d.market_snapshot,
                d.strategy_snapshot,
                d.created_at,
                r.approved as risk_approved,
                r.reason as risk_reason,
                r.stop_loss_price_usd,
                r.take_profit_price_usd,
                x.id as executed_trade_id,
                x.side as executed_side,
                x.quantity as execution_quantity,
                x.average_price as execution_price_usd,
                x.gross_notional_usd as execution_gross_notional_usd,
                x.exchange_fee_usd as execution_fee_usd,
                x.slippage_cost_usd as execution_slippage_cost_usd,
                x.opened_at as execution_at,
                x.realized_pnl_usd as execution_realized_pnl_usd
              from public.agent_decisions d
              join public.agents a
                on a.id = d.agent_id
              left join public.risk_evaluations r
                on r.decision_id = d.id
              left join public.trades x
                on x.decision_id = d.id
               and x.market_type = 'SPOT'
        """

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    for requested_action in actions:
                        params: list[Any] = [
                            symbol.upper(),
                            start,
                            requested_action,
                        ]
                        agent_clause = ""
                        if agent_id is not None:
                            agent_clause = " and d.agent_id = %s"
                            params.append(UUID(str(agent_id)))
                        params.append(limit)
                        await cur.execute(
                            select_sql
                            + f"""
                             where d.symbol = %s
                               and d.created_at >= %s
                               and d.action = %s::public.trade_action
                               {agent_clause}
                             order by d.created_at desc, d.id desc
                             limit %s
                            """,
                            tuple(params),
                        )
                        rows.extend(
                            dict(row)
                            for row in await cur.fetchall()
                        )

                    if action in (None, "buy"):
                        params = [symbol.upper()]
                        agent_clause = ""
                        if agent_id is not None:
                            agent_clause = " and d.agent_id = %s"
                            params.append(UUID(str(agent_id)))
                        await cur.execute(
                            select_sql
                            + f"""
                              join public.paper_positions p
                                on p.agent_id = d.agent_id
                               and p.symbol = d.symbol
                               and p.quantity > 0
                               and p.market_type = 'SPOT'
                             where d.symbol = %s
                               and d.action = 'buy'::public.trade_action
                               and lower(x.side) = 'buy'
                               and x.opened_at >= p.opened_at
                               {agent_clause}
                             order by d.created_at desc, d.id desc
                            """,
                            tuple(params),
                        )
                        rows.extend(
                            dict(row)
                            for row in await cur.fetchall()
                        )

            unique = {
                str(row["id"]): row
                for row in rows
            }
            return sorted(
                unique.values(),
                key=lambda row: (
                    row["created_at"],
                    str(row["id"]),
                ),
            )
        except Exception as exc:
            raise AgentReplayRepositoryError(
                f"Decision timeline read failed: {exc}"
            ) from exc

    async def get_open_positions(
        self,
        *,
        symbol: str,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            p.agent_id,
                            a.lineage,
                            a.generation,
                            p.symbol,
                            p.quantity,
                            p.average_entry_price_usd,
                            p.stop_loss_price_usd,
                            p.take_profit_price_usd,
                            p.opened_at,
                            p.max_exit_at,
                            p.updated_at
                          from public.paper_positions p
                          join public.agents a
                            on a.id = p.agent_id
                         where p.quantity > 0
                           and p.market_type = 'SPOT'
                           and p.symbol = %s
                         order by p.opened_at asc, p.agent_id asc
                        """,
                        (symbol.upper(),),
                    )
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise AgentReplayRepositoryError(
                f"Open PAPER position read failed: {exc}"
            ) from exc
