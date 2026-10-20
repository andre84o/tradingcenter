"""Knowledge Bank strategy recommendations for PAPER agents (observational).

Decision 2026-10-20: at the start of each colony cycle the colony reads the
latest historical-validation knowledge (``STRATEGY_HISTORICAL_VALIDATION``,
aggregate scope, ``OBSERVED``) once, and attaches to every weighted_signal_v1
agent's decision snapshot the strategies whose validated exits it does not
use. A strategy qualifies when its validation had a positive compound return
over at least ``MIN_TRADES`` trades and an exit policy the agent lacks (for
example ATR trailing from trend-following v3); its win rate is shown, not
required (trend following wins less than half its trades by design).

Recommendations never change an action, size, confidence, genome or Risk
Guard input: the colony attaches them after the decision. A read failure is
recorded as unavailable and never fails the cycle.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row

KNOWLEDGE_RECOMMENDATIONS_VERSION = "knowledge-strategy-recommendations-v1"
MIN_TRADES = 30
MAX_EVIDENCE_ROWS = 200
AUTHORITY = {
    "decision_effect": "none_observational_v1",
    "genome_mutation_allowed": False,
    "risk_guard_mutation_allowed": False,
    "paper_mutation_allowed": False,
    "live_authority": False,
}


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def exit_policy_kind(genome: dict[str, Any] | None) -> str | None:
    """A short name for a genome's research exit policy, or None."""
    policy = (genome or {}).get("research_exit_policy")
    if not isinstance(policy, dict):
        return None
    if isinstance(policy.get("atr_trail"), dict):
        return "ATR-trailing"
    if policy.get("trail_pct") is not None:
        return "percent-trailing"
    if isinstance(policy.get("breakeven"), dict):
        return "breakeven"
    if isinstance(policy.get("partial_exit"), dict):
        return "partial-exit"
    return None


def build_strategy_recommendations(
    *,
    agent_genome: dict[str, Any],
    evidence: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Recommendations for one agent from knowledge evidence rows.

    ``evidence`` rows (newest first) carry ``knowledge_item_id``,
    ``lineage``, ``symbol_scope``, ``sample_size``, ``metrics`` and the
    validated ``genome``. The newest row per (lineage, symbol) counts.
    """
    own_lineage = str(agent_genome.get("lineage") or "")
    own_exit = exit_policy_kind(agent_genome)
    seen: set[tuple[str, str]] = set()
    recommendations = []
    for row in evidence:
        lineage = str(row.get("lineage") or "")
        symbols = row.get("symbol_scope") or []
        symbol = str(symbols[0]) if symbols else ""
        key = (lineage, symbol)
        if not lineage or key in seen:
            continue
        seen.add(key)
        if lineage == own_lineage:
            continue
        kind = exit_policy_kind(row.get("genome"))
        if kind is None or kind == own_exit:
            continue
        metrics = row.get("metrics") if isinstance(row.get("metrics"), dict) else {}
        trades = int(row.get("sample_size") or 0)
        compound = _decimal(metrics.get("compound_strategy_return_pct"))
        if trades < MIN_TRADES or compound is None or compound <= 0:
            continue
        win_rate = _decimal(metrics.get("win_rate_pct"))
        win_text = (
            f"win_rate {win_rate.quantize(Decimal('1'))}%"
            if win_rate is not None
            else "win_rate n/a"
        )
        recommendations.append(
            {
                "recommendation": (
                    f"consider {kind} from {lineage} "
                    f"({win_text}, {symbol or 'all symbols'})"
                ),
                "exit_policy": kind,
                "source_lineage": lineage,
                "symbol": symbol or None,
                "win_rate_pct": None if win_rate is None else str(win_rate),
                "compound_return_pct": str(compound),
                "trade_count": trades,
                "knowledge_item_id": str(row.get("knowledge_item_id") or ""),
            }
        )
    return recommendations


def recommendations_snapshot(
    *,
    agent_genome: dict[str, Any],
    evidence: list[dict[str, Any]] | None,
    unavailable_reason: str | None = None,
) -> dict[str, Any]:
    """The decision-snapshot block for one agent."""
    if evidence is None:
        return {
            "version": KNOWLEDGE_RECOMMENDATIONS_VERSION,
            "status": "unavailable",
            "reason": unavailable_reason or "not_loaded",
            "recommendations": [],
            "authority": dict(AUTHORITY),
        }
    return {
        "version": KNOWLEDGE_RECOMMENDATIONS_VERSION,
        "status": "available",
        "criteria": {
            "min_trades": MIN_TRADES,
            "compound_return_pct": "> 0",
            "exit_policy": "one the agent does not use",
        },
        "evidence_rows": len(evidence),
        "recommendations": build_strategy_recommendations(
            agent_genome=agent_genome, evidence=evidence
        ),
        "authority": dict(AUTHORITY),
    }


class PostgresKnowledgeRecommendationReader:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url, row_factory=dict_row
        )
        try:
            yield conn
        finally:
            await conn.close()

    async def latest_strategy_evidence(self) -> list[dict[str, Any]]:
        """Newest historical-validation aggregates with their genomes."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select ki.id as knowledge_item_id,
                           ki.lineage,
                           ki.symbol_scope,
                           ki.sample_size,
                           ki.metrics,
                           ki.created_at,
                           re.config_snapshot -> 'genome' as genome
                      from public.knowledge_items ki
                      join public.research_experiments re
                        on re.id::text = ki.source_id
                     where ki.knowledge_type = 'STRATEGY_HISTORICAL_VALIDATION'
                       and ki.source_kind = 'research_experiment'
                       and ki.evidence_state = 'OBSERVED'
                       and ki.claim ->> 'scope_kind' = 'aggregate'
                     order by ki.created_at desc, ki.id desc
                     limit %s
                    """,
                    (MAX_EVIDENCE_ROWS,),
                )
                return [dict(row) for row in await cur.fetchall()]
