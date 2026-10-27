"""Operator path: a validated manual candidate becomes a Challenger.

Decision 2026-10-20. Manual candidates (``origin_type = 'manual'``, e.g.
trend-following v3 created by the research scripts) can never reach the
Challenger Registry automatically: ``strategy_proposal`` takes research-source
candidates only and requires an ``EVIDENCE_SUPPORTED`` Evidence Policy
evaluation, which needs PAPER outcomes the candidate cannot have before it is
a Challenger.

This path is a gate the operator opens, not a bypass. It requires:

- an explicit operator approval, an operator id and a written motivation;
- ``strategy_candidates.status = 'validated'`` with a ``final_status`` of
  ``validated`` and an eligible ``challenger-eligibility-v2`` verdict;
- at least one symbol whose annualized window Sharpe is >= 0.5;
- ``origin_type = 'manual'`` and a ``research_rule_spec_v1`` genome that
  PAPER can run (``paper_runtime_compatibility``).

It creates the same immutable rows as the automatic path (Strategy Version,
Challenger with ``source_kind = 'manual'``, append-only created ->
validation_passed -> marked_eligible events) and records the operator
decision in the Challenger provenance and the events. In place of the
missing Evidence Policy evaluation it records a substitute that Promotion
Gate honours only while no evaluation exists for the lineage: the Challenger
must still pass PAPER Shadow and every other Promotion Gate check. It never
sets ``promotion_evidence_override`` and grants no PAPER or LIVE authority.

Autonomous chain (owner decision 2026-10-27, "the whole system is
self-running"): ``promote_autonomously`` takes the same path with a
``system_decision`` in place of the operator's. The refusals are identical
(``manual_promotion_refusals``), the substitute is the same, and the
decision carries the fingerprint of the validation it rests on. A candidate
whose strategy failed in PAPER (``strategy_paper_verdicts``) is never
promoted again. The paper-shadow worker runs it behind
``AUTONOMOUS_CHALLENGER_PROMOTION_ENABLED``.
"""

from __future__ import annotations

import hashlib
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.paper_activation import paper_runtime_compatibility
from app.services.strategy_registry import RESEARCH_RULE_SPEC_V1

OPERATOR_MANUAL_PROMOTION_VERSION = "operator-manual-challenger-v1"
EVIDENCE_POLICY_SUBSTITUTE = "paper_shadow_and_promotion_gate"
REQUIRED_ELIGIBILITY_VERSION = "challenger-eligibility-v2"
MIN_SYMBOL_SHARPE = Decimal("0.5")


class OperatorManualChallengerError(RuntimeError):
    pass


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def qualifying_symbols(eligibility: dict[str, Any]) -> dict[str, str]:
    """Symbols whose window Sharpe clears 0.5, as ``{symbol: sharpe}``.

    Per-symbol verdicts (``symbol_mode = per_symbol``) count only validated
    symbols; otherwise the risk-adjusted Sharpe of every evaluated symbol.
    """
    found: dict[str, str] = {}
    if eligibility.get("symbol_mode") == "per_symbol":
        for row in eligibility.get("symbols") or []:
            if not isinstance(row, dict) or row.get("status") != "validated":
                continue
            sharpe = _decimal(row.get("window_sharpe"))
            if sharpe is not None and sharpe >= MIN_SYMBOL_SHARPE:
                found[str(row["symbol"])] = str(sharpe)
        return found
    sharpe_check = (eligibility.get("risk_adjusted_checks") or {}).get(
        "minimum_window_sharpe"
    ) or {}
    for symbol, value in (sharpe_check.get("per_symbol") or {}).items():
        sharpe = _decimal(value)
        if sharpe is not None and sharpe >= MIN_SYMBOL_SHARPE:
            found[str(symbol)] = str(sharpe)
    return found


AUTONOMOUS_PROMOTION_VERSION = "autonomous-challenger-promotion-v1"
SYSTEM_ACTOR = "system:autonomous-chain"


