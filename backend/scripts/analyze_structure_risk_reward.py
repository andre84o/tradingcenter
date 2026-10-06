import argparse
import asyncio
import json
import os
from calendar import monthrange
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.services.repository_factory import create_backtest_repository
from app.domain.models import BacktestMode
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.agent_strategy_research import (
    get_agent_strategy_research_profile,
)
from app.services.agent_strategy_research_gates import (
    build_agent_strategy_research_entry_gate,
)
from app.services.backtest import (
    prepare_multitimeframe_backtest,
    run_multitimeframe_backtest,
    slice_prepared_multitimeframe_backtest,
)
from app.services.backtest_cache import (
    load_prepared_backtest_cache,
    prepared_backtest_fingerprint,
    prepared_cache_path,
    save_prepared_backtest_cache,
)
from app.services.backtest_analysis import (
    build_atr_entry_risk_plan,
    build_breakout_retest_risk_plan,
    build_liquidity_sweep_risk_plan,
    build_market_structure_entry_gate,
    build_market_structure_shift_risk_plan,
    build_price_runup_gate,
    build_structure_risk_plan,
    build_support_entry_confirmation_gate,
    build_support_invalidation_risk_plan,
    collect_entry_reward_risk_candidates,
    summarize_entry_reward_risk_candidates,
    summarize_market_structure_experiments,
)
from app.services.backtest_repository import SupabaseBacktestRepository

DEFAULT_MONTHS = ("2026-04", "2026-05", "2026-06")
DEFAULT_SYMBOLS = ("BTC/USD", "ETH/USD")


