from __future__ import annotations

import argparse
import asyncio
from datetime import timedelta
import json
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.fixed_entry_replay import (
    fingerprint_source_result,
    run_fixed_entry_counterfactual_replay,
)
from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)
from app.services.learning_repository import PostgresLearningRepository
from app.services.loss_path_analyzer import ANALYZER_VERSION as LOSS_PATH_ANALYZER_VERSION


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
    analysis_repository = PostgresLearningAnalysisRepository(
        database_url=settings.database_url
    )
    learning_repository = PostgresLearningRepository(
        database_url=settings.database_url
    )

    source_run_id = UUID(args.loss_path_run_id)
    source_row = await analysis_repository.get_analysis_run(
        run_id=source_run_id
    )
    if source_row is None:
        raise ValueError(
            f"Loss-path analysis run not found: {source_run_id}"
        )

    source_result = source_row.get("result_json") or {}
    if not isinstance(source_result, dict):
        raise ValueError("Loss-path source result_json is invalid")
    if (
        source_result.get("analyzer_version")
        != LOSS_PATH_ANALYZER_VERSION
    ):
        raise ValueError(
            "Source run is not Loss/Path Failure Analyzer v1"
        )

    config = source_row.get("config_snapshot") or {}
    if not isinstance(config, dict):
        raise ValueError("Loss-path source config_snapshot is invalid")
    market_data_provider = str(
        config.get("market_data_provider") or ""
    ).strip().lower()
    if not market_data_provider:
        raise ValueError(
            "Loss-path source is missing frozen market_data_provider"
        )

    source_trade_paths = [
        row
        for row in source_result.get("trade_paths") or []
        if (
            isinstance(row, dict)
            and row.get("path_complete")
            and row.get("primary_failure")
            == "PROFIT_GIVEBACK_LOSS"
        )
    ]
    source_ids = {
        str(row.get("trade_learning_outcome_id") or "")
        for row in source_trade_paths
    }
    source_ids.discard("")
    if not source_ids:
        raise ValueError(
            "Loss-path source has no replay-eligible giveback trades"
        )

    observations = await analysis_repository.get_paper_observations(
        lineage=source_result.get("lineage"),
        symbol=source_result.get("symbol"),
    )
    observations_by_id = {
        str(row["id"]): row
        for row in observations
        if str(row["id"]) in source_ids
    }
    if set(observations_by_id) != source_ids:
        missing = sorted(source_ids - set(observations_by_id))
        raise ValueError(
            "Missing frozen source PAPER observations: "
            + ",".join(missing)
        )

    candles_by_trade_id: dict[str, list[dict[str, Any]]] = {}
    for trade_id in sorted(source_ids):
        observation = observations_by_id[trade_id]
        candles_by_trade_id[trade_id] = (
            await learning_repository.get_market_candles(
                exchange=market_data_provider,
                symbol=str(observation["symbol"]),
                start=observation["opened_at"],
                end=observation["closed_at"] + timedelta(minutes=1),
                interval_minutes=1,
            )
        )

    source_fingerprint = fingerprint_source_result(source_result)
    result = run_fixed_entry_counterfactual_replay(
        source_analysis_run_id=str(source_run_id),
        source_result=source_result,
        observations_by_id=observations_by_id,
        candles_by_trade_id=candles_by_trade_id,
        source_result_fingerprint=source_fingerprint,
        market_data_provider=market_data_provider,
    )

    run_id = await analysis_repository.save_analysis_run(
        result=result,
        config_snapshot={
            "source_analysis_run_id": str(source_run_id),
            "source_result_fingerprint": source_fingerprint,
            "replay_input_fingerprint": result[
                "replay_input_fingerprint"
            ],
            "market_data_provider": market_data_provider,
            "frozen_friction": result["frozen_friction"],
            "grid_version": result["grid_version"],
            "ranking_scope": result["ranking_scope"],
            "authority": "research_observation_only",
        },
    )
    result["run_id"] = run_id
    _write_output(result, args.output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run fixed-entry counterfactual exit replay from one "
            "frozen Loss/Path Failure Analyzer run."
        )
    )
    parser.add_argument(
        "--loss-path-run-id",
        required=True,
    )
    parser.add_argument("--output")
    args = parser.parse_args()

    result = asyncio.run(run(args))
    print("=== FIXED-ENTRY COUNTERFACTUAL REPLAY V1 ===")
    print(f"run_id={result['run_id']}")
    print(
        "source_analysis_run_id="
        f"{result['source_analysis_run_id']}"
    )
    print(f"trades={result['trade_count']}")
    print(f"variants={result['variant_count']}")
    print(
        "replay_input_fingerprint="
        f"{result['replay_input_fingerprint']}"
    )
    for row in result["family_recovery_ranking"]:
        metrics = row["best_variant_metrics"]
        print(
            "family_rank="
            f"{row['recovery_family_rank']} "
            f"family={row['family']} "
            f"variant={row['best_variant_id']} "
            f"improved={metrics['trades_improved']} "
            f"worsened={metrics['trades_worsened']} "
            f"median_improvement="
            f"{metrics['median_improvement_pct_points']} "
            f"ambiguous={metrics['intrabar_ambiguous_count']}"
        )
    print(f"next_stage={result['next_stage']}")


if __name__ == "__main__":
    main()
