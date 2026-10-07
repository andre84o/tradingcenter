from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.services.decision_provenance import (
    build_decision_provenance,
)


class DecisionProvenanceRepositoryError(RuntimeError):
    pass


class PostgresDecisionProvenanceRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for decision provenance"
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

    async def get_decision_provenance(
        self,
        *,
        decision_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          d.id,
                          d.agent_id,
                          a.agent_number,
                          a.lineage,
                          d.symbol,
                          d.action,
                          d.confidence,
                          d.strategy_score,
                          d.rationale_summary,
                          d.market_snapshot,
                          d.strategy_snapshot,
                          d.strategy_version_id,
                          d.genome_fingerprint,
                          d.intelligence_run_id,
                          d.created_at,
                          ir.status as intelligence_status,
                          ir.started_at as intelligence_started_at,
                          ir.completed_at as intelligence_completed_at,
                          ir.total_ai_cost_usd
                            as intelligence_total_ai_cost_usd,
                          ir.quant_snapshot_ids
                            as intelligence_quant_snapshot_ids,
                          ir.quant_context
                            as intelligence_quant_context,
                          mis.id as market_intelligence_snapshot_id,
                          mis.schema_version
                            as market_intelligence_snapshot_schema_version,
                          mis.snapshot_fingerprint
                            as market_intelligence_snapshot_fingerprint,
                          mis.observed_at
                            as market_intelligence_snapshot_observed_at,
                          mis.available_at
                            as market_intelligence_snapshot_available_at,
                          mis.source_manifest
                            as market_intelligence_snapshot_source_manifest,
                          sv.version as strategy_version,
                          sv.strategy_type,
                          sv.source_candidate_id,
                          sv.source_learning_analysis_run_id,
                          sv.provenance
                            as strategy_version_provenance
                        from public.agent_decisions d
                        join public.agents a
                          on a.id = d.agent_id
                        left join public.intelligence_runs ir
                          on ir.id = d.intelligence_run_id
                        left join public.intelligence_market_intelligence_snapshots imis
                          on imis.intelligence_run_id = ir.id
                        left join public.market_intelligence_snapshots mis
                          on mis.id = imis.snapshot_id
                        left join public.strategy_versions sv
                          on sv.id = d.strategy_version_id
                        where d.id = %s
                        """,
                        (decision_id,),
                    )
                    decision_row = await cur.fetchone()
                    if decision_row is None:
                        return None
                    decision = dict(decision_row)

                    outputs: list[dict[str, Any]] = []
                    if decision.get("intelligence_run_id"):
                        await cur.execute(
                            """
                            select
                              role,
                              provider,
                              model,
                              output,
                              source_urls,
                              estimated_cost_usd,
                              reused_cache,
                              created_at
                            from public.intelligence_outputs
                            where run_id = %s
                            order by created_at asc, id asc
                            """,
                            (decision["intelligence_run_id"],),
                        )
                        outputs = [
                            dict(row)
                            for row in await cur.fetchall()
                        ]

                    await cur.execute(
                        """
                        select
                          approved,
                          requested_action,
                          approved_action,
                          reason,
                          requested_notional_usd,
                          approved_notional_usd,
                          stop_loss_price_usd,
                          take_profit_price_usd,
                          snapshot,
                          created_at
                        from public.risk_evaluations
                        where decision_id = %s
                        limit 1
                        """,
                        (decision_id,),
                    )
                    risk_row = await cur.fetchone()
                    risk = (
                        dict(risk_row)
                        if risk_row is not None
                        else None
                    )

                    await cur.execute(
                        """
                        select
                          t.id,
                          t.side,
                          t.symbol,
                          t.quantity,
                          t.average_price,
                          t.gross_notional_usd,
                          t.realized_pnl_usd,
                          t.exchange_fee_usd,
                          t.slippage_cost_usd,
                          t.execution_mode,
                          t.simulated,
                          t.position_episode_id,
                          t.market_observation_id,
                          t.execution_order_id,
                          t.execution_fill_id,
                          eo.client_order_id,
                          eo.exchange_order_id,
                          eo.status as execution_order_status,
                          ef.exchange_trade_id,
                          ef.market_observation_id
                            as fill_market_observation_id,
                          t.created_at
                        from public.trades t
                        left join public.execution_orders eo
                          on eo.id = t.execution_order_id
                        left join public.execution_fills ef
                          on ef.id = t.execution_fill_id
                        where t.decision_id = %s
                        order by t.created_at asc, t.id asc
                        """,
                        (decision_id,),
                    )
                    trades = [
                        dict(row)
                        for row in await cur.fetchall()
                    ]

                    order_ids = [
                        row["execution_order_id"]
                        for row in trades
                        if row.get("execution_order_id") is not None
                    ]
                    execution_order_events: list[dict[str, Any]] = []
                    execution_order_aggregates: list[dict[str, Any]] = []
                    if order_ids:
                        await cur.execute(
                            """
                            select
                              id,
                              event_sequence,
                              order_id,
                              status,
                              source,
                              source_event_id,
                              details,
                              occurred_at,
                              created_at
                            from public.execution_order_events
                            where order_id = any(%s::uuid[])
                            order by event_sequence asc, id asc
                            """,
                            (order_ids,),
                        )
                        execution_order_events = [
                            dict(row)
                            for row in await cur.fetchall()
                        ]

                        await cur.execute(
                            """
                            select
                              order_id,
                              decision_id,
                              agent_id,
                              position_episode_id,
                              exchange,
                              symbol,
                              side,
                              execution_mode,
                              simulated,
                              status,
                              requested_quantity,
                              filled_quantity,
                              remaining_quantity,
                              average_fill_price_usd,
                              fill_count,
                              first_fill_at,
                              latest_fill_at,
                              created_at,
                              updated_at
                            from public.execution_order_aggregates
                            where order_id = any(%s::uuid[])
                            order by created_at asc, order_id asc
                            """,
                            (order_ids,),
                        )
                        execution_order_aggregates = [
                            dict(row)
                            for row in await cur.fetchall()
                        ]

                    await cur.execute(
                        """
                        select
                          id,
                          closing_trade_id,
                          symbol,
                          opened_at,
                          closed_at,
                          holding_minutes,
                          net_trade_pnl_usd,
                          net_return_pct,
                          raw_return_pct,
                          benchmark_return_pct,
                          excess_return_pct,
                          exchange_fee_usd,
                          slippage_cost_usd,
                          entry_ai_cost_usd,
                          economic_pnl_after_entry_ai_cost_usd,
                          mfe_pct,
                          mae_pct,
                          outcome,
                          exit_reason,
                          entry_strategy_version_id,
                          entry_genome_fingerprint
                        from public.trade_learning_outcomes
                        where %s = any(entry_decision_ids)
                           or %s = any(exit_decision_ids)
                        order by closed_at asc, id asc
                        """,
                        (decision_id, decision_id),
                    )
                    outcomes = [
                        dict(row)
                        for row in await cur.fetchall()
                    ]

                    knowledge_items: list[dict[str, Any]] = []
                    knowledge_relations: list[dict[str, Any]] = []
                    source_analysis_id = decision.get(
                        "source_learning_analysis_run_id"
                    )
                    if source_analysis_id is not None:
                        await cur.execute(
                            """
                            select
                              id,
                              knowledge_type,
                              subject_key,
                              evidence_state,
                              evidence_type,
                              effect_direction,
                              evidence_quality,
                              sample_size,
                              metrics,
                              source_kind,
                              source_id,
                              created_at
                            from public.knowledge_items
                            where source_kind = 'learning_analysis'
                              and source_id = %s
                            order by created_at asc, id asc
                            """,
                            (str(source_analysis_id),),
                        )
                        knowledge_items = [
                            dict(row)
                            for row in await cur.fetchall()
                        ]
                        ids = [
                            row["id"] for row in knowledge_items
                        ]
                        if ids:
                            await cur.execute(
                                """
                                select
                                  id,
                                  source_knowledge_id,
                                  target_knowledge_id,
                                  relation_type,
                                  basis,
                                  created_at
                                from public.knowledge_relations
                                where source_knowledge_id = any(%s::uuid[])
                                   or target_knowledge_id = any(%s::uuid[])
                                order by created_at asc, id asc
                                """,
                                (ids, ids),
                            )
                            knowledge_relations = [
                                dict(row)
                                for row in await cur.fetchall()
                            ]

                    await cur.execute(
                        """
                        select
                          x.experiment_id,
                          e.experiment_key,
                          e.name,
                          x.variant_key,
                          x.exposed_at,
                          x.context_snapshot
                        from public.paper_experiment_exposures x
                        join public.paper_experiments e
                          on e.id = x.experiment_id
                        where x.decision_id = %s
                        order by x.exposed_at asc, x.id asc
                        """,
                        (decision_id,),
                    )
                    experiment_exposures = [
                        dict(row)
                        for row in await cur.fetchall()
                    ]

            return build_decision_provenance(
                decision=decision,
                intelligence_outputs=outputs,
                risk_evaluation=risk,
                trades=trades,
                outcomes=outcomes,
                knowledge_items=knowledge_items,
                execution_order_events=execution_order_events,
                execution_order_aggregates=execution_order_aggregates,
                knowledge_relations=knowledge_relations,
                experiment_exposures=experiment_exposures,
            )
        except Exception as exc:
            raise DecisionProvenanceRepositoryError(
                f"decision provenance read failed: {exc}"
            ) from exc

    async def get_analysis_provenance(
        self,
        *,
        run_id: UUID,
        limit: int = 25,
    ) -> dict[str, Any] | None:
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          id,
                          data_source,
                          lineage,
                          symbol,
                          observation_start,
                          observation_end,
                          sample_size,
                          evidence_quality,
                          created_at
                        from public.learning_analysis_runs
                        where id = %s
                        """,
                        (run_id,),
                    )
                    analysis = await cur.fetchone()
                    if analysis is None:
                        return None

                    await cur.execute(
                        """
                        select
                          id,
                          lineage,
                          version,
                          strategy_type,
                          source_candidate_id,
                          source_learning_analysis_run_id,
                          created_at
                        from public.strategy_versions
                        where source_learning_analysis_run_id = %s
                        order by created_at asc, id asc
                        """,
                        (run_id,),
                    )
                    strategy_versions = [
                        dict(row)
                        for row in await cur.fetchall()
                    ]

                    strategy_ids = [
                        row["id"] for row in strategy_versions
                    ]
                    decision_ids: list[UUID] = []
                    if strategy_ids:
                        await cur.execute(
                            """
                            select id
                            from public.agent_decisions
                            where strategy_version_id = any(%s::uuid[])
                            order by created_at desc, id desc
                            limit %s
                            """,
                            (strategy_ids, limit),
                        )
                        decision_ids = [
                            row["id"]
                            for row in await cur.fetchall()
                        ]

                    if (
                        not decision_ids
                        and str(analysis["data_source"]) == "paper"
                    ):
                        clauses = [
                            "cardinality(t.entry_decision_ids) > 0"
                        ]
                        params: list[Any] = []
                        if analysis.get("lineage"):
                            clauses.append("a.lineage = %s")
                            params.append(analysis["lineage"])
                        if analysis.get("symbol"):
                            clauses.append("t.symbol = %s")
                            params.append(analysis["symbol"])
                        if analysis.get("observation_start"):
                            clauses.append("t.closed_at >= %s")
                            params.append(
                                analysis["observation_start"]
                            )
                        if analysis.get("observation_end"):
                            clauses.append("t.closed_at <= %s")
                            params.append(
                                analysis["observation_end"]
                            )
                        params.append(limit)
                        await cur.execute(
                            f"""
                            select t.entry_decision_ids[1] as id
                            from public.trade_learning_outcomes t
                            join public.agents a
                              on a.id = t.agent_id
                            where {" and ".join(clauses)}
                            order by t.closed_at desc, t.id desc
                            limit %s
                            """,
                            tuple(params),
                        )
                        decision_ids = [
                            row["id"]
                            for row in await cur.fetchall()
                            if row.get("id") is not None
                        ]

            chains: list[dict[str, Any]] = []
            for decision_id in decision_ids:
                chain = await self.get_decision_provenance(
                    decision_id=decision_id
                )
                if chain is not None:
                    chains.append(chain)

            return {
                "analysis": dict(analysis),
                "strategy_versions": strategy_versions,
                "decision_chains": chains,
                "semantics": {
                    "knowledge_to_strategy": (
                        "direct only when Strategy Version references "
                        "this learning analysis and Knowledge items share "
                        "source_kind=learning_analysis/source_id=run_id"
                    ),
                    "knowledge_to_runtime_ai": "not_recorded",
                    "experience_recall_to_decision": (
                        "exact outcome IDs persisted in decision "
                        "strategy_snapshot; observational only"
                    ),
                    "runtime_ai_to_decision": "foreign-key linked",
                    "decision_to_trade": "foreign-key linked",
                    "execution_order_lifecycle": (
                        "append-only execution_order_events plus derived "
                        "execution_order_aggregates from canonical fills"
                    ),
                    "decision_to_outcome": (
                        "entry/exit decision arrays on trade learning outcome"
                    ),
                },
            }
        except DecisionProvenanceRepositoryError:
            raise
        except Exception as exc:
            raise DecisionProvenanceRepositoryError(
                f"analysis provenance read failed: {exc}"
            ) from exc
