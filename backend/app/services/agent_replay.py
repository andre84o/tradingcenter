from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.loss_path_analyzer import (
    estimate_break_even_mfe_pct,
)


REPLAY_CHART_VERSION = "agent-replay-chart-v1"
RESEARCH_TAKE_PROFIT_VARIANT = "take_profit:t1.50"
RESEARCH_TAKE_PROFIT_MULTIPLIER = Decimal("1.50")
ZERO = Decimal("0")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")


def _d(value: Any) -> Decimal | None:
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


def _time(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _json_price(value: Any) -> str | None:
    return _metric(_d(value))


def _primary_regime(episode: dict[str, Any]) -> str | None:
    regime = episode.get("entry_market_regime")
    if not isinstance(regime, dict):
        return None
    value = regime.get("primary_regime") or regime.get("regime")
    return str(value) if value else None


def _entry_quant_context(
    episode: dict[str, Any],
) -> dict[str, Any]:
    raw = episode.get("entry_quant_context")
    if not isinstance(raw, dict):
        return {}
    symbol = str(episode.get("symbol") or "")
    scoped = raw.get(symbol)
    return scoped if isinstance(scoped, dict) else {}


def _structure_levels(
    episode: dict[str, Any],
) -> list[dict[str, Any]]:
    quant = _entry_quant_context(episode)
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    for timeframe in ("15", "60", "240", "1440"):
        snapshot = quant.get(timeframe)
        if not isinstance(snapshot, dict):
            continue
        for kind, field, strength_field, distance_field in (
            (
                "support",
                "nearest_support",
                "nearest_support_strength",
                "nearest_support_distance_pct",
            ),
            (
                "resistance",
                "nearest_resistance",
                "nearest_resistance_strength",
                "nearest_resistance_distance_pct",
            ),
        ):
            price = _d(snapshot.get(field))
            if price is None or price <= ZERO:
                continue
            price_string = _metric(price)
            assert price_string is not None
            key = (kind, price_string)
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "kind": kind,
                    "timeframe_minutes": int(timeframe),
                    "price_usd": price_string,
                    "strength": _json_price(
                        snapshot.get(strength_field)
                    ),
                    "distance_pct": _json_price(
                        snapshot.get(distance_field)
                    ),
                }
            )
    return rows


