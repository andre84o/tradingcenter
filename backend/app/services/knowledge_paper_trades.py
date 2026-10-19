from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.knowledge_bank import (
    OBSERVED,
    canonical_fingerprint,
)


PROJECTOR_NAME = "paper-trade-forward"
PROJECTOR_VERSION = "v5-trade-pnl-ex-ai"
COST_DRAG_ATTRIBUTION_VERSION = "cost-drag-attribution-v1"
SOURCE_KIND = "paper_trade_snapshot"


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.00000001")))


def _mean(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, Decimal("0")) / Decimal(len(values))


def _regime_labels(
    row: dict[str, Any],
) -> tuple[str, str, list[str]]:
    regime = row.get("entry_market_regime")
    regime = regime if isinstance(regime, dict) else {}
    trend = str(
        regime.get("trend_regime")
        or regime.get("primary_regime")
        or "unknown"
    ).strip().lower() or "unknown"
    volatility = str(
        regime.get("volatility_state")
        or regime.get("volatility_regime")
        or "unknown"
    ).strip().lower() or "unknown"
    scope: list[str] = []
    if trend != "unknown":
        scope.append(f"trend:{trend}")
    if volatility != "unknown":
        scope.append(f"volatility:{volatility}")
    return trend, volatility, scope


def _timeframes(rows: list[dict[str, Any]]) -> list[str]:
    minutes: set[int] = set()
    try:
        from app.services.strategy_registry import (
            required_timeframes_for_genome,
        )
    except Exception:
        return []

    for row in rows:
        genome = row.get("entry_genome")
        if not isinstance(genome, dict) or not genome:
            continue
        try:
            minutes.update(
                int(value)
                for value in required_timeframes_for_genome(
                    genome
                )
                if int(value) > 0
            )
        except (KeyError, TypeError, ValueError):
            continue

    return [f"{value}m" for value in sorted(minutes)]


def _stable_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        key: row.get(key)
        for key in (
            "id",
            "closing_trade_id",
            "agent_id",
            "lineage",
            "symbol",
            "opened_at",
            "closed_at",
            "holding_minutes",
            "net_trade_pnl_usd",
            "net_return_pct",
            "raw_return_pct",
            "benchmark_return_pct",
            "excess_return_pct",
            "return_attribution_available",
            "return_attribution_version",
            "cost_drag_attribution_available",
            "cost_drag_attribution_version",
            "market_reference_return_pct",
            "slippage_drag_pct",
            "fee_drag_pct",
            "ai_drag_pct",
            "economic_return_pct",
            "total_friction_pct",
            "exchange_fee_usd",
            "slippage_cost_usd",
            "mfe_pct",
            "mae_pct",
            "outcome",
            "entry_market_regime",
            "entry_genome",
            "entry_strategy_version_id",
            "entry_strategy_version",
            "entry_genome_fingerprint",
            "exit_reason",
            "entry_ai_cost_usd",
            "ai_cost_scope",
            "economic_pnl_after_entry_ai_cost_usd",
            "lifecycle_r",
            "lifecycle_metric_version",
            "lifecycle_evidence_reliable",
            "lifecycle_evidence_block_reason",
        )
    }


def paper_trade_source_fingerprint(
    rows: list[dict[str, Any]],
) -> str:
    return canonical_fingerprint(
        [
            _stable_row(dict(row))
            for row in rows
        ]
    )


def projection_run_key(
    *,
    source_id: str,
    source_fingerprint: str,
) -> str:
    return canonical_fingerprint(
        {
            "projector_name": PROJECTOR_NAME,
            "projector_version": PROJECTOR_VERSION,
            "source_kind": SOURCE_KIND,
            "source_id": source_id,
            "source_fingerprint": source_fingerprint,
        }
    )


