from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.services.knowledge_bank import canonical_fingerprint
from app.services.market_type_isolation import spot_rows_only


ZERO = Decimal("0")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")
QUANTITY_EPSILON = Decimal("0.000000000001")
FORWARD_BARRIERS_PCT = (
    Decimal("0.5"),
    Decimal("1.0"),
    Decimal("2.0"),
)
RETURN_ATTRIBUTION_VERSION = "trade-outcome-attribution-v1"


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _time(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _metric(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def _candle_close_time(
    candle: dict[str, Any],
    interval_minutes: int,
) -> datetime:
    return _time(candle["open_time"]) + timedelta(
        minutes=interval_minutes
    )


def _trade_return_attribution(
    *,
    entry_price: Decimal,
    exit_price: Decimal,
    net_return_pct: Decimal,
    path_candles: list[dict[str, Any]],
) -> dict[str, Any]:
    raw_return: Decimal | None = None
    if entry_price > ZERO and exit_price > ZERO:
        raw_return = (
            (exit_price / entry_price) - ONE
        ) * ONE_HUNDRED

    benchmark_points: list[tuple[datetime, Decimal]] = []
    for candle in sorted(
        path_candles,
        key=lambda row: _time(row["open_time"]),
    ):
        close_price = _d(candle.get("close"))
        if close_price <= ZERO:
            continue
        benchmark_points.append(
            (_candle_close_time(candle, 1), close_price)
        )

    benchmark_return: Decimal | None = None
    excess_return: Decimal | None = None
    benchmark_start_price: Decimal | None = None
    benchmark_end_price: Decimal | None = None
    benchmark_start_at: datetime | None = None
    benchmark_end_at: datetime | None = None

    if len(benchmark_points) >= 2:
        benchmark_start_at, benchmark_start_price = benchmark_points[0]
        benchmark_end_at, benchmark_end_price = benchmark_points[-1]
        if (
            benchmark_end_at > benchmark_start_at
            and benchmark_start_price > ZERO
            and benchmark_end_price > ZERO
        ):
            benchmark_return = (
                (benchmark_end_price / benchmark_start_price) - ONE
            ) * ONE_HUNDRED
            excess_return = net_return_pct - benchmark_return

    return {
        "raw_return_pct": (
            _metric(raw_return)
            if raw_return is not None
            else None
        ),
        "benchmark_return_pct": (
            _metric(benchmark_return)
            if benchmark_return is not None
            else None
        ),
        "excess_return_pct": (
            _metric(excess_return)
            if excess_return is not None
            else None
        ),
        "benchmark_start_price_usd": (
            _metric(benchmark_start_price)
            if benchmark_return is not None
            and benchmark_start_price is not None
            else None
        ),
        "benchmark_end_price_usd": (
            _metric(benchmark_end_price)
            if benchmark_return is not None
            and benchmark_end_price is not None
            else None
        ),
        "benchmark_start_at": (
            benchmark_start_at.isoformat()
            if benchmark_return is not None
            and benchmark_start_at is not None
            else None
        ),
        "benchmark_end_at": (
            benchmark_end_at.isoformat()
            if benchmark_return is not None
            and benchmark_end_at is not None
            else None
        ),
        "return_attribution_available": (
            benchmark_return is not None
        ),
        "return_attribution_version": (
            RETURN_ATTRIBUTION_VERSION
        ),
    }


def _barrier_outcomes(
    *,
    candles: list[dict[str, Any]],
    reference_price: Decimal,
    candle_interval_minutes: int,
) -> dict[str, Any]:
    outcomes: dict[str, Any] = {}
    for barrier_pct in FORWARD_BARRIERS_PCT:
        ratio = barrier_pct / ONE_HUNDRED
        up_price = reference_price * (ONE + ratio)
        down_price = reference_price * (ONE - ratio)
        result: dict[str, Any] = {
            "first_hit": "none",
            "hit_time": None,
        }

        for candle in candles:
            high = _d(candle.get("high"))
            low = _d(candle.get("low"))
            hit_up = high >= up_price
            hit_down = low <= down_price

            if not hit_up and not hit_down:
                continue

            if hit_up and hit_down:
                first_hit = "ambiguous_same_candle"
            elif hit_up:
                first_hit = "up"
            else:
                first_hit = "down"

            result = {
                "first_hit": first_hit,
                "hit_time": _candle_close_time(
                    candle,
                    candle_interval_minutes,
                ).isoformat(),
            }
            break

        outcomes[str(barrier_pct)] = result

    return outcomes


def compute_forward_outcome(
    *,
    decision: dict[str, Any],
    candles: list[dict[str, Any]],
    horizon_minutes: int,
    candle_interval_minutes: int = 1,
) -> dict[str, Any] | None:
    """Label one decision using only market data after the decision timestamp."""

    if horizon_minutes <= 0:
        raise ValueError("horizon_minutes must be positive")
    if candle_interval_minutes <= 0:
        raise ValueError(
            "candle_interval_minutes must be positive"
        )

    decision_at = _time(decision["created_at"])
    horizon_at = decision_at + timedelta(
        minutes=horizon_minutes
    )
    market_snapshot = decision.get("market_snapshot") or {}
    reference_price = _d(
        market_snapshot.get("price_usd")
    )
    if reference_price <= ZERO:
        return None

    eligible = [
        candle
        for candle in sorted(
            candles,
            key=lambda row: _time(row["open_time"]),
        )
        if (
            _candle_close_time(
                candle,
                candle_interval_minutes,
            )
            > decision_at
            and _candle_close_time(
                candle,
                candle_interval_minutes,
            )
            <= horizon_at
        )
    ]
    if not eligible:
        return None

    last = eligible[-1]
    close_time = _candle_close_time(
        last,
        candle_interval_minutes,
    )
    maximum_gap = timedelta(
        minutes=candle_interval_minutes * 2
    )
    if horizon_at - close_time > maximum_gap:
        return None

    close_price = _d(last.get("close"))
    if close_price <= ZERO:
        return None

    high = max(
        _d(candle.get("high"))
        for candle in eligible
    )
    low = min(
        _d(candle.get("low"))
        for candle in eligible
    )
    forward_return = (
        (close_price / reference_price) - ONE
    ) * ONE_HUNDRED
    mfe = max(
        ZERO,
        ((high / reference_price) - ONE)
        * ONE_HUNDRED,
    )
    mae = max(
        ZERO,
        (ONE - (low / reference_price))
        * ONE_HUNDRED,
    )

    action = str(
        decision.get("action") or "hold"
    ).strip().lower()
    aligned: Decimal | None
    if action == "buy":
        aligned = forward_return
    elif action in {"sell", "close"}:
        aligned = -forward_return
    else:
        aligned = None

    if forward_return > ZERO:
        future_direction = "up"
    elif forward_return < ZERO:
        future_direction = "down"
    else:
        future_direction = "flat"

    strategy_snapshot = (
        decision.get("strategy_snapshot") or {}
    )
    market_regime = (
        strategy_snapshot.get(
            "deterministic_market_regime"
        )
        if isinstance(strategy_snapshot, dict)
        else None
    )

    return {
        "decision_id": str(decision["id"]),
        "agent_id": str(decision["agent_id"]),
        "symbol": str(decision["symbol"]),
        "horizon_minutes": horizon_minutes,
        "decision_at": decision_at.isoformat(),
        "reference_price_usd": _metric(
            reference_price
        ),
        "horizon_at": horizon_at.isoformat(),
        "horizon_close_time": (
            close_time.isoformat()
        ),
        "horizon_close_price_usd": _metric(
            close_price
        ),
        "forward_return_pct": _metric(
            forward_return
        ),
        "action_aligned_return_pct": (
            _metric(aligned)
            if aligned is not None
            else None
        ),
        "action_alignment_semantics": (
            "buy_positive_sell_avoided_loss_hold_unscored"
        ),
        "mfe_pct": _metric(mfe),
        "mae_pct": _metric(mae),
        "future_direction": future_direction,
        "candle_samples": len(eligible),
        "barrier_outcomes": _barrier_outcomes(
            candles=eligible,
            reference_price=reference_price,
            candle_interval_minutes=candle_interval_minutes,
        ),
        "market_regime": market_regime or {},
        "strategy_snapshot": strategy_snapshot,
    }


def reconstruct_closed_trade_episodes(
    trades: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Reconstruct long-only position episodes from immutable fill rows.

    SPOT only: a FUTURES fill (a SELL can open a SHORT) never enters this
    long-only reconstruction or ``trade_learning_outcomes``.
    """

    trades = spot_rows_only(trades)
    grouped: dict[
        tuple[str, str],
        list[dict[str, Any]],
    ] = defaultdict(list)
    for trade in trades:
        grouped[
            (
                str(trade["agent_id"]),
                str(trade["symbol"]),
            )
        ].append(trade)

    episodes: list[dict[str, Any]] = []
    for (agent_id, symbol), rows in grouped.items():
        ordered = sorted(
            rows,
            key=lambda row: (
                _time(row["created_at"]),
                str(row["id"]),
            ),
        )
        open_quantity = ZERO
        episode_rows: list[dict[str, Any]] = []

        for row in ordered:
            side = str(row.get("side") or "").lower()
            quantity = _d(row.get("quantity"))
            if quantity <= ZERO:
                continue

            if side == "buy":
                if open_quantity <= QUANTITY_EPSILON:
                    episode_rows = []
                    open_quantity = ZERO
                episode_rows.append(row)
                open_quantity += quantity
                continue

            if side != "sell" or open_quantity <= QUANTITY_EPSILON:
                continue
            if quantity > open_quantity + QUANTITY_EPSILON:
                episode_rows = []
                open_quantity = ZERO
                continue

            episode_rows.append(row)
            open_quantity -= quantity
            if open_quantity > QUANTITY_EPSILON:
                continue

            buys = [
                item
                for item in episode_rows
                if str(item.get("side")).lower() == "buy"
            ]
            sells = [
                item
                for item in episode_rows
                if str(item.get("side")).lower() == "sell"
            ]
            if not buys or not sells:
                episode_rows = []
                open_quantity = ZERO
                continue

            total_buy_quantity = sum(
                (_d(item["quantity"]) for item in buys),
                ZERO,
            )
            total_sell_quantity = sum(
                (_d(item["quantity"]) for item in sells),
                ZERO,
            )
            entry_notional = sum(
                (
                    _d(item["quantity"])
                    * _d(item["average_price"])
                    for item in buys
                ),
                ZERO,
            )
            exit_notional = sum(
                (
                    _d(item["quantity"])
                    * _d(item["average_price"])
                    for item in sells
                ),
                ZERO,
            )
            entry_fees = sum(
                (
                    _d(item.get("exchange_fee_usd"))
                    for item in buys
                ),
                ZERO,
            )
            exit_fees = sum(
                (
                    _d(item.get("exchange_fee_usd"))
                    for item in sells
                ),
                ZERO,
            )
            slippage = sum(
                (
                    _d(item.get("slippage_cost_usd"))
                    for item in episode_rows
                ),
                ZERO,
            )
            entry_cash_out = (
                entry_notional + entry_fees
            )
            exit_cash_in = exit_notional - exit_fees
            net_trade_pnl = (
                exit_cash_in - entry_cash_out
            )

            opened_at = _time(
                buys[0].get("opened_at")
                or buys[0]["created_at"]
            )
            closed_at = _time(
                sells[-1].get("closed_at")
                or sells[-1]["created_at"]
            )

            position_episode_ids = {
                str(item["position_episode_id"])
                for item in episode_rows
                if item.get("position_episode_id") is not None
            }
            if len(position_episode_ids) > 1:
                raise ValueError(
                    "Trade episode spans multiple position_episode_id values"
                )
            position_episode_id = (
                next(iter(position_episode_ids))
                if position_episode_ids
                else None
            )

            episodes.append(
                {
                    "agent_id": agent_id,
                    "position_episode_id": position_episode_id,
                    "symbol": symbol,
                    "closing_trade_id": str(
                        sells[-1]["id"]
                    ),
                    "entry_trade_ids": [
                        str(item["id"])
                        for item in buys
                    ],
                    "exit_trade_ids": [
                        str(item["id"])
                        for item in sells
                    ],
                    "entry_decision_ids": [
                        str(item["decision_id"])
                        for item in buys
                        if item.get("decision_id")
                    ],
                    "exit_decision_ids": [
                        str(item["decision_id"])
                        for item in sells
                        if item.get("decision_id")
                    ],
                    "opened_at": opened_at.isoformat(),
                    "closed_at": closed_at.isoformat(),
                    "holding_minutes": max(
                        0,
                        int(
                            (
                                closed_at - opened_at
                            ).total_seconds()
                            // 60
                        ),
                    ),
                    "quantity_bought": _metric(
                        total_buy_quantity
                    ),
                    "quantity_sold": _metric(
                        total_sell_quantity
                    ),
                    "average_entry_price_usd": (
                        _metric(
                            entry_notional
                            / total_buy_quantity
                        )
                        if total_buy_quantity > ZERO
                        else "0.00000000"
                    ),
                    "average_exit_price_usd": (
                        _metric(
                            exit_notional
                            / total_sell_quantity
                        )
                        if total_sell_quantity > ZERO
                        else "0.00000000"
                    ),
                    "entry_cash_out_usd": _metric(
                        entry_cash_out
                    ),
                    "exit_cash_in_usd": _metric(
                        exit_cash_in
                    ),
                    "net_trade_pnl_usd": _metric(
                        net_trade_pnl
                    ),
                    "exchange_fee_usd": _metric(
                        entry_fees + exit_fees
                    ),
                    "slippage_cost_usd": _metric(
                        slippage
                    ),
                }
            )
            episode_rows = []
            open_quantity = ZERO

    return episodes


def build_trade_learning_outcome(
    *,
    episode: dict[str, Any],
    decisions: list[dict[str, Any]],
    path_candles: list[dict[str, Any]],
    entry_ai_cost_usd: Decimal = ZERO,
) -> dict[str, Any]:
    decision_map = {
        str(item["id"]): item
        for item in decisions
    }
    entry_decisions = [
        decision_map[decision_id]
        for decision_id in (
            episode.get("entry_decision_ids") or []
        )
        if decision_id in decision_map
    ]
    exit_decisions = [
        decision_map[decision_id]
        for decision_id in (
            episode.get("exit_decision_ids") or []
        )
        if decision_id in decision_map
    ]

    entry_decision = (
        entry_decisions[0]
        if entry_decisions
        else {}
    )
    exit_decision = (
        exit_decisions[-1]
        if exit_decisions
        else {}
    )
    strategy_snapshot = (
        entry_decision.get("strategy_snapshot")
        or {}
    )
    market_regime = (
        strategy_snapshot.get(
            "deterministic_market_regime"
        )
        if isinstance(strategy_snapshot, dict)
        else None
    )
    agent_genome = (
        strategy_snapshot.get("agent_genome")
        if isinstance(strategy_snapshot, dict)
        else None
    )
    strategy_version_ids = {
        str(item["strategy_version_id"])
        for item in entry_decisions
        if item.get("strategy_version_id") is not None
    }
    if len(strategy_version_ids) > 1:
        raise ValueError(
            "Trade episode entry decisions span multiple Strategy Versions"
        )
    genome_fingerprints = {
        str(item["genome_fingerprint"])
        for item in entry_decisions
        if item.get("genome_fingerprint")
    }
    if len(genome_fingerprints) > 1:
        raise ValueError(
            "Trade episode entry decisions span multiple genome identities"
        )
    entry_strategy_version_id = (
        next(iter(strategy_version_ids))
        if strategy_version_ids
        else None
    )
    entry_genome_fingerprint = (
        next(iter(genome_fingerprints))
        if genome_fingerprints
        else (
            canonical_fingerprint(agent_genome)
            if isinstance(agent_genome, dict) and agent_genome
            else None
        )
    )
    expected_ids = [str(v) for v in episode.get("entry_decision_ids") or []]
    stored_genomes = [
        (item.get("strategy_snapshot") or {}).get("agent_genome")
        if isinstance(item.get("strategy_snapshot"), dict)
        else None
        for item in entry_decisions
    ]
    same_original_parent = (
        bool(expected_ids)
        and len(expected_ids) == len(set(expected_ids))
        and len(entry_decisions) == len(expected_ids)
        and all(isinstance(g, dict) and g for g in stored_genomes)
        and len({canonical_fingerprint(g) for g in stored_genomes}) == 1
        and (
            not genome_fingerprints
            or genome_fingerprints == {
                canonical_fingerprint(stored_genomes[0])
            }
        )
        and len({
            str(item.get("strategy_version_id") or "")
            for item in entry_decisions
        }) == 1
    )
    if not same_original_parent:
        agent_genome = {}
        entry_genome_fingerprint = None
        entry_strategy_version_id = None

    opened_at = _time(episode["opened_at"])
    closed_at = _time(episode["closed_at"])
    eligible_path = [
        candle
        for candle in path_candles
        if (
            _candle_close_time(candle, 1) > opened_at
            and _candle_close_time(candle, 1) <= closed_at
        )
    ]

    entry_price = _d(
        episode.get("average_entry_price_usd")
    )
    mfe = ZERO
    mae = ZERO
    if entry_price > ZERO and eligible_path:
        high = max(
            _d(candle.get("high"))
            for candle in eligible_path
        )
        low = min(
            _d(candle.get("low"))
            for candle in eligible_path
        )
        mfe = max(
            ZERO,
            ((high / entry_price) - ONE)
            * ONE_HUNDRED,
        )
        mae = max(
            ZERO,
            (ONE - (low / entry_price))
            * ONE_HUNDRED,
        )

    entry_cash = _d(
        episode.get("entry_cash_out_usd")
    )
    net_pnl = _d(
        episode.get("net_trade_pnl_usd")
    )
    net_return = (
        (net_pnl / entry_cash) * ONE_HUNDRED
        if entry_cash > ZERO
        else ZERO
    )
    exit_price = _d(
        episode.get("average_exit_price_usd")
    )
    attribution = _trade_return_attribution(
        entry_price=entry_price,
        exit_price=exit_price,
        net_return_pct=net_return,
        path_candles=eligible_path,
    )

    if net_pnl > ZERO:
        outcome = "win"
    elif net_pnl < ZERO:
        outcome = "loss"
    else:
        outcome = "flat"

    exit_reason = str(
        exit_decision.get("risk_reason")
        or exit_decision.get("rationale_summary")
        or "unknown"
    )[:400]

    return {
        **episode,
        "net_return_pct": _metric(net_return),
        **attribution,
        "mfe_pct": _metric(mfe),
        "mae_pct": _metric(mae),
        "path_data_available": bool(eligible_path),
        "outcome": outcome,
        "entry_market_regime": market_regime or {},
        "entry_strategy_snapshot": strategy_snapshot,
        "entry_genome": (
            agent_genome
            if isinstance(agent_genome, dict)
            else {}
        ),
        "entry_strategy_version_id": entry_strategy_version_id,
        "entry_genome_fingerprint": entry_genome_fingerprint,
        "exit_reason": exit_reason,
        "entry_ai_cost_usd": _metric(
            entry_ai_cost_usd
        ),
        "ai_cost_scope": "entry_cycles_only",
        "economic_pnl_after_entry_ai_cost_usd": (
            _metric(net_pnl - entry_ai_cost_usd)
        ),
    }


AI_SHADOW_NEUTRAL_BAND_PCT = Decimal("0.10")


def _shadow_reference_price(
    *,
    quant_context: dict[str, Any],
    symbol: str,
) -> Decimal:
    symbol_context = quant_context.get(symbol) or {}
    if not isinstance(symbol_context, dict):
        return ZERO
    for interval in ("1", "5", "15", "60", "240", "1440"):
        snapshot = symbol_context.get(interval)
        if not isinstance(snapshot, dict):
            continue
        price = _d(snapshot.get("close_price"))
        if price > ZERO:
            return price
    return ZERO


def _shadow_prediction(
    *,
    role: str,
    provider: str,
    output: dict[str, Any],
    symbol: str,
) -> dict[str, Any] | None:
    normalized_role = str(role or "").strip().lower()
    normalized_provider = str(provider or "").strip().lower()

    if normalized_role == "quant" and normalized_provider == "deepseek":
        symbols = output.get("symbols") or {}
        item = symbols.get(symbol) if isinstance(symbols, dict) else None
        if not isinstance(item, dict):
            return None
        bias = str(item.get("bias") or "neutral").strip().lower()
        direction = {
            "bullish": "up",
            "bearish": "down",
            "neutral": "flat",
        }.get(bias)
        if direction is None:
            return None
        strength = item.get("strength")
        confidence = (
            max(ZERO, min(ONE, _d(strength)))
            if strength is not None
            else None
        )
        return {
            "prediction_kind": "directional",
            "predicted_direction": direction,
            "risk_signal": None,
            "prediction_confidence": (
                _metric(confidence)
                if confidence is not None
                else None
            ),
            "prediction_snapshot": item,
            "scoring_rule": "direction_with_0.10pct_neutral_band",
        }

    if (
        normalized_role == "macro"
        and normalized_provider in {"kimi", "anthropic"}
    ):
        regime = str(
            output.get("macro_regime") or "neutral"
        ).strip().lower()
        direction = {
            "risk_on": "up",
            "risk_off": "down",
            "neutral": "flat",
        }.get(regime)
        if direction is None:
            return None
        return {
            "prediction_kind": "directional",
            "predicted_direction": direction,
            "risk_signal": None,
            "prediction_confidence": None,
            "prediction_snapshot": {
                "macro_regime": regime,
                "btc_sensitivity": output.get("btc_sensitivity"),
                "eth_sensitivity": output.get("eth_sensitivity"),
            },
            "scoring_rule": "direction_with_0.10pct_neutral_band",
        }

    if normalized_role == "critic" and normalized_provider == "anthropic":
        per_symbol = output.get("per_symbol") or {}
        item = (
            per_symbol.get(symbol)
            if isinstance(per_symbol, dict)
            else None
        )
        if not isinstance(item, dict):
            return None
        risk_level = str(
            item.get("risk_level")
            or output.get("risk_level")
            or "low"
        ).strip().lower()
        block_entry = bool(item.get("block_entry"))
        if block_entry or risk_level == "high":
            risk_signal = "avoid_long"
        elif risk_level == "medium":
            risk_signal = "caution"
        else:
            risk_signal = "clear"
        return {
            "prediction_kind": "risk",
            "predicted_direction": None,
            "risk_signal": risk_signal,
            "prediction_confidence": None,
            "prediction_snapshot": item,
            "scoring_rule": "critic_avoid_long_vs_forward_return",
        }

    return None


def compute_ai_shadow_outcome(
    *,
    output_row: dict[str, Any],
    symbol: str,
    candles: list[dict[str, Any]],
    horizon_minutes: int,
    candle_interval_minutes: int = 1,
) -> dict[str, Any] | None:
    """Score one AI analysis output against later market data without trading impact."""

    if horizon_minutes <= 0:
        raise ValueError("horizon_minutes must be positive")
    if candle_interval_minutes <= 0:
        raise ValueError(
            "candle_interval_minutes must be positive"
        )

    output = output_row.get("output") or {}
    if not isinstance(output, dict):
        return None
    prediction = _shadow_prediction(
        role=str(output_row.get("role") or ""),
        provider=str(output_row.get("provider") or ""),
        output=output,
        symbol=symbol,
    )
    if prediction is None:
        return None

    prediction_at = _time(
        output_row.get("run_started_at")
        or output_row.get("output_created_at")
    )
    horizon_at = prediction_at + timedelta(
        minutes=horizon_minutes
    )
    reference_price = _shadow_reference_price(
        quant_context=(
            output_row.get("quant_context")
            if isinstance(output_row.get("quant_context"), dict)
            else {}
        ),
        symbol=symbol,
    )
    if reference_price <= ZERO:
        return None

    eligible = [
        candle
        for candle in sorted(
            candles,
            key=lambda row: _time(row["open_time"]),
        )
        if (
            _candle_close_time(
                candle,
                candle_interval_minutes,
            )
            > prediction_at
            and _candle_close_time(
                candle,
                candle_interval_minutes,
            )
            <= horizon_at
        )
    ]
    if not eligible:
        return None

    last = eligible[-1]
    close_time = _candle_close_time(
        last,
        candle_interval_minutes,
    )
    maximum_gap = timedelta(
        minutes=candle_interval_minutes * 2
    )
    if horizon_at - close_time > maximum_gap:
        return None

    close_price = _d(last.get("close"))
    if close_price <= ZERO:
        return None

    high = max(_d(candle.get("high")) for candle in eligible)
    low = min(_d(candle.get("low")) for candle in eligible)
    forward_return = (
        (close_price / reference_price) - ONE
    ) * ONE_HUNDRED
    mfe = max(
        ZERO,
        ((high / reference_price) - ONE) * ONE_HUNDRED,
    )
    mae = max(
        ZERO,
        (ONE - (low / reference_price)) * ONE_HUNDRED,
    )

    if forward_return > AI_SHADOW_NEUTRAL_BAND_PCT:
        future_direction = "up"
    elif forward_return < -AI_SHADOW_NEUTRAL_BAND_PCT:
        future_direction = "down"
    else:
        future_direction = "flat"

    correct: bool | None
    if prediction["prediction_kind"] == "directional":
        correct = (
            prediction["predicted_direction"]
            == future_direction
        )
    else:
        risk_signal = prediction["risk_signal"]
        if risk_signal == "avoid_long":
            correct = forward_return < ZERO
        elif risk_signal == "clear":
            correct = forward_return >= ZERO
        else:
            correct = None

    return {
        "intelligence_run_id": str(
            output_row["intelligence_run_id"]
        ),
        "intelligence_output_id": int(
            output_row["intelligence_output_id"]
        ),
        "role": str(output_row["role"]),
        "provider": str(output_row["provider"]),
        "model": str(output_row["model"]),
        "symbol": symbol,
        "horizon_minutes": horizon_minutes,
        "prediction_at": prediction_at.isoformat(),
        "prediction_kind": prediction["prediction_kind"],
        "predicted_direction": prediction[
            "predicted_direction"
        ],
        "risk_signal": prediction["risk_signal"],
        "prediction_confidence": prediction[
            "prediction_confidence"
        ],
        "reference_price_usd": _metric(
            reference_price
        ),
        "horizon_at": horizon_at.isoformat(),
        "horizon_close_time": close_time.isoformat(),
        "horizon_close_price_usd": _metric(
            close_price
        ),
        "forward_return_pct": _metric(
            forward_return
        ),
        "mfe_pct": _metric(mfe),
        "mae_pct": _metric(mae),
        "future_direction": future_direction,
        "correct": correct,
        "scoring_rule": prediction["scoring_rule"],
        "estimated_cost_usd": _metric(
            _d(output_row.get("estimated_cost_usd"))
        ),
        "reused_cache": bool(
            output_row.get("reused_cache")
        ),
        "prediction_snapshot": prediction[
            "prediction_snapshot"
        ],
    }
