import argparse
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.config import get_settings
from app.domain.models import BacktestMode
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.backtest import (
    prepare_multitimeframe_backtest,
    run_multitimeframe_backtest,
)
from app.services.backtest_repository import SupabaseBacktestRepository
from app.services.historical_data import (
    SupabaseHistoricalDataRepository,
)
from app.services.historical_structure_cache import (
    DEFAULT_HISTORICAL_STRUCTURE_INTERVALS,
    apply_historical_structure_cache,
)
from app.services.market_structure import (
    MARKET_STRUCTURE_VERSION,
)
from app.services.strategy_registry import (
    get_research_strategy_genome,
    get_strategy_definition,
    required_timeframes_for_genome,
)


def print_progress(event: dict) -> None:
    print(
        f"{event['phase']} "
        f"{event['completed']}/{event['total']} "
        f"({event['percent']:.1f}%)",
        flush=True,
    )


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run an optimized historical TradingCenter backtest "
            "with reusable Quant precomputation."
        )
    )
    parser.add_argument("--symbol", default="BTC/USD")
    parser.add_argument("--lineage", default="momentum-day")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=["faithful", "research"],
        default=["faithful", "research"],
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
        "--ai-cost",
        default="0",
        help=(
            "Simulated per-agent AI cost per Intelligence evaluation. "
            "This script never calls an AI provider."
        ),
    )
    args = parser.parse_args()

    if args.days < 1 or args.days > 30:
        raise SystemExit("--days must be between 1 and 30")

    settings = get_settings()
    symbol = args.symbol.strip().upper()

    genome = next(
        (
            item
            for item in SEED_AGENT_GENOMES
            if item["lineage"] == args.lineage
        ),
        None,
    )
    if genome is None:
        genome = get_research_strategy_genome(
            args.lineage
        )
    if genome is None:
        raise SystemExit(f"Unknown lineage: {args.lineage}")

    definition = get_strategy_definition(genome)
    if definition.research_only and any(
        mode != "research"
        for mode in args.modes
    ):
        raise SystemExit(
            f"{args.lineage} is research-only; use --modes research"
        )

    repository = SupabaseBacktestRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    structure_repository = SupabaseHistoricalDataRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )

    candle_sets = {}
    required_timeframes = required_timeframes_for_genome(
        genome
    )
    for interval in required_timeframes:
        limit = (
            (args.days * 24 * 60 // interval)
            + settings.quant_history_candles
            + 2
        )
        candles = await repository.get_historical_candles(
            exchange=settings.market_data_provider.lower(),
            symbol=symbol,
            interval_minutes=interval,
            limit=limit,
        )
        candle_sets[interval] = candles
        print(
            f"loaded {symbol} {interval}m candles={len(candles)}",
            flush=True,
        )

    if 1 not in candle_sets:
        raise SystemExit(
            f"{args.lineage} requires a 1m base timeframe"
        )

    base_rows = candle_sets[1]
    last_open = datetime.fromisoformat(
        str(base_rows[-1]["open_time"]).replace(
            "Z",
            "+00:00",
        )
    )
    if last_open.tzinfo is None:
        last_open = last_open.replace(
            tzinfo=timezone.utc
        )
    evaluation_end = last_open + timedelta(minutes=1)
    evaluation_start = (
        evaluation_end - timedelta(days=args.days)
    )

    print(
        "AI provider calls=0 "
        "(deterministic historical replay only) "
        f"strategy_type={definition.strategy_type}",
        flush=True,
    )
    print(
        "evaluation_window="
        f"{evaluation_start.isoformat()} -> "
        f"{evaluation_end.isoformat()}",
        flush=True,
    )
    print("precomputing Quant snapshots...", flush=True)
    prepared = prepare_multitimeframe_backtest(
        candle_sets=candle_sets,
        symbol=symbol,
        base_interval_minutes=1,
        evaluation_interval_minutes=max(
            1,
            settings.intelligence_poll_seconds // 60,
        ),
        history_candles=settings.quant_history_candles,
        min_candles=settings.quant_min_candles,
        evaluation_start=evaluation_start,
        evaluation_end=evaluation_end,
        progress_callback=print_progress,
        progress_every=100,
    )

    print(
        "precompute complete "
        f"evaluations={len(prepared.evaluation_points)} "
        f"quant_computations={prepared.quant_snapshot_computations}",
        flush=True,
    )

    structure_cache_stats = None
    if args.structure_cache_mode != "off":
        historical_structure_rows: dict[
            int, list[dict]
        ] = {}
        cache_intervals = sorted(
            set(required_timeframes)
            & set(DEFAULT_HISTORICAL_STRUCTURE_INTERVALS)
        )
        for interval in cache_intervals:
            first_open = datetime.fromisoformat(
                str(
                    candle_sets[interval][0]["open_time"]
                ).replace("Z", "+00:00")
            )
            if first_open.tzinfo is None:
                first_open = first_open.replace(
                    tzinfo=timezone.utc
                )
            rows = await structure_repository.get_market_structure_between(
                exchange=settings.market_data_provider.lower(),
                symbol=symbol,
                interval_minutes=interval,
                start=first_open,
                end=evaluation_end,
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
                f"structure_cache {interval}m={len(rows)}",
                flush=True,
            )

        prepared, structure_cache_stats = (
            apply_historical_structure_cache(
                prepared=prepared,
                rows_by_interval=(
                    historical_structure_rows
                ),
                mode=args.structure_cache_mode,
                expected_history_candles=(
                    settings.quant_history_candles
                ),
            )
        )
        print(
            "structure_cache_overlay="
            f"{structure_cache_stats.as_dict()}",
            flush=True,
        )

    for mode_name in args.modes:
        mode = BacktestMode(mode_name)
        print(
            f"\n=== {args.lineage} {symbol} {mode.value.upper()} ===",
            flush=True,
        )
        result = run_multitimeframe_backtest(
            candle_sets=candle_sets,
            genome=genome,
            symbol=symbol,
            base_interval_minutes=1,
            initial_capital_usd=Decimal("100"),
            fee_bps=settings.paper_fee_bps,
            slippage_bps=settings.paper_slippage_bps,
            assumed_ai_cost_per_15m_usd=Decimal(args.ai_cost),
            evaluation_interval_minutes=max(
                1,
                settings.intelligence_poll_seconds // 60,
            ),
            mode=mode,
            history_candles=settings.quant_history_candles,
            min_candles=settings.quant_min_candles,
            prepared=prepared,
            progress_callback=print_progress,
            progress_every=250,
        )

        if structure_cache_stats is not None:
            result["historical_structure_cache"] = (
                structure_cache_stats.as_dict()
            )

        backtest_id = await repository.save_run(
            agent_id=None,
            lineage=args.lineage,
            result=result,
        )

        print(f"backtest_id={backtest_id}")
        print(f"return_pct={result['return_pct']}")
        print(f"max_drawdown_pct={result['max_drawdown_pct']}")
        print(f"trades={result['trade_count']}")
        print(f"wins={result['wins']}")
        print(f"losses={result['losses']}")
        print(f"evaluated_steps={result['evaluated_steps']}")
        print(f"ai_cost_usd={result['ai_cost_usd']}")
        print(
            "quant_snapshot_computations="
            f"{result['quant_snapshot_computations']}"
        )
        print(
            "evaluation_window="
            f"{result['evaluation_window_started_at']} -> "
            f"{result['evaluation_window_ended_at']}"
        )
        print(
            f"exit_reason_counts={result['exit_reason_counts']}"
        )
        print(
            "average_holding_minutes="
            f"{result['average_holding_minutes']}"
        )
        print(
            "gross_trade_pnl_usd="
            f"{result['gross_trade_pnl_usd']}"
        )
        print(
            "net_trade_pnl_usd="
            f"{result['net_trade_pnl_usd']}"
        )
        print("score_diagnostics:")
        for key, value in result["score_diagnostics"].items():
            print(f"  {key}={value}")

        print("trade_audit:")
        for index, trade in enumerate(
            result["trade_audit"],
            start=1,
        ):
            print(
                f"  #{index} "
                f"{trade['entry_time']} -> "
                f"{trade['exit_time']} "
                f"reason={trade['exit_reason']} "
                f"hold={trade['holding_minutes']}m "
                f"net={trade['net_pnl_usd']} "
                f"gross={trade['gross_pnl_usd']}"
            )


if __name__ == "__main__":
    asyncio.run(main())
