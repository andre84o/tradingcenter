import argparse
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.config import get_settings
from app.domain.models import BacktestMode
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.backtest import (
    prepare_multitimeframe_backtest,
)
from app.services.backtest_analysis import (
    analyze_entry_quality,
    analyze_pre_entry_trajectory,
    analyze_signal_exit_delays,
    run_entry_gate_experiments,
    run_execution_cost_scenarios,
)
from app.services.backtest_repository import (
    SupabaseBacktestRepository,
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
            "Run deterministic historical execution-cost, "
            "signal-exit and entry-quality analysis."
        )
    )
    parser.add_argument("--symbol", default="BTC/USD")
    parser.add_argument("--lineage", default="momentum-day")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument(
        "--mode",
        choices=["faithful", "research"],
        default="faithful",
    )
    parser.add_argument(
        "--stress-fee-bps",
        default="80",
        help="Higher-fee stress scenario in basis points.",
    )
    args = parser.parse_args()

    if args.days < 1 or args.days > 30:
        raise SystemExit("--days must be between 1 and 30")

    settings = get_settings()
    symbol = args.symbol.strip().upper()
    mode = BacktestMode(args.mode)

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
            f"loaded {symbol} {interval}m "
            f"candles={len(candles)}",
            flush=True,
        )

    base_interval = 1
    base_rows = candle_sets[base_interval]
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

    evaluation_end = (
        last_open + timedelta(minutes=base_interval)
    )
    evaluation_start = (
        evaluation_end - timedelta(days=args.days)
    )
    evaluation_interval = max(
        1,
        settings.intelligence_poll_seconds // 60,
    )

    print(
        "AI provider calls=0 "
        "(deterministic historical analysis only)",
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
        base_interval_minutes=base_interval,
        evaluation_interval_minutes=evaluation_interval,
        history_candles=settings.quant_history_candles,
        min_candles=settings.quant_min_candles,
        evaluation_start=evaluation_start,
        evaluation_end=evaluation_end,
        progress_callback=print_progress,
        progress_every=100,
    )

    scenarios = [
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
        (
            "fee_stress",
            Decimal(args.stress_fee_bps),
            settings.paper_slippage_bps,
        ),
    ]

    outputs = run_execution_cost_scenarios(
        candle_sets=candle_sets,
        genome=genome,
        symbol=symbol,
        base_interval_minutes=base_interval,
        initial_capital_usd=Decimal("100"),
        evaluation_interval_minutes=evaluation_interval,
        history_candles=settings.quant_history_candles,
        min_candles=settings.quant_min_candles,
        prepared=prepared,
        mode=mode,
        scenarios=scenarios,
    )

    print("\n=== EXECUTION COST SCENARIOS ===")
    for item in outputs:
        result = item["result"]
        print(
            f"{item['name']}: "
            f"fee={item['fee_bps']}bps "
            f"slippage={item['slippage_bps']}bps "
            f"return={result['return_pct']}% "
            f"trades={result['trade_count']} "
            f"wins={result['wins']} "
            f"losses={result['losses']} "
            f"fees_usd={result['exchange_fee_usd']} "
            f"slippage_usd={result['slippage_cost_usd']}"
        )

    baseline = next(
        item["result"]
        for item in outputs
        if item["name"] == "paper_config"
    )

    signal_analysis = analyze_signal_exit_delays(
        trade_audit=baseline["trade_audit"],
        base_candles=base_rows,
        base_interval_minutes=base_interval,
        evaluation_end=evaluation_end,
    )
    print("\n=== SIGNAL EXIT DELAY COUNTERFACTUAL ===")
    print(
        "signal_exit_count="
        f"{signal_analysis['signal_exit_count']}"
    )
    for horizon, values in (
        signal_analysis["horizons_minutes"].items()
    ):
        print(
            f"+{horizon}m: "
            f"samples={values['samples']} "
            f"improved={values['improved_count']} "
            f"worsened={values['worsened_count']} "
            f"mean_price_delta="
            f"{values['mean_exit_price_improvement_pct']}% "
            f"gross_pnl_delta_usd="
            f"{values['total_gross_pnl_delta_usd']}"
        )

    entry_analysis = analyze_entry_quality(
        trade_audit=baseline["trade_audit"],
        base_candles=base_rows,
        base_interval_minutes=base_interval,
        evaluation_end=evaluation_end,
    )
    print("\n=== ENTRY QUALITY ===")
    for horizon, values in (
        entry_analysis["horizons_minutes"].items()
    ):
        print(
            f"+{horizon}m: "
            f"samples={values['samples']} "
            f"positive={values['positive_count']} "
            f"negative={values['negative_count']} "
            f"positive_rate="
            f"{values['positive_rate_pct']}% "
            f"mean_return="
            f"{values['mean_forward_return_pct']}%"
        )

    print(
        "entry_strategy_score "
        f"winner_mean="
        f"{entry_analysis['entry_score_comparison']['winner_mean']} "
        f"loser_mean="
        f"{entry_analysis['entry_score_comparison']['loser_mean']}"
    )
    print(
        "entry_quant_score "
        f"winner_mean="
        f"{entry_analysis['entry_quant_score_comparison']['winner_mean']} "
        f"loser_mean="
        f"{entry_analysis['entry_quant_score_comparison']['loser_mean']}"
    )
    print("entry_timeframe_scores:")
    for timeframe, values in (
        entry_analysis[
            "entry_timeframe_score_comparison"
        ].items()
    ):
        print(
            f"  {timeframe}m "
            f"winner_mean={values['winner_mean']} "
            f"loser_mean={values['loser_mean']} "
            f"winner_samples={values['winner_samples']} "
            f"loser_samples={values['loser_samples']}"
        )

    trajectory = analyze_pre_entry_trajectory(
        prepared=prepared,
        genome=genome,
        mode=mode,
        trade_audit=baseline["trade_audit"],
    )
    print("\n=== PRE-ENTRY TRAJECTORY ===")
    for cohort in ("winner", "loser"):
        values = trajectory[cohort]
        print(
            f"{cohort}: trades={values['trades']} "
            "mean_60m_runup="
            f"{values['mean_pre_entry_runup_60m_pct']}%"
        )
        for offset, point in values["offsets"].items():
            timeframe_text = " ".join(
                f"{key}m={value}"
                for key, value in (
                    point[
                        "timeframe_score_means"
                    ].items()
                )
            )
            print(
                f"  -{offset}m "
                f"strategy={point['strategy_score_mean']} "
                f"quant={point['quant_score_mean']} "
                f"{timeframe_text}"
            )

    experiments = run_entry_gate_experiments(
        candle_sets=candle_sets,
        genome=genome,
        symbol=symbol,
        base_interval_minutes=base_interval,
        initial_capital_usd=Decimal("100"),
        fee_bps=settings.paper_fee_bps,
        slippage_bps=settings.paper_slippage_bps,
        evaluation_interval_minutes=evaluation_interval,
        history_candles=settings.quant_history_candles,
        min_candles=settings.quant_min_candles,
        prepared=prepared,
        mode=mode,
    )
    print("\n=== ENTRY GATE EXPERIMENTS ===")
    for item in experiments:
        result = item["result"]
        print(
            f"{item['name']}: "
            f"return={result['return_pct']}% "
            f"trades={result['trade_count']} "
            f"wins={result['wins']} "
            f"losses={result['losses']} "
            f"rejected_entries="
            f"{result['entry_gate_rejections']} "
            f"drawdown={result['max_drawdown_pct']}%"
        )


if __name__ == "__main__":
    asyncio.run(main())