def manual_promotion_refusals(candidate: dict[str, Any]) -> list[str]:
    """Why a candidate may not take the operator path ([] when it may)."""
    reasons: list[str] = []
    summary = (
        candidate.get("validation_summary")
        if isinstance(candidate.get("validation_summary"), dict)
        else {}
    )
    eligibility = (
        summary.get("challenger_eligibility")
        if isinstance(summary.get("challenger_eligibility"), dict)
        else {}
    )
    genome = (
        candidate.get("genome")
        if isinstance(candidate.get("genome"), dict)
        else {}
    )
    if str(candidate.get("origin_type") or "") != "manual":
        reasons.append("not_a_manual_candidate")
    if str(candidate.get("status") or "") != "validated":
        reasons.append(f"status_{candidate.get('status')}_not_validated")
    if summary.get("final_status") != "validated":
        reasons.append("validation_summary_not_validated")
    version = summary.get("challenger_eligibility_version") or eligibility.get(
        "version"
    )
    if version != REQUIRED_ELIGIBILITY_VERSION:
        reasons.append("challenger_eligibility_not_v2")
    if eligibility.get("eligible") is not True:
        reasons.append("challenger_eligibility_not_eligible")
    if not qualifying_symbols(eligibility):
        reasons.append("no_symbol_with_window_sharpe_gte_0_5")
    strategy_type = str(candidate.get("strategy_type") or "")
    if strategy_type != RESEARCH_RULE_SPEC_V1.strategy_type:
        reasons.append("only_research_rule_spec_v1_candidates")
    elif genome:
        compatible, incompatible = paper_runtime_compatibility(
            genome=genome, strategy_type=strategy_type
        )
        if not compatible:
            reasons.extend(f"paper_incompatible:{r}" for r in incompatible)
    if not genome:
        reasons.append("no_genome_snapshot")
    if not str(candidate.get("lineage") or "").strip():
        reasons.append("no_lineage")
    return reasons


