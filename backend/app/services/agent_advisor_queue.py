"""Hand one advisor recommendation to the existing validation chain.

Queueing is an explicit operator action, default off through
``ADVISOR_VALIDATION_QUEUE_ENABLED``. It persists a post_trade candidate and
one ``parameter_genome`` evolution run with the same hypothesis identity
the autonomous track uses. Nothing is executed here: the isolated research
runner performs the bounded discovery/holdout sweep later, and only when
``RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED`` is on. No genome, threshold,
Risk Guard, PAPER, Champion or LIVE state is touched.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from app.services.agent_advisor_retry import build_retry_candidate
from app.services.agent_recommendations import (
    MECHANISM_PARAMETER_TRACK,
    STATUS_NOT_QUEUED,
)
from app.services.autonomous_strategy_evolution import (
    MUTATION_KIND_CATEGORICAL,
    MUTATION_KIND_NUMERIC,
    build_advisor_parameter_candidate,
)
from app.services.knowledge_bank import to_json_compatible


class AdvisorQueueBlocked(RuntimeError):
    """The recommendation cannot be queued; the message names the reason."""


def _authority() -> dict[str, bool]:
    return {
        "execution_authority": False,
        "genome_mutation": False,
        "threshold_mutation": False,
        "promotion_authority": False,
        "paper_live_mutation": False,
        "runs_historical_validation_now": False,
    }


async def queue_recommendation_validation(
    *,
    recommendation: dict[str, Any],
    queue_enabled: bool,
    candidate_repository: Any,
    evolution_repository: Any,
) -> dict[str, Any]:
    if not queue_enabled:
        raise AdvisorQueueBlocked(
            "ADVISOR_VALIDATION_QUEUE_ENABLED is false"
        )
    validation = recommendation.get("validation") or {}
    change = recommendation.get("proposed_change") or {}
    if validation.get("mechanism") != MECHANISM_PARAMETER_TRACK:
        raise AdvisorQueueBlocked(
            "Only parameter-track recommendations can be queued"
        )
    blockers = list(validation.get("blockers") or [])
    if blockers:
        raise AdvisorQueueBlocked("Recommendation is blocked: " + ", ".join(blockers))
    if validation.get("status") != STATUS_NOT_QUEUED:
        return {
            "status": "existing",
            "validation_status": validation.get("status"),
            "evolution_run_id": validation.get("run_id"),
            "candidate_id": validation.get("candidate_id"),
            "hypothesis_identity_fingerprint": validation.get(
                "hypothesis_identity_fingerprint"
            ),
            "authority": _authority(),
        }

    if recommendation.get("insufficient_evidence"):
        raise AdvisorQueueBlocked(
            "Insufficient evidence: observation-only recommendation cannot "
            "create a validation run"
        )

    kind = str(change.get("kind") or "")
    mutation_kind = (
        MUTATION_KIND_NUMERIC
        if kind == "numeric_parameter"
        else MUTATION_KIND_CATEGORICAL
        if kind == "categorical_score_normalization"
        else None
    )
    if mutation_kind is None:
        raise AdvisorQueueBlocked(f"Unsupported proposed change kind={kind or 'missing'}")

    built = build_advisor_parameter_candidate(
        lineage=str(recommendation.get("lineage") or ""),
        mutation_kind=mutation_kind,
        parameter=str(change.get("parameter") or ""),
        direction=str(change.get("direction") or ""),
        recommendation=recommendation,
    )
    if built["status"] != "candidate":
        raise AdvisorQueueBlocked(
            "Candidate could not be built: " + ", ".join(built.get("reasons") or [])
        )
    candidate = built["candidate"]
    identity = candidate["hypothesis_identity_fingerprint"]
    if validation.get("hypothesis_identity_fingerprint") not in {None, identity}:
        raise AdvisorQueueBlocked(
            "Hypothesis identity drifted between report and queue request"
        )

    existing_run = await evolution_repository.get_parameter_hypothesis_run(
        hypothesis_identity_fingerprint=identity
    )
    if existing_run is not None:
        return {
            "status": "existing",
            "validation_status": str(existing_run.get("status") or ""),
            "evolution_run_id": str(existing_run["id"]),
            "candidate_id": (
                str(existing_run.get("source_candidate_id"))
                if existing_run.get("source_candidate_id")
                else None
            ),
            "hypothesis_identity_fingerprint": identity,
            "authority": _authority(),
        }

    # Registry floors and recommendation evidence carry Decimals; persist
    # plain JSON so the payload round-trips identically for the runner.
    row, created = await candidate_repository.create_advisor_candidate(
        candidate_id=candidate["id"],
        hypothesis_identity_fingerprint=identity,
        title=candidate["title"],
        strategy_type=candidate["strategy_type"],
        lineage=candidate["lineage"],
        hypothesis=to_json_compatible(candidate["hypothesis"]),
        genome=to_json_compatible(candidate["genome"]),
        evidence=to_json_compatible(candidate["evidence"]),
    )
    queued = await evolution_repository.enqueue_parameter_run(
        source_candidate_id=UUID(str(row["id"])),
        trigger_fingerprint=candidate["trigger_fingerprint"],
        synthesis_fingerprint=candidate["synthesis_fingerprint"],
        hypothesis_identity_fingerprint=identity,
    )
    return {
        "status": "existing" if queued.get("reused") else "queued",
        "validation_status": str(queued.get("status") or "queued"),
        "candidate_created": bool(created),
        "candidate_id": str(row["id"]),
        "evolution_run_id": str(queued["id"]),
        "hypothesis_identity_fingerprint": identity,
        "parameter": change.get("parameter"),
        "direction": change.get("direction"),
        "runner_requirements": [
            "RESEARCH_ISOLATED_RUNNER_ENABLED=true",
            "RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED=true",
            "tradingcenter-research-runner.service idle on candidate-validation",
        ],
        "authority": _authority(),
    }



async def queue_inconclusive_advisor_retry(
    *,
    recommendation: dict[str, Any],
    queue_enabled: bool,
    previous_run_id: str,
    previous_end: date,
    new_end: date,
    attempt: int,
    candidate_repository: Any,
    evolution_repository: Any,
) -> dict[str, Any]:
    """One new immutable run for a verified, extended historical window.

    Called only from the autonomy worker after the repository verified
    the prior inconclusive result, fresh 4h archive coverage and budget.
    Normal operator queueing never bypasses the existing-run barrier.
    """
    validation = recommendation.get("validation") or {}
    change = recommendation.get("proposed_change") or {}
    if not queue_enabled or not validation.get("queue_enabled"):
        raise AdvisorQueueBlocked("Advisor validation queue is disabled")
    if validation.get("mechanism") != MECHANISM_PARAMETER_TRACK:
        raise AdvisorQueueBlocked("Retry requires parameter-track recommendation")
    if validation.get("blockers") or recommendation.get("insufficient_evidence"):
        raise AdvisorQueueBlocked("Retry has unsupported or insufficient evidence")
    if validation.get("status") != "rejected":
        raise AdvisorQueueBlocked("Retry requires a rejected historical run")
    if str(validation.get("run_id") or "") != str(previous_run_id):
        raise AdvisorQueueBlocked("Retry source run does not match latest validation")
    kind = str(change.get("kind") or "")
    mutation_kind = (
        MUTATION_KIND_NUMERIC if kind == "numeric_parameter"
        else MUTATION_KIND_CATEGORICAL if kind == "categorical_score_normalization"
        else None
    )
    if mutation_kind is None:
        raise AdvisorQueueBlocked("Unsupported retry mutation")
    built = build_advisor_parameter_candidate(
        lineage=str(recommendation.get("lineage") or ""),
        mutation_kind=mutation_kind,
        parameter=str(change.get("parameter") or ""),
        direction=str(change.get("direction") or ""),
        recommendation=recommendation,
    )
    if built.get("status") != "candidate":
        raise AdvisorQueueBlocked("Failed to rebuild retry parent")
    base = built["candidate"]
    if validation.get("hypothesis_identity_fingerprint") != base["hypothesis_identity_fingerprint"]:
        raise AdvisorQueueBlocked("Retry parent hypothesis identity drifted")
    candidate = build_retry_candidate(
        candidate=base, previous_run_id=previous_run_id,
        previous_end=previous_end, new_end=new_end, attempt=attempt,
    )
    identity = candidate["hypothesis_identity_fingerprint"]
    existing = await evolution_repository.get_parameter_hypothesis_run(
        hypothesis_identity_fingerprint=identity
    )
    if existing is not None:
        return {
            "status": "existing",
            "evolution_run_id": str(existing["id"]),
            "hypothesis_identity_fingerprint": identity,
            "authority": _authority(),
        }
    row, created = await candidate_repository.create_advisor_candidate(
        candidate_id=candidate["id"],
        hypothesis_identity_fingerprint=identity,
        title=candidate["title"],
        strategy_type=candidate["strategy_type"],
        lineage=candidate["lineage"],
        hypothesis=to_json_compatible(candidate["hypothesis"]),
        genome=to_json_compatible(candidate["genome"]),
        evidence=to_json_compatible(candidate["evidence"]),
    )
    queued = await evolution_repository.enqueue_parameter_run(
        source_candidate_id=UUID(str(row["id"])),
        trigger_fingerprint=candidate["trigger_fingerprint"],
        synthesis_fingerprint=candidate["synthesis_fingerprint"],
        hypothesis_identity_fingerprint=identity,
    )
    return {
        "status": "existing" if queued.get("reused") else "queued",
        "validation_status": str(queued.get("status") or "queued"),
        "evolution_run_id": str(queued["id"]),
        "candidate_id": str(row["id"]),
        "candidate_created": bool(created),
        "hypothesis_identity_fingerprint": identity,
        "retry_attempt": attempt,
        "historical_end_date": new_end.isoformat(),
        "authority": _authority(),
    }

__all__ = ["AdvisorQueueBlocked", "queue_recommendation_validation", "queue_inconclusive_advisor_retry"]
