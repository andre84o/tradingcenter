from __future__ import annotations

import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from math import sqrt
from statistics import median
from typing import Any, Iterable

from app.services.research_entry_failure_adapter import (
    analyze_research_entry_failures,
)


DIAGNOSIS_VERSION = "research-candidate-failure-diagnosis-v1.1"
RECOMMENDATION_POLICY_VERSION = (
    "single-rule-counterfactual-priority-v1"
)
CAUSAL_EVIDENCE_NOT_TESTED = "not_tested"

ZERO = Decimal("0")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")


class ResearchCandidateDiagnosisError(RuntimeError):
    pass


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
    return format(
        value.quantize(Decimal("0.00000001")),
        "f",
    )


def _mean(values: Iterable[Decimal]) -> Decimal | None:
    rows = list(values)
    if not rows:
        return None
    return sum(rows, ZERO) / Decimal(len(rows))


def _median(values: Iterable[Decimal]) -> Decimal | None:
    rows = sorted(values)
    if not rows:
        return None
    return Decimal(str(median([float(value) for value in rows])))


def _rate(numerator: int, denominator: int) -> Decimal:
    if denominator <= 0:
        return ZERO
    return Decimal(numerator) / Decimal(denominator)


def _clamp01(value: Decimal | float | int) -> Decimal:
    parsed = Decimal(str(value))
    return max(ZERO, min(ONE, parsed))


def _safe_div(
    numerator: Decimal,
    denominator: Decimal,
) -> Decimal | None:
    if denominator == ZERO:
        return None
    return numerator / denominator


