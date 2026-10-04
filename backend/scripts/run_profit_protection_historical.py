from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.services.profit_protection_historical import DEFAULT_SYMBOLS
from app.services.profit_protection_historical_runner import (
    run_profit_protection_historical,
)


DEFAULT_SOURCE_RESULT = (
    "/tmp/tradingcenter-profit-protection-research.json"
)


def _load_source_result(path: str) -> dict[str, Any]:
    payload = json.loads(
        Path(path).read_text(encoding="utf-8")
    )
    if not isinstance(payload, dict):
        raise SystemExit(
            "Profit-protection source result must be a JSON object"
        )
    return payload


def _write_output(
    result: dict[str, Any],
    output: str | None,
) -> None:
    if not output:
        return
    Path(output).write_text(
        json.dumps(
            result,
            indent=2,
            sort_keys=True,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )


async def run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    source_result = _load_source_result(
        args.source_result
    )
    symbols = tuple(args.symbol or DEFAULT_SYMBOLS)
    result = await run_profit_protection_historical(
        source_result=source_result,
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
            "Run baseline vs frozen 1.0% activation / "
            "0.5% trailing-stop historical walk-forward."
        )
    )
    parser.add_argument(
        "--source-result",
        default=DEFAULT_SOURCE_RESULT,
        help=(
            "Profit Protection Research v1 JSON source. "
            f"Default: {DEFAULT_SOURCE_RESULT}"
        ),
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
    print(
        "=== PROFIT PROTECTION HISTORICAL VALIDATION V1 ==="
    )
    print(
        "source_result_fingerprint="
        f"{result['source_result_fingerprint']}"
    )
    print(
        "frozen_rule=activation_1.0pct/trail_0.5pct"
    )
    print(f"plans={result['plan_count']}")
    for row in result["outcomes"]:
        print(
            f"symbol={row['symbol']} "
            f"variant={row['variant_role']} "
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
            f"drawdown_delta="
            f"{delta['worst_max_drawdown_pct']}"
        )
    print("historical_validation_started=false")
    print("evidence_policy_started=false")
    print("paper_mutated=false")
    print("promotion_started=false")


if __name__ == "__main__":
    main()