def _performance_metrics(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    outcomes = [
        str(row.get("outcome") or "").strip().lower()
        for row in rows
    ]
    wins = sum(1 for value in outcomes if value == "win")
    losses = sum(1 for value in outcomes if value == "loss")
    flats = sum(1 for value in outcomes if value == "flat")
    completed = wins + losses + flats

    net_returns = [
        value
        for row in rows
        if (
            value := _decimal(row.get("net_return_pct"))
        )
        is not None
    ]
    net_pnls = [
        value
        for row in rows
        if (
            value := _decimal(row.get("net_trade_pnl_usd"))
        )
        is not None
    ]
    attributed_rows = [
        row
        for row in rows
        if bool(row.get("return_attribution_available"))
    ]
    raw_returns = [
        value
        for row in attributed_rows
        if (
            value := _decimal(row.get("raw_return_pct"))
        )
        is not None
    ]
    benchmark_returns = [
        value
        for row in attributed_rows
        if (
            value := _decimal(row.get("benchmark_return_pct"))
        )
        is not None
    ]
    excess_returns = [
        value
        for row in attributed_rows
        if (
            value := _decimal(row.get("excess_return_pct"))
        )
        is not None
    ]
    cost_attributed_rows = [
        row
        for row in rows
        if bool(row.get("cost_drag_attribution_available"))
        and (
            row.get("cost_drag_attribution_version")
            == COST_DRAG_ATTRIBUTION_VERSION
        )
    ]
    market_reference_returns = [
        value
        for row in cost_attributed_rows
        if (
            value := _decimal(
                row.get("market_reference_return_pct")
            )
        )
        is not None
    ]
    slippage_drags = [
        value
        for row in cost_attributed_rows
        if (
            value := _decimal(row.get("slippage_drag_pct"))
        )
        is not None
    ]
    fee_drags = [
        value
        for row in cost_attributed_rows
        if (
            value := _decimal(row.get("fee_drag_pct"))
        )
        is not None
    ]
    ai_drags = [
        value
        for row in cost_attributed_rows
        if (
            value := _decimal(row.get("ai_drag_pct"))
        )
        is not None
    ]
    economic_returns = [
        value
        for row in cost_attributed_rows
        if (
            value := _decimal(row.get("economic_return_pct"))
        )
        is not None
    ]
    total_frictions = [
        value
        for row in cost_attributed_rows
        if (
            value := _decimal(row.get("total_friction_pct"))
        )
        is not None
    ]
    economic_pnls = [
        value
        for row in rows
        if (
            value := _decimal(
                row.get(
                    "economic_pnl_after_entry_ai_cost_usd"
                )
            )
        )
        is not None
    ]
    fees = [
        value
        for row in rows
        if (
            value := _decimal(row.get("exchange_fee_usd"))
        )
        is not None
    ]
    slippage = [
        value
        for row in rows
        if (
            value := _decimal(row.get("slippage_cost_usd"))
        )
        is not None
    ]
    ai_costs = [
        value
        for row in rows
        if (
            value := _decimal(row.get("entry_ai_cost_usd"))
        )
        is not None
    ]
    mfes = [
        value
        for row in rows
        if (
            value := _decimal(row.get("mfe_pct"))
        )
        is not None
    ]
    maes = [
        value
        for row in rows
        if (
            value := _decimal(row.get("mae_pct"))
        )
        is not None
    ]
    reliable_r = [
        value
        for row in rows
        if bool(row.get("lifecycle_evidence_reliable"))
        and (
            value := _decimal(row.get("lifecycle_r"))
        )
        is not None
    ]

    return {
        "trade_count": len(rows),
        "wins": wins,
        "losses": losses,
        "flats": flats,
        "win_rate_pct": (
            _metric(
                Decimal(wins)
                / Decimal(completed)
                * Decimal("100")
            )
            if completed > 0
            else None
        ),
        "total_net_trade_pnl_usd": _metric(
            sum(net_pnls, Decimal("0"))
        ),
        "total_economic_pnl_after_entry_ai_cost_usd": (
            _metric(sum(economic_pnls, Decimal("0")))
        ),
        "mean_net_return_pct": _metric(_mean(net_returns)),
        "return_attribution_count": len(attributed_rows),
        "return_attribution_coverage_pct": (
            _metric(
                Decimal(len(attributed_rows))
                / Decimal(len(rows))
                * Decimal("100")
            )
            if rows
            else None
        ),
        "mean_raw_return_pct": _metric(_mean(raw_returns)),
        "mean_benchmark_return_pct": _metric(
            _mean(benchmark_returns)
        ),
        "mean_excess_return_pct": _metric(
            _mean(excess_returns)
        ),
        "positive_excess_rate_pct": (
            _metric(
                Decimal(
                    sum(
                        1
                        for value in excess_returns
                        if value > 0
                    )
                )
                / Decimal(len(excess_returns))
                * Decimal("100")
            )
            if excess_returns
            else None
        ),
        "cost_drag_attribution_version": COST_DRAG_ATTRIBUTION_VERSION,
        "cost_drag_attribution_count": len(cost_attributed_rows),
        "cost_drag_attribution_coverage_pct": (
            _metric(
                Decimal(len(cost_attributed_rows))
                / Decimal(len(rows))
                * Decimal("100")
            )
            if rows
            else None
        ),
        "mean_market_reference_return_pct": _metric(
            _mean(market_reference_returns)
        ),
        "mean_slippage_drag_pct": _metric(_mean(slippage_drags)),
        "mean_fee_drag_pct": _metric(_mean(fee_drags)),
        "mean_ai_drag_pct": _metric(_mean(ai_drags)),
        "mean_economic_return_pct": _metric(
            _mean(economic_returns)
        ),
        "mean_total_friction_pct": _metric(
            _mean(total_frictions)
        ),
        "mean_mfe_pct": _metric(_mean(mfes)),
        "mean_mae_pct": _metric(_mean(maes)),
        "total_exchange_fee_usd": _metric(
            sum(fees, Decimal("0"))
        ),
        "total_slippage_cost_usd": _metric(
            sum(slippage, Decimal("0"))
        ),
        "total_entry_ai_cost_usd": _metric(
            sum(ai_costs, Decimal("0"))
        ),
        "reliable_lifecycle_r_count": len(reliable_r),
        "mean_lifecycle_r": _metric(_mean(reliable_r)),
    }


def _effect_direction(
    rows: list[dict[str, Any]],
) -> str:
    # Strategy knowledge follows exchange-cost-adjusted trade P&L;
    # platform AI expense remains a separate accounting metric.
    values = [
        value
        for row in rows
        if (value := _decimal(row.get("net_trade_pnl_usd")))
        is not None
    ]
    if not values:
        return "unknown"
    total = sum(values, Decimal("0"))
    if total > 0:
        return "positive"
    if total < 0:
        return "negative"
    return "neutral"


def _strategy_identity(row: dict[str, Any]) -> dict[str, str | None]:
    strategy_version_id = str(
        row.get("entry_strategy_version_id") or ""
    ).strip() or None
    strategy_version = str(
        row.get("entry_strategy_version") or ""
    ).strip() or None
    genome_fingerprint = str(
        row.get("entry_genome_fingerprint") or ""
    ).strip() or None

    if strategy_version_id is not None:
        key = f"strategy-version:{strategy_version_id}"
        scope_version = (
            strategy_version
            or f"strategy-version-id:{strategy_version_id}"
        )
        kind = "strategy_version"
    elif genome_fingerprint is not None:
        key = f"genome:{genome_fingerprint}"
        scope_version = key
        kind = "genome"
    else:
        key = "legacy"
        scope_version = "legacy"
        kind = "legacy"

    return {
        "key": key,
        "kind": kind,
        "strategy_version_id": strategy_version_id,
        "strategy_version": strategy_version,
        "genome_fingerprint": genome_fingerprint,
        "scope_version": scope_version,
    }


def _base_item(
    *,
    lineage: str,
    symbol: str,
    source_id: str,
    source_fingerprint: str,
    rows: list[dict[str, Any]],
    subject_key: str,
    knowledge_type: str,
    claim: dict[str, Any],
    regime_scope: list[str],
    strategy_identity: dict[str, str | None],
) -> dict[str, Any]:
    metrics = _performance_metrics(rows)
    timeframes = _timeframes(rows)
    subject = {
        "kind": "paper_strategy_lineage",
        "lineage": lineage,
        "symbol": symbol,
        "strategy_identity_key": strategy_identity["key"],
        "genome_fingerprint": strategy_identity[
            "genome_fingerprint"
        ],
    }
    scope = {
        "symbols": [symbol],
        "timeframes": timeframes,
        "regimes": regime_scope,
        "lineage": lineage,
        "strategy_version": strategy_identity["scope_version"],
    }
    claim_fingerprint = canonical_fingerprint(
        {
            "subject": subject,
            "claim": claim,
            "scope": scope,
        }
    )
    starts = [
        row.get("opened_at")
        for row in rows
        if row.get("opened_at") is not None
    ]
    ends = [
        row.get("closed_at")
        for row in rows
        if row.get("closed_at") is not None
    ]

    return {
        "knowledge_type": knowledge_type,
        "subject_key": subject_key,
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": [symbol],
        "timeframe_scope": timeframes,
        "regime_scope": regime_scope,
        "lineage": lineage,
        "strategy_version": strategy_identity["scope_version"],
        "strategy_version_id": strategy_identity[
            "strategy_version_id"
        ],
        "evidence_state": OBSERVED,
        "evidence_type": "paper_forward",
        "effect_direction": _effect_direction(rows),
        "evidence_quality": "unknown",
        "sample_size": metrics["trade_count"],
        "metrics": metrics,
        "evidence_period_start": (
            min(starts, key=str) if starts else None
        ),
        "evidence_period_end": (
            max(ends, key=str) if ends else None
        ),
        "source_kind": SOURCE_KIND,
        "source_id": source_id,
        "source_fingerprint": source_fingerprint,
        "claim_fingerprint": claim_fingerprint,
        "projector_name": PROJECTOR_NAME,
        "projector_version": PROJECTOR_VERSION,
        "provenance": {
            "source_table": "trade_learning_outcomes",
            "raw_trade_rows_duplicated": False,
            "strategy_identity": strategy_identity,
            "outcome_ids": [
                str(row.get("id") or "")
                for row in rows
            ],
            "closing_trade_ids": [
                str(row.get("closing_trade_id") or "")
                for row in rows
            ],
            "descriptive_only": True,
            "execution_authority": False,
        },
    }


def build_paper_trade_items(
    *,
    lineage: str,
    symbol: str,
    rows: list[dict[str, Any]],
) -> tuple[str, str, str, list[dict[str, Any]]]:
    lineage = str(lineage or "").strip()
    symbol = str(symbol or "").strip()
    if not lineage or not symbol:
        raise ValueError("PAPER trade lineage and symbol are required")
    if not rows:
        raise ValueError(
            "PAPER trade knowledge requires at least one outcome"
        )

    ordered = sorted(
        [dict(row) for row in rows],
        key=lambda row: (
            str(row.get("closed_at") or ""),
            str(row.get("id") or ""),
        ),
    )
    for row in ordered:
        if str(row.get("lineage") or "").strip() != lineage:
            raise ValueError("PAPER trade lineage mismatch")
        if str(row.get("symbol") or "").strip() != symbol:
            raise ValueError("PAPER trade symbol mismatch")

    source_id = f"paper-trades:{lineage}:{symbol}"
    source_fingerprint = paper_trade_source_fingerprint(ordered)
    run_key = projection_run_key(
        source_id=source_id,
        source_fingerprint=source_fingerprint,
    )

    identity_groups: dict[str, list[dict[str, Any]]] = {}
    for row in ordered:
        identity = _strategy_identity(row)
        identity_groups.setdefault(
            str(identity["key"]),
            [],
        ).append(row)

    items: list[dict[str, Any]] = []
    for identity_key, identity_rows in sorted(
        identity_groups.items()
    ):
        strategy_identity = _strategy_identity(identity_rows[0])
        for row in identity_rows[1:]:
            candidate_identity = _strategy_identity(row)
            if (
                candidate_identity["key"] != identity_key
                or candidate_identity["strategy_version_id"]
                != strategy_identity["strategy_version_id"]
                or candidate_identity["genome_fingerprint"]
                != strategy_identity["genome_fingerprint"]
            ):
                raise ValueError(
                    "PAPER trade strategy identity grouping mismatch"
                )

        items.append(
            _base_item(
                lineage=lineage,
                symbol=symbol,
                source_id=source_id,
                source_fingerprint=source_fingerprint,
                rows=identity_rows,
                subject_key=(
                    f"paper_trade_summary:{lineage}:{symbol}:"
                    f"{identity_key}"
                ),
                knowledge_type="PAPER_TRADE_FORWARD_SUMMARY",
                claim={
                    "predicate": "paper_trade_forward_performance",
                    "scope_kind": "aggregate",
                    "strategy_identity_key": identity_key,
                    "descriptive_only": True,
                },
                regime_scope=[],
                strategy_identity=strategy_identity,
            )
        )

        regime_groups: dict[
            tuple[str, str],
            tuple[list[str], list[dict[str, Any]]],
        ] = {}
        for row in identity_rows:
            trend, volatility, regime_scope = _regime_labels(row)
            if not regime_scope:
                continue
            key = (trend, volatility)
            if key not in regime_groups:
                regime_groups[key] = (regime_scope, [])
            regime_groups[key][1].append(row)

        for (trend, volatility), (
            regime_scope,
            regime_rows,
        ) in sorted(regime_groups.items()):
            regime_key = "|".join(regime_scope)
            items.append(
                _base_item(
                    lineage=lineage,
                    symbol=symbol,
                    source_id=source_id,
                    source_fingerprint=source_fingerprint,
                    rows=regime_rows,
                    subject_key=(
                        f"paper_trade_regime:{lineage}:{symbol}:"
                        f"{identity_key}:{regime_key}"
                    ),
                    knowledge_type=(
                        "PAPER_TRADE_REGIME_FORWARD_SUMMARY"
                    ),
                    claim={
                        "predicate": (
                            "paper_trade_regime_forward_performance"
                        ),
                        "scope_kind": "regime",
                        "trend_regime": trend,
                        "volatility_regime": volatility,
                        "strategy_identity_key": identity_key,
                        "descriptive_only": True,
                    },
                    regime_scope=regime_scope,
                    strategy_identity=strategy_identity,
                )
            )

    return source_id, source_fingerprint, run_key, items

