from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.services.learning_analysis_repository import (
    PostgresLearningAnalysisRepository,
)
from app.services.learning_repository import PostgresLearningRepository
from app.services.loss_path_analyzer import analyze_loss_paths


def _time(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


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

    observations = await analysis_repository.get_paper_observations(
        lineage=args.lineage,
        symbol=args.symbol,
        start=_time(args.start),
        end=_time(args.end),
    )
    losses = [
        row
        for row in observations
        if str(row.get("outcome") or "").lower() == "loss"
    ]

    paths: dict[str, list[dict[str, Any]]] = {}
    exchange = settings.market_data_provider.lower()
    for row in losses:
        opened_at = row["opened_at"]
        closed_at = row["closed_at"]
        paths[str(row["id"])] = (
            await learning_repository.get_market_candles(
                exchange=exchange,
                symbol=str(row["symbol"]),
                start=opened_at,
                end=closed_at + timedelta(minutes=1),
                interval_minutes=1,
            )
        )

    result = analyze_loss_paths(
        observations,
        path_candles_by_trade_id=paths,
        fee_bps=settings.paper_fee_bps,
        slippage_bps=settings.paper_slippage_bps,
        lineage=args.lineage,
        symbol=args.symbol,
    )
    run_id = await analysis_repository.save_analysis_run(
        result=result,
        config_snapshot={
            "lineage": args.lineage,
            "symbol": args.symbol,
            "start": args.start,
            "end": args.end,
            "market_data_provider": exchange,
            "interval_minutes": 1,
            "fee_bps": str(settings.paper_fee_bps),
            "slippage_bps": str(settings.paper_slippage_bps),
            "authority": "observation_only",
        },
    )
    result["run_id"] = run_id
    _write_output(result, args.output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Analyze PAPER loss paths without creating candidates, "
            "starting experiments, or mutating PAPER."
        )
    )
    parser.add_argument("--lineage")
    parser.add_argument("--symbol")
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--output")
    args = parser.parse_args()

    result = asyncio.run(run(args))
    print("=== LOSS/PATH FAILURE ANALYZER V1 ===")
    print(f"run_id={result['run_id']}")
    print(f"samples={result['sample_size']}")
    print(f"path_complete={result['path_complete_count']}")
    print(f"path_incomplete={result['path_incomplete_count']}")
    print(f"path_missing={result['path_missing_count']}")
    print(
        "break_even_mfe_pct="
        f"{result['estimated_break_even_mfe_pct']}"
    )
    print(f"evidence_quality={result['evidence_quality']}")
    for key, value in result["primary_failure_counts"].items():
        print(f"primary_failure[{key}]={value}")
    print(f"next_stage={result['next_stage']}")


if __name__ == "__main__":
    main()
