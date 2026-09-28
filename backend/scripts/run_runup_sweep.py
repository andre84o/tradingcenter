import argparse
import asyncio
import json
from calendar import monthrange
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.domain.models import BacktestMode
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.backtest import (
    prepare_multitimeframe_backtest,
    run_multitimeframe_backtest,
)
from app.services.backtest_analysis import (
    run_runup_parameter_sweep,
    summarize_runup_sweep,
)
from app.services.backtest_repository import (
    SupabaseBacktestRepository,
)


DEFAULT_LOOKBACKS = (30, 60, 90, 120)
DEFAULT_RUNUPS = (
    Decimal("0.25"),
    Decimal("0.50"),
    Decimal("0.75"),
    Decimal("1.00"),
    Decimal("1.25"),
    Decimal("1.50"),
)
DEFAULT_MONTHS = ("2026-04", "2026-05", "2026-06")
DEFAULT_SYMBOLS = ("BTC/USD", "ETH/USD")


def _parse_csv(value: str) -> list[str]:
    return [
        item.strip()
        for item in value.split(",")
        if item.strip()
    ]


def _month_window(value: str) -> tuple[datetime, datetime]:
    try:
        year_text, month_text = value.split("-", 1)
        year = int(year_text)
        month = int(month_text)
        monthrange(year, month)
    except (ValueError, TypeError) as exc:
        raise ValueError(
            f"Invalid month {value!r}; expected YYYY-MM"
        ) from exc

    start = datetime(
        year,
        month,
        1,
        tzinfo=timezone.utc,
    )
    if month == 12:
        end = datetime(
            year + 1,
            1,
            1,
            tzinfo=timezone.utc,
        )
    else:
        end = datetime(
            year,
            month + 1,
            1,
            tzinfo=timezone.utc,
        )
    return start, end


