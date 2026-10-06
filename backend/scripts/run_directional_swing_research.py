from __future__ import annotations

import argparse
import asyncio
import json
from calendar import monthrange
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from app.config import get_settings
from app.services.backtest import prepare_multitimeframe_backtest
from app.services.directional_swing_experiment import (
    build_directional_swing_experiment_plan,
    directional_swing_summary,
)
from app.services.directional_swing_policy import (
    get_directional_swing_profile,
)
from app.services.directional_swing_research import (
    run_directional_swing_research,
)
from app.services.repository_factory import (
    create_backtest_repository,
    create_research_results_repository,
)


DEFAULT_SYMBOLS = ("BTC/USD", "ETH/USD")
DEFAULT_MONTHS = ("2026-04",)
TIMEFRAMES = (1, 5, 15, 60, 240, 1440)
HISTORY_CANDLES = 240
WARMUP_REQUIRED = 200


def _parse_csv(value: str) -> list[str]:
    return [
        item.strip()
        for item in value.split(",")
        if item.strip()
    ]


def _month_window(
    value: str,
) -> tuple[datetime, datetime]:
    try:
        year_text, month_text = value.split("-", 1)
        year = int(year_text)
        month = int(month_text)
        monthrange(year, month)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Invalid month {value!r}; expected YYYY-MM"
        ) from exc

    start = datetime(
        year,
        month,
        1,
        tzinfo=timezone.utc,
    )
    end = (
        datetime(
            year + 1,
            1,
            1,
            tzinfo=timezone.utc,
        )
        if month == 12
        else datetime(
            year,
            month + 1,
            1,
            tzinfo=timezone.utc,
        )
    )
    return start, end


