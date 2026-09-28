import asyncio
import json
import os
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
    slice_prepared_multitimeframe_backtest,
)
from app.services.backtest_analysis import (
    FROZEN_ROOM_OOS_DISTANCE_PCT,
    build_market_structure_entry_gate,
    build_price_runup_gate,
    build_resistance_room_entry_gate,
    build_support_entry_confirmation_gate,
    collect_entry_structure_snapshots,
    summarize_frozen_room_oos,
)
from app.services.backtest_cache import (
    load_prepared_backtest_cache,
    prepared_backtest_fingerprint,
    prepared_cache_path,
    save_prepared_backtest_cache,
)
from app.services.backtest_repository import (
    SupabaseBacktestRepository,
)

SYMBOLS = ("BTC/USD", "ETH/USD")
MONTH_WINDOWS = (
    (
        "2026-02",
        datetime(2026, 2, 1, tzinfo=timezone.utc),
        datetime(2026, 3, 1, tzinfo=timezone.utc),
    ),
    (
        "2026-03",
        datetime(2026, 3, 1, tzinfo=timezone.utc),
        datetime(2026, 4, 1, tzinfo=timezone.utc),
    ),
)
PERIOD_START = MONTH_WINDOWS[0][1]
PERIOD_END = MONTH_WINDOWS[-1][2]
LINEAGE = "momentum-day"
OUTPUT = Path(
    "/tmp/tradingcenter-room-005-q1-oos.json"
)


def _time(value: Any) -> datetime:
    parsed = datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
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
) -> dict[int, list[dict[str, Any]]]:
    async def load(
        interval: int,
    ) -> tuple[int, list[dict[str, Any]]]:
        warmup_start = PERIOD_START - timedelta(
            minutes=interval * history_candles * 2
        )
        rows = await (
            repository.get_historical_candles_between(
                exchange=exchange,
                symbol=symbol,
                interval_minutes=interval,
                start=warmup_start,
                end=PERIOD_END,
            )
        )
        return interval, rows

    return dict(
        await asyncio.gather(
            *[
                load(interval)
                for interval in timeframes
            ]
        )
    )


def _warmup_counts(
    candle_sets: dict[
        int,
        list[dict[str, Any]],
    ],
) -> dict[int, int]:
    return {
        interval: sum(
            1
            for row in rows
            if _time(row["open_time"]) < PERIOD_START
        )
        for interval, rows
        in candle_sets.items()
    }


def _fmt_usd(value: Any) -> str:
    if value is None:
        return "none"
    return "$" + format(
        Decimal(str(value)),
        ",.2f",
    )


def _print_entry_structures(
    *,
    variant: str,
    rows: list[dict[str, Any]],
) -> None:
    if not rows:
        return
    print(
        f"entry_structure variant={variant}",
        flush=True,
    )
    for row in rows:
        gate_tfs = ",".join(
            f"{value}m"
            for value in row[
                "qualifying_support_timeframes"
            ]
        ) or "none"
        print(
            f"  time={row['entry_time']} "
            f"entry={_fmt_usd(row['entry_price_usd'])} "
            f"outcome={row['outcome']} "
            f"support_gate_by={gate_tfs}",
            flush=True,
        )
        for interval, structure in (
            row["timeframes"].items()
        ):
            support = structure[
                "nearest_support"
            ]
            resistance = structure[
                "nearest_resistance"
            ]
            gate_mark = (
                " [ENTRY-GATE]"
                if support[
                    "entry_gate_qualified"
                ]
                else ""
            )
            print(
                f"    {interval}m "
                f"support="
                f"{_fmt_usd(support['price_usd'])} "
                f"strength={support['strength']} "
                f"distance={support['distance_pct']}%"
                f"{gate_mark} | "
                f"resistance="
                f"{_fmt_usd(resistance['price_usd'])} "
                f"strength={resistance['strength']} "
                f"distance="
                f"{resistance['distance_pct']}%",
                flush=True,
            )


