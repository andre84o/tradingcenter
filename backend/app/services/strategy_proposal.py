from __future__ import annotations

import hashlib
import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class StrategyProposalError(RuntimeError):
    pass


PROPOSAL_POLICY_VERSION = "validated-candidate-challenger-v3"
AUTONOMOUS_PROPOSAL_POLICY_VERSION = "autonomous-evolution-challenger-v1"


def _fingerprint(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class PostgresStrategyProposalService:
    """Safely turns validated Research Learning candidates into challengers.

    This service has research authority only. It never creates PAPER shadow
    runs, changes PAPER agents, promotes a champion, or grants execution
    authority.
    """

    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for strategy proposals"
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

    async def create_next_validated_candidate(
        self,
        *,
        candidate_id: UUID | None = None,
    ) -> dict[str, Any] | None:
        """Create at most one immutable Strategy Version + Challenger.

        The candidate row is locked for the whole transaction. Database-level
        unique indexes on source_candidate_id provide a second idempotency
        barrier if another writer attempts the same promotion concurrently.
        """

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    candidate_filter = (
                        "and sc.id = %s"
                        if candidate_id is not None
                        else ""
                    )
                    await cur.execute(
                        f"""
                        select
                          sc.*,
                          rs.metadata as research_source_metadata
                          from public.strategy_candidates sc
                          join public.research_sources rs
                            on rs.id = sc.research_source_id
                         where sc.origin_type = 'research_source'
                           and sc.status = 'validated'
                           and sc.validation_summary->>'final_status' = 'validated'
                           and coalesce(
                                 (
                                   sc.validation_summary
                                     -> 'challenger_eligibility'
                                     ->> 'eligible'
                                 )::boolean,
                                 false
                               ) = true
                           and coalesce(
                                 rs.metadata
                                   -> 'rule_review_state'
                                   ->> 'status',
                                 'skipped'
                               ) in ('completed', 'skipped', 'failed')
                           and (
                                 select e.status
                                   from public.learning_evidence_policy_evaluations e
                                  where e.lineage = sc.lineage
                                    and e.strategy_version = any(
                                          array_remove(
                                            ARRAY[
                                              nullif(sc.genome->>'version', ''),
                                              nullif(sc.genome->>'lineage', ''),
                                              nullif(
                                                sc.validation_summary
                                                  ->>'strategy_version',
                                                ''
                                              ),
                                              nullif(sc.lineage, '')
                                            ],
                                            null
                                          )
                                        )
                                  order by e.created_at desc, e.id desc
                                  limit 1
                               ) = 'EVIDENCE_SUPPORTED'
                           {candidate_filter}
                         order by sc.created_at asc, sc.id asc
                         for update skip locked
                         limit 1
                        """,
                        (
                            (candidate_id,)
                            if candidate_id is not None
                            else ()
                        ),
                    )
                    row = await cur.fetchone()
                    if row is None:
                        return None

                    candidate = dict(row)
                    candidate_id = candidate["id"]
                    strategy_type = str(
                        candidate.get("strategy_type") or ""
                    ).strip()
                    lineage = str(
                        candidate.get("lineage") or ""
                    ).strip()
                    genome = (
                        candidate.get("genome")
                        if isinstance(candidate.get("genome"), dict)
                        else {}
                    )
                    validation_summary = (
                        candidate.get("validation_summary")
                        if isinstance(
                            candidate.get("validation_summary"),
                            dict,
                        )
                        else {}
                    )
                    evidence = (
                        candidate.get("evidence")
                        if isinstance(candidate.get("evidence"), dict)
                        else {}
                    )
                    hypothesis = (
                        candidate.get("hypothesis")
                        if isinstance(candidate.get("hypothesis"), dict)
                        else {}
                    )

                    if not strategy_type:
                        raise StrategyProposalError(
                            "Validated candidate has no strategy_type"
                        )
                    if not lineage:
                        raise StrategyProposalError(
                            "Validated candidate has no lineage"
                        )
                    if not genome:
                        raise StrategyProposalError(
                            "Validated candidate has no genome snapshot"
                        )

                    eligibility = validation_summary.get(
                        "challenger_eligibility"
                    )
                    if not isinstance(eligibility, dict):
                        raise StrategyProposalError(
                            "Validated candidate has no challenger eligibility"
                        )
                    if eligibility.get("eligible") is not True:
                        raise StrategyProposalError(
                            "Validated candidate is not challenger-eligible"
                        )

                    source_metadata = (
                        candidate.get("research_source_metadata")
                        if isinstance(
                            candidate.get("research_source_metadata"),
                            dict,
                        )
                        else {}
                    )
                    review_state = (
                        source_metadata.get("rule_review_state")
                        if isinstance(
                            source_metadata.get("rule_review_state"),
                            dict,
                        )
                        else {"status": "skipped"}
                    )

                    strategy_version_candidates = list(
                        dict.fromkeys(
                            str(value)
                            for value in (
                                genome.get("version"),
                                genome.get("lineage"),
                                validation_summary.get(
                                    "strategy_version"
                                ),
                                lineage,
                            )
                            if value
                        )
                    )
                    await cur.execute(
                        """
                        select *
                          from public.learning_evidence_policy_evaluations
                         where lineage = %s
                           and strategy_version = any(%s)
                         order by created_at desc, id desc
                         limit 1
                        """,
                        (lineage, strategy_version_candidates),
                    )
                    evidence_policy = await cur.fetchone()
                    if evidence_policy is None:
                        # Automatic proposals fail closed until the immutable
                        # replication policy explicitly evaluates this exact
                        # lineage/version.
                        return None
                    evidence_policy = dict(evidence_policy)
                    if evidence_policy.get("status") != "EVIDENCE_SUPPORTED":
                        # Latest compatible evidence wins. Never resurrect an
                        # older supported evaluation after newer evidence
                        # becomes insufficient or data-quality blocked.
                        return None
                    evidence_policy_snapshot = {
                        "id": str(evidence_policy["id"]),
                        "created_at": (
                            evidence_policy["created_at"].isoformat()
                            if evidence_policy.get("created_at")
                            else None
                        ),
                        "learning_analysis_run_id": str(
                            evidence_policy["learning_analysis_run_id"]
                        ),
                        "evidence_policy_version": evidence_policy[
                            "evidence_policy_version"
                        ],
                        "evidence_set_fingerprint": evidence_policy[
                            "evidence_set_fingerprint"
                        ],
                        "status": evidence_policy["status"],
                        "lineage": evidence_policy.get("lineage"),
                        "strategy_version": evidence_policy.get(
                            "strategy_version"
                        ),
                        "primary_symbol": evidence_policy.get(
                            "primary_symbol"
                        ),
                        "analysis_run_ids": (
                            evidence_policy.get("analysis_run_ids") or []
                        ),
                        "policy_snapshot": (
                            evidence_policy.get("policy_snapshot") or {}
                        ),
                        "result_json": (
                            evidence_policy.get("result_json") or {}
                        ),
                    }

                    evidence_snapshot = {
                        "candidate_id": str(candidate_id),
                        "research_source_id": (
                            str(candidate["research_source_id"])
                            if candidate.get("research_source_id")
                            else None
                        ),
                        "strategy_type": strategy_type,
                        "lineage": lineage,
                        "genome": genome,
                        "hypothesis": hypothesis,
                        "evidence": evidence,
                        "validation_summary": validation_summary,
                        "rule_review_state": review_state,
                        "evidence_policy": evidence_policy_snapshot,
                    }
                    fingerprint = _fingerprint(evidence_snapshot)
                    version = f"candidate-{candidate_id}"

                    await cur.execute(
                        """
                        select sv.*, c.id as challenger_id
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
                        existing_row = dict(existing)
                        if existing_row.get("challenger_id") is None:
                            raise StrategyProposalError(
                                "Candidate already has a strategy version "
                                "without a challenger"
                            )
                        await cur.execute(
                            """
                            update public.strategy_candidates
                               set status = 'challenger',
                                   updated_at = now()
                             where id = %s
                               and status = 'validated'
                            """,
                            (candidate_id,),
                        )
                        return {
                            "created": False,
                            "candidate_id": candidate_id,
                            "strategy_version_id": existing_row["id"],
                            "challenger_id": existing_row["challenger_id"],
                            "evidence_fingerprint_sha256": fingerprint,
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
                    parent_champion_version_id = (
                        champion["strategy_version_id"]
                        if champion is not None
                        else None
                    )

                    provenance = {
                        "proposal_policy_version": PROPOSAL_POLICY_VERSION,
                        "source_kind": "strategy_candidate",
                        "source_candidate_id": str(candidate_id),
                        "research_source_id": (
                            str(candidate["research_source_id"])
                            if candidate.get("research_source_id")
                            else None
                        ),
                        "evidence_fingerprint_sha256": fingerprint,
                        "candidate_evidence": evidence,
                        "candidate_validation_summary": validation_summary,
                        "rule_review_state": review_state,
                        "evidence_policy": evidence_policy_snapshot,
                        "evidence_policy_required_for_proposal": True,
                        "paper_promotion_allowed": False,
                        "execution_authority": False,
                    }

                    await cur.execute(
                        """
                        insert into public.strategy_versions (
                          lineage,
                          version,
                          strategy_type,
                          parent_version_id,
                          source_candidate_id,
                          source_learning_analysis_run_id,
                          config_snapshot,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            lineage,
                            version,
                            strategy_type,
                            parent_champion_version_id,
                            candidate_id,
                            evidence_policy["learning_analysis_run_id"],
                            Jsonb(genome),
                            Jsonb(provenance),
                        ),
                    )
                    strategy_version = dict(await cur.fetchone())

                    await cur.execute(
                        """
                        insert into public.challengers (
                          strategy_version_id,
                          parent_champion_version_id,
                          source_kind,
                          source_candidate_id,
                          source_learning_analysis_run_id,
                          hypothesis,
                          provenance
                        )
                        values (
                          %s, %s, 'strategy_candidate', %s, %s, %s, %s
                        )
                        returning *
                        """,
                        (
                            strategy_version["id"],
                            parent_champion_version_id,
                            candidate_id,
                            evidence_policy["learning_analysis_run_id"],
                            Jsonb(hypothesis),
                            Jsonb(provenance),
                        ),
                    )
                    challenger = dict(await cur.fetchone())

                    source_ref = {
                        "candidate_id": str(candidate_id),
                        "research_source_id": (
                            str(candidate["research_source_id"])
                            if candidate.get("research_source_id")
                            else None
                        ),
                        "evidence_fingerprint_sha256": fingerprint,
                        "proposal_policy_version": PROPOSAL_POLICY_VERSION,
                        "evidence_policy_evaluation_id": str(
                            evidence_policy["id"]
                        ),
                        "evidence_policy_fingerprint": evidence_policy[
                            "evidence_set_fingerprint"
                        ],
                    }
                    await cur.executemany(
                        """
                        insert into public.challenger_events (
                          challenger_id,
                          event_type,
                          source,
                          source_ref,
                          reason_details
                        )
                        values (%s, %s, 'research', %s, %s)
                        """,
                        [
                            (
                                challenger["id"],
                                "created",
                                Jsonb(source_ref),
                                Jsonb(
                                    {
                                        "paper_promotion_allowed": False,
                                        "execution_authority": False,
                                    }
                                ),
                            ),
                            (
                                challenger["id"],
                                "validation_passed",
                                Jsonb(source_ref),
                                Jsonb(
                                    {
                                        "validation_status": "validated",
                                    }
                                ),
                            ),
                            (
                                challenger["id"],
                                "marked_eligible",
                                Jsonb(source_ref),
                                Jsonb(
                                    {
                                        "challenger_eligibility": eligibility,
                                    }
                                ),
                            ),
                        ],
                    )

                    await cur.execute(
                        """
                        update public.strategy_candidates
                           set status = 'challenger',
                               updated_at = now()
                         where id = %s
                           and status = 'validated'
                        """,
                        (candidate_id,),
                    )

                    return {
                        "created": True,
                        "candidate_id": candidate_id,
                        "strategy_version_id": strategy_version["id"],
                        "challenger_id": challenger["id"],
                        "parent_champion_version_id": (
                            parent_champion_version_id
                        ),
                        "evidence_fingerprint_sha256": fingerprint,
                        "evidence_policy_evaluation_id": evidence_policy["id"],
                    }
        except StrategyProposalError:
            raise
        except Exception as exc:
            raise StrategyProposalError(
                f"Validated candidate proposal failed: {exc}"
            ) from exc

    async def create_from_autonomous_evolution(
        self,
        *,
        bridge_input: dict[str, Any],
    ) -> dict[str, Any]:
        """Turn a fully gated autonomous SUCCESS into one Challenger.

        Same canonical registry as validated research candidates:
        immutable strategy_versions row, challengers row (source_kind
        'autonomous_evolution') and append-only created ->
        validation_passed -> marked_eligible events. The readiness gate is
        re-evaluated inside the transaction against the *latest* Evidence
        Policy row for the exact child identity, so stale support is never
        used. Unique indexes on the autonomous evolution fingerprint, on
        (lineage, version) and on source_candidate_id make retries, restarts
        and concurrent workers idempotent. No PAPER/LIVE authority is
        granted; PAPER Shadow and Promotion Gate remain downstream.
        """

        from app.services.autonomous_challenger_bridge import (
            READY,
            authority as bridge_authority,
            evaluate_challenger_readiness,
        )
        from app.services.knowledge_bank import (
            canonical_fingerprint,
            to_json_compatible,
        )

        fingerprint = str(
            bridge_input.get("autonomous_evolution_fingerprint") or ""
        ).strip()
        lineage = str(bridge_input.get("lineage") or "").strip()
        strategy_type = str(bridge_input.get("strategy_type") or "").strip()
        child = (
            bridge_input.get("child")
            if isinstance(bridge_input.get("child"), dict)
            else {}
        )
        parent = (
            bridge_input.get("parent")
            if isinstance(bridge_input.get("parent"), dict)
            else {}
        )
        source = (
            bridge_input.get("source")
            if isinstance(bridge_input.get("source"), dict)
            else {}
        )
        child_version = str(child.get("strategy_version") or "").strip()
        if not fingerprint or not lineage or not strategy_type:
            raise StrategyProposalError(
                "Autonomous bridge input is missing identity"
            )

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        ("autonomous-challenger:" + fingerprint,),
                    )
                    await cur.execute(
                        """
                        select sv.id, c.id as challenger_id
                          from public.strategy_versions sv
                          left join public.challengers c
                            on c.strategy_version_id = sv.id
                         where sv.provenance
                               ->>'autonomous_evolution_fingerprint' = %s
                         limit 1
                        """,
                        (fingerprint,),
                    )
                    existing = await cur.fetchone()
                    if existing is not None:
                        if existing.get("challenger_id") is None:
                            raise StrategyProposalError(
                                "Autonomous strategy version exists "
                                "without a challenger"
                            )
                        return {
                            "created": False,
                            "status": "EXISTING",
                            "reason": "already_bridged",
                            "strategy_version_id": existing["id"],
                            "challenger_id": existing["challenger_id"],
                        }

                    evidence_policy = None
                    if child_version:
                        await cur.execute(
                            """
                            select *
                              from public.learning_evidence_policy_evaluations
                             where lineage = %s
                               and strategy_version = %s
                             order by created_at desc, id desc
                             limit 1
                            """,
                            (lineage, child_version),
                        )
                        row = await cur.fetchone()
                        evidence_policy = dict(row) if row else None

                    readiness = evaluate_challenger_readiness(
                        bridge_input=bridge_input,
                        evidence_policy=evidence_policy,
                    )
                    if readiness["status"] != READY:
                        return {
                            "created": False,
                            "status": readiness["status"],
                            "reason": readiness["reason"],
                            "readiness": readiness,
                        }
                    if evidence_policy is None:
                        raise StrategyProposalError(
                            "READY readiness requires Evidence Policy support"
                        )

                    await cur.execute(
                        """
                        select sv.id, c.id as challenger_id
                          from public.strategy_versions sv
                          left join public.challengers c
                            on c.strategy_version_id = sv.id
                         where sv.lineage = %s
                           and sv.version = %s
                         limit 1
                        """,
                        (lineage, child_version),
                    )
                    same_child = await cur.fetchone()
                    if same_child is not None:
                        # Another evolution run already produced this exact
                        # child genome. Never create a second version.
                        return {
                            "created": False,
                            "status": "DUPLICATE_CHILD_GENOME",
                            "reason": "child_strategy_version_exists",
                            "strategy_version_id": same_child["id"],
                            "challenger_id": same_child.get(
                                "challenger_id"
                            ),
                        }

                    parent_genome = (
                        parent.get("genome")
                        if isinstance(parent.get("genome"), dict)
                        else {}
                    )
                    parent_fingerprint = str(
                        parent.get("genome_fingerprint") or ""
                    )
                    if canonical_fingerprint(parent_genome) != (
                        parent_fingerprint
                    ):
                        raise StrategyProposalError(
                            "Autonomous parent genome fingerprint mismatch"
                        )
                    parent_version_id = parent.get("strategy_version_id")
                    if not parent_version_id:
                        await cur.execute(
                            """
                            select id, config_snapshot
                              from public.strategy_versions
                             where lineage = %s
                             order by created_at asc, id asc
                             limit 500
                            """,
                            (lineage,),
                        )
                        for row in await cur.fetchall():
                            if canonical_fingerprint(
                                row.get("config_snapshot") or {}
                            ) == parent_fingerprint:
                                parent_version_id = row["id"]
                                break
                    if not parent_version_id:
                        # Freeze the canonical baseline as an immutable,
                        # authority-free parent Strategy Version.
                        baseline_version = (
                            f"baseline-{lineage}-{parent_fingerprint[:16]}"
                        )
                        await cur.execute(
                            """
                            insert into public.strategy_versions (
                              lineage,
                              version,
                              strategy_type,
                              config_snapshot,
                              provenance
                            )
                            values (%s, %s, %s, %s, %s)
                            on conflict (lineage, version) do nothing
                            """,
                            (
                                lineage,
                                baseline_version,
                                strategy_type,
                                Jsonb(parent_genome),
                                Jsonb(
                                    {
                                        "source_kind": (
                                            "canonical_strategy_baseline"
                                        ),
                                        "baseline_source": parent.get(
                                            "source"
                                        ),
                                        "genome_fingerprint": (
                                            parent_fingerprint
                                        ),
                                        "created_by": (
                                            AUTONOMOUS_PROPOSAL_POLICY_VERSION
                                        ),
                                        "paper_promotion_allowed": False,
                                        "execution_authority": False,
                                        "live_authority": False,
                                    }
                                ),
                            ),
                        )
                        await cur.execute(
                            """
                            select id
                              from public.strategy_versions
                             where lineage = %s and version = %s
                            """,
                            (lineage, baseline_version),
                        )
                        parent_version_id = (await cur.fetchone())["id"]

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
                    parent_champion_version_id = (
                        champion["strategy_version_id"]
                        if champion is not None
                        else None
                    )

                    evidence_policy_snapshot = {
                        "id": str(evidence_policy["id"]),
                        "created_at": (
                            evidence_policy["created_at"].isoformat()
                            if evidence_policy.get("created_at")
                            else None
                        ),
                        "learning_analysis_run_id": str(
                            evidence_policy["learning_analysis_run_id"]
                        ),
                        "evidence_policy_version": evidence_policy[
                            "evidence_policy_version"
                        ],
                        "evidence_set_fingerprint": evidence_policy[
                            "evidence_set_fingerprint"
                        ],
                        "status": evidence_policy["status"],
                        "lineage": evidence_policy.get("lineage"),
                        "strategy_version": evidence_policy.get(
                            "strategy_version"
                        ),
                        "primary_symbol": evidence_policy.get(
                            "primary_symbol"
                        ),
                        "analysis_run_ids": (
                            evidence_policy.get("analysis_run_ids") or []
                        ),
                        "policy_snapshot": (
                            evidence_policy.get("policy_snapshot") or {}
                        ),
                        "result_json": (
                            evidence_policy.get("result_json") or {}
                        ),
                    }
                    validation_summary = (
                        bridge_input.get("validation_summary")
                        if isinstance(
                            bridge_input.get("validation_summary"),
                            dict,
                        )
                        else {}
                    )
                    comparison = (
                        bridge_input.get("comparison")
                        if isinstance(bridge_input.get("comparison"), dict)
                        else {}
                    )
                    evidence_snapshot = to_json_compatible(
                        {
                            "autonomous_evolution_fingerprint": fingerprint,
                            "child_genome": child.get("genome") or {},
                            "comparison": comparison,
                            "validation_summary": validation_summary,
                            "readiness": readiness,
                            "evidence_policy": evidence_policy_snapshot,
                        }
                    )
                    evidence_fingerprint = _fingerprint(evidence_snapshot)
                    source_candidate_id = source.get("source_candidate_id")
                    provenance = to_json_compatible(
                        {
                            "proposal_policy_version": (
                                AUTONOMOUS_PROPOSAL_POLICY_VERSION
                            ),
                            "source_kind": "autonomous_evolution",
                            "autonomous_evolution_fingerprint": fingerprint,
                            "bridge_version": bridge_input.get(
                                "bridge_version"
                            ),
                            "evolution_run_id": bridge_input.get(
                                "evolution_run_id"
                            ),
                            "evolution_track": bridge_input.get(
                                "evolution_track"
                            ),
                            "source_candidate_id": source_candidate_id,
                            "source_hypothesis_identity_fingerprint": (
                                source.get("hypothesis_identity_fingerprint")
                            ),
                            "source_trigger_fingerprint": source.get(
                                "trigger_fingerprint"
                            ),
                            "source_synthesis_fingerprint": source.get(
                                "synthesis_fingerprint"
                            ),
                            "source_knowledge_item_ids": list(
                                source.get("source_knowledge_item_ids")
                                or []
                            ),
                            "parent_strategy_version_id": str(
                                parent_version_id
                            ),
                            "parent_genome_fingerprint": parent_fingerprint,
                            "child_genome_fingerprint": child.get(
                                "genome_fingerprint"
                            ),
                            "mutation": child.get("mutation") or {},
                            "comparison_fingerprint": comparison.get(
                                "comparison_fingerprint"
                            ),
                            "validation_protocols": (
                                (bridge_input.get("validation") or {}).get(
                                    "validation_protocols"
                                )
                            ),
                            "execution_protocol": (
                                (bridge_input.get("validation") or {}).get(
                                    "execution_protocol"
                                )
                            ),
                            "experiments": (
                                (bridge_input.get("validation") or {}).get(
                                    "experiments"
                                )
                            ),
                            "selection_trial_count": (
                                (bridge_input.get("validation") or {}).get(
                                    "selection_trial_count"
                                )
                            ),
                            "readiness": readiness,
                            "evidence_fingerprint_sha256": (
                                evidence_fingerprint
                            ),
                            "candidate_validation_summary": (
                                validation_summary
                            ),
                            "evidence_policy": evidence_policy_snapshot,
                            "evidence_policy_identity": {
                                "lineage": lineage,
                                "strategy_version": child_version,
                                "exact_match_required": True,
                            },
                            "evidence_policy_required_for_proposal": True,
                            "authority": bridge_authority(),
                            "paper_promotion_allowed": False,
                            "execution_authority": False,
                            "live_authority": False,
                        }
                    )

                    await cur.execute(
                        """
                        insert into public.strategy_versions (
                          lineage,
                          version,
                          strategy_type,
                          parent_version_id,
                          source_candidate_id,
                          source_learning_analysis_run_id,
                          config_snapshot,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            lineage,
                            child_version,
                            strategy_type,
                            parent_version_id,
                            source_candidate_id,
                            evidence_policy["learning_analysis_run_id"],
                            Jsonb(child.get("genome") or {}),
                            Jsonb(provenance),
                        ),
                    )
                    strategy_version = dict(await cur.fetchone())
                    hypothesis = to_json_compatible(
                        {
                            "source": "autonomous_strategy_evolution",
                            "evolution_track": bridge_input.get(
                                "evolution_track"
                            ),
                            "mutation": child.get("mutation") or {},
                            "hypothesis_identity_fingerprint": source.get(
                                "hypothesis_identity_fingerprint"
                            ),
                        }
                    )
                    await cur.execute(
                        """
                        insert into public.challengers (
                          strategy_version_id,
                          parent_champion_version_id,
                          source_kind,
                          source_candidate_id,
                          source_learning_analysis_run_id,
                          hypothesis,
                          provenance
                        )
                        values (
                          %s, %s, 'autonomous_evolution', %s, %s, %s, %s
                        )
                        returning *
                        """,
                        (
                            strategy_version["id"],
                            parent_champion_version_id,
                            source_candidate_id,
                            evidence_policy["learning_analysis_run_id"],
                            Jsonb(hypothesis),
                            Jsonb(provenance),
                        ),
                    )
                    challenger = dict(await cur.fetchone())

                    source_ref = {
                        "autonomous_evolution_fingerprint": fingerprint,
                        "evolution_run_id": bridge_input.get(
                            "evolution_run_id"
                        ),
                        "source_candidate_id": source_candidate_id,
                        "evidence_fingerprint_sha256": evidence_fingerprint,
                        "proposal_policy_version": (
                            AUTONOMOUS_PROPOSAL_POLICY_VERSION
                        ),
                        "evidence_policy_evaluation_id": str(
                            evidence_policy["id"]
                        ),
                        "readiness_fingerprint": readiness[
                            "readiness_fingerprint"
                        ],
                    }
                    await cur.executemany(
                        """
                        insert into public.challenger_events (
                          challenger_id,
                          event_type,
                          source,
                          source_ref,
                          reason_details
                        )
                        values (%s, %s, 'research', %s, %s)
                        """,
                        [
                            (
                                challenger["id"],
                                "created",
                                Jsonb(source_ref),
                                Jsonb(
                                    {
                                        "paper_promotion_allowed": False,
                                        "execution_authority": False,
                                        "live_authority": False,
                                    }
                                ),
                            ),
                            (
                                challenger["id"],
                                "validation_passed",
                                Jsonb(source_ref),
                                Jsonb(
                                    {
                                        "validation_status": "validated",
                                        "locked_order_passed": readiness[
                                            "locked_order"
                                        ],
                                    }
                                ),
                            ),
                            (
                                challenger["id"],
                                "marked_eligible",
                                Jsonb(source_ref),
                                Jsonb(
                                    to_json_compatible(
                                        {
                                            "challenger_eligibility": (
                                                validation_summary.get(
                                                    "challenger_eligibility"
                                                )
                                            ),
                                            "next_stage": "paper_shadow",
                                        }
                                    )
                                ),
                            ),
                        ],
                    )

                    experiments = (
                        (bridge_input.get("validation") or {}).get(
                            "experiments"
                        )
                        or {}
                    )
                    links: list[tuple[Any, ...]] = []
                    for role, purpose in (
                        ("child", "historical_validation"),
                        ("parent", "benchmark"),
                    ):
                        for stage, by_symbol in (
                            experiments.get(role) or {}
                        ).items():
                            for symbol, experiment_id in (
                                by_symbol or {}
                            ).items():
                                if experiment_id:
                                    links.append(
                                        (
                                            challenger["id"],
                                            UUID(str(experiment_id)),
                                            purpose,
                                            Jsonb(
                                                {
                                                    "role": role,
                                                    "stage": stage,
                                                    "symbol": symbol,
                                                    "autonomous_evolution_fingerprint": fingerprint,
                                                }
                                            ),
                                        )
                                    )
                    if links:
                        await cur.executemany(
                            """
                            insert into public.challenger_research_experiments (
                              challenger_id,
                              research_experiment_id,
                              purpose,
                              provenance
                            )
                            values (%s, %s, %s, %s)
                            on conflict do nothing
                            """,
                            links,
                        )

                    if source_candidate_id:
                        await cur.execute(
                            """
                            update public.strategy_candidates
                               set status = 'challenger',
                                   updated_at = now()
                             where id = %s
                               and origin_type = 'post_trade'
                               and status = 'validated'
                            """,
                            (UUID(str(source_candidate_id)),),
                        )

                    return {
                        "created": True,
                        "status": "CREATED",
                        "reason": readiness["reason"],
                        "strategy_version_id": strategy_version["id"],
                        "challenger_id": challenger["id"],
                        "parent_strategy_version_id": parent_version_id,
                        "parent_champion_version_id": (
                            parent_champion_version_id
                        ),
                        "evidence_fingerprint_sha256": evidence_fingerprint,
                        "readiness": readiness,
                    }
        except StrategyProposalError:
            raise
        except Exception as exc:
            raise StrategyProposalError(
                f"Autonomous evolution proposal failed: {exc}"
            ) from exc
