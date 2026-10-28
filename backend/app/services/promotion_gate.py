from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.shadow_ledger_gate import (
    LEDGER_GATE_VERSION,
    ledger_gate_checks,
    ledger_gate_policy,
)


PROMOTION_POLICY_VERSION = "paper-promotion-gate-v2"
PROMOTION_EVIDENCE_SNAPSHOT_VERSION = "promotion-evidence-v1"
MIN_OBSERVATIONS = 192
MIN_ACTIONABLE_SIGNALS = 24
# Daily Shadow floors (decision 2026-10-20, paper_shadow.daily_shadow_profile):
# applied only to a Shadow run whose frozen config carries
# shadow_policy_version paper-shadow-daily-v1.
DAILY_SHADOW_POLICY_VERSION = "paper-shadow-daily-v1"
DAILY_MIN_OBSERVATIONS = 60
DAILY_MIN_ACTIONABLE_SIGNALS = 10


def shadow_floors(shadow_config: dict[str, Any] | None) -> dict[str, Any]:
    """The Shadow evidence floors for a run's frozen config."""
    config = shadow_config if isinstance(shadow_config, dict) else {}
    if config.get("shadow_policy_version") == DAILY_SHADOW_POLICY_VERSION:
        return {
            "shadow_policy_version": DAILY_SHADOW_POLICY_VERSION,
            "min_observations": DAILY_MIN_OBSERVATIONS,
            "min_actionable_signals_per_side": DAILY_MIN_ACTIONABLE_SIGNALS,
        }
    return {
        "shadow_policy_version": str(
            config.get("shadow_policy_version") or "paper-shadow-v1"
        ),
        "min_observations": MIN_OBSERVATIONS,
        "min_actionable_signals_per_side": MIN_ACTIONABLE_SIGNALS,
    }
MIN_CHALLENGER_POSITIVE_ACTION_RATE_PCT = Decimal("50")

# promotion-gate-v1: the historical benchmark comparison must pass in raw
# mean return (buy & hold and SMA trend). promotion-gate-v2 accepts the
# risk-adjusted path of challenger-eligibility-v2 as an alternative. Stored
# policy snapshots without ``promotion_gate_version`` are v1.
PROMOTION_GATE_VERSION_V1 = "promotion-gate-v1"
PROMOTION_GATE_VERSION_V2 = "promotion-gate-v2"
PROMOTION_GATE_VERSION = PROMOTION_GATE_VERSION_V2
RISK_ADJUSTED_ELIGIBILITY_VERSION = "challenger-eligibility-v2"
RISK_ADJUSTED_MIN_WINDOW_SHARPE = Decimal("0.5")
RISK_ADJUSTED_MAX_DRAWDOWN_PCT = Decimal("20")
# promotion-gate-v2 window consistency: when the benchmark comparison passed
# only through the risk-adjusted path, a non-positive median over all
# windows may be replaced by the median over exposed windows (windows with
# at least one trade). Flat windows are capital not at risk, not losses.
RISK_ADJUSTED_MIN_EXPOSED_WINDOWS = 4
RISK_ADJUSTED_REQUIRED_CHECKS = (
    "minimum_windows",
    "minimum_trades",
    "positive_mean_return",
    "drawdown_limit",
    "minimum_window_sharpe",
)