async def main() -> None:
    settings = get_settings()
    genome = next(
        item
        for item in SEED_AGENT_GENOMES
        if item["lineage"] == LINEAGE
    )
    repository = SupabaseBacktestRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    exchange = (
        settings.market_data_provider.lower()
    )
    timeframes = list(
        settings.quant_timeframe_list
    )
    base_interval = min(timeframes)
    evaluation_interval = max(
        1,
        settings.intelligence_poll_seconds // 60,
    )
    cache_dir = Path(
        f"/tmp/tradingcenter-quant-cache-{os.getuid()}"
    )

    print(
        "AI provider calls=0 "
        "(frozen Q1 OOS validation only)",
        flush=True,
    )
    print(
        "PAPER strategy changed=false "
        "validation=2026-02,2026-03 "
        "frozen_rule=ROOM_0_05pct "
        "threshold=0.05% "
        "timeframes=1,5,15,60 "
        "macro_context=excluded_not_used_by_rule "
        "threshold_tuning=false",
        flush=True,
    )

    rows: list[dict[str, Any]] = []
    entry_structures: list[
        dict[str, Any]
    ] = []
    cache_report: list[dict[str, Any]] = []

    for symbol in SYMBOLS:
        candle_sets = await _load_window(
            repository=repository,
            exchange=exchange,
            symbol=symbol,
            timeframes=timeframes,
            history_candles=(
                settings.quant_history_candles
            ),
        )
        counts = _warmup_counts(candle_sets)
        missing = {
            interval: count
            for interval, count in counts.items()
            if count < settings.quant_min_candles
        }
        if missing:
            details = ",".join(
                f"{interval}m={count}"
                for interval, count
                in sorted(missing.items())
            )
            raise SystemExit(
                "Insufficient Q1 OOS trading-timeframe "
                f"warm-up for {symbol}: {details}. "
                "Import Q1 2026 1m/5m/15m/60m history "
                "before running the frozen validation."
            )

        fingerprint = prepared_backtest_fingerprint(
            symbol=symbol,
            candle_sets=candle_sets,
            base_interval_minutes=base_interval,
            evaluation_interval_minutes=(
                evaluation_interval
            ),
            history_candles=(
                settings.quant_history_candles
            ),
            min_candles=settings.quant_min_candles,
            evaluation_start=PERIOD_START,
            evaluation_end=PERIOD_END,
        )
        cache_path = prepared_cache_path(
            cache_dir=cache_dir,
            symbol=symbol,
            fingerprint=fingerprint,
        )
        prepared_full = load_prepared_backtest_cache(
            path=cache_path,
            fingerprint=fingerprint,
            ordered_sets=candle_sets,
        )
        cache_status = "hit"

        if prepared_full is None:
            cache_status = "miss"
            print(
                f"{symbol} quant_cache=miss "
                "precomputing frozen Q1 window",
                flush=True,
            )

            def progress(
                update: dict[str, Any],
            ) -> None:
                print(
                    f"{symbol} {update['phase']} "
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
                        settings.quant_history_candles
                    ),
                    min_candles=(
                        settings.quant_min_candles
                    ),
                    evaluation_start=PERIOD_START,
                    evaluation_end=PERIOD_END,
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
                f"{symbol} quant_cache=saved "
                f"path={cache_path}",
                flush=True,
            )
        else:
            print(
                f"{symbol} quant_cache=hit "
                f"path={cache_path}",
                flush=True,
            )

        cache_report.append(
            {
                "symbol": symbol,
                "status": cache_status,
                "path": str(cache_path),
                "warmup_counts": counts,
            }
        )

        runup_gate = build_price_runup_gate(
            base_candles=candle_sets[
                base_interval
            ],
            base_interval_minutes=base_interval,
            lookback_minutes=120,
            max_runup_pct=Decimal("0.25"),
        )
        support_gate = (
            build_market_structure_entry_gate(
                mode="strong_support_near",
                base_gate=runup_gate,
                timeframes=(15, 60),
                min_strength=Decimal("70"),
                max_support_distance_pct=Decimal(
                    "1"
                ),
            )
        )
        baseline_gate = (
            build_support_entry_confirmation_gate(
                mode="15m_macd_hist_positive",
                base_gate=support_gate,
            )
        )
        frozen_gate = (
            build_resistance_room_entry_gate(
                base_gate=baseline_gate,
                timeframes=(5, 15),
                min_distance_pct=(
                    FROZEN_ROOM_OOS_DISTANCE_PCT
                ),
            )
        )

        for month, start, end in MONTH_WINDOWS:
            prepared = (
                slice_prepared_multitimeframe_backtest(
                    prepared=prepared_full,
                    evaluation_start=start,
                    evaluation_end=end,
                )
            )
            print(
                f"\n=== {symbol} {month} ===",
                flush=True,
            )

            for variant, gate in (
                ("BASELINE", baseline_gate),
                ("ROOM_0_05pct", frozen_gate),
            ):
                result = run_multitimeframe_backtest(
                    candle_sets=candle_sets,
                    genome=genome,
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
                        settings.quant_history_candles
                    ),
                    min_candles=(
                        settings.quant_min_candles
                    ),
                    prepared=prepared,
                    entry_gate=gate,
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
                    "net_trade_pnl_usd": result[
                        "net_trade_pnl_usd"
                    ],
                    "entry_gate_rejections": (
                        result[
                            "entry_gate_rejections"
                        ]
                    ),
                    "exit_reason_counts": result[
                        "exit_reason_counts"
                    ],
                }
                rows.append(row)
                print(
                    f"{variant}: "
                    f"return={row['return_pct']}% "
                    f"dd={row['max_drawdown_pct']}% "
                    f"trades={row['trade_count']} "
                    f"W/L={row['wins']}/"
                    f"{row['losses']}",
                    flush=True,
                )
                structures = (
                    collect_entry_structure_snapshots(
                        prepared=prepared,
                        trade_audit=result[
                            "trade_audit"
                        ],
                        report_timeframes=(
                            1,
                            5,
                            15,
                            60,
                        ),
                        support_gate_timeframes=(
                            15,
                            60,
                        ),
                        support_min_strength=(
                            Decimal("70")
                        ),
                        support_max_distance_pct=(
                            Decimal("1")
                        ),
                    )
                )
                for structure in structures:
                    structure["symbol"] = symbol
                    structure["month"] = month
                    structure["variant"] = variant
                entry_structures.extend(
                    structures
                )
                _print_entry_structures(
                    variant=variant,
                    rows=structures,
                )

    summary = summarize_frozen_room_oos(rows)
    print(
        "\n=== FROZEN ROOM 0.05% Q1 OOS SUMMARY ===",
        flush=True,
    )
    for row in summary["variants"]:
        print(
            f"{row['variant']}: "
            f"mean_return="
            f"{row['mean_return_pct']}% "
            f"mean_dd="
            f"{row['mean_drawdown_pct']}% "
            f"trades={row['total_trades']} "
            f"W/L={row['wins']}/"
            f"{row['losses']} "
            f"win_rate={row['win_rate_pct']}% "
            f"positive_windows="
            f"{row['positive_windows']}/"
            f"{row['windows']}",
            flush=True,
        )

    comparison = summary["comparison"]
    if comparison is not None:
        print(
            "paired_delta "
            f"mean_return="
            f"{comparison['mean_return_delta_pct']}pp "
            f"mean_dd="
            f"{comparison['mean_drawdown_delta_pct']}pp "
            f"trades="
            f"{comparison['trade_count_delta']} "
            f"win_rate="
            f"{comparison['win_rate_delta_pct']}pp",
            flush=True,
        )

    payload = {
        "research_role": (
            "frozen_out_of_sample_validation"
        ),
        "production_strategy_changed": False,
        "ai_provider_calls": 0,
        "validation_months": [
            "2026-02",
            "2026-03",
        ],
        "symbols": list(SYMBOLS),
        "lineage": LINEAGE,
        "validation_timeframes": list(timeframes),
        "macro_context_included": False,
        "macro_context_exclusion_reason": (
            "The frozen baseline and ROOM_0_05pct gate "
            "use only 1m/5m/15m/60m and momentum-day has "
            "no 240m/1440m trading weights."
        ),
        "frozen_rule": summary[
            "frozen_rule"
        ],
        "baseline_entry": (
            "120m/0.25%+strong_support_15m_60m"
            "+positive_15m_macd"
        ),
        "cache": cache_report,
        "windows": rows,
        "actual_entry_structure_snapshots": (
            entry_structures
        ),
        "summary": summary,
    }
    OUTPUT.write_text(
        json.dumps(
            payload,
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    print(
        f"\nresults_json={OUTPUT}",
        flush=True,
    )


if __name__ == "__main__":
    asyncio.run(main())