def _parse_csv(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def _month_window(value: str) -> tuple[datetime, datetime]:
    try:
        year_text, month_text = value.split("-", 1)
        year, month = int(year_text), int(month_text)
        monthrange(year, month)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Invalid month {value!r}; expected YYYY-MM") from exc
    start = datetime(year, month, 1, tzinfo=timezone.utc)
    end = (
        datetime(year + 1, 1, 1, tzinfo=timezone.utc)
        if month == 12
        else datetime(year, month + 1, 1, tzinfo=timezone.utc)
    )
    return start, end


def _open_time(row: dict[str, Any]) -> datetime:
    parsed = datetime.fromisoformat(str(row["open_time"]).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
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
        warmup_start = evaluation_start - timedelta(
            minutes=interval * history_candles * 2
        )
        rows = await repository.get_historical_candles_between(
            exchange=exchange,
            symbol=symbol,
            interval_minutes=interval,
            start=warmup_start,
            end=evaluation_end,
        )
        return interval, rows

    return dict(await asyncio.gather(*[load(interval) for interval in timeframes]))


def _warmup_complete(
    *,
    candle_sets: dict[int, list[dict[str, Any]]],
    evaluation_start: datetime,
    required: int,
) -> tuple[bool, dict[int, int]]:
    counts = {
        interval: sum(1 for row in rows if _open_time(row) < evaluation_start)
        for interval, rows in candle_sets.items()
    }
    return all(count >= required for count in counts.values()), counts


def _agent_dynamic_stop_variants(
    *,
    lineage: str,
    genome: dict[str, Any],
    support_min: Decimal,
) -> list[tuple[str, Any, dict[str, Any]]]:
    profile = get_agent_strategy_research_profile(lineage)
    stop = profile.get("stop_loss_research") or {}
    status = str(stop.get("runtime_status") or "")
    if status != "research_testable":
        required = ", ".join(
            str(value)
            for value in profile.get("required_new_features") or []
        )
        raise SystemExit(
            "Dynamic stop research is fail-closed for "
            f"{lineage}: status={status or 'unknown'}"
            + (f" required_features={required}" if required else "")
        )

    take_profit_rr = Decimal(
        str(genome.get("take_profit_rr", "2"))
    )
    primary = str(stop.get("primary_model") or "")
    variants: list[tuple[str, Any, dict[str, Any]]] = []

    if primary in {
        "atr_or_breakout_structure",
        "atr_event_structure",
    }:
        interval = int(stop["atr_timeframe_minutes"])
        for raw_multiple in stop.get("atr_multiples") or []:
            multiple = Decimal(str(raw_multiple))
            label = str(multiple).replace(".", "_")
            variants.append(
                (
                    f"DYNAMIC_ATR_{label}x",
                    build_atr_entry_risk_plan(
                        timeframe_minutes=interval,
                        atr_multiple=multiple,
                        take_profit_rr=take_profit_rr,
                    ),
                    genome,
                )
            )

        if primary == "atr_or_breakout_structure":
            for structure_tf in (
                stop.get("structure_timeframes") or []
            ):
                for raw_buffer in (
                    stop.get("structure_buffer_atr_multiples") or []
                ):
                    buffer = Decimal(str(raw_buffer))
                    label = str(buffer).replace(".", "_")
                    variants.append(
                        (
                            (
                                f"DYNAMIC_BREAKOUT_{int(structure_tf)}m_"
                                f"ATR_{label}x"
                            ),
                            build_breakout_retest_risk_plan(
                                timeframe_minutes=int(structure_tf),
                                buffer_atr_multiple=buffer,
                                take_profit_rr=take_profit_rr,
                            ),
                            genome,
                        )
                    )
        return variants

    if primary == "support_invalidation":
        timeframes = tuple(
            int(value)
            for value in stop.get("structure_timeframes") or []
        )
        for raw_multiple in (
            stop.get("buffer_atr_multiples") or []
        ):
            multiple = Decimal(str(raw_multiple))
            label = str(multiple).replace(".", "_")
            variants.append(
                (
                    f"DYNAMIC_SUPPORT_ATR_{label}x",
                    build_support_invalidation_risk_plan(
                        timeframes=timeframes,
                        min_support_strength=support_min,
                        buffer_atr_multiple=multiple,
                        take_profit_rr=take_profit_rr,
                    ),
                    genome,
                )
            )
        return variants

    if primary == "below_liquidity_sweep_low":
        for structure_tf in (
            stop.get("structure_timeframes") or []
        ):
            for raw_multiple in (
                stop.get("buffer_atr_multiples") or []
            ):
                multiple = Decimal(str(raw_multiple))
                label = str(multiple).replace(".", "_")
                variants.append(
                    (
                        (
                            f"DYNAMIC_SWEEP_{int(structure_tf)}m_"
                            f"ATR_{label}x"
                        ),
                        build_liquidity_sweep_risk_plan(
                            timeframe_minutes=int(structure_tf),
                            buffer_atr_multiple=multiple,
                            take_profit_rr=take_profit_rr,
                        ),
                        genome,
                    )
                )
        return variants

    if primary == "market_structure_shift_higher_low":
        for structure_tf in (
            stop.get("structure_timeframes") or []
        ):
            for raw_multiple in (
                stop.get("buffer_atr_multiples") or []
            ):
                multiple = Decimal(str(raw_multiple))
                label = str(multiple).replace(".", "_")
                variants.append(
                    (
                        (
                            f"DYNAMIC_MSS_{int(structure_tf)}m_"
                            f"ATR_{label}x"
                        ),
                        build_market_structure_shift_risk_plan(
                            timeframe_minutes=int(structure_tf),
                            buffer_atr_multiple=multiple,
                            take_profit_rr=take_profit_rr,
                        ),
                        genome,
                    )
                )
        return variants

    raise SystemExit(
        f"Unsupported dynamic stop research model for {lineage}: {primary}"
    )


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="Research structure-based stop/target placement and frozen 2:1 R/R."
    )
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--months", default=",".join(DEFAULT_MONTHS))
    parser.add_argument("--lineage", default="momentum-day")
    parser.add_argument(
        "--agent-dynamic-stops",
        action="store_true",
        help=(
            "Test the frozen research-only dynamic stop profile for the "
            "selected seed lineage using baseline strategy entries."
        ),
    )
    parser.add_argument(
        "--agent-strategy-profile",
        action="store_true",
        help=(
            "Run the differentiated research entry gate together with the "
            "lineage dynamic stop variants. Uses research-only EMA200 warm-up."
        ),
    )
    parser.add_argument("--lookback", type=int, default=120)
    parser.add_argument("--max-runup", type=Decimal, default=Decimal("0.25"))
    parser.add_argument("--entry-structure-timeframes", default="15,60")
    parser.add_argument("--risk-structure-timeframes", default="15,60,240,1440")
    parser.add_argument("--support-min", type=Decimal, default=Decimal("70"))
    parser.add_argument("--resistance-min", type=Decimal, default=Decimal("45"))
    parser.add_argument("--support-max-distance", type=Decimal, default=Decimal("1"))
    parser.add_argument("--stop-buffer", type=Decimal, default=Decimal("0.25"))
    parser.add_argument(
        "--atr-multiples",
        default="0.5,0.75,1.0,1.25",
    )
    parser.add_argument(
        "--fixed-target-rrs",
        default="0.5,0.75,1.0,1.5",
    )
    parser.add_argument("--target-buffer", type=Decimal, default=Decimal("0.10"))
    parser.add_argument("--min-rr", type=Decimal, default=Decimal("2"))
    parser.add_argument(
        "--output",
        default="/tmp/tradingcenter-structure-risk-reward.json",
    )
    parser.add_argument(
        "--cache-dir",
        default=(
            f"/tmp/tradingcenter-quant-cache-"
            f"{os.getuid()}"
        ),
    )
    parser.add_argument(
        "--rebuild-cache",
        action="store_true",
        help=(
            "Ignore an existing prepared Quant cache "
            "and rebuild it."
        ),
    )
    args = parser.parse_args()
    atr_multiples = tuple(
        Decimal(value)
        for value in _parse_csv(args.atr_multiples)
    )

    fixed_target_rrs = tuple(
        Decimal(value)
        for value in _parse_csv(
            args.fixed_target_rrs
        )
    )

    if args.lookback <= 0 or args.max_runup < 0 or args.min_rr < 0:
        raise SystemExit("lookback must be positive; max-runup/min-rr cannot be negative")
    if not Decimal("0") <= args.support_min <= Decimal("100"):
        raise SystemExit("--support-min must be between 0 and 100")
    if not Decimal("0") <= args.resistance_min <= Decimal("100"):
        raise SystemExit("--resistance-min must be between 0 and 100")
    if args.support_max_distance < 0 or args.stop_buffer < 0 or args.target_buffer < 0:
        raise SystemExit("distance/buffer values cannot be negative")
    if not atr_multiples or any(
        value < 0 for value in atr_multiples
    ):
        raise SystemExit(
            "--atr-multiples must contain non-negative values"
        )

    if not fixed_target_rrs or any(
        value <= 0 for value in fixed_target_rrs
    ):
        raise SystemExit(
            "--fixed-target-rrs must contain positive values"
        )

    settings = get_settings()
    symbols = [value.upper() for value in _parse_csv(args.symbols)]
    months = _parse_csv(args.months)
    entry_tfs = tuple(int(v) for v in _parse_csv(args.entry_structure_timeframes))
    risk_tfs = tuple(int(v) for v in _parse_csv(args.risk_structure_timeframes))
    if not entry_tfs or not risk_tfs:
        raise SystemExit("structure timeframes cannot be empty")
    missing = sorted((set(entry_tfs) | set(risk_tfs)) - set(settings.analysis_timeframe_list))
    if missing:
        raise SystemExit("Structure timeframes are not configured: " + ",".join(map(str, missing)))

    genome = next((item for item in SEED_AGENT_GENOMES if item["lineage"] == args.lineage), None)
    if genome is None:
        raise SystemExit(f"Unknown lineage: {args.lineage}")

    research_profile = get_agent_strategy_research_profile(
        args.lineage
    )
    if args.agent_strategy_profile:
        entry_status = str(
            research_profile.get("entry_runtime_status") or ""
        )
        if entry_status != "research_testable":
            raise SystemExit(
                "Full agent strategy research is fail-closed for "
                f"{args.lineage}: entry_status="
                f"{entry_status or 'unknown'}"
            )

    research_history_candles = (
        max(settings.quant_history_candles, 240)
        if args.agent_strategy_profile
        else settings.quant_history_candles
    )

    repository = create_backtest_repository(settings)
    exchange = settings.market_data_provider.lower()
    timeframes = settings.analysis_timeframe_list
    base_interval = min(settings.quant_timeframe_list)
    evaluation_interval = max(1, settings.intelligence_poll_seconds // 60)

    print("AI provider calls=0 (structure risk/reward research only)", flush=True)
    print(
        "PAPER strategy changed=false "
        "entry=120m/0.25%+strong_support_15m_60m+positive_15m_macd "
        f"risk_tfs={','.join(map(str, risk_tfs))} "
        f"support_min={args.support_min} resistance_min={args.resistance_min} "
        f"stop_buffer={args.stop_buffer}% "
        f"atr_multiples={','.join(map(str, atr_multiples))} "
        f"fixed_target_rrs={','.join(map(str, fixed_target_rrs))} "
        f"target_buffer={args.target_buffer}% "
        f"min_rr={args.min_rr}",
        flush=True,
    )

    rows: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    trade_diagnostics: list[dict[str, Any]] = []
    reward_risk_candidates: list[dict[str, Any]] = []
    cache_report: list[dict[str, Any]] = []

    month_windows = {
        month: _month_window(month)
        for month in months
    }
    period_start = min(
        start for start, _ in month_windows.values()
    )
    period_end = max(
        end for _, end in month_windows.values()
    )
    cache_dir = Path(args.cache_dir)

    for symbol in symbols:
        print(
            f"\n=== {symbol} PREPARE "
            f"{period_start.date()} -> "
            f"{period_end.date()} ===",
            flush=True,
        )
        candle_sets = await _load_window(
            repository=repository,
            exchange=exchange,
            symbol=symbol,
            timeframes=timeframes,
            history_candles=(
                research_history_candles
            ),
            evaluation_start=period_start,
            evaluation_end=period_end,
        )
        required_warmup_candles = (
            max(settings.quant_min_candles, 200)
            if args.agent_strategy_profile
            else settings.quant_min_candles
        )
        ready, warmup_counts = _warmup_complete(
            candle_sets=candle_sets,
            evaluation_start=period_start,
            required=required_warmup_candles,
        )
        if not ready:
            for month in months:
                skipped.append(
                    {
                        "symbol": symbol,
                        "month": month,
                        "warmup_counts": (
                            warmup_counts
                        ),
                    }
                )
            print(
                "SKIP symbol insufficient warm-up "
                f"counts={warmup_counts}",
                flush=True,
            )
            continue

        fingerprint = prepared_backtest_fingerprint(
            symbol=symbol,
            candle_sets=candle_sets,
            base_interval_minutes=base_interval,
            evaluation_interval_minutes=(
                evaluation_interval
            ),
            history_candles=(
                research_history_candles
            ),
            min_candles=settings.quant_min_candles,
            evaluation_start=period_start,
            evaluation_end=period_end,
        )
        cache_path = prepared_cache_path(
            cache_dir=cache_dir,
            symbol=symbol,
            fingerprint=fingerprint,
        )

        prepared_full = None
        cache_status = "miss"
        if not args.rebuild_cache:
            prepared_full = (
                load_prepared_backtest_cache(
                    path=cache_path,
                    fingerprint=fingerprint,
                    ordered_sets=candle_sets,
                )
            )
            if prepared_full is not None:
                cache_status = "hit"
                print(
                    "quant_cache=hit "
                    f"path={cache_path} "
                    f"points="
                    f"{len(prepared_full.evaluation_points)}",
                    flush=True,
                )

        if prepared_full is None:
            if args.rebuild_cache:
                cache_status = "rebuilt"
            print(
                "quant_cache="
                f"{'rebuild' if args.rebuild_cache else 'miss'} "
                "precomputing full requested period once",
                flush=True,
            )

            def progress(
                update: dict[str, Any],
            ) -> None:
                print(
                    f"{update['phase']} "
                    f"{update['completed']}/"
                    f"{update['total']} "
                    f"({update['percent']}%)",
                    flush=True,
                )

            prepared_full = (
                prepare_multitimeframe_backtest(
                    candle_sets=candle_sets,
                    symbol=symbol,
                    base_interval_minutes=(
                        base_interval
                    ),
                    evaluation_interval_minutes=(
                        evaluation_interval
                    ),
                    history_candles=(
                        research_history_candles
                    ),
                    min_candles=(
                        settings.quant_min_candles
                    ),
                    evaluation_start=period_start,
                    evaluation_end=period_end,
                    progress_callback=progress,
                    progress_every=500,
                )
            )
            save_prepared_backtest_cache(
                path=cache_path,
                fingerprint=fingerprint,
                prepared=prepared_full,
            )
            print(
                "quant_cache=saved "
                f"path={cache_path} "
                f"points="
                f"{len(prepared_full.evaluation_points)}",
                flush=True,
            )

        cache_report.append(
            {
                "symbol": symbol,
                "status": cache_status,
                "path": str(cache_path),
                "fingerprint": fingerprint,
                "evaluation_points": len(
                    prepared_full.evaluation_points
                ),
                "quant_snapshot_computations": (
                    prepared_full.quant_snapshot_computations
                ),
            }
        )

        if args.agent_strategy_profile:
            entry_gate = build_agent_strategy_research_entry_gate(
                args.lineage
            )
            dynamic_variants = _agent_dynamic_stop_variants(
                lineage=args.lineage,
                genome=genome,
                support_min=args.support_min,
            )
            variants = (
                (
                    "A_PROFILE_ENTRY_FIXED_GENOME_RISK",
                    None,
                    genome,
                ),
                *dynamic_variants,
            )
            structure_plan = dynamic_variants[0][1]
        elif args.agent_dynamic_stops:
            entry_gate = lambda context: True
            dynamic_variants = _agent_dynamic_stop_variants(
                lineage=args.lineage,
                genome=genome,
                support_min=args.support_min,
            )
            variants = (
                (
                    "A_fixed_genome_risk",
                    None,
                    genome,
                ),
                *dynamic_variants,
            )
            structure_plan = dynamic_variants[0][1]
        else:
            runup_gate = build_price_runup_gate(
                base_candles=candle_sets[
                    base_interval
                ],
                base_interval_minutes=base_interval,
                lookback_minutes=args.lookback,
                max_runup_pct=args.max_runup,
            )
            support_gate = build_market_structure_entry_gate(
                mode="strong_support_near",
                base_gate=runup_gate,
                timeframes=entry_tfs,
                min_strength=args.support_min,
                max_support_distance_pct=(
                    args.support_max_distance
                ),
            )
            entry_gate = build_support_entry_confirmation_gate(
                mode="15m_macd_hist_positive",
                base_gate=support_gate,
            )
            structure_plan = build_structure_risk_plan(
                timeframes=risk_tfs,
                min_support_strength=args.support_min,
                min_resistance_strength=(
                    args.resistance_min
                ),
                stop_buffer_pct=args.stop_buffer,
                target_buffer_pct=args.target_buffer,
                min_reward_risk=Decimal("0"),
            )
            rr_plan = build_structure_risk_plan(
                timeframes=risk_tfs,
                min_support_strength=args.support_min,
                min_resistance_strength=(
                    args.resistance_min
                ),
                stop_buffer_pct=args.stop_buffer,
                target_buffer_pct=args.target_buffer,
                min_reward_risk=args.min_rr,
            )
            fixed_target_variants = []
            for fixed_rr in fixed_target_rrs:
                label = str(fixed_rr).replace(
                    ".",
                    "_",
                )
                fixed_target_variants.append(
                    (
                        f"FIXED_{label}R_genome_stop",
                        None,
                        {
                            **genome,
                            "take_profit_rr": str(
                                fixed_rr
                            ),
                        },
                    )
                )

            atr_no_rr_variants = []
            atr_rr2_variants = []
            for multiple in atr_multiples:
                label = str(multiple).replace(
                    ".",
                    "_",
                )
                atr_no_rr_plan = (
                    build_structure_risk_plan(
                        timeframes=risk_tfs,
                        min_support_strength=(
                            args.support_min
                        ),
                        min_resistance_strength=(
                            args.resistance_min
                        ),
                        stop_buffer_atr_multiple=(
                            multiple
                        ),
                        target_buffer_pct=(
                            args.target_buffer
                        ),
                        min_reward_risk=Decimal(
                            "0"
                        ),
                    )
                )
                atr_rr2_plan = (
                    build_structure_risk_plan(
                        timeframes=risk_tfs,
                        min_support_strength=(
                            args.support_min
                        ),
                        min_resistance_strength=(
                            args.resistance_min
                        ),
                        stop_buffer_atr_multiple=(
                            multiple
                        ),
                        target_buffer_pct=(
                            args.target_buffer
                        ),
                        min_reward_risk=args.min_rr,
                    )
                )
                atr_no_rr_variants.append(
                    (
                        f"ATR_{label}x_no_rr",
                        atr_no_rr_plan,
                        genome,
                    )
                )
                atr_rr2_variants.append(
                    (
                        f"ATR_{label}x_rr"
                        f"{args.min_rr}",
                        atr_rr2_plan,
                        genome,
                    )
                )

            variants = (
                (
                    "A_fixed_genome_risk",
                    None,
                    genome,
                ),
                *fixed_target_variants,
                (
                    "B_structure_stop_target",
                    structure_plan,
                    genome,
                ),
                (
                    "C_structure_stop_target_rr2",
                    rr_plan,
                    genome,
                ),
                *atr_no_rr_variants,
                *atr_rr2_variants,
            )

        for month in months:
            start, end = month_windows[month]
            print(
                f"\n=== {symbol} {month} ===",
                flush=True,
            )
            try:
                prepared = (
                    slice_prepared_multitimeframe_backtest(
                        prepared=prepared_full,
                        evaluation_start=start,
                        evaluation_end=end,
                    )
                )
            except ValueError:
                skipped.append(
                    {
                        "symbol": symbol,
                        "month": month,
                        "reason": (
                            "no_cached_evaluation_points"
                        ),
                    }
                )
                print(
                    "SKIP no prepared evaluation points",
                    flush=True,
                )
                continue

            print(
                "quant_precompute=reused "
                f"points={len(prepared.evaluation_points)}",
                flush=True,
            )

            candidate_rows = (
                collect_entry_reward_risk_candidates(
                    prepared=prepared,
                    genome=genome,
                    entry_gate=entry_gate,
                    risk_plan=structure_plan,
                    mode=BacktestMode.FAITHFUL,
                )
            )
            for candidate in candidate_rows:
                candidate["symbol"] = symbol
                candidate["month"] = month
                reward_risk_candidates.append(
                    candidate
                )

            for (
                variant,
                risk_plan,
                variant_genome,
            ) in variants:
                result = run_multitimeframe_backtest(
                    candle_sets=candle_sets,
                    genome=variant_genome,
                    symbol=symbol,
                    base_interval_minutes=(
                        base_interval
                    ),
                    initial_capital_usd=Decimal(
                        "100"
                    ),
                    fee_bps=settings.paper_fee_bps,
                    slippage_bps=(
                        settings.paper_slippage_bps
                    ),
                    assumed_ai_cost_per_15m_usd=(
                        Decimal("0")
                    ),
                    evaluation_interval_minutes=(
                        evaluation_interval
                    ),
                    mode=BacktestMode.FAITHFUL,
                    history_candles=(
                        research_history_candles
                    ),
                    min_candles=(
                        settings.quant_min_candles
                    ),
                    prepared=prepared,
                    entry_gate=entry_gate,
                    entry_risk_plan=risk_plan,
                )
                rr_values = [
                    Decimal(
                        str(
                            trade[
                                "entry_risk_plan"
                            ]["reward_risk"]
                        )
                    )
                    for trade
                    in result["trade_audit"]
                    if trade.get("entry_risk_plan")
                    and trade[
                        "entry_risk_plan"
                    ].get("reward_risk")
                    is not None
                ]
                mean_rr = (
                    sum(
                        rr_values,
                        Decimal("0"),
                    )
                    / Decimal(len(rr_values))
                    if rr_values
                    else None
                )
                row = {
                    "symbol": symbol,
                    "month": month,
                    "variant": variant,
                    "return_pct": result[
                        "return_pct"
                    ],
                    "max_drawdown_pct": result[
                        "max_drawdown_pct"
                    ],
                    "trade_count": result[
                        "trade_count"
                    ],
                    "wins": result["wins"],
                    "losses": result["losses"],
                    "entry_gate_rejections": (
                        result[
                            "entry_gate_rejections"
                        ]
                    ),
                    "entry_risk_plan_rejections": (
                        result[
                            "entry_risk_plan_rejections"
                        ]
                    ),
                    "net_trade_pnl_usd": result[
                        "net_trade_pnl_usd"
                    ],
                    "mean_entry_reward_risk": (
                        str(mean_rr)
                        if mean_rr is not None
                        else None
                    ),
                    "exit_reason_counts": result[
                        "exit_reason_counts"
                    ],
                }
                rows.append(row)

                for trade in result["trade_audit"]:
                    path = (
                        trade.get("path_metrics")
                        or {}
                    )
                    regime = (
                        trade.get(
                            "entry_market_regime"
                        )
                        or {}
                    )
                    post_60 = (
                        trade.get("post_exit")
                        or {}
                    ).get("60") or {}
                    trade_diagnostics.append(
                        {
                            "variant": variant,
                            "symbol": symbol,
                            "month": month,
                            "net_pnl_usd": (
                                trade.get(
                                    "net_pnl_usd"
                                )
                            ),
                            "exit_reason": (
                                trade.get(
                                    "exit_reason"
                                )
                            ),
                            "regime": regime.get(
                                "regime",
                                "unknown",
                            ),
                            "mfe_r": path.get(
                                "mfe_r"
                            ),
                            "mae_r": path.get(
                                "mae_r"
                            ),
                            "mfe_pct": path.get(
                                "mfe_pct"
                            ),
                            "mae_pct": path.get(
                                "mae_pct"
                            ),
                            "post_exit_60m_close_return_pct": (
                                post_60.get(
                                    "close_return_pct"
                                )
                                if post_60.get(
                                    "available"
                                )
                                else None
                            ),
                        }
                    )

                print(
                    f"{variant}: "
                    f"return="
                    f"{row['return_pct']}% "
                    f"dd="
                    f"{row['max_drawdown_pct']}% "
                    f"trades="
                    f"{row['trade_count']} "
                    f"W/L="
                    f"{row['wins']}/"
                    f"{row['losses']} "
                    f"risk_rejections="
                    f"{row['entry_risk_plan_rejections']} "
                    f"mean_rr="
                    f"{row['mean_entry_reward_risk']}",
                    flush=True,
                )

    reward_risk_distribution = (
        summarize_entry_reward_risk_candidates(
            reward_risk_candidates
        )
    )
    print(
        "\n=== ENTRY R/R DISTRIBUTION ===",
        flush=True,
    )
    for item in reward_risk_distribution:
        buckets = item["buckets"]
        print(
            f"{item['symbol']} regime={item['regime']} "
            f"candidates={item['candidates']} "
            f"mean_rr={item['mean_reward_risk']} "
            f"<0.5={buckets['lt_0_5']} "
            f"0.5-1={buckets['0_5_to_1']} "
            f"1-1.5={buckets['1_to_1_5']} "
            f"1.5-2={buckets['1_5_to_2']} "
            f"2-3={buckets['2_to_3']} "
            f">=3={buckets['gte_3']} "
            f"unavailable={buckets['unavailable']}",
            flush=True,
        )

    summary = summarize_market_structure_experiments(rows)
    print("\n=== STRUCTURE RISK/REWARD SUMMARY ===", flush=True)
    for item in summary:
        print(
            f"{item['variant']}: mean_return={item['mean_return_pct']}% "
            f"mean_dd={item['mean_drawdown_pct']}% trades={item['total_trades']} "
            f"win_rate={item['win_rate_pct']}% "
            f"avg_net_pnl_trade={item['mean_net_pnl_per_trade_usd']} "
            f"positive_windows={item['positive_windows']}/{item['windows']}",
            flush=True,
        )

    print("\n=== TRADE PATH / REGIME SUMMARY ===", flush=True)
    diagnostic_summary: list[dict[str, Any]] = []
    variants_seen = sorted(
        {item["variant"] for item in trade_diagnostics}
    )
    for variant in variants_seen:
        variant_rows = [
            item
            for item in trade_diagnostics
            if item["variant"] == variant
        ]
        regimes = sorted(
            {item["regime"] for item in variant_rows}
        )
        for regime in regimes:
            samples = [
                item
                for item in variant_rows
                if item["regime"] == regime
            ]
            mfe_values = [
                Decimal(str(item["mfe_r"]))
                for item in samples
                if item["mfe_r"] is not None
            ]
            mae_values = [
                Decimal(str(item["mae_r"]))
                for item in samples
                if item["mae_r"] is not None
            ]
            pnl_values = [
                Decimal(str(item["net_pnl_usd"]))
                for item in samples
                if item["net_pnl_usd"] is not None
            ]
            wins = sum(
                1 for value in pnl_values if value > 0
            )
            row = {
                "variant": variant,
                "regime": regime,
                "trades": len(samples),
                "wins": wins,
                "win_rate_pct": (
                    str(
                        (
                            Decimal(wins)
                            / Decimal(len(samples))
                            * Decimal("100")
                        )
                    )
                    if samples
                    else "0"
                ),
                "mean_mfe_r": (
                    str(
                        sum(mfe_values, Decimal("0"))
                        / Decimal(len(mfe_values))
                    )
                    if mfe_values
                    else None
                ),
                "mean_mae_r": (
                    str(
                        sum(mae_values, Decimal("0"))
                        / Decimal(len(mae_values))
                    )
                    if mae_values
                    else None
                ),
            }
            diagnostic_summary.append(row)
            print(
                f"{variant} regime={regime} "
                f"trades={row['trades']} "
                f"wins={row['wins']} "
                f"mean_mfe_r={row['mean_mfe_r']} "
                f"mean_mae_r={row['mean_mae_r']}",
                flush=True,
            )

    payload = {
        "lineage": args.lineage,
        "mode": "faithful",
        "agent_dynamic_stops_enabled": bool(
            args.agent_dynamic_stops
        ),
        "agent_strategy_profile_enabled": bool(
            args.agent_strategy_profile
        ),
        "research_history_candles": research_history_candles,
        "research_profile": (
            research_profile
            if (
                args.agent_dynamic_stops
                or args.agent_strategy_profile
            )
            else None
        ),
        "production_strategy_changed": False,
        "ai_provider_calls": 0,
        "entry_hypothesis": {
            "lookback_minutes": args.lookback,
            "max_runup_pct": str(args.max_runup),
            "strong_support_timeframes": list(entry_tfs),
            "minimum_support_strength": str(args.support_min),
            "support_max_distance_pct": str(args.support_max_distance),
            "confirmation": "positive_15m_macd_histogram",
        },
        "risk_hypothesis": {
            "structure_timeframes": list(risk_tfs),
            "minimum_support_strength": str(args.support_min),
            "minimum_resistance_strength": str(args.resistance_min),
            "stop_buffer_pct": str(args.stop_buffer),
            "target_buffer_pct": str(args.target_buffer),
            "minimum_reward_risk": str(args.min_rr),
        },
        "cost_model": {
            "fee_bps": str(settings.paper_fee_bps),
            "slippage_bps": str(settings.paper_slippage_bps),
            "ai_cost_per_evaluation_usd": "0",
        },
        "symbols": symbols,
        "months": months,
        "atr_multiples": [
            str(value) for value in atr_multiples
        ],
        "fixed_target_reward_risks": [
            str(value)
            for value in fixed_target_rrs
        ],
        "quant_cache": cache_report,
        "entry_reward_risk_candidates": (
            reward_risk_candidates
        ),
        "entry_reward_risk_distribution": (
            reward_risk_distribution
        ),
        "variants": sorted(
            {item["variant"] for item in rows}
        ),
        "windows": rows,
        "summary": summary,
        "trade_diagnostics": trade_diagnostics,
        "diagnostic_summary": diagnostic_summary,
        "skipped": skipped,
    }
    output = Path(args.output)
    output.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    print(f"\nresults_json={output}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
