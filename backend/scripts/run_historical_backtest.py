import argparse
import asyncio
from decimal import Decimal

from app.config import get_settings
from app.domain.models import BacktestMode
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.backtest import (
    prepare_multitimeframe_backtest,
    run_multitimeframe_backtest,
)
from app.services.backtest_repository import SupabaseBacktestRepository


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
        "--ai-cost",
        default="0.008",
        help="Assumed per-agent AI cost per Intelligence evaluation.",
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
        raise SystemExit(f"Unknown lineage: {args.lineage}")

    repository = SupabaseBacktestRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )

    candle_sets = {}
    for interval in settings.quant_timeframe_list:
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
        progress_callback=print_progress,
        progress_every=100,
    )

    print(
        "precompute complete "
        f"evaluations={len(prepared.evaluation_points)} "
        f"quant_computations={prepared.quant_snapshot_computations}",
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
        print("score_diagnostics:")
        for key, value in result["score_diagnostics"].items():
            print(f"  {key}={value}")


if __name__ == "__main__":
    asyncio.run(main())