def _open_time(row: dict[str, Any]) -> datetime:
    parsed = datetime.fromisoformat(
        str(row["open_time"]).replace(
            "Z",
            "+00:00",
        )
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(
            tzinfo=timezone.utc
        )
    return parsed.astimezone(timezone.utc)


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


async def _load_window(
    *,
    repository: SupabaseBacktestRepository,
    exchange: str,
    symbol: str,
    timeframes: list[int],
    history_candles: int,
    evaluation_start: datetime,
    evaluation_end: datetime,
) -> dict[int, list[dict[str, Any]]]:
    async def load(interval: int):
        warmup_start = (
            evaluation_start
            - timedelta(
                minutes=(
                    interval
                    * history_candles
                    * 2
                )
            )
        )
        rows = await repository.get_historical_candles_between(
            exchange=exchange,
            symbol=symbol,
            interval_minutes=interval,
            start=warmup_start,
            end=evaluation_end,
        )
        return interval, rows

    loaded = await asyncio.gather(
        *[
            load(interval)
            for interval in timeframes
        ]
    )
    return dict(loaded)


def _compact_baseline(
    *,
    symbol: str,
    month: str,
    cost_scenario: str,
    result: dict[str, Any],
) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "month": month,
        "cost_scenario": cost_scenario,
        "return_pct": result["return_pct"],
        "max_drawdown_pct": result[
            "max_drawdown_pct"
        ],
        "trade_count": result["trade_count"],
        "wins": result["wins"],
        "losses": result["losses"],
        "exchange_fee_usd": result[
            "exchange_fee_usd"
        ],
        "slippage_cost_usd": result[
            "slippage_cost_usd"
        ],
    }


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run the deterministic run-up entry-gate sweep "
            "across independent calendar windows."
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
        "--mode",
        choices=["faithful", "research"],
        default="faithful",
    )
    parser.add_argument(
        "--output",
        default="/tmp/tradingcenter-runup-sweep.json",
    )
    args = parser.parse_args()

    settings = get_settings()
    symbols = [
        item.upper()
        for item in _parse_csv(args.symbols)
    ]
    months = _parse_csv(args.months)
    mode = BacktestMode(args.mode)

    unsupported = [
        symbol
        for symbol in symbols
        if symbol
        not in settings.market_data_symbol_list
    ]
    if unsupported:
        raise SystemExit(
            "Unsupported symbols: "
            + ", ".join(unsupported)
        )

    genome = next(
        (
            item
            for item in SEED_AGENT_GENOMES
            if item["lineage"] == args.lineage
        ),
        None,
    )
    if genome is None:
        raise SystemExit(
            f"Unknown lineage: {args.lineage}"
        )

    repository = SupabaseBacktestRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    exchange = settings.market_data_provider.lower()
    timeframes = settings.quant_timeframe_list
    base_interval = min(timeframes)
    evaluation_interval = max(
        1,
        settings.intelligence_poll_seconds // 60,
    )
    cost_scenarios = [
        (
            "frictionless",
            Decimal("0"),
            Decimal("0"),
        ),
        (
            "paper_config",
            settings.paper_fee_bps,
            settings.paper_slippage_bps,
        ),
    ]

    print(
        "AI provider calls=0 "
        "(deterministic historical sweep only)",
        flush=True,
    )
    print(
        "lookbacks="
        + ",".join(map(str, DEFAULT_LOOKBACKS))
        + " runups="
        + ",".join(
            str(value)
            for value in DEFAULT_RUNUPS
        ),
        flush=True,
    )

    all_rows: list[dict[str, Any]] = []
    baselines: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for symbol in symbols:
        for month in months:
            evaluation_start, evaluation_end = (
                _month_window(month)
            )
            print(
                f"\n=== {symbol} {month} ===",
                flush=True,
            )
            candle_sets = await _load_window(
                repository=repository,
                exchange=exchange,
                symbol=symbol,
                timeframes=timeframes,
                history_candles=(
                    settings.quant_history_candles
                ),
                evaluation_start=evaluation_start,
                evaluation_end=evaluation_end,
            )
            warmup = _warmup_counts(
                candle_sets=candle_sets,
                evaluation_start=evaluation_start,
            )
            missing = {
                interval: (
                    settings.quant_history_candles
                    - count
                )
                for interval, count in warmup.items()
                if count
                < settings.quant_history_candles
            }
            if missing:
                item = {
                    "symbol": symbol,
                    "month": month,
                    "reason": (
                        "insufficient_pre_window_warmup"
                    ),
                    "warmup_counts": warmup,
                    "required_per_timeframe": (
                        settings.quant_history_candles
                    ),
                    "missing": missing,
                }
                skipped.append(item)
                print(
                    "SKIP exact month: insufficient "
                    "pre-window warm-up "
                    f"counts={warmup}",
                    flush=True,
                )
                continue

            prepared = prepare_multitimeframe_backtest(
                candle_sets=candle_sets,
                symbol=symbol,
                base_interval_minutes=base_interval,
                evaluation_interval_minutes=(
                    evaluation_interval
                ),
                history_candles=(
                    settings.quant_history_candles
                ),
                min_candles=settings.quant_min_candles,
                evaluation_start=evaluation_start,
                evaluation_end=evaluation_end,
            )
            print(
                "prepared "
                f"evaluations={len(prepared.evaluation_points)} "
                "quant_computations="
                f"{prepared.quant_snapshot_computations}",
                flush=True,
            )

            for (
                cost_name,
                fee_bps,
                slippage_bps,
            ) in cost_scenarios:
                baseline = run_multitimeframe_backtest(
                    candle_sets=candle_sets,
                    genome=genome,
                    symbol=symbol,
                    base_interval_minutes=base_interval,
                    initial_capital_usd=Decimal("100"),
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                    assumed_ai_cost_per_15m_usd=(
                        Decimal("0")
                    ),
                    evaluation_interval_minutes=(
                        evaluation_interval
                    ),
                    mode=mode,
                    history_candles=(
                        settings.quant_history_candles
                    ),
                    min_candles=(
                        settings.quant_min_candles
                    ),
                    prepared=prepared,
                )
                compact = _compact_baseline(
                    symbol=symbol,
                    month=month,
                    cost_scenario=cost_name,
                    result=baseline,
                )
                baselines.append(compact)
                print(
                    f"baseline {cost_name}: "
                    f"return={compact['return_pct']}% "
                    f"trades={compact['trade_count']} "
                    f"wins={compact['wins']} "
                    f"losses={compact['losses']}",
                    flush=True,
                )

            rows = run_runup_parameter_sweep(
                candle_sets=candle_sets,
                genome=genome,
                symbol=symbol,
                base_interval_minutes=base_interval,
                initial_capital_usd=Decimal("100"),
                evaluation_interval_minutes=(
                    evaluation_interval
                ),
                history_candles=(
                    settings.quant_history_candles
                ),
                min_candles=settings.quant_min_candles,
                prepared=prepared,
                mode=mode,
                lookbacks_minutes=DEFAULT_LOOKBACKS,
                max_runups_pct=DEFAULT_RUNUPS,
                cost_scenarios=cost_scenarios,
            )
            for row in rows:
                row["month"] = month
            all_rows.extend(rows)

            paper_rows = [
                row
                for row in rows
                if row["cost_scenario"]
                == "paper_config"
            ]
            best = max(
                paper_rows,
                key=lambda item: Decimal(
                    str(item["return_pct"])
                ),
            )
            print(
                "best PAPER variant in window: "
                f"lookback={best['lookback_minutes']}m "
                f"max_runup={best['max_runup_pct']}% "
                f"return={best['return_pct']}% "
                f"trades={best['trade_count']}",
                flush=True,
            )

    summary = summarize_runup_sweep(all_rows)

    print("\n=== ROBUSTNESS SUMMARY: PAPER CONFIG ===")
    paper_summary = [
        item
        for item in summary
        if item["cost_scenario"]
        == "paper_config"
    ]
    for item in paper_summary[:12]:
        print(
            f"{item['lookback_minutes']}m/"
            f"{item['max_runup_pct']}% "
            f"windows={item['windows']} "
            f"positive={item['positive_windows']} "
            f"mean={item['mean_return_pct']}% "
            f"median={item['median_return_pct']}% "
            f"worst={item['worst_return_pct']}% "
            f"mean_dd={item['mean_drawdown_pct']}% "
            f"trades={item['total_trades']}"
        )

    if skipped:
        print("\n=== SKIPPED WINDOWS ===")
        for item in skipped:
            print(
                f"{item['symbol']} {item['month']}: "
                f"{item['reason']} "
                f"warmup={item['warmup_counts']}"
            )
        print(
            "Exact April evaluation requires pre-April "
            "warm-up candles. The current Q2 archive starts "
            "on 2026-04-01, so import late-March history "
            "before treating April as a complete window.",
            flush=True,
        )

    payload = {
        "lineage": args.lineage,
        "mode": mode.value,
        "symbols": symbols,
        "months": months,
        "lookbacks_minutes": list(
            DEFAULT_LOOKBACKS
        ),
        "max_runups_pct": [
            str(value)
            for value in DEFAULT_RUNUPS
        ],
        "cost_scenarios": [
            {
                "name": name,
                "fee_bps": str(fee),
                "slippage_bps": str(slippage),
            }
            for name, fee, slippage
            in cost_scenarios
        ],
        "baselines": baselines,
        "rows": all_rows,
        "summary": summary,
        "skipped": skipped,
        "ai_provider_calls": 0,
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
    print(
        f"\nresults_json={output}",
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
