from __future__ import annotations

from typing import Any
from uuid import UUID

from app.services.historical_validation_adapter import (
    normalize_historical_validation_observations,
)
from app.services.learning_analyzer import (
    ANALYSIS_POLICY_VERSION,
    ANALYZER_VERSION,
    FEATURE_REGISTRY,
    FEATURE_REGISTRY_VERSION,
)


PREFLIGHT_VERSION = "adapter-preflight-v1"


class HistoricalValidationPreflightError(RuntimeError):
    pass


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _path_value(item: dict[str, Any], path: tuple[str, ...]) -> Any:
    current: Any = item
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _regime_available(item: dict[str, Any]) -> bool:
    regime = _dict(item.get("entry_market_regime"))
    return bool(
        regime.get("primary_regime")
        or regime.get("regime")
        or regime.get("trend_regime")
    )


def _coverage_row(
    *,
    name: str,
    available: int,
    total: int,
    affects: str,
) -> dict[str, Any]:
    missing = max(total - available, 0)
    coverage_pct = (
        round((available / total) * 100, 2)
        if total > 0
        else None
    )
    return {
        "name": name,
        "available": available,
        "missing": missing,
        "total": total,
        "coverage_pct": coverage_pct,
        "severity": "warning" if missing > 0 else "info",
        "affects": affects,
    }


def _issue(
    *,
    code: str,
    severity: str,
    message: str,
    affects: str,
) -> dict[str, str]:
    return {
        "code": code,
        "severity": severity,
        "message": message,
        "affects": affects,
    }


def _not_ready_report(
    *,
    experiment_id: Any,
    experiment_status: str,
    existing_run_id: str | None,
    core_checks: list[dict[str, Any]],
    issues: list[dict[str, str]],
) -> dict[str, Any]:
    return {
        "preflight_version": PREFLIGHT_VERSION,
        "status": "NOT_READY",
        "can_run": False,
        "research_experiment_id": (
            str(experiment_id) if experiment_id else None
        ),
        "research_experiment_status": experiment_status or "unknown",
        "existing_run_id": existing_run_id,
        "analyzer_version": ANALYZER_VERSION,
        "analysis_policy_version": ANALYSIS_POLICY_VERSION,
        "feature_registry_version": FEATURE_REGISTRY_VERSION,
        "metrics": {
            "windows_read": 0,
            "trade_records_seen": 0,
            "trade_records_normalized": 0,
            "trade_records_skipped": 0,
            "winner_count": 0,
            "loser_count": 0,
            "flat_count": 0,
        },
        "core_checks": core_checks,
        "issues": issues,
        "feature_coverage": [],
    }


