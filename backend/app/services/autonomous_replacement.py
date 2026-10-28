"""Autonomous replacement: a paused agent gets the next validated strategy.

Owner decision 2026-10-27 ("the whole system is self-running: it creates
new strategies, validates them and has them ready to replace"). When the
risk classes (v2, migration 118) pause an agent because its strategy failed
in PAPER, the colony gives that agent the next validated strategy through
the operator assignment path (migration 114), with the system as the
writer, behind ``PAPER_AUTONOMOUS_REPLACEMENT_ENABLED`` (default off).
docs/architecture.md, "Autonomous replacement" (migration 119).

- Only an agent the risk classes paused (its latest lifecycle decision is
  the risk class ``pause``, or since S4 step C the probation's pause after
  a contract breach; RETIRED is terminal and never resumed), flat,
  never Agent #1 and never the Champion.
- The pool is every ``validated``/``challenger``/``promoted`` manual
  ``research_rule_spec_v1`` candidate without a ``failed_in_paper`` verdict
  that no active agent trades, ranked by the evidence it already earned:
  a Promotion Gate ``PROMOTED`` first, then a completed PAPER Shadow, then
  a Challenger, then a plain validated candidate; newest first within a
  tier. Every pick still passes the unchanged ``assignment_refusals``.
- The replacement closes the failed strategy's assignment (``replaced``),
  records a new assignment by ``system:autonomous-chain``, swaps the genome
  in place (id, capital, lineage, lifecycle kept) and resumes the agent
  (``status = 'active'``, a ``resume`` lifecycle decision without a
  transition). On its first cycle the risk classes give it LOW with the
  current equity as the baseline (``strategy_version_changed``).
- No strategy available: the agent stays paused and a ``waiting`` row in
  ``agent_strategy_replacements`` (one per agent) says so, with how many
  cycles looked and why the last one found nothing. Nothing is lowered to
  find one.

The agent trades its new strategy only while
``PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED`` is true, exactly as an
operator-assigned agent; Risk Guard, exits and hold limits are unchanged.
Nothing here touches a Champion, a risk class limit, futures, SHORT or LIVE.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Iterable
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.operator_strategy import (
    ASSIGNMENT_VERSION,
    OPERATOR_ROLE,
    STRATEGY_TYPE,
    OperatorStrategyError,
    assignment_refusals,
)

REPLACEMENT_VERSION = "autonomous-replacement-v1"
SYSTEM_ACTOR = "system:autonomous-chain"
MOTIVATION = (
    "autonomous replacement after a risk class failure "
    "(owner decision 2026-10-27, the chain is self-running)"
)
RISK_CLASS_POLICY_PREFIX = "risk-class-policy-"
# S4 step C: a contract breach pauses the same way (strategy_probation).
PROBATION_POLICY_PREFIX = "strategy-probation-"
PAUSE_POLICY_PREFIXES = (RISK_CLASS_POLICY_PREFIX, PROBATION_POLICY_PREFIX)
EVIDENCE_TIERS = ("promoted", "shadow_completed", "challenger", "validated")
NO_STRATEGY = "no_validated_strategy_available"


def evidence_tier(candidate: dict[str, Any]) -> str | None:
    """The strongest evidence a pool row already earned (None = not in
    the pool at all)."""
    if candidate.get("paper_verdict"):
        return None
    status = str(candidate.get("status") or "")
    if str(candidate.get("promotion_decision") or "").upper() == "PROMOTED":
        return "promoted"
    if candidate.get("shadow_completed"):
        return "shadow_completed"
    if candidate.get("challenger_id") or status == "challenger":
        return "challenger"
    if status == "validated":
        return "validated"
    return None


def rank_candidates(
    candidates: Iterable[dict[str, Any]], *, in_use: Iterable[Any] = ()
) -> list[dict[str, Any]]:
    """The pool in the order it is tried: by evidence tier, newest first.
    A strategy an active agent already trades (version or candidate id in
    ``in_use``) is left out, so two agents never run the same strategy."""
    used = {str(item) for item in in_use if item}
    ranked = []
    for row in candidates:
        tier = evidence_tier(row)
        if tier is None:
            continue
        if str(row.get("id")) in used or (
            row.get("strategy_version_id") and str(row["strategy_version_id"]) in used
        ):
            continue
        ranked.append({**row, "evidence_tier": tier})
    def newest_first(row: dict[str, Any]) -> float:
        updated = row.get("updated_at")
        return -updated.timestamp() if isinstance(updated, datetime) else 0.0

    ranked.sort(
        key=lambda row: (EVIDENCE_TIERS.index(row["evidence_tier"]), newest_first(row), str(row.get("id")))
    )
    return ranked


def choose_replacement(
    *,
    agent: dict[str, Any],
    candidates: Iterable[dict[str, Any]],
    in_use: Iterable[Any] = (),
    open_positions: int = 0,
    agent1_id: str | None = None,
    agent1_trader_enabled: bool = False,
) -> dict[str, Any]:
    """The first ranked candidate the unchanged assignment refusals allow,
    and why the others were skipped."""
    skipped: list[dict[str, Any]] = []
    for candidate in rank_candidates(candidates, in_use=in_use):
        genome = candidate.get("config_snapshot") or candidate.get("genome")
        refusals = assignment_refusals(
            agent=agent,
            candidate=candidate,
            genome=genome,
            open_positions=open_positions,
            agent1_id=agent1_id,
            market_type=candidate.get("market_type"),
            agent1_trader_enabled=agent1_trader_enabled,
            paper_verdict=candidate.get("paper_verdict"),
            allow_paused=True,
        )
        if refusals:
            skipped.append({"candidate_id": str(candidate.get("id")), "refusals": refusals})
            # An agent-side refusal stops the search: no candidate fixes it.
            if any(r.startswith(("agent_", "agent1_")) for r in refusals):
                return {"candidate": None, "skipped": skipped, "reason": refusals[0]}
            continue
        return {"candidate": candidate, "skipped": skipped, "reason": None}
    return {"candidate": None, "skipped": skipped, "reason": NO_STRATEGY}


class PostgresAutonomousReplacementRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for autonomous replacement")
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

    async def paused_for_risk_class(self) -> list[dict[str, Any]]:
        """PAPER agents whose latest lifecycle decision is the risk class
        pause (not RETIRED, not paused by anyone else), with their open
        position count."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select a.id, a.agent_number, a.full_name, a.lineage, a.status, a.execution_mode,
                           a.execution_role, a.strategy_version_id, a.lifecycle_state, a.genome,
                           a.trading_style, a.max_holding_minutes, a.net_equity_usd,
                           d.policy_version as pause_policy_version, d.reason as pause_reason,
                           d.created_at as paused_at,
                           (select count(*)::integer from public.paper_positions p
                             where p.agent_id = a.id and p.quantity > 0) as open_positions
                      from public.agents a
                      join lateral (
                        select decision, policy_version, reason, created_at
                          from public.lifecycle_decisions
                         where agent_id = a.id
                         order by created_at desc
                         limit 1
                      ) d on true
                     where a.status = 'paused'
                       and a.execution_mode = 'paper'
                       and a.lifecycle_state is distinct from 'RETIRED'
                       and d.decision = 'pause'
                       and d.policy_version like any(%s)
                     order by d.created_at, a.agent_number
                    """,
                    ([prefix + "%" for prefix in PAUSE_POLICY_PREFIXES],),
                )
                return [dict(row) for row in await cur.fetchall()]

    async def candidate_pool(self) -> list[dict[str, Any]]:
        """Every assignable manual research candidate with the evidence it
        earned (newest version, Challenger, completed Shadow, Promotion
        Gate decision) and any PAPER verdict."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select c.id, c.strategy_number, c.full_name, c.title, c.lineage, c.status,
                           c.strategy_type, c.genome, c.updated_at,
                           v.id as strategy_version_id, v.market_type, v.config_snapshot,
                           ch.id as challenger_id,
                           exists (
                             select 1 from public.paper_shadow_results r
                               join public.paper_shadow_runs s on s.id = r.paper_shadow_run_id
                              where s.challenger_id = ch.id
                           ) as shadow_completed,
                           (select p.decision from public.promotion_gate_decisions p
                             where p.challenger_id = ch.id
                             order by p.created_at desc limit 1) as promotion_decision,
                           (select pv.verdict from public.strategy_paper_verdicts pv
                             where pv.candidate_id = c.id or pv.strategy_version_id = v.id
                             order by pv.id desc limit 1) as paper_verdict
                      from public.strategy_candidates c
                      left join lateral (
                        select id, market_type, config_snapshot
                          from public.strategy_versions
                         where source_candidate_id = c.id
                         order by created_at desc
                         limit 1
                      ) v on true
                      left join public.challengers ch on ch.strategy_version_id = v.id
                     where c.origin_type = 'manual'
                       and c.strategy_type = %s
                       and c.status in ('validated', 'challenger', 'promoted')
                    """,
                    (STRATEGY_TYPE,),
                )
                return [dict(row) for row in await cur.fetchall()]

    async def in_use_strategies(self) -> set[str]:
        """Strategy version ids active agents trade or hold an assignment for."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select strategy_version_id as id from public.agents
                     where status = 'active' and strategy_version_id is not null
                    union
                    select strategy_version_id from public.operator_strategy_assignments
                     where status = 'active'
                    """
                )
                return {str(row["id"]) for row in await cur.fetchall()}

    async def note_waiting(
        self,
        *,
        agent_id: UUID | str,
        failed_strategy_version_id: UUID | str | None,
        reason: str,
        evidence: dict[str, Any],
        now: datetime,
    ) -> dict[str, Any]:
        """The agent stays paused: keep (or open) its one waiting row."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    insert into public.agent_strategy_replacements
                      (agent_id, failed_strategy_version_id, status, policy_version, checks,
                       last_checked_at, last_reason, evidence, created_at)
                    values (%s, %s, 'waiting', %s, 1, %s, %s, %s, %s)
                    on conflict (agent_id) where status = 'waiting' do update
                       set checks = public.agent_strategy_replacements.checks + 1,
                           last_checked_at = excluded.last_checked_at,
                           last_reason = excluded.last_reason,
                           evidence = excluded.evidence
                    returning *
                    """,
                    (
                        agent_id, failed_strategy_version_id, REPLACEMENT_VERSION,
                        now, reason, Jsonb(evidence), now,
                    ),
                )
                return dict(await cur.fetchone())

    async def replace(
        self,
        *,
        agent_id: UUID | str,
        candidate: dict[str, Any],
        max_holding_minutes: int | None,
        evidence: dict[str, Any],
        now: datetime,
    ) -> dict[str, Any]:
        """Close the failed assignment, record the system's, swap the genome
        and resume the agent, in one transaction under the agent's row lock."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("select * from public.agents where id = %s for update", (agent_id,))
                agent = await cur.fetchone()
                if agent is None or str(agent["status"]) != "paused":
                    raise OperatorStrategyError("agent_not_paused")
                await cur.execute(
                    "select count(*)::integer as n from public.paper_positions where agent_id = %s and quantity > 0",
                    (agent_id,),
                )
                if int((await cur.fetchone())["n"] or 0) > 0:
                    raise OperatorStrategyError("agent_has_open_positions")
                await cur.execute(
                    """
                    update public.operator_strategy_assignments
                       set status = 'replaced', reverted_at = %s, reverted_by = %s
                     where agent_id = %s and status = 'active'
                    """,
                    (now, SYSTEM_ACTOR, agent_id),
                )
                version_id = candidate.get("strategy_version_id")
                genome = candidate.get("config_snapshot")
                if version_id is None:
                    await cur.execute(
                        """
                        insert into public.strategy_versions
                          (lineage, version, strategy_type, source_candidate_id, config_snapshot, provenance)
                        values (%s, %s, %s, %s, %s, %s)
                        on conflict (lineage, version) do update set lineage = excluded.lineage
                        returning id, config_snapshot
                        """,
                        (
                            candidate["lineage"], f"operator-candidate-{candidate['id']}", STRATEGY_TYPE,
                            candidate["id"], Jsonb(candidate["genome"]),
                            Jsonb({"source": REPLACEMENT_VERSION, "candidate_status": candidate["status"]}),
                        ),
                    )
                    created = await cur.fetchone()
                    version_id, genome = created["id"], created["config_snapshot"]
                genome = deepcopy(genome)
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
                        agent_id, version_id, candidate["id"], SYSTEM_ACTOR, MOTIVATION,
                        Jsonb(agent["genome"] or {}), agent.get("strategy_version_id"),
                        agent.get("execution_role") or "evolution", agent.get("trading_style"),
                        agent.get("max_holding_minutes"),
                        Jsonb({
                            "version": ASSIGNMENT_VERSION,
                            "system_decision": {
                                "policy_version": REPLACEMENT_VERSION,
                                "actor": SYSTEM_ACTOR,
                                "decided_at": now.isoformat(),
                                "evidence_tier": candidate.get("evidence_tier"),
                                "failed_strategy_version_id": (
                                    str(agent["strategy_version_id"]) if agent.get("strategy_version_id") else None
                                ),
                                **evidence,
                            },
                            "strategy_number": candidate.get("strategy_number"),
                            "preserves_agent_identity": True,
                            "preserves_capital": True,
                            "preserves_risk_policy": True,
                        }),
                    ),
                )
                assignment = dict(await cur.fetchone())
                await cur.execute(
                    """
                    update public.agents
                       set genome = %s, strategy_version_id = %s, execution_role = %s,
                           trading_style = %s, max_holding_minutes = coalesce(%s, max_holding_minutes),
                           status = 'active', lifecycle_updated_at = %s, updated_at = now()
                     where id = %s and status = 'paused'
                    """,
                    (
                        Jsonb(genome), version_id, OPERATOR_ROLE,
                        str(genome.get("trading_style") or agent.get("trading_style") or "swing"),
                        max_holding_minutes, now, agent_id,
                    ),
                )
                if cur.rowcount != 1:
                    raise OperatorStrategyError("agent_not_paused")
                await cur.execute(
                    """
                    insert into public.lifecycle_decisions (
                      agent_id, from_state, to_state, transition_applied, decision, reason,
                      policy_version, metrics_snapshot, evidence_quality, created_at)
                    values (%s, %s, null, false, 'resume', 'autonomous_replacement', %s, %s,
                            'NOT_APPLICABLE', %s)
                    """,
                    (
                        agent_id, agent.get("lifecycle_state"), REPLACEMENT_VERSION,
                        Jsonb({"assignment_id": assignment["id"], "strategy_version_id": str(version_id)}),
                        now,
                    ),
                )
                await cur.execute(
                    """
                    update public.agent_strategy_replacements
                       set status = 'replaced', replaced_at = %s, assignment_id = %s,
                           replacement_strategy_version_id = %s, replacement_candidate_id = %s,
                           last_checked_at = %s, last_reason = 'replaced', checks = checks + 1
                     where agent_id = %s and status = 'waiting'
                    """,
                    (now, assignment["id"], version_id, candidate["id"], now, agent_id),
                )
                if cur.rowcount == 0:
                    await cur.execute(
                        """
                        insert into public.agent_strategy_replacements
                          (agent_id, failed_strategy_version_id, status, policy_version,
                           replacement_strategy_version_id, replacement_candidate_id, assignment_id,
                           checks, last_checked_at, last_reason, evidence, created_at, replaced_at)
                        values (%s, %s, 'replaced', %s, %s, %s, %s, 1, %s, 'replaced', %s, %s, %s)
                        """,
                        (
                            agent_id, agent.get("strategy_version_id"), REPLACEMENT_VERSION,
                            version_id, candidate["id"], assignment["id"], now, Jsonb(evidence), now, now,
                        ),
                    )
        return assignment


