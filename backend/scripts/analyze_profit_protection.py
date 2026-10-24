import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from psycopg import connect
from psycopg.rows import dict_row

from app.config import get_settings
from app.services.profit_protection_research import (
    reconstruct_position_episodes,
    run_profit_protection_grid,
)


DEFAULT_ACTIVATIONS = (
    Decimal("0.0075"),
    Decimal("0.0100"),
    Decimal("0.0125"),
    Decimal("0.0150"),
    Decimal("0.0200"),
)
DEFAULT_TRAILS = (
    Decimal("0.0025"),
    Decimal("0.0050"),
    Decimal("0.0075"),
    Decimal("0.0100"),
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
            or item >= Decimal("1")
            for item in values
        )
    ):
        raise ValueError(
            "percent fractions must be > 0 and < 1"
        )
    return values


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _load_trades(
    database_url: str,
) -> list[dict[str, Any]]:
    with connect(
        database_url,
        row_factory=dict_row,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute("set transaction read only")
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
                    a.lineage,
                    d.market_snapshot
                        as decision_market_snapshot,
                    d.strategy_snapshot
                        as decision_strategy_snapshot,
                    coalesce(
                        d.strategy_snapshot->>'forced_exit',
                        r.reason,
                        'unknown'
                    ) as exit_reason
                from public.trades t
                join public.agents a
                  on a.id = t.agent_id
                left join public.agent_decisions d
                  on d.id = t.decision_id
                left join public.risk_evaluations r
                  on r.decision_id = t.decision_id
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
            return [
                dict(row)
                for row in cur.fetchall()
            ]


def _episode_lineage(
    episode: dict[str, Any],
) -> str:
    for row in episode.get("trade_rows", []):
        value = str(row.get("lineage") or "").strip()
        if value:
            return value
    return "unknown"


def _final_exit_reason(
    episode: dict[str, Any],
) -> str:
    sells = [
        row
        for row in episode.get("trade_rows", [])
        if str(row.get("side") or "").lower() == "sell"
    ]
    if not sells:
        return "missing"
    return str(sells[-1].get("exit_reason") or "missing")


def _in_scope(
    episode: dict[str, Any],
    *,
    since: datetime | None,
    until: datetime | None,
    symbols: set[str] | None,
    lineages: set[str] | None,
) -> bool:
    if episode.get("status") != "closed":
        return False
    if _final_exit_reason(episode) != "approved_exit":
        return False
    if (
        symbols is not None
        and str(episode["symbol"]).upper()
        not in symbols
    ):
        return False
    if (
        lineages is not None
        and _episode_lineage(episode)
        not in lineages
    ):
        return False
    opened_at = episode["opened_at"]
    if since is not None and opened_at < since:
        return False
    if until is not None and opened_at >= until:
        return False
    return True


def _load_candles(
    database_url: str,
    episodes: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    if not episodes:
        return {}

    symbols = sorted(
        {
            str(episode["symbol"])
            for episode in episodes
        }
    )
    start = min(
        episode["opened_at"]
        for episode in episodes
    )
    end = max(
        episode["closed_at"]
        for episode in episodes
        if episode.get("closed_at") is not None
    )

    with connect(
        database_url,
        row_factory=dict_row,
    ) as conn:
        with conn.cursor() as cur:
            cur.execute("set transaction read only")
            cur.execute(
                """
                select
                    symbol,
                    open_time,
                    open,
                    high,
                    low,
                    close
                from public.market_candles
                where exchange = 'kraken'
                  and interval_minutes = 1
                  and symbol = any(%s::text[])
                  and open_time >= %s
                  and open_time < %s
                order by symbol, open_time
                """,
                (symbols, start, end),
            )
            rows = [
                dict(row)
                for row in cur.fetchall()
            ]

    grouped: dict[
        str,
        list[dict[str, Any]],
    ] = defaultdict(list)
    for row in rows:
        grouped[str(row["symbol"])].append(row)
    return dict(grouped)


def _print_summary(
    result: dict[str, Any],
) -> None:
    print(
        "\n=== PROFIT PROTECTION RESEARCH V1 ===",
        flush=True,
    )
    print(
        "AI provider calls=0 "
        "PAPER changed=false "
        "database writes=0",
        flush=True,
    )
    population = result["population"]
    print(
        "scope="
        f"{population['episodes_total']} "
        "symbols="
        f"{','.join(population['symbols']) or '-'} "
        "lineages="
        f"{','.join(population['lineages']) or '-'}",
        flush=True,
    )

    variants = list(
        result["counterfactual"]["variants"].items()
    )
    variants.sort(
        key=lambda item: Decimal(
            item[1]["summary"]["improvement_usd"]
            or "0"
        ),
        reverse=True,
    )
    for name, variant in variants:
        summary = variant["summary"]
        print(
            f"{name}: "
            f"status={summary['evaluation_status']} "
            f"triggered={summary['triggered']} "
            f"actual_pnl={summary['actual_net_pnl_usd']} "
            "counterfactual_pnl="
            f"{summary['counterfactual_net_pnl_usd']} "
            f"improvement={summary['improvement_usd']} "
            f"improved/worsened="
            f"{summary['improved']}/{summary['worsened']}",
            flush=True,
        )
        if summary["evaluation_reason"]:
            print(
                "  reason="
                f"{summary['evaluation_reason']}",
                flush=True,
            )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only PAPER profit-protection "
            "counterfactual research."
        )
    )
    parser.add_argument(
        "--since",
        help="Inclusive episode-open ISO timestamp.",
    )
    parser.add_argument(
        "--until",
        help="Exclusive episode-open ISO timestamp.",
    )
    parser.add_argument(
        "--symbols",
        default="",
        help="Optional comma-separated symbols.",
    )
    parser.add_argument(
        "--lineages",
        default="",
        help="Optional comma-separated agent lineages.",
    )
    parser.add_argument(
        "--activation-pcts",
        default=",".join(
            str(value)
            for value in DEFAULT_ACTIVATIONS
        ),
        help=(
            "Activation fractions. Default: "
            "0.0075,0.0100,0.0125,0.0150,0.0200"
        ),
    )
    parser.add_argument(
        "--trail-pcts",
        default=",".join(
            str(value)
            for value in DEFAULT_TRAILS
        ),
        help=(
            "Trailing fractions. Default: "
            "0.0025,0.0050,0.0075,0.0100"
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
            "tradingcenter-profit-protection-research.json"
        ),
    )
    args = parser.parse_args()

    settings = get_settings()
    if (
        settings.database_backend != "postgres"
        or not settings.database_url
    ):
        raise SystemExit(
            "This read-only research runner requires "
            "DATABASE_BACKEND=postgres and DATABASE_URL."
        )

    since = _parse_time(args.since)
    until = _parse_time(args.until)
    if (
        since is not None
        and until is not None
        and until <= since
    ):
        raise SystemExit("--until must be after --since")

    try:
        activation_pcts = _parse_decimals(
            args.activation_pcts
        )
        trail_pcts = _parse_decimals(
            args.trail_pcts
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    symbols = {
        item.upper()
        for item in _parse_csv(args.symbols)
    } or None
    lineages = set(
        _parse_csv(args.lineages)
    ) or None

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

    trades = _load_trades(settings.database_url)
    reconstructed = reconstruct_position_episodes(
        trades
    )
    episodes = [
        episode
        for episode in reconstructed
        if _in_scope(
            episode,
            since=since,
            until=until,
            symbols=symbols,
            lineages=lineages,
        )
    ]
    candles_by_symbol = _load_candles(
        settings.database_url,
        episodes,
    )

    counterfactual = run_profit_protection_grid(
        episodes=episodes,
        candles_by_symbol=candles_by_symbol,
        activation_pcts=activation_pcts,
        trail_pcts=trail_pcts,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )

    result = {
        "research_type": "profit_protection_research_v1",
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
            "lineages": (
                sorted(lineages)
                if lineages is not None
                else None
            ),
            "activation_pcts": [
                str(value)
                for value in activation_pcts
            ],
            "trail_pcts": [
                str(value)
                for value in trail_pcts
            ],
        },
        "cost_assumptions": {
            "paper_fee_bps": str(fee_bps),
            "paper_slippage_bps": str(
                slippage_bps
            ),
            "source": "runtime_settings_or_cli_override",
            "entry_fill_slippage_already_embedded": True,
            "historical_settings_snapshotted": False,
        },
        "population": {
            "episodes_total": len(episodes),
            "symbols": sorted(
                {
                    str(episode["symbol"])
                    for episode in episodes
                }
            ),
            "lineages": sorted(
                {
                    _episode_lineage(episode)
                    for episode in episodes
                }
            ),
        },
        "evidence_policy": {
            "primary_unit": "position_episode",
            "promotion_evidence": False,
            "requires_winner_and_loser_cohorts": True,
            "requires_temporal_trigger_replication": True,
            "requires_cross_symbol_trigger_replication_when_multisymbol": (
                True
            ),
            "multiple_buy_or_sell_episodes_fail_closed": True,
        },
        "counterfactual": counterfactual,
        "methodology": {
            "exit_scope": (
                "Only completed PAPER episodes whose "
                "actual final exit was approved_exit."
            ),
            "activation_scope": (
                "Activation and trailing high use prior "
                "closed 1m candles only. The same candle "
                "cannot both activate and stop out."
            ),
            "gap_scope": (
                "If a stop candle opens below the stop, "
                "the hypothetical raw fill uses the "
                "worse candle open."
            ),
            "cost_scope": (
                "Actual entry fill and fee stay frozen. "
                "Hypothetical SELL applies configured "
                "fee/slippage without double-counting "
                "entry slippage."
            ),
            "interpretation": (
                "Observed loss recovery is not promotion "
                "evidence. Missing winner/loser cohorts "
                "or replication fail closed."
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
    print(f"\noutput={output}", flush=True)


if __name__ == "__main__":
    main()
