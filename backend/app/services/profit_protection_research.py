from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

from app.services.scale_in_research import reconstruct_position_episodes

BPS = Decimal("10000")
ZERO = Decimal("0")
ONE = Decimal("1")


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        if value is None:
            return Decimal(default)
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal("0.00000001")), "f")


def _trade_rows(
    episode: dict[str, Any],
    side: str,
) -> list[dict[str, Any]]:
    target = side.lower()
    return [
        row
        for row in episode.get("trade_rows", [])
        if str(row.get("side") or "").lower() == target
    ]


def _entry_regime(buy: dict[str, Any]) -> str:
    snapshot = (
        buy.get("decision_strategy_snapshot")
        or buy.get("strategy_snapshot")
        or {}
    )
    if not isinstance(snapshot, dict):
        return "missing"
    regime = snapshot.get("deterministic_market_regime") or {}
    if not isinstance(regime, dict):
        return "missing"
    return str(
        regime.get("primary_regime")
        or regime.get("regime")
        or "missing"
    )


def _not_evaluable(
    *,
    episode: dict[str, Any],
    activation_pct: Decimal,
    trail_pct: Decimal,
    reason: str,
) -> dict[str, Any]:
    return {
        "parent_entry_trade_id": episode["parent_entry_trade_id"],
        "agent_id": episode["agent_id"],
        "symbol": episode["symbol"],
        "lineage": None,
        "entry_regime": "missing",
        "opened_at": episode["opened_at"].isoformat(),
        "closed_at": (
            episode["closed_at"].isoformat()
            if episode.get("closed_at") is not None
            else None
        ),
        "activation_pct": _metric(activation_pct),
        "trail_pct": _metric(trail_pct),
        "evaluation_status": "RULE_CANNOT_BE_RELIABLY_EVALUATED",
        "evaluation_reason": reason,
        "triggered": False,
        "trigger_at": None,
        "trigger_stop_price": None,
        "counterfactual_fill_price": None,
        "actual_net_pnl_usd": (
            _metric(_d(episode["actual_net_pnl_usd"]))
            if episode.get("actual_net_pnl_usd") is not None
            else None
        ),
        "counterfactual_net_pnl_usd": None,
        "improvement_usd": None,
        "candle_samples": 0,
    }


def _eligible_episode(
    episode: dict[str, Any],
) -> tuple[
    dict[str, Any] | None,
    dict[str, Any] | None,
    str | None,
]:
    if episode.get("status") != "closed":
        return None, None, "EPISODE_NOT_CLOSED"

    buys = _trade_rows(episode, "buy")
    sells = _trade_rows(episode, "sell")
    if len(buys) != 1:
        return (
            None,
            None,
            "MULTIPLE_ACTUAL_BUYS_NOT_COMPARABLE"
            if len(buys) > 1
            else "NO_ACTUAL_BUY",
        )
    if len(sells) != 1:
        return (
            None,
            None,
            "MULTIPLE_ACTUAL_SELLS_NOT_COMPARABLE"
            if len(sells) > 1
            else "NO_ACTUAL_SELL",
        )

    sell = sells[0]
    if str(sell.get("exit_reason") or "") != "approved_exit":
        return None, None, "EXIT_NOT_APPROVED_STRATEGY_EXIT"

    buy = buys[0]
    if (
        _d(buy.get("average_price")) <= ZERO
        or _d(buy.get("quantity")) <= ZERO
    ):
        return None, None, "INVALID_ENTRY_FILL"

    if episode.get("actual_net_pnl_usd") is None:
        return None, None, "ACTUAL_NET_PNL_MISSING"

    return buy, sell, None


def _find_trailing_exit(
    *,
    candles: Iterable[dict[str, Any]],
    opened_at: datetime,
    closed_at: datetime,
    entry_price: Decimal,
    activation_pct: Decimal,
    trail_pct: Decimal,
) -> tuple[dict[str, Any] | None, int]:
    prior_high: Decimal | None = None
    samples = 0

    ordered = sorted(candles, key=lambda row: _time(row["open_time"]))
    for candle in ordered:
        at = _time(candle["open_time"])
        if at < opened_at or at >= closed_at:
            continue

        samples += 1
        open_price = _d(candle.get("open"))
        high = _d(candle.get("high"))
        low = _d(candle.get("low"))
        if (
            open_price <= ZERO
            or high <= ZERO
            or low <= ZERO
        ):
            continue

        if (
            prior_high is not None
            and prior_high >= entry_price * (ONE + activation_pct)
        ):
            stop_price = prior_high * (ONE - trail_pct)
            if low <= stop_price:
                return (
                    {
                        "trigger_at": at,
                        "prior_high": prior_high,
                        "stop_price": stop_price,
                        "raw_fill_price": min(open_price, stop_price),
                    },
                    samples,
                )

        if prior_high is None or high > prior_high:
            prior_high = high

    return None, samples


