from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class LearningAnalysisRepositoryError(RuntimeError):
    pass


class PostgresLearningAnalysisRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for learning analysis")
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
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def get_paper_analysis_targets(
        self,
    ) -> list[dict[str, Any]]:
        query = """
            select
                a.lineage,
                t.symbol,
                count(*) as sample_size,
                max(t.closed_at) as latest_closed_at
              from public.trade_learning_outcomes t
              join public.agents a
                on a.id = t.agent_id
             where nullif(trim(a.lineage), '') is not null
               and nullif(trim(t.symbol), '') is not null
             group by a.lineage, t.symbol
             order by a.lineage asc, t.symbol asc
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(query)
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Paper analysis target read failed: {exc}"
            ) from exc

    async def get_paper_observations(
        self,
        *,
        lineage: str | None = None,
        symbol: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["1 = 1"]
        params: list[Any] = []
        if lineage:
            clauses.append("a.lineage = %s")
            params.append(lineage)
        if symbol:
            clauses.append("t.symbol = %s")
            params.append(symbol)
        if start is not None:
            clauses.append("t.closed_at >= %s")
            params.append(start)
        if end is not None:
            clauses.append("t.closed_at < %s")
            params.append(end)

        query = f"""
            select
                t.id,
                t.closing_trade_id,
                t.agent_id,
                a.lineage,
                t.symbol,
                t.opened_at,
                t.closed_at,
                t.holding_minutes,
                t.average_entry_price_usd,
                t.average_exit_price_usd,
                t.entry_cash_out_usd,
                t.exit_cash_in_usd,
                t.net_trade_pnl_usd,
                t.net_return_pct,
                t.raw_return_pct,
                t.benchmark_return_pct,
                t.excess_return_pct,
                t.return_attribution_available,
                t.return_attribution_version,
                t.exchange_fee_usd,
                t.slippage_cost_usd,
                t.entry_ai_cost_usd,
                t.economic_pnl_after_entry_ai_cost_usd,
                cost.market_reference_return_pct,
                case
                  when cost.market_reference_return_pct is not null
                   and t.raw_return_pct is not null
                  then cost.market_reference_return_pct - t.raw_return_pct
                  else null
                end as slippage_drag_pct,
                case
                  when t.raw_return_pct is not null
                  then t.raw_return_pct - t.net_return_pct
                  else null
                end as fee_drag_pct,
                case
                  when t.entry_cash_out_usd > 0
                  then t.net_return_pct - (
                    t.economic_pnl_after_entry_ai_cost_usd
                    / t.entry_cash_out_usd * 100
                  )
                  else null
                end as ai_drag_pct,
                case
                  when t.entry_cash_out_usd > 0
                  then t.net_return_pct
                  else null
                end as economic_return_pct,
                case
                  when cost.market_reference_return_pct is not null
                   and t.entry_cash_out_usd > 0
                  then cost.market_reference_return_pct - t.net_return_pct
                  else null
                end as total_friction_pct,
                (
                  cost.market_reference_return_pct is not null
                  and t.raw_return_pct is not null
                  and t.entry_cash_out_usd > 0
                ) as cost_drag_attribution_available,
                case
                  when cost.market_reference_return_pct is not null
                   and t.raw_return_pct is not null
                   and t.entry_cash_out_usd > 0
                  then 'cost-drag-attribution-v1'
                  else null
                end as cost_drag_attribution_version,
                t.mfe_pct,
                t.mae_pct,
                t.path_data_available,
                t.outcome,
                t.exit_reason,
                t.entry_market_regime,
                t.entry_strategy_snapshot,
                t.entry_genome,
                t.entry_decision_ids,
                t.entry_genome_fingerprint,
                t.entry_strategy_version_id,
                d_entry.id as entry_decision_id,
                d_entry.action as entry_action,
                d_entry.created_at as entry_decision_at,
                d_entry.intelligence_run_id as entry_intelligence_run_id,
                d_entry.strategy_score as entry_strategy_score,
                d_entry.confidence as entry_confidence,
                d_entry.rationale_summary as entry_rationale_summary,
                d_entry.market_snapshot as entry_market_snapshot,
                d_entry.quant_context as entry_quant_context,
                d_exit.action as exit_action,
                d_exit.strategy_score as exit_strategy_score,
                d_exit.confidence as exit_confidence,
                d_exit.rationale_summary as exit_rationale_summary
              from public.trade_learning_outcomes t
              join public.agents a
                on a.id = t.agent_id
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
                      where tr.id = any(t.entry_trade_ids)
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
                      where tr.id = any(t.exit_trade_ids)
                    ) exit_stats
              ) cost on true
              left join lateral (
                    select ad.id, ad.action, ad.created_at,
                           ad.intelligence_run_id,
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
              left join lateral (
                    select ad.action, ad.strategy_score,
                           ad.confidence, ad.rationale_summary
                      from public.agent_decisions ad
                     where ad.id = any(t.exit_decision_ids)
                     order by ad.created_at desc, ad.id desc
                     limit 1
              ) d_exit on true
             where {" and ".join(clauses)}
             order by t.closed_at asc, t.id asc
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(query, tuple(params))
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Paper learning analysis read failed: {exc}"
            ) from exc

    async def get_paper_entry_decision_provenance(
        self,
        *,
        outcome_ids: list[Any],
    ) -> dict[str, list[dict[str, Any]]]:
        """Read exact original entry decisions for missing research provenance.

        Never use the current agent genome. LEFT JOIN deliberately preserves
        broken decision links so pure validation fails closed.
        """
        if not outcome_ids:
            return {}
        ids = [UUID(str(value)) for value in outcome_ids]
        query = """
            select
                t.id as outcome_id,
                links.decision_id as expected_decision_id,
                d.id as decision_id,
                d.agent_id as decision_agent_id,
                d.symbol as decision_symbol,
                d.action as decision_action,
                d.created_at as decision_at,
                d.strategy_snapshot as decision_strategy_snapshot,
                d.genome_fingerprint as decision_genome_fingerprint,
                d.strategy_version_id as decision_strategy_version_id
            from public.trade_learning_outcomes t
            join lateral unnest(t.entry_decision_ids)
                with ordinality as links(decision_id, ordinal)
                on true
            left join public.agent_decisions d
                on d.id = links.decision_id
            where t.id = any(%s::uuid[])
            order by t.id, links.ordinal
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(query, (ids,))
                    by_episode: dict[str, list[dict[str, Any]]] = {
                        str(id_): [] for id_ in ids
                    }
                    for row in await cur.fetchall():
                        record = dict(row)
                        by_episode[str(record.pop("outcome_id"))].append(record)
                    return by_episode
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"PAPER entry-decision provenance read failed: {exc}"
            ) from exc


    async def get_paper_parent_epoch_targets(
        self,
    ) -> list[dict[str, str]]:
        """Enrol future PAPER research before the first completed trade.

        Use the recent decision stream plus open PAPER positions. Never
        select by outcomes, profits, or closed-trade history.
        """
        query = """
            select distinct a.lineage, d.symbol
              from public.agent_decisions d
              join public.agents a on a.id = d.agent_id
             where a.execution_mode::text = 'paper'
               and d.created_at >= now() - interval '24 hours'
               and strpos(d.symbol, ':') = 0
               and nullif(trim(a.lineage), '') is not null
               and nullif(trim(d.symbol), '') is not null
            union
            select distinct a.lineage, p.symbol
              from public.paper_positions p
              join public.agents a on a.id = p.agent_id
             where a.execution_mode::text = 'paper'
               and p.quantity > 0
               and p.market_type = 'SPOT'
               and nullif(trim(a.lineage), '') is not null
               and nullif(trim(p.symbol), '') is not null
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(query)
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Prospective parent target read failed: {exc}"
            ) from exc

    async def get_latest_paper_parent_epoch(
        self, *, lineage: str, symbol: str,
    ) -> datetime | None:
        """Read the registered, immutable cohort boundary without creating one.

        Historical provenance audits must not set the first prospective
        enrollment timestamp or move any existing boundary.
        """
        query = """
            select started_at
              from public.paper_learning_parent_epochs
             where lineage = %s and symbol = %s
             order by id desc
             limit 1
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(query, (lineage, symbol))
                    row = await cur.fetchone()
                    return row["started_at"] if row is not None else None
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Read-only PAPER parent epoch lookup failed: {exc}"
            ) from exc

    async def get_or_create_paper_parent_epoch(
        self, *, lineage: str, symbol: str,
    ) -> datetime:
        """Return the latest DB-frozen prospective epoch, idempotently."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (f"paper-learning-parent:{lineage}:{symbol}",),
                    )
                    await cur.execute(
                        """
                        select started_at
                          from public.paper_learning_parent_epochs
                         where lineage = %s and symbol = %s
                         order by id desc
                         limit 1
                        """,
                        (lineage, symbol),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        await cur.execute(
                            """
                            insert into public.paper_learning_parent_epochs
                                (lineage, symbol)
                            values (%s, %s)
                            returning started_at
                            """,
                            (lineage, symbol),
                        )
                        row = await cur.fetchone()
                    if row is None:
                        raise LearningAnalysisRepositoryError(
                            "Prospective epoch was not persisted"
                        )
                    return row["started_at"]
        except LearningAnalysisRepositoryError:
            raise
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Prospective PAPER epoch read failed: {exc}"
            ) from exc

    async def advance_paper_parent_epoch_after_missing_buy(
        self, *, lineage: str, symbol: str, expected_started_at: datetime,
    ) -> tuple[datetime, bool]:
        """Rotate only after a verified structural BUY provenance incident.

        New epoch begins at DB clock time, strictly after the audit. Never
        move an existing boundary or reuse pre-incident outcomes.
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (f"paper-learning-parent:{lineage}:{symbol}",),
                    )
                    await cur.execute(
                        """
                        select started_at
                          from public.paper_learning_parent_epochs
                         where lineage = %s and symbol = %s
                         order by id desc limit 1
                        """,
                        (lineage, symbol),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        raise LearningAnalysisRepositoryError(
                            "Prospective parent epoch is missing"
                        )
                    if row["started_at"] != expected_started_at:
                        return row["started_at"], False
                    await cur.execute(
                        """
                        insert into public.paper_learning_parent_epochs
                            (lineage, symbol, reason)
                        values (%s, %s, 'missing_buy_provenance')
                        returning started_at
                        """,
                        (lineage, symbol),
                    )
                    rotated = await cur.fetchone()
                    return rotated["started_at"], True
        except LearningAnalysisRepositoryError:
            raise
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Prospective PAPER epoch renewal failed: {exc}"
            ) from exc

    async def get_paper_parent_epoch_coverage(
        self, *, lineage: str, symbol: str, started_at: datetime,
    ) -> dict[str, int]:
        """Cross-check closed episodes, BUY decisions and paper fills.

        Independent of learning outcomes and their win/loss labels.
        Missing links fail closed instead of silently reducing the cohort.
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            count(*)::integer as closed_episodes,
                            count(*) filter (
                                where t.id is null
                            )::integer as missing_outcomes,
                            count(*) filter (
                                where t.id is not null and (
                                    t.agent_id is distinct from pe.agent_id
                                    or t.symbol is distinct from pe.symbol
                                )
                            )::integer as mismatched_outcomes
                        from public.position_episodes pe
                        join public.agents a on a.id = pe.agent_id
                        left join public.trade_learning_outcomes t
                            on t.position_episode_id = pe.id
                        where a.lineage = %s and pe.symbol = %s
                          and pe.market_type = 'SPOT'
                          and pe.opened_at >= %s
                          and pe.closed_at is not null
                        """,
                        (lineage, symbol, started_at),
                    )
                    episode = dict(await cur.fetchone())
                    await cur.execute(
                        """
                        select count(*) filter (
                            where coalesce(
                                d.strategy_snapshot->'agent_genome',
                                '{}'::jsonb
                            ) = '{}'::jsonb
                            or nullif(d.genome_fingerprint, '') is null
                        )::integer as buy_missing_provenance
                        from public.agent_decisions d
                        join public.agents a on a.id = d.agent_id
                        where a.lineage = %s and d.symbol = %s
                          and d.created_at >= %s
                          and d.action::text = 'buy'
                        """,
                        (lineage, symbol, started_at),
                    )
                    decisions = dict(await cur.fetchone())
                    await cur.execute(
                        """
                        select count(*)::integer as unlinked_fills
                        from public.trades tr
                        join public.agents a on a.id = tr.agent_id
                        where a.lineage = %s and tr.symbol = %s
                          and tr.created_at >= %s
                          and tr.execution_mode::text = 'paper'
                          and tr.simulated = true
                          and tr.market_type = 'SPOT'
                          and (
                              tr.position_episode_id is null
                              or not exists (
                                  select 1 from public.position_episodes pe
                                   where pe.id = tr.position_episode_id
                                     and pe.agent_id = tr.agent_id
                                     and pe.symbol = tr.symbol
                              )
                          )
                        """,
                        (lineage, symbol, started_at),
                    )
                    fills = dict(await cur.fetchone())
                    return {k: int(v or 0) for k, v in {
                        **episode, **decisions, **fills,
                    }.items()}
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Prospective PAPER coverage audit failed: {exc}"
            ) from exc

    async def get_paper_analysis_run_by_dataset(
        self,
        *,
        lineage: str,
        symbol: str,
        analyzer_version: str,
        analysis_policy_version: str,
        feature_registry_version: str,
        dataset_fingerprint: str,
    ) -> str | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select id
                          from public.learning_analysis_runs
                         where data_source = 'paper'
                           and lineage = %s
                           and symbol = %s
                           and analyzer_version = %s
                           and analysis_policy_version = %s
                           and feature_registry_version = %s
                           and dataset_fingerprint = %s
                         limit 1
                        """,
                        (
                            lineage,
                            symbol,
                            analyzer_version,
                            analysis_policy_version,
                            feature_registry_version,
                            dataset_fingerprint,
                        ),
                    )
                    row = await cur.fetchone()
                    return (
                        str(row["id"])
                        if row is not None
                        else None
                    )
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Paper analysis identity lookup failed: {exc}"
            ) from exc

    async def get_runtime_recall_outcomes(
        self,
        *,
        lineage: str,
        symbol: str,
        before: datetime,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 500:
            raise ValueError(
                "runtime recall limit must be between 1 and 500"
            )
        query = """
            select
                t.id,
                t.agent_id,
                a.lineage,
                t.symbol,
                t.closed_at,
                t.net_return_pct,
                t.net_trade_pnl_usd,
                t.economic_pnl_after_entry_ai_cost_usd,
                t.mfe_pct,
                t.mae_pct,
                t.outcome,
                t.entry_market_regime,
                t.entry_strategy_version_id,
                t.entry_genome_fingerprint
              from public.trade_learning_outcomes t
              join public.agents a
                on a.id = t.agent_id
             where a.lineage = %s
               and t.symbol = %s
               and t.closed_at < %s
             order by t.closed_at desc, t.id desc
             limit %s
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        query,
                        (
                            lineage,
                            symbol,
                            before,
                            limit,
                        ),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Runtime experience recall read failed: {exc}"
            ) from exc

    async def get_signal_history(
        self,
        *,
        agent_id: UUID | str,
        symbol: str,
        end: datetime,
    ) -> list[dict[str, Any]]:
        query = """
            select id, action, confidence, strategy_score,
                   strategy_snapshot, created_at
              from public.agent_decisions
             where agent_id = %s
               and symbol = %s
               and created_at <= %s
             order by created_at asc, id asc
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        query,
                        (agent_id, symbol, end),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Entry signal history read failed: {exc}"
            ) from exc

    async def get_research_analysis_run_id(
        self,
        *,
        research_experiment_id: UUID,
        analyzer_version: str,
        analysis_policy_version: str,
        feature_registry_version: str,
    ) -> str | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select id
                          from public.learning_analysis_runs
                         where research_experiment_id = %s
                           and analyzer_version = %s
                           and analysis_policy_version = %s
                           and feature_registry_version = %s
                         limit 1
                        """,
                        (
                            research_experiment_id,
                            analyzer_version,
                            analysis_policy_version,
                            feature_registry_version,
                        ),
                    )
                    row = await cur.fetchone()
                    return (
                        str(row["id"])
                        if row is not None
                        else None
                    )
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                "Learning analysis identity lookup failed: "
                f"{exc}"
            ) from exc

    @staticmethod
    def _with_result_summary(row: dict[str, Any]) -> dict[str, Any]:
        result = dict(row)
        payload = result.get("result_json") or {}
        if not isinstance(payload, dict):
            payload = {}
        for key in (
            "winner_count",
            "loser_count",
            "flat_count",
            "windows_observed",
        ):
            try:
                result[key] = int(payload.get(key) or 0)
            except (TypeError, ValueError):
                result[key] = 0
        return result

    async def get_analysis_runs(
        self,
        *,
        lineage: str | None = None,
        symbol: str | None = None,
        data_source: str | None = None,
        evidence_quality: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses = ["1 = 1"]
        params: list[Any] = []
        if lineage:
            clauses.append("r.lineage = %s")
            params.append(lineage)
        if symbol:
            clauses.append("r.symbol = %s")
            params.append(symbol)
        if data_source:
            clauses.append("r.data_source = %s")
            params.append(data_source)
        if evidence_quality:
            clauses.append("r.evidence_quality = %s")
            params.append(evidence_quality)
        params.append(limit)

        query = f"""
            select
                r.*,
                e.name as research_experiment_name,
                e.status as research_experiment_status,
                e.evaluation_start as research_evaluation_start,
                e.evaluation_end as research_evaluation_end
              from public.learning_analysis_runs r
              left join public.research_experiments e
                on e.id = r.research_experiment_id
             where {" and ".join(clauses)}
             order by r.created_at desc, r.id desc
             limit %s
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(query, tuple(params))
                    return [
                        self._with_result_summary(dict(row))
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Learning analysis list read failed: {exc}"
            ) from exc

    async def get_analysis_run(
        self,
        *,
        run_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            r.*,
                            e.name as research_experiment_name,
                            e.status as research_experiment_status,
                            e.evaluation_start as research_evaluation_start,
                            e.evaluation_end as research_evaluation_end
                          from public.learning_analysis_runs r
                          left join public.research_experiments e
                            on e.id = r.research_experiment_id
                         where r.id = %s
                         limit 1
                        """,
                        (run_id,),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None
                    return self._with_result_summary(dict(row))
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Learning analysis detail read failed: {exc}"
            ) from exc

    async def get_analysis_findings(
        self,
        *,
        run_id: UUID,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                            id,
                            run_id,
                            feature_name,
                            status,
                            winner_samples,
                            loser_samples,
                            winner_mean,
                            loser_mean,
                            effect_size,
                            direction,
                            direction_consistency,
                            partitions_observed,
                            result_json
                          from public.learning_analysis_findings
                         where run_id = %s
                         order by id asc
                        """,
                        (run_id,),
                    )
                    return [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Learning analysis findings read failed: {exc}"
            ) from exc

    async def save_analysis_run_with_status(
        self,
        *,
        result: dict[str, Any],
        config_snapshot: dict[str, Any] | None = None,
        research_experiment_id: UUID | None = None,
        dataset_fingerprint: str | None = None,
    ) -> tuple[str, bool]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.learning_analysis_runs (
                            analyzer_version,
                            analysis_policy_version,
                            feature_registry_version,
                            strategy_version,
                            data_source,
                            lineage,
                            symbol,
                            observation_start,
                            observation_end,
                            sample_size,
                            features_tested,
                            comparisons_performed,
                            multiple_comparisons_method,
                            evidence_quality,
                            dataset_fingerprint,
                            config_snapshot,
                            result_json,
                            research_experiment_id
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s
                        )
                        on conflict do nothing
                        returning id
                        """,
                        (
                            result["analyzer_version"],
                            result["analysis_policy_version"],
                            result["feature_registry_version"],
                            result["strategy_version"],
                            result["data_source"],
                            result.get("lineage"),
                            result.get("symbol"),
                            result.get("observation_start"),
                            result.get("observation_end"),
                            result["sample_size"],
                            result["features_tested"],
                            result["comparisons_performed"],
                            result["multiple_comparisons_method"],
                            result["evidence_quality"],
                            dataset_fingerprint,
                            Jsonb(config_snapshot or {}),
                            Jsonb(result),
                            research_experiment_id,
                        ),
                    )
                    row = await cur.fetchone()
                    created = row is not None

                    if row is None:
                        if research_experiment_id is not None:
                            await cur.execute(
                                """
                                select id
                                  from public.learning_analysis_runs
                                 where research_experiment_id = %s
                                   and analyzer_version = %s
                                   and analysis_policy_version = %s
                                   and feature_registry_version = %s
                                 limit 1
                                """,
                                (
                                    research_experiment_id,
                                    result["analyzer_version"],
                                    result["analysis_policy_version"],
                                    result["feature_registry_version"],
                                ),
                            )
                        elif dataset_fingerprint is not None:
                            await cur.execute(
                                """
                                select id
                                  from public.learning_analysis_runs
                                 where data_source = %s
                                   and analyzer_version = %s
                                   and analysis_policy_version = %s
                                   and feature_registry_version = %s
                                   and coalesce(lineage, '') = coalesce(%s, '')
                                   and coalesce(symbol, '') = coalesce(%s, '')
                                   and dataset_fingerprint = %s
                                 limit 1
                                """,
                                (
                                    result["data_source"],
                                    result["analyzer_version"],
                                    result["analysis_policy_version"],
                                    result["feature_registry_version"],
                                    result.get("lineage"),
                                    result.get("symbol"),
                                    dataset_fingerprint,
                                ),
                            )
                        else:
                            raise LearningAnalysisRepositoryError(
                                "Learning analysis insert returned no id"
                            )
                        row = await cur.fetchone()
                        if row is None:
                            raise LearningAnalysisRepositoryError(
                                "Idempotent learning analysis insert "
                                "found no existing run"
                            )

                    run_id = str(row["id"])

                    if created:
                        for finding in (
                            result.get("feature_findings") or []
                        ):
                            await cur.execute(
                                """
                                insert into public.learning_analysis_findings (
                                    run_id,
                                    feature_name,
                                    status,
                                    winner_samples,
                                    loser_samples,
                                    winner_mean,
                                    loser_mean,
                                    effect_size,
                                    direction,
                                    direction_consistency,
                                    partitions_observed,
                                    result_json
                                )
                                values (
                                    %s, %s, %s, %s, %s, %s,
                                    %s, %s, %s, %s, %s, %s
                                )
                                """,
                                (
                                    UUID(run_id),
                                    finding["feature"],
                                    finding["status"],
                                    finding["winner_samples"],
                                    finding["loser_samples"],
                                    finding.get("winner_mean"),
                                    finding.get("loser_mean"),
                                    finding.get("effect_size"),
                                    finding.get("direction"),
                                    finding.get(
                                        "direction_consistency"
                                    ),
                                    finding.get(
                                        "partitions_observed", 0
                                    ),
                                    Jsonb(finding),
                                ),
                            )
                    return run_id, created
        except LearningAnalysisRepositoryError:
            raise
        except Exception as exc:
            raise LearningAnalysisRepositoryError(
                f"Learning analysis write failed: {exc}"
            ) from exc

    async def save_analysis_run(
        self,
        *,
        result: dict[str, Any],
        config_snapshot: dict[str, Any] | None = None,
        research_experiment_id: UUID | None = None,
        dataset_fingerprint: str | None = None,
    ) -> str:
        run_id, _ = await self.save_analysis_run_with_status(
            result=result,
            config_snapshot=config_snapshot,
            research_experiment_id=research_experiment_id,
            dataset_fingerprint=dataset_fingerprint,
        )
        return run_id
