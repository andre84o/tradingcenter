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
    build_price_runup_gate,
    market_structure_entry_gate_variants,
    summarize_market_structure_experiments,
)
from app.services.backtest_repository import (
    SupabaseBacktestRepository,
)

DEFAULT_MONTHS = ("2026-04", "2026-05", "2026-06")
DEFAULT_SYMBOLS = ("BTC/USD", "ETH/USD")
DEFAULT_VARIANTS = (
    "A_runup_baseline",
    "B_strong_support_near",
    "C_no_near_strong_resistance",
    "D_support_stronger_than_resistance",
    "E_support_confirmed_15m_60m",
    "F_structure_confluence",
)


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


def _warmup_complete(
    *,
    candle_sets: dict[int, list[dict[str, Any]]],
    evaluation_start: datetime,
    required: int,
) -> tuple[bool, dict[int, int]]:
    counts = {
        interval: sum(
            1
            for row in rows
            if _open_time(row) < evaluation_start
        )
        for interval, rows in candle_sets.items()
    }
    return (
        all(
            count >= required
            for count in counts.values()
        ),
        counts,
    )


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run deterministic market-structure "
            "entry-gate experiments."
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
        "--variants",
        default=",".join(DEFAULT_VARIANTS),
        help=(
            "Comma-separated market-structure variants to run. "
            "Use a frozen subset for out-of-sample validation."
        ),
    )
    parser.add_argument(
        "--lookback",
        type=int,
        default=120,
    )
    parser.add_argument(
        "--max-runup",
        type=Decimal,
        default=Decimal("0.25"),
    )
    parser.add_argument(
        "--structure-timeframes",
        default="15,60",
    )
    parser.add_argument(
        "--strong-min",
        type=Decimal,
        default=Decimal("70"),
    )
    parser.add_argument(
        "--max-support-distance",
        type=Decimal,
        default=Decimal("1"),
    )
    parser.add_argument(
        "--max-resistance-distance",
        type=Decimal,
        default=Decimal("0.75"),
    )
    parser.add_argument(
        "--output",
        default=(
            "/tmp/"
            "tradingcenter-market-structure-entry-test.json"
        ),
    )
    args = parser.parse_args()

    if args.lookback <= 0:
        raise SystemExit("--lookback must be positive")
    if args.max_runup < 0:
        raise SystemExit("--max-runup cannot be negative")
    if not Decimal("0") <= args.strong_min <= Decimal("100"):
        raise SystemExit("--strong-min must be between 0 and 100")
    if args.max_support_distance < 0:
        raise SystemExit(
            "--max-support-distance cannot be negative"
        )
    if args.max_resistance_distance < 0:
        raise SystemExit(
            "--max-resistance-distance cannot be negative"
        )

    settings = get_settings()
    symbols = [
        value.upper()
        for value in _parse_csv(args.symbols)
    ]
    months = _parse_csv(args.months)
    selected_variants = _parse_csv(args.variants)
    if not selected_variants:
        raise SystemExit("--variants cannot be empty")
    unknown_variants = [
        item
        for item in selected_variants
        if item not in DEFAULT_VARIANTS
    ]
    if unknown_variants:
        raise SystemExit(
            "Unknown variants: "
            + ", ".join(unknown_variants)
        )
    structure_timeframes = tuple(
        int(value)
        for value in _parse_csv(
            args.structure_timeframes
        )
    )
    if not structure_timeframes:
        raise SystemExit(
            "--structure-timeframes cannot be empty"
        )

    missing_timeframes = [
        interval
        for interval in structure_timeframes
        if interval not in settings.quant_timeframe_list
    ]
    if missing_timeframes:
        raise SystemExit(
            "Structure timeframes are not configured: "
            + ",".join(map(str, missing_timeframes))
        )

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

    print(
        "AI provider calls=0 "
        "(deterministic market-structure research)",
        flush=True,
    )
    print(
        f"base_gate={args.lookback}m/"
        f"{args.max_runup}% "
        f"structure_timeframes="
        f"{','.join(map(str, structure_timeframes))} "
        f"strong_min={args.strong_min} "
        f"support_max_distance="
        f"{args.max_support_distance}% "
        f"resistance_max_distance="
        f"{args.max_resistance_distance}% "
        f"variants={','.join(selected_variants)}",
        flush=True,
    )

    rows: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for symbol in symbols:
        for month in months:
            start, end = _month_window(month)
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
                evaluation_start=start,
                evaluation_end=end,
            )
            ready, warmup_counts = _warmup_complete(
                candle_sets=candle_sets,
                evaluation_start=start,
                required=settings.quant_history_candles,
            )
            if not ready:
                skipped.append(
                    {
                        "symbol": symbol,
                        "month": month,
                        "warmup_counts": warmup_counts,
                    }
                )
                print(
                    "SKIP insufficient warm-up "
                    f"counts={warmup_counts}",
                    flush=True,
                )
                continue

            def progress(update: dict[str, Any]) -> None:
                print(
                    f"{update['phase']} "
                    f"{update['completed']}/"
                    f"{update['total']} "
                    f"({update['percent']}%)",
                    flush=True,
                )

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
                evaluation_start=start,
                evaluation_end=end,
                progress_callback=progress,
                progress_every=250,
            )
            base_gate = build_price_runup_gate(
                base_candles=candle_sets[base_interval],
                base_interval_minutes=base_interval,
                lookback_minutes=args.lookback,
                max_runup_pct=args.max_runup,
            )
            variants = market_structure_entry_gate_variants(
                base_gate=base_gate,
                timeframes=structure_timeframes,
                min_strength=args.strong_min,
                max_support_distance_pct=(
                    args.max_support_distance
                ),
                max_resistance_distance_pct=(
                    args.max_resistance_distance
                ),
            )
            variants = [
                item
                for item in variants
                if item[0] in selected_variants
            ]

            for variant, gate in variants:
                result = run_multitimeframe_backtest(
                    candle_sets=candle_sets,
                    genome=genome,
                    symbol=symbol,
                    base_interval_minutes=base_interval,
                    initial_capital_usd=Decimal("100"),
                    fee_bps=settings.paper_fee_bps,
                    slippage_bps=settings.paper_slippage_bps,
                    assumed_ai_cost_per_15m_usd=Decimal("0"),
                    evaluation_interval_minutes=(
                        evaluation_interval
                    ),
                    mode=BacktestMode.FAITHFUL,
                    history_candles=(
                        settings.quant_history_candles
                    ),
                    min_candles=settings.quant_min_candles,
                    prepared=prepared,
                    entry_gate=gate,
                )
                row = {
                    "symbol": symbol,
                    "month": month,
                    "variant": variant,
                    "return_pct": result["return_pct"],
                    "max_drawdown_pct": result[
                        "max_drawdown_pct"
                    ],
                    "trade_count": result["trade_count"],
                    "wins": result["wins"],
                    "losses": result["losses"],
                    "entry_gate_rejections": result[
                        "entry_gate_rejections"
                    ],
                    "net_trade_pnl_usd": result[
                        "net_trade_pnl_usd"
                    ],
                }
                rows.append(row)
                print(
                    f"{variant}: "
                    f"return={row['return_pct']}% "
                    f"dd={row['max_drawdown_pct']}% "
                    f"trades={row['trade_count']} "
                    f"W/L={row['wins']}/{row['losses']} "
                    f"rejections="
                    f"{row['entry_gate_rejections']}",
                    flush=True,
                )

    summary = summarize_market_structure_experiments(
        rows
    )

    print(
        "\n=== MARKET STRUCTURE ENTRY SUMMARY ===",
        flush=True,
    )
    for item in summary:
        print(
            f"{item['variant']}: "
            f"mean_return={item['mean_return_pct']}% "
            f"mean_dd={item['mean_drawdown_pct']}% "
            f"trades={item['total_trades']} "
            f"win_rate={item['win_rate_pct']}% "
            f"avg_net_pnl_trade="
            f"{item['mean_net_pnl_per_trade_usd']} "
            f"positive_windows="
            f"{item['positive_windows']}/"
            f"{item['windows']}",
            flush=True,
        )

    payload = {
        "lineage": args.lineage,
        "mode": "faithful",
        "cost_model": {
            "fee_bps": str(settings.paper_fee_bps),
            "slippage_bps": str(
                settings.paper_slippage_bps
            ),
            "ai_cost_per_evaluation_usd": "0",
        },
        "base_gate": {
            "lookback_minutes": args.lookback,
            "max_runup_pct": str(args.max_runup),
        },
        "market_structure": {
            "timeframes": list(
                structure_timeframes
            ),
            "minimum_strong_level_score": str(
                args.strong_min
            ),
            "max_support_distance_pct": str(
                args.max_support_distance
            ),
            "max_resistance_distance_pct": str(
                args.max_resistance_distance
            ),
        },
        "symbols": symbols,
        "months": months,
        "variants": selected_variants,
        "windows": rows,
        "summary": summary,
        "skipped": skipped,
        "ai_provider_calls": 0,
        "production_strategy_changed": False,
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