def _rule_identity(rule: dict[str, Any]) -> str:
    canonical = {
        "timeframe_minutes": rule.get("timeframe_minutes"),
        "feature": rule.get("feature"),
        "operator": rule.get("operator"),
        "value": rule.get("expected", rule.get("value")),
    }
    raw = json.dumps(
        canonical,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return sha256(raw.encode("utf-8")).hexdigest()[:16]


def _rule_shape(rule: dict[str, Any]) -> dict[str, Any]:
    return {
        "rule_id": _rule_identity(rule),
        "timeframe_minutes": int(
            rule.get("timeframe_minutes") or 0
        ),
        "feature": str(rule.get("feature") or ""),
        "operator": str(rule.get("operator") or "").lower(),
        "value": rule.get("expected", rule.get("value")),
    }


def _trade_return_pct(trade: dict[str, Any]) -> Decimal | None:
    pnl = _d(trade.get("net_pnl_usd"))
    entry = _d(trade.get("entry_fill_price_usd"))
    quantity = _d(trade.get("quantity"))
    if (
        pnl is None
        or entry is None
        or quantity is None
        or entry <= ZERO
        or quantity <= ZERO
    ):
        return None
    return pnl / (entry * quantity) * ONE_HUNDRED


def _trade_cost_pct(trade: dict[str, Any]) -> Decimal | None:
    entry = _d(trade.get("entry_fill_price_usd"))
    quantity = _d(trade.get("quantity"))
    fee = _d(trade.get("exchange_fee_usd")) or ZERO
    slippage = _d(trade.get("slippage_cost_usd")) or ZERO
    if (
        entry is None
        or quantity is None
        or entry <= ZERO
        or quantity <= ZERO
    ):
        return None
    return (fee + slippage) / (entry * quantity) * ONE_HUNDRED


def _threshold_margin(
    *,
    operator: str,
    actual: Decimal | None,
    expected: Decimal | None,
) -> Decimal | None:
    if actual is None or expected is None:
        return None
    if operator in {"lt", "lte"}:
        return expected - actual
    if operator in {"gt", "gte"}:
        return actual - expected
    return None


def _effect_size(
    winners: list[Decimal],
    losers: list[Decimal],
) -> Decimal | None:
    if len(winners) < 2 or len(losers) < 2:
        return None
    winner_mean = float(_mean(winners) or ZERO)
    loser_mean = float(_mean(losers) or ZERO)
    winner_variance = sum(
        (float(value) - winner_mean) ** 2
        for value in winners
    ) / (len(winners) - 1)
    loser_variance = sum(
        (float(value) - loser_mean) ** 2
        for value in losers
    ) / (len(losers) - 1)
    denominator = len(winners) + len(losers) - 2
    if denominator <= 0:
        return None
    pooled = sqrt(
        (
            (len(winners) - 1) * winner_variance
            + (len(losers) - 1) * loser_variance
        )
        / denominator
    )
    if pooled <= 0:
        return None

    # Positive means the feature value is higher in losing trades.
    return Decimal(str((loser_mean - winner_mean) / pooled))


def _correlation_with_loss(
    values: list[Decimal],
    losses: list[int],
) -> Decimal | None:
    if len(values) < 3 or len(values) != len(losses):
        return None
    x_mean = sum(values, ZERO) / Decimal(len(values))
    y_values = [Decimal(value) for value in losses]
    y_mean = sum(y_values, ZERO) / Decimal(len(y_values))

    numerator = sum(
        (x - x_mean) * (y - y_mean)
        for x, y in zip(values, y_values)
    )
    x_var = sum((x - x_mean) ** 2 for x in values)
    y_var = sum((y - y_mean) ** 2 for y in y_values)
    if x_var <= ZERO or y_var <= ZERO:
        return None
    return numerator / (x_var.sqrt() * y_var.sqrt())


def _aggregate_trade_group(
    trades: list[dict[str, Any]],
) -> dict[str, Any]:
    winners = [
        trade
        for trade in trades
        if trade["outcome"] == "winner"
    ]
    losers = [
        trade
        for trade in trades
        if trade["outcome"] == "loser"
    ]
    returns = [
        value
        for trade in trades
        if (value := trade.get("net_return_pct")) is not None
    ]
    holdings = [
        Decimal(str(trade["holding_minutes"]))
        for trade in trades
        if trade.get("holding_minutes") is not None
    ]
    mfe = [
        value
        for trade in trades
        if (value := trade.get("mfe_pct")) is not None
    ]
    mae = [
        value
        for trade in trades
        if (value := trade.get("mae_pct")) is not None
    ]
    return {
        "trade_count": len(trades),
        "winner_count": len(winners),
        "loser_count": len(losers),
        "win_rate": _metric(_rate(len(winners), len(trades))),
        "mean_net_return_pct": _metric(_mean(returns)),
        "median_net_return_pct": _metric(_median(returns)),
        "mean_holding_minutes": _metric(_mean(holdings)),
        "mean_mfe_pct": _metric(_mean(mfe)),
        "mean_mae_pct": _metric(_mean(mae)),
    }


def _flatten_checkpoint_trades(
    checkpoint_rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    trades: list[dict[str, Any]] = []
    windows: set[tuple[str, int]] = set()
    checkpoint_count = 0

    for row in checkpoint_rows:
        if str(row.get("checkpoint_kind")) != "walk_forward":
            continue
        payload = row.get("payload")
        if not isinstance(payload, dict):
            continue
        result = payload.get("result")
        if not isinstance(result, dict):
            continue
        strategy = result.get("strategy")
        if not isinstance(strategy, dict):
            continue
        audit = strategy.get("trade_audit")
        if not isinstance(audit, list):
            continue

        symbol = str(
            row.get("symbol")
            or strategy.get("symbol")
            or ""
        )
        window_index = int(row.get("window_index") or 0)
        windows.add((symbol, window_index))
        checkpoint_count += 1
        retrospective_regime = (
            result.get("regime")
            if isinstance(result.get("regime"), dict)
            else {}
        )

        for trade_index, raw in enumerate(audit, start=1):
            if not isinstance(raw, dict):
                continue
            pnl = _d(raw.get("net_pnl_usd")) or ZERO
            path = (
                raw.get("path_metrics")
                if isinstance(raw.get("path_metrics"), dict)
                else {}
            )
            entry_regime = (
                raw.get("entry_market_regime")
                if isinstance(
                    raw.get("entry_market_regime"),
                    dict,
                )
                else {}
            )
            entry_snapshot = (
                raw.get("entry_strategy_snapshot")
                if isinstance(
                    raw.get("entry_strategy_snapshot"),
                    dict,
                )
                else {}
            )
            exit_snapshot = (
                raw.get("exit_strategy_snapshot")
                if isinstance(
                    raw.get("exit_strategy_snapshot"),
                    dict,
                )
                else {}
            )
            post_exit = (
                raw.get("post_exit")
                if isinstance(raw.get("post_exit"), dict)
                else {}
            )
            trades.append(
                {
                    "trade_key": (
                        f"{symbol}:{window_index}:{trade_index}"
                    ),
                    "symbol": symbol,
                    "window_index": window_index,
                    "outcome": (
                        "winner" if pnl > ZERO else "loser"
                    ),
                    "net_pnl_usd": pnl,
                    "net_return_pct": _trade_return_pct(raw),
                    "holding_minutes": raw.get("holding_minutes"),
                    "exit_time": str(
                        raw.get("exit_time") or ""
                    ),
                    "exit_reason": str(
                        raw.get("exit_reason") or "unknown"
                    ),
                    "mfe_pct": _d(path.get("mfe_pct")),
                    "mae_pct": _d(path.get("mae_pct")),
                    "mfe_r": _d(path.get("mfe_r")),
                    "mae_r": _d(path.get("mae_r")),
                    "total_cost_pct": _trade_cost_pct(raw),
                    "entry_regime": entry_regime,
                    "entry_strategy_snapshot": entry_snapshot,
                    "exit_strategy_snapshot": exit_snapshot,
                    "entry_failure_context": (
                        raw.get("entry_failure_context")
                        if isinstance(
                            raw.get("entry_failure_context"),
                            dict,
                        )
                        else None
                    ),
                    "post_exit": post_exit,
                    "retrospective_window_regime": (
                        retrospective_regime
                    ),
                }
            )

    return trades, {
        "walk_forward_checkpoints": checkpoint_count,
        "windows": len(windows),
        "symbols": sorted(
            {
                symbol
                for symbol, _ in windows
                if symbol
            }
        ),
    }


def _rule_observations(
    trades: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trade in trades:
        snapshot = trade["entry_strategy_snapshot"]
        rules = (
            snapshot.get("entry_rules")
            if isinstance(snapshot.get("entry_rules"), list)
            else []
        )
        for raw in rules:
            if not isinstance(raw, dict):
                continue
            shape = _rule_shape(raw)
            actual = _d(raw.get("actual"))
            expected = _d(shape["value"])
            groups[shape["rule_id"]].append(
                {
                    **shape,
                    "actual_raw": raw.get("actual"),
                    "actual": actual,
                    "margin": _threshold_margin(
                        operator=shape["operator"],
                        actual=actual,
                        expected=expected,
                    ),
                    "passed": bool(raw.get("passed")),
                    "outcome": trade["outcome"],
                    "symbol": trade["symbol"],
                    "window_index": trade["window_index"],
                    "net_return_pct": trade["net_return_pct"],
                }
            )
    return groups


def _directional_stability(
    observations: list[dict[str, Any]],
    *,
    key_fields: tuple[str, ...],
    aggregate_delta: Decimal,
) -> dict[str, Any]:
    grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = (
        defaultdict(list)
    )
    for row in observations:
        grouped[
            tuple(row.get(field) for field in key_fields)
        ].append(row)

    evaluated = 0
    consistent = 0
    details: list[dict[str, Any]] = []
    for key, rows in sorted(
        grouped.items(),
        key=lambda item: tuple(str(value) for value in item[0]),
    ):
        winners = [
            row["actual"]
            for row in rows
            if row["outcome"] == "winner"
            and row["actual"] is not None
        ]
        losers = [
            row["actual"]
            for row in rows
            if row["outcome"] == "loser"
            and row["actual"] is not None
        ]
        if len(winners) < 2 or len(losers) < 2:
            continue
        local_delta = (_mean(losers) or ZERO) - (
            _mean(winners) or ZERO
        )
        same_direction = (
            aggregate_delta == ZERO
            or local_delta == ZERO
            or (
                aggregate_delta > ZERO
                and local_delta > ZERO
            )
            or (
                aggregate_delta < ZERO
                and local_delta < ZERO
            )
        )
        evaluated += 1
        consistent += int(same_direction)
        details.append(
            {
                "group": [
                    str(value) for value in key
                ],
                "loss_minus_win_mean": _metric(local_delta),
                "direction_consistent": same_direction,
            }
        )

    rate = _rate(consistent, evaluated)
    return {
        "evaluated_groups": evaluated,
        "consistent_groups": consistent,
        "consistency_rate": _metric(rate),
        "details": details,
    }


def _analyze_rules(
    trades: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    groups = _rule_observations(trades)
    behaviors: list[dict[str, Any]] = []
    associations: list[dict[str, Any]] = []

    for rule_id, rows in sorted(groups.items()):
        base = {
            key: rows[0][key]
            for key in (
                "rule_id",
                "timeframe_minutes",
                "feature",
                "operator",
                "value",
            )
        }
        actual_present = [
            row for row in rows
            if row.get("actual_raw") is not None
        ]
        numeric = [
            row for row in rows
            if row["actual"] is not None
        ]
        winners = [
            row["actual"]
            for row in numeric
            if row["outcome"] == "winner"
        ]
        losers = [
            row["actual"]
            for row in numeric
            if row["outcome"] == "loser"
        ]
        winner_margins = [
            row["margin"]
            for row in numeric
            if row["outcome"] == "winner"
            and row["margin"] is not None
        ]
        loser_margins = [
            row["margin"]
            for row in numeric
            if row["outcome"] == "loser"
            and row["margin"] is not None
        ]
        numeric_values = [
            row["actual"] for row in numeric
        ]
        unique_actual = {
            str(row.get("actual_raw"))
            for row in actual_present
        }

        behavior = {
            **base,
            "observations": len(rows),
            "actual_coverage": _metric(
                _rate(len(actual_present), len(trades))
            ),
            "numeric_coverage": _metric(
                _rate(len(numeric), len(trades))
            ),
            "all_entry_observations_passed": all(
                bool(row["passed"]) for row in rows
            ),
            "unique_actual_values": len(unique_actual),
            "winner_samples": len(winners),
            "loser_samples": len(losers),
            "winner_mean": _metric(_mean(winners)),
            "loser_mean": _metric(_mean(losers)),
            "winner_median": _metric(_median(winners)),
            "loser_median": _metric(_median(losers)),
            "winner_threshold_margin_mean": _metric(
                _mean(winner_margins)
            ),
            "loser_threshold_margin_mean": _metric(
                _mean(loser_margins)
            ),
            "interpretation": (
                "Entry rules are AND-gates; counts alone are "
                "not diagnostic. Compare values and threshold "
                "margins between winners and losers."
            ),
        }
        behaviors.append(behavior)

        if len(winners) < 2 or len(losers) < 2:
            associations.append(
                {
                    **base,
                    "status": "insufficient_numeric_samples",
                    "coverage": behavior["numeric_coverage"],
                }
            )
            continue

        effect = _effect_size(winners, losers)
        correlation = _correlation_with_loss(
            numeric_values,
            [
                1 if row["outcome"] == "loser" else 0
                for row in numeric
            ],
        )
        if effect is None or correlation is None:
            associations.append(
                {
                    **base,
                    "status": "not_informative_at_entry",
                    "coverage": behavior["numeric_coverage"],
                    "reason": "constant_or_zero_variance_feature",
                }
            )
            continue

        aggregate_delta = (
            (_mean(losers) or ZERO)
            - (_mean(winners) or ZERO)
        )
        window_stability = _directional_stability(
            numeric,
            key_fields=("symbol", "window_index"),
            aggregate_delta=aggregate_delta,
        )
        symbol_stability = _directional_stability(
            numeric,
            key_fields=("symbol",),
            aggregate_delta=aggregate_delta,
        )
        associations.append(
            {
                **base,
                "status": "association_only",
                "source": "entry_rule_actual",
                "coverage": behavior["numeric_coverage"],
                "winner_samples": len(winners),
                "loser_samples": len(losers),
                "winner_mean": behavior["winner_mean"],
                "loser_mean": behavior["loser_mean"],
                "loss_minus_win_mean": _metric(
                    aggregate_delta
                ),
                "correlation_with_loss": _metric(
                    correlation
                ),
                "loss_effect_size": _metric(effect),
                "window_stability": window_stability,
                "cross_symbol_consistency": (
                    symbol_stability
                ),
                "causal_interpretation_allowed": False,
            }
        )

    return behaviors, associations


def _regime_name(trade: dict[str, Any]) -> str:
    regime = trade.get("entry_regime") or {}
    value = (
        regime.get("primary_regime")
        or regime.get("regime")
        or "unknown"
    )
    return str(value).strip().lower() or "unknown"


def _group_analysis(
    trades: list[dict[str, Any]],
    *,
    key_fn,
) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for trade in trades:
        groups[str(key_fn(trade))].append(trade)
    return {
        key: _aggregate_trade_group(rows)
        for key, rows in sorted(groups.items())
    }


def _mfe_mae_analysis(
    trades: list[dict[str, Any]],
) -> dict[str, Any]:
    def metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
        mfe = [
            row["mfe_pct"]
            for row in rows
            if row["mfe_pct"] is not None
        ]
        mae = [
            row["mae_pct"]
            for row in rows
            if row["mae_pct"] is not None
        ]
        return {
            "samples": len(rows),
            "mfe_coverage": _metric(
                _rate(len(mfe), len(rows))
            ),
            "mae_coverage": _metric(
                _rate(len(mae), len(rows))
            ),
            "mean_mfe_pct": _metric(_mean(mfe)),
            "median_mfe_pct": _metric(_median(mfe)),
            "mean_mae_pct": _metric(_mean(mae)),
            "median_mae_pct": _metric(_median(mae)),
        }

    losers = [
        trade for trade in trades
        if trade["outcome"] == "loser"
    ]
    recovered_cost = 0
    eligible_cost = 0
    for trade in losers:
        mfe = trade.get("mfe_pct")
        cost = trade.get("total_cost_pct")
        if mfe is None or cost is None:
            continue
        eligible_cost += 1
        recovered_cost += int(mfe > cost)

    return {
        "all": metrics(trades),
        "winners": metrics(
            [
                trade for trade in trades
                if trade["outcome"] == "winner"
            ]
        ),
        "losers": metrics(losers),
        "losses_that_moved_beyond_total_cost_intratrade": {
            "eligible_losses": eligible_cost,
            "count": recovered_cost,
            "rate": _metric(
                _rate(recovered_cost, eligible_cost)
            ),
            "interpretation": (
                "Retrospective path diagnostic only. A losing "
                "trade having positive MFE beyond costs does not "
                "prove the loss was avoidable."
            ),
        },
    }


def _exit_snapshot_evidence(
    trade: dict[str, Any],
) -> dict[str, Any]:
    snapshot = (
        trade.get("exit_strategy_snapshot")
        if isinstance(
            trade.get("exit_strategy_snapshot"),
            dict,
        )
        else {}
    )
    audit = (
        snapshot.get("audit")
        if isinstance(snapshot.get("audit"), dict)
        else {}
    )
    rules = (
        snapshot.get("exit_rules")
        if isinstance(snapshot.get("exit_rules"), list)
        else []
    )
    rules = [
        rule
        for rule in rules
        if isinstance(rule, dict)
    ]
    point_in_time = audit.get("point_in_time") is True
    as_of = str(audit.get("as_of") or "")
    exit_time = str(trade.get("exit_time") or "")
    timestamp_aligned = bool(
        point_in_time
        and as_of
        and exit_time
        and as_of == exit_time
    )
    return {
        "snapshot_available": bool(snapshot),
        "point_in_time": point_in_time,
        "timestamp_aligned": timestamp_aligned,
        "rules": rules,
        "exact_rule_values_available": bool(
            timestamp_aligned and rules
        ),
    }


def _exit_rule_attribution(
    trades: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for trade in trades:
        evidence = _exit_snapshot_evidence(trade)
        if not evidence["exact_rule_values_available"]:
            continue

        for raw in evidence["rules"]:
            shape = _rule_shape(raw)
            actual = _d(raw.get("actual"))
            expected = _d(shape["value"])
            groups[shape["rule_id"]].append(
                {
                    **shape,
                    "actual_raw": raw.get("actual"),
                    "actual": actual,
                    "margin": _threshold_margin(
                        operator=shape["operator"],
                        actual=actual,
                        expected=expected,
                    ),
                    "passed": bool(raw.get("passed")),
                    "outcome": trade["outcome"],
                    "exit_reason": trade["exit_reason"],
                    "symbol": trade["symbol"],
                    "window_index": trade["window_index"],
                }
            )

    output: list[dict[str, Any]] = []
    for rule_id, rows in sorted(groups.items()):
        base = {
            key: rows[0][key]
            for key in (
                "rule_id",
                "timeframe_minutes",
                "feature",
                "operator",
                "value",
            )
        }
        passed = [
            row for row in rows if row["passed"]
        ]
        winners = [
            row
            for row in rows
            if row["outcome"] == "winner"
        ]
        losers = [
            row
            for row in rows
            if row["outcome"] == "loser"
        ]
        winner_passed = [
            row for row in winners if row["passed"]
        ]
        loser_passed = [
            row for row in losers if row["passed"]
        ]
        numeric = [
            row for row in rows
            if row["actual"] is not None
        ]
        numeric_values = [
            row["actual"] for row in numeric
        ]
        margins = [
            row["margin"]
            for row in rows
            if row["margin"] is not None
        ]

        by_exit_reason: dict[str, Any] = {}
        exit_reasons = sorted(
            {str(row["exit_reason"]) for row in rows}
        )
        for reason in exit_reasons:
            reason_rows = [
                row
                for row in rows
                if row["exit_reason"] == reason
            ]
            reason_passed = [
                row
                for row in reason_rows
                if row["passed"]
            ]
            by_exit_reason[reason] = {
                "observations": len(reason_rows),
                "passed_count": len(reason_passed),
                "passed_rate": _metric(
                    _rate(
                        len(reason_passed),
                        len(reason_rows),
                    )
                ),
            }

        output.append(
            {
                **base,
                "observations": len(rows),
                "passed_count": len(passed),
                "passed_rate": _metric(
                    _rate(len(passed), len(rows))
                ),
                "winner_observations": len(winners),
                "winner_passed_count": len(
                    winner_passed
                ),
                "winner_passed_rate": _metric(
                    _rate(
                        len(winner_passed),
                        len(winners),
                    )
                ),
                "loser_observations": len(losers),
                "loser_passed_count": len(
                    loser_passed
                ),
                "loser_passed_rate": _metric(
                    _rate(
                        len(loser_passed),
                        len(losers),
                    )
                ),
                "numeric_coverage": _metric(
                    _rate(len(numeric), len(rows))
                ),
                "actual_mean": _metric(
                    _mean(numeric_values)
                ),
                "actual_median": _metric(
                    _median(numeric_values)
                ),
                "threshold_margin_mean": _metric(
                    _mean(margins)
                ),
                "by_exit_reason": by_exit_reason,
                "evidence_type": (
                    "point_in_time_exit_rule_observation"
                ),
                "causal_interpretation_allowed": False,
            }
        )

    return output


def _avoidable_loss_analysis(
    trades: list[dict[str, Any]],
) -> dict[str, Any]:
    assessments: list[dict[str, Any]] = []
    not_assessable = 0
    not_supported = 0
    counterfactual_required = 0

    losers = [
        trade
        for trade in trades
        if trade["outcome"] == "loser"
    ]

    for trade in losers:
        evidence = _exit_snapshot_evidence(trade)
        mfe = trade.get("mfe_pct")
        cost = trade.get("total_cost_pct")
        path_available = (
            mfe is not None and cost is not None
        )
        moved_beyond_cost = bool(
            path_available and mfe > cost
        )
        triggered_rules = [
            _rule_shape(rule)
            for rule in evidence["rules"]
            if bool(rule.get("passed"))
        ]
        post = trade.get("post_exit") or {}
        post_60 = (
            post.get("60")
            if isinstance(post.get("60"), dict)
            else {}
        )
        post_240 = (
            post.get("240")
            if isinstance(post.get("240"), dict)
            else {}
        )

        if (
            not evidence["exact_rule_values_available"]
            or not path_available
        ):
            status = "not_assessable"
            reason = (
                "missing_exact_exit_rule_or_path_evidence"
            )
            not_assessable += 1
        elif moved_beyond_cost:
            status = "counterfactual_required"
            reason = (
                "loss_had_intratrade_favorable_excursion_"
                "beyond_cost_but_observational_exit_state_"
                "cannot_prove_an_earlier_exit_was_better"
            )
            counterfactual_required += 1
        else:
            status = "not_supported"
            reason = (
                "no_intratrade_favorable_excursion_beyond_"
                "total_cost"
            )
            not_supported += 1

        assessments.append(
            {
                "trade_key": trade["trade_key"],
                "symbol": trade["symbol"],
                "window_index": trade["window_index"],
                "exit_reason": trade["exit_reason"],
                "status": status,
                "avoidable_loss_proven": False,
                "reason": reason,
                "point_in_time_exit_evidence": bool(
                    evidence["exact_rule_values_available"]
                ),
                "triggered_exit_rules": triggered_rules,
                "mfe_pct": _metric(mfe),
                "total_cost_pct": _metric(cost),
                "moved_beyond_total_cost_intratrade": (
                    moved_beyond_cost
                ),
                "post_exit_60m_max_up_pct": (
                    post_60.get("max_up_pct")
                    if post_60.get("available")
                    else None
                ),
                "post_exit_240m_max_up_pct": (
                    post_240.get("max_up_pct")
                    if post_240.get("available")
                    else None
                ),
            }
        )

    return {
        "policy_version": (
            "avoidable-loss-point-in-time-v1"
        ),
        "losing_trades": len(losers),
        "proven_count": 0,
        "counterfactual_required_count": (
            counterfactual_required
        ),
        "not_supported_count": not_supported,
        "not_assessable_count": not_assessable,
        "assessments": assessments,
        "interpretation": (
            "Point-in-time exit state and path data can identify "
            "losses worth counterfactual testing, but cannot by "
            "themselves prove that a loss was avoidable. "
            "avoidable_loss_proven remains false until a frozen "
            "counterfactual exit replay demonstrates improvement."
        ),
    }


def _exit_analysis(
    trades: list[dict[str, Any]],
) -> dict[str, Any]:
    grouped = _group_analysis(
        trades,
        key_fn=lambda trade: trade["exit_reason"],
    )
    reasons: dict[str, Any] = {}
    for reason, stats in grouped.items():
        rows = [
            trade
            for trade in trades
            if trade["exit_reason"] == reason
        ]
        post60 = []
        post240 = []
        for trade in rows:
            post = trade.get("post_exit") or {}
            for horizon, target in (
                ("60", post60),
                ("240", post240),
            ):
                detail = post.get(horizon)
                if (
                    isinstance(detail, dict)
                    and detail.get("available")
                ):
                    value = _d(detail.get("max_up_pct"))
                    if value is not None:
                        target.append(value)
        reasons[reason] = {
            **stats,
            "post_exit_60m_mean_max_up_pct": _metric(
                _mean(post60)
            ),
            "post_exit_240m_mean_max_up_pct": _metric(
                _mean(post240)
            ),
            "post_exit_60m_coverage": _metric(
                _rate(len(post60), len(rows))
            ),
            "post_exit_240m_coverage": _metric(
                _rate(len(post240), len(rows))
            ),
        }

    entry_definition_count = sum(
        1
        for trade in trades
        if isinstance(
            trade["entry_strategy_snapshot"].get(
                "exit_rules"
            ),
            list,
        )
    )
    evidence = [
        _exit_snapshot_evidence(trade)
        for trade in trades
    ]
    snapshot_count = sum(
        int(item["snapshot_available"])
        for item in evidence
    )
    point_in_time_count = sum(
        int(item["point_in_time"])
        for item in evidence
    )
    timestamp_aligned_count = sum(
        int(item["timestamp_aligned"])
        for item in evidence
    )
    exact_rule_count = sum(
        int(item["exact_rule_values_available"])
        for item in evidence
    )
    triggered_trade_count = sum(
        1
        for item in evidence
        if item["exact_rule_values_available"]
        and any(
            bool(rule.get("passed"))
            for rule in item["rules"]
        )
    )

    return {
        "by_exit_reason": reasons,
        "exit_rule_value_at_exit_available": (
            exact_rule_count > 0
        ),
        "exit_strategy_snapshot_coverage": _metric(
            _rate(snapshot_count, len(trades))
        ),
        "point_in_time_exit_snapshot_coverage": _metric(
            _rate(point_in_time_count, len(trades))
        ),
        "timestamp_aligned_exit_snapshot_coverage": _metric(
            _rate(timestamp_aligned_count, len(trades))
        ),
        "exact_exit_rule_value_coverage": _metric(
            _rate(exact_rule_count, len(trades))
        ),
        "entry_snapshot_exit_rule_definition_coverage": (
            _metric(
                _rate(
                    entry_definition_count,
                    len(trades),
                )
            )
        ),
        "exit_rule_triggered_trade_count": (
            triggered_trade_count
        ),
        "rule_attribution": _exit_rule_attribution(
            trades
        ),
        "avoidable_loss": _avoidable_loss_analysis(
            trades
        ),
        "limitation": (
            "Exit-rule attribution is observational point-in-time "
            "evidence. It can identify which exact registered exit "
            "rules were true at the realized exit, but it does not "
            "prove an earlier or alternative exit would improve PnL."
        ),
    }

def _association_component(
    association: dict[str, Any],
    key: str,
) -> Decimal:
    if key == "window_stability":
        value = (
            association.get("window_stability") or {}
        ).get("consistency_rate")
    elif key == "cross_symbol_consistency":
        value = (
            association.get(
                "cross_symbol_consistency"
            )
            or {}
        ).get("consistency_rate")
    else:
        value = association.get(key)
    return _clamp01(_d(value) or ZERO)


def _diagnosis_confidence(
    *,
    trades: list[dict[str, Any]],
    meta: dict[str, Any],
    behaviors: list[dict[str, Any]],
    associations: list[dict[str, Any]],
) -> dict[str, Any]:
    informative = [
        item
        for item in associations
        if item.get("status") == "association_only"
    ]
    rule_coverages = [
        _d(item.get("actual_coverage")) or ZERO
        for item in behaviors
    ]
    coverage = (
        _mean(rule_coverages) or ZERO
        if rule_coverages
        else ZERO
    )
    path_coverage = _rate(
        sum(
            1
            for trade in trades
            if trade.get("mfe_pct") is not None
            and trade.get("mae_pct") is not None
        ),
        len(trades),
    )
    regime_coverage = _rate(
        sum(
            1
            for trade in trades
            if _regime_name(trade) != "unknown"
        ),
        len(trades),
    )
    sample_score = _clamp01(
        Decimal(len(trades)) / Decimal("1000")
    )
    window_score = _clamp01(
        Decimal(int(meta.get("windows") or 0))
        / Decimal("24")
    )
    stability = (
        _mean(
            _association_component(
                item,
                "window_stability",
            )
            for item in informative
        )
        or ZERO
    )
    cross_symbol = (
        _mean(
            _association_component(
                item,
                "cross_symbol_consistency",
            )
            for item in informative
        )
        or ZERO
    )
    effect_strength = (
        _mean(
            _clamp01(
                abs(
                    _d(
                        item.get(
                            "loss_effect_size"
                        )
                    )
                    or ZERO
                )
            )
            for item in informative
        )
        or ZERO
    )
    missing_feature_rate = ONE - coverage

    components = {
        "sample_size": sample_score,
        "coverage": coverage,
        "number_of_windows": window_score,
        "cross_symbol_consistency": cross_symbol,
        "regime_coverage": regime_coverage,
        "effect_size": effect_strength,
        "window_stability": stability,
        "path_metric_coverage": path_coverage,
    }
    weights = {
        "sample_size": Decimal("0.15"),
        "coverage": Decimal("0.15"),
        "number_of_windows": Decimal("0.10"),
        "cross_symbol_consistency": Decimal("0.10"),
        "regime_coverage": Decimal("0.10"),
        "effect_size": Decimal("0.10"),
        "window_stability": Decimal("0.20"),
        "path_metric_coverage": Decimal("0.10"),
    }
    score = sum(
        components[key] * weights[key]
        for key in weights
    )
    level = (
        "high"
        if score >= Decimal("0.75")
        else (
            "moderate"
            if score >= Decimal("0.50")
            else "low"
        )
    )
    return {
        "score": _metric(score),
        "level": level,
        "components": {
            key: _metric(value)
            for key, value in components.items()
        },
        "missing_feature_rate": _metric(
            missing_feature_rate
        ),
        "reasons": {
            "trade_count": len(trades),
            "walk_forward_windows": int(
                meta.get("windows") or 0
            ),
            "symbols": meta.get("symbols") or [],
            "informative_feature_associations": len(
                informative
            ),
        },
        "interpretation": (
            "Confidence describes reliability of the diagnosis "
            "inputs and directional associations. It is not a "
            "probability that a proposed rule change will work."
        ),
    }


def _evidence_strength(
    association: dict[str, Any],
    trade_count: int,
) -> tuple[Decimal, str]:
    coverage = _association_component(
        association,
        "coverage",
    )
    stability = _association_component(
        association,
        "window_stability",
    )
    cross_symbol = _association_component(
        association,
        "cross_symbol_consistency",
    )
    sample = _clamp01(
        Decimal(trade_count) / Decimal("500")
    )
    effect = _clamp01(
        abs(
            _d(association.get("loss_effect_size"))
            or ZERO
        )
    )
    score = (
        coverage
        + stability
        + cross_symbol
        + sample
        + effect
    ) / Decimal("5")
    level = (
        "strong"
        if score >= Decimal("0.75")
        else (
            "moderate"
            if score >= Decimal("0.50")
            else "weak"
        )
    )
    return score, level


def _structured_rule(
    association: dict[str, Any],
    *,
    value: Any,
) -> dict[str, Any]:
    return {
        "timeframe_minutes": int(
            association.get("timeframe_minutes") or 0
        ),
        "feature": str(
            association.get("feature") or ""
        ),
        "operator": str(
            association.get("operator") or ""
        ),
        "value": value,
    }


def _counterfactual_recommendations(
    *,
    associations: list[dict[str, Any]],
    trade_count: int,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for association in associations:
        if association.get("status") != "association_only":
            continue
        operator = str(
            association.get("operator") or ""
        ).lower()
        if operator not in {"lt", "lte", "gt", "gte"}:
            continue

        baseline = _d(association.get("value"))
        winner_mean = _d(association.get("winner_mean"))
        loser_mean = _d(association.get("loser_mean"))
        coverage = _association_component(
            association,
            "coverage",
        )
        stability = _association_component(
            association,
            "window_stability",
        )
        cross_symbol = _association_component(
            association,
            "cross_symbol_consistency",
        )
        effect = _d(
            association.get("loss_effect_size")
        )
        correlation = _d(
            association.get("correlation_with_loss")
        )
        if (
            baseline is None
            or winner_mean is None
            or loser_mean is None
            or effect is None
            or correlation is None
            or coverage < Decimal("0.60")
            or stability < Decimal("0.50")
        ):
            continue

        tighter_supported = (
            (
                operator in {"lt", "lte"}
                and winner_mean < loser_mean
            )
            or (
                operator in {"gt", "gte"}
                and winner_mean > loser_mean
            )
        )
        if not tighter_supported:
            continue

        proposed = (
            winner_mean + loser_mean
        ) / Decimal("2")
        moves_inward = (
            (
                operator in {"lt", "lte"}
                and proposed < baseline
            )
            or (
                operator in {"gt", "gte"}
                and proposed > baseline
            )
        )
        if not moves_inward:
            continue

        evidence_score, evidence_level = (
            _evidence_strength(
                association,
                trade_count,
            )
        )
        expected_improvement_proxy = _clamp01(
            (
                _clamp01(abs(effect))
                + _clamp01(abs(correlation))
            )
            / Decimal("2")
        )
        cost_factor = ONE
        priority_score = (
            evidence_score
            * coverage
            * stability
            * cross_symbol
            * expected_improvement_proxy
            / cost_factor
        )
        baseline_rule = _structured_rule(
            association,
            value=association.get("value"),
        )
        proposed_rule = _structured_rule(
            association,
            value=_metric(proposed),
        )
        raw_key = json.dumps(
            {
                "baseline": baseline_rule,
                "proposed": proposed_rule,
                "policy": RECOMMENDATION_POLICY_VERSION,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        recommendation_key = (
            "cf-"
            + sha256(
                raw_key.encode("utf-8")
            ).hexdigest()[:16]
        )
        rows.append(
            {
                "recommendation_key": recommendation_key,
                "priority": 0,
                "priority_score": _metric(
                    priority_score
                ),
                "hypothesis": (
                    f"Tightening {baseline_rule['feature']} "
                    f"on {baseline_rule['timeframe_minutes']}m "
                    "may filter entries whose rule value is "
                    "closer to the current acceptance boundary."
                ),
                "baseline_rule": baseline_rule,
                "proposed_test": {
                    **proposed_rule,
                    "mutation": "tighten_threshold",
                    "derivation": (
                        "winner_loser_mean_midpoint"
                    ),
                },
                "association_evidence_strength": (
                    evidence_level
                ),
                "association_evidence_score": _metric(
                    evidence_score
                ),
                "causal_evidence_strength": (
                    CAUSAL_EVIDENCE_NOT_TESTED
                ),
                "coverage": _metric(coverage),
                "window_stability": _metric(
                    stability
                ),
                "cross_symbol_consistency": _metric(
                    cross_symbol
                ),
                "expected_improvement_proxy": _metric(
                    expected_improvement_proxy
                ),
                "estimated_test_cost": "low",
                "test_design": (
                    "single_rule_counterfactual"
                ),
                "status": "proposed",
                "execution_authority": False,
                "interpretation": (
                    "Priority ranks tests. It does not claim "
                    "the mutation is beneficial. Causal evidence "
                    "remains not_tested until replay is run."
                ),
            }
        )

    rows.sort(
        key=lambda row: (
            -float(row["priority_score"] or 0),
            row["recommendation_key"],
        )
    )
    for index, row in enumerate(rows, start=1):
        row["priority"] = index
    return rows


def build_research_candidate_failure_diagnosis(
    *,
    candidate: dict[str, Any],
    checkpoint_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    if str(candidate.get("status")) != "rejected":
        raise ResearchCandidateDiagnosisError(
            "Failure diagnosis requires a rejected strategy candidate"
        )

    validation = (
        candidate.get("validation_summary")
        if isinstance(
            candidate.get("validation_summary"),
            dict,
        )
        else {}
    )
    checkpointing = (
        validation.get("checkpointing")
        if isinstance(
            validation.get("checkpointing"),
            dict,
        )
        else {}
    )
    fingerprint = str(
        checkpointing.get("fingerprint") or ""
    )
    if not fingerprint:
        raise ResearchCandidateDiagnosisError(
            "Rejected candidate has no validation checkpoint fingerprint"
        )

    trades, meta = _flatten_checkpoint_trades(
        checkpoint_rows
    )
    if not trades:
        raise ResearchCandidateDiagnosisError(
            "No walk-forward trade_audit rows are available for diagnosis"
        )

    behaviors, associations = _analyze_rules(trades)
    regime_analysis = _group_analysis(
        trades,
        key_fn=_regime_name,
    )
    symbol_analysis = _group_analysis(
        trades,
        key_fn=lambda trade: trade["symbol"],
    )
    confidence = _diagnosis_confidence(
        trades=trades,
        meta=meta,
        behaviors=behaviors,
        associations=associations,
    )
    recommendations = _counterfactual_recommendations(
        associations=associations,
        trade_count=len(trades),
    )

    failed_checks = []
    eligibility = (
        validation.get("challenger_eligibility")
        if isinstance(
            validation.get("challenger_eligibility"),
            dict,
        )
        else {}
    )
    checks = (
        eligibility.get("checks")
        if isinstance(
            eligibility.get("checks"),
            dict,
        )
        else {}
    )
    for name, value in checks.items():
        if (
            isinstance(value, dict)
            and value.get("passed") is False
        ):
            failed_checks.append(str(name))

    summary = {
        "diagnosis_version": DIAGNOSIS_VERSION,
        "recommendation_policy_version": (
            RECOMMENDATION_POLICY_VERSION
        ),
        "candidate_id": str(candidate.get("id") or ""),
        "validation_fingerprint": fingerprint,
        "status": "completed",
        "overall_diagnosis": {
            **_aggregate_trade_group(trades),
            "walk_forward_windows": int(
                meta.get("windows") or 0
            ),
            "symbols": meta.get("symbols") or [],
            "failed_challenger_checks": sorted(
                failed_checks
            ),
            "source_walk_forward_checkpoints": int(
                meta.get(
                    "walk_forward_checkpoints"
                )
                or 0
            ),
        },
        "entry_analysis": {
            "rule_behavior": behaviors,
            "mfe_mae": _mfe_mae_analysis(trades),
            "entry_failure_analyzer": (
                analyze_research_entry_failures(trades)
            ),
        },
        "exit_analysis": _exit_analysis(trades),
        "feature_loss_association": associations,
        "regime_analysis": regime_analysis,
        "symbol_analysis": symbol_analysis,
        "diagnosis_confidence": confidence,
        "counterfactual_recommendations": (
            recommendations
        ),
        "causal_claims": {
            "causality_proven": False,
            "historical_counterfactual_run": False,
            "current_evidence_type": (
                "diagnostic_association"
            ),
            "next_evidence_step": (
                "single_rule_counterfactual"
            ),
        },
        "safety": {
            "paper_execution_authority": False,
            "live_execution_authority": False,
            "automatic_strategy_mutation": False,
            "one_rule_change_per_test": True,
        },
        "limitations": [
            (
                "Feature associations are diagnostic correlations "
                "and standardized winner/loser separation, not "
                "proof of causality."
            ),
            (
                "Counterfactual recommendations are proposed tests "
                "only and must not mutate PAPER or LIVE."
            ),
            (
                "Exact exit-rule values are point-in-time "
                "observations. They support attribution but do not "
                "prove that an alternative exit would have improved "
                "PnL without a frozen counterfactual replay."
            ),
        ],
    }
    return {
        "summary": summary,
        "recommendations": recommendations,
    }