async def run_autonomous_replacements(
    settings: Any, *, repository: Any = None, now: datetime | None = None
) -> list[dict[str, Any]]:
    """One colony pass: every agent the risk classes paused gets the next
    validated strategy, or a waiting row. Off, or not PostgreSQL = nothing."""
    if not getattr(settings, "paper_autonomous_replacement_enabled", False):
        return []
    if repository is None:
        if str(getattr(settings, "database_backend", "")).strip().lower() != "postgres" or not settings.database_url:
            return []
        repository = PostgresAutonomousReplacementRepository(database_url=settings.database_url)
    from app.services.strategy_registry import research_max_hold_minutes_for_genome

    now = now or datetime.now(timezone.utc)
    paused = await repository.paused_for_risk_class()
    if not paused:
        return []
    pool = await repository.candidate_pool()
    in_use = set(await repository.in_use_strategies())
    out: list[dict[str, Any]] = []
    for agent in paused:
        choice = choose_replacement(
            agent=agent,
            candidates=pool,
            in_use=in_use,
            open_positions=int(agent.get("open_positions") or 0),
            agent1_id=getattr(settings, "agent1_autonomous_trader_agent_id", None),
            agent1_trader_enabled=bool(getattr(settings, "agent1_autonomous_trader_enabled", False)),
        )
        candidate = choice["candidate"]
        evidence = {
            "pause_reason": agent.get("pause_reason"),
            "pause_policy_version": agent.get("pause_policy_version"),
            "skipped": choice["skipped"][:20],
        }
        if candidate is None:
            await repository.note_waiting(
                agent_id=agent["id"],
                failed_strategy_version_id=agent.get("strategy_version_id"),
                reason=choice["reason"],
                evidence=evidence,
                now=now,
            )
            out.append({"agent_id": str(agent["id"]), "status": "waiting", "reason": choice["reason"]})
            continue
        genome = candidate.get("config_snapshot") or candidate.get("genome")
        hold = research_max_hold_minutes_for_genome(
            genome, default=int(agent.get("max_holding_minutes") or 0) or 1
        )
        try:
            assignment = await repository.replace(
                agent_id=agent["id"], candidate=candidate, max_holding_minutes=hold,
                evidence=evidence, now=now,
            )
        except OperatorStrategyError as exc:
            await repository.note_waiting(
                agent_id=agent["id"],
                failed_strategy_version_id=agent.get("strategy_version_id"),
                reason=str(exc),
                evidence=evidence,
                now=now,
            )
            out.append({"agent_id": str(agent["id"]), "status": "waiting", "reason": str(exc)})
            continue
        in_use.add(str(assignment["strategy_version_id"]))
        in_use.add(str(candidate["id"]))
        out.append({
            "agent_id": str(agent["id"]),
            "status": "replaced",
            "candidate_id": str(candidate["id"]),
            "strategy_version_id": str(assignment["strategy_version_id"]),
            "evidence_tier": candidate.get("evidence_tier"),
            "assignment_id": assignment["id"],
        })
    return out


__all__ = [
    "EVIDENCE_TIERS",
    "NO_STRATEGY",
    "REPLACEMENT_VERSION",
    "SYSTEM_ACTOR",
    "PostgresAutonomousReplacementRepository",
    "choose_replacement",
    "evidence_tier",
    "rank_candidates",
    "run_autonomous_replacements",
]