class PromotionGateError(RuntimeError):
    pass


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _normalize(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _normalize(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        return [_normalize(item) for item in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _fingerprint(value: Any) -> str:
    payload = json.dumps(
        _normalize(value),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def is_unvalidated_incumbent_seed(champion: dict[str, Any] | None) -> bool:
    """The PAPER Shadow incumbent seed, picked from an agent, not validated.

    S2, owner decision 2026-10-27 (option A): a Champion baseline is a
    validated strategy, never "highest equity". The automatic seed
    (``paper_shadow.ensure_incumbent_champion``) stays only as the reference
    strategy Shadow needs to run; the gate never measures a Challenger
    against it and never lets a rollback return to it.
    """
    return bool(
        champion
        and champion.get("action") == "seeded"
        and champion.get("reason_code") == "paper_incumbent_seed"
    )


def promotion_policy_snapshot(*, ledger_gate: bool = False) -> dict[str, Any]:
    snapshot = _promotion_policy_snapshot()
    if ledger_gate:
        # S4 step B (owner decision 2026-10-28): the Shadow paper account
        # decides; the actionable-signal floor and the signal-quality checks
        # are recorded and applied only with enough signals.
        snapshot["shadow_ledger_gate"] = ledger_gate_policy()
        snapshot["signal_quality_under_ledger_gate"] = (
            "actionable_floor_recorded_not_deferring; quality_checks_applied_"
            "only_with_enough_actionable_signals"
        )
    return snapshot


def _promotion_policy_snapshot() -> dict[str, Any]:
    return {
        "policy_version": PROMOTION_POLICY_VERSION,
        "promotion_gate_version": PROMOTION_GATE_VERSION,
        "evidence_snapshot_version": PROMOTION_EVIDENCE_SNAPSHOT_VERSION,
        "risk_adjusted_benchmark_path": {
            "challenger_eligibility_version": (
                RISK_ADJUSTED_ELIGIBILITY_VERSION
            ),
            "min_window_sharpe_per_symbol": str(
                RISK_ADJUSTED_MIN_WINDOW_SHARPE
            ),
            "max_drawdown_pct": str(RISK_ADJUSTED_MAX_DRAWDOWN_PCT),
            "required_checks": list(RISK_ADJUSTED_REQUIRED_CHECKS),
        },
        "risk_adjusted_window_consistency": {
            "applies_only_with_risk_adjusted_benchmark_path": True,
            "metric": "median_exposed_window_return_pct",
            "exposed_window": "trade_count > 0",
            "required": "> 0",
            "min_exposed_windows": RISK_ADJUSTED_MIN_EXPOSED_WINDOWS,
        },
        "first_champion_without_validated_baseline": {
            "unvalidated_seed": "action=seeded, reason_code=paper_incumbent_seed",
            "champion_relative_checks": "not_applied",
            "absolute_checks": "unchanged",
            "previous_champion_version_id": None,
            "authority": "owner_decision_2026_10_27_option_a",
        },
        "min_observations": MIN_OBSERVATIONS,
        "min_actionable_signals_per_side": MIN_ACTIONABLE_SIGNALS,
        "daily_shadow_floors": {
            "shadow_policy_version": DAILY_SHADOW_POLICY_VERSION,
            "forward_horizon_minutes": 1440,
            "observation_interval_minutes": 1440,
            "min_observations": DAILY_MIN_OBSERVATIONS,
            "min_actionable_signals_per_side": DAILY_MIN_ACTIONABLE_SIGNALS,
            "authority": "operator_decision_2026_10_20",
        },
        "min_challenger_positive_action_rate_pct": str(
            MIN_CHALLENGER_POSITIVE_ACTION_RATE_PCT
        ),
        "require_supported_evidence_policy": True,
        "operator_manual_evidence_policy_substitute": {
            "challenger_source_kind": "manual",
            "provenance_key": "evidence_policy_substitute",
            "kind": "paper_shadow_and_promotion_gate",
            "applies_only_without_evaluation": True,
        },
        "require_historical_challenger_eligibility": True,
        "require_positive_net_pnl": True,
        "require_execution_cost_evidence": True,
        "require_drawdown_evidence": True,
        "require_positive_median_window_return": True,
        "economic_returns_are_cost_aware": True,
        "require_regime_evidence_presence": True,
        "selection_bias_evidence_required": False,
        "selection_bias_evidence_observational_only": True,
        "threshold_calibration_status": "PROVISIONAL_UNCALIBRATED",
        "require_positive_challenger_mean_action_quality": True,
        "require_positive_mean_action_quality_delta": True,
        "require_positive_positive_action_rate_delta": True,
        "stale_champion_baseline_status": "INVALIDATED",
        "insufficient_evidence_status": "DEFERRED",
        "execution_authority": False,
        "paper_agent_mutation": False,
        "risk_guard_mutation": False,
        "live_authority": False,
    }


def _median(values: list[Decimal]) -> Decimal | None:
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal("2")


def _historical_evidence(
    validation_summary: dict[str, Any],
) -> dict[str, Any]:
    eligibility = (
        validation_summary.get("challenger_eligibility")
        if isinstance(
            validation_summary.get("challenger_eligibility"),
            dict,
        )
        else {}
    )
    per_symbol = (
        validation_summary.get("per_symbol")
        if isinstance(validation_summary.get("per_symbol"), dict)
        else {}
    )

    total_windows = 0
    total_trades = 0
    positive_windows = 0
    net_pnl = Decimal("0")
    execution_cost = Decimal("0")
    strategy_summary_count = 0
    net_pnl_metric_count = 0
    execution_cost_metric_count = 0
    benchmark_wins = 0
    sma_wins = 0
    regime_keys: set[str] = set()
    window_returns: list[Decimal] = []
    exposed_window_returns: list[Decimal] = []
    worst_window_return: Decimal | None = None
    net_pnl_seen = False
    selection_bias_rows: list[dict[str, Any]] = []

    for symbol, symbol_payload in per_symbol.items():
        if not isinstance(symbol_payload, dict):
            continue
        walk_forward = symbol_payload.get("walk_forward")
        if not isinstance(walk_forward, dict):
            continue

        strategy = (
            walk_forward.get("strategy")
            if isinstance(walk_forward.get("strategy"), dict)
            else {}
        )
        paired = (
            walk_forward.get("paired_deltas")
            if isinstance(walk_forward.get("paired_deltas"), dict)
            else {}
        )
        regimes = (
            walk_forward.get("regime_breakdown")
            if isinstance(walk_forward.get("regime_breakdown"), dict)
            else {}
        )
        strategy_summary_count += 1
        selection_bias = (
            walk_forward.get("selection_bias_evidence")
            if isinstance(
                walk_forward.get("selection_bias_evidence"),
                dict,
            )
            else None
        )
        if selection_bias is not None:
            selection_bias_rows.append(
                {
                    "symbol": str(symbol),
                    **selection_bias,
                }
            )

        window_count = int(walk_forward.get("window_count") or 0)
        total_windows += window_count
        total_trades += int(strategy.get("trade_count") or 0)
        positive_windows += int(strategy.get("positive_windows") or 0)
        benchmark_wins += int(
            paired.get("strategy_beats_buy_and_hold_windows") or 0
        )
        sma_wins += int(
            paired.get("strategy_beats_sma_trend_windows") or 0
        )
        strategy_net_pnl = _decimal(strategy.get("net_pnl_usd"))
        if strategy_net_pnl is not None:
            net_pnl += strategy_net_pnl
            net_pnl_seen = True
            net_pnl_metric_count += 1
        strategy_execution_cost = _decimal(
            strategy.get("total_execution_cost_usd")
        )
        if strategy_execution_cost is not None:
            execution_cost += strategy_execution_cost
            execution_cost_metric_count += 1
        candidate_worst = _decimal(
            strategy.get("worst_window_return_pct")
        )
        if candidate_worst is not None:
            worst_window_return = (
                candidate_worst
                if worst_window_return is None
                else min(worst_window_return, candidate_worst)
            )
        regime_keys.update(str(key) for key in regimes)
        for window in walk_forward.get("windows") or []:
            if not isinstance(window, dict):
                continue
            window_strategy = (
                window.get("strategy")
                if isinstance(window.get("strategy"), dict)
                else {}
            )
            window_return = _decimal(
                window_strategy.get("return_pct")
            )
            if window_return is not None:
                window_returns.append(window_return)
                if int(window_strategy.get("trade_count") or 0) > 0:
                    exposed_window_returns.append(window_return)

    median_window_return = _median(window_returns)
    median_exposed_window_return = _median(exposed_window_returns)

    def rate(count: int) -> str | None:
        if total_windows <= 0:
            return None
        return str(
            (
                Decimal(count)
                / Decimal(total_windows)
                * Decimal("100")
            ).quantize(Decimal("0.00000001"))
        )

    return {
        "available": bool(validation_summary),
        "validation_version": validation_summary.get(
            "validation_version"
        ),
        "final_status": validation_summary.get("final_status"),
        "challenger_eligibility": eligibility,
        "economic_evidence": {
            "net_pnl_usd": (
                str(net_pnl) if net_pnl_seen else None
            ),
            "net_pnl_available": (
                strategy_summary_count > 0
                and net_pnl_metric_count == strategy_summary_count
            ),
            "total_execution_cost_usd": (
                str(execution_cost)
                if execution_cost_metric_count
                else None
            ),
            "execution_cost_available": (
                strategy_summary_count > 0
                and execution_cost_metric_count == strategy_summary_count
            ),
            "strategy_summary_count": strategy_summary_count,
            "total_trades": total_trades,
            "eligibility_aggregate": eligibility.get("aggregate") or {},
        },
        "window_consistency": {
            "total_windows": total_windows,
            "positive_windows": positive_windows,
            "positive_window_rate_pct": rate(positive_windows),
            "strategy_beats_buy_and_hold_windows": benchmark_wins,
            "strategy_beats_buy_and_hold_window_rate_pct": rate(
                benchmark_wins
            ),
            "strategy_beats_sma_trend_windows": sma_wins,
            "strategy_beats_sma_trend_window_rate_pct": rate(sma_wins),
            "median_window_return_pct": (
                str(median_window_return)
                if median_window_return is not None
                else None
            ),
            "exposed_windows": len(exposed_window_returns),
            "median_exposed_window_return_pct": (
                str(median_exposed_window_return)
                if median_exposed_window_return is not None
                else None
            ),
            "worst_window_return_pct": (
                str(worst_window_return)
                if worst_window_return is not None
                else None
            ),
        },
        "regime_evidence": {
            "regimes_observed": sorted(regime_keys),
            "regime_group_count": len(regime_keys),
            "retrospective_only": True,
            "used_as_entry_feature": False,
        },
        "selection_bias_evidence": {
            "observational_only": True,
            "promotion_gate_effect": False,
            "symbols": selection_bias_rows,
        },
        "validation_summary": validation_summary,
    }


def risk_adjusted_benchmark_path(
    eligibility: dict[str, Any],
) -> dict[str, Any]:
    """Whether the historical evidence passed the risk-adjusted path.

    Accepted only from a challenger-eligibility-v2 summary that is eligible
    through its risk-adjusted path with all five risk-adjusted checks
    passed. The Sharpe floor and drawdown limit are re-checked against this
    gate's own constants, so a lower research setting cannot widen
    promotion. Anything missing fails closed.
    """
    failures: list[str] = []
    risk_checks = eligibility.get("risk_adjusted_checks")
    if not isinstance(risk_checks, dict):
        risk_checks = {}
    if eligibility.get("version") != RISK_ADJUSTED_ELIGIBILITY_VERSION:
        failures.append("challenger_eligibility_version")
    if eligibility.get("eligible") is not True:
        failures.append("challenger_eligibility_not_eligible")
    if (eligibility.get("paths") or {}).get("risk_adjusted") is not True:
        failures.append("risk_adjusted_path_not_passed")
    for key in RISK_ADJUSTED_REQUIRED_CHECKS:
        check = risk_checks.get(key)
        if not isinstance(check, dict) or check.get("passed") is not True:
            failures.append(key)

    sharpe_check = risk_checks.get("minimum_window_sharpe")
    per_symbol = (
        sharpe_check.get("per_symbol")
        if isinstance(sharpe_check, dict)
        and isinstance(sharpe_check.get("per_symbol"), dict)
        else {}
    )
    sharpe_by_symbol = {
        str(symbol): _decimal(value) for symbol, value in per_symbol.items()
    }
    if not sharpe_by_symbol or any(
        value is None or value < RISK_ADJUSTED_MIN_WINDOW_SHARPE
        for value in sharpe_by_symbol.values()
    ):
        failures.append("min_window_sharpe_per_symbol")

    drawdown_check = risk_checks.get("drawdown_limit")
    drawdown = (
        _decimal(drawdown_check.get("actual_pct"))
        if isinstance(drawdown_check, dict)
        else None
    )
    if drawdown is None or drawdown > RISK_ADJUSTED_MAX_DRAWDOWN_PCT:
        failures.append("max_drawdown_pct")

    failures = list(dict.fromkeys(failures))
    return {
        "passed": not failures,
        "failed": failures,
        "window_sharpe_per_symbol": {
            symbol: None if value is None else str(value)
            for symbol, value in sharpe_by_symbol.items()
        },
        "min_window_sharpe_per_symbol": str(
            RISK_ADJUSTED_MIN_WINDOW_SHARPE
        ),
        "max_drawdown_pct": str(RISK_ADJUSTED_MAX_DRAWDOWN_PCT),
        "actual_drawdown_pct": None if drawdown is None else str(drawdown),
    }


def risk_adjusted_window_consistency(
    consistency: dict[str, Any],
) -> dict[str, Any]:
    """Median return over exposed windows, for the risk-adjusted path.

    Used only when the benchmark comparison passed through the
    risk-adjusted path. Requires at least
    ``RISK_ADJUSTED_MIN_EXPOSED_WINDOWS`` windows with trades and a
    positive median over them; anything missing fails closed.
    """
    exposed_windows = int(consistency.get("exposed_windows") or 0)
    median = _decimal(consistency.get("median_exposed_window_return_pct"))
    failures = []
    if exposed_windows < RISK_ADJUSTED_MIN_EXPOSED_WINDOWS:
        failures.append("min_exposed_windows")
    if median is None or median <= Decimal("0"):
        failures.append("median_exposed_window_return")
    return {
        "passed": not failures,
        "failed": failures,
        "exposed_windows": exposed_windows,
        "min_exposed_windows": RISK_ADJUSTED_MIN_EXPOSED_WINDOWS,
        "median_exposed_window_return_pct": (
            None if median is None else str(median)
        ),
        "required": "> 0",
    }


def _next_conditions(
    reason_codes: list[str],
    floors: dict[str, Any] | None = None,
) -> dict[str, Any]:
    floors = floors or shadow_floors(None)
    conditions: list[dict[str, Any]] = []
    reason_set = set(reason_codes)

    if {
        "insufficient_observations",
        "insufficient_actionable_signals",
        "incomplete_shadow_metrics",
    } & reason_set:
        conditions.append(
            {
                "type": "new_shadow_evidence",
                "requirements": {
                    "observation_count_gte": floors["min_observations"],
                    "champion_actionable_gte": floors[
                        "min_actionable_signals_per_side"
                    ],
                    "challenger_actionable_gte": floors[
                        "min_actionable_signals_per_side"
                    ],
                },
            }
        )
    if {
        "missing_evidence_policy",
        "insufficient_replication_evidence",
        "data_quality_blocked",
    } & reason_set:
        conditions.append(
            {
                "type": "evidence_policy_status",
                "status": "EVIDENCE_SUPPORTED",
            }
        )
    if {
        "missing_historical_evidence",
        "insufficient_window_evidence",
        "insufficient_regime_coverage",
        "incomplete_economic_evidence",
        "incomplete_cost_evidence",
        "incomplete_drawdown_evidence",
    } & reason_set:
        conditions.append(
            {
                "type": "new_historical_validation_evidence",
            }
        )

    return {
        "mode": "all",
        "conditions": conditions,
    }


def strategy_market(venue: Any = None, market_type: Any = None) -> str:
    """``venue:MARKET_TYPE`` of a strategy version (P8a, migration 112).

    NULL is a version recorded before venue identity existed, read as Kraken
    SPOT (owner's decision 2026-10-24), exactly as the database trigger
    ``enforce_champion_market_identity`` reads it.
    """
    return (
        f"{str(venue or 'kraken').strip().lower()}:"
        f"{str(market_type or 'SPOT').strip().upper()}"
    )


def market_identity_rejection(
    *, challenger_market: str, champion_market: str
) -> str | None:
    """No futures Champion and no Champion of another venue or market."""
    if challenger_market.endswith(":FUTURES"):
        return "futures_champion_requires_owner_decision"
    if challenger_market != champion_market:
        return "champion_market_mismatch"
    return None


def evaluate_promotion_policy(
    *,
    champion_metrics: dict[str, Any],
    challenger_metrics: dict[str, Any],
    comparison_metrics: dict[str, Any],
    historical_evidence: dict[str, Any] | None = None,
    evidence_policy: dict[str, Any] | None = None,
    champion_is_current: bool = True,
    manual_evidence_override: bool = False,
    shadow_config: dict[str, Any] | None = None,
    evidence_policy_substitute: dict[str, Any] | None = None,
    challenger_market: str | None = None,
    champion_market: str | None = None,
    champion_baseline_validated: bool = True,
    ledger_gate: bool = False,
    ledger_evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Decide one Shadow result.

    With ``champion_baseline_validated=False`` (the current Champion is the
    unvalidated incumbent seed) the Champion-relative checks (its actionable
    floor and both deltas) are not applied: a first Champion is judged on
    the absolute checks alone.

    With ``ledger_gate`` (S4 step B, ``shadow_ledger_gate``) the Shadow
    paper account decides (``ledger_gate_checks``): the actionable-signal
    floor no longer defers, and the signal-quality checks apply only when
    the Challenger has enough actionable signals.
    """
    floors = shadow_floors(shadow_config)
    min_observations = floors["min_observations"]
    min_actionable = floors["min_actionable_signals_per_side"]
    observation_count = int(
        comparison_metrics.get("observation_count")
        or challenger_metrics.get("observation_count")
        or 0
    )
    champion_actionable = int(
        champion_metrics.get("actionable_signals") or 0
    )
    challenger_actionable = int(
        challenger_metrics.get("actionable_signals") or 0
    )
    challenger_quality = _decimal(
        challenger_metrics.get("mean_action_quality_pct")
    )
    challenger_positive_rate = _decimal(
        challenger_metrics.get("positive_action_rate_pct")
    )
    quality_delta = _decimal(
        comparison_metrics.get("mean_action_quality_delta_pct")
    )
    positive_rate_delta = _decimal(
        comparison_metrics.get("positive_action_rate_delta_pct")
    )

    checks = {
        "observation_count": observation_count,
        "champion_actionable_signals": champion_actionable,
        "challenger_actionable_signals": challenger_actionable,
        "challenger_mean_action_quality_pct": (
            str(challenger_quality)
            if challenger_quality is not None
            else None
        ),
        "challenger_positive_action_rate_pct": (
            str(challenger_positive_rate)
            if challenger_positive_rate is not None
            else None
        ),
        "mean_action_quality_delta_pct": (
            str(quality_delta)
            if quality_delta is not None
            else None
        ),
        "positive_action_rate_delta_pct": (
            str(positive_rate_delta)
            if positive_rate_delta is not None
            else None
        ),
        "manual_evidence_override": manual_evidence_override,
        "shadow_floors": floors,
        "champion_baseline_validated": champion_baseline_validated,
    }

    # P8a: before any evidence is weighed, a futures version or a version of
    # another venue/market type can never replace the Champion.
    challenger_identity = challenger_market or strategy_market()
    champion_identity = champion_market or strategy_market()
    checks["challenger_market"] = challenger_identity
    checks["champion_market"] = champion_identity
    identity_rejection = market_identity_rejection(
        challenger_market=challenger_identity,
        champion_market=champion_identity,
    )
    if identity_rejection is not None:
        return {
            "decision": "REJECTED",
            "primary_reason_code": identity_rejection,
            "reason_code": identity_rejection,
            "reason_codes": [identity_rejection],
            "reason_details": {
                identity_rejection: {
                    "challenger_market": challenger_identity,
                    "champion_market": champion_identity,
                    "meaning": (
                        "A futures strategy never becomes Champion "
                        "automatically, and a Champion is never replaced "
                        "across venues or market types (migration 112)."
                    ),
                }
            },
            "checks": checks,
            "promotion_gate_version": PROMOTION_GATE_VERSION,
            "next_evaluation_condition": {},
        }

    if not champion_is_current:
        reason_codes = ["stale_champion_baseline"]
        return {
            "decision": "INVALIDATED",
            "primary_reason_code": reason_codes[0],
            "reason_code": reason_codes[0],
            "reason_codes": reason_codes,
            "reason_details": {
                reason_codes[0]: {
                    "meaning": (
                        "Shadow compared against a Champion that is no "
                        "longer current."
                    )
                }
            },
            "checks": checks,
            "promotion_gate_version": PROMOTION_GATE_VERSION,
            "next_evaluation_condition": {
                "mode": "all",
                "conditions": [
                    {
                        "type": "new_shadow_run_against_current_champion",
                    }
                ],
            },
        }

    deferred: list[str] = []
    rejected: list[str] = []
    reason_details: dict[str, Any] = {}
    risk_adjusted_benchmark = False

    if not manual_evidence_override:
        historical = historical_evidence or {}
        eligibility = (
            historical.get("challenger_eligibility")
            if isinstance(
                historical.get("challenger_eligibility"),
                dict,
            )
            else {}
        )
        if not historical.get("available") or not eligibility:
            deferred.append("missing_historical_evidence")
        else:
            eligibility_checks = (
                eligibility.get("checks")
                if isinstance(eligibility.get("checks"), dict)
                else {}
            )
            insufficient_checks = [
                key
                for key in ("minimum_windows", "minimum_trades")
                if isinstance(eligibility_checks.get(key), dict)
                and eligibility_checks[key].get("passed") is False
            ]
            if insufficient_checks:
                deferred.append("insufficient_window_evidence")
                reason_details["insufficient_window_evidence"] = {
                    "failed_checks": insufficient_checks,
                }
            else:
                if isinstance(
                    eligibility_checks.get("positive_mean_return"),
                    dict,
                ) and (
                    eligibility_checks["positive_mean_return"].get(
                        "passed"
                    )
                    is False
                ):
                    rejected.append("negative_economic_evidence")
                if any(
                    isinstance(eligibility_checks.get(key), dict)
                    and eligibility_checks[key].get("passed") is False
                    for key in (
                        "beats_buy_and_hold_mean",
                        "beats_sma_trend_mean",
                    )
                ):
                    # promotion-gate-v2: the raw benchmark comparison or
                    # the risk-adjusted path (OR).
                    risk_adjusted = risk_adjusted_benchmark_path(
                        eligibility
                    )
                    if risk_adjusted["passed"]:
                        risk_adjusted_benchmark = True
                        reason_details["benchmark_path"] = {
                            "path": "risk_adjusted",
                            **risk_adjusted,
                        }
                    else:
                        rejected.append("benchmark_underperformance")
                        reason_details["benchmark_underperformance"] = {
                            "risk_adjusted_path": risk_adjusted,
                        }
                drawdown_check = eligibility_checks.get(
                    "drawdown_limit"
                )
                if (
                    not isinstance(drawdown_check, dict)
                    or drawdown_check.get("passed") is None
                ):
                    deferred.append("incomplete_drawdown_evidence")
                elif drawdown_check.get("passed") is False:
                    rejected.append("excessive_drawdown")

                economic = (
                    historical.get("economic_evidence")
                    if isinstance(
                        historical.get("economic_evidence"),
                        dict,
                    )
                    else {}
                )
                historical_net_pnl = _decimal(
                    economic.get("net_pnl_usd")
                )
                if (
                    economic.get("net_pnl_available") is not True
                    or historical_net_pnl is None
                ):
                    deferred.append("incomplete_economic_evidence")
                elif historical_net_pnl <= Decimal("0"):
                    rejected.append("negative_economic_evidence")

                historical_execution_cost = _decimal(
                    economic.get("total_execution_cost_usd")
                )
                if (
                    economic.get("execution_cost_available") is not True
                    or historical_execution_cost is None
                    or historical_execution_cost < Decimal("0")
                ):
                    deferred.append("incomplete_cost_evidence")

                consistency = (
                    historical.get("window_consistency")
                    if isinstance(
                        historical.get("window_consistency"),
                        dict,
                    )
                    else {}
                )
                median_window_return = _decimal(
                    consistency.get("median_window_return_pct")
                )
                if median_window_return is None:
                    deferred.append("insufficient_window_evidence")
                    reason_details[
                        "insufficient_window_evidence"
                    ] = {
                        "missing_metric": (
                            "median_window_return_pct"
                        ),
                    }
                elif median_window_return <= Decimal("0"):
                    exposed = risk_adjusted_window_consistency(
                        consistency
                    )
                    if risk_adjusted_benchmark and exposed["passed"]:
                        reason_details["window_consistency_path"] = {
                            "path": "risk_adjusted",
                            "median_window_return_pct": str(
                                median_window_return
                            ),
                            **exposed,
                        }
                    else:
                        rejected.append("poor_window_consistency")
                        reason_details["poor_window_consistency"] = {
                            "median_window_return_pct": str(
                                median_window_return
                            ),
                            "required": "> 0",
                            "risk_adjusted_benchmark_path": (
                                risk_adjusted_benchmark
                            ),
                            "risk_adjusted_path": exposed,
                        }

                if (
                    eligibility.get("eligible") is False
                    and not rejected
                    and not deferred
                ):
                    rejected.append("historical_validation_failed")

        policy_status = str(
            (evidence_policy or {}).get("status") or ""
        )
        if not evidence_policy and evidence_policy_substitute:
            # Operator path for a manual candidate: no Evidence Policy
            # evaluation can exist before PAPER outcomes, so PAPER Shadow and
            # every other check here decide. An existing evaluation always
            # wins (handled below), whatever its status.
            reason_details["evidence_policy_substitute"] = dict(
                evidence_policy_substitute
            )
        elif not evidence_policy:
            deferred.append("missing_evidence_policy")
        elif policy_status == "NOT_ENOUGH_EVIDENCE":
            deferred.append("insufficient_replication_evidence")
        elif policy_status == "DATA_QUALITY_BLOCKED":
            deferred.append("data_quality_blocked")
        elif policy_status != "EVIDENCE_SUPPORTED":
            deferred.append("missing_evidence_policy")

        regime_evidence = (
            historical.get("regime_evidence")
            if isinstance(historical.get("regime_evidence"), dict)
            else {}
        )
        if int(regime_evidence.get("regime_group_count") or 0) <= 0:
            deferred.append("insufficient_regime_coverage")

    if observation_count < min_observations:
        deferred.append("insufficient_observations")
        reason_details["insufficient_observations"] = {
            "actual": observation_count,
            "required": min_observations,
        }

    signals_short = challenger_actionable < min_actionable or (
        champion_baseline_validated and champion_actionable < min_actionable
    )
    apply_signal_quality = not (ledger_gate and signals_short)
    if signals_short:
        reason_details["insufficient_actionable_signals"] = {
            "champion_actual": champion_actionable,
            "challenger_actual": challenger_actionable,
            "required_per_side": min_actionable,
            "deferring": not ledger_gate,
        }
        if not ledger_gate:
            deferred.append("insufficient_actionable_signals")

    if ledger_gate:
        checks["shadow_ledger_gate"] = LEDGER_GATE_VERSION
        ledger_deferred, ledger_rejected, ledger_details = ledger_gate_checks(
            ledger_evidence,
            champion_baseline_validated=champion_baseline_validated,
        )
        deferred.extend(ledger_deferred)
        rejected.extend(ledger_rejected)
        reason_details.update(ledger_details)

    if apply_signal_quality and (
        challenger_quality is None
        or challenger_positive_rate is None
        or (
            champion_baseline_validated
            and (quality_delta is None or positive_rate_delta is None)
        )
    ):
        deferred.append("incomplete_shadow_metrics")

    if (not deferred or rejected) and apply_signal_quality:
        if (
            challenger_quality is not None
            and challenger_quality <= Decimal("0")
        ):
            rejected.append("non_positive_challenger_quality")
        if (
            challenger_positive_rate is not None
            and challenger_positive_rate
            < MIN_CHALLENGER_POSITIVE_ACTION_RATE_PCT
        ):
            rejected.append("challenger_positive_rate_below_floor")
        if not champion_baseline_validated:
            reason_details["first_champion_without_validated_baseline"] = {
                "meaning": (
                    "The current Champion is the unvalidated incumbent "
                    "seed; the Champion-relative deltas are recorded but "
                    "not applied."
                ),
            }
        elif quality_delta is not None and quality_delta <= Decimal("0"):
            rejected.append("mean_action_quality_not_superior")
        if (
            champion_baseline_validated
            and positive_rate_delta is not None
            and positive_rate_delta <= Decimal("0")
        ):
            rejected.append("positive_action_rate_not_superior")

    rejected = list(dict.fromkeys(rejected))
    deferred = list(dict.fromkeys(deferred))

    if rejected:
        reason_codes = rejected + [
            code for code in deferred if code not in rejected
        ]
        return {
            "decision": "REJECTED",
            "primary_reason_code": rejected[0],
            "reason_code": rejected[0],
            "reason_codes": reason_codes,
            "reason_details": reason_details,
            "checks": checks,
            "promotion_gate_version": PROMOTION_GATE_VERSION,
            "next_evaluation_condition": {},
        }

    if deferred:
        return {
            "decision": "DEFERRED",
            "primary_reason_code": deferred[0],
            "reason_code": deferred[0],
            "reason_codes": deferred,
            "reason_details": reason_details,
            "checks": checks,
            "promotion_gate_version": PROMOTION_GATE_VERSION,
            "next_evaluation_condition": _next_conditions(deferred, floors),
        }

    return {
        "decision": "PROMOTED",
        "primary_reason_code": "promotion_gate_passed",
        "reason_code": "promotion_gate_passed",
        "reason_codes": ["promotion_gate_passed"],
        "reason_details": reason_details,
        "checks": checks,
        "promotion_gate_version": PROMOTION_GATE_VERSION,
        "next_evaluation_condition": {},
    }


def _evidence_policy_substitute(
    *,
    source_kind: Any,
    challenger_provenance: dict[str, Any],
) -> dict[str, Any] | None:
    """The operator path's Evidence Policy substitute, or None.

    Only a manual Challenger created by the operator path
    (operator_manual_challenger) carries it, together with the recorded
    operator decision.
    """
    substitute = challenger_provenance.get("evidence_policy_substitute")
    # The operator's decision, or (autonomous chain, owner decision
    # 2026-10-27) the system's: same substitute, same gate checks.
    decision = challenger_provenance.get("operator_decision")
    approved = isinstance(decision, dict) and decision.get("operator_approved") is True
    if not approved:
        decision = challenger_provenance.get("system_decision")
        approved = isinstance(decision, dict) and decision.get("system_approved") is True
    if (
        source_kind != "manual"
        or not isinstance(substitute, dict)
        or substitute.get("kind") != "paper_shadow_and_promotion_gate"
        or not approved
    ):
        return None
    return {
        **substitute,
        "operator_id": decision.get("operator_id") or decision.get("actor"),
        "decided_at": decision.get("decided_at"),
        "motivation": decision.get("motivation"),
    }


def _challenger_rejection_reason(reason_codes: list[str]) -> str:
    if "benchmark_underperformance" in reason_codes:
        return "benchmark_underperformance"
    if "excessive_drawdown" in reason_codes:
        return "excessive_drawdown"
    if "negative_economic_evidence" in reason_codes:
        return "historical_underperformance"
    if "poor_window_consistency" in reason_codes:
        return "inconsistent_windows"
    if "data_quality_blocked" in reason_codes:
        return "data_quality_failure"
    if any(
        code
        in {
            "non_positive_challenger_quality",
            "challenger_positive_rate_below_floor",
            "mean_action_quality_not_superior",
            "positive_action_rate_not_superior",
        }
        for code in reason_codes
    ):
        return "shadow_underperformance"
    return "other"


class PostgresPromotionGateRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for Promotion Gate")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(
        self,
    ) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url,
            row_factory=dict_row,
        )
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def evaluate_next(
        self,
        *,
        challenger_id: UUID | None = None,
        ledger_gate: bool = False,
    ) -> dict[str, Any] | None:
        """Decide the next completed Shadow run. ``ledger_gate``
        (``PAPER_SHADOW_LEDGER_GATE_ENABLED``) applies the S4 step B rule to
        the ledger evidence frozen in the Shadow result."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        ("paper-promotion-gate-v2",),
                    )

                    await cur.execute(
                        """
                        select *
                        from public.champion_history
                        order by created_at desc, id desc
                        limit 1
                        """
                    )
                    current_champion = await cur.fetchone()
                    if current_champion is None:
                        raise PromotionGateError(
                            "Promotion Gate requires an incumbent Champion"
                        )
                    current_champion = dict(current_champion)
                    champion_baseline_validated = (
                        not is_unvalidated_incumbent_seed(current_champion)
                    )

                    candidate_filter = (
                        "and c.id = %s"
                        if challenger_id is not None
                        else ""
                    )
                    params: tuple[Any, ...] = (
                        (challenger_id,)
                        if challenger_id is not None
                        else ()
                    )
                    await cur.execute(
                        f"""
                        select
                          psr.id as paper_shadow_run_id,
                          psr.created_at as shadow_started_at,
                          psr.challenger_id,
                          psr.champion_strategy_version_id,
                          psr.challenger_strategy_version_id,
                          psr.config_snapshot as shadow_config_snapshot,
                          psr.provenance as shadow_run_provenance,
                          c.source_kind,
                          c.provenance as challenger_provenance,
                          csv.lineage as challenger_lineage,
                          csv.version as challenger_version,
                          csv.strategy_type as challenger_strategy_type,
                          csv.config_snapshot as challenger_config_snapshot,
                          csv.provenance as challenger_strategy_provenance,
                          csv.venue as challenger_venue,
                          csv.market_type as challenger_market_type,
                          psv.config_snapshot as champion_config_snapshot,
                          psv.venue as champion_venue,
                          psv.market_type as champion_market_type,
                          pr.id as shadow_result_id,
                          pr.created_at as shadow_result_created_at,
                          pr.observation_start,
                          pr.observation_end,
                          pr.evaluator_version,
                          pr.champion_metrics,
                          pr.challenger_metrics,
                          pr.comparison_metrics,
                          pr.provenance as shadow_result_provenance,
                          pse.created_at as shadow_completed_at
                        from public.paper_shadow_runs psr
                        join public.challengers c
                          on c.id = psr.challenger_id
                        join public.strategy_versions csv
                          on csv.id = psr.challenger_strategy_version_id
                        join public.strategy_versions psv
                          on psv.id = psr.champion_strategy_version_id
                        join lateral (
                          select ce.event_type
                          from public.challenger_events ce
                          where ce.challenger_id = c.id
                          order by ce.created_at desc, ce.id desc
                          limit 1
                        ) latest_challenger on true
                        join lateral (
                          select pe.event_type, pe.created_at
                          from public.paper_shadow_events pe
                          where pe.paper_shadow_run_id = psr.id
                          order by pe.created_at desc, pe.id desc
                          limit 1
                        ) pse on true
                        join lateral (
                          select r.*
                          from public.paper_shadow_results r
                          where r.paper_shadow_run_id = psr.id
                          order by r.created_at desc, r.id desc
                          limit 1
                        ) pr on true
                        join lateral (
                          select newest.id
                          from public.paper_shadow_runs newest
                          where newest.challenger_id = c.id
                          order by newest.created_at desc, newest.id desc
                          limit 1
                        ) latest_run on latest_run.id = psr.id
                        where latest_challenger.event_type in (
                            'shadow_completed',
                            'promotion_deferred',
                            'promotion_invalidated'
                          )
                          and pse.event_type = 'completed'
                          {candidate_filter}
                        order by psr.created_at asc, psr.id asc
                        """,
                        params,
                    )
                    candidates = [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
                    if not candidates:
                        return None

                    policy_snapshot = promotion_policy_snapshot(
                        ledger_gate=ledger_gate
                    )
                    policy_fingerprint = _fingerprint(policy_snapshot)

                    for candidate in candidates:
                        strategy_provenance = (
                            candidate.get(
                                "challenger_strategy_provenance"
                            )
                            if isinstance(
                                candidate.get(
                                    "challenger_strategy_provenance"
                                ),
                                dict,
                            )
                            else {}
                        )
                        challenger_provenance = (
                            candidate.get("challenger_provenance")
                            if isinstance(
                                candidate.get("challenger_provenance"),
                                dict,
                            )
                            else {}
                        )
                        manual_override = bool(
                            candidate.get("source_kind") == "manual"
                            and challenger_provenance.get(
                                "promotion_evidence_override"
                            )
                            is True
                        )

                        validation_summary = (
                            strategy_provenance.get(
                                "candidate_validation_summary"
                            )
                            if isinstance(
                                strategy_provenance.get(
                                    "candidate_validation_summary"
                                ),
                                dict,
                            )
                            else {}
                        )
                        historical = _historical_evidence(
                            validation_summary
                        )

                        evidence_policy = (
                            strategy_provenance.get("evidence_policy")
                            if isinstance(
                                strategy_provenance.get(
                                    "evidence_policy"
                                ),
                                dict,
                            )
                            else {}
                        )
                        if not manual_override:
                            config_snapshot = (
                                candidate.get(
                                    "challenger_config_snapshot"
                                )
                                or {}
                            )
                            strategy_version_candidates = list(
                                dict.fromkeys(
                                    str(value)
                                    for value in (
                                        config_snapshot.get("version"),
                                        config_snapshot.get("lineage"),
                                        candidate.get(
                                            "challenger_version"
                                        ),
                                        candidate.get(
                                            "challenger_lineage"
                                        ),
                                    )
                                    if value
                                )
                            )
                            exact_identity = (
                                strategy_provenance.get(
                                    "evidence_policy_identity"
                                )
                                if isinstance(
                                    strategy_provenance.get(
                                        "evidence_policy_identity"
                                    ),
                                    dict,
                                )
                                else {}
                            )
                            if (
                                exact_identity.get("exact_match_required")
                                is True
                            ):
                                # Stricter, never weaker: an autonomous child
                                # shares its parent's lineage, so only the
                                # child's exact Strategy Version evidence may
                                # be used. A missing exact identity leaves no
                                # candidate and the gate defers.
                                strategy_version_candidates = [
                                    str(value)
                                    for value in (
                                        exact_identity.get(
                                            "strategy_version"
                                        ),
                                    )
                                    if value
                                ]
                                evidence_policy = {}
                            await cur.execute(
                                """
                                select *
                                from public.learning_evidence_policy_evaluations
                                where lineage = %s
                                  and strategy_version = any(%s)
                                order by created_at desc, id desc
                                limit 1
                                """,
                                (
                                    candidate.get("challenger_lineage"),
                                    strategy_version_candidates,
                                ),
                            )
                            live_policy = await cur.fetchone()
                            if live_policy is not None:
                                live_policy = dict(live_policy)
                                evidence_policy = {
                                    "id": str(live_policy["id"]),
                                    "created_at": _normalize(
                                        live_policy.get("created_at")
                                    ),
                                    "learning_analysis_run_id": str(
                                        live_policy[
                                            "learning_analysis_run_id"
                                        ]
                                    ),
                                    "evidence_policy_version": (
                                        live_policy[
                                            "evidence_policy_version"
                                        ]
                                    ),
                                    "evidence_set_fingerprint": (
                                        live_policy[
                                            "evidence_set_fingerprint"
                                        ]
                                    ),
                                    "status": live_policy["status"],
                                    "lineage": live_policy.get("lineage"),
                                    "strategy_version": live_policy.get(
                                        "strategy_version"
                                    ),
                                    "primary_symbol": live_policy.get(
                                        "primary_symbol"
                                    ),
                                    "analysis_run_ids": (
                                        live_policy.get(
                                            "analysis_run_ids"
                                        )
                                        or []
                                    ),
                                    "policy_snapshot": (
                                        live_policy.get(
                                            "policy_snapshot"
                                        )
                                        or {}
                                    ),
                                    "result_json": (
                                        live_policy.get("result_json")
                                        or {}
                                    ),
                                }

                        await cur.execute(
                            """
                            select *
                            from public.champion_history
                            where strategy_version_id = %s
                              and created_at <= %s
                            order by created_at desc, id desc
                            limit 1
                            """,
                            (
                                candidate[
                                    "champion_strategy_version_id"
                                ],
                                candidate["shadow_started_at"],
                            ),
                        )
                        baseline_history = await cur.fetchone()
                        baseline_history = (
                            dict(baseline_history)
                            if baseline_history is not None
                            else {}
                        )

                        champion_metrics = (
                            candidate.get("champion_metrics") or {}
                        )
                        challenger_metrics = (
                            candidate.get("challenger_metrics") or {}
                        )
                        comparison_metrics = (
                            candidate.get("comparison_metrics") or {}
                        )
                        metrics_snapshot = {
                            "shadow_result_id": candidate[
                                "shadow_result_id"
                            ],
                            "evaluator_version": candidate[
                                "evaluator_version"
                            ],
                            "champion_metrics": champion_metrics,
                            "challenger_metrics": challenger_metrics,
                            "comparison_metrics": comparison_metrics,
                        }

                        shadow_core = {
                            "shadow_run_id": str(
                                candidate["paper_shadow_run_id"]
                            ),
                            "shadow_result_id": candidate[
                                "shadow_result_id"
                            ],
                            "started_at": _normalize(
                                candidate["shadow_started_at"]
                            ),
                            "completed_at": _normalize(
                                candidate.get("shadow_completed_at")
                            ),
                            "observation_start": _normalize(
                                candidate.get("observation_start")
                            ),
                            "observation_end": _normalize(
                                candidate.get("observation_end")
                            ),
                            "observation_count": int(
                                comparison_metrics.get(
                                    "observation_count"
                                )
                                or challenger_metrics.get(
                                    "observation_count"
                                )
                                or 0
                            ),
                            "evaluator_version": candidate[
                                "evaluator_version"
                            ],
                            "metrics": metrics_snapshot,
                        }
                        shadow_core["shadow_evidence_fingerprint"] = (
                            _fingerprint(shadow_core)
                        )

                        baseline_core = {
                            "strategy_version_id": str(
                                candidate[
                                    "champion_strategy_version_id"
                                ]
                            ),
                            "champion_history_id": (
                                baseline_history.get("id")
                            ),
                            "strategy_config_fingerprint": _fingerprint(
                                candidate.get(
                                    "champion_config_snapshot"
                                )
                                or {}
                            ),
                            "metrics": champion_metrics,
                            "snapshot_at": _normalize(
                                candidate["shadow_started_at"]
                            ),
                        }
                        baseline_core["snapshot_fingerprint"] = (
                            _fingerprint(baseline_core)
                        )

                        snapshot_core = {
                            "snapshot_version": (
                                PROMOTION_EVIDENCE_SNAPSHOT_VERSION
                            ),
                            "challenger_id": str(
                                candidate["challenger_id"]
                            ),
                            "challenger_strategy_version_id": str(
                                candidate[
                                    "challenger_strategy_version_id"
                                ]
                            ),
                            "shadow_evidence": shadow_core,
                            "champion_baseline_snapshot": baseline_core,
                            "historical_evidence": historical,
                            "evidence_policy": evidence_policy,
                            "regime_evidence": historical.get(
                                "regime_evidence"
                            )
                            or {},
                            "window_consistency": historical.get(
                                "window_consistency"
                            )
                            or {},
                            "economic_evidence": historical.get(
                                "economic_evidence"
                            )
                            or {},
                            "current_champion_at_evaluation": {
                                "strategy_version_id": str(
                                    current_champion[
                                        "strategy_version_id"
                                    ]
                                ),
                                "champion_history_id": current_champion[
                                    "id"
                                ],
                                "created_at": _normalize(
                                    current_champion.get("created_at")
                                ),
                            },
                            "manual_evidence_override": manual_override,
                        }
                        evidence_fingerprint = _fingerprint(snapshot_core)
                        evidence_snapshot = {
                            **snapshot_core,
                            "snapshot_fingerprint": evidence_fingerprint,
                        }

                        await cur.execute(
                            """
                            select *
                            from public.promotion_gate_decisions
                            where challenger_id = %s
                              and policy_fingerprint = %s
                              and evidence_fingerprint = %s
                            limit 1
                            """,
                            (
                                candidate["challenger_id"],
                                policy_fingerprint,
                                evidence_fingerprint,
                            ),
                        )
                        if await cur.fetchone() is not None:
                            continue

                        champion_is_current = (
                            current_champion["strategy_version_id"]
                            == candidate[
                                "champion_strategy_version_id"
                            ]
                        )
                        policy_result = evaluate_promotion_policy(
                            champion_metrics=champion_metrics,
                            challenger_metrics=challenger_metrics,
                            comparison_metrics=comparison_metrics,
                            historical_evidence=historical,
                            evidence_policy=evidence_policy,
                            champion_is_current=champion_is_current,
                            manual_evidence_override=manual_override,
                            shadow_config=candidate.get(
                                "shadow_config_snapshot"
                            ),
                            evidence_policy_substitute=(
                                _evidence_policy_substitute(
                                    source_kind=candidate.get("source_kind"),
                                    challenger_provenance=(
                                        challenger_provenance
                                    ),
                                )
                            ),
                            challenger_market=strategy_market(
                                candidate.get("challenger_venue"),
                                candidate.get("challenger_market_type"),
                            ),
                            champion_market=strategy_market(
                                candidate.get("champion_venue"),
                                candidate.get("champion_market_type"),
                            ),
                            champion_baseline_validated=(
                                champion_baseline_validated
                            ),
                            ledger_gate=ledger_gate,
                            ledger_evidence=(
                                comparison_metrics.get("shadow_ledger")
                                if isinstance(
                                    comparison_metrics.get("shadow_ledger"),
                                    dict,
                                )
                                else None
                            ),
                        )
                        if not champion_is_current:
                            policy_result["reason_details"][
                                "stale_champion_baseline"
                            ] = {
                                "shadow_champion_strategy_version_id": str(
                                    candidate[
                                        "champion_strategy_version_id"
                                    ]
                                ),
                                "current_champion_strategy_version_id": str(
                                    current_champion[
                                        "strategy_version_id"
                                    ]
                                ),
                            }
                            policy_result[
                                "next_evaluation_condition"
                            ] = {
                                "mode": "all",
                                "conditions": [
                                    {
                                        "type": (
                                            "new_shadow_run_against_"
                                            "current_champion"
                                        ),
                                        "champion_strategy_version_id": str(
                                            current_champion[
                                                "strategy_version_id"
                                            ]
                                        ),
                                    }
                                ],
                            }

                        await cur.execute(
                            """
                            insert into public.promotion_evidence_snapshots (
                              challenger_id,
                              paper_shadow_run_id,
                              shadow_result_id,
                              snapshot_version,
                              champion_strategy_version_id,
                              champion_history_id,
                              snapshot_fingerprint,
                              snapshot
                            )
                            values (%s, %s, %s, %s, %s, %s, %s, %s)
                            on conflict (
                              challenger_id,
                              snapshot_fingerprint
                            ) do nothing
                            returning *
                            """,
                            (
                                candidate["challenger_id"],
                                candidate["paper_shadow_run_id"],
                                candidate["shadow_result_id"],
                                PROMOTION_EVIDENCE_SNAPSHOT_VERSION,
                                candidate[
                                    "champion_strategy_version_id"
                                ],
                                baseline_history.get("id"),
                                evidence_fingerprint,
                                Jsonb(_normalize(evidence_snapshot)),
                            ),
                        )
                        snapshot_row = await cur.fetchone()
                        if snapshot_row is None:
                            await cur.execute(
                                """
                                select *
                                from public.promotion_evidence_snapshots
                                where challenger_id = %s
                                  and snapshot_fingerprint = %s
                                """,
                                (
                                    candidate["challenger_id"],
                                    evidence_fingerprint,
                                ),
                            )
                            snapshot_row = await cur.fetchone()
                        if snapshot_row is None:
                            raise PromotionGateError(
                                "Promotion evidence snapshot was not persisted"
                            )
                        snapshot_row = dict(snapshot_row)

                        await cur.execute(
                            """
                            select *
                            from public.promotion_gate_decisions
                            where challenger_id = %s
                            order by
                              evaluation_sequence_number desc,
                              id desc
                            limit 1
                            """,
                            (candidate["challenger_id"],),
                        )
                        previous = await cur.fetchone()
                        previous = (
                            dict(previous)
                            if previous is not None
                            else None
                        )
                        sequence = (
                            int(
                                previous[
                                    "evaluation_sequence_number"
                                ]
                            )
                            + 1
                            if previous is not None
                            else 1
                        )

                        provenance = {
                            "policy_result": policy_result,
                            "shadow_config_snapshot": (
                                candidate.get("shadow_config_snapshot")
                                or {}
                            ),
                            "shadow_run_provenance": (
                                candidate.get("shadow_run_provenance")
                                or {}
                            ),
                            "shadow_result_provenance": (
                                candidate.get("shadow_result_provenance")
                                or {}
                            ),
                            "current_champion_history_id": (
                                current_champion["id"]
                            ),
                            "execution_authority": False,
                            "paper_agent_mutation": False,
                            "risk_guard_mutation": False,
                            "live_authority": False,
                            "automatic_rollback": False,
                        }

                        await cur.execute(
                            """
                            insert into public.promotion_gate_decisions (
                              paper_shadow_run_id,
                              shadow_result_id,
                              challenger_id,
                              champion_strategy_version_id,
                              challenger_strategy_version_id,
                              promotion_evidence_snapshot_id,
                              evaluation_sequence_number,
                              previous_evaluation_id,
                              policy_version,
                              policy_fingerprint,
                              evidence_fingerprint,
                              decision,
                              reason_code,
                              primary_reason_code,
                              reason_codes,
                              reason_details,
                              next_evaluation_condition,
                              execution_authority,
                              policy_snapshot,
                              metrics_snapshot,
                              provenance
                            )
                            values (
                              %s, %s, %s, %s, %s, %s, %s, %s,
                              %s, %s, %s, %s, %s, %s, %s, %s,
                              %s, false, %s, %s, %s
                            )
                            on conflict (
                              challenger_id,
                              policy_fingerprint,
                              evidence_fingerprint
                            ) do nothing
                            returning *
                            """,
                            (
                                candidate["paper_shadow_run_id"],
                                candidate["shadow_result_id"],
                                candidate["challenger_id"],
                                candidate[
                                    "champion_strategy_version_id"
                                ],
                                candidate[
                                    "challenger_strategy_version_id"
                                ],
                                snapshot_row["id"],
                                sequence,
                                (
                                    previous["id"]
                                    if previous is not None
                                    else None
                                ),
                                PROMOTION_POLICY_VERSION,
                                policy_fingerprint,
                                evidence_fingerprint,
                                policy_result["decision"],
                                policy_result[
                                    "primary_reason_code"
                                ],
                                policy_result[
                                    "primary_reason_code"
                                ],
                                Jsonb(
                                    policy_result["reason_codes"]
                                ),
                                Jsonb(
                                    policy_result["reason_details"]
                                ),
                                Jsonb(
                                    policy_result[
                                        "next_evaluation_condition"
                                    ]
                                ),
                                Jsonb(policy_snapshot),
                                Jsonb(metrics_snapshot),
                                Jsonb(_normalize(provenance)),
                            ),
                        )
                        decision_row = await cur.fetchone()
                        if decision_row is None:
                            continue
                        decision_row = dict(decision_row)

                        source_ref = {
                            "promotion_gate_decision_id": (
                                decision_row["id"]
                            ),
                            "evaluation_sequence_number": sequence,
                            "promotion_evidence_snapshot_id": (
                                snapshot_row["id"]
                            ),
                            "paper_shadow_run_id": str(
                                candidate["paper_shadow_run_id"]
                            ),
                            "shadow_result_id": candidate[
                                "shadow_result_id"
                            ],
                            "policy_version": PROMOTION_POLICY_VERSION,
                            "policy_fingerprint": policy_fingerprint,
                            "evidence_fingerprint": evidence_fingerprint,
                        }

                        decision = policy_result["decision"]
                        if decision == "PROMOTED":
                            await cur.execute(
                                """
                                insert into public.challenger_events (
                                  challenger_id,
                                  event_type,
                                  source,
                                  source_ref,
                                  reason_details
                                )
                                values (
                                  %s, 'promoted', 'policy', %s, %s
                                )
                                """,
                                (
                                    candidate["challenger_id"],
                                    Jsonb(source_ref),
                                    Jsonb(
                                        {
                                            "primary_reason_code": (
                                                policy_result[
                                                    "primary_reason_code"
                                                ]
                                            ),
                                            "reason_codes": (
                                                policy_result[
                                                    "reason_codes"
                                                ]
                                            ),
                                            "checks": policy_result[
                                                "checks"
                                            ],
                                            "execution_authority": False,
                                        }
                                    ),
                                ),
                            )
                            await cur.execute(
                                """
                                insert into public.champion_history (
                                  strategy_version_id,
                                  previous_champion_version_id,
                                  challenger_id,
                                  action,
                                  reason_code,
                                  reason_details,
                                  provenance
                                )
                                values (
                                  %s, %s, %s, 'promoted', %s, %s, %s
                                )
                                """,
                                (
                                    candidate[
                                        "challenger_strategy_version_id"
                                    ],
                                    # A first Champion has no previous
                                    # one: a rollback can never return to
                                    # the unvalidated seed.
                                    (
                                        current_champion[
                                            "strategy_version_id"
                                        ]
                                        if champion_baseline_validated
                                        else None
                                    ),
                                    candidate["challenger_id"],
                                    policy_result[
                                        "primary_reason_code"
                                    ],
                                    Jsonb(
                                        {
                                            "promotion_gate_decision_id": (
                                                decision_row["id"]
                                            ),
                                            "evaluation_sequence_number": (
                                                sequence
                                            ),
                                            "promotion_evidence_snapshot_id": (
                                                snapshot_row["id"]
                                            ),
                                            "paper_shadow_run_id": str(
                                                candidate[
                                                    "paper_shadow_run_id"
                                                ]
                                            ),
                                            "checks": policy_result[
                                                "checks"
                                            ],
                                            "first_champion": (
                                                not champion_baseline_validated
                                            ),
                                            "replaced_unvalidated_seed_version_id": (
                                                None
                                                if champion_baseline_validated
                                                else str(
                                                    current_champion[
                                                        "strategy_version_id"
                                                    ]
                                                )
                                            ),
                                        }
                                    ),
                                    Jsonb(
                                        {
                                            "policy_version": (
                                                PROMOTION_POLICY_VERSION
                                            ),
                                            "policy_fingerprint": (
                                                policy_fingerprint
                                            ),
                                            "evidence_fingerprint": (
                                                evidence_fingerprint
                                            ),
                                            "execution_authority": False,
                                            "paper_agent_mutation": False,
                                            "risk_guard_mutation": False,
                                            "live_authority": False,
                                            "automatic_rollback": False,
                                        }
                                    ),
                                ),
                            )
                        elif decision == "REJECTED":
                            await cur.execute(
                                """
                                insert into public.challenger_events (
                                  challenger_id,
                                  event_type,
                                  reason_code,
                                  reason_details,
                                  source,
                                  source_ref
                                )
                                values (
                                  %s, 'rejected', %s, %s, 'policy', %s
                                )
                                """,
                                (
                                    candidate["challenger_id"],
                                    _challenger_rejection_reason(
                                        policy_result["reason_codes"]
                                    ),
                                    Jsonb(
                                        {
                                            "primary_reason_code": (
                                                policy_result[
                                                    "primary_reason_code"
                                                ]
                                            ),
                                            "reason_codes": (
                                                policy_result[
                                                    "reason_codes"
                                                ]
                                            ),
                                            "reason_details": (
                                                policy_result[
                                                    "reason_details"
                                                ]
                                            ),
                                            "checks": policy_result[
                                                "checks"
                                            ],
                                            "execution_authority": False,
                                        }
                                    ),
                                    Jsonb(source_ref),
                                ),
                            )
                        elif decision == "DEFERRED":
                            await cur.execute(
                                """
                                insert into public.challenger_events (
                                  challenger_id,
                                  event_type,
                                  reason_details,
                                  source,
                                  source_ref
                                )
                                values (
                                  %s,
                                  'promotion_deferred',
                                  %s,
                                  'policy',
                                  %s
                                )
                                """,
                                (
                                    candidate["challenger_id"],
                                    Jsonb(
                                        {
                                            "primary_reason_code": (
                                                policy_result[
                                                    "primary_reason_code"
                                                ]
                                            ),
                                            "reason_codes": (
                                                policy_result[
                                                    "reason_codes"
                                                ]
                                            ),
                                            "next_evaluation_condition": (
                                                policy_result[
                                                    "next_evaluation_condition"
                                                ]
                                            ),
                                            "execution_authority": False,
                                        }
                                    ),
                                    Jsonb(source_ref),
                                ),
                            )
                        elif decision == "INVALIDATED":
                            await cur.execute(
                                """
                                insert into public.challenger_events (
                                  challenger_id,
                                  event_type,
                                  reason_details,
                                  source,
                                  source_ref
                                )
                                values (
                                  %s,
                                  'promotion_invalidated',
                                  %s,
                                  'policy',
                                  %s
                                )
                                """,
                                (
                                    candidate["challenger_id"],
                                    Jsonb(
                                        {
                                            "primary_reason_code": (
                                                policy_result[
                                                    "primary_reason_code"
                                                ]
                                            ),
                                            "reason_codes": (
                                                policy_result[
                                                    "reason_codes"
                                                ]
                                            ),
                                            "next_evaluation_condition": (
                                                policy_result[
                                                    "next_evaluation_condition"
                                                ]
                                            ),
                                            "execution_authority": False,
                                        }
                                    ),
                                    Jsonb(source_ref),
                                ),
                            )

                        return decision_row

                    return None
        except PromotionGateError:
            raise
        except Exception as exc:
            raise PromotionGateError(
                f"Promotion Gate evaluation failed: {exc}"
            ) from exc
