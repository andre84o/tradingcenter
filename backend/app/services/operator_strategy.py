"""Operator strategy assignment: give a PAPER agent a research strategy.

Owner decision 2026-10-25: PAPER is the test environment, so the operator may
give an agent a validated research strategy directly, without the Champion
path (Promotion Gate, PAPER Shadow, activation), to see how it trades on live
prices. docs/architecture.md, "Operator strategy assignment".

- The assignment is made only by ``scripts/assign_agent_strategy.py
  --operator-approved`` (never an agent, evolution, the advisor or an AI). It
  freezes the strategy's ``strategy_versions`` row (created for a validated
  candidate without one), swaps the agent's genome in place (id, capital,
  lineage, lifecycle and Risk Guard policy kept), sets ``execution_role =
  'operator'`` and records the previous genome, version and role in
  ``operator_strategy_assignments`` (migration 114) so ``--revert`` restores
  them exactly.
- PAPER runs the assigned strategy only while
  ``PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED`` is true and the agent's
  ``strategy_version_id`` equals its active assignment
  (``operator_paper_authorized``); otherwise a research genome holds, as
  before. Risk Guard, the research entry risk, exits and hold limits are the
  same as for a Champion; nothing Champion-specific (Promotion Gate, health
  halt, rollback) applies.
- Refusals (``assignment_refusals``): the agent must be an active PAPER agent,
  flat, not Agent #1 and not the Champion; the strategy must be a validated
  research_rule_spec_v1 candidate on SPOT that PAPER can run as validated
  (``strategy_lab_paper_capabilities.genome_blockers``). Futures and SHORT stay
  out until their own reviewed step.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from copy import deepcopy
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

OPERATOR_ROLE = "operator"
ASSIGNMENT_VERSION = "operator-strategy-assignment-v1"
STRATEGY_TYPE = "research_rule_spec_v1"
ASSIGNABLE_CANDIDATE_STATUSES = ("validated", "challenger", "promoted")


def operator_paper_authorized(agent: dict[str, Any], *, enabled: bool) -> bool:
    """Whether PAPER may run this agent's assigned research strategy."""
    assigned = agent.get("operator_assignment_strategy_version_id")
    return bool(
        enabled
        and str(agent.get("execution_role") or "") == OPERATOR_ROLE
        and str(agent.get("execution_mode") or "paper") == "paper"
        and str(agent.get("status") or "") == "active"
        and assigned is not None
        and agent.get("strategy_version_id") is not None
        and str(agent["strategy_version_id"]) == str(assigned)
    )


def attach_operator_assignments(
    agents: list[dict[str, Any]], assignments: dict[str, Any]
) -> list[dict[str, Any]]:
    """Put each agent's active assignment (strategy version id) on its row."""
    for agent in agents:
        agent["operator_assignment_strategy_version_id"] = assignments.get(str(agent.get("id")))
    return agents


def assignment_refusals(
    *,
    agent: dict[str, Any] | None,
    candidate: dict[str, Any] | None,
    genome: dict[str, Any] | None,
    open_positions: int,
    agent1_id: str | None,
    market_type: str | None,
    include_agent1: bool = False,
    agent1_trader_enabled: bool = False,
    paper_verdict: str | None = None,
    allow_paused: bool = False,
) -> list[str]:
    """Why this assignment may not be made ([] when it may).

    Agent #1 is reserved for the autonomous trader. The owner may still give
    her an operator strategy (``include_agent1``, decision 2026-10-25) while
    the autonomous trader is off; with it on she is always refused, so the
    two never run her at once (revert the assignment before enabling it).
    ``allow_paused`` is the autonomous replacement's (migration 119): the
    agent the risk classes paused gets its next strategy while paused."""
    from app.services.strategy_lab_paper_capabilities import genome_blockers

    reasons: list[str] = []
    if agent is None:
        return ["agent_not_found"]
    allowed_statuses = ("active", "paused") if allow_paused else ("active",)
    if (
        str(agent.get("status") or "") not in allowed_statuses
        or str(agent.get("execution_mode") or "") != "paper"
    ):
        reasons.append("agent_not_active_paper")
    is_agent1 = int(agent.get("agent_number") or 0) == 1 or bool(
        agent1_id and str(agent.get("id")).lower() == str(agent1_id).lower()
    )
    if is_agent1 and (not include_agent1 or agent1_trader_enabled):
        reasons.append(
            "agent1_autonomous_trader_is_enabled" if include_agent1
            else "agent1_is_reserved_for_the_autonomous_trader"
        )
    if str(agent.get("execution_role") or "evolution") == "champion":
        reasons.append("agent_is_the_champion")
    if open_positions > 0:
        reasons.append(f"agent_has_open_positions:{open_positions}")
    if candidate is None:
        reasons.append("strategy_not_found")
        return reasons
    if str(candidate.get("status") or "") not in ASSIGNABLE_CANDIDATE_STATUSES:
        reasons.append(f"strategy_not_validated:{candidate.get('status')}")
    if paper_verdict:
        # Risk classes v2 (migration 118): a strategy that failed in PAPER is
        # never assigned again, by anyone.
        reasons.append(f"strategy_{paper_verdict}")
    if str(candidate.get("strategy_type") or "") != STRATEGY_TYPE:
        reasons.append("only_research_rule_spec_v1")
    if market_type not in (None, "SPOT"):
        reasons.append(f"market_not_supported_yet:{market_type}")
    if not isinstance(genome, dict) or not genome:
        reasons.append("strategy_genome_missing")
    else:
        direction = str((genome.get("rule_spec") or {}).get("direction") or "long")
        if direction != "long":
            reasons.append(f"direction_not_supported_yet:{direction}")
        reasons += [f"paper_cannot_run:{b}" for b in genome_blockers(genome)]
    return reasons


