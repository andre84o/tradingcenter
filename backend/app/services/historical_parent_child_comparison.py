from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any

from app.config import evidence_floor_violations
from app.services.immutable_child_candidate import (
    IMMUTABLE_CHILD_VERSION,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.research_child_execution import (
    RESEARCH_CHILD_EXECUTION_VERSION,
)
from app.services.research_validation import challenger_eligibility


HISTORICAL_COMPARISON_VERSION = "historical-parent-child-comparison-v1"
HISTORICAL_COMPARISON_POLICY_VERSION = (
    "challenger-gates-plus-positive-parent-delta-v1"
)

_REPORT_CORE_KEYS = (
    "research_child_execution_version",
    "execution_contract_fingerprint",
    "plan_fingerprint",
    "parent_binding_fingerprint",
    "child_candidate_fingerprint",
    "per_symbol",
)


class HistoricalParentChildComparisonError(RuntimeError):
    pass


__all__ = [
    "HISTORICAL_COMPARISON_POLICY_VERSION",
    "HISTORICAL_COMPARISON_VERSION",
    "HistoricalParentChildComparisonError",
    "compare_historical_parent_child",
    "paired_window_deltas",
]


def _d(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise HistoricalParentChildComparisonError(
            f"Expected decimal metric, got {value!r}"
        )


def _report_core(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        key: deepcopy(payload.get(key))
        for key in _REPORT_CORE_KEYS
    }


def _window_index(row: dict[str, Any]) -> int:
    window = row.get("window")
    window = window if isinstance(window, dict) else {}
    try:
        return int(window.get("index"))
    except (TypeError, ValueError) as exc:
        raise HistoricalParentChildComparisonError(
            "Walk-forward window is missing a numeric index"
        ) from exc


def _window_map(
    summary: dict[str, Any],
) -> dict[int, dict[str, Any]]:
    rows = summary.get("windows")
    rows = rows if isinstance(rows, list) else []
    mapped: dict[int, dict[str, Any]] = {}
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        row = dict(raw)
        index = _window_index(row)
        if index in mapped:
            raise HistoricalParentChildComparisonError(
                "Duplicate walk-forward window index"
            )
        mapped[index] = row
    return mapped


def _window_identity(row: dict[str, Any]) -> str:
    window = row.get("window")
    window = window if isinstance(window, dict) else {}
    identity = {
        "index": window.get("index"),
        "train_start": window.get("train_start"),
        "train_end": window.get("train_end"),
        "test_start": window.get("test_start"),
        "test_end": window.get("test_end"),
        "purge_minutes": window.get("purge_minutes"),
        "embargo_minutes": window.get("embargo_minutes"),
    }
    return canonical_fingerprint(identity)


def _strategy_return(row: dict[str, Any]) -> Decimal:
    strategy = row.get("strategy")
    strategy = strategy if isinstance(strategy, dict) else {}
    if strategy.get("return_pct") is None:
        raise HistoricalParentChildComparisonError(
            "Paired window is missing strategy return_pct"
        )
    return _d(strategy["return_pct"])


def _window_regime_key(row: dict[str, Any]) -> str | None:
    regime = row.get("regime")
    if not isinstance(regime, dict):
        return None
    trend = regime.get("trend_regime")
    volatility = regime.get("volatility_regime")
    if not trend or not volatility:
        return None
    return f"{trend}:{volatility}"


def paired_window_deltas(
    *,
    parent_summary: dict[str, Any],
    child_summary: dict[str, Any],
) -> list[dict[str, Any]]:
    """Pair parent/child walk-forward windows on identical partitions.

    Shared by E4 and the autonomous parameter track so both use the same
    window identity (index, train/test bounds, purge, embargo) and the same
    strict child-minus-parent strategy return delta. Raises on any integrity
    problem instead of silently comparing different partitions.
    """

    parent_windows = _window_map(parent_summary)
    child_windows = _window_map(child_summary)
    if not parent_windows or not child_windows:
        raise HistoricalParentChildComparisonError(
            "required_historical_data_unavailable"
        )
    if set(parent_windows) != set(child_windows):
        raise HistoricalParentChildComparisonError(
            "paired_window_set_mismatch"
        )
    rows: list[dict[str, Any]] = []
    for index in sorted(parent_windows):
        parent_row = parent_windows[index]
        child_row = child_windows[index]
        if _window_identity(parent_row) != _window_identity(child_row):
            raise HistoricalParentChildComparisonError(
                f"paired_window_identity_mismatch:{index}"
            )
        rows.append(
            {
                "index": index,
                "child_minus_parent_return_pct": (
                    _strategy_return(child_row)
                    - _strategy_return(parent_row)
                ),
                "child_return_pct": _strategy_return(child_row),
                "regime": (
                    _window_regime_key(child_row)
                    or _window_regime_key(parent_row)
                ),
            }
        )
    return rows


def _criteria_settings(
    test_plan: dict[str, Any],
) -> SimpleNamespace:
    criteria = (
        test_plan.get("criteria")
        if isinstance(test_plan.get("criteria"), dict)
        else {}
    )
    success = (
        criteria.get("success")
        if isinstance(criteria.get("success"), dict)
        else {}
    )
    minimum_windows = (
        success.get("minimum_windows")
        if isinstance(success.get("minimum_windows"), dict)
        else {}
    )
    minimum_trades = (
        success.get("minimum_trades")
        if isinstance(success.get("minimum_trades"), dict)
        else {}
    )
    drawdown = (
        success.get("worst_max_drawdown_pct")
        if isinstance(
            success.get("worst_max_drawdown_pct"),
            dict,
        )
        else {}
    )
    try:
        min_windows = int(minimum_windows["value"])
        min_trades = int(minimum_trades["value"])
        max_drawdown = Decimal(str(drawdown["value"]))
    except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
        raise HistoricalParentChildComparisonError(
            "D4 success criteria are incomplete"
        ) from exc

    if str(minimum_windows.get("operator")) != ">=":
        raise HistoricalParentChildComparisonError(
            "Unsupported D4 minimum_windows operator"
        )
    if str(minimum_trades.get("operator")) != ">=":
        raise HistoricalParentChildComparisonError(
            "Unsupported D4 minimum_trades operator"
        )
    if str(drawdown.get("operator")) != "<=":
        raise HistoricalParentChildComparisonError(
            "Unsupported D4 drawdown operator"
        )

    criteria = {
        "research_challenger_min_windows": min_windows,
        "research_challenger_min_trades": min_trades,
        "research_challenger_max_drawdown_pct": max_drawdown,
    }
    # A stored plan cannot carry a gate looser than the code floors.
    violations = evidence_floor_violations(criteria)
    if violations:
        raise HistoricalParentChildComparisonError(
            "D4 success criteria are below the evidence floors: "
            + "; ".join(violations)
        )
    return SimpleNamespace(**criteria)


def _expected_symbols(
    test_plan: dict[str, Any],
) -> list[str]:
    historical = (
        test_plan.get("historical_test")
        if isinstance(test_plan.get("historical_test"), dict)
        else {}
    )
    scope = (
        historical.get("scope")
        if isinstance(historical.get("scope"), dict)
        else {}
    )
    symbols = sorted(
        {
            str(value).strip()
            for value in (scope.get("symbols") or [])
            if str(value or "").strip()
        }
    )
    if not symbols:
        raise HistoricalParentChildComparisonError(
            "E4 requires explicit D4 symbol scope"
        )
    return symbols


def _validate_execution_report(
    *,
    test_plan: dict[str, Any],
    child_candidate: dict[str, Any],
    execution_report: dict[str, Any],
) -> None:
    if (
        str(child_candidate.get("immutable_child_version") or "")
        != IMMUTABLE_CHILD_VERSION
    ):
        raise HistoricalParentChildComparisonError(
            "E4 requires the current E2 immutable child version"
        )
    if (
        str(execution_report.get("research_child_execution_version") or "")
        != RESEARCH_CHILD_EXECUTION_VERSION
    ):
        raise HistoricalParentChildComparisonError(
            "E4 requires the current E3 execution report version"
        )
    if str(execution_report.get("status") or "") != "COMPLETED":
        raise HistoricalParentChildComparisonError(
            "E3 paired execution is not complete"
        )
    if (
        str(execution_report.get("plan_fingerprint") or "")
        != str(test_plan.get("plan_fingerprint") or "")
    ):
        raise HistoricalParentChildComparisonError(
            "E3 report does not belong to the supplied D4 plan"
        )
    if (
        str(execution_report.get("child_candidate_fingerprint") or "")
        != str(child_candidate.get("child_candidate_fingerprint") or "")
    ):
        raise HistoricalParentChildComparisonError(
            "E3 report does not belong to the supplied E2 child"
        )

    supplied = str(
        execution_report.get("execution_report_fingerprint") or ""
    ).strip()
    expected = canonical_fingerprint(
        _report_core(execution_report)
    )
    if not supplied or supplied != expected:
        raise HistoricalParentChildComparisonError(
            "E3 execution report fingerprint mismatch"
        )

    authority = (
        execution_report.get("authority")
        if isinstance(execution_report.get("authority"), dict)
        else {}
    )
    if any(bool(value) for value in authority.values()):
        raise HistoricalParentChildComparisonError(
            "E3 completed report unexpectedly grants downstream authority"
        )


def compare_historical_parent_child(
    *,
    test_plan: dict[str, Any],
    child_candidate: dict[str, Any],
    execution_report: dict[str, Any],
) -> dict[str, Any]:
    plan = deepcopy(test_plan if isinstance(test_plan, dict) else {})
    child = deepcopy(
        child_candidate if isinstance(child_candidate, dict) else {}
    )
    report = deepcopy(
        execution_report if isinstance(execution_report, dict) else {}
    )
    _validate_execution_report(
        test_plan=plan,
        child_candidate=child,
        execution_report=report,
    )

    expected_symbols = _expected_symbols(plan)
    per_symbol = (
        report.get("per_symbol")
        if isinstance(report.get("per_symbol"), dict)
        else {}
    )
    integrity_reasons: list[str] = []
    if set(per_symbol) != set(expected_symbols):
        integrity_reasons.append(
            "explicit_symbol_not_evaluable"
        )

    eligibility_input: dict[str, dict[str, Any]] = {}
    paired_deltas: list[Decimal] = []
    paired_windows = 0
    symbol_results: dict[str, dict[str, Any]] = {}

    for symbol in expected_symbols:
        payload = per_symbol.get(symbol)
        if not isinstance(payload, dict):
            continue
        parent_payload = (
            payload.get("parent")
            if isinstance(payload.get("parent"), dict)
            else {}
        )
        child_payload = (
            payload.get("child")
            if isinstance(payload.get("child"), dict)
            else {}
        )
        parent_summary = (
            parent_payload.get("summary")
            if isinstance(parent_payload.get("summary"), dict)
            else {}
        )
        child_summary = (
            child_payload.get("summary")
            if isinstance(child_payload.get("summary"), dict)
            else {}
        )
        if not parent_summary or not child_summary:
            integrity_reasons.append(
                f"{symbol}:missing_parent_or_child_summary"
            )
            continue

        eligibility_input[symbol] = {
            "walk_forward": child_summary,
        }
        try:
            parent_windows = _window_map(parent_summary)
            child_windows = _window_map(child_summary)
        except HistoricalParentChildComparisonError as exc:
            integrity_reasons.append(
                f"{symbol}:window_integrity:{exc}"
            )
            continue

        if not parent_windows or not child_windows:
            integrity_reasons.append(
                f"{symbol}:required_historical_data_unavailable"
            )
            continue
        if set(parent_windows) != set(child_windows):
            integrity_reasons.append(
                f"{symbol}:paired_window_set_mismatch"
            )
            continue

        symbol_deltas: list[Decimal] = []
        aligned = True
        for index in sorted(parent_windows):
            parent_row = parent_windows[index]
            child_row = child_windows[index]
            if _window_identity(parent_row) != _window_identity(child_row):
                integrity_reasons.append(
                    f"{symbol}:paired_window_identity_mismatch:{index}"
                )
                aligned = False
                break
            try:
                delta = (
                    _strategy_return(child_row)
                    - _strategy_return(parent_row)
                )
            except HistoricalParentChildComparisonError as exc:
                integrity_reasons.append(
                    f"{symbol}:paired_metric_missing:{exc}"
                )
                aligned = False
                break
            symbol_deltas.append(delta)

        if not aligned:
            continue

        paired_windows += len(symbol_deltas)
        paired_deltas.extend(symbol_deltas)
        mean_delta = (
            sum(symbol_deltas, Decimal("0"))
            / Decimal(len(symbol_deltas))
        )
        symbol_results[symbol] = {
            "paired_windows": len(symbol_deltas),
            "mean_child_minus_parent_return_pct": str(
                mean_delta
            ),
            "parent_summary_fingerprint": str(
                parent_payload.get("summary_fingerprint") or ""
            ),
            "child_summary_fingerprint": str(
                child_payload.get("summary_fingerprint") or ""
            ),
        }

    settings = _criteria_settings(plan)
    eligibility = challenger_eligibility(
        per_symbol=eligibility_input,
        settings=settings,
    )
    checks = (
        eligibility.get("checks")
        if isinstance(eligibility.get("checks"), dict)
        else {}
    )
    minimum_windows_passed = bool(
        (checks.get("minimum_windows") or {}).get("passed")
    )
    minimum_trades_passed = bool(
        (checks.get("minimum_trades") or {}).get("passed")
    )
    adequate_sample = (
        minimum_windows_passed
        and minimum_trades_passed
    )

    parent_mean_delta: Decimal | None = None
    if paired_deltas:
        parent_mean_delta = (
            sum(paired_deltas, Decimal("0"))
            / Decimal(len(paired_deltas))
        )
    parent_improvement = {
        "threshold_pct": "0",
        "operator": ">",
        "paired_windows": paired_windows,
        "mean_child_minus_parent_return_pct": (
            str(parent_mean_delta)
            if parent_mean_delta is not None
            else None
        ),
        "passed": (
            parent_mean_delta is not None
            and parent_mean_delta > Decimal("0")
        ),
    }

    if integrity_reasons:
        classification = "INCONCLUSIVE"
        decision = "RESEARCH_REVIEW_REQUIRED"
        next_stage = "research_review"
    elif not adequate_sample:
        classification = "INCONCLUSIVE"
        decision = "INSUFFICIENT_EVIDENCE"
        next_stage = "research_review"
    elif (
        eligibility.get("eligible") is True
        and parent_improvement["passed"] is True
    ):
        classification = "SUCCESS"
        decision = "CHILD_OUTPERFORMED_PARENT_AND_BENCHMARKS"
        next_stage = "closed_learning_loop_success"
    else:
        classification = "FAILED_SUCCESS_CRITERIA"
        decision = "CHILD_DID_NOT_CLEAR_ALL_GATES"
        next_stage = "closed_learning_loop_failure"

    comparison_core = {
        "historical_comparison_version": (
            HISTORICAL_COMPARISON_VERSION
        ),
        "historical_comparison_policy_version": (
            HISTORICAL_COMPARISON_POLICY_VERSION
        ),
        "plan_fingerprint": plan["plan_fingerprint"],
        "child_candidate_fingerprint": child[
            "child_candidate_fingerprint"
        ],
        "execution_report_fingerprint": report[
            "execution_report_fingerprint"
        ],
        "classification": classification,
        "decision": decision,
        "child_challenger_gate": eligibility,
        "parent_improvement": parent_improvement,
        "symbol_results": symbol_results,
        "integrity_reasons": sorted(set(integrity_reasons)),
    }
    return {
        **comparison_core,
        "comparison_fingerprint": canonical_fingerprint(
            comparison_core
        ),
        "next_stage": next_stage,
        "authority": {
            "challenger_creation": False,
            "paper_mutation": False,
            "risk_guard_mutation": False,
            "promotion": False,
            "live_execution": False,
        },
        "warnings": [
            (
                "E4 classifies historical evidence only. SUCCESS does not "
                "create a Challenger or grant PAPER/LIVE authority."
            ),
            (
                "Parent improvement v1 is a strict positive paired mean "
                "return delta under identical D4 windows and costs."
            ),
        ],
    }
