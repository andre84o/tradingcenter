from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row


class KnowledgeForwardRepositoryError(RuntimeError):
    pass


class PostgresKnowledgeForwardRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for forward knowledge"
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

    async def get_paper_trade_outcomes(
        self,
        *,
        lineage: str,
        symbol: str,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          tlo.id,
                          tlo.closing_trade_id,
                          tlo.agent_id,
                          coalesce(
                            nullif(
                              tlo.entry_genome->>'lineage',
                              ''
                            ),
                            a.lineage
                          ) as lineage,
                          tlo.symbol,
                          tlo.opened_at,
                          tlo.closed_at,
                          tlo.holding_minutes,
                          tlo.net_trade_pnl_usd,
                          tlo.net_return_pct,
                          tlo.raw_return_pct,
                          tlo.benchmark_return_pct,
                          tlo.excess_return_pct,
                          tlo.return_attribution_available,
                          tlo.return_attribution_version,
                          tlo.exchange_fee_usd,
                          tlo.slippage_cost_usd,
                          cost.market_reference_return_pct,
                          case
                            when cost.market_reference_return_pct is not null
                             and tlo.raw_return_pct is not null
                            then (
                              cost.market_reference_return_pct
                              - tlo.raw_return_pct
                            )
                            else null
                          end as slippage_drag_pct,
                          case
                            when tlo.raw_return_pct is not null
                            then tlo.raw_return_pct - tlo.net_return_pct
                            else null
                          end as fee_drag_pct,
                          case
                            when tlo.entry_cash_out_usd > 0
                            then tlo.net_return_pct - (
                              tlo.economic_pnl_after_entry_ai_cost_usd
                              / tlo.entry_cash_out_usd * 100
                            )
                            else null
                          end as ai_drag_pct,
                          case
                            when tlo.entry_cash_out_usd > 0
                            then (
                              tlo.economic_pnl_after_entry_ai_cost_usd
                              / tlo.entry_cash_out_usd * 100
                            )
                            else null
                          end as economic_return_pct,
                          case
                            when cost.market_reference_return_pct is not null
                             and tlo.entry_cash_out_usd > 0
                            then cost.market_reference_return_pct - (
                              tlo.economic_pnl_after_entry_ai_cost_usd
                              / tlo.entry_cash_out_usd * 100
                            )
                            else null
                          end as total_friction_pct,
                          (
                            cost.market_reference_return_pct is not null
                            and tlo.raw_return_pct is not null
                            and tlo.entry_cash_out_usd > 0
                          ) as cost_drag_attribution_available,
                          case
                            when cost.market_reference_return_pct is not null
                             and tlo.raw_return_pct is not null
                             and tlo.entry_cash_out_usd > 0
                            then 'cost-drag-attribution-v1'
                            else null
                          end as cost_drag_attribution_version,
                          tlo.mfe_pct,
                          tlo.mae_pct,
                          tlo.outcome,
                          tlo.entry_market_regime,
                          tlo.entry_genome,
                          tlo.entry_strategy_version_id,
                          sv.version as entry_strategy_version,
                          tlo.entry_genome_fingerprint,
                          tlo.exit_reason,
                          tlo.entry_ai_cost_usd,
                          tlo.ai_cost_scope,
                          tlo.economic_pnl_after_entry_ai_cost_usd,
                          tlo.lifecycle_r,
                          tlo.lifecycle_metric_version,
                          tlo.lifecycle_evidence_reliable,
                          tlo.lifecycle_evidence_block_reason,
                          tlo.updated_at
                        from public.trade_learning_outcomes tlo
                        join public.agents a
                          on a.id = tlo.agent_id
                        left join public.strategy_versions sv
                          on sv.id = tlo.entry_strategy_version_id
                        left join lateral (
                          select
                            case
                              when entry_stats.quantity > 0
                               and exit_stats.quantity > 0
                               and (
                                 entry_stats.fill_notional_usd
                                 - entry_stats.slippage_cost_usd
                               ) > 0
                              then (
                                (
                                  (
                                    (
                                      exit_stats.fill_notional_usd
                                      + exit_stats.slippage_cost_usd
                                    ) / exit_stats.quantity
                                  )
                                  /
                                  (
                                    (
                                      entry_stats.fill_notional_usd
                                      - entry_stats.slippage_cost_usd
                                    ) / entry_stats.quantity
                                  )
                                  - 1
                                ) * 100
                              )
                              else null
                            end as market_reference_return_pct
                          from (
                            select
                              coalesce(
                                sum(tr.quantity * tr.average_price),
                                0
                              ) as fill_notional_usd,
                              coalesce(
                                sum(tr.slippage_cost_usd),
                                0
                              ) as slippage_cost_usd,
                              coalesce(sum(tr.quantity), 0) as quantity
                            from public.trades tr
                            where tr.id = any(tlo.entry_trade_ids)
                          ) entry_stats
                          cross join (
                            select
                              coalesce(
                                sum(tr.quantity * tr.average_price),
                                0
                              ) as fill_notional_usd,
                              coalesce(
                                sum(tr.slippage_cost_usd),
                                0
                              ) as slippage_cost_usd,
                              coalesce(sum(tr.quantity), 0) as quantity
                            from public.trades tr
                            where tr.id = any(tlo.exit_trade_ids)
                          ) exit_stats
                        ) cost on true
                        where coalesce(
                                nullif(
                                  tlo.entry_genome->>'lineage',
                                  ''
                                ),
                                a.lineage
                              ) = %s
                          and tlo.symbol = %s
                        order by
                          tlo.closed_at asc,
                          tlo.id asc
                        """,
                        (lineage, symbol),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise KnowledgeForwardRepositoryError(
                f"PAPER trade knowledge read failed: {exc}"
            ) from exc

    async def get_pending_paper_trade_projection_keys(
        self,
        *,
        projector_version: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if not str(projector_version or "").strip():
            raise ValueError("projector_version is required")
        if limit < 1:
            raise ValueError("limit must be at least 1")

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        with source_groups as (
                          select
                            coalesce(
                              nullif(
                                tlo.entry_genome->>'lineage',
                                ''
                              ),
                              a.lineage
                            ) as lineage,
                            tlo.symbol,
                            max(tlo.updated_at) as source_updated_at
                          from public.trade_learning_outcomes tlo
                          join public.agents a
                            on a.id = tlo.agent_id
                          group by 1, 2
                        )
                        select
                          source_groups.lineage,
                          source_groups.symbol,
                          source_groups.source_updated_at,
                          latest.completed_at
                            as latest_projection_completed_at
                        from source_groups
                        left join lateral (
                          select completed_at
                          from public.knowledge_projection_runs
                          where projector_name = 'paper-trade-forward'
                            and projector_version = %s
                            and source_kind = 'paper_trade_snapshot'
                            and source_id = (
                              'paper-trades:'
                              || source_groups.lineage
                              || ':'
                              || source_groups.symbol
                            )
                            and status = 'completed'
                          order by completed_at desc, id desc
                          limit 1
                        ) latest on true
                        where latest.completed_at is null
                           or source_groups.source_updated_at
                              > latest.completed_at
                        order by
                          source_groups.source_updated_at asc,
                          source_groups.lineage asc,
                          source_groups.symbol asc
                        limit %s
                        """,
                        (projector_version, limit),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise KnowledgeForwardRepositoryError(
                "Pending PAPER trade knowledge lookup failed: "
                f"{exc}"
            ) from exc

    async def get_shadow_result(
        self,
        *,
        result_id: int,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          pr.*,
                          psr.challenger_id,
                          psr.execution_authority,
                          psr.config_snapshot as shadow_config_snapshot,
                          psr.provenance as shadow_run_provenance,
                          psr.champion_strategy_version_id,
                          psr.challenger_strategy_version_id,
                          csv.lineage as challenger_lineage,
                          csv.version as challenger_strategy_version,
                          csv.strategy_type as challenger_strategy_type,
                          psv.lineage as champion_lineage,
                          psv.version as champion_strategy_version,
                          psv.strategy_type as champion_strategy_type,
                          coalesce(obs.observation_count, 0)::integer
                            as observation_count,
                          coalesce(obs.symbols, '{}'::text[])
                            as symbols
                        from public.paper_shadow_results pr
                        join public.paper_shadow_runs psr
                          on psr.id = pr.paper_shadow_run_id
                        join public.strategy_versions csv
                          on csv.id =
                             psr.challenger_strategy_version_id
                        join public.strategy_versions psv
                          on psv.id =
                             psr.champion_strategy_version_id
                        left join lateral (
                          select
                            count(*)::integer as observation_count,
                            array_agg(
                              distinct pso.symbol
                              order by pso.symbol
                            ) as symbols
                          from public.paper_shadow_observations pso
                          where pso.paper_shadow_run_id =
                                psr.id
                        ) obs on true
                        where pr.id = %s
                        limit 1
                        """,
                        (int(result_id),),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise KnowledgeForwardRepositoryError(
                f"PAPER Shadow knowledge read failed: {exc}"
            ) from exc
