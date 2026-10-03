from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from uuid import UUID

from app.config import get_settings
from app.services.evidence_policy import (
    evaluate_learning_evidence_policy,
)
from app.services.evidence_policy_repository import (
    PostgresEvidencePolicyRepository,
)
from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)


async def run(args: argparse.Namespace) -> dict:
    settings = get_settings()
    learning_repository = PostgresLearningAnalysisRepository(
        database_url=settings.database_url
    )
    evidence_repository = PostgresEvidencePolicyRepository(
        database_url=settings.database_url
    )

    result = await evaluate_learning_evidence_policy(
        learning_analysis_run_id=UUID(args.learning_analysis_run_id),
        learning_repository=learning_repository,
    )
    evaluation_id, created = await evidence_repository.save_evaluation(
        result=result
    )
    result["evaluation_id"] = evaluation_id
    result["persistence_action"] = (
        "created" if created else "existing"
    )

    if args.output:
        Path(args.output).write_text(
            json.dumps(result, indent=2, default=str) + "\n",
            encoding="utf-8",
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate immutable Learning Analysis evidence without "
            "creating proposals, challengers, mutations or trading "
            "authority."
        )
    )
    parser.add_argument(
        "--learning-analysis-run-id",
        required=True,
    )
    parser.add_argument("--output")
    args = parser.parse_args()

    result = asyncio.run(run(args))
    metrics = result["result_json"]["metrics"]
    print("=== EVIDENCE POLICY V1 ===")
    print(f"evaluation_id={result['evaluation_id']}")
    print(f"action={result['persistence_action']}")
    print(f"status={result['status']}")
    print(
        "same_symbol_replications="
        f"{metrics['same_symbol_replications']}"
    )
    print(
        "cross_symbol_confirmations="
        f"{metrics['cross_symbol_confirmations']}"
    )
    print(
        "supported_feature_count="
        f"{metrics['supported_feature_count']}"
    )
    for reason in result["result_json"]["reasons"]:
        print(f"reason={reason['code']}: {reason['message']}")


if __name__ == "__main__":
    main()
