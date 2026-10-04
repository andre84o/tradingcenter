from __future__ import annotations

import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.entry_counterfactual_research import (
    ANALYZER_VERSION,
    run_entry_counterfactual_research,
)
from app.services.entry_failure_analyzer import (
    ANALYZER_VERSION as ENTRY_FAILURE_ANALYZER_VERSION,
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
        != ENTRY_FAILURE_ANALYZER_VERSION
    ):
        raise ValueError(
            "Source run must be Entry Failure Analyzer v1.1"
        )
    lineage = str(source_result.get("lineage") or "")
    if lineage != "momentum-day":
        raise ValueError(
            "Entry Counterfactual Research v1 is frozen to momentum-day"
        )
    if (
        source_result.get("next_stage")
        != "entry_counterfactual_research"
    ):
        raise ValueError(
            "Source entry analysis is not ready for counterfactual research"
        )
    families = {
        str(row.get("family") or "")
        for row in source_result.get(
            "hypothesis_families"
        ) or []
        if isinstance(row, dict)
    }
    if "resistance_room_filter" not in families:
        raise ValueError(
            "Source entry analysis did not produce resistance_room_filter"
        )
    return lineage


async def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    repository = PostgresLearningAnalysisRepository(
        database_url=settings.database_url
    )

    source_run_id = UUID(args.entry_analysis_run_id)
    source_row = await repository.get_analysis_run(
        run_id=source_run_id
    )
    if source_row is None:
        raise ValueError(
            f"Entry analysis run not found: {source_run_id}"
        )
    source_result = source_row.get("result_json") or {}
    if not isinstance(source_result, dict):
        raise ValueError("Entry analysis result_json is invalid")

    lineage = _validate_source(source_result)
    observations = await repository.get_paper_observations(
        lineage=lineage
    )
    source_fingerprint = _fingerprint(source_result)

    result = run_entry_counterfactual_research(
        observations=observations,
        lineage=lineage,
        source_entry_analysis_run_id=str(source_run_id),
        source_result_fingerprint=source_fingerprint,
    )
    run_id = await repository.save_analysis_run(
        result=result,
        config_snapshot={
            "source_entry_analysis_run_id": str(source_run_id),
            "source_result_fingerprint": source_fingerprint,
            "lineage": lineage,
            "rule_grid": result["frozen_grid"],
            "baseline": result["baseline"],
            "authority": "research_observation_only",
            "future_outcomes_used_for_rule_decision": False,
            "automatic_historical_run_allowed": False,
        },
    )
    result["run_id"] = run_id
    _write_output(result, args.output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Evaluate the frozen resistance-room entry-rule grid "
            "against all comparable completed momentum-day PAPER episodes."
        )
    )
    parser.add_argument(
        "--entry-analysis-run-id",
        required=True,
    )
    parser.add_argument("--output")
    args = parser.parse_args()

    result = asyncio.run(run(args))
    universe = result["universe"]
    print("=== ENTRY COUNTERFACTUAL RESEARCH V1 ===")
    print(f"run_id={result['run_id']}")
    print(f"analyzer_version={ANALYZER_VERSION}")
    print(
        "source_entry_analysis_run_id="
        f"{result['source_entry_analysis_run_id']}"
    )
    print(
        "eligible_entry_universe="
        f"{universe['eligible_entry_universe']}"
    )
    print(
        "trades_with_resistance_context="
        f"{universe['trades_with_resistance_context']}"
    )
    print(
        "excluded_missing_context="
        f"{universe['excluded_missing_context']}"
    )
    print(
        "context_coverage_rate="
        f"{universe['context_coverage_rate']}"
    )
    for key, value in result[
        "rule_evidence_status_counts"
    ].items():
        print(f"rule_status[{key}]={value}")
    print(
        "integrity_checks="
        f"{result['integrity_checks']['status']}"
    )
    print(f"next_stage={result['next_stage']}")


if __name__ == "__main__":
    main()