def replay_profit_protection_episode(
    *,
    episode: dict[str, Any],
    candles: Iterable[dict[str, Any]],
    activation_pct: Decimal,
    trail_pct: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> dict[str, Any]:
    """Replay a prior-candle trailing stop against one closed PAPER episode."""

    buy, sell, reason = _eligible_episode(episode)
    if reason is not None or buy is None or sell is None:
        return _not_evaluable(
            episode=episode,
            activation_pct=activation_pct,
            trail_pct=trail_pct,
            reason=reason or "UNKNOWN_EPISODE_ERROR",
        )

    entry_price = _d(buy.get("average_price"))
    quantity = _d(buy.get("quantity"))
    buy_fee = _d(buy.get("exchange_fee_usd"))
    actual_net_pnl = _d(episode.get("actual_net_pnl_usd"))
    opened_at = episode["opened_at"]
    closed_at = episode.get("closed_at")
    if closed_at is None:
        return _not_evaluable(
            episode=episode,
            activation_pct=activation_pct,
            trail_pct=trail_pct,
            reason="CLOSED_AT_MISSING",
        )

    trigger, samples = _find_trailing_exit(
        candles=list(candles),
        opened_at=opened_at,
        closed_at=closed_at,
        entry_price=entry_price,
        activation_pct=activation_pct,
        trail_pct=trail_pct,
    )
    if samples == 0:
        return _not_evaluable(
            episode=episode,
            activation_pct=activation_pct,
            trail_pct=trail_pct,
            reason="MISSING_1M_CANDLE_COVERAGE",
        )

    lineage = str(
        buy.get("lineage")
        or sell.get("lineage")
        or "unknown"
    )
    entry_regime = _entry_regime(buy)

    counterfactual_net_pnl = actual_net_pnl
    fill_price: Decimal | None = None
    trigger_at: datetime | None = None
    stop_price: Decimal | None = None

    if trigger is not None:
        slippage_ratio = max(ZERO, slippage_bps) / BPS
        fee_ratio = max(ZERO, fee_bps) / BPS
        raw_fill = _d(trigger["raw_fill_price"])
        fill_price = raw_fill * (ONE - slippage_ratio)
        sell_fee = fill_price * quantity * fee_ratio
        counterfactual_net_pnl = (
            (fill_price * quantity)
            - sell_fee
            - (entry_price * quantity)
            - buy_fee
        )
        trigger_at = _time(trigger["trigger_at"])
        stop_price = _d(trigger["stop_price"])

    return {
        "parent_entry_trade_id": episode["parent_entry_trade_id"],
        "agent_id": episode["agent_id"],
        "symbol": episode["symbol"],
        "lineage": lineage,
        "entry_regime": entry_regime,
        "opened_at": opened_at.isoformat(),
        "closed_at": closed_at.isoformat(),
        "activation_pct": _metric(activation_pct),
        "trail_pct": _metric(trail_pct),
        "evaluation_status": "RULE_TESTED",
        "evaluation_reason": None,
        "triggered": trigger is not None,
        "trigger_at": (
            trigger_at.isoformat()
            if trigger_at is not None
            else None
        ),
        "trigger_stop_price": _metric(stop_price),
        "counterfactual_fill_price": _metric(fill_price),
        "actual_net_pnl_usd": _metric(actual_net_pnl),
        "counterfactual_net_pnl_usd": _metric(
            counterfactual_net_pnl
        ),
        "improvement_usd": _metric(
            counterfactual_net_pnl - actual_net_pnl
        ),
        "candle_samples": samples,
    }


def _group_summary(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    items = list(rows)
    actual = [
        _d(row["actual_net_pnl_usd"])
        for row in items
        if row.get("actual_net_pnl_usd") is not None
    ]
    counterfactual = [
        _d(row["counterfactual_net_pnl_usd"])
        for row in items
        if row.get("counterfactual_net_pnl_usd") is not None
    ]
    actual_total = sum(actual, ZERO)
    counterfactual_total = sum(counterfactual, ZERO)
    return {
        "episodes": len(items),
        "triggered": sum(
            1 for row in items if row.get("triggered")
        ),
        "actual_net_pnl_usd": _metric(actual_total),
        "counterfactual_net_pnl_usd": _metric(counterfactual_total),
        "improvement_usd": _metric(
            counterfactual_total - actual_total
        ),
        "improved": sum(
            1
            for row in items
            if _d(row.get("improvement_usd")) > ZERO
        ),
        "worsened": sum(
            1
            for row in items
            if _d(row.get("improvement_usd")) < ZERO
        ),
        "unchanged": sum(
            1
            for row in items
            if _d(row.get("improvement_usd")) == ZERO
        ),
        "actual_winners": sum(
            1
            for row in items
            if _d(row.get("actual_net_pnl_usd")) > ZERO
        ),
        "actual_losers": sum(
            1
            for row in items
            if _d(row.get("actual_net_pnl_usd")) < ZERO
        ),
    }


def _split_time_halves(
    rows: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    ordered = sorted(
        rows,
        key=lambda row: (
            _time(row["opened_at"]),
            str(row["parent_entry_trade_id"]),
        ),
    )
    midpoint = (len(ordered) + 1) // 2
    return {
        "early_half": ordered[:midpoint],
        "late_half": ordered[midpoint:],
    }


def _summaries_by(
    rows: list[dict[str, Any]],
    key: str,
) -> dict[str, Any]:
    values: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        name = str(row.get(key) or "missing")
        values.setdefault(name, []).append(row)
    return {
        name: _group_summary(group)
        for name, group in sorted(values.items())
    }


def summarize_profit_protection_variant(
    rows: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    items = list(rows)
    evaluable = [
        row
        for row in items
        if row.get("evaluation_status") == "RULE_TESTED"
    ]
    excluded = [
        row
        for row in items
        if row.get("evaluation_status") != "RULE_TESTED"
    ]
    reasons = Counter(
        str(row.get("evaluation_reason"))
        for row in excluded
    )

    overall = _group_summary(evaluable)
    halves = _split_time_halves(evaluable)
    temporal = {
        name: _group_summary(group)
        for name, group in halves.items()
    }

    symbols = _summaries_by(evaluable, "symbol")
    triggered_symbols = sum(
        1
        for value in symbols.values()
        if value["triggered"] > 0
    )
    actual_winners = overall["actual_winners"]
    actual_losers = overall["actual_losers"]
    improvement = _d(overall["improvement_usd"])

    if not evaluable:
        status = "RULE_CANNOT_BE_RELIABLY_EVALUATED"
        status_reason = "NO_EVALUABLE_EPISODES"
    elif overall["triggered"] == 0:
        status = "RULE_CANNOT_BE_RELIABLY_EVALUATED"
        status_reason = "NO_TRIGGERED_EPISODES"
    elif actual_winners == 0 or actual_losers == 0:
        status = "RULE_CANNOT_BE_RELIABLY_EVALUATED"
        status_reason = "MISSING_WINNER_OR_LOSER_COHORT"
    elif (
        temporal["early_half"]["triggered"] == 0
        or temporal["late_half"]["triggered"] == 0
    ):
        status = "RULE_CANNOT_BE_RELIABLY_EVALUATED"
        status_reason = "MISSING_TEMPORAL_TRIGGER_REPLICATION"
    elif len(symbols) > 1 and triggered_symbols < 2:
        status = "RULE_CANNOT_BE_RELIABLY_EVALUATED"
        status_reason = "MISSING_CROSS_SYMBOL_TRIGGER_REPLICATION"
    elif (
        improvement > ZERO
        and _d(temporal["early_half"]["improvement_usd"]) >= ZERO
        and _d(temporal["late_half"]["improvement_usd"]) >= ZERO
    ):
        status = "RULE_TESTED_BENEFICIAL"
        status_reason = None
    else:
        status = "RULE_TESTED_NOT_BENEFICIAL"
        status_reason = None

    return {
        "evaluation_status": status,
        "evaluation_reason": status_reason,
        "episodes_total": len(items),
        "episodes_evaluable": len(evaluable),
        "episodes_not_evaluable": len(excluded),
        "not_evaluable_reasons": dict(sorted(reasons.items())),
        **overall,
        "by_symbol": symbols,
        "by_lineage": _summaries_by(evaluable, "lineage"),
        "by_entry_regime": _summaries_by(
            evaluable,
            "entry_regime",
        ),
        "temporal_halves": temporal,
    }


def run_profit_protection_grid(
    *,
    episodes: Iterable[dict[str, Any]],
    candles_by_symbol: dict[str, list[dict[str, Any]]],
    activation_pcts: Iterable[Decimal],
    trail_pcts: Iterable[Decimal],
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> dict[str, Any]:
    population = list(episodes)
    variants: dict[str, Any] = {}

    for activation_pct in activation_pcts:
        for trail_pct in trail_pcts:
            rows = [
                replay_profit_protection_episode(
                    episode=episode,
                    candles=candles_by_symbol.get(
                        str(episode["symbol"]),
                        [],
                    ),
                    activation_pct=activation_pct,
                    trail_pct=trail_pct,
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                )
                for episode in population
            ]
            key = (
                "activation_"
                f"{format(activation_pct * Decimal('100'), 'f')}"
                "pct__trail_"
                f"{format(trail_pct * Decimal('100'), 'f')}"
                "pct"
            )
            variants[key] = {
                "activation_pct": _metric(activation_pct),
                "trail_pct": _metric(trail_pct),
                "summary": summarize_profit_protection_variant(
                    rows
                ),
                "episodes": rows,
            }

    return {
        "scope": "closed_paper_strategy_exit_position_episodes",
        "evidence_unit": "position_episode",
        "intrabar_policy": (
            "activation_and_trailing_level_use_prior_closed_"
            "1m_candles_only"
        ),
        "gap_policy": "stop_fill_uses_worse_of_stop_or_candle_open",
        "variants": variants,
    }


__all__ = [
    "reconstruct_position_episodes",
    "replay_profit_protection_episode",
    "run_profit_protection_grid",
    "summarize_profit_protection_variant",
]
