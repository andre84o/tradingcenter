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
    round_trip_friction_pct,
    run_directional_swing_research,
)
from app.services.directional_swing_sweep import (
    ECONOMIC_ROOM_SWEEP_VERSION,
    build_economic_room_sweep_profiles,
)
from app.services.repository_factory import (
    create_backtest_repository,
    create_research_results_repository,
)


DEFAULT_SYMBOLS = ("BTC/USD",)
DEFAULT_MONTHS = ("2026-04",)
DEFAULT_TARGETS = (
    Decimal("2.00"),
    Decimal("2.25"),
    Decimal("2.50"),
    Decimal("2.75"),
    Decimal("3.00"),
)
TIMEFRAMES = (1, 5, 15, 60, 240, 1440)
HISTORY_CANDLES = 240
WARMUP_REQUIRED = 200


def _parse_csv(value: str) -> list[str]:
    return [
        item.strip()
        for item in value.split(",")
        if item.strip()
    ]


def _parse_targets(value: str) -> list[Decimal]:
    return [
        Decimal(item)
        for item in _parse_csv(value)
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


async def _persist_result(
    *,
    results_repository: Any,
    experiment_id: UUID,
    result: dict[str, Any],
    start: datetime,
    entry_end: datetime,
    exit_tail_end: datetime,
) -> None:
    await results_repository.upsert_directional_swing_window(
        experiment_id=experiment_id,
        result=result,
        evaluation_start=start,
        entry_window_end=entry_end,
        exit_tail_end=exit_tail_end,
    )
    await results_repository.mark_experiment_status(
        experiment_id=experiment_id,
        status="completed",
        summary=directional_swing_summary(result),
        error_metadata={},
    )


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Research-only economic-room sweep for the "
            "directional support/resistance swing policy."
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
        "--targets",
        default=",".join(
            str(value)
            for value in DEFAULT_TARGETS
        ),
        help=(
            "Effective economic-room targets in percent. "
            "Example: 2.00,2.25,2.50,2.75,3.00"
        ),
    )
    parser.add_argument(
        "--initial-capital",
        type=Decimal,
        default=Decimal("1000"),
    )
    parser.add_argument(
        "--output",
        default=(
            "/tmp/directional-swing-economic-room-sweep.json"
        ),
    )
    args = parser.parse_args()

    if args.initial_capital <= 0:
        raise SystemExit("--initial-capital must be positive")

    base_profile = get_directional_swing_profile(
        args.lineage
    )
    if base_profile["requires_event_context"]:
        raise SystemExit(
            "Directional swing News profile is fail-closed: "
            "point-in-time historical event context is required."
        )

    settings = get_settings()
    backtest_repository = create_backtest_repository(
        settings
    )
    results_repository = create_research_results_repository(
        settings
    )
    exchange = settings.market_data_provider.lower()
    symbols = [
        value.upper()
        for value in _parse_csv(args.symbols)
    ]
    months = _parse_csv(args.months)

    friction_by_direction = {
        direction: round_trip_friction_pct(
            direction=direction,
            market_price=Decimal("100"),
            fee_bps=settings.paper_fee_bps,
            slippage_bps=settings.paper_slippage_bps,
        )
        for direction in ("long", "short")
    }
    friction_reference = max(
        friction_by_direction.values()
    )
    variants = build_economic_room_sweep_profiles(
        base_profile=base_profile,
        targets=_parse_targets(args.targets),
        friction_reference_pct=friction_reference,
    )

    print(
        "AI provider calls=0 "
        "(directional economic-room sweep)",
        flush=True,
    )
    print(
        "PAPER strategy changed=false "
        "SHORT execution authority=false "
        "history_prepare_reused=true",
        flush=True,
    )
    print(
        "friction_reference_pct="
        f"{friction_reference}",
        flush=True,
    )

    all_results: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for symbol in symbols:
        for month in months:
            start, entry_end = _month_window(month)
            exit_tail_end = entry_end + timedelta(
                days=8,
                minutes=2,
            )
            print(
                f"\n=== {symbol} {month} PREPARE ONCE ===",
                flush=True,
            )

            candle_sets = await _load_window(
                repository=backtest_repository,
                exchange=exchange,
                symbol=symbol,
                evaluation_start=start,
                evaluation_end=entry_end,
            )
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
                skipped.append(
                    {
                        "symbol": symbol,
                        "month": month,
                        "reason": "insufficient_ema200_warmup",
                        "warmup_counts": counts,
                    }
                )
                print(
                    f"skip insufficient warmup: {missing}",
                    flush=True,
                )
                continue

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

            for variant in variants:
                target = Decimal(
                    variant["economic_room_target_pct"]
                )
                profile = variant["profile"]
                plan = build_directional_swing_experiment_plan(
                    exchange=exchange,
                    symbol=symbol,
                    lineage=args.lineage,
                    profile=profile,
                    initial_capital_usd=args.initial_capital,
                    fee_bps=settings.paper_fee_bps,
                    slippage_bps=settings.paper_slippage_bps,
                    evaluation_start=start,
                    entry_window_end=entry_end,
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

                print(
                    "\n--- target="
                    f"{target}% "
                    "net_margin="
                    f"{profile['minimum_net_profit_pct']}% "
                    f"experiment_id={experiment_id} "
                    f"created={created} ---",
                    flush=True,
                )

                try:
                    result = run_directional_swing_research(
                        prepared=prepared,
                        lineage=args.lineage,
                        initial_capital_usd=(
                            args.initial_capital
                        ),
                        fee_bps=settings.paper_fee_bps,
                        slippage_bps=(
                            settings.paper_slippage_bps
                        ),
                        entry_window_end=entry_end,
                        profile_override=profile,
                    )
                    result.update(
                        {
                            "symbol": symbol,
                            "month": month,
                            "research_experiment_id": str(
                                experiment_id
                            ),
                            "sweep_version": (
                                ECONOMIC_ROOM_SWEEP_VERSION
                            ),
                            "economic_room_target_pct": str(
                                target
                            ),
                            "friction_reference_pct": str(
                                friction_reference
                            ),
                            "sweep_minimum_net_profit_pct": (
                                profile[
                                    "minimum_net_profit_pct"
                                ]
                            ),
                        }
                    )
                    await _persist_result(
                        results_repository=results_repository,
                        experiment_id=experiment_id,
                        result=result,
                        start=start,
                        entry_end=entry_end,
                        exit_tail_end=exit_tail_end,
                    )
                except Exception as exc:
                    try:
                        await (
                            results_repository.mark_experiment_status(
                                experiment_id=experiment_id,
                                status="failed",
                                error_metadata={
                                    "reason": (
                                        "economic_room_sweep_failed"
                                    ),
                                    "target_pct": str(target),
                                    "error": str(exc),
                                },
                            )
                        )
                    finally:
                        raise

                all_results.append(result)
                print(
                    f"return={result['return_pct']}% "
                    f"dd={result['max_drawdown_pct']}% "
                    f"trades={result['trade_count']} "
                    f"W/L/F={result['wins']}/"
                    f"{result['losses']}/"
                    f"{result['flats']} "
                    f"mean_alloc_pct="
                    f"{result['mean_allocation_pct']} "
                    f"friction_usd="
                    f"{Decimal(result['total_entry_fees_usd']) + Decimal(result['total_exit_fees_usd']) + Decimal(result['total_slippage_cost_usd'])}",
                    flush=True,
                )

    ranked = sorted(
        all_results,
        key=lambda row: (
            -Decimal(str(row["return_pct"])),
            Decimal(str(row["max_drawdown_pct"])),
            int(row["trade_count"]),
        ),
    )

    payload = {
        "research_only": True,
        "sweep_version": ECONOMIC_ROOM_SWEEP_VERSION,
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
            "reference_pct": str(friction_reference),
            "by_direction_pct": {
                key: str(value)
                for key, value
                in friction_by_direction.items()
            },
        },
        "targets": [
            variant["economic_room_target_pct"]
            for variant in variants
        ],
        "results": all_results,
        "ranking": [
            {
                "economic_room_target_pct": row[
                    "economic_room_target_pct"
                ],
                "return_pct": row["return_pct"],
                "max_drawdown_pct": row[
                    "max_drawdown_pct"
                ],
                "trade_count": row["trade_count"],
                "wins": row["wins"],
                "losses": row["losses"],
                "research_experiment_id": row[
                    "research_experiment_id"
                ],
            }
            for row in ranked
        ],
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

    print("\n=== RANKING ===")
    for row in payload["ranking"]:
        print(
            "target="
            f"{row['economic_room_target_pct']}% "
            f"return={row['return_pct']}% "
            f"dd={row['max_drawdown_pct']}% "
            f"trades={row['trade_count']} "
            f"W/L={row['wins']}/{row['losses']} "
            f"experiment_id={row['research_experiment_id']}"
        )
    print(f"\nresults_json={output}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