def _research_take_profit(
    *,
    episode: dict[str, Any],
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> dict[str, Any] | None:
    entry_fill = _d(episode.get("average_entry_price_usd"))
    if entry_fill is None or entry_fill <= ZERO:
        return None

    break_even = estimate_break_even_mfe_pct(
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
    )
    target_return = (
        break_even * RESEARCH_TAKE_PROFIT_MULTIPLIER
    )
    target_price = entry_fill * (
        ONE + target_return / ONE_HUNDRED
    )
    return {
        "variant_id": RESEARCH_TAKE_PROFIT_VARIANT,
        "research_only": True,
        "break_even_mfe_pct": _metric(break_even),
        "target_multiplier": str(
            RESEARCH_TAKE_PROFIT_MULTIPLIER
        ),
        "target_return_pct": _metric(target_return),
        "target_price_usd": _metric(target_price),
        "semantics": (
            "entry-fill return target from frozen PAPER fee/slippage; "
            "not the agent's production take-profit"
        ),
    }


def _candle_rows(
    candles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for candle in candles:
        opened = _time(candle.get("open_time"))
        if opened is None:
            continue
        values = {
            key: _json_price(candle.get(key))
            for key in ("open", "high", "low", "close")
        }
        if any(value is None for value in values.values()):
            continue
        result.append(
            {
                "time": opened.isoformat(),
                **values,
                "volume_base": _json_price(
                    candle.get("volume_base")
                ),
                "trade_count": int(
                    candle.get("trade_count") or 0
                ),
                "source": candle.get("source_kind"),
            }
        )
    return result


def _decision_rows(
    decisions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in decisions:
        snapshot = row.get("strategy_snapshot")
        if not isinstance(snapshot, dict):
            snapshot = {}
        regime = snapshot.get("deterministic_market_regime")
        if not isinstance(regime, dict):
            regime = {}
        market_snapshot = row.get("market_snapshot")
        if not isinstance(market_snapshot, dict):
            market_snapshot = {}
        action = str(row.get("action") or "").lower()
        executed_side = str(
            row.get("executed_side") or action
        ).lower()
        execution_price = _d(
            row.get("execution_price_usd")
        )
        execution_quantity = _d(
            row.get("execution_quantity")
        )
        execution_slippage = _d(
            row.get("execution_slippage_cost_usd")
        )
        reference_price: Decimal | None = None
        reference_side: str | None = None
        if (
            execution_price is not None
            and execution_quantity is not None
            and execution_quantity > ZERO
            and execution_slippage is not None
        ):
            per_unit_slippage = (
                execution_slippage / execution_quantity
            )
            if executed_side == "buy":
                reference_price = (
                    execution_price - per_unit_slippage
                )
                ask_price = _d(
                    market_snapshot.get("ask_price_usd")
                )
                reference_side = (
                    "ask"
                    if ask_price is not None
                    and _metric(reference_price)
                    == _metric(ask_price)
                    else "market"
                )
            elif executed_side in {"sell", "close"}:
                reference_price = (
                    execution_price + per_unit_slippage
                )
                bid_price = _d(
                    market_snapshot.get("bid_price_usd")
                )
                reference_side = (
                    "bid"
                    if bid_price is not None
                    and _metric(reference_price)
                    == _metric(bid_price)
                    else "market"
                )
        result.append(
            {
                "id": str(row.get("id") or ""),
                "agent_id": str(row.get("agent_id") or ""),
                "lineage": row.get("lineage"),
                "generation": row.get("generation"),
                "time": (
                    _time(row.get("created_at")).isoformat()
                    if _time(row.get("created_at"))
                    else None
                ),
                "action": action,
                "confidence": _json_price(
                    row.get("confidence")
                ),
                "strategy_score": _json_price(
                    row.get("strategy_score")
                ),
                "rationale": row.get("rationale_summary"),
                "risk_approved": row.get("risk_approved"),
                "risk_reason": row.get("risk_reason"),
                "stop_loss_price_usd": _json_price(
                    row.get("stop_loss_price_usd")
                ),
                "take_profit_price_usd": _json_price(
                    row.get("take_profit_price_usd")
                ),
                "market_price_usd": _json_price(
                    market_snapshot.get("price_usd")
                ),
                "market_bid_price_usd": _json_price(
                    market_snapshot.get("bid_price_usd")
                ),
                "market_ask_price_usd": _json_price(
                    market_snapshot.get("ask_price_usd")
                ),
                "regime": (
                    regime.get("primary_regime")
                    or regime.get("regime")
                ),
                "components": (
                    snapshot.get("components")
                    if isinstance(
                        snapshot.get("components"), dict
                    )
                    else {}
                ),
                "critic_risk_level": snapshot.get(
                    "critic_risk_level"
                ),
                "critic_block_entry": bool(
                    snapshot.get("critic_block_entry")
                ),
                "critic_warning": snapshot.get(
                    "critic_warning"
                ),
                "event_risk": snapshot.get("event_risk"),
                "executed_trade_id": (
                    str(row.get("executed_trade_id"))
                    if row.get("executed_trade_id")
                    else None
                ),
                "executed_side": row.get("executed_side"),
                "execution_reference_side": reference_side,
                "execution_reference_price_usd": _json_price(
                    reference_price
                ),
                "execution_quantity": _json_price(
                    row.get("execution_quantity")
                ),
                "execution_price_usd": _json_price(
                    row.get("execution_price_usd")
                ),
                "execution_gross_notional_usd": _json_price(
                    row.get("execution_gross_notional_usd")
                ),
                "execution_fee_usd": _json_price(
                    row.get("execution_fee_usd")
                ),
                "execution_slippage_cost_usd": _json_price(
                    row.get("execution_slippage_cost_usd")
                ),
                "execution_at": (
                    _time(row.get("execution_at")).isoformat()
                    if _time(row.get("execution_at"))
                    else None
                ),
                "execution_realized_pnl_usd": _json_price(
                    row.get("execution_realized_pnl_usd")
                ),
            }
        )
    return result



def build_decision_timeline(
    *,
    decisions: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "version": REPLAY_CHART_VERSION,
        "decisions": _decision_rows(decisions),
    }

def build_episode_replay(
    *,
    episode: dict[str, Any],
    candles: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    interval_minutes: int,
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> dict[str, Any]:
    return {
        "version": REPLAY_CHART_VERSION,
        "mode": "replay",
        "episode": {
            "id": str(episode["id"]),
            "agent_id": str(episode["agent_id"]),
            "agent_label": (
                f"{episode.get('lineage') or 'unknown'} · "
                f"G{int(episode.get('generation') or 0)}"
            ),
            "lineage": episode.get("lineage"),
            "generation": int(
                episode.get("generation") or 0
            ),
            "symbol": episode.get("symbol"),
            "opened_at": (
                _time(episode.get("opened_at")).isoformat()
                if _time(episode.get("opened_at"))
                else None
            ),
            "closed_at": (
                _time(episode.get("closed_at")).isoformat()
                if _time(episode.get("closed_at"))
                else None
            ),
            "holding_minutes": int(
                episode.get("holding_minutes") or 0
            ),
            "entry_price_usd": _json_price(
                episode.get("average_entry_price_usd")
            ),
            "exit_price_usd": _json_price(
                episode.get("average_exit_price_usd")
            ),
            "net_return_pct": _json_price(
                episode.get("net_return_pct")
            ),
            "net_pnl_usd": _json_price(
                episode.get("net_trade_pnl_usd")
            ),
            "outcome": episode.get("outcome"),
            "exit_reason": episode.get("exit_reason"),
            "entry_decision_id": (
                str(episode.get("entry_decision_id"))
                if episode.get("entry_decision_id")
                else None
            ),
            "exit_decision_id": (
                str(episode.get("exit_decision_id"))
                if episode.get("exit_decision_id")
                else None
            ),
            "entry_score": _json_price(
                episode.get("entry_strategy_score")
            ),
            "entry_confidence": _json_price(
                episode.get("entry_confidence")
            ),
            "entry_rationale": episode.get(
                "entry_rationale_summary"
            ),
            "exit_score": _json_price(
                episode.get("exit_strategy_score")
            ),
            "exit_confidence": _json_price(
                episode.get("exit_confidence")
            ),
            "exit_rationale": episode.get(
                "exit_rationale_summary"
            ),
            "entry_regime": _primary_regime(episode),
        },
        "interval_minutes": interval_minutes,
        "candles": _candle_rows(candles),
        "decisions": _decision_rows(decisions),
        "price_lines": {
            "actual_stop_loss_usd": _json_price(
                episode.get("entry_stop_loss_price_usd")
            ),
            "actual_take_profit_usd": _json_price(
                episode.get("entry_take_profit_price_usd")
            ),
            "research_take_profit": _research_take_profit(
                episode=episode,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
            ),
            "structure_levels": _structure_levels(episode),
        },
        "provenance": {
            "candles": (
                "public.historical_candles + public.market_candles "
                "(live wins on overlap)"
            ),
            "episode": "public.trade_learning_outcomes",
            "decisions": "public.agent_decisions",
            "risk_plan": "public.risk_evaluations",
            "entry_context": "persisted decision-time intelligence quant_context",
            "research_overlay": RESEARCH_TAKE_PROFIT_VARIANT,
        },
    }


CHART_INDICATORS_VERSION = "chart-indicators-v1"


def candles_from(
    candles: list[dict[str, Any]],
    start: datetime,
) -> list[dict[str, Any]]:
    """The candles opening at or after ``start`` (drops indicator warm-up)."""
    return [
        candle for candle in candles
        if (opened := _time(candle.get("open_time"))) is not None and opened >= start
    ]


def chart_indicators(
    candles: list[dict[str, Any]],
    *,
    visible_from: datetime,
) -> dict[str, Any]:
    """The strategies' indicators per candle from ``visible_from`` on.

    ``candles`` include the warm-up before ``visible_from``; the values come
    from Quant's own code (``quant.chart_indicator_series``). Display only.
    """
    if not candles:
        return {"version": CHART_INDICATORS_VERSION, "series": {}}
    from app.services.quant import QuantComputationError, chart_indicator_series

    try:
        series = chart_indicator_series(
            [
                # vwap is required by the frame but read by none of these.
                {**candle, "vwap": candle.get("vwap") or candle.get("close")}
                for candle in candles
            ]
        )
    except QuantComputationError:
        return {"version": CHART_INDICATORS_VERSION, "series": {}}
    times = series.pop("open_time")
    visible = [index for index, time in enumerate(times) if time >= visible_from]
    return {
        "version": CHART_INDICATORS_VERSION,
        "source": "app.services.quant.chart_indicator_series",
        "series": {
            key: [
                {"time": times[index].isoformat(), "value": round(values[index], 6)}
                for index in visible
                if values[index] is not None
            ]
            for key, values in series.items()
        },
    }


def build_live_replay(
    *,
    symbol: str,
    interval_minutes: int,
    candles: list[dict[str, Any]],
    decisions: list[dict[str, Any]],
    positions: list[dict[str, Any]],
    executions: list[dict[str, Any]] | None = None,
    indicators: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        **({"indicators": indicators} if indicators is not None else {}),
        "version": REPLAY_CHART_VERSION,
        "mode": "live",
        "symbol": symbol,
        "interval_minutes": interval_minutes,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "candles": _candle_rows(candles),
        "decisions": _decision_rows(decisions),
        "executions": [
            {
                "id": str(row["id"]),
                "agent_id": str(row["agent_id"]),
                "agent_label": (
                    f"{row.get('lineage') or 'unknown'} · "
                    f"G{int(row.get('generation') or 0)}"
                ),
                "side": str(row["side"]).lower(),
                "time": (
                    _time(row.get("opened_at")).isoformat()
                    if _time(row.get("opened_at"))
                    else None
                ),
                "price_usd": _json_price(row.get("average_price")),
                "quantity": _json_price(row.get("quantity")),
                "exchange_fee_usd": _json_price(
                    row.get("exchange_fee_usd")
                ),
                "slippage_cost_usd": _json_price(
                    row.get("slippage_cost_usd")
                ),
                "realized_pnl_usd": _json_price(
                    row.get("realized_pnl_usd")
                ),
            }
            for row in (executions or [])
            if str(row.get("side") or "").lower() in {"buy", "sell"}
        ],
        "positions": [
            {
                "agent_id": str(row["agent_id"]),
                "agent_label": (
                    f"{row.get('lineage') or 'unknown'} · "
                    f"G{int(row.get('generation') or 0)}"
                ),
                "lineage": row.get("lineage"),
                "generation": int(
                    row.get("generation") or 0
                ),
                "symbol": row.get("symbol"),
                "quantity": _json_price(row.get("quantity")),
                "entry_price_usd": _json_price(
                    row.get("average_entry_price_usd")
                ),
                "stop_loss_price_usd": _json_price(
                    row.get("stop_loss_price_usd")
                ),
                "take_profit_price_usd": _json_price(
                    row.get("take_profit_price_usd")
                ),
                "opened_at": (
                    _time(row.get("opened_at")).isoformat()
                    if _time(row.get("opened_at"))
                    else None
                ),
                "max_exit_at": (
                    _time(row.get("max_exit_at")).isoformat()
                    if _time(row.get("max_exit_at"))
                    else None
                ),
            }
            for row in positions
        ],
        "provenance": {
            "candles": (
                "public.historical_candles + public.market_candles "
                "(live wins on overlap)"
            ),
            "decisions": "public.agent_decisions",
            "executions": "public.trades (actual fills only)",
            "positions": "public.paper_positions",
        },
    }
