import argparse
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from psycopg import connect
from psycopg.rows import dict_row

from app.config import get_settings
from app.services.scale_in_research import (
    build_blocked_signal_diagnostics,
    reconstruct_position_episodes,
    run_scale_in_counterfactuals,
)


DEFAULT_HORIZONS = (15, 30, 60, 240)
DEFAULT_TRANCHES = (
    Decimal("0.05"),
    Decimal("0.08"),
    Decimal("0.10"),
)


def _parse_csv(value: str) -> list[str]:
    return [
        item.strip()
        for item in value.split(",")
        if item.strip()
    ]


def _parse_decimals(value: str) -> tuple[Decimal, ...]:
    values = tuple(
        Decimal(item)
        for item in _parse_csv(value)
    )
    if (
        not values
        or any(
            item <= Decimal("0")
            or item > Decimal("1")
            for item in values
        )
    ):
        raise ValueError(
            "tranches must be fractions > 0 and <= 1"
        )
    return values


def _parse_horizons(value: str) -> tuple[int, ...]:
    values = tuple(
        int(item)
        for item in _parse_csv(value)
    )
    if (
        not values
        or any(item <= 0 for item in values)
    ):
        raise ValueError(
            "horizons must be positive minutes"
        )
    return values


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(
            tzinfo=timezone.utc
        )
    return parsed.astimezone(timezone.utc)


def _decision_time(row: dict[str, Any]) -> datetime:
    value = row["decision_timestamp"]
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace(
                "Z",
                "+00:00",
            )
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(
            tzinfo=timezone.utc
        )
    return parsed.astimezone(timezone.utc)


