"""Read-only evidence collection for the Agent Strategy Advisor.

Each evidence source is read independently. A failing source is recorded
as unavailable so the report degrades to INCOMPLETE instead of silently
presenting partial evidence as a clean bill of health.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.backtest_fees import paper_spot_fee
from app.ai.budget import AIBudgetGuard
from app.config import Settings
from app.services.knowledge_bank import (
    canonical_fingerprint,
    to_json_compatible,
)
from app.services.champion_health_repository import (
    PostgresChampionHealthRepository,
)
from app.services.clock import utc_now
from app.services.autonomous_strategy_evolution import (
    AUTONOMOUS_EVOLUTION_VERSION,
)
from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
)
from app.services.component_reachability_audit import (
    build_component_reachability_audit,
)
from app.services.monitoring import _freshness
from app.services.repository_factory import create_intelligence_repository
from app.services.strategy_registry import (
    WEIGHTED_SIGNAL_V1,
    get_strategy_definition,
)
from app.services.worker_health import (
    configured_worker_units,
    read_systemd_worker,
)


MAX_OUTCOME_ROWS = 5000
MAX_AGENTS = 200
DEFAULT_INACTIVITY_WINDOW_DAYS = 90
MAX_INACTIVITY_WINDOW_DAYS = 120
HYPOTHESIS_OUTCOME_LIMIT = 300
MAX_MISSED_ROWS = 30000
RESEARCH_RECOMMENDATION_LIMIT = 5
PROMOTION_DECISION_LIMIT = 20
LEARNING_BACKLOG_GRACE = timedelta(hours=1)

SETTINGS_FLAGS = (
    "advisor_ai_enabled",
    "advisor_validation_queue_enabled",
    "advisor_auto_hypothesis_enabled",
    "advisor_followup_enabled",
    "learning_enabled",
    "learning_auto_paper_analysis_enabled",
    "learning_auto_strategy_evolution_enabled",
    "research_learning_enabled",
    "research_isolated_runner_enabled",
    "research_auto_parameter_evolution_enabled",
    "research_auto_challenger_enabled",
    "paper_shadow_enabled",
    "paper_promotion_gate_enabled",
    "paper_champion_activation_enabled",
    "paper_champion_execution_enabled",
    "paper_automatic_rollback_enabled",
    "paper_champion_health_halt_enabled",
    "paper_experiment_runtime_enabled",
    "python_chief_trader_enabled",
    "realtime_execution_enabled",
    "market_event_feeds_enabled",
    "market_intel_snapshot_enabled",
    "deepseek_quant_enabled",
    "claude_macro_enabled",
    "claude_critic_enabled",
    "openai_synthesis_enabled",
)

_REACHABILITY_KEYS = (
    "classification",
    "classification_by_symbol",
    "blocking_gate_by_symbol",
    "blocking_components",
    "buy_reachable",
    "reachability_status",
    "max_reachable_buy_score",
    "threshold_margin",
    "current_state_max_score",
    "required_macro_state",
    "denominator_weight",
    "contributing_weight",
    "unavailable_weight",
    "required_component_gate",
    "score_normalization_policy",
)

NORMALIZATION_POLICIES = (
    SCORE_NORMALIZATION_LEGACY_V1,
    SCORE_NORMALIZATION_ACTIVE_V2,
)


class AgentAdvisorRepositoryError(RuntimeError):
    pass


def _settings_snapshot(settings: Settings) -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        flag: bool(getattr(settings, flag, False))
        for flag in SETTINGS_FLAGS
    }
    fee = paper_spot_fee(settings)
    snapshot["paper_fee_bps"] = str(fee.fee_bps)
    snapshot["paper_fee_source"] = fee.source
    snapshot["paper_slippage_bps"] = str(settings.paper_slippage_bps)
    snapshot["execution_mode"] = str(
        getattr(settings.execution_mode, "value", settings.execution_mode)
    )
    return snapshot


def _audit_row(
    *,
    settings: Settings,
    intelligence_run: dict[str, Any],
    genome: dict[str, Any],
    lineage: Any,
) -> dict[str, Any] | None:
    try:
        audit = build_component_reachability_audit(
            settings=settings,
            intelligence_run=intelligence_run,
            genomes=[{**genome, "lineage": lineage}],
        )
    except Exception:
        return None
    rows = audit.get("genomes") or []
    if not rows:
        return None
    return {key: rows[0].get(key) for key in _REACHABILITY_KEYS}


def _agent_reachability(
    *,
    settings: Settings,
    intelligence_run: dict[str, Any],
    agent: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Return (live-policy reachability, per-policy comparison rows).

    The live genome is audited under its own normalization policy and, for
    the comparison, under both ``legacy-retained-v1`` and
    ``active-contributors-v2``. Only weighted-signal genomes have a score
    model to audit; research-only strategy types return (None, {}).
    """

    genome = agent.get("genome")
    if not isinstance(genome, dict):
        return None, {}
    try:
        definition = get_strategy_definition(genome)
    except Exception:
        return None, {}
    if definition.strategy_type != WEIGHTED_SIGNAL_V1.strategy_type:
        return None, {}
    live = _audit_row(
        settings=settings,
        intelligence_run=intelligence_run,
        genome=genome,
        lineage=agent.get("lineage"),
    )
    comparison = {
        policy: _audit_row(
            settings=settings,
            intelligence_run=intelligence_run,
            genome={**genome, "score_normalization_policy": policy},
            lineage=agent.get("lineage"),
        )
        for policy in NORMALIZATION_POLICIES
    }
    return live, {
        "legacy_retained_v1": comparison[SCORE_NORMALIZATION_LEGACY_V1],
        "active_contributors_v2": comparison[SCORE_NORMALIZATION_ACTIVE_V2],
    }


