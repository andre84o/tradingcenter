from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.historical_validation_adapter import (
    run_historical_validation_adapter,
)
from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)
from app.services.learning_analyzer import analyze_learning_observations
from app.services.post_trade_candidate import (
    create_post_trade_candidate_from_analysis,
)
from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
)
from app.services.strategy_candidate_repository import (
    PostgresStrategyCandidateRepository,
)


def _time(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _load_observations(path: str) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("observations")
    else:
        rows = None
    if not isinstance(rows, list):
        raise ValueError(
            "Historical input must be a JSON list or an object "
            "with observations=[]"
        )
    return [dict(item) for item in rows if isinstance(item, dict)]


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


async def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    repository = PostgresLearningAnalysisRepository(
        database_url=settings.database_url
    )

    if args.source == "historical_validation":
        if args.input_json:
            raise ValueError(
                "--input-json is not accepted with "
                "--source historical_validation; use "
                "--research-experiment-id"
            )
        if not args.research_experiment_id:
            raise ValueError(
                "--research-experiment-id is required with "
                "--source historical_validation"
            )

        research_repository = PostgresResearchResultsRepository(
            database_url=settings.database_url
        )
        result = await run_historical_validation_adapter(
            experiment_id=UUID(args.research_experiment_id),
            research_repository=research_repository,
            learning_repository=repository,
        )
        _write_output(result, args.output)
        return result

    if args.research_experiment_id:
        raise ValueError(
            "--research-experiment-id is only used with "
            "--source historical_validation"
        )

    if args.source == "paper":
        if args.input_json:
            raise ValueError(
                "--input-json is not used with --source paper"
            )
        observations = await repository.get_paper_observations(
            lineage=args.lineage,
            symbol=args.symbol,
            start=_time(args.start),
            end=_time(args.end),
        )
    else:
        if not args.input_json:
            raise ValueError(
                "--input-json is required for "
                "historical_discovery"
            )
        observations = _load_observations(args.input_json)

    result = analyze_learning_observations(
        observations,
        data_source=args.source,
        lineage=args.lineage,
        symbol=args.symbol,
    )
    run_id = await repository.save_analysis_run(
        result=result,
        config_snapshot={
            "lineage": args.lineage,
            "symbol": args.symbol,
            "start": args.start,
            "end": args.end,
            "input_json": args.input_json,
        },
    )
    result["run_id"] = run_id

    if args.source == "paper":
        candidate_repository = PostgresStrategyCandidateRepository(
            database_url=settings.database_url
        )
        result["post_trade_candidate"] = (
            await create_post_trade_candidate_from_analysis(
                analysis=result,
                analysis_run_id=UUID(run_id),
                repository=candidate_repository,
            )
        )

    _write_output(result, args.output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Analyze immutable learning outcomes without mutating "
            "strategies, creating challengers, or changing PAPER "
            "authority."
        )
    )
    parser.add_argument(
        "--source",
        choices=(
            "historical_discovery",
            "historical_validation",
            "paper",
        ),
        required=True,
    )
    parser.add_argument("--lineage")
    parser.add_argument("--symbol")
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--input-json")
    parser.add_argument("--research-experiment-id")
    parser.add_argument("--output")
    args = parser.parse_args()

    result = asyncio.run(run(args))
    print("=== LEARNING ANALYZER V1 ===")
    print(f"run_id={result['run_id']}")
    print(
        "source="
        f"{result.get('data_source', args.source)}"
    )
    print(
        "adapter_status="
        f"{result.get('adapter_status', 'not_applicable')}"
    )
    if "sample_size" in result:
        print(f"samples={result['sample_size']}")
        print(f"features_tested={result['features_tested']}")
        print(f"comparisons={result['comparisons_performed']}")
        print(f"evidence_quality={result['evidence_quality']}")
        print(
            "multiple_comparisons_method="
            f"{result['multiple_comparisons_method']}"
        )
    if "post_trade_candidate" in result:
        candidate = result["post_trade_candidate"]
        print(
            "post_trade_candidate_status="
            f"{candidate.get('status')}"
        )
        if candidate.get("candidate_id"):
            print(
                "post_trade_candidate_id="
                f"{candidate['candidate_id']}"
            )


if __name__ == "__main__":
    main()
