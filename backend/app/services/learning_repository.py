from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class LearningRepositoryError(RuntimeError):
    pass


class PostgresLearningRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for learning"
            )
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(
        self,
    ) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url,
            row_factory=dict_row,
        )
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def get_pending_decisions(
        self,
        *,
        horizon_minutes: int,
        now: datetime,
        limit: int,
    ) -> list[dict[str, Any]]:
        cutoff = now - timedelta(
            minutes=horizon_minutes
        )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select d.id, d.agent_id, d.symbol,
                               d.action, d.confidence,
                               d.strategy_score,
                               d.strategy_snapshot,
                               d.market_snapshot,
                               d.intelligence_run_id,
                               d.created_at
                          from public.agent_decisions d
                          left join public.decision_forward_outcomes o
                            on o.decision_id = d.id
                           and o.horizon_minutes = %s
                         where d.created_at <= %s
                           and o.id is null
                         order by d.created_at desc, d.id desc
                         limit %s
                        """,
                        (
                            horizon_minutes,
                            cutoff,
                            limit,
                        ),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningRepositoryError(
                f"Pending decision read failed: {exc}"
            ) from exc

    async def get_market_candles(
        self,
        *,
        exchange: str,
        symbol: str,
        start: datetime,
        end: datetime,
        interval_minutes: int = 1,
    ) -> list[dict[str, Any]]:
        query_start = start - timedelta(
            minutes=interval_minutes
        )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select open_time, open, high, low, close
                          from public.market_candles
                         where exchange = %s
                           and symbol = %s
                           and interval_minutes = %s
                           and open_time >= %s
                           and open_time < %s
                         order by open_time asc
                        """,
                        (
                            exchange,
                            symbol,
                            interval_minutes,
                            query_start,
                            end,
                        ),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningRepositoryError(
                f"Learning candle read failed: {exc}"
            ) from exc

    async def save_forward_outcome(
        self,
        outcome: dict[str, Any],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.decision_forward_outcomes (
                            decision_id, agent_id, symbol,
                            horizon_minutes, decision_at,
                            reference_price_usd, horizon_at,
                            horizon_close_time,
                            horizon_close_price_usd,
                            forward_return_pct,
                            action_aligned_return_pct,
                            action_alignment_semantics,
                            mfe_pct, mae_pct,
                            future_direction,
                            candle_samples,
                            barrier_outcomes,
                            market_regime,
                            strategy_snapshot
                        )
                        values (
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s,
                            %s
                        )
                        on conflict (
                            decision_id, horizon_minutes
                        )
                        do update set
                            horizon_close_time =
                                excluded.horizon_close_time,
                            horizon_close_price_usd =
                                excluded.horizon_close_price_usd,
                            forward_return_pct =
                                excluded.forward_return_pct,
                            action_aligned_return_pct =
                                excluded.action_aligned_return_pct,
                            mfe_pct = excluded.mfe_pct,
                            mae_pct = excluded.mae_pct,
                            future_direction =
                                excluded.future_direction,
                            candle_samples =
                                excluded.candle_samples,
                            barrier_outcomes =
                                excluded.barrier_outcomes,
                            market_regime =
                                excluded.market_regime,
                            strategy_snapshot =
                                excluded.strategy_snapshot,
                            labeled_at = now()
                        """,
                        (
                            outcome["decision_id"],
                            outcome["agent_id"],
                            outcome["symbol"],
                            outcome["horizon_minutes"],
                            outcome["decision_at"],
                            outcome["reference_price_usd"],
                            outcome["horizon_at"],
                            outcome["horizon_close_time"],
                            outcome[
                                "horizon_close_price_usd"
                            ],
                            outcome["forward_return_pct"],
                            outcome[
                                "action_aligned_return_pct"
                            ],
                            outcome[
                                "action_alignment_semantics"
                            ],
                            outcome["mfe_pct"],
                            outcome["mae_pct"],
                            outcome["future_direction"],
                            outcome["candle_samples"],
                            Jsonb(
                                outcome["barrier_outcomes"]
                            ),
                            Jsonb(
                                outcome.get(
                                    "market_regime"
                                )
                                or {}
                            ),
                            Jsonb(
                                outcome.get(
                                    "strategy_snapshot"
                                )
                                or {}
                            ),
                        ),
                    )
        except Exception as exc:
            raise LearningRepositoryError(
                f"Forward outcome write failed: {exc}"
            ) from exc

    async def get_all_paper_trades(
        self,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select id, agent_id, decision_id,
                               position_episode_id,
                               symbol, side, quantity,
                               average_price,
                               realized_pnl_usd,
                               exchange_fee_usd,
                               slippage_cost_usd,
                               opened_at, closed_at,
                               created_at
                          from public.trades
                         where execution_mode = 'paper'
                           and simulated = true
                           -- P6: SPOT learning assumes a buy opens; futures
                           -- learning is phase D.
                           and market_type = 'SPOT'
                         order by agent_id, symbol,
                                  created_at, id
                        """
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningRepositoryError(
                f"Paper trade read failed: {exc}"
            ) from exc

    async def get_existing_closing_trade_ids(
        self,
    ) -> set[str]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select closing_trade_id
                          from public.trade_learning_outcomes
                         where return_attribution_version =
                               'trade-outcome-attribution-v1'
                        """
                    )
                    return {
                        str(row["closing_trade_id"])
                        for row in await cur.fetchall()
                    }
        except Exception as exc:
            raise LearningRepositoryError(
                f"Trade learning key read failed: {exc}"
            ) from exc

    async def get_decisions(
        self,
        decision_ids: list[str],
    ) -> list[dict[str, Any]]:
        if not decision_ids:
            return []
        uuids = [
            UUID(str(value))
            for value in decision_ids
        ]
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select d.id, d.agent_id, d.symbol,
                               d.action, d.confidence,
                               d.rationale_summary,
                               d.market_snapshot,
                               d.strategy_score,
                               d.strategy_snapshot,
                               d.strategy_version_id,
                               d.genome_fingerprint,
                               d.intelligence_run_id,
                               d.created_at,
                               r.reason as risk_reason
                          from public.agent_decisions d
                          left join public.risk_evaluations r
                            on r.decision_id = d.id
                         where d.id = any(%s::uuid[])
                        """,
                        (uuids,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningRepositoryError(
                f"Learning decision detail read failed: {exc}"
            ) from exc

    async def get_entry_ai_cost(
        self,
        *,
        agent_id: str,
        entry_decision_ids: list[str],
    ) -> Decimal:
        if not entry_decision_ids:
            return Decimal("0")
        uuids = [
            UUID(str(value))
            for value in entry_decision_ids
        ]
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select coalesce(
                            sum(c.allocated_ai_cost_usd),
                            0
                        ) as total
                          from public.agent_cycles c
                         where c.agent_id = %s
                           and c.intelligence_run_id in (
                               select distinct
                                      d.intelligence_run_id
                                 from public.agent_decisions d
                                where d.id = any(%s::uuid[])
                                  and d.intelligence_run_id
                                      is not null
                           )
                        """,
                        (
                            UUID(str(agent_id)),
                            uuids,
                        ),
                    )
                    row = await cur.fetchone()
                    return Decimal(
                        str(
                            row["total"]
                            if row is not None
                            else 0
                        )
                    )
        except Exception as exc:
            raise LearningRepositoryError(
                f"Entry AI cost read failed: {exc}"
            ) from exc

    async def save_trade_learning_outcome(
        self,
        outcome: dict[str, Any],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.trade_learning_outcomes (
                            closing_trade_id, agent_id,
                            symbol, position_episode_id,
                            entry_trade_ids,
                            exit_trade_ids,
                            entry_decision_ids,
                            exit_decision_ids,
                            opened_at, closed_at,
                            holding_minutes,
                            quantity_bought,
                            quantity_sold,
                            average_entry_price_usd,
                            average_exit_price_usd,
                            entry_cash_out_usd,
                            exit_cash_in_usd,
                            net_trade_pnl_usd,
                            net_return_pct,
                            raw_return_pct,
                            benchmark_return_pct,
                            excess_return_pct,
                            benchmark_start_price_usd,
                            benchmark_end_price_usd,
                            benchmark_start_at,
                            benchmark_end_at,
                            return_attribution_available,
                            return_attribution_version,
                            exchange_fee_usd,
                            slippage_cost_usd,
                            mfe_pct, mae_pct,
                            path_data_available, outcome,
                            entry_market_regime,
                            entry_strategy_snapshot,
                            entry_genome,
                            entry_strategy_version_id,
                            entry_genome_fingerprint,
                            exit_reason,
                            entry_ai_cost_usd,
                            ai_cost_scope,
                            economic_pnl_after_entry_ai_cost_usd
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s,
                            %s
                        )
                        on conflict (closing_trade_id)
                        do update set
                            position_episode_id =
                                excluded.position_episode_id,
                            net_trade_pnl_usd =
                                excluded.net_trade_pnl_usd,
                            net_return_pct =
                                excluded.net_return_pct,
                            raw_return_pct =
                                excluded.raw_return_pct,
                            benchmark_return_pct =
                                excluded.benchmark_return_pct,
                            excess_return_pct =
                                excluded.excess_return_pct,
                            benchmark_start_price_usd =
                                excluded.benchmark_start_price_usd,
                            benchmark_end_price_usd =
                                excluded.benchmark_end_price_usd,
                            benchmark_start_at =
                                excluded.benchmark_start_at,
                            benchmark_end_at =
                                excluded.benchmark_end_at,
                            return_attribution_available =
                                excluded.return_attribution_available,
                            return_attribution_version =
                                excluded.return_attribution_version,
                            mfe_pct = excluded.mfe_pct,
                            mae_pct = excluded.mae_pct,
                            path_data_available =
                                excluded.path_data_available,
                            outcome = excluded.outcome,
                            entry_market_regime =
                                excluded.entry_market_regime,
                            -- Original entry identity is immutable; later
                            -- recomputation may refresh economics, not provenance.
                            entry_strategy_snapshot =
                                public.trade_learning_outcomes.entry_strategy_snapshot,
                            entry_genome =
                                public.trade_learning_outcomes.entry_genome,
                            entry_strategy_version_id =
                                public.trade_learning_outcomes.entry_strategy_version_id,
                            entry_genome_fingerprint =
                                public.trade_learning_outcomes.entry_genome_fingerprint,
                            exit_reason =
                                excluded.exit_reason,
                            entry_ai_cost_usd =
                                excluded.entry_ai_cost_usd,
                            economic_pnl_after_entry_ai_cost_usd =
                                excluded.economic_pnl_after_entry_ai_cost_usd,
                            updated_at = now()
                        """,
                        (
                            outcome["closing_trade_id"],
                            outcome["agent_id"],
                            outcome["symbol"],
                            (
                                UUID(str(outcome["position_episode_id"]))
                                if outcome.get("position_episode_id")
                                else None
                            ),
                            [
                                UUID(value)
                                for value in outcome[
                                    "entry_trade_ids"
                                ]
                            ],
                            [
                                UUID(value)
                                for value in outcome[
                                    "exit_trade_ids"
                                ]
                            ],
                            [
                                UUID(value)
                                for value in outcome[
                                    "entry_decision_ids"
                                ]
                            ],
                            [
                                UUID(value)
                                for value in outcome[
                                    "exit_decision_ids"
                                ]
                            ],
                            outcome["opened_at"],
                            outcome["closed_at"],
                            outcome["holding_minutes"],
                            outcome["quantity_bought"],
                            outcome["quantity_sold"],
                            outcome[
                                "average_entry_price_usd"
                            ],
                            outcome[
                                "average_exit_price_usd"
                            ],
                            outcome["entry_cash_out_usd"],
                            outcome["exit_cash_in_usd"],
                            outcome["net_trade_pnl_usd"],
                            outcome["net_return_pct"],
                            outcome.get("raw_return_pct"),
                            outcome.get("benchmark_return_pct"),
                            outcome.get("excess_return_pct"),
                            outcome.get(
                                "benchmark_start_price_usd"
                            ),
                            outcome.get(
                                "benchmark_end_price_usd"
                            ),
                            outcome.get("benchmark_start_at"),
                            outcome.get("benchmark_end_at"),
                            bool(
                                outcome.get(
                                    "return_attribution_available"
                                )
                            ),
                            outcome.get(
                                "return_attribution_version"
                            ),
                            outcome["exchange_fee_usd"],
                            outcome["slippage_cost_usd"],
                            outcome["mfe_pct"],
                            outcome["mae_pct"],
                            outcome["path_data_available"],
                            outcome["outcome"],
                            Jsonb(
                                outcome.get(
                                    "entry_market_regime"
                                )
                                or {}
                            ),
                            Jsonb(
                                outcome.get(
                                    "entry_strategy_snapshot"
                                )
                                or {}
                            ),
                            Jsonb(
                                outcome.get(
                                    "entry_genome"
                                )
                                or {}
                            ),
                            (
                                UUID(
                                    str(
                                        outcome[
                                            "entry_strategy_version_id"
                                        ]
                                    )
                                )
                                if outcome.get(
                                    "entry_strategy_version_id"
                                )
                                else None
                            ),
                            outcome.get(
                                "entry_genome_fingerprint"
                            ),
                            outcome["exit_reason"],
                            outcome["entry_ai_cost_usd"],
                            outcome["ai_cost_scope"],
                            outcome[
                                "economic_pnl_after_entry_ai_cost_usd"
                            ],
                        ),
                    )
        except Exception as exc:
            raise LearningRepositoryError(
                f"Trade learning outcome write failed: {exc}"
            ) from exc


    async def get_pending_paper_venue_shadow_outcomes(
        self,
        *,
        venue: str,
        profile_version: str,
        liquidity_mode: str,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be at least 1")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            tlo.id as trade_learning_outcome_id,
                            tlo.symbol,
                            tlo.entry_ai_cost_usd,
                            tlo.entry_cash_out_usd
                                as actual_entry_cash_out_usd,
                            tlo.economic_pnl_after_entry_ai_cost_usd
                                as actual_economic_pnl_usd,
                            coalesce(
                                nullif(
                                    entry_decision.market_snapshot
                                        ->> 'source',
                                    ''
                                ),
                                'unknown'
                            ) as source_market_exchange,
                            entry_stats.entry_notional_usd,
                            case
                                when entry_stats.quantity > 0
                                 and (
                                    entry_stats.fill_notional_usd
                                    - entry_stats.slippage_cost_usd
                                 ) > 0
                                then (
                                    entry_stats.fill_notional_usd
                                    - entry_stats.slippage_cost_usd
                                ) / entry_stats.quantity
                                else null
                            end as market_entry_price_usd,
                            case
                                when exit_stats.quantity > 0
                                 and (
                                    exit_stats.fill_notional_usd
                                    + exit_stats.slippage_cost_usd
                                 ) > 0
                                then (
                                    exit_stats.fill_notional_usd
                                    + exit_stats.slippage_cost_usd
                                ) / exit_stats.quantity
                                else null
                            end as market_exit_price_usd
                        from public.trade_learning_outcomes tlo
                        left join lateral (
                            select ad.market_snapshot
                            from public.agent_decisions ad
                            where ad.id = any(tlo.entry_decision_ids)
                            order by ad.created_at asc, ad.id asc
                            limit 1
                        ) entry_decision on true
                        cross join lateral (
                            select
                                coalesce(
                                    sum(tr.quantity * tr.average_price),
                                    0
                                ) as fill_notional_usd,
                                case
                                    when coalesce(
                                        sum(tr.gross_notional_usd),
                                        0
                                    ) > 0
                                    then sum(tr.gross_notional_usd)
                                    else coalesce(
                                        sum(
                                            tr.quantity
                                            * tr.average_price
                                        ),
                                        0
                                    )
                                end as entry_notional_usd,
                                coalesce(
                                    sum(tr.slippage_cost_usd),
                                    0
                                ) as slippage_cost_usd,
                                coalesce(sum(tr.quantity), 0)
                                    as quantity
                            from public.trades tr
                            where tr.id = any(tlo.entry_trade_ids)
                        ) entry_stats
                        cross join lateral (
                            select
                                coalesce(
                                    sum(tr.quantity * tr.average_price),
                                    0
                                ) as fill_notional_usd,
                                coalesce(
                                    sum(tr.slippage_cost_usd),
                                    0
                                ) as slippage_cost_usd,
                                coalesce(sum(tr.quantity), 0)
                                    as quantity
                            from public.trades tr
                            where tr.id = any(tlo.exit_trade_ids)
                        ) exit_stats
                        where tlo.return_attribution_version =
                              'trade-outcome-attribution-v1'
                          and entry_stats.entry_notional_usd > 0
                          and entry_stats.quantity > 0
                          and exit_stats.quantity > 0
                          and not exists (
                              select 1
                              from public.paper_venue_shadow_outcomes pvs
                              where pvs.trade_learning_outcome_id = tlo.id
                                and pvs.venue = %s
                                and pvs.profile_version = %s
                                and pvs.liquidity_mode = %s
                          )
                        order by tlo.closed_at asc, tlo.id asc
                        limit %s
                        """,
                        (
                            venue,
                            profile_version,
                            liquidity_mode,
                            limit,
                        ),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningRepositoryError(
                "Pending PAPER venue shadow read failed: "
                f"{exc}"
            ) from exc

    async def save_paper_venue_shadow_outcome(
        self,
        outcome: dict[str, Any],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.paper_venue_shadow_outcomes (
                            trade_learning_outcome_id,
                            venue,
                            profile_version,
                            liquidity_mode,
                            source_market_exchange,
                            fee_bps,
                            slippage_bps,
                            market_entry_price_usd,
                            market_exit_price_usd,
                            entry_notional_usd,
                            simulated_entry_fill_price_usd,
                            simulated_exit_fill_price_usd,
                            simulated_entry_cash_out_usd,
                            simulated_exit_cash_in_usd,
                            simulated_net_pnl_usd,
                            simulated_net_return_pct,
                            entry_ai_cost_usd,
                            simulated_economic_pnl_usd,
                            simulated_economic_return_pct,
                            market_reference_return_pct,
                            simulated_total_friction_pct,
                            actual_economic_return_pct,
                            improvement_vs_actual_economic_pct,
                            provenance
                        )
                        values (
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s
                        )
                        on conflict (
                            trade_learning_outcome_id,
                            venue,
                            profile_version,
                            liquidity_mode
                        )
                        do nothing
                        """,
                        (
                            UUID(
                                str(
                                    outcome[
                                        "trade_learning_outcome_id"
                                    ]
                                )
                            ),
                            outcome["venue"],
                            outcome["profile_version"],
                            outcome["liquidity_mode"],
                            outcome["source_market_exchange"],
                            outcome["fee_bps"],
                            outcome["slippage_bps"],
                            outcome["market_entry_price_usd"],
                            outcome["market_exit_price_usd"],
                            outcome["entry_notional_usd"],
                            outcome[
                                "simulated_entry_fill_price_usd"
                            ],
                            outcome[
                                "simulated_exit_fill_price_usd"
                            ],
                            outcome[
                                "simulated_entry_cash_out_usd"
                            ],
                            outcome[
                                "simulated_exit_cash_in_usd"
                            ],
                            outcome["simulated_net_pnl_usd"],
                            outcome["simulated_net_return_pct"],
                            outcome["entry_ai_cost_usd"],
                            outcome[
                                "simulated_economic_pnl_usd"
                            ],
                            outcome[
                                "simulated_economic_return_pct"
                            ],
                            outcome[
                                "market_reference_return_pct"
                            ],
                            outcome[
                                "simulated_total_friction_pct"
                            ],
                            outcome[
                                "actual_economic_return_pct"
                            ],
                            outcome[
                                "improvement_vs_actual_economic_pct"
                            ],
                            Jsonb(outcome.get("provenance") or {}),
                        ),
                    )
        except Exception as exc:
            raise LearningRepositoryError(
                "PAPER venue shadow write failed: "
                f"{exc}"
            ) from exc

    async def get_paper_venue_shadow_summary(
        self,
        *,
        venue: str,
        profile_version: str,
        liquidity_mode: str,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            count(*)::integer as samples,
                            avg(market_reference_return_pct)
                                as mean_market_reference_return_pct,
                            avg(simulated_net_return_pct)
                                as mean_simulated_net_return_pct,
                            avg(simulated_economic_return_pct)
                                as mean_simulated_economic_return_pct,
                            avg(simulated_total_friction_pct)
                                as mean_simulated_total_friction_pct,
                            avg(actual_economic_return_pct)
                                as mean_actual_economic_return_pct,
                            avg(improvement_vs_actual_economic_pct)
                                as mean_improvement_vs_actual_economic_pct,
                            sum(
                                simulated_economic_pnl_usd
                            ) as total_simulated_economic_pnl_usd
                        from public.paper_venue_shadow_outcomes
                        where venue = %s
                          and profile_version = %s
                          and liquidity_mode = %s
                        """,
                        (
                            venue,
                            profile_version,
                            liquidity_mode,
                        ),
                    )
                    row = await cur.fetchone()
                    return dict(row or {})
        except Exception as exc:
            raise LearningRepositoryError(
                "PAPER venue shadow summary read failed: "
                f"{exc}"
            ) from exc


    async def get_pending_ai_outputs(
        self,
        *,
        horizon_minutes: int,
        now: datetime,
        limit: int,
    ) -> list[dict[str, Any]]:
        cutoff = now - timedelta(
            minutes=horizon_minutes
        )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            o.id as intelligence_output_id,
                            o.run_id as intelligence_run_id,
                            o.role,
                            o.provider,
                            o.model,
                            o.output,
                            o.estimated_cost_usd,
                            o.reused_cache,
                            o.created_at as output_created_at,
                            r.exchange,
                            r.symbols,
                            r.quant_context,
                            r.started_at as run_started_at
                        from public.intelligence_outputs o
                        join public.intelligence_runs r
                          on r.id = o.run_id
                        where r.status = 'completed'
                          and r.started_at <= %s
                          and (
                            (o.role = 'quant' and o.provider = 'deepseek')
                            or
                            (
                              o.role = 'macro'
                              and o.provider in ('kimi', 'anthropic')
                            )
                            or
                            (o.role = 'critic' and o.provider = 'anthropic')
                          )
                          and exists (
                            select 1
                            from unnest(r.symbols) as target(symbol)
                            where not exists (
                                select 1
                                from public.ai_shadow_outcomes s
                                where s.intelligence_output_id = o.id
                                  and s.symbol = target.symbol
                                  and s.horizon_minutes = %s
                            )
                          )
                        order by r.started_at desc, o.id desc
                        limit %s
                        """,
                        (
                            cutoff,
                            horizon_minutes,
                            limit,
                        ),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningRepositoryError(
                f"Pending AI shadow output read failed: {exc}"
            ) from exc

    async def save_ai_shadow_outcome(
        self,
        outcome: dict[str, Any],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.ai_shadow_outcomes (
                            intelligence_run_id,
                            intelligence_output_id,
                            role,
                            provider,
                            model,
                            symbol,
                            horizon_minutes,
                            prediction_at,
                            prediction_kind,
                            predicted_direction,
                            risk_signal,
                            prediction_confidence,
                            reference_price_usd,
                            horizon_at,
                            horizon_close_time,
                            horizon_close_price_usd,
                            forward_return_pct,
                            mfe_pct,
                            mae_pct,
                            future_direction,
                            correct,
                            scoring_rule,
                            estimated_cost_usd,
                            reused_cache,
                            prediction_snapshot
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        on conflict (
                            intelligence_output_id,
                            symbol,
                            horizon_minutes
                        )
                        do update set
                            horizon_close_time =
                                excluded.horizon_close_time,
                            horizon_close_price_usd =
                                excluded.horizon_close_price_usd,
                            forward_return_pct =
                                excluded.forward_return_pct,
                            mfe_pct = excluded.mfe_pct,
                            mae_pct = excluded.mae_pct,
                            future_direction =
                                excluded.future_direction,
                            correct = excluded.correct,
                            scoring_rule =
                                excluded.scoring_rule,
                            estimated_cost_usd =
                                excluded.estimated_cost_usd,
                            reused_cache =
                                excluded.reused_cache,
                            prediction_snapshot =
                                excluded.prediction_snapshot,
                            labeled_at = now()
                        """,
                        (
                            outcome["intelligence_run_id"],
                            outcome["intelligence_output_id"],
                            outcome["role"],
                            outcome["provider"],
                            outcome["model"],
                            outcome["symbol"],
                            outcome["horizon_minutes"],
                            outcome["prediction_at"],
                            outcome["prediction_kind"],
                            outcome["predicted_direction"],
                            outcome["risk_signal"],
                            outcome["prediction_confidence"],
                            outcome["reference_price_usd"],
                            outcome["horizon_at"],
                            outcome["horizon_close_time"],
                            outcome["horizon_close_price_usd"],
                            outcome["forward_return_pct"],
                            outcome["mfe_pct"],
                            outcome["mae_pct"],
                            outcome["future_direction"],
                            outcome["correct"],
                            outcome["scoring_rule"],
                            outcome["estimated_cost_usd"],
                            outcome["reused_cache"],
                            Jsonb(
                                outcome.get(
                                    "prediction_snapshot"
                                )
                                or {}
                            ),
                        ),
                    )
        except Exception as exc:
            raise LearningRepositoryError(
                f"AI shadow outcome write failed: {exc}"
            ) from exc

    async def get_ai_shadow_summary(
        self,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        with base as (
                            select *
                            from public.ai_shadow_outcomes
                        ),
                        metrics as (
                            select
                                role,
                                provider,
                                model,
                                horizon_minutes,
                                prediction_kind,
                                count(*) as samples,
                                count(*) filter (
                                    where correct is not null
                                ) as scored_samples,
                                count(*) filter (
                                    where reused_cache = false
                                ) as fresh_samples,
                                count(*) filter (
                                    where reused_cache = true
                                ) as reused_samples,
                                avg(
                                    case
                                        when correct is true then 1.0
                                        when correct is false then 0.0
                                        else null
                                    end
                                ) as accuracy,
                                avg(
                                    case
                                        when correct is true then 1.0
                                        when correct is false then 0.0
                                        else null
                                    end
                                ) filter (
                                    where reused_cache = false
                                ) as fresh_accuracy,
                                avg(
                                    case
                                        when correct is true then 1.0
                                        when correct is false then 0.0
                                        else null
                                    end
                                ) filter (
                                    where reused_cache = true
                                ) as reused_accuracy,
                                avg(forward_return_pct)
                                    as mean_forward_return_pct,
                                max(labeled_at)
                                    as latest_labeled_at,
                                count(*) filter (
                                    where future_direction = 'up'
                                ) as future_up_samples,
                                count(*) filter (
                                    where future_direction = 'flat'
                                ) as future_flat_samples,
                                count(*) filter (
                                    where future_direction = 'down'
                                ) as future_down_samples,
                                avg(
                                    case
                                        when future_direction = 'up'
                                            then 1.0
                                        else 0.0
                                    end
                                ) filter (
                                    where prediction_kind = 'directional'
                                ) as always_up_accuracy,
                                avg(
                                    case
                                        when future_direction = 'flat'
                                            then 1.0
                                        else 0.0
                                    end
                                ) filter (
                                    where prediction_kind = 'directional'
                                ) as always_flat_accuracy,
                                avg(
                                    case
                                        when future_direction = 'down'
                                            then 1.0
                                        else 0.0
                                    end
                                ) filter (
                                    where prediction_kind = 'directional'
                                ) as always_down_accuracy,
                                avg(
                                    case
                                        when forward_return_pct < 0
                                            then 1.0
                                        else 0.0
                                    end
                                ) filter (
                                    where prediction_kind = 'risk'
                                      and correct is not null
                                ) as always_avoid_long_accuracy,
                                avg(
                                    case
                                        when forward_return_pct >= 0
                                            then 1.0
                                        else 0.0
                                    end
                                ) filter (
                                    where prediction_kind = 'risk'
                                      and correct is not null
                                ) as always_clear_accuracy
                            from base
                            group by
                                role,
                                provider,
                                model,
                                horizon_minutes,
                                prediction_kind
                        ),
                        benchmarked as (
                            select
                                m.*,
                                case
                                    when prediction_kind = 'directional'
                                        then greatest(
                                            always_up_accuracy,
                                            always_flat_accuracy,
                                            always_down_accuracy
                                        )
                                    when prediction_kind = 'risk'
                                        then greatest(
                                            always_avoid_long_accuracy,
                                            always_clear_accuracy
                                        )
                                    else null
                                end as best_naive_accuracy,
                                case
                                    when prediction_kind = 'directional'
                                         and always_up_accuracy >= always_flat_accuracy
                                         and always_up_accuracy >= always_down_accuracy
                                        then 'always_up'
                                    when prediction_kind = 'directional'
                                         and always_flat_accuracy >= always_down_accuracy
                                        then 'always_flat'
                                    when prediction_kind = 'directional'
                                        then 'always_down'
                                    when prediction_kind = 'risk'
                                         and always_avoid_long_accuracy >= always_clear_accuracy
                                        then 'always_avoid_long'
                                    when prediction_kind = 'risk'
                                        then 'always_clear'
                                    else null
                                end as best_naive_strategy
                            from metrics m
                        ),
                        costs as (
                            select
                                role,
                                provider,
                                model,
                                horizon_minutes,
                                sum(estimated_cost_usd)
                                    as evaluated_call_cost_usd
                            from (
                                select distinct
                                    intelligence_output_id,
                                    role,
                                    provider,
                                    model,
                                    horizon_minutes,
                                    estimated_cost_usd
                                from base
                            ) deduped
                            group by
                                role,
                                provider,
                                model,
                                horizon_minutes
                        )
                        select
                            b.*,
                            case
                                when b.samples > 0
                                    then (
                                        b.scored_samples::numeric
                                        / b.samples::numeric
                                    )
                                else null
                            end as scoring_coverage,
                            case
                                when b.accuracy is not null
                                 and b.best_naive_accuracy is not null
                                    then 100 * (
                                        b.accuracy
                                        - b.best_naive_accuracy
                                    )
                                else null
                            end as edge_vs_best_naive_pp,
                            coalesce(
                                c.evaluated_call_cost_usd,
                                0
                            ) as evaluated_call_cost_usd
                        from benchmarked b
                        left join costs c
                          using (
                            role,
                            provider,
                            model,
                            horizon_minutes
                          )
                        order by
                            role,
                            horizon_minutes
                        """
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningRepositoryError(
                f"AI shadow summary read failed: {exc}"
            ) from exc


    async def get_pending_lifecycle_evidence(
        self,
        *,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            id,
                            closing_trade_id,
                            agent_id,
                            symbol,
                            entry_trade_ids,
                            opened_at,
                            closed_at,
                            economic_pnl_after_entry_ai_cost_usd,
                            net_trade_pnl_usd,
                            ai_cost_scope
                          from public.trade_learning_outcomes
                         where lifecycle_evidence_reliable = false
                           and lifecycle_evidence_block_reason =
                               'R_NOT_COMPUTED'
                         order by closed_at asc, id asc
                         limit %s
                        """,
                        (max(1, int(limit)),),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningRepositoryError(
                f"Lifecycle evidence read failed: {exc}"
            ) from exc

    async def get_lifecycle_entry_tranches(
        self,
        entry_trade_ids: list[str | UUID],
    ) -> list[dict[str, Any]]:
        if not entry_trade_ids:
            return []
        uuids = [
            UUID(str(value))
            for value in entry_trade_ids
        ]
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            t.id as trade_id,
                            t.decision_id,
                            t.quantity,
                            t.average_price,
                            r.approved as risk_approved,
                            r.approved_action as risk_approved_action,
                            r.stop_loss_price_usd,
                            r.snapshot as risk_snapshot
                          from public.trades t
                          left join public.risk_evaluations r
                            on r.decision_id = t.decision_id
                         where t.id = any(%s::uuid[])
                           and t.side = 'buy'
                           and t.market_type = 'SPOT'
                         order by
                            array_position(
                                %s::uuid[],
                                t.id
                            )
                        """,
                        (uuids, uuids),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningRepositoryError(
                f"Lifecycle entry-tranche read failed: {exc}"
            ) from exc

    async def save_lifecycle_r_evidence(
        self,
        *,
        outcome_id: str | UUID,
        evidence: dict[str, Any],
    ) -> None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.trade_learning_outcomes
                           set lifecycle_planned_risk_usd = %s,
                               lifecycle_pnl_usd = %s,
                               lifecycle_r = %s,
                               lifecycle_metric_version = %s,
                               lifecycle_evidence_reliable = %s,
                               lifecycle_evidence_block_reason = %s,
                               lifecycle_evidence_snapshot = %s,
                               updated_at = now()
                         where id = %s
                        """,
                        (
                            evidence.get(
                                "lifecycle_planned_risk_usd"
                            ),
                            evidence.get("lifecycle_pnl_usd"),
                            evidence.get("lifecycle_r"),
                            evidence.get(
                                "lifecycle_metric_version"
                            ),
                            bool(
                                evidence.get(
                                    "lifecycle_evidence_reliable"
                                )
                            ),
                            evidence.get(
                                "lifecycle_evidence_block_reason"
                            ),
                            Jsonb(
                                evidence.get(
                                    "lifecycle_evidence_snapshot"
                                )
                                or {}
                            ),
                            UUID(str(outcome_id)),
                        ),
                    )
        except Exception as exc:
            raise LearningRepositoryError(
                f"Lifecycle evidence write failed: {exc}"
            ) from exc