class PostgresAgentAdvisorRepository:
    def __init__(self, *, settings: Settings) -> None:
        if not settings.database_url:
            raise ValueError("DATABASE_URL is required for the advisor")
        self.settings = settings
        self.database_url = settings.database_url

    async def _connect(self) -> AsyncConnection:
        # Autocommit keeps every read independent, so one failing source
        # cannot abort a shared transaction for the others.
        return await AsyncConnection.connect(
            self.database_url,
            row_factory=dict_row,
            autocommit=True,
        )

    async def collect_evidence(
        self,
        *,
        decision_hours: int = 24,
        outcome_days: int = 30,
        inactivity_window_days: int | None = None,
    ) -> dict[str, Any]:
        if not 1 <= decision_hours <= 168:
            raise ValueError("decision_hours must be between 1 and 168")
        if not 1 <= outcome_days <= 180:
            raise ValueError("outcome_days must be between 1 and 180")
        if inactivity_window_days is None:
            inactivity_window_days = int(
                getattr(self.settings, "advisor_inactivity_window_days", DEFAULT_INACTIVITY_WINDOW_DAYS)
                or DEFAULT_INACTIVITY_WINDOW_DAYS
            )
        if not 14 <= inactivity_window_days <= MAX_INACTIVITY_WINDOW_DAYS:
            raise ValueError(
                f"inactivity_window_days must be between 14 and {MAX_INACTIVITY_WINDOW_DAYS}"
            )

        settings = self.settings
        now = utc_now()
        decision_since = now - timedelta(hours=decision_hours)
        outcome_since = now - timedelta(days=outcome_days)
        inactivity_since = now - timedelta(days=inactivity_window_days)
        sections: dict[str, dict[str, Any]] = {}
        evidence: dict[str, Any] = {
            "generated_at": now,
            "window": {
                "decision_hours": decision_hours,
                "outcome_days": outcome_days,
                "decision_since": decision_since,
                "outcome_since": outcome_since,
                "inactivity_window_days": inactivity_window_days,
                "inactivity_since": inactivity_since,
            },
            "settings": _settings_snapshot(settings),
            "sections": sections,
        }

        async def section(
            name: str,
            load: Callable[[], Awaitable[Any]],
        ) -> Any:
            try:
                value = await load()
            except Exception as exc:
                sections[name] = {
                    "available": False,
                    "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                }
                return None
            sections[name] = {"available": True, "error": None}
            return value

        evidence["workers"] = await section("workers", self._workers)
        evidence["ai_budget"] = await section("ai_budget", self._ai_budget)
        intelligence_run = await section(
            "intelligence",
            self._latest_intelligence_run,
        )
        if intelligence_run is None and sections["intelligence"]["available"]:
            sections["intelligence"] = {
                "available": False,
                "error": "no_completed_intelligence_run",
            }

        try:
            conn = await self._connect()
        except Exception as exc:
            raise AgentAdvisorRepositoryError(
                f"Advisor database unavailable: {type(exc).__name__}"
            ) from exc
        try:
            agents = await section(
                "agents",
                lambda: self._agents(conn),
            ) or []
            for agent in agents:
                genome = agent.get("genome")
                agent["genome_fingerprint"] = (
                    canonical_fingerprint(genome)
                    if isinstance(genome, dict) and genome
                    else None
                )
            agent_ids = [agent["id"] for agent in agents]

            evidence["risk_reasons"] = await section(
                "risk_evaluations",
                lambda: self._risk_reasons(conn, agent_ids, decision_since),
            )
            evidence["probation_rejections"] = await section(
                "probation_rejections",
                lambda: self._probation_rejections(conn, agent_ids, decision_since),
            )
            evidence["open_positions"] = await section(
                "open_positions",
                lambda: self._open_positions(conn, agent_ids),
            )
            evidence["decision_stats"] = await section(
                "decisions",
                lambda: self._decision_stats(conn, agent_ids, decision_since),
            )
            evidence["execution_path"] = await section(
                "executions",
                lambda: self._execution_path(conn, agent_ids, decision_since, now),
            )
            evidence["decision_scores"] = await section(
                "decision_scores",
                lambda: self._decision_score_buckets(conn, agent_ids, decision_since),
            )
            evidence["validation_runs"] = await section(
                "validation_runs",
                lambda: self._validation_runs(conn),
            )
            evidence["hypothesis_outcomes"] = await section(
                "hypothesis_outcomes",
                lambda: self._hypothesis_outcomes(conn),
            )
            evidence["inactivity_periods"] = await section(
                "inactivity_periods",
                lambda: self._inactivity_periods(conn, agent_ids, inactivity_since),
            )
            evidence["inactivity_analyses"] = await section(
                "inactivity_analyses",
                lambda: self._latest_inactivity_analyses(conn),
            )
            evidence["missed_opportunities"] = await section(
                "missed_opportunities",
                lambda: self._missed_opportunities(conn, agent_ids, inactivity_since),
            )
            evidence["cold_normalization_candidates"] = await section(
                "cold_normalization_candidates",
                lambda: self._cold_normalization_candidates(
                    conn, agent_ids, inactivity_since
                ),
            )
            autonomy_runs = await section(
                "autonomy_runs",
                lambda: self._latest_autonomy_runs(conn, limit=1),
            )
            evidence["autonomy_last_run"] = (autonomy_runs or [None])[0]
            evidence["outcomes"] = await section(
                "outcomes",
                lambda: self._outcomes(conn, agent_ids, outcome_since),
            ) or []
            evidence["learning_backlog"] = await section(
                "learning_backlog",
                lambda: self._learning_backlog(conn, outcome_since, now),
            )
            evidence["learning_analyses"] = await section(
                "learning_analyses",
                lambda: self._learning_analyses(conn),
            )
            evidence["challenger_states"] = await section(
                "challengers",
                lambda: self._challenger_states(conn),
            )
            evidence["promotion_decisions"] = await section(
                "promotion_gate",
                lambda: self._promotion_decisions(conn),
            )
            evidence["research_recommendations"] = await section(
                "research_recommendations",
                lambda: self._research_recommendations(conn),
            )
            evidence["schema_checks"] = await section(
                "schema_checks",
                lambda: self._schema_checks(conn),
            )
            quant_at = await section(
                "quant_freshness",
                lambda: self._latest_quant_at(conn),
            )
            decision_at = await section(
                "decision_freshness",
                lambda: self._latest_decision_at(conn, agent_ids),
            )
        finally:
            await conn.close()

        evidence["champion_health"] = await section(
            "champion_health",
            PostgresChampionHealthRepository(
                database_url=self.database_url
            ).get_current_health,
        )

        components = None
        if isinstance(intelligence_run, dict):
            try:
                components = build_component_reachability_audit(
                    settings=settings,
                    intelligence_run=intelligence_run,
                    genomes=[],
                ).get("components")
            except Exception as exc:
                sections["reachability"] = {
                    "available": False,
                    "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                }
        for agent in agents:
            genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
            agent["entry_threshold"] = genome.get("entry_threshold")
            agent["min_confidence"] = genome.get("min_confidence")
            agent["stop_loss_pct"] = genome.get("stop_loss_pct")
            agent["take_profit_rr"] = genome.get("take_profit_rr")
            agent["exit_threshold"] = genome.get("exit_threshold")
            agent["cooldown_minutes"] = genome.get("cooldown_minutes")
            if isinstance(intelligence_run, dict):
                live, comparison = _agent_reachability(
                    settings=settings,
                    intelligence_run=intelligence_run,
                    agent=agent,
                )
            else:
                live, comparison = None, {}
            agent["reachability"] = live
            agent["normalization_comparison"] = comparison
        evidence["agents"] = agents
        evidence["components"] = components

        freshness: dict[str, Any] = {}
        if "quant_freshness" in sections and sections["quant_freshness"]["available"]:
            freshness["quant"] = _freshness(
                timestamp=quant_at,
                now=now,
                healthy_seconds=max(180, int(settings.quant_poll_seconds) * 3),
            )
        if isinstance(intelligence_run, dict):
            freshness["intelligence"] = _freshness(
                timestamp=intelligence_run.get("completed_at"),
                now=now,
                healthy_seconds=max(
                    1800,
                    int(settings.intelligence_poll_seconds) * 2,
                ),
            )
        if agent_ids and sections.get("decision_freshness", {}).get("available"):
            freshness["colony_decisions"] = _freshness(
                timestamp=decision_at,
                now=now,
                healthy_seconds=max(
                    1800,
                    int(settings.intelligence_poll_seconds) * 2,
                ),
            )
        evidence["freshness"] = freshness
        # Research strategies' CVaR, liquidity stress and decision-time
        # regime evidence (development blocks only). Read from the
        # Test-Robot queue; not a report section, so an unreadable queue
        # never makes the PAPER diagnosis incomplete.
        evidence["research_strategy_analyses"] = self._research_strategy_analyses()
        return evidence

    # -- non-database sources ------------------------------------------------

    def _research_strategy_analyses(self) -> dict[str, Any]:
        from app.services.research_queue import Queue
        from app.services.research_validation_batches import (
            research_strategy_profiles,
        )

        try:
            payload = Queue(self.settings.research_orchestrator_queue_path).load()
            return {
                "available": True,
                **research_strategy_profiles(payload, settings=self.settings),
            }
        except Exception as exc:  # noqa: BLE001 - advisory context only
            return {
                "available": False,
                "reason": f"{type(exc).__name__}: {str(exc)[:200]}",
                "profiles": [],
                "rankings": [],
            }

    async def _workers(self) -> list[dict[str, Any]]:
        units = configured_worker_units(self.settings)
        return list(
            await asyncio.gather(*(read_systemd_worker(unit) for unit in units))
        )

    async def _ai_budget(self) -> dict[str, Any]:
        guard = AIBudgetGuard(self.settings)
        budget = await guard.snapshot()
        providers = await guard.provider_snapshots()
        return {
            "blocked_reason": budget.exceeded_reason(),
            "provider_hard_blocks": [
                {
                    "provider": item.provider,
                    "reason": item.hard_exceeded_reason(),
                }
                for item in providers
                if item.hard_exceeded_reason()
            ],
        }

    async def _latest_intelligence_run(self) -> dict[str, Any] | None:
        repository = create_intelligence_repository(self.settings)
        return await repository.get_latest_completed_run()

    # -- AI synthesis cache ----------------------------------------------------

    async def get_ai_synthesis(
        self,
        *,
        semantic_fingerprint: str,
    ) -> dict[str, Any] | None:
        try:
            conn = await self._connect()
        except Exception as exc:
            raise AgentAdvisorRepositoryError(
                f"Advisor database unavailable: {type(exc).__name__}"
            ) from exc
        try:
            rows = await self._fetchall(
                conn,
                """
                select id, advisor_version, synthesis_version,
                       semantic_fingerprint, report_fingerprint, provider,
                       model, input_tokens, output_tokens, estimated_cost_usd,
                       synthesis, validation, created_at
                from public.agent_advisor_ai_syntheses
                where semantic_fingerprint = %s
                order by created_at desc, id desc
                limit 1
                """,
                (semantic_fingerprint,),
            )
        finally:
            await conn.close()
        return rows[0] if rows else None

    async def get_latest_ai_synthesis(self) -> dict[str, Any] | None:
        """Newest stored synthesis regardless of fingerprint.

        The dashboard shows it as stale when its fingerprint no longer
        matches the current report instead of showing nothing.
        """

        try:
            conn = await self._connect()
        except Exception as exc:
            raise AgentAdvisorRepositoryError(
                f"Advisor database unavailable: {type(exc).__name__}"
            ) from exc
        try:
            rows = await self._fetchall(
                conn,
                """
                select id, advisor_version, synthesis_version,
                       semantic_fingerprint, report_fingerprint, provider,
                       model, input_tokens, output_tokens, estimated_cost_usd,
                       synthesis, validation, created_at
                from public.agent_advisor_ai_syntheses
                order by created_at desc, id desc
                limit 1
                """,
                (),
            )
        finally:
            await conn.close()
        return rows[0] if rows else None

    async def latest_ai_synthesis_at(self) -> datetime | None:
        """When the newest synthesis (any fingerprint) was created.

        Used by the automatic daily synthesis as a persisted spend cap that
        survives worker restarts.
        """

        try:
            conn = await self._connect()
        except Exception as exc:
            raise AgentAdvisorRepositoryError(
                f"Advisor database unavailable: {type(exc).__name__}"
            ) from exc
        try:
            rows = await self._fetchall(
                conn,
                """
                select created_at
                from public.agent_advisor_ai_syntheses
                order by created_at desc, id desc
                limit 1
                """,
                (),
            )
        finally:
            await conn.close()
        if not rows:
            return None
        value = rows[0].get("created_at")
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return None

    async def save_ai_synthesis(
        self,
        *,
        advisor_version: str,
        synthesis_version: str,
        semantic_fingerprint: str,
        report_fingerprint: str,
        result: Any,
        synthesis: dict[str, Any],
        validation: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            conn = await self._connect()
        except Exception as exc:
            raise AgentAdvisorRepositoryError(
                f"Advisor database unavailable: {type(exc).__name__}"
            ) from exc
        try:
            rows = await self._fetchall(
                conn,
                """
                insert into public.agent_advisor_ai_syntheses (
                  advisor_version, synthesis_version, semantic_fingerprint,
                  report_fingerprint, provider, model, input_tokens,
                  output_tokens, estimated_cost_usd, synthesis, validation
                )
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                on conflict (synthesis_version, semantic_fingerprint)
                do update set
                  advisor_version = excluded.advisor_version,
                  report_fingerprint = excluded.report_fingerprint,
                  provider = excluded.provider,
                  model = excluded.model,
                  input_tokens = excluded.input_tokens,
                  output_tokens = excluded.output_tokens,
                  estimated_cost_usd = excluded.estimated_cost_usd,
                  synthesis = excluded.synthesis,
                  validation = excluded.validation,
                  created_at = now()
                returning id, advisor_version, synthesis_version,
                          semantic_fingerprint, report_fingerprint, provider,
                          model, input_tokens, output_tokens,
                          estimated_cost_usd, synthesis, validation, created_at
                """,
                (
                    advisor_version,
                    synthesis_version,
                    semantic_fingerprint,
                    report_fingerprint,
                    result.provider,
                    result.model,
                    int(result.input_tokens),
                    int(result.output_tokens),
                    result.estimated_cost_usd,
                    Jsonb(to_json_compatible(synthesis)),
                    Jsonb(to_json_compatible(validation)),
                ),
            )
        finally:
            await conn.close()
        if not rows:
            raise AgentAdvisorRepositoryError("AI synthesis was not persisted")
        return rows[0]

    async def record_ai_usage(self, *, result: Any, purpose: str) -> None:
        try:
            conn = await self._connect()
        except Exception as exc:
            raise AgentAdvisorRepositoryError(
                f"Advisor database unavailable: {type(exc).__name__}"
            ) from exc
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.ai_usage (
                      provider, model, input_tokens, output_tokens,
                      cached_tokens, cost_usd, purpose
                    )
                    values (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        result.provider,
                        result.model,
                        int(result.input_tokens),
                        int(result.output_tokens),
                        int(result.cached_tokens),
                        result.estimated_cost_usd,
                        purpose,
                    ),
                )
        finally:
            await conn.close()

    # -- database sources ----------------------------------------------------

    async def _fetchall(
        self,
        conn: AsyncConnection,
        query: str,
        params: tuple[Any, ...] = (),
    ) -> list[dict[str, Any]]:
        async with conn.cursor() as cur:
            await cur.execute(query, params)
            return [dict(row) for row in await cur.fetchall()]

    async def _agents(self, conn: AsyncConnection) -> list[dict[str, Any]]:
        return await self._fetchall(
            conn,
            """
            select
              a.id,
              a.agent_number,
              a.lineage,
              a.generation,
              a.status::text as status,
              a.lifecycle_state,
              a.execution_halted,
              a.execution_halt_reason,
              a.execution_role,
              a.strategy_version_id,
              a.birth_capital_usd,
              a.net_equity_usd,
              a.peak_net_equity_usd,
              a.genome
            from public.agents a
            where a.execution_mode = 'paper'
              and a.status <> 'dead'
              and coalesce(a.lifecycle_state, 'ACTIVE') <> 'DEAD'
            order by a.agent_number nulls last, a.born_at, a.id
            limit %s
            """,
            (MAX_AGENTS,),
        )

    async def _risk_reasons(
        self,
        conn: AsyncConnection,
        agent_ids: list[Any],
        since: Any,
    ) -> list[dict[str, Any]]:
        if not agent_ids:
            return []
        return await self._fetchall(
            conn,
            """
            select
              re.agent_id,
              re.symbol,
              re.requested_action::text as requested_action,
              re.approved,
              re.reason,
              d.genome_fingerprint,
              d.strategy_version_id,
              count(*)::int as n,
              max(re.created_at) as last_at
            from public.risk_evaluations re
            join public.agent_decisions d on d.id = re.decision_id
            where re.agent_id = any(%s::uuid[])
              and re.created_at >= %s
            group by 1, 2, 3, 4, 5, 6, 7
            """,
            (agent_ids, since),
        )

    async def _probation_rejections(
        self,
        conn: AsyncConnection,
        agent_ids: list[Any],
        since: Any,
    ) -> list[dict[str, Any]]:
        """Latest per-agent/symbol recovery-size denial, with original identity."""
        if not agent_ids:
            return []
        return await self._fetchall(
            conn,
            """
            select distinct on (re.agent_id, re.symbol)
              re.agent_id, re.symbol, re.created_at,
              re.snapshot, d.genome_fingerprint, d.strategy_version_id
            from public.risk_evaluations re
            join public.agent_decisions d on d.id = re.decision_id
            where re.agent_id = any(%s::uuid[])
              and re.created_at >= %s
              and re.requested_action = 'buy'
              and re.approved = false
              and re.reason = 'risk_policy_below_min_notional'
            order by re.agent_id, re.symbol, re.created_at desc
            """,
            (agent_ids, since),
        )

    async def _open_positions(
        self,
        conn: AsyncConnection,
        agent_ids: list[Any],
    ) -> list[dict[str, Any]]:
        """All open PAPER positions, including their existing protective expiry."""
        if not agent_ids:
            return []
        return await self._fetchall(
            conn,
            """
            select agent_id, symbol, quantity, max_exit_at
            from public.paper_positions
            where agent_id = any(%s::uuid[])
              and quantity > 0
              and market_type = 'SPOT'
            """,
            (agent_ids,),
        )

    async def _decision_stats(
        self,
        conn: AsyncConnection,
        agent_ids: list[Any],
        since: Any,
    ) -> list[dict[str, Any]]:
        if not agent_ids:
            return []
        return await self._fetchall(
            conn,
            """
            select
              d.agent_id,
              d.symbol,
              d.genome_fingerprint,
              d.strategy_version_id,
              count(*)::int as decisions,
              count(*) filter (where d.action = 'buy')::int as buy_signals,
              max(d.strategy_score) as max_score,
              percentile_cont(0.9) within group (
                order by d.strategy_score
              ) as p90_score,
              count(*) filter (
                where d.strategy_snapshot->>'critic_veto_applied' = 'true'
              )::int as critic_vetoes,
              count(*) filter (
                where d.strategy_snapshot->>'higher_timeframe_veto_applied'
                  = 'true'
              )::int as higher_timeframe_vetoes,
              count(*) filter (
                where d.strategy_snapshot->>'required_component_veto_applied'
                  = 'true'
              )::int as required_component_vetoes
            from public.agent_decisions d
            where d.agent_id = any(%s::uuid[])
              and d.created_at >= %s
            group by 1, 2, 3, 4
            """,
            (agent_ids, since),
        )


    async def _decision_score_buckets(
        self,
        conn: AsyncConnection,
        agent_ids: list[Any],
        since: Any,
    ) -> list[dict[str, Any]]:
        """Lower-bound 0.01 score buckets: never round up across a threshold."""
        if not agent_ids:
            return []
        return await self._fetchall(
            conn,
            """
            select
              d.agent_id,
              d.genome_fingerprint,
              d.strategy_version_id,
              floor(d.strategy_score::numeric * 100) / 100 as score,
              count(*)::int as n
            from public.agent_decisions d
            where d.agent_id = any(%s::uuid[])
              and d.created_at >= %s
              and d.strategy_score is not null
            group by 1, 2, 3, 4
            """,
            (agent_ids, since),
        )

    async def _validation_runs(
        self,
        conn: AsyncConnection,
    ) -> list[dict[str, Any]]:
        """Parameter-track evolution runs with their candidate state.

        The advisor links a recommendation to a run by the same
        hypothesis identity the autonomous track uses, so it can show
        whether a proposal is already queued, running, validated or
        rejected without creating a second queue.
        """
        return await self._fetchall(
            conn,
            """
            select
              r.id as run_id,
              r.status as run_status,
              r.stage,
              r.hypothesis_identity_fingerprint,
              coalesce(
                c.hypothesis->'autonomous_evolution'->'retry'->>'base_identity',
                r.hypothesis_identity_fingerprint
              ) as base_hypothesis_identity_fingerprint,
              c.hypothesis->'autonomous_evolution'->'retry'->>'attempt' as retry_attempt,
              r.source_candidate_id,
              r.error_metadata,
              r.created_at,
              r.updated_at,
              c.status as candidate_status,
              c.lineage,
              c.validation_summary->>'final_status' as final_status,
              c.hypothesis->'autonomous_evolution'->>'parameter' as parameter,
              c.hypothesis->'autonomous_evolution'->>'direction' as direction,
              c.evidence->'provenance'->>'created_by' as created_by
            from public.closed_learning_evolution_runs r
            left join public.strategy_candidates c on c.id = r.source_candidate_id
            where r.evolution_track = 'parameter_genome'
            order by r.created_at desc, r.id desc
            limit 300
            """,
        )

    async def _hypothesis_outcomes(
        self,
        conn: AsyncConnection,
    ) -> list[dict[str, Any]]:
        """Follow-up ledger rows, newest first."""
        return await self._fetchall(
            conn,
            """
            select
              o.hypothesis_identity_fingerprint,
              coalesce(
                c.hypothesis->'autonomous_evolution'->'retry'->>'base_identity',
                o.hypothesis_identity_fingerprint
              ) as base_hypothesis_identity_fingerprint,
              o.evolution_run_id,
              o.candidate_id,
              o.lineage,
              o.parameter,
              o.direction,
              o.created_by,
              o.stage,
              o.outcome,
              o.reason_code,
              o.lesson,
              o.stage_history,
              o.first_observed_at,
              o.updated_at
            from public.agent_advisor_hypothesis_outcomes o
            left join public.closed_learning_evolution_runs r
              on r.id = o.evolution_run_id
            left join public.strategy_candidates c
              on c.id = r.source_candidate_id
            order by r.created_at desc nulls last, o.updated_at desc
            limit %s
            """,
            (HYPOTHESIS_OUTCOME_LIMIT,),
        )

    async def _inactivity_periods(
        self,
        conn: AsyncConnection,
        agent_ids: list[Any],
        since: Any,
    ) -> list[dict[str, Any]]:
        """Decisions and BUY risk verdicts per agent, ISO week and regime.

        The regime is the deterministic point-in-time regime persisted in
        each decision's strategy snapshot. Near misses use the agent's own
        entry_threshold (runtime default 0.35 when a legacy genome lacks it).
        Rows carry the strategy identity so the report can exclude older
        genomes exactly as it does for the 24-hour window.
        """
        if not agent_ids:
            return []
        decisions = await self._fetchall(
            conn,
            """
            select
              d.agent_id,
              date_trunc('week', d.created_at) as period_start,
              coalesce(
                d.strategy_snapshot->'deterministic_market_regime'->>'primary_regime',
                d.strategy_snapshot->'deterministic_market_regime'->>'regime',
                'unknown'
              ) as regime,
              d.genome_fingerprint,
              d.strategy_version_id,
              count(*)::int as decisions,
              count(*) filter (where d.action = 'buy')::int as buy_signals,
              max(d.strategy_score) as max_score,
              percentile_cont(0.9) within group (order by d.strategy_score) as p90_score,
              count(*) filter (
                where d.strategy_score is not null
                  and d.strategy_score < coalesce((a.genome->>'entry_threshold')::numeric, 0.35)
                  and d.strategy_score >= coalesce((a.genome->>'entry_threshold')::numeric, 0.35) - 0.05
              )::int as near_misses,
              count(*) filter (
                where d.strategy_snapshot->>'higher_timeframe_veto_applied' = 'true'
              )::int as higher_timeframe_vetoes,
              count(*) filter (
                where d.strategy_snapshot->>'critic_veto_applied' = 'true'
              )::int as critic_vetoes,
              count(*) filter (
                where d.strategy_snapshot->>'required_component_veto_applied' = 'true'
              )::int as required_component_vetoes
            from public.agent_decisions d
            join public.agents a on a.id = d.agent_id
            where d.agent_id = any(%s::uuid[])
              and d.created_at >= %s
            group by 1, 2, 3, 4, 5
            """,
            (agent_ids, since),
        )
        risk = await self._fetchall(
            conn,
            """
            select
              re.agent_id,
              date_trunc('week', re.created_at) as period_start,
              coalesce(
                d.strategy_snapshot->'deterministic_market_regime'->>'primary_regime',
                d.strategy_snapshot->'deterministic_market_regime'->>'regime',
                'unknown'
              ) as regime,
              d.genome_fingerprint,
              d.strategy_version_id,
              count(*) filter (where re.approved)::int as approved_entries,
              count(*) filter (where not re.approved)::int as rejected_entries,
              count(*) filter (
                where not re.approved and re.reason = 'confidence_below_threshold'
              )::int as rejected_confidence_below_threshold
            from public.risk_evaluations re
            join public.agent_decisions d on d.id = re.decision_id
            where re.agent_id = any(%s::uuid[])
              and re.created_at >= %s
              and re.requested_action = 'buy'
            group by 1, 2, 3, 4, 5
            """,
            (agent_ids, since),
        )
        return [*decisions, *risk]

    async def _cold_normalization_candidates(
        self,
        conn: AsyncConnection,
        agent_ids: list[Any],
        since: Any,
    ) -> list[dict[str, Any]]:
        """Prospective v2-only HOLD candidates with matured forward labels.

        Score conversion uses the *persisted* point-in-time denominator and
        availability. Missing optional roles may shrink the denominator, but
        the recorded required-component contract must pass. Only
        first candidate per symbol/day/horizon is sampled. No order or
        strategy mutation is made. Missing gates fail closed.
        """
        if not agent_ids:
            return []
        return await self._fetchall(
            conn,
            """
            with evaluated as (
              select
                d.id as decision_id, d.agent_id, d.symbol, d.created_at,
                d.genome_fingerprint, d.strategy_version_id,
                d.strategy_score,
                (d.strategy_snapshot->>'entry_threshold')::numeric as threshold,
                (d.strategy_snapshot->>'score_denominator')::numeric as old_denominator,
                (
                  case when d.strategy_snapshot->'score_contribution_available'->>'quant' = 'true'
                    then coalesce((d.strategy_snapshot->'score_denominator_components'->>'quant')::numeric, 0)
                    else 0 end
                  + case when d.strategy_snapshot->'score_contribution_available'->>'news' = 'true'
                    then coalesce((d.strategy_snapshot->'score_denominator_components'->>'news')::numeric, 0)
                    else 0 end
                  + case when d.strategy_snapshot->'score_contribution_available'->>'macro' = 'true'
                    then coalesce((d.strategy_snapshot->'score_denominator_components'->>'macro')::numeric, 0)
                    else 0 end
                  + case when d.strategy_snapshot->'score_contribution_available'->>'chief' = 'true'
                    then coalesce((d.strategy_snapshot->'score_denominator_components'->>'chief')::numeric, 0)
                    else 0 end
                ) as active_denominator,
                coalesce(
                  d.strategy_snapshot->'deterministic_market_regime'->>'primary_regime',
                  d.strategy_snapshot->'deterministic_market_regime'->>'regime',
                  'unknown'
                ) as regime
              from public.agent_decisions d
              where d.agent_id = any(%s::uuid[])
                and d.created_at >= %s
                and d.action::text = 'hold'
                and d.strategy_score is not null
                and d.strategy_snapshot->>'decision_engine' = 'python_weighted_v2'
                and d.strategy_snapshot->>'score_normalization_policy' = 'legacy-retained-v1'
                -- Require complete point-in-time availability flags.
                -- Under v2 only present contributions stay in the denominator;
                -- optional News/Macro may be missing, but required roles
                -- still must pass the recorded component contract below.
                and d.strategy_snapshot->'score_contribution_available'->>'quant' in ('true', 'false')
                and d.strategy_snapshot->'score_contribution_available'->>'news' in ('true', 'false')
                and d.strategy_snapshot->'score_contribution_available'->>'macro' in ('true', 'false')
                and d.strategy_snapshot->'score_contribution_available'->>'chief' = 'false'
                and d.strategy_snapshot->'required_component_gate'->>'passed' = 'true'
                and d.strategy_snapshot->'higher_timeframe_entry_filter'->>'passed' = 'true'
                and d.strategy_snapshot->>'critic_block_entry' = 'false'
                and d.strategy_snapshot->>'critic_veto_applied' = 'false'
            ),
            prospective as (
              select *
              from evaluated
              where old_denominator > active_denominator
                and active_denominator > 0
                and threshold is not null
                and strategy_score < threshold
                and strategy_score * old_denominator
                    / nullif(active_denominator, 0) >= threshold
            ),
            labeled as (
              select
                p.*, o.horizon_minutes, o.forward_return_pct,
                o.mfe_pct, o.mae_pct,
                row_number() over (
                  partition by p.agent_id, p.symbol, o.horizon_minutes,
                    date_trunc('day', p.created_at)
                  order by p.created_at, p.decision_id
                ) as day_rank
              from prospective p
              join public.decision_forward_outcomes o
                on o.decision_id = p.decision_id
                and o.horizon_minutes in (240, 1440)
                and o.horizon_at <= now()
            )
            select
              agent_id, symbol, created_at, genome_fingerprint,
              strategy_version_id, regime, horizon_minutes,
              forward_return_pct, mfe_pct, mae_pct
            from labeled
            where day_rank = 1
            order by created_at, agent_id, symbol
            limit 10000
            """,
            (agent_ids, since),
        )

    async def _missed_opportunities(
        self,
        conn: AsyncConnection,
        agent_ids: list[Any],
        since: Any,
    ) -> list[dict[str, Any]]:
        """Forward outcomes of trades the agents passed on.

        ``near_miss``: non-BUY decisions whose score was within 0.05 below
        the agent's entry threshold. ``rejected_low_confidence``: BUY intents
        Risk Guard rejected with confidence_below_threshold. Labels come from
        ``decision_forward_outcomes`` written by the learning worker; only
        the day (240 min) and swing (1440 min) horizons are read.
        """
        if not agent_ids:
            return []
        return await self._fetchall(
            conn,
            """
            (
              select
                d.agent_id, d.genome_fingerprint, d.strategy_version_id,
                'near_miss'::text as kind, o.horizon_minutes,
                o.forward_return_pct, o.mfe_pct, o.mae_pct, d.created_at
              from public.agent_decisions d
              join public.agents a on a.id = d.agent_id
              join public.decision_forward_outcomes o
                on o.decision_id = d.id and o.horizon_minutes in (240, 1440)
              where d.agent_id = any(%s::uuid[])
                and d.created_at >= %s
                and d.action <> 'buy'
                and d.strategy_score is not null
                and d.strategy_score < coalesce((a.genome->>'entry_threshold')::numeric, 0.35)
                and d.strategy_score >= coalesce((a.genome->>'entry_threshold')::numeric, 0.35) - 0.05
              order by d.created_at desc
              limit %s
            )
            union all
            (
              select
                d.agent_id, d.genome_fingerprint, d.strategy_version_id,
                'rejected_low_confidence'::text as kind, o.horizon_minutes,
                o.forward_return_pct, o.mfe_pct, o.mae_pct, d.created_at
              from public.risk_evaluations re
              join public.agent_decisions d on d.id = re.decision_id
              join public.decision_forward_outcomes o
                on o.decision_id = d.id and o.horizon_minutes in (240, 1440)
              where re.agent_id = any(%s::uuid[])
                and re.created_at >= %s
                and re.requested_action = 'buy'
                and not re.approved
                and re.reason = 'confidence_below_threshold'
              order by d.created_at desc
              limit %s
            )
            """,
            (agent_ids, since, MAX_MISSED_ROWS, agent_ids, since, MAX_MISSED_ROWS),
        )

    async def _latest_inactivity_analyses(
        self,
        conn: AsyncConnection,
    ) -> list[dict[str, Any]]:
        """Latest persisted inactivity analysis per agent (hand-off state)."""
        return await self._fetchall(
            conn,
            """
            select distinct on (agent_id)
              id,
              agent_id,
              lineage,
              analysis_version,
              window_days,
              dataset_fingerprint,
              classification,
              confidence,
              hypothesis_identity_fingerprint,
              hand_off,
              evidence_gaps,
              observed_at,
              created_at,
              updated_at
            from public.agent_advisor_inactivity_analyses
            order by agent_id, updated_at desc, id desc
            """,
        )

    # -- phase 3 persistence (learning worker) -------------------------------

    async def save_autonomy_run(self, *, run: dict[str, Any]) -> dict[str, Any]:
        """Persist one autonomy cycle as its heartbeat (any status)."""
        payload = to_json_compatible(run)
        conn = await self._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.agent_advisor_autonomy_runs (
                      autonomy_version, status, counts, missing_sources,
                      agents, settings, error, observed_at
                    )
                    values (%s, %s, %s, %s, %s, %s, %s, %s)
                    returning id, status, observed_at
                    """,
                    (
                        payload["version"],
                        payload["status"],
                        Jsonb(payload.get("counts") or {}),
                        Jsonb(payload.get("missing_sources") or []),
                        Jsonb(payload.get("agents") or []),
                        Jsonb(payload.get("settings") or {}),
                        payload.get("error"),
                        run["observed_at"],
                    ),
                )
                row = await cur.fetchone()
        finally:
            await conn.close()
        return dict(row)

    async def latest_autonomy_run(self) -> dict[str, Any] | None:
        conn = await self._connect()
        try:
            rows = await self._latest_autonomy_runs(conn, limit=1)
        finally:
            await conn.close()
        return rows[0] if rows else None

    async def _latest_autonomy_runs(
        self,
        conn: AsyncConnection,
        *,
        limit: int = 1,
    ) -> list[dict[str, Any]]:
        return await self._fetchall(
            conn,
            """
            select id, autonomy_version, status, counts, missing_sources,
                   agents, settings, error, observed_at
            from public.agent_advisor_autonomy_runs
            order by observed_at desc, id desc
            limit %s
            """,
            (limit,),
        )

    async def count_advisor_runs_awaiting_runner(self) -> int:
        """Advisor runs queued but not yet claimed by the research runner."""
        conn = await self._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select count(*)::int as n
                    from public.closed_learning_evolution_runs r
                    join public.strategy_candidates c on c.id = r.source_candidate_id
                    where r.evolution_track = 'parameter_genome'
                      and r.status = 'queued'
                      and c.evidence->'provenance'->>'created_by'
                          like 'agent-strategy-advisor%%'
                    """
                )
                row = await cur.fetchone()
            return int((row or {}).get("n") or 0)
        finally:
            await conn.close()

    async def latest_inactivity_analysis_at(self) -> Any:
        conn = await self._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select max(observed_at) as observed_at "
                    "from public.agent_advisor_inactivity_analyses"
                )
                row = await cur.fetchone()
        finally:
            await conn.close()
        return row["observed_at"] if row else None

    async def count_advisor_hypotheses_queued_since(self, *, since: Any) -> int:
        """Persisted daily safety budget for advisor validation requests."""
        conn = await self._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select count(*)::int as n
                    from public.closed_learning_evolution_runs r
                    join public.strategy_candidates c on c.id = r.source_candidate_id
                    where r.evolution_track = 'parameter_genome'
                      and r.created_at >= %s
                      and c.evidence->'provenance'->>'created_by'
                          = 'agent-strategy-advisor-v2'
                    """,
                    (since,),
                )
                row = await cur.fetchone()
            return int((row or {}).get("n") or 0)
        finally:
            await conn.close()

    async def latest_advisor_retry_context(
        self, *, base_identity: str,
    ) -> dict[str, Any] | None:
        """Latest immutable attempt in a hypothesis family; never mutate it."""
        conn = await self._connect()
        try:
            rows = await self._fetchall(
                conn,
                """
                select
                  r.id as run_id,
                  r.status as run_status,
                  r.hypothesis_identity_fingerprint as run_identity,
                  r.artifacts->'p1_plan' as prior_plan,
                  c.status as candidate_status,
                  c.validation_summary->>'classification' as classification,
                  c.validation_summary->>'decision' as decision,
                  coalesce((c.hypothesis->'autonomous_evolution'
                    ->'retry'->>'attempt')::int, 0) as attempt
                from public.closed_learning_evolution_runs r
                join public.strategy_candidates c on c.id = r.source_candidate_id
                where r.evolution_track = 'parameter_genome'
                  and c.evidence->'provenance'->>'created_by'
                      = 'agent-strategy-advisor-v2'
                  and (
                    r.hypothesis_identity_fingerprint = %s
                    or c.hypothesis->'autonomous_evolution'
                        ->'retry'->>'base_identity' = %s
                  )
                order by r.created_at desc, r.id desc
                limit 1
                """,
                (base_identity, base_identity),
            )
            return rows[0] if rows else None
        finally:
            await conn.close()

    async def advisor_retry_candle_coverage(
        self, *, symbols: list[str], previous_end: Any, through: Any,
        interval_minutes: int = 240,
    ) -> dict[str, dict[str, Any]]:
        """Independent 4h archive evidence, constrained to the new window."""
        conn = await self._connect()
        try:
            rows = await self._fetchall(
                conn,
                """
                select symbol, max(open_time) as latest, count(*)::int as n
                from public.historical_candles
                where exchange = 'kraken'
                  and interval_minutes = %s
                  and symbol = any(%s)
                  and open_time >= %s
                  and open_time < %s
                group by symbol
                """,
                (interval_minutes, symbols, previous_end, through),
            )
            return {
                "latest": {row["symbol"]: row["latest"] for row in rows},
                "counts": {row["symbol"]: row["n"] for row in rows},
            }
        finally:
            await conn.close()


    async def advisor_retry_structure_coverage(
        self, *, symbols: list[str], previous_end: Any, through: Any,
        interval_minutes: int, history_candles: int,
        market_structure_version: str,
    ) -> dict[str, dict[str, Any]]:
        """Read only the required structure-cache rows for the new period."""
        conn = await self._connect()
        try:
            rows = await self._fetchall(
                conn,
                """
                select symbol, max(source_candle_open_time) as latest,
                       count(*)::int as n
                from public.historical_market_structure
                where exchange = 'kraken'
                  and symbol = any(%s)
                  and interval_minutes = %s
                  and market_structure_version = %s
                  and history_candles = %s
                  and source_candle_open_time >= %s
                  and source_candle_open_time < %s
                group by symbol
                """,
                (symbols, interval_minutes, market_structure_version,
                 history_candles, previous_end, through),
            )
            return {
                "latest": {row["symbol"]: row["latest"] for row in rows},
                "counts": {row["symbol"]: row["n"] for row in rows},
            }
        finally:
            await conn.close()

    async def save_inactivity_analysis(
        self,
        *,
        analysis: dict[str, Any],
        hand_off: dict[str, Any],
        observed_at: Any,
    ) -> tuple[dict[str, Any], bool]:
        """Persist one analysis; identical datasets update hand-off only."""
        payload = to_json_compatible(analysis)
        conn = await self._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.agent_advisor_inactivity_analyses (
                      agent_id, lineage, analysis_version, window_days,
                      dataset_fingerprint, classification, confidence,
                      summary, periods, hypothesis,
                      hypothesis_identity_fingerprint, hand_off, evidence_gaps, observed_at
                    )
                    values (
                      %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    on conflict (agent_id, analysis_version, dataset_fingerprint)
                    do update set
                      hand_off = excluded.hand_off,
                      evidence_gaps = excluded.evidence_gaps,
                      observed_at = excluded.observed_at,
                      updated_at = now()
                    returning id, (xmax = 0) as created
                    """,
                    (
                        payload["agent_id"],
                        payload.get("lineage"),
                        payload["version"],
                        int(payload["window_days"]),
                        payload["dataset_fingerprint"],
                        payload["classification"],
                        payload["confidence"],
                        Jsonb({"summary": payload.get("summary"), "explanation": payload.get("explanation"), "regimes": payload.get("regimes")}),
                        Jsonb(payload.get("periods") or []),
                        Jsonb(payload.get("hypothesis") or {}),
                        payload.get("hypothesis_identity_fingerprint"),
                        Jsonb(to_json_compatible(hand_off)),
                        Jsonb(to_json_compatible(payload.get("evidence_gaps") or [])),
                        observed_at,
                    ),
                )
                row = await cur.fetchone()
        finally:
            await conn.close()
        return dict(row), bool(row["created"])

    async def followup_chain_rows(self) -> list[dict[str, Any]]:
        """Every advisor-created hypothesis with its full persisted chain."""
        conn = await self._connect()
        try:
            return await self._fetchall(
                conn,
                """
                select
                  r.id as run_id,
                  r.hypothesis_identity_fingerprint,
                  r.status as run_status,
                  r.stage,
                  r.error_metadata,
                  r.artifacts->'autonomous_bridge' as bridge,
                  r.artifacts->'p5_comparison' as comparison,
                  (r.artifacts->'autonomous_bridge'->>'decided_at')::timestamptz as bridge_decided_at,
                  r.created_at as run_created_at,
                  r.updated_at as run_updated_at,
                  c.id as candidate_id,
                  c.lineage,
                  c.status as candidate_status,
                  c.validation_summary,
                  c.hypothesis->'autonomous_evolution'->>'parameter' as parameter,
                  c.hypothesis->'autonomous_evolution'->>'direction' as direction,
                  c.evidence->'provenance'->>'created_by' as created_by,
                  ch.id as challenger_id,
                  ce.event_type as challenger_event,
                  ce.reason_code as challenger_reason_code,
                  se.event_type as shadow_event,
                  pg.decision as promotion_decision,
                  coalesce(pg.primary_reason_code, pg.reason_code) as promotion_reason_code,
                  hist.action as champion_action,
                  hist.reason_code as champion_reason_code
                from public.closed_learning_evolution_runs r
                join public.strategy_candidates c on c.id = r.source_candidate_id
                left join lateral (
                  select id from public.challengers
                  where source_candidate_id = c.id
                  order by created_at desc limit 1
                ) ch on true
                left join lateral (
                  select event_type, reason_code from public.challenger_events
                  where challenger_id = ch.id
                  order by created_at desc, id desc limit 1
                ) ce on true
                left join lateral (
                  select e.event_type from public.paper_shadow_runs s
                  join public.paper_shadow_events e on e.paper_shadow_run_id = s.id
                  where s.challenger_id = ch.id
                  order by e.created_at desc, e.id desc limit 1
                ) se on true
                left join lateral (
                  select decision, reason_code, primary_reason_code
                  from public.promotion_gate_decisions
                  where challenger_id = ch.id
                  order by created_at desc, id desc limit 1
                ) pg on true
                left join lateral (
                  select action, reason_code from public.champion_history
                  where challenger_id = ch.id
                  order by created_at desc, id desc limit 1
                ) hist on true
                where r.evolution_track = 'parameter_genome'
                  -- Advisor and Learning Analyzer hypotheses share one
                  -- ledger, so a failure on either track is learned once.
                  and (
                    c.evidence->'provenance'->>'created_by' like 'agent-strategy-advisor%%'
                    or c.evidence->'provenance'->>'created_by' = %s
                  )
                order by r.created_at desc, r.id desc
                limit %s
                """,
                (AUTONOMOUS_EVOLUTION_VERSION, HYPOTHESIS_OUTCOME_LIMIT),
            )
        finally:
            await conn.close()

    async def champion_health(self) -> dict[str, Any] | None:
        return await PostgresChampionHealthRepository(
            database_url=self.database_url
        ).get_current_health()

    async def upsert_hypothesis_outcome(
        self,
        *,
        hypothesis_identity_fingerprint: str,
        evolution_run_id: Any,
        candidate_id: Any,
        lineage: str | None,
        parameter: str | None,
        direction: str | None,
        created_by: str | None,
        stage: str,
        outcome: str,
        reason_code: str | None,
        lesson: dict[str, Any] | None,
        observed_at: Any,
    ) -> dict[str, Any]:
        conn = await self._connect()
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.agent_advisor_hypothesis_outcomes (
                      hypothesis_identity_fingerprint, evolution_run_id,
                      candidate_id, lineage, parameter, direction, created_by,
                      stage, outcome, reason_code, lesson, stage_history,
                      first_observed_at, updated_at
                    )
                    values (
                      %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                      jsonb_build_array(jsonb_build_object(
                        'stage', %s::text, 'outcome', %s::text,
                        'reason_code', %s::text, 'at', %s::timestamptz
                      )),
                      %s, %s
                    )
                    on conflict (hypothesis_identity_fingerprint) do update set
                      evolution_run_id = excluded.evolution_run_id,
                      candidate_id = excluded.candidate_id,
                      lineage = excluded.lineage,
                      parameter = excluded.parameter,
                      direction = excluded.direction,
                      created_by = excluded.created_by,
                      stage = excluded.stage,
                      outcome = excluded.outcome,
                      reason_code = excluded.reason_code,
                      lesson = excluded.lesson,
                      stage_history = case
                        when agent_advisor_hypothesis_outcomes.stage is distinct from excluded.stage
                          or agent_advisor_hypothesis_outcomes.outcome is distinct from excluded.outcome
                          or agent_advisor_hypothesis_outcomes.reason_code is distinct from excluded.reason_code
                        then agent_advisor_hypothesis_outcomes.stage_history || excluded.stage_history
                        else agent_advisor_hypothesis_outcomes.stage_history
                      end,
                      updated_at = excluded.updated_at
                    returning *
                    """,
                    (
                        hypothesis_identity_fingerprint,
                        evolution_run_id,
                        candidate_id,
                        lineage,
                        parameter,
                        direction,
                        created_by,
                        stage,
                        outcome,
                        reason_code,
                        Jsonb(to_json_compatible(lesson or {})),
                        stage,
                        outcome,
                        reason_code,
                        observed_at,
                        observed_at,
                        observed_at,
                    ),
                )
                row = await cur.fetchone()
        finally:
            await conn.close()
        return dict(row)

    async def list_hypothesis_outcomes(self) -> list[dict[str, Any]]:
        conn = await self._connect()
        try:
            return await self._hypothesis_outcomes(conn)
        finally:
            await conn.close()

    async def list_inactivity_analyses(self) -> list[dict[str, Any]]:
        conn = await self._connect()
        try:
            return await self._latest_inactivity_analyses(conn)
        finally:
            await conn.close()

    async def _execution_path(
        self, conn: AsyncConnection, agent_ids: list[Any], since: Any, now: Any,
    ) -> list[dict[str, Any]]:
        """Read-only PAPER BUY approval -> order -> fill reconciliation."""
        if not agent_ids:
            return []
        grace = now - timedelta(minutes=10)
        return await self._fetchall(
            conn,
            """
            with approvals as (
              select re.decision_id, re.agent_id, re.created_at,
                     d.genome_fingerprint, d.strategy_version_id
              from public.risk_evaluations re
              join public.agent_decisions d on d.id = re.decision_id
              where re.agent_id = any(%s::uuid[])
                and re.created_at >= %s
                and re.requested_action = 'buy'
                and re.approved = true
                and re.approved_action = 'buy'
            )
            select
              ap.agent_id, ap.genome_fingerprint, ap.strategy_version_id,
              count(*)::int as approved_buy_decisions,
              count(*) filter (where o.order_count > 0)::int as decisions_with_orders,
              count(*) filter (where f.fill_count > 0)::int as decisions_with_fills,
              count(*) filter (
                where ap.created_at < %s and o.order_count = 0
              )::int as missing_orders,
              count(*) filter (
                where ap.created_at < %s
                  and o.order_count > 0 and f.fill_count = 0
              )::int as unfilled_orders,
              count(*) filter (
                where ap.created_at < %s
                  and o.order_count > 0 and f.fill_count = 0
                  and o.terminal_count = o.order_count
              )::int as rejected_or_cancelled_orders
            from approvals ap
            cross join lateral (
              select count(*)::int as order_count,
                     count(*) filter (
                       where status in ('rejected', 'cancelled')
                     )::int as terminal_count
              from public.execution_orders
              where decision_id = ap.decision_id
                and agent_id = ap.agent_id
                and side = 'buy' and execution_mode = 'paper'
                and simulated = true and market_type = 'SPOT'
            ) o
            cross join lateral (
              select count(*)::int as fill_count
              from public.execution_fills ef
              join public.execution_orders eo on eo.id = ef.order_id
              where eo.decision_id = ap.decision_id
                and eo.agent_id = ap.agent_id
                and eo.side = 'buy' and eo.execution_mode = 'paper'
                and eo.simulated = true and ef.side = 'buy'
                and eo.market_type = 'SPOT' and ef.market_type = 'SPOT'
            ) f
            group by ap.agent_id, ap.genome_fingerprint, ap.strategy_version_id
            """,
            (agent_ids, since, grace, grace, grace),
        )

    async def _outcomes(
        self,
        conn: AsyncConnection,
        agent_ids: list[Any],
        since: Any,
    ) -> list[dict[str, Any]]:
        if not agent_ids:
            return []
        return await self._fetchall(
            conn,
            """
            select
              tlo.agent_id,
              tlo.symbol,
              tlo.closed_at,
              tlo.entry_genome_fingerprint,
              tlo.entry_strategy_version_id,
              tlo.outcome,
              tlo.net_trade_pnl_usd,
              tlo.net_return_pct,
              tlo.exchange_fee_usd,
              tlo.slippage_cost_usd,
              tlo.mfe_pct,
              tlo.mae_pct,
              tlo.exit_reason,
              tlo.excess_return_pct,
              tlo.economic_pnl_after_entry_ai_cost_usd,
              tlo.entry_market_regime->>'primary_regime' as primary_regime
            from public.trade_learning_outcomes tlo
            where tlo.agent_id = any(%s::uuid[])
              and tlo.closed_at >= %s
            order by tlo.closed_at desc, tlo.id desc
            limit %s
            """,
            (agent_ids, since, MAX_OUTCOME_ROWS),
        )

    async def _learning_backlog(
        self,
        conn: AsyncConnection,
        since: Any,
        now: Any,
    ) -> dict[str, Any]:
        rows = await self._fetchall(
            conn,
            """
            select
              count(*)::int as missing_outcomes,
              min(pe.closed_at) as oldest_closed_at
            from public.position_episodes pe
            left join public.trade_learning_outcomes tlo
              on tlo.position_episode_id = pe.id
            where pe.closed_at is not null
              -- Futures episodes get no SPOT learning outcome (phase D).
              and pe.market_type = 'SPOT'
              and pe.closed_at >= %s
              and pe.closed_at < %s
              and tlo.id is null
            """,
            (since, now - LEARNING_BACKLOG_GRACE),
        )
        return rows[0] if rows else {"missing_outcomes": 0}

    async def _learning_analyses(
        self,
        conn: AsyncConnection,
    ) -> list[dict[str, Any]]:
        return await self._fetchall(
            conn,
            """
            select distinct on (lineage, symbol)
              lineage,
              symbol,
              created_at,
              sample_size,
              evidence_quality,
              analyzer_version
            from public.learning_analysis_runs
            where data_source = 'paper'
              and analyzer_version like 'learning-analyzer%%'
              and lineage is not null
            order by lineage, symbol, created_at desc
            """,
        )

    async def _challenger_states(
        self,
        conn: AsyncConnection,
    ) -> dict[str, int]:
        rows = await self._fetchall(
            conn,
            """
            select latest.event_type, count(*)::int as n
            from (
              select distinct on (challenger_id)
                challenger_id,
                event_type
              from public.challenger_events
              order by challenger_id, created_at desc, id desc
            ) latest
            group by latest.event_type
            """,
        )
        return {str(row["event_type"]): int(row["n"]) for row in rows}

    async def _promotion_decisions(
        self,
        conn: AsyncConnection,
    ) -> list[dict[str, Any]]:
        return await self._fetchall(
            conn,
            """
            select decision, reason_code, primary_reason_code, created_at
            from public.promotion_gate_decisions
            order by created_at desc, id desc
            limit %s
            """,
            (PROMOTION_DECISION_LIMIT,),
        )

    async def _research_recommendations(
        self,
        conn: AsyncConnection,
    ) -> list[dict[str, Any]]:
        return await self._fetchall(
            conn,
            """
            select
              r.candidate_id,
              c.title as candidate_title,
              r.recommendation_key,
              r.priority,
              r.priority_score,
              r.hypothesis,
              r.proposed_test,
              r.association_evidence_strength,
              r.causal_evidence_strength,
              r.estimated_test_cost,
              r.test_design,
              r.status,
              r.created_at
            from public.research_counterfactual_recommendations r
            join public.strategy_candidates c on c.id = r.candidate_id
            where r.status in (
              'proposed',
              'walk_forward_required',
              'candidate_eligible'
            )
            order by r.priority_score desc, r.created_at desc
            limit %s
            """,
            (RESEARCH_RECOMMENDATION_LIMIT,),
        )

    async def _schema_checks(
        self,
        conn: AsyncConnection,
    ) -> dict[str, Any]:
        rows = await self._fetchall(
            conn,
            """
            select pg_get_constraintdef(c.oid) as definition
            from pg_constraint c
            join pg_class t on t.oid = c.conrelid
            join pg_namespace n on n.oid = t.relnamespace
            where n.nspname = 'public'
              and t.relname = 'agents'
              and c.conname = 'agents_execution_halt_reason_check'
            """,
        )
        return {
            "agents_execution_halt_reason_check": (
                rows[0]["definition"] if rows else None
            )
        }

    async def _latest_quant_at(self, conn: AsyncConnection) -> Any:
        settings = self.settings
        rows = await self._fetchall(
            conn,
            """
            select max(latest.calculated_at) as last_at
            from unnest(%s::text[]) as s(symbol)
            cross join lateral (
              select q.calculated_at
              from public.quant_snapshots q
              where q.exchange = %s
                and q.symbol = s.symbol
                and q.interval_minutes = %s
              order by q.calculated_at desc
              limit 1
            ) latest
            """,
            (
                settings.market_data_symbol_list,
                settings.market_data_provider.lower(),
                min(settings.quant_timeframe_list),
            ),
        )
        return rows[0]["last_at"] if rows else None

    async def _latest_decision_at(
        self,
        conn: AsyncConnection,
        agent_ids: list[Any],
    ) -> Any:
        if not agent_ids:
            return None
        rows = await self._fetchall(
            conn,
            """
            select max(created_at) as last_at
            from public.risk_evaluations
            where agent_id = any(%s::uuid[])
            """,
            (agent_ids,),
        )
        return rows[0]["last_at"] if rows else None


__all__ = [
    "AgentAdvisorRepositoryError",
    "PostgresAgentAdvisorRepository",
]
