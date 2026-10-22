import argparse
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from psycopg import connect
from psycopg.rows import dict_row

from app.config import get_settings
from app.services.staged_entry_research import (
    reconstruct_position_episodes,
    run_staged_entry_population_counterfactuals,
)


DEFAULT_TRANCHES = (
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


def _load_rows(
    database_url: str,
) -> tuple[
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

    return trades, signals


def _in_scope(
    episode: dict[str, Any],
    *,
    since: datetime | None,
    until: datetime | None,
    symbols: set[str] | None,
) -> bool:
    if (
        symbols is not None
        and str(episode["symbol"]).upper()
        not in symbols
    ):
        return False
    opened_at = episode["opened_at"]
    if since is not None and opened_at < since:
        return False
    if until is not None and opened_at >= until:
        return False
    return True


def _sample_classification(
    closed_episodes: int,
) -> str:
    if closed_episodes < 10:
        return "hypothesis_generating"
    if closed_episodes < 50:
        return "limited_descriptive_sample"
    return "substantial_descriptive_sample"


def _print_summary(
    result: dict[str, Any],
) -> None:
    print(
        "\n=== STAGED ENTRY WHOLE-POPULATION RESEARCH ===",
        flush=True,
    )
    print(
        "AI provider calls=0 "
        "PAPER changed=false "
        "database writes=0",
        flush=True,
    )
    print(
        "scope="
        f"{result['population']['episodes_total']} "
        "closed="
        f"{result['population']['closed_episodes']} "
        "open="
        f"{result['population']['open_episodes']}",
        flush=True,
    )

    for name, variant in (
        result["counterfactual"]["variants"].items()
    ):
        summary = variant["summary"]
        print(
            f"{name}: "
            f"status={summary['evaluation_status']} "
            "closed_evaluated="
            f"{summary['episodes_closed_evaluated']} "
            "winners/losers="
            f"{summary['actual_winning_episodes']}/"
            f"{summary['actual_losing_episodes']} "
            "actual_pnl="
            f"{summary['actual_total_net_pnl_usd']} "
            "staged_pnl="
            f"{summary['counterfactual_total_net_pnl_usd']} "
            "pnl_change="
            f"{summary['total_pnl_change_usd']} "
            "loss_reduction="
            f"{summary['loser_loss_reduction_usd']} "
            "winner_profit_change="
            f"{summary['winner_profit_change_usd']} "
            "exposure_ratio="
            f"{summary['initial_exposure_ratio']}",
            flush=True,
        )
        if summary["evaluation_reason"]:
            print(
                "  reason="
                f"{summary['evaluation_reason']}",
                flush=True,
            )
        if summary["episodes_not_evaluable"]:
            print(
                "  excluded="
                f"{summary['episodes_not_evaluable']} "
                f"{summary['not_evaluable_reasons']}",
                flush=True,
            )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Replay 8/10% staged initial entries across "
            "the whole reconstructed PAPER population "
            "without scale-ins."
        )
    )
    parser.add_argument(
        "--since",
        help=(
            "Optional inclusive ISO timestamp based on "
            "episode open time."
        ),
    )
    parser.add_argument(
        "--until",
        help=(
            "Optional exclusive ISO timestamp based on "
            "episode open time."
        ),
    )
    parser.add_argument(
        "--symbols",
        default="",
        help=(
            "Optional comma-separated symbols, for "
            "example BTC/USD,ETH/USD."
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
            "Default: 0.08,0.10"
        ),
    )
    parser.add_argument(
        "--fee-bps",
        type=Decimal,
        default=None,
    )
    parser.add_argument(
        "--slippage-bps",
        type=Decimal,
        default=None,
    )
    parser.add_argument(
        "--output",
        default=(
            "/tmp/"
            "tradingcenter-staged-entry-population.json"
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
        tranches = _parse_decimals(args.tranches)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    symbols = {
        item.upper()
        for item in _parse_csv(args.symbols)
    } or None

    fee_bps = (
        args.fee_bps
        if args.fee_bps is not None
        else Decimal(str(settings.paper_fee_bps))
    )
    slippage_bps = (
        args.slippage_bps
        if args.slippage_bps is not None
        else Decimal(
            str(settings.paper_slippage_bps)
        )
    )
    if fee_bps < 0 or slippage_bps < 0:
        raise SystemExit(
            "fee/slippage bps cannot be negative"
        )

    trades, signals = _load_rows(
        settings.database_url
    )
    all_episodes = reconstruct_position_episodes(
        trades
    )
    episodes = [
        episode
        for episode in all_episodes
        if _in_scope(
            episode,
            since=since,
            until=until,
            symbols=symbols,
        )
    ]

    counterfactual = (
        run_staged_entry_population_counterfactuals(
            episodes=episodes,
            signals=signals,
            tranche_pcts=tranches,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
        )
    )

    closed_count = sum(
        1
        for episode in episodes
        if episode["status"] == "closed"
    )
    result = {
        "research_type": (
            "staged_entry_population_research_v1"
        ),
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat(),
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
            "tranches": [
                str(value)
                for value in tranches
            ],
        },
        "cost_assumptions": {
            "paper_fee_bps": str(fee_bps),
            "paper_slippage_bps": str(
                slippage_bps
            ),
            "source": (
                "runtime_settings_or_cli_override"
            ),
            "historical_settings_snapshotted": False,
        },
        "population": {
            "episodes_total": len(episodes),
            "closed_episodes": closed_count,
            "open_episodes": (
                len(episodes) - closed_count
            ),
            "sample_size_classification": (
                _sample_classification(
                    closed_count
                )
            ),
        },
        "evidence_policy": {
            "primary_unit": "position_episode",
            "promotion_evidence": False,
            "requires_winner_and_loser_cohorts": True,
            "multiple_actual_buy_episodes_fail_closed": (
                True
            ),
        },
        "counterfactual": counterfactual,
        "methodology": {
            "entry_scope": (
                "Exactly one initial BUY is re-sized; "
                "no blocked or later BUY is replayed."
            ),
            "exit_scope": (
                "The actual final exit is frozen so "
                "this remains sizing research."
            ),
            "interpretation": (
                "Dollar PnL changes are exposure and "
                "capital-preservation effects, not "
                "evidence that the entry signal itself "
                "has more predictive edge."
            ),
            "open_episodes": (
                "Open episodes are descriptive and are "
                "excluded from final PnL comparison."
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

    _print_summary(result)
    print(
        f"\noutput={output}",
        flush=True,
    )


if __name__ == "__main__":
    main()