def evaluate_historical_validation_preflight(
    *,
    experiment: dict[str, Any],
    windows: list[dict[str, Any]],
    existing_run_id: str | None,
) -> dict[str, Any]:
    issues: list[dict[str, str]] = []
    core_checks: list[dict[str, Any]] = []

    def add_check(
        *,
        code: str,
        ok: bool,
        message: str,
        blocking: bool = True,
    ) -> None:
        core_checks.append(
            {
                "code": code,
                "ok": ok,
                "severity": (
                    "info"
                    if ok
                    else "blocking"
                    if blocking
                    else "warning"
                ),
                "message": message,
            }
        )
        if not ok:
            issues.append(
                _issue(
                    code=code,
                    severity=(
                        "blocking" if blocking else "warning"
                    ),
                    message=message,
                    affects="historical_validation",
                )
            )

    status = str(experiment.get("status") or "")
    add_check(
        code="experiment_completed",
        ok=status == "completed",
        message=(
            "Research experiment is completed."
            if status == "completed"
            else (
                "Research experiment must be completed before "
                "historical validation."
            )
        ),
    )

    experiment_id = experiment.get("id")
    add_check(
        code="experiment_id_present",
        ok=bool(experiment_id),
        message=(
            "Research experiment provenance id is present."
            if experiment_id
            else "Research experiment is missing its provenance id."
        ),
    )

    config_snapshot = _dict(experiment.get("config_snapshot"))
    genome = _dict(config_snapshot.get("genome"))
    strategy_identity = (
        experiment.get("strategy_version")
        or genome.get("version")
        or genome.get("lineage")
        or experiment.get("lineage")
    )
    add_check(
        code="strategy_identity_present",
        ok=bool(strategy_identity),
        message=(
            "Strategy identity/version provenance is available."
            if strategy_identity
            else "Strategy identity/version provenance is missing."
        ),
    )

    add_check(
        code="analysis_identity_available",
        ok=existing_run_id is None,
        message=(
            "No existing Learning Analysis uses this exact identity."
            if existing_run_id is None
            else (
                "An immutable Learning Analysis already exists for this "
                "experiment/analyzer/policy/registry identity."
            )
        ),
    )

    if status != "completed" or not experiment_id:
        return _not_ready_report(
            experiment_id=experiment_id,
            experiment_status=status,
            existing_run_id=existing_run_id,
            core_checks=core_checks,
            issues=issues,
        )

    add_check(
        code="windows_available",
        ok=len(windows) > 0,
        message=(
            f"{len(windows)} persisted research windows are available."
            if windows
            else "No persisted research windows are available."
        ),
    )

    normalized = normalize_historical_validation_observations(
        experiment=experiment,
        windows=windows,
    )
    observations = normalized["observations"]
    seen = int(normalized["trade_records_seen"])
    mapped = int(normalized["trade_records_normalized"])
    skipped = int(normalized["trade_records_skipped"])

    add_check(
        code="trade_audit_available",
        ok=seen > 0,
        message=(
            f"{seen} persisted trade records were found."
            if seen > 0
            else (
                "No persisted trade records were found in research "
                "windows."
            )
        ),
    )
    add_check(
        code="observations_mapped",
        ok=mapped > 0,
        message=(
            f"{mapped} learning observations can be mapped."
            if mapped > 0
            else (
                "No learning observations can be mapped from "
                "persisted trade records."
            )
        ),
    )

    wins = sum(
        1
        for item in observations
        if str(item.get("outcome") or "").lower() == "win"
    )
    losses = sum(
        1
        for item in observations
        if str(item.get("outcome") or "").lower() == "loss"
    )
    flats = max(mapped - wins - losses, 0)

    add_check(
        code="comparable_outcomes_available",
        ok=wins > 0 and losses > 0,
        message=(
            (
                "Winner/loser comparison is available "
                f"({wins} wins, {losses} losses)."
            )
            if wins > 0 and losses > 0
            else (
                "Historical validation requires at least one winner "
                "and one loser for meaningful winner/loser feature "
                "comparison."
            )
        ),
    )

    if skipped > 0:
        issues.append(
            _issue(
                code="trade_records_skipped",
                severity="warning",
                message=(
                    f"{skipped} persisted trade records could not be "
                    "normalized and will be excluded from analysis."
                ),
                affects="sample_coverage",
            )
        )

    total = len(observations)
    feature_coverage: list[dict[str, Any]] = []

    for spec in FEATURE_REGISTRY:
        available = sum(
            1
            for item in observations
            if _path_value(item, spec.path) is not None
        )
        feature_coverage.append(
            _coverage_row(
                name=spec.name,
                available=available,
                total=total,
                affects="feature_comparison",
            )
        )

    context_fields = (
        (
            "entry_market_regime",
            lambda item: _regime_available(item),
            "regime_summary",
        ),
        (
            "net_return_pct",
            lambda item: item.get("net_return_pct") is not None,
            "return_summary",
        ),
        (
            "mfe_pct",
            lambda item: item.get("mfe_pct") is not None,
            "path_metrics",
        ),
        (
            "mae_pct",
            lambda item: item.get("mae_pct") is not None,
            "path_metrics",
        ),
    )
    for name, predicate, affects in context_fields:
        available = sum(
            1 for item in observations if predicate(item)
        )
        feature_coverage.append(
            _coverage_row(
                name=name,
                available=available,
                total=total,
                affects=affects,
            )
        )

    for row in feature_coverage:
        if row["severity"] != "warning":
            continue
        issues.append(
            _issue(
                code=f"coverage:{row['name']}",
                severity="warning",
                message=(
                    f"{row['name']} coverage is "
                    f"{row['available']}/{row['total']} "
                    f"({row['coverage_pct']}%)."
                ),
                affects=str(row["affects"]),
            )
        )

    blocking = any(
        issue["severity"] == "blocking"
        for issue in issues
    )
    warnings = any(
        issue["severity"] == "warning"
        for issue in issues
    )

    final_status = (
        "NOT_READY"
        if blocking
        else "READY_WITH_WARNINGS"
        if warnings
        else "READY"
    )

    return {
        "preflight_version": PREFLIGHT_VERSION,
        "status": final_status,
        "can_run": not blocking,
        "research_experiment_id": str(experiment_id),
        "research_experiment_status": status,
        "existing_run_id": existing_run_id,
        "analyzer_version": ANALYZER_VERSION,
        "analysis_policy_version": ANALYSIS_POLICY_VERSION,
        "feature_registry_version": FEATURE_REGISTRY_VERSION,
        "metrics": {
            "windows_read": int(normalized["windows_read"]),
            "trade_records_seen": seen,
            "trade_records_normalized": mapped,
            "trade_records_skipped": skipped,
            "winner_count": wins,
            "loser_count": losses,
            "flat_count": flats,
        },
        "core_checks": core_checks,
        "issues": issues,
        "feature_coverage": feature_coverage,
    }


async def run_historical_validation_preflight(
    *,
    experiment_id: UUID,
    research_repository: Any,
    learning_repository: Any,
) -> dict[str, Any]:
    experiment = await research_repository.get_experiment(
        experiment_id=experiment_id
    )
    if experiment is None:
        raise HistoricalValidationPreflightError(
            f"Research experiment not found: {experiment_id}"
        )

    existing_run_id = (
        await learning_repository.get_research_analysis_run_id(
            research_experiment_id=experiment_id,
            analyzer_version=ANALYZER_VERSION,
            analysis_policy_version=ANALYSIS_POLICY_VERSION,
            feature_registry_version=FEATURE_REGISTRY_VERSION,
        )
    )

    if str(experiment.get("status") or "") != "completed":
        return evaluate_historical_validation_preflight(
            experiment=experiment,
            windows=[],
            existing_run_id=existing_run_id,
        )

    windows = await research_repository.get_experiment_windows(
        experiment_id=experiment_id
    )
    return evaluate_historical_validation_preflight(
        experiment=experiment,
        windows=windows,
        existing_run_id=existing_run_id,
    )
