from __future__ import annotations

import argparse
import asyncio
from datetime import timedelta
from decimal import Decimal
import json
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.entry_failure_analyzer import (
    analyze_entry_failures,
)
from app.services.fixed_entry_replay import (
    fingerprint_source_result,
)
from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)
from app.services.learning_repository import PostgresLearningRepository
from app.services.loss_path_analyzer import (
    ANALYZER_VERSION as LOSS_PATH_ANALYZER_VERSION,
    estimate_break_even_mfe_pct,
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

    source_config = source_row.get("config_snapshot") or {}
    if not isinstance(source_config, dict):
        raise ValueError("Loss-path source config_snapshot is invalid")
    exchange = str(
        source_config.get("market_data_provider") or ""
    ).strip().lower()
    if not exchange:
        raise ValueError(
            "Loss-path source is missing frozen market_data_provider"
        )

    fee_bps = source_result.get("fee_bps")
    slippage_bps = source_result.get("slippage_bps")
    stored_break_even = source_result.get(
        "estimated_break_even_mfe_pct"
    )
    if fee_bps is None or slippage_bps is None or stored_break_even is None:
        raise ValueError(
            "Loss-path source is missing frozen friction"
        )
    expected_break_even = estimate_break_even_mfe_pct(
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    if (
        abs(
            expected_break_even
            - Decimal(str(stored_break_even))
        )
        > Decimal("0.00000001")
    ):
        raise ValueError(
            "Loss-path frozen friction does not reproduce break-even"
        )

    source_trades = [
        dict(row)
        for row in source_result.get("trade_paths") or []
        if (
            isinstance(row, dict)
            and row.get("path_complete")
            and row.get("primary_failure")
            == "NO_OPPORTUNITY_LOSS"
        )
    ]
    source_ids = {
        str(row.get("trade_learning_outcome_id") or "")
        for row in source_trades
    }
    source_ids.discard("")
    if not source_ids:
        raise ValueError(
            "Loss-path source has no complete NO_OPPORTUNITY_LOSS trades"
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
            "Missing source PAPER observations: "
            + ",".join(missing)
        )

    signal_histories: dict[str, list[dict[str, Any]]] = {}
    pre_entry_candles: dict[str, list[dict[str, Any]]] = {}
    for trade_id in sorted(source_ids):
        observation = observations_by_id[trade_id]
        entry_at = (
            observation.get("entry_decision_at")
            or observation.get("opened_at")
        )
        signal_histories[trade_id] = (
            await analysis_repository.get_signal_history(
                agent_id=observation["agent_id"],
                symbol=str(observation["symbol"]),
                end=entry_at,
            )
        )
        pre_entry_candles[trade_id] = (
            await learning_repository.get_market_candles(
                exchange=exchange,
                symbol=str(observation["symbol"]),
                start=entry_at - timedelta(minutes=62),
                end=entry_at,
                interval_minutes=1,
            )
        )

    source_fingerprint = fingerprint_source_result(
        source_result
    )
    result = analyze_entry_failures(
        observations_by_id=observations_by_id,
        source_trade_paths=source_trades,
        signal_history_by_trade_id=signal_histories,
        pre_entry_candles_by_trade_id=pre_entry_candles,
        break_even_mfe_pct=expected_break_even,
        source_loss_path_run_id=str(source_run_id),
        source_result_fingerprint=source_fingerprint,
        lineage=source_result.get("lineage"),
        symbol=source_result.get("symbol"),
    )
    run_id = await analysis_repository.save_analysis_run(
        result=result,
        config_snapshot={
            "source_loss_path_run_id": str(source_run_id),
            "source_result_fingerprint": source_fingerprint,
            "market_data_provider": exchange,
            "fee_bps": str(fee_bps),
            "slippage_bps": str(slippage_bps),
            "break_even_mfe_pct": str(expected_break_even),
            "pre_entry_runup_minutes": 60,
            "feature_cutoff": "entry_decision_at",
            "future_entry_features_allowed": False,
            "authority": "observation_only",
        },
    )
    result["run_id"] = run_id
    _write_output(result, args.output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Analyze point-in-time entry context for complete "
            "NO_OPPORTUNITY_LOSS PAPER trades without changing PAPER."
        )
    )
    parser.add_argument(
        "--loss-path-run-id",
        required=True,
    )
    parser.add_argument("--output")
    args = parser.parse_args()

    result = asyncio.run(run(args))
    print("=== ENTRY FAILURE ANALYZER V1.1 ===")
    print(f"run_id={result['run_id']}")
    print(
        "source_loss_path_run_id="
        f"{result['source_loss_path_run_id']}"
    )
    print(f"samples={result['sample_size']}")
    print(
        "entry_context_complete="
        f"{result['entry_context_complete_count']}"
    )
    print(
        "entry_context_incomplete="
        f"{result['entry_context_incomplete_count']}"
    )
    print(f"evidence_quality={result['evidence_quality']}")
    for key, value in result["feature_coverage_counts"].items():
        print(f"feature_coverage[{key}]={value}")
    for key, value in result[
        "untestable_failure_family_counts"
    ].items():
        print(f"untestable_family[{key}]={value}")
    for key, value in result["primary_failure_counts"].items():
        print(f"primary_failure[{key}]={value}")
    for key, value in result["diagnostic_tag_counts"].items():
        print(f"diagnostic_tag[{key}]={value}")
    print(f"next_stage={result['next_stage']}")


if __name__ == "__main__":
    main()
