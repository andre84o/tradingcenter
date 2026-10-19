"""Read-only PAPER agent diagnostics over existing persisted data.

Reuses existing evidence only: closed ``trade_learning_outcomes``, persisted
``agent_decisions`` (per-minute decision inputs), ``risk_evaluations``,
``intelligence_outputs``, ``quant_snapshots`` and 1m ``market_candles``. It
runs no historical walk-forward/backtest and calls no AI provider.

    cd /opt/tradingcenter/app/backend
    set -a; . /etc/tradingcenter/.env; set +a
    PYTHONPATH=. .venv/bin/python scripts/report_paper_agent_diagnostics.py \
        --section all --output /tmp/paper-agent-diagnostics.json

Sections: attribution, normalization, momentum-ablation,
exit-counterfactuals, economic-gate, all.

All output is diagnostic/counterfactual. It is not production evidence and
grants no PAPER, Risk Guard, promotion or LIVE authority.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.config import get_settings
from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.economic_entry_gate import (
    DEFAULT_ECONOMIC_ENTRY_GATE,
    evaluate_economic_entry_gate,
)
from app.services.paper_agent_diagnostics import (
    DIAGNOSTICS_VERSION,
    EXIT_POLICIES,
    Candle,
    DecisionInput,
    Friction,
    ScorePoint,
    aggregate_attributions,
    attribute_paper_episode,
    compare_score_normalization,
    ic_weighted_timeframe_weights,
    replay_weighted_genome,
    simulate_long_exit,
    timeframe_information_coefficients,
    trade_metrics,
)

SECTIONS = (
    "attribution",
    "normalization",
    "momentum-ablation",
    "exit-counterfactuals",
    "economic-gate",
)
ECONOMIC_GATE_MARGINS = ("0.15", "0.30", "0.50")


def _seed(lineage: str) -> dict[str, Any]:
    return next(g for g in SEED_AGENT_GENOMES if g["lineage"] == lineage)


def _momentum_variants(ic_weights: dict[str, float] | None) -> dict[str, Any]:
    base = _seed("momentum-day")["timeframe_weights"]
    variants: dict[str, Any] = {
        "current_1m_5m_15m_60m": {"weights": dict(base)},
        "1m_only": {"weights": {"1": 1.0}},
        "1m_5m": {"weights": {"1": base["1"], "5": base["5"]}},
        "1m_15m": {"weights": {"1": base["1"], "15": base["15"]}},
        "current_ex_order_book": {
            "weights": dict(base),
            "exclude_order_book": True,
        },
        "higher_timeframe_tilt_15m_60m": {
            "weights": {"1": 0.10, "5": 0.20, "15": 0.35, "60": 0.35},
        },
    }
    if ic_weights:
        variants["in_sample_ic_weighted"] = {
            "weights": ic_weights,
            "in_sample_only": True,
        }
    return variants


async def _fetch(conn, sql: str, params: Any = ()) -> list[dict[str, Any]]:
    async with conn.cursor() as cur:
        await cur.execute(sql, params)
        return list(await cur.fetchall())


async def load_episodes(conn, *, lineages: list[str] | None) -> list[dict]:
    return await _fetch(
        conn,
        """
        select
          tlo.position_episode_id::text as position_episode_id,
          tlo.agent_id::text as agent_id,
          a.lineage, a.generation, a.max_holding_minutes,
          tlo.symbol, tlo.opened_at, tlo.closed_at, tlo.holding_minutes,
          tlo.average_entry_price_usd, tlo.average_exit_price_usd,
          tlo.entry_cash_out_usd, tlo.net_trade_pnl_usd, tlo.net_return_pct,
          tlo.exchange_fee_usd, tlo.slippage_cost_usd,
          tlo.mfe_pct, tlo.mae_pct, tlo.path_data_available, tlo.exit_reason,
          tlo.entry_strategy_snapshot, tlo.entry_genome,
          coalesce(array_length(tlo.entry_trade_ids, 1), 0)
            as scale_in_entries,
          d.id::text as entry_decision_id,
          d.strategy_score as entry_strategy_score,
          d.confidence as entry_confidence,
          d.market_snapshot as entry_market_snapshot,
          r.approved as risk_approved, r.reason as risk_reason,
          r.requested_notional_usd, r.approved_notional_usd,
          r.stop_loss_price_usd, r.take_profit_price_usd,
          (select o.output from public.intelligence_outputs o
            where o.run_id = d.intelligence_run_id and o.role = 'news')
            as entry_news_output,
          (select o.output from public.intelligence_outputs o
            where o.run_id = d.intelligence_run_id and o.role = 'macro')
            as entry_macro_output,
          (select jsonb_object_agg(q.interval_minutes::text, jsonb_build_object(
                    'rsi_14', q.rsi_14, 'close_price', q.close_price,
                    'vwap_20', q.vwap_20, 'atr_14', q.atr_14,
                    'order_book_imbalance', q.order_book_imbalance,
                    'nearest_resistance', q.nearest_resistance,
                    'nearest_resistance_strength',
                      q.nearest_resistance_strength,
                    'nearest_resistance_distance_pct',
                      q.nearest_resistance_distance_pct))
             from public.quant_snapshots q
            where q.symbol = d.symbol
              and q.id = any(array(
                select jsonb_array_elements_text(
                  coalesce(d.strategy_snapshot->'runtime_decision_context'
                           ->'quant_snapshot_ids', '[]'::jsonb))::bigint)))
            as entry_raw_quant
        from public.trade_learning_outcomes tlo
        join public.agents a on a.id = tlo.agent_id
        left join public.agent_decisions d
          on d.id = tlo.entry_decision_ids[1]
        left join public.risk_evaluations r on r.decision_id = d.id
        where a.execution_mode = 'paper'
          and (%(lineages)s::text[] is null or a.lineage = any(%(lineages)s))
        order by tlo.opened_at
        """,
        {"lineages": lineages},
    )


async def load_decisions(
    conn,
    *,
    lineage: str,
    since: datetime | None,
    until: datetime | None,
    seed_only: bool,
) -> list[dict]:
    return await _fetch(
        conn,
        """
        select
          d.id::text as decision_id, d.agent_id::text as agent_id,
          a.lineage, a.generation, d.created_at, d.symbol, d.action,
          d.strategy_score,
          d.market_snapshot->>'price_usd' as price,
          d.strategy_snapshot->'timeframe_scores' as timeframe_scores,
          d.strategy_snapshot->'components' as components,
          d.strategy_snapshot->'score_contribution_available'
            as contribution_available,
          d.strategy_snapshot->>'decision_engine' as decision_engine,
          d.strategy_snapshot->>'score_formula_version'
            as score_formula_version,
          (d.strategy_snapshot->'higher_timeframe_entry_filter'->>'passed')
            ::boolean as htf_passed,
          coalesce((d.strategy_snapshot->>'critic_block_entry')::boolean,
                   false) as critic_block_entry,
          coalesce(d.strategy_snapshot->'deterministic_market_regime'
                     ->>'primary_regime',
                   d.strategy_snapshot->'deterministic_market_regime'
                     ->>'regime') as regime,
          coalesce(d.strategy_snapshot->'agent_genome', a.genome) as genome,
          (select jsonb_object_agg(q.interval_minutes::text, jsonb_build_object(
                    'order_book_imbalance', q.order_book_imbalance,
                    'close_price', q.close_price, 'atr_14', q.atr_14,
                    'nearest_resistance', q.nearest_resistance,
                    'nearest_resistance_strength',
                      q.nearest_resistance_strength,
                    'nearest_resistance_distance_pct',
                      q.nearest_resistance_distance_pct))
             from public.quant_snapshots q
            where q.symbol = d.symbol
              and q.id = any(array(
                select jsonb_array_elements_text(
                  coalesce(d.strategy_snapshot->'runtime_decision_context'
                           ->'quant_snapshot_ids', '[]'::jsonb))::bigint)))
            as raw_quant
        from public.agent_decisions d
        join public.agents a on a.id = d.agent_id
        where a.lineage = %(lineage)s
          and a.execution_mode = 'paper'
          and (not %(seed_only)s or a.generation = 0)
          and d.strategy_snapshot ? 'timeframe_scores'
          and not (d.strategy_snapshot ? 'forced_exit')
          and (%(since)s::timestamptz is null or d.created_at >= %(since)s)
          and (%(until)s::timestamptz is null or d.created_at < %(until)s)
        order by d.created_at
        """,
        {
            "lineage": lineage,
            "since": since,
            "until": until,
            "seed_only": seed_only,
        },
    )


async def load_candles(
    conn,
    *,
    exchange: str,
    symbol: str,
    start: datetime,
    end: datetime,
) -> list[Candle]:
    rows = await _fetch(
        conn,
        """
        select open_time, open, high, low, close
          from public.market_candles
         where exchange = %s and symbol = %s and interval_minutes = 1
           and open_time >= %s and open_time < %s
         order by open_time
        """,
        (exchange, symbol, start, end),
    )
    return [
        Candle(
            open_time=row["open_time"],
            open=Decimal(str(row["open"])),
            high=Decimal(str(row["high"])),
            low=Decimal(str(row["low"])),
            close=Decimal(str(row["close"])),
        )
        for row in rows
    ]


async def load_score_path(
    conn,
    *,
    agent_id: str,
    symbol: str,
    start: datetime,
    end: datetime,
) -> list[ScorePoint]:
    rows = await _fetch(
        conn,
        """
        select created_at, strategy_score,
               market_snapshot->>'price_usd' as price
          from public.agent_decisions
         where agent_id = %s and symbol = %s
           and created_at > %s and created_at <= %s
           and strategy_score is not null
           and market_snapshot ? 'price_usd'
           and not (strategy_snapshot ? 'forced_exit')
         order by created_at
        """,
        (agent_id, symbol, start, end),
    )
    return [
        ScorePoint(
            at=row["created_at"],
            price=Decimal(str(row["price"])),
            score=Decimal(str(row["strategy_score"])),
        )
        for row in rows
    ]


def _decision_input(row: dict[str, Any]) -> DecisionInput | None:
    if row.get("price") is None or not isinstance(
        row.get("timeframe_scores"), dict
    ):
        return None
    raw = row.get("raw_quant") or {}
    obi = {
        str(interval): float(item["order_book_imbalance"])
        for interval, item in raw.items()
        if isinstance(item, dict)
        and item.get("order_book_imbalance") is not None
    }
    return DecisionInput(
        at=row["created_at"],
        symbol=row["symbol"],
        price=Decimal(str(row["price"])),
        timeframe_scores={
            str(k): float(v) for k, v in row["timeframe_scores"].items()
        },
        components={
            key: float((row.get("components") or {}).get(key) or 0)
            for key in ("news", "macro")
        },
        order_book_imbalance_by_timeframe=obi or None,
        higher_timeframe_passed=row.get("htf_passed"),
        critic_block_entry=bool(row.get("critic_block_entry")),
        regime=row.get("regime"),
        quant_symbol_context=raw or None,
    )


async def _candles_for(
    conn,
    *,
    exchange: str,
    symbols: set[str],
    start: datetime,
    end: datetime,
) -> dict[str, list[Candle]]:
    return {
        symbol: await load_candles(
            conn, exchange=exchange, symbol=symbol, start=start, end=end
        )
        for symbol in sorted(symbols)
    }


def _gate_fn(settings, margin: str):
    config = {**DEFAULT_ECONOMIC_ENTRY_GATE, "safety_margin_pct": margin}

    def gate(item: DecisionInput) -> dict[str, Any]:
        return evaluate_economic_entry_gate(
            quant_symbol_context=item.quant_symbol_context,
            market_price=item.price,
            fee_bps=settings.paper_fee_bps,
            slippage_bps=settings.paper_slippage_bps,
            config=config,
        )

    return gate


async def run(args) -> dict[str, Any]:
    settings = get_settings()
    friction = Friction(
        fee_bps=Decimal(str(settings.paper_fee_bps)),
        slippage_bps=Decimal(str(settings.paper_slippage_bps)),
    )
    exchange = settings.market_data_provider.lower()
    sections = SECTIONS if args.section == "all" else (args.section,)
    since = (
        datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc)
        if args.since
        else None
    )
    until = (
        datetime.fromisoformat(args.until).replace(tzinfo=timezone.utc)
        if args.until
        else None
    )
    report: dict[str, Any] = {
        "version": DIAGNOSTICS_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "friction": {
            "paper_fee_bps": str(friction.fee_bps),
            "paper_slippage_bps": str(friction.slippage_bps),
        },
        "authority": {"paper": False, "risk_guard": False, "live": False},
        "evidence_status": "diagnostic_counterfactual_not_production_evidence",
    }
    conn = await AsyncConnection.connect(
        settings.database_url, row_factory=dict_row, autocommit=True
    )
    try:
        await conn.execute("set default_transaction_read_only = on")
        episodes: list[dict[str, Any]] | None = None
        if {"attribution", "exit-counterfactuals", "economic-gate"} & set(
            sections
        ):
            episodes = await load_episodes(conn, lineages=args.lineage)

        if "attribution" in sections:
            rows = [
                attribute_paper_episode(episode, friction=friction)
                for episode in episodes or []
            ]
            report["attribution"] = {
                "aggregate": aggregate_attributions(rows),
                "episodes": rows,
            }

        if "normalization" in sections:
            norm_rows: list[dict[str, Any]] = []
            for genome in SEED_AGENT_GENOMES:
                if args.lineage and genome["lineage"] not in args.lineage:
                    continue
                decisions = await load_decisions(
                    conn,
                    lineage=genome["lineage"],
                    since=since,
                    until=until,
                    seed_only=not args.include_children,
                )
                for row in decisions:
                    if row.get("decision_engine") not in {
                        "python_weighted_v2",
                        "legacy_ai_chief_v1",
                    }:
                        continue
                    norm_rows.append(
                        {
                            "lineage": row["lineage"],
                            "genome": row.get("genome") or genome,
                            "components": row.get("components") or {},
                            "contribution_available": row.get(
                                "contribution_available"
                            ),
                            "higher_timeframe_passed": row.get("htf_passed"),
                            "critic_block_entry": row.get(
                                "critic_block_entry"
                            ),
                            "python_chief": row.get("decision_engine")
                            == "python_weighted_v2",
                            "score_formula_version": row.get(
                                "score_formula_version"
                            ),
                        }
                    )
            report["normalization"] = compare_score_normalization(norm_rows)

        if {"momentum-ablation", "economic-gate"} & set(sections):
            rows = await load_decisions(
                conn,
                lineage="momentum-day",
                since=since,
                until=until,
                seed_only=True,
            )
            decisions = [
                item
                for item in (_decision_input(row) for row in rows)
                if item is not None
            ]
            genome = _seed("momentum-day")
            if decisions:
                start = min(item.at for item in decisions)
                end = max(item.at for item in decisions) + timedelta(
                    minutes=settings.day_max_hold_minutes + 5
                )
                candles = await _candles_for(
                    conn,
                    exchange=exchange,
                    symbols={item.symbol for item in decisions},
                    start=start,
                    end=end,
                )
            else:
                candles = {}
            if "momentum-ablation" in sections:
                ic = timeframe_information_coefficients(
                    decisions=decisions, candles_by_symbol=candles
                )
                variants = _momentum_variants(
                    ic_weighted_timeframe_weights(ic)
                )
                results: dict[str, Any] = {}
                for name, variant in variants.items():
                    replay = replay_weighted_genome(
                        decisions=decisions,
                        genome=genome,
                        timeframe_weights=variant["weights"],
                        candles_by_symbol=candles,
                        friction=friction,
                        max_hold_minutes=settings.day_max_hold_minutes,
                        exclude_order_book=bool(
                            variant.get("exclude_order_book")
                        ),
                    )
                    results[name] = {
                        "timeframe_weights": variant["weights"],
                        "exclude_order_book": bool(
                            variant.get("exclude_order_book")
                        ),
                        "in_sample_only": bool(variant.get("in_sample_only")),
                        **{k: v for k, v in replay.items() if k != "trades"},
                    }
                report["momentum_ablation"] = {
                    "decision_inputs": len(decisions),
                    "window": {
                        "start": decisions[0].at.isoformat()
                        if decisions
                        else None,
                        "end": decisions[-1].at.isoformat()
                        if decisions
                        else None,
                    },
                    "timeframe_rank_ic": ic,
                    "variants": results,
                    "notes": [
                        "Replay uses persisted per-minute decision inputs "
                        "(timeframe scores, News/Macro components) of the "
                        "generation-0 momentum-day agent.",
                        "No scale-ins; runtime PAPER can scale in.",
                        "Exit policy A (runtime-equivalent) on 1m candles.",
                    ],
                }
            if "economic-gate" in sections:
                gate_report: dict[str, Any] = {"replay": {}}
                baseline = replay_weighted_genome(
                    decisions=decisions,
                    genome=genome,
                    timeframe_weights=genome["timeframe_weights"],
                    candles_by_symbol=candles,
                    friction=friction,
                    max_hold_minutes=settings.day_max_hold_minutes,
                )
                gate_report["replay"]["no_gate"] = {
                    k: v for k, v in baseline.items() if k != "trades"
                }
                for margin in ECONOMIC_GATE_MARGINS:
                    gated = replay_weighted_genome(
                        decisions=decisions,
                        genome=genome,
                        timeframe_weights=genome["timeframe_weights"],
                        candles_by_symbol=candles,
                        friction=friction,
                        max_hold_minutes=settings.day_max_hold_minutes,
                        entry_gate=_gate_fn(settings, margin),
                    )
                    gate_report["replay"][f"margin_{margin}pct"] = {
                        k: v for k, v in gated.items() if k != "trades"
                    }
                actual: dict[str, list[dict[str, Any]]] = {}
                for episode in episodes or []:
                    raw = episode.get("entry_raw_quant") or {}
                    price = (episode.get("entry_market_snapshot") or {}).get(
                        "price_usd"
                    )
                    result = evaluate_economic_entry_gate(
                        quant_symbol_context=raw,
                        market_price=price,
                        fee_bps=settings.paper_fee_bps,
                        slippage_bps=settings.paper_slippage_bps,
                        config={
                            **DEFAULT_ECONOMIC_ENTRY_GATE,
                            "safety_margin_pct": "0.30",
                        },
                    )
                    key = (
                        "passed"
                        if result.get("passed")
                        else f"blocked:{result.get('reason')}"
                    )
                    actual.setdefault(
                        f"{episode['lineage']}|{key}", []
                    ).append(
                        {
                            "net_return_pct": float(episode["net_return_pct"]),
                            "mfe_pct": float(episode["mfe_pct"]),
                        }
                    )
                gate_report["actual_paper_entries_margin_0.30pct"] = {
                    key: {
                        "n": len(items),
                        "net_expectancy_pct": sum(
                            i["net_return_pct"] for i in items
                        ) / len(items),
                        "win_rate": sum(
                            1 for i in items if i["net_return_pct"] > 0
                        ) / len(items),
                        "mean_mfe_pct": sum(i["mfe_pct"] for i in items)
                        / len(items),
                    }
                    for key, items in sorted(actual.items())
                }
                report["economic_entry_gate"] = gate_report

        if "exit-counterfactuals" in sections:
            per_policy: dict[str, list[dict[str, Any]]] = {
                policy: [] for policy in EXIT_POLICIES
            }
            actual_rows: list[dict[str, Any]] = []
            replication: list[dict[str, Any]] = []
            by_lineage: dict[str, dict[str, list[dict[str, Any]]]] = {}
            for episode in episodes or []:
                genome = episode.get("entry_genome") or {}
                if not genome:
                    continue
                opened = episode["opened_at"]
                max_hold = int(episode.get("max_holding_minutes") or 1080)
                end = opened + timedelta(minutes=max_hold + 5)
                candles = await load_candles(
                    conn,
                    exchange=exchange,
                    symbol=episode["symbol"],
                    start=opened,
                    end=end,
                )
                path = await load_score_path(
                    conn,
                    agent_id=episode["agent_id"],
                    symbol=episode["symbol"],
                    start=opened,
                    end=end,
                )
                entry_fill = Decimal(str(episode["average_entry_price_usd"]))
                reference = Decimal(
                    str(
                        (episode.get("entry_market_snapshot") or {}).get(
                            "price_usd"
                        )
                        or entry_fill / (Decimal("1") + friction.slippage)
                    )
                )
                attributed = attribute_paper_episode(
                    episode, friction=friction
                )
                actual = {
                    "entry_at": opened.isoformat(),
                    "net_return_pct": attributed["net_return_pct"],
                    "gross_market_return_pct": attributed[
                        "gross_market_return_pct"
                    ],
                    "mfe_pct": attributed["mfe_pct"],
                    "mae_pct": attributed["mae_pct"],
                    "fee_drag_pct": attributed["fee_drag_pct"],
                    "slippage_drag_pct": attributed["slippage_drag_pct"],
                    "exit_reason": episode["exit_reason"],
                    "holding_minutes": episode["holding_minutes"],
                }
                actual_rows.append(actual)
                lineage_bucket = by_lineage.setdefault(
                    episode["lineage"], {"actual": []}
                )
                lineage_bucket["actual"].append(actual)
                for policy in EXIT_POLICIES:
                    trade = simulate_long_exit(
                        policy=policy,
                        entry_at=opened,
                        entry_reference_price=reference,
                        entry_fill_price=entry_fill,
                        candles=candles,
                        score_path=path,
                        stop_loss_pct=Decimal(
                            str(genome.get("stop_loss_pct") or "0.02")
                        ),
                        take_profit_rr=Decimal(
                            str(genome.get("take_profit_rr") or "2")
                        ),
                        max_hold_minutes=max_hold,
                        exit_threshold=Decimal(
                            str(genome.get("exit_threshold") or "0.30")
                        ),
                        friction=friction,
                    )
                    per_policy[policy].append(trade)
                    lineage_bucket.setdefault(policy, []).append(trade)
                    if policy == EXIT_POLICIES[0]:
                        replication.append(
                            {
                                "position_episode_id": episode[
                                    "position_episode_id"
                                ],
                                "actual_exit_reason": episode["exit_reason"],
                                "replayed_exit_reason": trade["exit_reason"],
                                "actual_net_return_pct": float(
                                    episode["net_return_pct"]
                                ),
                                "replayed_net_return_pct": trade[
                                    "net_return_pct"
                                ],
                            }
                        )
            report["exit_counterfactuals"] = {
                "actual": trade_metrics(actual_rows),
                "policies": {
                    policy: trade_metrics(trades)
                    for policy, trades in per_policy.items()
                },
                "by_lineage": {
                    lineage: {
                        key: trade_metrics(items)
                        for key, items in bucket.items()
                    }
                    for lineage, bucket in sorted(by_lineage.items())
                },
                "runtime_replication_check": {
                    "episodes": len(replication),
                    "exit_reason_matches": sum(
                        1
                        for row in replication
                        if _same_exit(
                            row["actual_exit_reason"],
                            row["replayed_exit_reason"],
                        )
                    ),
                    "mean_abs_net_return_diff_pct": (
                        sum(
                            abs(
                                row["actual_net_return_pct"]
                                - row["replayed_net_return_pct"]
                            )
                            for row in replication
                        )
                        / len(replication)
                        if replication
                        else None
                    ),
                    "rows": replication,
                },
                "notes": [
                    "Same actual entries (fill price/time) replayed on 1m "
                    "candles; candle-level stop/target with stop-first "
                    "intrabar ambiguity. Policy A is checked against actual "
                    "exits in runtime_replication_check before trusting B-D.",
                ],
            }
    finally:
        await conn.close()
    return report


def _same_exit(actual: str, replayed: str) -> bool:
    mapping = {
        "approved_exit": "score_exit",
        "stop_loss_exit": "stop_loss_exit",
        "take_profit_exit": "take_profit_exit",
        "maximum_holding_time_exit": "maximum_holding_time_exit",
    }
    return mapping.get(actual) == replayed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--section", choices=(*SECTIONS, "all"), default="all"
    )
    parser.add_argument("--lineage", action="append")
    parser.add_argument("--since", help="ISO date/time, UTC")
    parser.add_argument("--until", help="ISO date/time, UTC")
    parser.add_argument(
        "--include-children",
        action="store_true",
        help="normalization: include mutated child agents (default seeds)",
    )
    parser.add_argument("--output")
    args = parser.parse_args()
    report = asyncio.run(run(args))
    payload = json.dumps(report, indent=2, sort_keys=True, default=str)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(payload)
        print(f"wrote {args.output}")
    else:
        print(payload)


if __name__ == "__main__":
    main()
