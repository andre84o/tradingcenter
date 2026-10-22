from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterable

from app.services.market_type_isolation import spot_rows_only

BPS = Decimal("10000")
ZERO = Decimal("0")
ONE = Decimal("1")
QUANTITY_EPSILON = Decimal("0.000000000001")
CAPACITY_TOLERANCE_USD = Decimal("0.00000001")
TARGET_BLOCK_REASONS = {
    "insufficient_risk_capacity",
    "trade_cooldown",
}
TARGET_REPLAY_REASONS = {
    "insufficient_risk_capacity",
    "trade_cooldown",
}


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
        parsed = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _metric(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal("0.00000001")), "f")


def _trade_cash_flow(trade: dict[str, Any]) -> Decimal:
    side = str(trade.get("side") or "").lower()
    quantity = _d(trade.get("quantity"))
    price = _d(trade.get("average_price"))
    fee = _d(trade.get("exchange_fee_usd"))
    notional = _d(trade.get("gross_notional_usd"))
    if notional <= ZERO:
        notional = quantity * price
    if side == "buy":
        return -(notional + fee)
    if side == "sell":
        return (quantity * price) - fee
    return ZERO


def _actual_episode_pnl(
    trades: Iterable[dict[str, Any]],
) -> Decimal:
    return sum(
        (_trade_cash_flow(row) for row in trades),
        ZERO,
    )


def _finalize_episode(
    *,
    agent_id: str,
    symbol: str,
    rows: list[dict[str, Any]],
    open_quantity: Decimal,
) -> dict[str, Any]:
    buys = [
        row
        for row in rows
        if str(row.get("side") or "").lower() == "buy"
    ]
    sells = [
        row
        for row in rows
        if str(row.get("side") or "").lower() == "sell"
    ]
    first_buy = buys[0]
    opened_at = _time(
        first_buy.get("opened_at")
        or first_buy.get("created_at")
    )
    closed = (
        open_quantity <= QUANTITY_EPSILON
        and bool(sells)
    )
    closed_at = (
        _time(
            sells[-1].get("closed_at")
            or sells[-1].get("created_at")
        )
        if closed
        else None
    )
    return {
        "agent_id": agent_id,
        "symbol": symbol,
        "parent_entry_trade_id": str(first_buy["id"]),
        "opened_at": opened_at,
        "closed_at": closed_at,
        "status": "closed" if closed else "open",
        "open_quantity": max(ZERO, open_quantity),
        "trade_rows": list(rows),
        "entry_trade_ids": [
            str(row["id"]) for row in buys
        ],
        "exit_trade_ids": [
            str(row["id"]) for row in sells
        ],
        "entry_decision_ids": [
            str(row["decision_id"])
            for row in buys
            if row.get("decision_id")
        ],
        "exit_decision_ids": [
            str(row["decision_id"])
            for row in sells
            if row.get("decision_id")
        ],
        "actual_net_pnl_usd": (
            _actual_episode_pnl(rows)
            if closed
            else None
        ),
    }


