import argparse
import asyncio
import json
from uuid import UUID

from app.config import get_settings
from app.services.research_candidate_failure_diagnosis import (
    build_research_candidate_failure_diagnosis,
)
from app.services.research_repository import (
    PostgresResearchRepository,
)


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Build Research Candidate Failure Diagnosis v1.1 "
            "from saved validation checkpoints without rerunning "
            "historical validation."
        )
    )
    parser.add_argument(
        "--candidate-id",
        required=True,
    )
    args = parser.parse_args()

    settings = get_settings()
    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    candidate_id = UUID(args.candidate_id)
    candidate = await repository.get_strategy_candidate(
        candidate_id=candidate_id
    )
    if candidate is None:
        raise SystemExit(
            f"Unknown strategy candidate: {candidate_id}"
        )

    validation = candidate.get("validation_summary") or {}
    checkpointing = validation.get("checkpointing") or {}
    fingerprint = str(
        checkpointing.get("fingerprint") or ""
    )
    if not fingerprint:
        raise SystemExit(
            "Candidate has no validation checkpoint fingerprint"
        )

    checkpoints = await repository.get_validation_checkpoints(
        candidate_id=candidate_id,
        validation_fingerprint=fingerprint,
    )
    result = build_research_candidate_failure_diagnosis(
        candidate=candidate,
        checkpoint_rows=checkpoints,
    )
    diagnosis_id = (
        await repository.save_candidate_failure_diagnosis(
            candidate_id=candidate_id,
            validation_fingerprint=fingerprint,
            summary=result["summary"],
            recommendations=result["recommendations"],
        )
    )

    output = {
        "diagnosis_id": str(diagnosis_id),
        "candidate_id": str(candidate_id),
        "validation_fingerprint": fingerprint,
        "overall_diagnosis": (
            result["summary"]["overall_diagnosis"]
        ),
        "diagnosis_confidence": (
            result["summary"]["diagnosis_confidence"]
        ),
        "counterfactual_recommendations": (
            result["recommendations"]
        ),
        "paper_execution_authority": False,
        "live_execution_authority": False,
    }
    print(
        json.dumps(
            output,
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
