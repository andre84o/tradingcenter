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