def reconstruct_position_episodes(
    trades: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Reconstruct long-only PAPER position episodes from immutable fills.

    SPOT only: FUTURES fills are dropped before reconstruction.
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
            side = str(
                row.get("side") or ""
            ).lower()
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

            if (
                side != "sell"
                or open_quantity <= QUANTITY_EPSILON
            ):
                continue

            if quantity > open_quantity + QUANTITY_EPSILON:
                episode_rows = []
                open_quantity = ZERO
                continue

            episode_rows.append(row)
            open_quantity -= quantity
            if open_quantity > QUANTITY_EPSILON:
                continue

            episodes.append(
                _finalize_episode(
                    agent_id=agent_id,
                    symbol=symbol,
                    rows=episode_rows,
                    open_quantity=ZERO,
                )
            )
            episode_rows = []
            open_quantity = ZERO

        if (
            episode_rows
            and open_quantity > QUANTITY_EPSILON
        ):
            episodes.append(
                _finalize_episode(
                    agent_id=agent_id,
                    symbol=symbol,
                    rows=episode_rows,
                    open_quantity=open_quantity,
                )
            )

    return sorted(
        episodes,
        key=lambda item: (
            item["opened_at"],
            item["agent_id"],
            item["symbol"],
        ),
    )


def _episode_for_signal(
    episodes_by_key: dict[
        tuple[str, str],
        list[dict[str, Any]],
    ],
    signal: dict[str, Any],
) -> dict[str, Any] | None:
    key = (
        str(signal["agent_id"]),
        str(signal["symbol"]),
    )
    at = _time(signal["decision_timestamp"])
    for episode in episodes_by_key.get(key, []):
        if at < episode["opened_at"]:
            continue
        closed_at = episode.get("closed_at")
        if (
            closed_at is not None
            and at > closed_at
        ):
            continue
        return episode
    return None


def _agent_genome(
    signal: dict[str, Any],
) -> dict[str, Any]:
    strategy = signal.get("strategy_snapshot") or {}
    genome = (
        strategy.get("agent_genome")
        if isinstance(strategy, dict)
        else None
    )
    return (
        genome
        if isinstance(genome, dict)
        else {}
    )


def _risk_snapshot(
    signal: dict[str, Any],
) -> dict[str, Any]:
    snapshot = signal.get("risk_snapshot") or {}
    return (
        snapshot
        if isinstance(snapshot, dict)
        else {}
    )


def capacity_diagnostic(
    signal: dict[str, Any],
    *,
    fee_bps: Decimal,
) -> dict[str, Any]:
    """Reconstruct saved capacity inputs at the historical decision time."""

    risk_snapshot = _risk_snapshot(signal)
    genome = _agent_genome(signal)
    market_snapshot = (
        signal.get("market_snapshot") or {}
    )

    net_equity = _d(
        risk_snapshot.get("net_equity_usd")
    )
    cash_balance = _d(
        risk_snapshot.get("cash_balance_usd")
    )
    position_quantity = _d(
        risk_snapshot.get("position_quantity")
    )
    market_price = _d(
        market_snapshot.get("price_usd")
    )
    max_position_pct = _d(
        genome.get("max_position_pct"),
        "0.20",
    )
    risk_per_trade_pct = _d(
        genome.get("risk_per_trade_pct"),
        "0.01",
    )
    stop_loss_pct = _d(
        genome.get("stop_loss_pct"),
        "0.02",
    )

    existing_notional = (
        position_quantity * market_price
    )
    max_position_notional = (
        net_equity * max_position_pct
    )
    position_capacity = max(
        ZERO,
        max_position_notional - existing_notional,
    )
    risk_based_notional = (
        net_equity
        * risk_per_trade_pct
        / stop_loss_pct
        if stop_loss_pct > ZERO
        else ZERO
    )
    fee_ratio = max(ZERO, fee_bps) / BPS
    cash_capacity = (
        cash_balance / (ONE + fee_ratio)
        if cash_balance > ZERO
        else ZERO
    )

    reason = str(
        signal.get("risk_reason") or ""
    )
    bottleneck: str | None = None
    if reason == "insufficient_risk_capacity":
        capacities = {
            "POSITION_CAP": position_capacity,
            "RISK_BUDGET": risk_based_notional,
            "CASH": cash_capacity,
        }
        minimum = min(capacities.values())
        matches = [
            name
            for name, value in capacities.items()
            if (
                abs(value - minimum)
                <= CAPACITY_TOLERANCE_USD
            )
        ]
        bottleneck = (
            matches[0]
            if len(matches) == 1
            else "MULTIPLE_CONSTRAINTS"
        )

    return {
        "net_equity_at_block": _metric(net_equity),
        "cash_balance_at_block": _metric(
            cash_balance
        ),
        "position_quantity_at_block": _metric(
            position_quantity
        ),
        "market_price_at_block": _metric(
            market_price
        ),
        "max_position_pct": _metric(
            max_position_pct
        ),
        "risk_per_trade_pct": _metric(
            risk_per_trade_pct
        ),
        "stop_loss_pct": _metric(
            stop_loss_pct
        ),
        "position_capacity_remaining_usd": (
            _metric(position_capacity)
        ),
        "risk_based_notional_usd": _metric(
            risk_based_notional
        ),
        "cash_capacity_usd": _metric(
            cash_capacity
        ),
        "capacity_bottleneck": bottleneck,
    }


def build_blocked_signal_diagnostics(
    *,
    signals: Iterable[dict[str, Any]],
    episodes: Iterable[dict[str, Any]],
    forward_outcomes: dict[
        tuple[str, int],
        dict[str, Any],
    ],
    fee_bps: Decimal,
    horizons: Iterable[int] = (
        15,
        30,
        60,
        240,
    ),
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    episode_index: dict[
        tuple[str, str],
        list[dict[str, Any]],
    ] = defaultdict(list)
    for episode in episodes:
        episode_index[
            (
                str(episode["agent_id"]),
                str(episode["symbol"]),
            )
        ].append(episode)

    for rows in episode_index.values():
        rows.sort(
            key=lambda row: row["opened_at"]
        )

    diagnostics: list[dict[str, Any]] = []
    for signal in signals:
        reason = str(
            signal.get("risk_reason") or ""
        )
        if reason not in TARGET_BLOCK_REASONS:
            continue
        if (
            str(
                signal.get("action") or ""
            ).lower()
            != "buy"
        ):
            continue

        episode = _episode_for_signal(
            episode_index,
            signal,
        )
        if episode is None:
            continue

        saved_position_quantity = _d(
            _risk_snapshot(signal).get(
                "position_quantity"
            )
        )
        if saved_position_quantity <= ZERO:
            continue

        decision_id = str(
            signal["decision_id"]
        )
        outcomes: dict[str, Any] = {}
        for horizon in horizons:
            row = forward_outcomes.get(
                (decision_id, int(horizon))
            )
            if row is None:
                outcomes[str(horizon)] = None
                continue
            outcomes[str(horizon)] = {
                "forward_return_pct": str(
                    row["forward_return_pct"]
                ),
                "action_aligned_return_pct": (
                    str(
                        row[
                            "action_aligned_return_pct"
                        ]
                    )
                    if row.get(
                        "action_aligned_return_pct"
                    )
                    is not None
                    else None
                ),
                "mfe_pct": str(
                    row["mfe_pct"]
                ),
                "mae_pct": str(
                    row["mae_pct"]
                ),
                "future_direction": str(
                    row["future_direction"]
                ),
                "candle_samples": int(
                    row["candle_samples"]
                ),
                "barrier_outcomes": (
                    row.get("barrier_outcomes")
                    or {}
                ),
                "market_regime": (
                    row.get("market_regime")
                    or {}
                ),
            }

        diagnostics.append(
            {
                "blocked_decision_id": decision_id,
                "decision_timestamp": _time(
                    signal[
                        "decision_timestamp"
                    ]
                ).isoformat(),
                "agent_id": str(
                    signal["agent_id"]
                ),
                "symbol": str(
                    signal["symbol"]
                ),
                "parent_entry_trade_id": (
                    episode[
                        "parent_entry_trade_id"
                    ]
                ),
                "position_episode_opened_at": (
                    episode[
                        "opened_at"
                    ].isoformat()
                ),
                "position_episode_status": (
                    episode["status"]
                ),
                "risk_reason": reason,
                **capacity_diagnostic(
                    signal,
                    fee_bps=fee_bps,
                ),
                "forward_outcomes": outcomes,
            }
        )

    diagnostics.sort(
        key=lambda row: (
            row["decision_timestamp"],
            row["blocked_decision_id"],
        )
    )

    reason_counts = Counter(
        row["risk_reason"]
        for row in diagnostics
    )
    bottleneck_counts = Counter(
        row["capacity_bottleneck"]
        for row in diagnostics
        if row["capacity_bottleneck"]
    )
    symbols = Counter(
        row["symbol"]
        for row in diagnostics
    )
    with_forward = sum(
        1
        for row in diagnostics
        if any(
            outcome is not None
            for outcome
            in row[
                "forward_outcomes"
            ].values()
        )
    )
    summary = {
        "total_blocked_signals": len(
            diagnostics
        ),
        "unique_position_episodes": len(
            {
                row[
                    "parent_entry_trade_id"
                ]
                for row in diagnostics
            }
        ),
        "unique_agents": len(
            {
                row["agent_id"]
                for row in diagnostics
            }
        ),
        "blocked_with_forward_outcome_available": (
            with_forward
        ),
        "blocked_by_insufficient_risk_capacity": (
            reason_counts[
                "insufficient_risk_capacity"
            ]
        ),
        "blocked_by_trade_cooldown": (
            reason_counts["trade_cooldown"]
        ),
        "capacity_bottlenecks": {
            key: bottleneck_counts.get(
                key,
                0,
            )
            for key in (
                "POSITION_CAP",
                "RISK_BUDGET",
                "CASH",
                "MULTIPLE_CONSTRAINTS",
            )
        },
        "signals_by_symbol": dict(
            sorted(symbols.items())
        ),
    }
    return diagnostics, summary


def _fill_market_price(
    trade: dict[str, Any],
    *,
    slippage_bps: Decimal,
) -> Decimal:
    decision_snapshot = (
        trade.get(
            "decision_market_snapshot"
        )
        or {}
    )
    market_price = _d(
        decision_snapshot.get("price_usd")
    )
    if market_price > ZERO:
        return market_price

    fill_price = _d(
        trade.get("average_price")
    )
    ratio = max(
        ZERO,
        slippage_bps,
    ) / BPS
    side = str(
        trade.get("side") or ""
    ).lower()
    if (
        side == "sell"
        and ONE - ratio > ZERO
    ):
        return fill_price / (ONE - ratio)
    if side == "buy":
        return fill_price / (ONE + ratio)
    return fill_price


def _candidate_signals_for_episode(
    *,
    episode: dict[str, Any],
    signals: Iterable[dict[str, Any]],
    include_blocked_scale_ins: bool = True,
) -> list[dict[str, Any]]:
    actual_buy_decisions = set(
        episode["entry_decision_ids"]
    )
    opened_at = episode["opened_at"]
    closed_at = episode.get("closed_at")

    result: list[dict[str, Any]] = []
    for signal in signals:
        if (
            str(signal["agent_id"])
            != episode["agent_id"]
        ):
            continue
        if (
            str(signal["symbol"])
            != episode["symbol"]
        ):
            continue
        if (
            str(
                signal.get("action") or ""
            ).lower()
            != "buy"
        ):
            continue

        decision_id = str(
            signal["decision_id"]
        )
        at = _time(
            signal["decision_timestamp"]
        )
        if (
            decision_id
            not in actual_buy_decisions
            and at < opened_at
        ):
            continue
        if (
            closed_at is not None
            and at > closed_at
        ):
            continue

        reason = str(
            signal.get("risk_reason") or ""
        )
        if decision_id not in actual_buy_decisions:
            if not include_blocked_scale_ins:
                continue
            if reason not in TARGET_REPLAY_REASONS:
                continue
        result.append(signal)

    return sorted(
        result,
        key=lambda row: (
            _time(
                row["decision_timestamp"]
            ),
            str(row["decision_id"]),
        ),
    )


def _critic_multiplier(
    signal: dict[str, Any],
) -> Decimal:
    snapshot = _risk_snapshot(signal)
    if (
        str(
            snapshot.get(
                "critic_risk_level"
            )
            or ""
        ).strip().lower()
        != "high"
    ):
        return ONE
    return max(
        ZERO,
        min(
            ONE,
            _d(
                snapshot.get(
                    "critic_high_risk_size_multiplier"
                ),
                "0.50",
            ),
        ),
    )


def _cooldown_active(
    *,
    last_fill_at: datetime | None,
    now: datetime,
    genome: dict[str, Any],
) -> bool:
    if last_fill_at is None:
        return False
    cooldown_minutes = int(
        genome.get(
            "cooldown_minutes",
            30,
        )
    )
    return (
        (now - last_fill_at).total_seconds()
        < cooldown_minutes * 60
    )


def replay_scale_in_episode(
    *,
    episode: dict[str, Any],
    signals: Iterable[dict[str, Any]],
    tranche_pct: Decimal,
    fee_bps: Decimal,
    slippage_bps: Decimal,
    include_blocked_scale_ins: bool = True,
) -> dict[str, Any]:
    """Replay staged sizing while keeping the historical exit frozen.

    The first actual BUY and later qualifying BUY decisions are re-sized from
    scratch. The historical cooldown remains active. Decisions originally
    blocked by insufficient capacity or cooldown are reconsidered against the
    counterfactual state, but no other original rejection reason is bypassed.
    """

    if (
        tranche_pct <= ZERO
        or tranche_pct > ONE
    ):
        raise ValueError(
            "tranche_pct must be > 0 and <= 1"
        )

    candidate_signals = (
        _candidate_signals_for_episode(
            episode=episode,
            signals=signals,
            include_blocked_scale_ins=(
                include_blocked_scale_ins
            ),
        )
    )
    actual_buy_decisions = set(
        episode["entry_decision_ids"]
    )
    trade_rows = sorted(
        episode["trade_rows"],
        key=lambda row: (
            _time(row["created_at"]),
            str(row["id"]),
        ),
    )

    sim_quantity = ZERO
    sim_cost_basis = ZERO
    sim_cash_flow = ZERO
    total_fees = ZERO
    total_slippage = ZERO
    fills: list[dict[str, Any]] = []
    max_position_notional = ZERO
    equity_points: list[Decimal] = []
    last_sim_fill_at: datetime | None = None

    for signal in candidate_signals:
        at = _time(
            signal["decision_timestamp"]
        )
        risk_snapshot = _risk_snapshot(
            signal
        )
        genome = _agent_genome(signal)
        market_snapshot = (
            signal.get(
                "market_snapshot"
            )
            or {}
        )
        market_price = _d(
            market_snapshot.get("price_usd")
        )
        actual_cash = _d(
            risk_snapshot.get(
                "cash_balance_usd"
            )
        )
        actual_net_equity = _d(
            risk_snapshot.get(
                "net_equity_usd"
            )
        )
        actual_quantity = _d(
            risk_snapshot.get(
                "position_quantity"
            )
        )
        original_reason = str(
            signal.get("risk_reason") or ""
        )

        if (
            market_price <= ZERO
            or actual_cash < ZERO
            or actual_net_equity <= ZERO
        ):
            fills.append(
                {
                    "decision_id": str(
                        signal["decision_id"]
                    ),
                    "decision_timestamp": (
                        at.isoformat()
                    ),
                    "filled": False,
                    "skip_reason": (
                        "missing_historical_state"
                    ),
                    "original_risk_reason": (
                        original_reason
                    ),
                }
            )
            continue

        actual_cash_flow_before = sum(
            (
                _trade_cash_flow(row)
                for row in trade_rows
                if (
                    _time(
                        row["created_at"]
                    )
                    < at
                )
            ),
            ZERO,
        )
        counterfactual_cash_delta = (
            sim_cash_flow
            - actual_cash_flow_before
        )
        sim_cash = max(
            ZERO,
            actual_cash
            + counterfactual_cash_delta,
        )
        sim_net_equity = max(
            ZERO,
            actual_net_equity
            + counterfactual_cash_delta
            + (
                (
                    sim_quantity
                    - actual_quantity
                )
                * market_price
            ),
        )
        equity_points.append(
            sim_net_equity
        )

        if _cooldown_active(
            last_fill_at=last_sim_fill_at,
            now=at,
            genome=genome,
        ):
            fills.append(
                {
                    "decision_id": str(
                        signal["decision_id"]
                    ),
                    "decision_timestamp": (
                        at.isoformat()
                    ),
                    "filled": False,
                    "skip_reason": (
                        "counterfactual_trade_cooldown"
                    ),
                    "original_risk_reason": (
                        original_reason
                    ),
                }
            )
            continue

        max_position_pct = _d(
            genome.get(
                "max_position_pct"
            ),
            "0.20",
        )
        risk_per_trade_pct = _d(
            genome.get(
                "risk_per_trade_pct"
            ),
            "0.01",
        )
        stop_loss_pct = _d(
            genome.get("stop_loss_pct"),
            "0.02",
        )
        min_notional = _d(
            genome.get(
                "min_notional_usd"
            ),
            "5",
        )

        if stop_loss_pct <= ZERO:
            fills.append(
                {
                    "decision_id": str(
                        signal["decision_id"]
                    ),
                    "decision_timestamp": (
                        at.isoformat()
                    ),
                    "filled": False,
                    "skip_reason": (
                        "invalid_stop_loss"
                    ),
                    "original_risk_reason": (
                        original_reason
                    ),
                }
            )
            continue

        existing_notional = (
            sim_quantity * market_price
        )
        position_capacity = max(
            ZERO,
            (
                sim_net_equity
                * max_position_pct
            )
            - existing_notional,
        )
        risk_based_notional = (
            sim_net_equity
            * risk_per_trade_pct
            / stop_loss_pct
        )
        fee_ratio = (
            max(ZERO, fee_bps) / BPS
        )
        cash_capacity = (
            sim_cash / (ONE + fee_ratio)
            if sim_cash > ZERO
            else ZERO
        )
        tranche_capacity = (
            cash_capacity
            * tranche_pct
        )
        approved_notional = min(
            position_capacity,
            risk_based_notional,
            tranche_capacity,
        )
        approved_notional *= (
            _critic_multiplier(
                signal
            )
        )

        colony_max_exposure_pct = _d(
            risk_snapshot.get(
                "colony_max_total_exposure_pct"
            )
        )
        colony_current_equity = _d(
            risk_snapshot.get(
                "colony_current_net_equity_usd"
            )
        )
        actual_colony_exposure = _d(
            risk_snapshot.get(
                "colony_total_exposure_usd"
            )
        )
        skip_reason = ""
        if (
            approved_notional
            >= min_notional
            and colony_max_exposure_pct
            > ZERO
        ):
            sim_colony_exposure = max(
                ZERO,
                actual_colony_exposure
                + (
                    (
                        sim_quantity
                        - actual_quantity
                    )
                    * market_price
                ),
            )
            allowed_colony_exposure = (
                colony_current_equity
                * colony_max_exposure_pct
            )
            if (
                colony_current_equity
                <= ZERO
                or (
                    sim_colony_exposure
                    + approved_notional
                    > allowed_colony_exposure
                )
            ):
                approved_notional = ZERO
                skip_reason = (
                    "colony_total_exposure_guard"
                )

        if (
            approved_notional
            < min_notional
        ):
            fills.append(
                {
                    "decision_id": str(
                        signal["decision_id"]
                    ),
                    "decision_timestamp": (
                        at.isoformat()
                    ),
                    "filled": False,
                    "skip_reason": (
                        skip_reason
                        or "below_min_notional"
                    ),
                    "original_risk_reason": (
                        original_reason
                    ),
                    "position_capacity_usd": (
                        _metric(
                            position_capacity
                        )
                    ),
                    "risk_based_notional_usd": (
                        _metric(
                            risk_based_notional
                        )
                    ),
                    "cash_capacity_usd": (
                        _metric(
                            cash_capacity
                        )
                    ),
                    "tranche_capacity_usd": (
                        _metric(
                            tranche_capacity
                        )
                    ),
                }
            )
            continue

        slippage_ratio = (
            max(
                ZERO,
                slippage_bps,
            )
            / BPS
        )
        fill_price = (
            market_price
            * (ONE + slippage_ratio)
        )
        quantity = (
            approved_notional
            / fill_price
        )
        fee = (
            approved_notional
            * fee_ratio
        )
        required_cash = (
            approved_notional + fee
        )
        if (
            quantity <= ZERO
            or required_cash > sim_cash
        ):
            fills.append(
                {
                    "decision_id": str(
                        signal["decision_id"]
                    ),
                    "decision_timestamp": (
                        at.isoformat()
                    ),
                    "filled": False,
                    "skip_reason": (
                        "insufficient_counterfactual_cash"
                    ),
                    "original_risk_reason": (
                        original_reason
                    ),
                }
            )
            continue

        slippage_cost = (
            quantity
            * (
                fill_price
                - market_price
            )
        )
        sim_quantity += quantity
        sim_cost_basis += (
            quantity * fill_price
        )
        sim_cash_flow -= required_cash
        total_fees += fee
        total_slippage += (
            slippage_cost
        )
        last_sim_fill_at = at
        max_position_notional = max(
            max_position_notional,
            sim_quantity * market_price,
        )

        fills.append(
            {
                "decision_id": str(
                    signal["decision_id"]
                ),
                "decision_timestamp": (
                    at.isoformat()
                ),
                "filled": True,
                "original_risk_reason": (
                    original_reason
                ),
                "was_actual_buy": (
                    str(
                        signal["decision_id"]
                    )
                    in actual_buy_decisions
                ),
                "market_price_usd": (
                    _metric(
                        market_price
                    )
                ),
                "fill_price_usd": (
                    _metric(fill_price)
                ),
                "notional_usd": (
                    _metric(
                        approved_notional
                    )
                ),
                "quantity": _metric(
                    quantity
                ),
                "fee_usd": _metric(fee),
                "slippage_cost_usd": (
                    _metric(
                        slippage_cost
                    )
                ),
                "cash_after_usd": _metric(
                    sim_cash
                    - required_cash
                ),
                "position_quantity_after": (
                    _metric(
                        sim_quantity
                    )
                ),
                "average_entry_price_after_usd": (
                    _metric(
                        sim_cost_basis
                        / sim_quantity
                    )
                    if sim_quantity > ZERO
                    else None
                ),
                "position_capacity_before_usd": (
                    _metric(
                        position_capacity
                    )
                ),
                "risk_based_notional_usd": (
                    _metric(
                        risk_based_notional
                    )
                ),
                "tranche_capacity_usd": (
                    _metric(
                        tranche_capacity
                    )
                ),
            }
        )

    closed = (
        episode.get("status") == "closed"
        and bool(
            episode.get(
                "exit_trade_ids"
            )
        )
    )
    actual_pnl = episode.get(
        "actual_net_pnl_usd"
    )
    counterfactual_pnl: Decimal | None = None
    improvement: Decimal | None = None
    exit_details: dict[str, Any] | None = None

    if closed:
        final_sell = next(
            (
                row
                for row in reversed(
                    trade_rows
                )
                if (
                    str(
                        row.get("side")
                        or ""
                    ).lower()
                    == "sell"
                )
            ),
            None,
        )
        if final_sell is not None:
            market_price = (
                _fill_market_price(
                    final_sell,
                    slippage_bps=(
                        slippage_bps
                    ),
                )
            )
            slippage_ratio = (
                max(
                    ZERO,
                    slippage_bps,
                )
                / BPS
            )
            exit_fill_price = (
                market_price
                * (
                    ONE
                    - slippage_ratio
                )
            )
            exit_gross = (
                sim_quantity
                * exit_fill_price
            )
            exit_fee = (
                exit_gross
                * max(
                    ZERO,
                    fee_bps,
                )
                / BPS
            )
            exit_slippage = (
                sim_quantity
                * (
                    market_price
                    - exit_fill_price
                )
            )
            exit_cash = (
                exit_gross
                - exit_fee
            )
            sim_cash_flow += exit_cash
            total_fees += exit_fee
            total_slippage += (
                exit_slippage
            )
            counterfactual_pnl = (
                sim_cash_flow
            )
            if actual_pnl is not None:
                improvement = (
                    counterfactual_pnl
                    - _d(actual_pnl)
                )
            exit_details = {
                "decision_id": (
                    str(
                        final_sell[
                            "decision_id"
                        ]
                    )
                    if final_sell.get(
                        "decision_id"
                    )
                    else None
                ),
                "market_price_usd": (
                    _metric(
                        market_price
                    )
                ),
                "fill_price_usd": (
                    _metric(
                        exit_fill_price
                    )
                ),
                "quantity": _metric(
                    sim_quantity
                ),
                "gross_notional_usd": (
                    _metric(exit_gross)
                ),
                "fee_usd": _metric(
                    exit_fee
                ),
                "slippage_cost_usd": (
                    _metric(
                        exit_slippage
                    )
                ),
            }

    max_drawdown = ZERO
    peak_equity: Decimal | None = None
    for point in equity_points:
        if (
            peak_equity is None
            or point > peak_equity
        ):
            peak_equity = point
        if (
            peak_equity is not None
            and peak_equity > ZERO
        ):
            drawdown = (
                peak_equity - point
            ) / peak_equity
            max_drawdown = max(
                max_drawdown,
                drawdown,
            )

    extra_fills = sum(
        1
        for fill in fills
        if (
            fill.get("filled")
            is True
            and fill.get(
                "original_risk_reason"
            )
            in TARGET_REPLAY_REASONS
        )
    )

    initial_decision_id = (
        str(episode["entry_decision_ids"][0])
        if episode.get("entry_decision_ids")
        else None
    )
    initial_fill = next(
        (
            fill
            for fill in fills
            if (
                initial_decision_id is not None
                and fill.get("decision_id")
                == initial_decision_id
            )
        ),
        None,
    )
    initial_entry_filled = bool(
        initial_fill
        and initial_fill.get("filled") is True
    )
    evaluation_status = (
        "RULE_TESTED"
        if initial_entry_filled
        else "RULE_CANNOT_BE_RELIABLY_EVALUATED"
    )
    evaluation_reason = None
    if not initial_entry_filled:
        skip_reason = (
            initial_fill.get("skip_reason")
            if initial_fill
            else "initial_entry_missing"
        )
        evaluation_reason = (
            "INITIAL_ENTRY_BELOW_MIN_NOTIONAL"
            if skip_reason == "below_min_notional"
            else f"INITIAL_ENTRY_{str(skip_reason).upper()}"
        )
        counterfactual_pnl = None
        improvement = None

    return {
        "parent_entry_trade_id": (
            episode[
                "parent_entry_trade_id"
            ]
        ),
        "agent_id": episode[
            "agent_id"
        ],
        "symbol": episode["symbol"],
        "episode_status": (
            episode["status"]
        ),
        "opened_at": (
            episode[
                "opened_at"
            ].isoformat()
        ),
        "closed_at": (
            episode[
                "closed_at"
            ].isoformat()
            if episode.get(
                "closed_at"
            )
            is not None
            else None
        ),
        "tranche_pct": _metric(
            tranche_pct
        ),
        "mode": (
            "staged_plus_scale_in"
            if include_blocked_scale_ins
            else "staged_only"
        ),
        "evaluation_status": evaluation_status,
        "evaluation_reason": evaluation_reason,
        "initial_entry_filled": initial_entry_filled,
        "candidate_buy_signals": len(
            candidate_signals
        ),
        "counterfactual_fills": sum(
            1
            for fill in fills
            if (
                fill.get("filled")
                is True
            )
        ),
        "extra_scale_in_fills": (
            extra_fills
        ),
        "max_position_notional_usd": (
            _metric(
                max_position_notional
            )
        ),
        "max_decision_point_drawdown_pct": (
            _metric(
                max_drawdown
                * Decimal("100")
            )
        ),
        "total_exchange_fee_usd": (
            _metric(total_fees)
        ),
        "total_slippage_cost_usd": (
            _metric(
                total_slippage
            )
        ),
        "actual_net_pnl_usd": (
            _metric(
                _d(actual_pnl)
            )
            if actual_pnl
            is not None
            else None
        ),
        "counterfactual_net_pnl_usd": (
            _metric(
                counterfactual_pnl
            )
        ),
        "improvement_usd": (
            _metric(improvement)
        ),
        "fills": fills,
        "frozen_actual_exit": (
            exit_details
        ),
    }


def summarize_replay_variant(
    rows: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    items = list(rows)
    evaluable = [
        row
        for row in items
        if row.get("evaluation_status") == "RULE_TESTED"
    ]
    closed = [
        row
        for row in evaluable
        if row["counterfactual_net_pnl_usd"] is not None
    ]
    actual_total = sum(
        (_d(row["actual_net_pnl_usd"]) for row in closed),
        ZERO,
    )
    counterfactual_total = sum(
        (_d(row["counterfactual_net_pnl_usd"]) for row in closed),
        ZERO,
    )
    improvements = [
        _d(row["counterfactual_net_pnl_usd"])
        - _d(row["actual_net_pnl_usd"])
        for row in closed
    ]
    improved = sum(1 for value in improvements if value > ZERO)
    worsened = sum(1 for value in improvements if value < ZERO)
    reasons = Counter(
        str(row.get("evaluation_reason"))
        for row in items
        if row.get("evaluation_status")
        != "RULE_TESTED"
    )
    return {
        "episodes_total": len(items),
        "episodes_evaluable": len(evaluable),
        "episodes_not_evaluable": len(items) - len(evaluable),
        "not_evaluable_reasons": dict(sorted(reasons.items())),
        "episodes_closed_evaluated": len(closed),
        "episodes_open_incomplete": len(evaluable) - len(closed),
        "episodes_with_extra_fill": sum(
            1 for row in evaluable
            if row["extra_scale_in_fills"] > 0
        ),
        "total_counterfactual_fills": sum(
            int(row["counterfactual_fills"])
            for row in evaluable
        ),
        "total_extra_scale_in_fills": sum(
            int(row["extra_scale_in_fills"])
            for row in evaluable
        ),
        "actual_total_net_pnl_usd": _metric(actual_total),
        "counterfactual_total_net_pnl_usd": _metric(
            counterfactual_total
        ),
        "total_improvement_usd": _metric(
            counterfactual_total - actual_total
        ),
        "improved_episodes": improved,
        "worsened_episodes": worsened,
        "unchanged_episodes": (
            len(improvements) - improved - worsened
        ),
        "actual_winning_episodes": sum(
            1 for row in closed
            if _d(row["actual_net_pnl_usd"]) > ZERO
        ),
        "counterfactual_winning_episodes": sum(
            1 for row in closed
            if _d(row["counterfactual_net_pnl_usd"]) > ZERO
        ),
    }


def _paired_attribution(
    *,
    staged_only: list[dict[str, Any]],
    staged_plus_scale_in: list[dict[str, Any]],
) -> dict[str, Any]:
    only_by_id = {
        row["parent_entry_trade_id"]: row
        for row in staged_only
    }
    plus_by_id = {
        row["parent_entry_trade_id"]: row
        for row in staged_plus_scale_in
    }
    common_ids = sorted(
        set(only_by_id) & set(plus_by_id)
    )
    pairs: list[dict[str, Any]] = []
    for episode_id in common_ids:
        only = only_by_id[episode_id]
        plus = plus_by_id[episode_id]
        if (
            only.get("evaluation_status") != "RULE_TESTED"
            or plus.get("evaluation_status") != "RULE_TESTED"
            or only.get("counterfactual_net_pnl_usd") is None
            or plus.get("counterfactual_net_pnl_usd") is None
        ):
            continue
        actual = _d(only["actual_net_pnl_usd"])
        only_pnl = _d(only["counterfactual_net_pnl_usd"])
        plus_pnl = _d(plus["counterfactual_net_pnl_usd"])
        pairs.append(
            {
                "parent_entry_trade_id": episode_id,
                "actual_net_pnl_usd": _metric(actual),
                "staged_only_net_pnl_usd": _metric(only_pnl),
                "staged_plus_scale_in_net_pnl_usd": _metric(plus_pnl),
                "staged_sizing_effect_usd": _metric(
                    only_pnl - actual
                ),
                "pure_scale_in_effect_usd": _metric(
                    plus_pnl - only_pnl
                ),
            }
        )

    sizing_effects = [
        _d(row["staged_sizing_effect_usd"])
        for row in pairs
    ]
    scale_in_effects = [
        _d(row["pure_scale_in_effect_usd"])
        for row in pairs
    ]
    return {
        "paired_closed_episodes": len(pairs),
        "staged_sizing_effect_total_usd": _metric(
            sum(sizing_effects, ZERO)
        ),
        "pure_scale_in_effect_total_usd": _metric(
            sum(scale_in_effects, ZERO)
        ),
        "scale_in_improved_episodes": sum(
            1 for value in scale_in_effects if value > ZERO
        ),
        "scale_in_worsened_episodes": sum(
            1 for value in scale_in_effects if value < ZERO
        ),
        "scale_in_unchanged_episodes": sum(
            1 for value in scale_in_effects if value == ZERO
        ),
        "episodes": pairs,
    }


def run_scale_in_counterfactuals(
    *,
    episodes: Iterable[dict[str, Any]],
    signals: Iterable[dict[str, Any]],
    blocked_diagnostics: Iterable[
        dict[str, Any]
    ],
    tranche_pcts: Iterable[Decimal],
    fee_bps: Decimal,
    slippage_bps: Decimal,
) -> dict[str, Any]:
    episode_ids = {
        row["parent_entry_trade_id"]
        for row in blocked_diagnostics
    }
    relevant_episodes = [
        episode
        for episode in episodes
        if episode["parent_entry_trade_id"] in episode_ids
    ]
    all_signals = list(signals)

    variants: dict[str, Any] = {}
    for tranche_pct in tranche_pcts:
        staged_only = [
            replay_scale_in_episode(
                episode=episode,
                signals=all_signals,
                tranche_pct=tranche_pct,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                include_blocked_scale_ins=False,
            )
            for episode in relevant_episodes
        ]
        staged_plus_scale_in = [
            replay_scale_in_episode(
                episode=episode,
                signals=all_signals,
                tranche_pct=tranche_pct,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                include_blocked_scale_ins=True,
            )
            for episode in relevant_episodes
        ]
        only_summary = summarize_replay_variant(
            staged_only
        )
        plus_summary = summarize_replay_variant(
            staged_plus_scale_in
        )
        attribution = _paired_attribution(
            staged_only=staged_only,
            staged_plus_scale_in=staged_plus_scale_in,
        )
        key = (
            f"{format(tranche_pct * Decimal('100'), 'f')}pct"
        )

        not_evaluable = max(
            only_summary["episodes_not_evaluable"],
            plus_summary["episodes_not_evaluable"],
        )
        if not_evaluable == len(relevant_episodes):
            evaluation_status = (
                "RULE_CANNOT_BE_RELIABLY_EVALUATED"
            )
            reasons = Counter()
            reasons.update(
                only_summary["not_evaluable_reasons"]
            )
            reasons.update(
                plus_summary["not_evaluable_reasons"]
            )
            evaluation_reason = (
                "INITIAL_ENTRY_BELOW_MIN_NOTIONAL"
                if reasons.get(
                    "INITIAL_ENTRY_BELOW_MIN_NOTIONAL"
                )
                else "NO_EVALUABLE_POSITION_EPISODES"
            )
        else:
            evaluation_status = "RULE_TESTED"
            evaluation_reason = None

        variants[key] = {
            "evaluation_status": evaluation_status,
            "evaluation_reason": evaluation_reason,
            "staged_only": {
                "summary": only_summary,
                "episodes": staged_only,
            },
            "staged_plus_scale_in": {
                "summary": plus_summary,
                "episodes": staged_plus_scale_in,
            },
            "attribution": attribution,
        }

    return {
        "scope": (
            "position_sizing_only_actual_exit_frozen"
        ),
        "evidence_unit": "position_episode",
        "cooldown_policy": (
            "preserved_from_historical_genome"
        ),
        "comparison_design": (
            "actual_vs_staged_only_vs_staged_plus_scale_in"
        ),
        "variants": variants,
    }