def _fingerprint(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class PostgresOperatorManualChallengerService:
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
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def plan(self, *, candidate_id: UUID) -> dict[str, Any]:
        """Read-only: whether the candidate may take the operator path."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select * from public.strategy_candidates where id = %s",
                    (candidate_id,),
                )
                row = await cur.fetchone()
        if row is None:
            raise OperatorManualChallengerError("Unknown candidate")
        candidate = dict(row)
        eligibility = (
            (candidate.get("validation_summary") or {}).get(
                "challenger_eligibility"
            )
            or {}
        )
        refusals = manual_promotion_refusals(candidate)
        return {
            "candidate_id": str(candidate_id),
            "lineage": candidate.get("lineage"),
            "status": candidate.get("status"),
            "origin_type": candidate.get("origin_type"),
            "allowed": not refusals,
            "refusals": refusals,
            "qualifying_symbols": qualifying_symbols(eligibility),
        }

    async def promote(
        self,
        *,
        candidate_id: UUID,
        operator_id: str,
        motivation: str,
        operator_approved: bool,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if operator_approved is not True:
            raise OperatorManualChallengerError(
                "Explicit operator approval is required"
            )
        operator_id = str(operator_id or "").strip()
        motivation = str(motivation or "").strip()
        if not operator_id:
            raise OperatorManualChallengerError("operator_id is required")
        if len(motivation) < 10:
            raise OperatorManualChallengerError(
                "A written motivation (at least 10 characters) is required"
            )
        decided_at = (now or datetime.now(timezone.utc)).isoformat()
        return await self._promote(
            candidate_id=candidate_id,
            decision_key="operator_decision",
            decision_base={
                "policy_version": OPERATOR_MANUAL_PROMOTION_VERSION,
                "operator_id": operator_id,
                "decided_at": decided_at,
                "motivation": motivation,
                "operator_approved": True,
            },
            policy_version=OPERATOR_MANUAL_PROMOTION_VERSION,
            actor=operator_id,
        )

    async def promote_autonomously(
        self,
        *,
        candidate_id: UUID,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """The system's promotion of a validated candidate (no person).

        Same refusals, same substitute; the decision records the actor and
        a fingerprint of the validation summary it rests on.
        """
        decided_at = (now or datetime.now(timezone.utc)).isoformat()
        return await self._promote(
            candidate_id=candidate_id,
            decision_key="system_decision",
            decision_base={
                "policy_version": AUTONOMOUS_PROMOTION_VERSION,
                "actor": SYSTEM_ACTOR,
                "decided_at": decided_at,
                "basis": (
                    "the candidate passed the unchanged challenger gate "
                    "(full validation on BTC/USD and ETH/USD); PAPER Shadow "
                    "and the Promotion Gate decide the rest"
                ),
                "system_approved": True,
            },
            policy_version=AUTONOMOUS_PROMOTION_VERSION,
            actor=SYSTEM_ACTOR,
        )

    async def list_promotable_candidates(
        self, *, limit: int = 10
    ) -> list[dict[str, Any]]:
        """Validated candidates with no strategy version and no PAPER
        failure verdict, newest first; each still has to pass
        ``manual_promotion_refusals``."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select c.*
                      from public.strategy_candidates c
                     where c.status = 'validated'
                       and c.origin_type = 'manual'
                       and c.strategy_type = %s
                       and not exists (
                         select 1 from public.strategy_versions sv
                          where sv.source_candidate_id = c.id
                       )
                       and not exists (
                         select 1 from public.strategy_paper_verdicts v
                          where v.candidate_id = c.id
                       )
                     order by c.updated_at desc, c.id
                     limit %s
                    """,
                    (RESEARCH_RULE_SPEC_V1.strategy_type, limit),
                )
                rows = [dict(row) for row in await cur.fetchall()]
        return [row for row in rows if not manual_promotion_refusals(row)]

    async def _promote(
        self,
        *,
        candidate_id: UUID,
        decision_key: str,
        decision_base: dict[str, Any],
        policy_version: str,
        actor: str,
    ) -> dict[str, Any]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.strategy_candidates
                     where id = %s
                     for update
                    """,
                    (candidate_id,),
                )
                row = await cur.fetchone()
                if row is None:
                    raise OperatorManualChallengerError("Unknown candidate")
                candidate = dict(row)
                await cur.execute(
                    "select 1 from public.strategy_paper_verdicts where candidate_id = %s limit 1",
                    (candidate_id,),
                )
                if await cur.fetchone() is not None:
                    raise OperatorManualChallengerError(
                        "Candidate's strategy failed in PAPER and is never promoted again"
                    )

                await cur.execute(
                    """
                    select sv.id as strategy_version_id,
                           c.id as challenger_id
                      from public.strategy_versions sv
                      left join public.challengers c
                        on c.strategy_version_id = sv.id
                     where sv.source_candidate_id = %s
                     limit 1
                    """,
                    (candidate_id,),
                )
                existing = await cur.fetchone()
                if existing is not None:
                    if existing["challenger_id"] is None:
                        raise OperatorManualChallengerError(
                            "Candidate already has a strategy version "
                            "without a challenger"
                        )
                    return {
                        "created": False,
                        "candidate_id": str(candidate_id),
                        "strategy_version_id": str(
                            existing["strategy_version_id"]
                        ),
                        "challenger_id": str(existing["challenger_id"]),
                    }

                refusals = manual_promotion_refusals(candidate)
                if refusals:
                    raise OperatorManualChallengerError(
                        "Candidate may not take the operator path: "
                        + ",".join(refusals)
                    )

                summary = candidate["validation_summary"]
                eligibility = summary["challenger_eligibility"]
                symbols = qualifying_symbols(eligibility)
                lineage = str(candidate["lineage"]).strip()
                genome = candidate["genome"]
                strategy_type = str(candidate["strategy_type"])
                decision = {
                    **decision_base,
                    "candidate_id": str(candidate_id),
                    "challenger_eligibility_version": (
                        REQUIRED_ELIGIBILITY_VERSION
                    ),
                    "symbol_mode": eligibility.get("symbol_mode", "all"),
                    "symbols": symbols,
                    "min_symbol_window_sharpe": str(MIN_SYMBOL_SHARPE),
                    "evidence_policy_substitute": EVIDENCE_POLICY_SUBSTITUTE,
                }
                if decision_key == "system_decision":
                    decision["validation_fingerprint_sha256"] = _fingerprint(
                        {"genome": genome, "validation_summary": summary}
                    )
                fingerprint = _fingerprint(
                    {
                        decision_key: decision,
                        "genome": genome,
                        "validation_summary": summary,
                    }
                )
                decided_at = str(decision["decided_at"])
                provenance = {
                    "proposal_policy_version": policy_version,
                    "source_kind": "manual",
                    "source_candidate_id": str(candidate_id),
                    "evidence_fingerprint_sha256": fingerprint,
                    "candidate_evidence": candidate.get("evidence") or {},
                    "candidate_validation_summary": summary,
                    decision_key: decision,
                    "decision_actor": actor,
                    # Promotion Gate: in place of a missing Evidence Policy
                    # evaluation, PAPER Shadow and every other gate check
                    # decide. Never a promotion_evidence_override.
                    "evidence_policy_substitute": {
                        "kind": EVIDENCE_POLICY_SUBSTITUTE,
                        "policy_version": policy_version,
                        "applies_only_without_evaluation": True,
                    },
                    "evidence_policy_required_for_proposal": False,
                    "paper_promotion_allowed": False,
                    "execution_authority": False,
                }

                await cur.execute(
                    """
                    select ch.strategy_version_id
                      from public.champion_history ch
                      join public.strategy_versions sv
                        on sv.id = ch.strategy_version_id
                     where sv.strategy_type = %s
                     order by ch.created_at desc, ch.id desc
                     limit 1
                    """,
                    (strategy_type,),
                )
                champion = await cur.fetchone()
                parent = (
                    champion["strategy_version_id"]
                    if champion is not None
                    else None
                )
                await cur.execute(
                    """
                    insert into public.strategy_versions (
                      lineage, version, strategy_type, parent_version_id,
                      source_candidate_id, config_snapshot, provenance
                    )
                    values (%s, %s, %s, %s, %s, %s, %s)
                    returning id
                    """,
                    (
                        lineage,
                        f"candidate-{candidate_id}",
                        strategy_type,
                        parent,
                        candidate_id,
                        Jsonb(genome),
                        Jsonb(provenance),
                    ),
                )
                strategy_version_id = (await cur.fetchone())["id"]
                await cur.execute(
                    """
                    insert into public.challengers (
                      strategy_version_id, parent_champion_version_id,
                      source_kind, source_candidate_id, hypothesis,
                      provenance
                    )
                    values (%s, %s, 'manual', %s, %s, %s)
                    returning id
                    """,
                    (
                        strategy_version_id,
                        parent,
                        candidate_id,
                        Jsonb(candidate.get("hypothesis") or {}),
                        Jsonb(provenance),
                    ),
                )
                challenger_id = (await cur.fetchone())["id"]
                source_ref = {
                    "candidate_id": str(candidate_id),
                    "proposal_policy_version": policy_version,
                    "evidence_fingerprint_sha256": fingerprint,
                    "actor": actor,
                    "decided_at": decided_at,
                }
                await cur.executemany(
                    """
                    insert into public.challenger_events (
                      challenger_id, event_type, source, source_ref,
                      reason_details
                    )
                    values (%s, %s, 'manual', %s, %s)
                    """,
                    [
                        (
                            challenger_id,
                            "created",
                            Jsonb(source_ref),
                            Jsonb({decision_key: decision}),
                        ),
                        (
                            challenger_id,
                            "validation_passed",
                            Jsonb(source_ref),
                            Jsonb({"validation_status": "validated"}),
                        ),
                        (
                            challenger_id,
                            "marked_eligible",
                            Jsonb(source_ref),
                            Jsonb({"challenger_eligibility": eligibility}),
                        ),
                    ],
                )
                await cur.execute(
                    """
                    update public.strategy_candidates
                       set status = 'challenger', updated_at = now()
                     where id = %s and status = 'validated'
                    """,
                    (candidate_id,),
                )
                return {
                    "created": True,
                    "candidate_id": str(candidate_id),
                    "strategy_version_id": str(strategy_version_id),
                    "challenger_id": str(challenger_id),
                    "parent_champion_version_id": (
                        str(parent) if parent else None
                    ),
                    decision_key: decision,
                    "evidence_fingerprint_sha256": fingerprint,
                }
