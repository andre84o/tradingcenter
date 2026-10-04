from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.replay_take_profit_historical import DEFAULT_SYMBOLS
from app.services.replay_take_profit_historical_runner import (
    run_replay_take_profit_historical,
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
    symbols = tuple(args.symbol or DEFAULT_SYMBOLS)
    result = await run_replay_take_profit_historical(
        replay_run_id=UUID(args.replay_run_id),
        settings=settings,
        symbols=symbols,
        prepared_cache_dir=args.prepared_cache_dir,
        rebuild_prepared_cache=args.rebuild_prepared_cache,
        workers=args.workers,
    )
    _write_output(result, args.output)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run baseline vs replay-derived take-profit full "
            "historical walk-forward for PAPER seed strategies."
        )
    )
    parser.add_argument(
        "--replay-run-id",
        required=True,
    )
    parser.add_argument(
        "--symbol",
        action="append",
        help=(
            "Historical symbol. Repeat for multiple symbols. "
            "Defaults to BTC/USD and ETH/USD."
        ),
    )
    parser.add_argument(
        "--prepared-cache-dir",
        default="/tmp/tradingcenter-prepared-cache",
    )
    parser.add_argument(
        "--rebuild-prepared-cache",
        action="store_true",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help=(
            "Parallel walk-forward windows. Uses parent-owned "
            "experiment locking and persistence."
        ),
    )
    parser.add_argument("--output")
    args = parser.parse_args()

    result = asyncio.run(run(args))
    print("=== REPLAY TAKE-PROFIT HISTORICAL VALIDATION V1 ===")
    print(
        "source_replay_run_id="
        f"{result['source_replay_run_id']}"
    )
    print(f"plans={result['plan_count']}")
    for row in result["outcomes"]:
        print(
            f"symbol={row['symbol']} "
            f"variant={row['variant_role']} "
            f"take_profit_rr={row['variant_value']} "
            f"status={row['status']} "
            f"experiment_id={row.get('experiment_id', '-')}"
        )
    for row in result["symbol_comparisons"]:
        delta = row["derived_minus_baseline"]
        print(
            f"comparison symbol={row['symbol']} "
            f"compound_delta={delta['compound_return_pct']} "
            f"trade_delta={delta['trade_count']} "
            f"win_rate_delta={delta['win_rate_pct']} "
            f"drawdown_delta={delta['worst_max_drawdown_pct']}"
        )
    print("historical_validation_started=false")
    print("evidence_policy_started=false")
    print("paper_mutated=false")
    print("promotion_started=false")


if __name__ == "__main__":
    main()
