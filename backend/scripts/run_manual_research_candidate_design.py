from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from app.config import get_settings
from app.services.manual_research_candidate_design import (
    DESIGN_VERSION,
    approve_manual_research_candidate_design,
    build_manual_research_candidate_design,
)
from app.services.research_repository import (
    PostgresResearchRepository,
)
from app.services.strategy_candidate_repository import (
    PostgresStrategyCandidateRepository,
)


DECISION_SUMMARY_KEY = "counterfactual_rule_decision_v1"
DESIGN_SUMMARY_KEY = "manual_research_candidate_design_v1"


def _write_output(
    payload: dict,
    output: str | None,
) -> None:
    if not output:
        return
    Path(output).write_text(
        json.dumps(
            payload,
            indent=2,
            sort_keys=True,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )


async def run(
    args: argparse.Namespace,
) -> dict:
    settings = get_settings()
    source_candidate_id = UUID(args.candidate_id)
    research_repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    candidate_repository = (
        PostgresStrategyCandidateRepository(
            database_url=settings.database_url
        )
    )

    source_candidate = (
        await research_repository.get_strategy_candidate(
            candidate_id=source_candidate_id
        )
    )
    if source_candidate is None:
        raise SystemExit(
            f"Unknown strategy candidate: {source_candidate_id}"
        )

    validation = (
        source_candidate.get("validation_summary")
        if isinstance(
            source_candidate.get("validation_summary"),
            dict,
        )
        else {}
    )
    decision = (
        validation.get(DECISION_SUMMARY_KEY)
        if isinstance(
            validation.get(DECISION_SUMMARY_KEY),
            dict,
        )
        else None
    )
    if decision is None:
        raise SystemExit(
            "Candidate has no persisted counterfactual rule decision"
        )

    design = build_manual_research_candidate_design(
        source_candidate=source_candidate,
        decision=decision,
    )

    updated_validation = dict(validation)
    updated_validation[DESIGN_SUMMARY_KEY] = design

    approved_fingerprint = str(
        args.approve_design_fingerprint or ""
    ).strip()
    if not approved_fingerprint:
        await research_repository.update_strategy_candidate_validation(
            candidate_id=source_candidate_id,
            status="rejected",
            validation_summary=updated_validation,
        )
        payload = {
            "design": design,
            "persisted": {
                "source_candidate_id": str(
                    source_candidate_id
                ),
                "source_candidate_status": "rejected",
                "validation_summary_key": (
                    DESIGN_SUMMARY_KEY
                ),
            },
            "candidate_created": False,
        }
        _write_output(payload, args.output)
        return payload

    approved = approve_manual_research_candidate_design(
        design=design,
        approved_design_fingerprint=approved_fingerprint,
    )
    candidate_payload = approved["candidate_payload"]
    design_fingerprint = str(
        approved["design_fingerprint"]
    )
    candidate_id = uuid5(
        NAMESPACE_URL,
        (
            "tradingcenter:manual-research-candidate:"
            + design_fingerprint
        ),
    )

    evidence = dict(
        candidate_payload.get("evidence") or {}
    )
    evidence["manual_approval"] = {
        "mode": "explicit_design_fingerprint",
        "approved_design_fingerprint": (
            design_fingerprint
        ),
        "automatic_candidate_creation": False,
        "automatic_validation": False,
    }

    candidate, created = (
        await candidate_repository
        .create_manual_research_candidate(
            candidate_id=candidate_id,
            design_fingerprint=design_fingerprint,
            title=str(candidate_payload["title"]),
            strategy_type=str(
                candidate_payload["strategy_type"]
            ),
            lineage=str(candidate_payload["lineage"]),
            hypothesis=dict(
                candidate_payload.get("hypothesis") or {}
            ),
            evidence=evidence,
            genome=dict(
                candidate_payload.get("genome") or {}
            ),
        )
    )

    approved_persisted = {
        **approved,
        "status": "candidate_created",
        "created_candidate_id": str(candidate["id"]),
        "candidate_created_now": created,
        "candidate_creation_consumed": True,
        "authority": {
            **dict(approved.get("authority") or {}),
            "candidate_creation_allowed": False,
        },
        "next_stage": "manual_historical_validation",
    }
    updated_validation[DESIGN_SUMMARY_KEY] = (
        approved_persisted
    )
    await research_repository.update_strategy_candidate_validation(
        candidate_id=source_candidate_id,
        status="rejected",
        validation_summary=updated_validation,
    )

    payload = {
        "design": approved_persisted,
        "candidate": {
            "id": str(candidate["id"]),
            "origin_type": candidate["origin_type"],
            "status": candidate["status"],
            "strategy_type": candidate["strategy_type"],
            "lineage": candidate["lineage"],
        },
        "candidate_created": created,
        "automatic_validation_started": False,
        "paper_execution_authority": False,
        "live_execution_authority": False,
    }
    _write_output(payload, args.output)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Build and persist Manual Research Candidate Design "
            "v1. Without approval this only records a proposal. "
            "Candidate creation requires the exact displayed design "
            "fingerprint and creates only a draft candidate."
        )
    )
    parser.add_argument(
        "--candidate-id",
        required=True,
        help="Rejected source candidate id.",
    )
    parser.add_argument(
        "--approve-design-fingerprint",
        help=(
            "Explicitly approve exactly this design fingerprint. "
            "Omit to persist proposal only."
        ),
    )
    parser.add_argument("--output")
    args = parser.parse_args()

    payload = asyncio.run(run(args))
    design = payload["design"]

    print(
        "=== MANUAL RESEARCH CANDIDATE DESIGN V1 ==="
    )
    print(f"design_version={DESIGN_VERSION}")
    print(
        "source_candidate_id="
        f"{design['source_candidate_id']}"
    )
    print(
        "design_fingerprint="
        f"{design['design_fingerprint']}"
    )
    print(f"status={design['status']}")
    print(
        "manual_approval_required="
        f"{design['manual_approval_required']}"
    )
    print(
        "candidate_creation_allowed="
        f"{design['authority']['candidate_creation_allowed']}"
    )
    print(
        "automatic_validation_allowed="
        f"{design['authority']['automatic_validation_allowed']}"
    )
    print(
        "paper_mutation_allowed="
        f"{design['authority']['paper_mutation_allowed']}"
    )
    print(f"next_stage={design['next_stage']}")
    print(
        "candidate_created="
        f"{payload['candidate_created']}"
    )
    if payload.get("candidate"):
        print(
            "created_candidate_id="
            f"{payload['candidate']['id']}"
        )


if __name__ == "__main__":
    main()