def _open_time(row: dict[str, Any]) -> datetime:
    parsed = datetime.fromisoformat(
        str(row["open_time"]).replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


async def _load_window(
    *,
    repository: Any,
    exchange: str,
    symbol: str,
    evaluation_start: datetime,
    evaluation_end: datetime,
) -> dict[int, list[dict[str, Any]]]:
    exit_tail_end = evaluation_end + timedelta(
        days=8,
        minutes=2,
    )

    async def load(
        interval: int,
    ) -> tuple[int, list[dict[str, Any]]]:
        warmup_start = evaluation_start - timedelta(
            minutes=interval * HISTORY_CANDLES * 2
        )
        rows = await repository.get_historical_candles_between(
            exchange=exchange,
            symbol=symbol,
            interval_minutes=interval,
            start=warmup_start,
            end=exit_tail_end,
        )
        return interval, rows

    return dict(
        await asyncio.gather(
            *(load(interval) for interval in TIMEFRAMES)
        )
    )


def _warmup_counts(
    *,
    candle_sets: dict[int, list[dict[str, Any]]],
    evaluation_start: datetime,
) -> dict[int, int]:
    return {
        interval: sum(
            1
            for row in rows
            if _open_time(row) < evaluation_start
        )
        for interval, rows in candle_sets.items()
    }


def _progress(payload: dict[str, Any]) -> None:
    phase = payload.get("phase")
    completed = int(payload.get("completed") or 0)
    total = int(payload.get("total") or 0)
    if (
        completed == 0
        or completed == total
        or completed % 500 == 0
    ):
        pct = (
            completed / total * 100.0
            if total
            else 0.0
        )
        print(
            f"{phase} {completed}/{total} ({pct:.1f}%)",
            flush=True,
        )


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Research-only support/resistance swing simulator "
            "with LONG + synthetic SHORT."
        )
    )
    parser.add_argument(
        "--symbols",
        default=",".join(DEFAULT_SYMBOLS),
    )
    parser.add_argument(
        "--months",
        default=",".join(DEFAULT_MONTHS),
    )
    parser.add_argument(
        "--lineage",
        default="momentum-day",
    )
    parser.add_argument(
        "--initial-capital",
        type=Decimal,
        default=Decimal("1000"),
    )
    parser.add_argument(
        "--output",
        default="/tmp/directional-swing-research.json",
    )
    args = parser.parse_args()

    profile = get_directional_swing_profile(
        args.lineage
    )
    if profile["requires_event_context"]:
        raise SystemExit(
            "Directional swing News profile is fail-closed: "
            "point-in-time historical event context is required."
        )
    if args.initial_capital <= 0:
        raise SystemExit("--initial-capital must be positive")

    settings = get_settings()
    repository = create_backtest_repository(settings)
    results_repository = create_research_results_repository(
        settings
    )
    exchange = settings.market_data_provider.lower()
    symbols = [
        value.upper()
        for value in _parse_csv(args.symbols)
    ]
    months = _parse_csv(args.months)

    print(
        "AI provider calls=0 "
        "(directional support/resistance research only)",
        flush=True,
    )
    print(
        "PAPER strategy changed=false "
        "SHORT execution authority=false "
        "max_hold=8d min_hold=0",
        flush=True,
    )

    results: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    database_runs: list[dict[str, Any]] = []

    for symbol in symbols:
        for month in months:
            start, end = _month_window(month)
            exit_tail_end = end + timedelta(
                days=8,
                minutes=2,
            )
            plan = build_directional_swing_experiment_plan(
                exchange=exchange,
                symbol=symbol,
                lineage=args.lineage,
                profile=profile,
                initial_capital_usd=args.initial_capital,
                fee_bps=settings.paper_fee_bps,
                slippage_bps=settings.paper_slippage_bps,
                evaluation_start=start,
                entry_window_end=end,
                exit_tail_end=exit_tail_end,
                base_interval_minutes=1,
                evaluation_interval_minutes=15,
                history_candles=HISTORY_CANDLES,
                warmup_required=WARMUP_REQUIRED,
                timeframes=TIMEFRAMES,
            )
            experiment, created = (
                await results_repository.create_idempotent_experiment(
                    plan=plan
                )
            )
            experiment_id = UUID(str(experiment["id"]))
            await results_repository.mark_experiment_status(
                experiment_id=experiment_id,
                status="running",
                summary={},
                error_metadata={},
            )
            database_runs.append(
                {
                    "symbol": symbol,
                    "month": month,
                    "experiment_id": str(experiment_id),
                    "created": created,
                    "experiment_fingerprint": plan[
                        "experiment_fingerprint"
                    ],
                }
            )
            print(
                f"\n=== {symbol} {month} PREPARE ===",
                flush=True,
            )
            print(
                "research_experiment_id="
                f"{experiment_id} created={created}",
                flush=True,
            )
            try:
                candle_sets = await _load_window(
                    repository=repository,
                    exchange=exchange,
                    symbol=symbol,
                    evaluation_start=start,
                    evaluation_end=end,
                )
            except Exception as exc:
                await results_repository.mark_experiment_status(
                    experiment_id=experiment_id,
                    status="failed",
                    error_metadata={
                        "reason": "historical_data_load_failed",
                        "error": str(exc),
                    },
                )
                raise
            counts = _warmup_counts(
                candle_sets=candle_sets,
                evaluation_start=start,
            )
            missing = {
                interval: count
                for interval, count in counts.items()
                if count < WARMUP_REQUIRED
            }
            if missing:
                skipped_result = {
                    "symbol": symbol,
                    "month": month,
                    "reason": "insufficient_ema200_warmup",
                    "warmup_counts": counts,
                    "research_experiment_id": str(
                        experiment_id
                    ),
                }
                skipped.append(skipped_result)
                await results_repository.mark_experiment_status(
                    experiment_id=experiment_id,
                    status="completed",
                    summary={
                        "research_kind": "directional_swing",
                        "policy_version": profile[
                            "policy_version"
                        ],
                        "skipped": True,
                        **skipped_result,
                    },
                )
                print(
                    f"skip insufficient warmup: {missing}",
                    flush=True,
                )
                continue

            try:
                prepared = prepare_multitimeframe_backtest(
                    candle_sets=candle_sets,
                    symbol=symbol,
                    base_interval_minutes=1,
                    evaluation_interval_minutes=15,
                    history_candles=HISTORY_CANDLES,
                    min_candles=40,
                    evaluation_start=start,
                    evaluation_end=exit_tail_end,
                    progress_callback=_progress,
                    progress_every=500,
                )
            except ValueError as exc:
                failed_result = {
                    "symbol": symbol,
                    "month": month,
                    "reason": "prepare_failed",
                    "error": str(exc),
                    "research_experiment_id": str(
                        experiment_id
                    ),
                }
                skipped.append(failed_result)
                await results_repository.mark_experiment_status(
                    experiment_id=experiment_id,
                    status="failed",
                    error_metadata=failed_result,
                )
                print(f"skip prepare failed: {exc}", flush=True)
                continue

            try:
                result = run_directional_swing_research(
                    prepared=prepared,
                    lineage=args.lineage,
                    initial_capital_usd=args.initial_capital,
                    fee_bps=settings.paper_fee_bps,
                    slippage_bps=settings.paper_slippage_bps,
                    entry_window_end=end,
                )
                result["symbol"] = symbol
                result["month"] = month
                result["research_experiment_id"] = str(
                    experiment_id
                )
                await (
                    results_repository.upsert_directional_swing_window(
                        experiment_id=experiment_id,
                        result=result,
                        evaluation_start=start,
                        entry_window_end=end,
                        exit_tail_end=exit_tail_end,
                    )
                )
                await results_repository.mark_experiment_status(
                    experiment_id=experiment_id,
                    status="completed",
                    summary=directional_swing_summary(result),
                    error_metadata={},
                )
            except Exception as exc:
                try:
                    await results_repository.mark_experiment_status(
                        experiment_id=experiment_id,
                        status="failed",
                        error_metadata={
                            "reason": (
                                "directional_swing_run_or_persistence_failed"
                            ),
                            "error": str(exc),
                        },
                    )
                finally:
                    raise

            results.append(result)
            print(
                f"db_persisted=true experiment_id={experiment_id}",
                flush=True,
            )

            print(
                f"return={result['return_pct']}% "
                f"dd={result['max_drawdown_pct']}% "
                f"trades={result['trade_count']} "
                f"W/L/F={result['wins']}/"
                f"{result['losses']}/"
                f"{result['flats']} "
                f"directions={result['direction_entries']} "
                f"mean_hold_min={result['mean_holding_minutes']} "
                f"mean_alloc_pct={result['mean_allocation_pct']}",
                flush=True,
            )
            print(
                "exits="
                + json.dumps(
                    result["exit_reason_counts"],
                    sort_keys=True,
                ),
                flush=True,
            )
            print(
                "entry_rejections="
                + json.dumps(
                    result["setup_rejection_counts"],
                    sort_keys=True,
                ),
                flush=True,
            )
            print(
                "entry_rejection_details="
                + json.dumps(
                    result["setup_rejection_detail_counts"],
                    sort_keys=True,
                ),
                flush=True,
            )

    trade_count = sum(
        int(row["trade_count"])
        for row in results
    )
    wins = sum(int(row["wins"]) for row in results)
    losses = sum(int(row["losses"]) for row in results)
    mean_return = (
        sum(
            Decimal(str(row["return_pct"]))
            for row in results
        )
        / Decimal(len(results))
        if results
        else Decimal("0")
    )

    payload = {
        "research_only": True,
        "policy_version": profile["policy_version"],
        "profile": profile,
        "authority": {
            "paper": False,
            "live": False,
            "risk_guard_mutation": False,
            "promotion": False,
        },
        "friction": {
            "fee_bps": str(settings.paper_fee_bps),
            "slippage_bps": str(
                settings.paper_slippage_bps
            ),
            "short_funding": "excluded_research_only",
        },
        "summary": {
            "windows": len(results),
            "trades": trade_count,
            "wins": wins,
            "losses": losses,
            "mean_return_pct": str(mean_return),
        },
        "database_persistence": {
            "enabled": True,
            "experiments": database_runs,
        },
        "windows": results,
        "skipped": skipped,
    }

    output = Path(args.output)
    output.write_text(
        json.dumps(
            payload,
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    print(f"\nresults_json={output}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
