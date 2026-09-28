import argparse
import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.config import get_settings
from app.domain.models import BacktestMode
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.backtest_repository import (
    SupabaseBacktestRepository,
)
from app.services.historical_data import (
    SupabaseHistoricalDataRepository,
)
from app.services.historical_structure_cache import (
    DEFAULT_HISTORICAL_STRUCTURE_INTERVALS,
)
from app.services.market_structure import (
    MARKET_STRUCTURE_VERSION,
)
from app.services.strategy_registry import (
    get_research_strategy_genome,
    get_strategy_definition,
    required_timeframes_for_genome,
)
from app.services.walk_forward import (
    build_walk_forward_windows,
    evaluate_walk_forward_window,
    summarize_walk_forward,
)


def _date(value: str) -> datetime:
    parsed = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _resolve_genome(lineage: str) -> dict:
    for candidate in SEED_AGENT_GENOMES:
        if str(candidate["lineage"]) == lineage:
            return candidate
    research = get_research_strategy_genome(lineage)
    if research is not None:
        return research
    raise SystemExit(f"Unknown lineage: {lineage}")


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run chronological provider-free walk-forward evaluation "
            "with buy-and-hold and SMA-trend benchmarks."
        )
    )
    parser.add_argument("--symbol", default="BTC/USD")
    parser.add_argument(
        "--lineage",
        default="trend-pullback-v1",
    )
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--train-days", type=int, default=365)
    parser.add_argument("--test-days", type=int, default=90)
    parser.add_argument(
        "--purge-minutes",
        type=int,
        default=1440,
    )
    parser.add_argument(
        "--embargo-days",
        type=int,
        default=7,
    )
    parser.add_argument(
        "--benchmark-interval",
        type=int,
        default=240,
    )
    parser.add_argument(
        "--benchmark-sma-lookback",
        type=int,
        default=20,
    )
    parser.add_argument(
        "--structure-cache-mode",
        choices=["off", "prefer", "require"],
        default="prefer",
        help=(
            "Use persisted historical market structure when available. "
            "'prefer' falls back to candle-computed structure; "
            "'require' fails on any eligible cache miss."
        ),
    )
    parser.add_argument(
        "--max-windows",
        type=int,
        default=0,
        help=(
            "Optional safety limit. 0 means all complete windows."
        ),
    )
    parser.add_argument(
        "--output",
        default="",
        help="Optional JSON output path.",
    )
    args = parser.parse_args()

    settings = get_settings()
    symbol = args.symbol.strip().upper()
    genome = _resolve_genome(args.lineage)
    definition = get_strategy_definition(genome)
    mode = (
        BacktestMode.RESEARCH
        if definition.research_only
        else BacktestMode.RESEARCH
    )

    evaluation_start = _date(args.start)
    evaluation_end = _date(args.end)
    windows = build_walk_forward_windows(
        evaluation_start=evaluation_start,
        evaluation_end=evaluation_end,
        train_days=args.train_days,
        test_days=args.test_days,
        purge_minutes=args.purge_minutes,
        embargo_minutes=args.embargo_days * 24 * 60,
    )
    if args.max_windows > 0:
        windows = windows[: args.max_windows]
    if not windows:
        raise SystemExit(
            "No complete walk-forward windows fit the requested range"
        )

    repository = SupabaseBacktestRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    structure_repository = SupabaseHistoricalDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )

    strategy_timeframes = set(
        required_timeframes_for_genome(genome)
    )
    fetch_timeframes = sorted(
        strategy_timeframes
        | {args.benchmark_interval}
    )
    evaluation_interval = max(
        1,
        settings.intelligence_poll_seconds // 60,
    )

    print(
        "AI provider calls=0 "
        "(deterministic walk-forward evaluation only)",
        flush=True,
    )
    print(
        f"strategy_type={definition.strategy_type} "
        f"windows={len(windows)} "
        f"train_days={args.train_days} "
        f"test_days={args.test_days} "
        f"purge_minutes={args.purge_minutes} "
        f"embargo_days={args.embargo_days} "
        f"structure_cache_mode={args.structure_cache_mode}",
        flush=True,
    )

    results: list[dict] = []
    for window in windows:
        print(
            f"window={window.index} "
            f"test={window.test_start.isoformat()} -> "
            f"{window.test_end.isoformat()}",
            flush=True,
        )

        candle_sets: dict[int, list[dict]] = {}
        load_starts: dict[int, datetime] = {}
        for interval in fetch_timeframes:
            warmup_bars = max(
                settings.quant_history_candles,
                (
                    args.benchmark_sma_lookback + 5
                    if interval == args.benchmark_interval
                    else 0
                ),
            )
            load_start = (
                window.test_start
                - timedelta(
                    minutes=interval * (warmup_bars + 2)
                )
            )
            load_starts[interval] = load_start
            rows = await repository.get_historical_candles_between(
                exchange=settings.market_data_provider.lower(),
                symbol=symbol,
                interval_minutes=interval,
                start=load_start,
                end=window.test_end,
            )
            if not rows:
                raise SystemExit(
                    f"No {interval}m historical candles for "
                    f"window {window.index}"
                )
            candle_sets[interval] = rows
            print(
                f"  loaded {interval}m={len(rows)}",
                flush=True,
            )

        historical_structure_rows: dict[
            int, list[dict]
        ] = {}
        if args.structure_cache_mode != "off":
            cache_intervals = sorted(
                strategy_timeframes
                & set(
                    DEFAULT_HISTORICAL_STRUCTURE_INTERVALS
                )
            )
            for interval in cache_intervals:
                rows = await structure_repository.get_market_structure_between(
                    exchange=settings.market_data_provider.lower(),
                    symbol=symbol,
                    interval_minutes=interval,
                    start=load_starts[interval],
                    end=window.test_end,
                    market_structure_version=(
                        MARKET_STRUCTURE_VERSION
                    ),
                    history_candles=(
                        settings.quant_history_candles
                    ),
                )
                historical_structure_rows[
                    interval
                ] = rows
                print(
                    f"  structure_cache {interval}m={len(rows)}",
                    flush=True,
                )

        result = evaluate_walk_forward_window(
            window=window,
            candle_sets=candle_sets,
            genome=genome,
            symbol=symbol,
            base_interval_minutes=1,
            initial_capital_usd=Decimal("100"),
            fee_bps=settings.paper_fee_bps,
            slippage_bps=settings.paper_slippage_bps,
            mode=mode,
            evaluation_interval_minutes=evaluation_interval,
            history_candles=settings.quant_history_candles,
            min_candles=settings.quant_min_candles,
            benchmark_interval_minutes=(
                args.benchmark_interval
            ),
            benchmark_sma_lookback=(
                args.benchmark_sma_lookback
            ),
            historical_structure_rows=(
                historical_structure_rows
            ),
            historical_structure_cache_mode=(
                args.structure_cache_mode
            ),
        )
        results.append(result)

        print(
            "  strategy_return="
            f"{result['strategy']['return_pct']}% "
            "buy_hold="
            f"{result['benchmarks']['buy_and_hold']['return_pct']}% "
            "sma="
            f"{result['benchmarks']['sma_trend']['return_pct']}% "
            "regime="
            f"{result['regime']['trend_regime']}",
            flush=True,
        )

    report = {
        "symbol": symbol,
        "lineage": args.lineage,
        "strategy_type": definition.strategy_type,
        "mode": mode.value,
        "evaluation_start": evaluation_start.isoformat(),
        "evaluation_end": evaluation_end.isoformat(),
        "train_days": args.train_days,
        "test_days": args.test_days,
        "purge_minutes": args.purge_minutes,
        "embargo_days": args.embargo_days,
        "benchmark_interval_minutes": (
            args.benchmark_interval
        ),
        "benchmark_sma_lookback": (
            args.benchmark_sma_lookback
        ),
        "structure_cache_mode": (
            args.structure_cache_mode
        ),
        "summary": summarize_walk_forward(results),
    }

    rendered = json.dumps(
        report,
        indent=2,
        sort_keys=True,
    )
    print("\n=== WALK-FORWARD SUMMARY ===")
    summary = report["summary"]
    print(
        f"windows={summary['window_count']} "
        "strategy_compound_return="
        f"{summary['strategy']['compound_return_pct']}% "
        "buy_hold_compound_return="
        f"{summary['buy_and_hold']['compound_return_pct']}% "
        "sma_compound_return="
        f"{summary['sma_trend']['compound_return_pct']}%"
    )
    print(
        "strategy_minus_buy_hold_mean="
        f"{summary['paired_deltas']['strategy_minus_buy_and_hold_mean_pct']}% "
        "strategy_minus_sma_mean="
        f"{summary['paired_deltas']['strategy_minus_sma_trend_mean_pct']}%"
    )

    if args.output:
        with open(
            args.output,
            "w",
            encoding="utf-8",
        ) as handle:
            handle.write(rendered)
            handle.write("\n")
        print(f"output={args.output}", flush=True)
    else:
        print(rendered)


if __name__ == "__main__":
    asyncio.run(main())
