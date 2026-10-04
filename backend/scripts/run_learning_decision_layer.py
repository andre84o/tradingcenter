from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)
from app.services.learning_decision_layer import (
    ANALYZER_VERSION,
    run_learning_decision_layer,
)


def _write_output(
    result: dict[str, Any],
    output: str | None,
) -> None:
    if not output:
        return
    Path(output).write_text(
        json.dumps(result, indent=2, default=str) + "\n",
        encoding="utf-8",
    )


async def _source_result(
    repository: PostgresLearningAnalysisRepository,
    run_id: str,
    label: str,
) -> dict[str, Any]:
    row = await repository.get_analysis_run(
        run_id=UUID(run_id)
    )
    if row is None:
        raise ValueError(f"{label} run not found: {run_id}")
    result = row.get("result_json") or {}
    if not isinstance(result, dict):
        raise ValueError(f"{label} result_json is invalid")
    return result


async def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    repository = PostgresLearningAnalysisRepository(
        database_url=settings.database_url
    )

    entry_counterfactual = await _source_result(
        repository,
        args.entry_counterfactual_run_id,
        "Entry counterfactual",
    )
    entry_baseline_audit = await _source_result(
        repository,
        args.entry_baseline_audit_run_id,
        "Entry baseline audit",
    )
    loss_path = await _source_result(
        repository,
        args.loss_path_run_id,
        "Loss-path",
    )
    fixed_entry_replay = await _source_result(
        repository,
        args.fixed_entry_replay_run_id,
        "Fixed-entry replay",
    )

    result = run_learning_decision_layer(
        entry_counterfactual_run_id=(
            args.entry_counterfactual_run_id
        ),
        entry_counterfactual_result=entry_counterfactual,
        entry_baseline_audit_run_id=(
            args.entry_baseline_audit_run_id
        ),
        entry_baseline_audit_result=entry_baseline_audit,
        loss_path_run_id=args.loss_path_run_id,
        loss_path_result=loss_path,
        fixed_entry_replay_run_id=(
            args.fixed_entry_replay_run_id
        ),
        fixed_entry_replay_result=fixed_entry_replay,
    )

    run_id = await repository.save_analysis_run(
        result=result,
        config_snapshot={
            "source_runs": result["source_runs"],
            "source_fingerprints": result[
                "source_fingerprints"
            ],
            "decision_matrix": result["decision_matrix"],
            "authority": "deterministic_evidence_join_only",
            "automatic_historical_run_allowed": False,
        },
    )
    result["run_id"] = run_id
    _write_output(result, args.output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Join frozen entry and exit learning evidence into one "
            "deterministic failure-dimension decision."
        )
    )
    parser.add_argument(
        "--entry-counterfactual-run-id",
        required=True,
    )
    parser.add_argument(
        "--entry-baseline-audit-run-id",
        required=True,
    )
    parser.add_argument(
        "--loss-path-run-id",
        required=True,
    )
    parser.add_argument(
        "--fixed-entry-replay-run-id",
        required=True,
    )
    parser.add_argument("--output")
    args = parser.parse_args()

    result = asyncio.run(run(args))
    print("=== LEARNING DECISION LAYER V1 ===")
    print(f"run_id={result['run_id']}")
    print(f"analyzer_version={ANALYZER_VERSION}")
    print(
        "entry_evidence_status="
        f"{result['entry_evidence']['status']}"
    )
    print(
        "entry_reasons="
        f"{result['entry_evidence']['reasons']}"
    )
    print(
        "exit_evidence_status="
        f"{result['exit_evidence']['status']}"
    )
    print(
        "exit_reasons="
        f"{result['exit_evidence']['reasons']}"
    )
    print(
        "learning_decision_status="
        f"{result['learning_decision_status']}"
    )
    print(
        "unresolved_dimensions="
        f"{result['unresolved_dimensions']}"
    )
    print(f"next_stage={result['next_stage']}")


if __name__ == "__main__":
    main()
