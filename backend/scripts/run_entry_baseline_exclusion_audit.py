from __future__ import annotations

import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.entry_baseline_exclusion_audit import (
    ANALYZER_VERSION,
    run_entry_baseline_exclusion_audit,
)
from app.services.entry_counterfactual_research import (
    ANALYZER_VERSION as ENTRY_COUNTERFACTUAL_ANALYZER_VERSION,
)
from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)


def _fingerprint(value: Any) -> str:
    return sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    ).hexdigest()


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


def _validate_source(source_result: dict[str, Any]) -> str:
    if (
        source_result.get("analyzer_version")
        != ENTRY_COUNTERFACTUAL_ANALYZER_VERSION
    ):
        raise ValueError(
            "Source run must be Entry Counterfactual Research v1"
        )
    lineage = str(source_result.get("lineage") or "")
    if lineage != "momentum-day":
        raise ValueError(
            "Entry Baseline Exclusion Audit v1 is frozen to momentum-day"
        )
    universe = source_result.get("universe") or {}
    if not isinstance(universe, dict):
        raise ValueError(
            "Source counterfactual universe is invalid"
        )
    if "excluded_baseline_unverifiable" not in universe:
        raise ValueError(
            "Source counterfactual run lacks baseline exclusion provenance"
        )
    return lineage


async def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    repository = PostgresLearningAnalysisRepository(
        database_url=settings.database_url
    )

    source_run_id = UUID(args.entry_counterfactual_run_id)
    source_row = await repository.get_analysis_run(
        run_id=source_run_id
    )
    if source_row is None:
        raise ValueError(
            f"Entry counterfactual run not found: {source_run_id}"
        )
    source_result = source_row.get("result_json") or {}
    if not isinstance(source_result, dict):
        raise ValueError(
            "Entry counterfactual result_json is invalid"
        )

    lineage = _validate_source(source_result)
    observations = await repository.get_paper_observations(
        lineage=lineage
    )
    source_fingerprint = _fingerprint(source_result)

    result = run_entry_baseline_exclusion_audit(
        observations=observations,
        lineage=lineage,
        source_entry_counterfactual_run_id=str(source_run_id),
        source_result_fingerprint=source_fingerprint,
    )
    run_id = await repository.save_analysis_run(
        result=result,
        config_snapshot={
            "source_entry_counterfactual_run_id": str(source_run_id),
            "source_result_fingerprint": source_fingerprint,
            "lineage": lineage,
            "authority": "diagnostic_observation_only",
            "counterfactual_eligibility_mutation_allowed": False,
            "automatic_historical_run_allowed": False,
        },
    )
    result["run_id"] = run_id
    _write_output(result, args.output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Audit baseline exclusions from Entry Counterfactual "
            "Research v1 without changing counterfactual eligibility."
        )
    )
    parser.add_argument(
        "--entry-counterfactual-run-id",
        required=True,
    )
    parser.add_argument("--output")
    args = parser.parse_args()

    result = asyncio.run(run(args))
    universe = result["universe"]
    composition = result["outcome_composition"]
    print("=== ENTRY BASELINE EXCLUSION AUDIT V1 ===")
    print(f"run_id={result['run_id']}")
    print(f"analyzer_version={ANALYZER_VERSION}")
    print(
        "source_entry_counterfactual_run_id="
        f"{result['source_entry_counterfactual_run_id']}"
    )
    print(
        "known_outcome_episodes="
        f"{universe['known_outcome_episodes']}"
    )
    print(
        "included_baseline_match="
        f"{universe['included_baseline_match']}"
    )
    print(
        "excluded_baseline_unverifiable="
        f"{universe['excluded_baseline_unverifiable']}"
    )
    print(
        "excluded_baseline_mismatch="
        f"{universe['excluded_baseline_mismatch']}"
    )
    print(f"exclusion_rate={universe['exclusion_rate']}")
    print(
        "included_outcomes="
        f"{composition['included_baseline_match']}"
    )
    print(
        "excluded_unverifiable_outcomes="
        f"{composition['excluded_baseline_unverifiable']}"
    )
    print(f"next_stage={result['next_stage']}")


if __name__ == "__main__":
    main()