class OperatorStrategyError(RuntimeError):
    pass


class PostgresOperatorStrategyRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for operator strategy assignment")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(self.database_url, row_factory=dict_row)
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def active_assignments(self) -> dict[str, Any]:
        """agent id -> strategy version id of every active assignment."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select agent_id, strategy_version_id from public.operator_strategy_assignments"
                    " where status = 'active'"
                )
                return {str(r["agent_id"]): r["strategy_version_id"] for r in await cur.fetchall()}

    async def plan(self, *, agent_number: int, strategy_number: int | None) -> dict[str, Any]:
        """Everything the script shows and checks, read-only."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select id, agent_number, full_name, lineage, status, execution_mode, execution_role,"
                    " strategy_version_id, trading_style, max_holding_minutes, genome, net_equity_usd"
                    " from public.agents where agent_number = %s",
                    (agent_number,),
                )
                agent = await cur.fetchone()
                open_positions = 0
                active = None
                if agent is not None:
                    await cur.execute(
                        "select count(*)::integer as n from public.paper_positions"
                        " where agent_id = %s and quantity > 0",
                        (agent["id"],),
                    )
                    open_positions = int((await cur.fetchone())["n"] or 0)
                    await cur.execute(
                        "select * from public.operator_strategy_assignments"
                        " where agent_id = %s and status = 'active'",
                        (agent["id"],),
                    )
                    active = await cur.fetchone()
                candidate = version = None
                if strategy_number is not None:
                    await cur.execute(
                        "select id, strategy_number, full_name, title, lineage, status, strategy_type, genome"
                        " from public.strategy_candidates where strategy_number = %s",
                        (strategy_number,),
                    )
                    candidate = await cur.fetchone()
                    if candidate is not None:
                        await cur.execute(
                            "select id, lineage, version, strategy_type, config_snapshot, market_type"
                            " from public.strategy_versions where source_candidate_id = %s"
                            " order by created_at desc limit 1",
                            (candidate["id"],),
                        )
                        version = await cur.fetchone()
                        await cur.execute(
                            "select verdict from public.strategy_paper_verdicts"
                            " where candidate_id = %s or strategy_version_id in"
                            " (select id from public.strategy_versions where source_candidate_id = %s)"
                            " order by id desc limit 1",
                            (candidate["id"], candidate["id"]),
                        )
                        verdict_row = await cur.fetchone()
                        paper_verdict = verdict_row["verdict"] if verdict_row else None
        return {
            "agent": dict(agent) if agent else None,
            "open_positions": open_positions,
            "active_assignment": dict(active) if active else None,
            "paper_verdict": paper_verdict if candidate is not None else None,
            "candidate": dict(candidate) if candidate else None,
            "strategy_version": dict(version) if version else None,
        }

    async def assign(
        self,
        *,
        agent_id: UUID,
        candidate: dict[str, Any],
        strategy_version: dict[str, Any] | None,
        operator: str,
        motivation: str,
        max_holding_minutes: int | None,
    ) -> dict[str, Any]:
        """Freeze the version (if needed), swap the agent in place and record
        the assignment, in one transaction under the agent's row lock."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("select * from public.agents where id = %s for update", (agent_id,))
                agent = await cur.fetchone()
                await cur.execute(
                    "select count(*)::integer as n from public.paper_positions where agent_id = %s and quantity > 0",
                    (agent_id,),
                )
                if int((await cur.fetchone())["n"] or 0) > 0:
                    raise OperatorStrategyError("agent_has_open_positions")
                await cur.execute(
                    "select 1 from public.operator_strategy_assignments where agent_id = %s and status = 'active'",
                    (agent_id,),
                )
                if await cur.fetchone():
                    raise OperatorStrategyError("agent_already_has_an_active_assignment")
                if strategy_version is None:
                    await cur.execute(
                        """
                        insert into public.strategy_versions
                          (lineage, version, strategy_type, source_candidate_id, config_snapshot, provenance)
                        values (%s, %s, %s, %s, %s, %s)
                        on conflict (lineage, version) do update set lineage = excluded.lineage
                        returning id, lineage, version, strategy_type, config_snapshot, market_type
                        """,
                        (
                            candidate["lineage"], f"operator-candidate-{candidate['id']}", STRATEGY_TYPE,
                            candidate["id"], Jsonb(candidate["genome"]),
                            Jsonb({"source": ASSIGNMENT_VERSION, "candidate_status": candidate["status"]}),
                        ),
                    )
                    strategy_version = await cur.fetchone()
                genome = deepcopy(strategy_version["config_snapshot"])
                await cur.execute(
                    """
                    insert into public.operator_strategy_assignments
                      (agent_id, strategy_version_id, candidate_id, operator, motivation, previous_genome,
                       previous_strategy_version_id, previous_execution_role, previous_trading_style,
                       previous_max_holding_minutes, provenance)
                    values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    returning *
                    """,
                    (
                        agent_id, strategy_version["id"], candidate["id"], operator, motivation,
                        Jsonb(agent["genome"] or {}), agent.get("strategy_version_id"),
                        agent.get("execution_role") or "evolution", agent.get("trading_style"),
                        agent.get("max_holding_minutes"),
                        Jsonb({
                            "version": ASSIGNMENT_VERSION,
                            "strategy_number": candidate.get("strategy_number"),
                            "preserves_agent_identity": True,
                            "preserves_capital": True,
                            "preserves_risk_policy": True,
                        }),
                    ),
                )
                assignment = await cur.fetchone()
                await cur.execute(
                    """
                    update public.agents
                       set genome = %s, strategy_version_id = %s, execution_role = %s,
                           trading_style = %s, max_holding_minutes = coalesce(%s, max_holding_minutes),
                           updated_at = now()
                     where id = %s
                    """,
                    (
                        Jsonb(genome), strategy_version["id"], OPERATOR_ROLE,
                        str(genome.get("trading_style") or agent.get("trading_style") or "swing"),
                        max_holding_minutes, agent_id,
                    ),
                )
        return dict(assignment)

    async def revert(self, *, agent_id: UUID, operator: str) -> dict[str, Any]:
        """Restore the genome, version and role from before the assignment."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("select id from public.agents where id = %s for update", (agent_id,))
                await cur.execute(
                    "select * from public.operator_strategy_assignments where agent_id = %s and status = 'active'",
                    (agent_id,),
                )
                assignment = await cur.fetchone()
                if assignment is None:
                    raise OperatorStrategyError("no_active_assignment")
                await cur.execute(
                    "select count(*)::integer as n from public.paper_positions where agent_id = %s and quantity > 0",
                    (agent_id,),
                )
                if int((await cur.fetchone())["n"] or 0) > 0:
                    raise OperatorStrategyError("agent_has_open_positions")
                await cur.execute(
                    """
                    update public.agents
                       set genome = %s, strategy_version_id = %s, execution_role = %s,
                           trading_style = coalesce(%s, trading_style),
                           max_holding_minutes = coalesce(%s, max_holding_minutes), updated_at = now()
                     where id = %s
                    """,
                    (
                        Jsonb(assignment["previous_genome"]), assignment["previous_strategy_version_id"],
                        assignment["previous_execution_role"], assignment["previous_trading_style"],
                        assignment["previous_max_holding_minutes"], agent_id,
                    ),
                )
                await cur.execute(
                    "update public.operator_strategy_assignments set status = 'reverted', reverted_at = now(),"
                    " reverted_by = %s where id = %s returning *",
                    (operator, assignment["id"]),
                )
                return dict(await cur.fetchone())


__all__ = [
    "OPERATOR_ROLE",
    "OperatorStrategyError",
    "PostgresOperatorStrategyRepository",
    "assignment_refusals",
    "attach_operator_assignments",
    "operator_paper_authorized",
]