def _load_rows(
    database_url: str,
    *,
    horizons: tuple[int, ...],
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    with connect(
        database_url,
        row_factory=dict_row,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                select
                    t.id,
                    t.agent_id,
                    t.decision_id,
                    t.exchange,
                    t.symbol,
                    t.side,
                    t.quantity,
                    t.average_price,
                    t.realized_pnl_usd,
                    t.exchange_fee_usd,
                    t.funding_fee_usd,
                    t.slippage_cost_usd,
                    t.opened_at,
                    t.closed_at,
                    t.created_at,
                    t.execution_mode,
                    t.simulated,
                    t.gross_notional_usd,
                    d.market_snapshot
                        as decision_market_snapshot,
                    d.created_at
                        as decision_timestamp
                from public.trades t
                left join public.agent_decisions d
                  on d.id = t.decision_id
                where t.execution_mode = 'paper'
                  and t.simulated is true
                  and t.market_type = 'SPOT'
                order by
                    t.agent_id,
                    t.symbol,
                    t.created_at,
                    t.id
                """
            )
            trades = [
                dict(row)
                for row in cur.fetchall()
            ]

            cur.execute(
                """
                select
                    d.id as decision_id,
                    d.agent_id,
                    d.symbol,
                    d.action::text as action,
                    d.confidence,
                    d.strategy_score,
                    d.market_snapshot,
                    d.strategy_snapshot,
                    d.created_at
                        as decision_timestamp,
                    r.approved
                        as risk_approved,
                    r.reason
                        as risk_reason,
                    r.approved_notional_usd,
                    r.snapshot
                        as risk_snapshot
                from public.agent_decisions d
                join public.risk_evaluations r
                  on r.decision_id = d.id
                where d.action = 'buy'
                order by
                    d.created_at,
                    d.id
                """
            )
            signals = [
                dict(row)
                for row in cur.fetchall()
            ]

            cur.execute(
                """
                select
                    decision_id,
                    horizon_minutes,
                    decision_at,
                    reference_price_usd,
                    horizon_at,
                    horizon_close_time,
                    horizon_close_price_usd,
                    forward_return_pct,
                    action_aligned_return_pct,
                    mfe_pct,
                    mae_pct,
                    future_direction,
                    candle_samples,
                    barrier_outcomes,
                    market_regime
                from public.decision_forward_outcomes
                where horizon_minutes = any(%s)
                order by
                    decision_at,
                    horizon_minutes
                """,
                (list(horizons),),
            )
            outcomes = [
                dict(row)
                for row in cur.fetchall()
            ]

    return trades, signals, outcomes


def _filter_diagnostic_signals(
    signals: list[dict[str, Any]],
    *,
    since: datetime | None,
    until: datetime | None,
    symbols: set[str] | None,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in signals:
        if (
            symbols is not None
            and str(row["symbol"]).upper()
            not in symbols
        ):
            continue
        at = _decision_time(row)
        if since is not None and at < since:
            continue
        if until is not None and at >= until:
            continue
        result.append(row)
    return result


def _sample_size_classification(
    unique_position_episodes: int,
) -> str:
    if unique_position_episodes < 10:
        return "hypothesis_generating"
    if unique_position_episodes < 50:
        return "limited_descriptive_sample"
    return "substantial_descriptive_sample"


def _print_summary(
    *,
    layer_a: dict[str, Any],
    layer_b: dict[str, Any],
) -> None:
    print(
        "\n=== BLOCKED SCALE-IN DIAGNOSTIC ===",
        flush=True,
    )
    print(
        "AI provider calls=0 "
        "PAPER changed=false "
        "database writes=0",
        flush=True,
    )
    print(
        "blocked_signals="
        f"{layer_a['total_blocked_signals']} "
        "unique_position_episodes="
        f"{layer_a['unique_position_episodes']} "
        "unique_agents="
        f"{layer_a['unique_agents']}",
        flush=True,
    )
    print(
        "capacity="
        f"{layer_a['blocked_by_insufficient_risk_capacity']} "
        "cooldown="
        f"{layer_a['blocked_by_trade_cooldown']} "
        "forward_labeled="
        f"{layer_a['blocked_with_forward_outcome_available']}",
        flush=True,
    )
    bottlenecks = layer_a[
        "capacity_bottlenecks"
    ]
    print(
        "bottlenecks "
        + " ".join(
            f"{key}={value}"
            for key, value
            in bottlenecks.items()
        ),
        flush=True,
    )

    print(
        "\n=== STATEFUL SIZING ATTRIBUTION ===",
        flush=True,
    )
    for name, variant in (
        layer_b["variants"].items()
    ):
        if (
            variant["evaluation_status"]
            != "RULE_TESTED"
        ):
            print(
                f"{name}: "
                f"status={variant['evaluation_status']} "
                f"reason={variant['evaluation_reason']}",
                flush=True,
            )
            continue
        only = variant[
            "staged_only"
        ]["summary"]
        plus = variant[
            "staged_plus_scale_in"
        ]["summary"]
        attr = variant["attribution"]
        print(
            f"{name}: "
            "paired_closed="
            f"{attr['paired_closed_episodes']} "
            "actual_pnl="
            f"{only['actual_total_net_pnl_usd']} "
            "staged_only_pnl="
            f"{only['counterfactual_total_net_pnl_usd']} "
            "staged_plus_scale_in_pnl="
            f"{plus['counterfactual_total_net_pnl_usd']} "
            "staged_sizing_effect="
            f"{attr['staged_sizing_effect_total_usd']} "
            "pure_scale_in_effect="
            f"{attr['pure_scale_in_effect_total_usd']} "
            "scale_in_improved/worsened="
            f"{attr['scale_in_improved_episodes']}/"
            f"{attr['scale_in_worsened_episodes']} "
            "extra_fills="
            f"{plus['total_extra_scale_in_fills']}",
            flush=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Analyze BUY signals blocked while a "
            "position was already open, then run "
            "stateful staged-entry sizing "
            "counterfactuals."
        )
    )
    parser.add_argument(
        "--since",
        help=(
            "Optional inclusive ISO timestamp "
            "for blocked decisions."
        ),
    )
    parser.add_argument(
        "--until",
        help=(
            "Optional exclusive ISO timestamp "
            "for blocked decisions."
        ),
    )
    parser.add_argument(
        "--symbols",
        default="",
        help=(
            "Optional comma-separated symbols, "
            "for example BTC/USD,ETH/USD."
        ),
    )
    parser.add_argument(
        "--horizons",
        default=",".join(
            str(value)
            for value in DEFAULT_HORIZONS
        ),
    )
    parser.add_argument(
        "--tranches",
        default=",".join(
            str(value)
            for value in DEFAULT_TRANCHES
        ),
        help=(
            "Remaining-cash fractions to replay. "
            "Default: 0.05,0.08,0.10"
        ),
    )
    parser.add_argument(
        "--fee-bps",
        type=Decimal,
        default=None,
        help=(
            "Override PAPER fee bps. Defaults to "
            "the current runtime setting."
        ),
    )
    parser.add_argument(
        "--slippage-bps",
        type=Decimal,
        default=None,
        help=(
            "Override PAPER slippage bps. "
            "Defaults to the current runtime setting."
        ),
    )
    parser.add_argument(
        "--output",
        default=(
            "/tmp/"
            "tradingcenter-blocked-scale-in-"
            "opportunities.json"
        ),
    )
    args = parser.parse_args()

    settings = get_settings()
    if (
        settings.database_backend != "postgres"
        or not settings.database_url
    ):
        raise SystemExit(
            "This read-only diagnostic requires "
            "DATABASE_BACKEND=postgres and DATABASE_URL."
        )

    since = _parse_time(args.since)
    until = _parse_time(args.until)
    if (
        since is not None
        and until is not None
        and until <= since
    ):
        raise SystemExit(
            "--until must be after --since"
        )

    try:
        horizons = _parse_horizons(
            args.horizons
        )
        tranches = _parse_decimals(
            args.tranches
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    symbols = {
        item.upper()
        for item in _parse_csv(
            args.symbols
        )
    } or None

    fee_bps = (
        args.fee_bps
        if args.fee_bps is not None
        else Decimal(
            str(settings.paper_fee_bps)
        )
    )
    slippage_bps = (
        args.slippage_bps
        if args.slippage_bps
        is not None
        else Decimal(
            str(
                settings.paper_slippage_bps
            )
        )
    )
    if fee_bps < 0 or slippage_bps < 0:
        raise SystemExit(
            "fee/slippage bps cannot be negative"
        )

    trades, all_signals, outcomes = (
        _load_rows(
            settings.database_url,
            horizons=horizons,
        )
    )
    episodes = (
        reconstruct_position_episodes(
            trades
        )
    )
    diagnostic_signals = (
        _filter_diagnostic_signals(
            all_signals,
            since=since,
            until=until,
            symbols=symbols,
        )
    )
    forward_map = {
        (
            str(row["decision_id"]),
            int(row["horizon_minutes"]),
        ): row
        for row in outcomes
    }

    diagnostics, layer_a_summary = (
        build_blocked_signal_diagnostics(
            signals=diagnostic_signals,
            episodes=episodes,
            forward_outcomes=forward_map,
            fee_bps=fee_bps,
            horizons=horizons,
        )
    )
    layer_b = (
        run_scale_in_counterfactuals(
            episodes=episodes,
            signals=all_signals,
            blocked_diagnostics=(
                diagnostics
            ),
            tranche_pcts=tranches,
            fee_bps=fee_bps,
            slippage_bps=(
                slippage_bps
            ),
        )
    )

    sample_class = (
        _sample_size_classification(
            layer_a_summary[
                "unique_position_episodes"
            ]
        )
    )
    result = {
        "research_type": (
            "blocked_scale_in_opportunities_v2"
        ),
        "generated_at": (
            datetime.now(
                timezone.utc
            ).isoformat()
        ),
        "read_only": True,
        "database_writes": 0,
        "ai_provider_calls": 0,
        "paper_behavior_changed": False,
        "filters": {
            "since": (
                since.isoformat()
                if since is not None
                else None
            ),
            "until": (
                until.isoformat()
                if until is not None
                else None
            ),
            "symbols": (
                sorted(symbols)
                if symbols is not None
                else None
            ),
            "horizons_minutes": list(
                horizons
            ),
        },
        "cost_assumptions": {
            "paper_fee_bps": str(
                fee_bps
            ),
            "paper_slippage_bps": str(
                slippage_bps
            ),
            "source": (
                "runtime_settings_or_cli_override"
            ),
            "historical_settings_snapshotted": (
                False
            ),
        },
        "evidence_policy": {
            "primary_unit": (
                "position_episode"
            ),
            "signal_count_is_not_independent_sample_size": (
                True
            ),
            "sample_size_classification": (
                sample_class
            ),
            "promotion_evidence": False,
        },
        "layer_a_descriptive": {
            "summary": layer_a_summary,
            "blocked_signals": diagnostics,
        },
        "layer_b_counterfactual": (
            layer_b
        ),
        "methodology": {
            "historical_reality": (
                "Layer A reconstructs the saved "
                "historical decision state and "
                "persisted Risk Guard reason."
            ),
            "counterfactual": (
                "Layer B runs paired counterfactuals: "
                "staged-only sizing versus the same "
                "staged sizing plus eligible blocked "
                "scale-ins. Their difference isolates "
                "the pure scale-in effect."
            ),
            "cooldown": (
                "The historical genome cooldown is "
                "re-evaluated against the "
                "counterfactual fill timeline."
            ),
            "exit_scope": (
                "The actual episode exit is frozen "
                "to isolate position sizing from "
                "separate exit research."
            ),
            "open_episodes": (
                "Open episodes remain descriptive "
                "and are excluded from final net "
                "PnL comparison until closed."
            ),
            "drawdown_scope": (
                "Reported counterfactual drawdown "
                "uses counterfactual net-equity "
                "estimates at candidate BUY "
                "decision points, not every "
                "intraminute market tick."
            ),
        },
    }

    output = Path(args.output)
    output.write_text(
        json.dumps(
            result,
            indent=2,
            sort_keys=True,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )

    _print_summary(
        layer_a=layer_a_summary,
        layer_b=layer_b,
    )
    print(
        f"\noutput={output}",
        flush=True,
    )


if __name__ == "__main__":
    main()
