from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from app.services.learning_analyzer import (
    ANALYSIS_POLICY_VERSION,
    ANALYZER_VERSION,
    FEATURE_REGISTRY_VERSION,
    analyze_learning_observations,
)


class HistoricalValidationAdapterError(RuntimeError):
    pass


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not parsed.is_finite():
        return None
    return parsed


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _net_return_pct(trade: dict[str, Any]) -> str | None:
    explicit = _decimal(trade.get("net_return_pct"))
    if explicit is not None:
        return str(explicit)

    net_pnl = _decimal(trade.get("net_pnl_usd"))
    quantity = _decimal(trade.get("quantity"))
    entry_price = _decimal(
        trade.get("entry_fill_price_usd")
        or trade.get("entry_market_price_usd")
    )
    if (
        net_pnl is None
        or quantity is None
        or quantity <= 0
        or entry_price is None
        or entry_price <= 0
    ):
        return None

    entry_notional = quantity * entry_price
    if entry_notional <= 0:
        return None
    return str(
        (net_pnl / entry_notional) * Decimal("100")
    )


def _outcome(trade: dict[str, Any]) -> str | None:
    explicit = str(trade.get("outcome") or "").lower()
    if explicit in {"win", "loss", "flat"}:
        return explicit

    net_pnl = _decimal(trade.get("net_pnl_usd"))
    if net_pnl is None:
        return None
    if net_pnl > 0:
        return "win"
    if net_pnl < 0:
        return "loss"
    return "flat"


def _entry_market_regime(
    trade: dict[str, Any],
) -> dict[str, Any]:
    regime = _dict(trade.get("entry_market_regime"))
    primary = (
        regime.get("primary_regime")
        or regime.get("regime")
        or regime.get("trend_regime")
    )
    volatility = (
        regime.get("volatility_state")
        or regime.get("volatility_regime")
    )

    normalized = dict(regime)
    if primary is not None:
        normalized["primary_regime"] = str(primary)
    if volatility is not None:
        normalized["volatility_state"] = str(volatility)
    return normalized


def _trade_records(result: dict[str, Any]) -> list[Any]:
    strategy = _dict(result.get("strategy"))
    trade_audit = strategy.get("trade_audit")
    if isinstance(trade_audit, list) and trade_audit:
        return trade_audit

    direct_trades = result.get("trades")
    if isinstance(direct_trades, list):
        return direct_trades

    return trade_audit if isinstance(trade_audit, list) else []


def _validation_window_regime(
    window: dict[str, Any],
) -> dict[str, Any]:
    metadata = _dict(window.get("regime_metadata"))
    result_regime = _dict(
        _dict(window.get("result")).get("regime")
    )
    return {
        "trend_regime": (
            window.get("trend_regime")
            or metadata.get("trend_regime")
            or result_regime.get("trend_regime")
        ),
        "volatility_regime": (
            window.get("volatility_regime")
            or metadata.get("volatility_regime")
            or result_regime.get("volatility_regime")
        ),
        "retrospective_only": bool(
            metadata.get("retrospective_only")
            or result_regime.get("retrospective_only")
        ),
    }


def normalize_historical_validation_observations(
    *,
    experiment: dict[str, Any],
    windows: list[dict[str, Any]],
) -> dict[str, Any]:
    status = str(experiment.get("status") or "")
    if status != "completed":
        raise HistoricalValidationAdapterError(
            "Historical validation requires a completed research "
            f"experiment; got status={status or 'unknown'}"
        )

    experiment_id = str(experiment.get("id") or "")
    if not experiment_id:
        raise HistoricalValidationAdapterError(
            "Research experiment is missing id"
        )

    config_snapshot = _dict(experiment.get("config_snapshot"))
    genome = _dict(config_snapshot.get("genome"))
    strategy_version = (
        experiment.get("strategy_version")
        or genome.get("version")
        or genome.get("lineage")
        or experiment.get("lineage")
        or "unknown"
    )

    observations: list[dict[str, Any]] = []
    trade_records_seen = 0
    trade_records_skipped = 0

    for window in windows:
        result = _dict(window.get("result"))
        audit = _trade_records(result)
        if not audit:
            continue

        window_index = window.get("window_index")
        if window_index is None:
            window_index = _dict(result.get("window")).get("index")

        for trade_index, raw_trade in enumerate(audit, start=1):
            trade_records_seen += 1
            if not isinstance(raw_trade, dict):
                trade_records_skipped += 1
                continue

            trade = dict(raw_trade)
            outcome = _outcome(trade)
            opened_at = (
                trade.get("entry_time")
                or trade.get("opened_at")
            )
            closed_at = (
                trade.get("exit_time")
                or trade.get("closed_at")
            )
            if (
                outcome is None
                or opened_at is None
                or closed_at is None
            ):
                trade_records_skipped += 1
                continue

            path_metrics = _dict(trade.get("path_metrics"))
            strategy_snapshot = _dict(
                trade.get("entry_strategy_snapshot")
            )
            if not strategy_snapshot:
                strategy_snapshot = _dict(trade.get("setup"))
            entry_timeframe_scores = _dict(
                trade.get("entry_timeframe_scores")
            )
            if (
                entry_timeframe_scores
                and "timeframe_scores"
                not in strategy_snapshot
            ):
                strategy_snapshot["timeframe_scores"] = (
                    entry_timeframe_scores
                )

            entry_quant_score = trade.get("entry_quant_score")
            if entry_quant_score is not None:
                components = _dict(
                    strategy_snapshot.get("components")
                )
                if "quant" not in components:
                    components["quant"] = entry_quant_score
                strategy_snapshot["components"] = components

            entry_confidence = trade.get("entry_confidence")
            if entry_confidence is None:
                entry_confidence = strategy_snapshot.get(
                    "confidence"
                )

            entry_strategy_score = trade.get("entry_score")
            if entry_strategy_score is None:
                entry_strategy_score = strategy_snapshot.get(
                    "quality_score"
                )
            if entry_strategy_score is None:
                entry_strategy_score = strategy_snapshot.get(
                    "setup_score"
                )

            observations.append(
                {
                    "research_experiment_id": experiment_id,
                    "research_window_id": (
                        str(window["id"])
                        if window.get("id") is not None
                        else None
                    ),
                    "window_index": window_index,
                    "analysis_partition": (
                        f"window:{window_index}"
                        if window_index is not None
                        else None
                    ),
                    "source_trade_index": trade_index,
                    "lineage": experiment.get("lineage"),
                    "symbol": experiment.get("symbol"),
                    "strategy_version": str(strategy_version),
                    "opened_at": opened_at,
                    "closed_at": closed_at,
                    "holding_minutes": trade.get(
                        "holding_minutes"
                    ),
                    "outcome": outcome,
                    "net_return_pct": _net_return_pct(trade),
                    "mfe_pct": path_metrics.get("mfe_pct"),
                    "mae_pct": path_metrics.get("mae_pct"),
                    "entry_strategy_score": entry_strategy_score,
                    "entry_confidence": entry_confidence,
                    "entry_market_regime": (
                        _entry_market_regime(trade)
                    ),
                    "validation_window_regime": (
                        _validation_window_regime(window)
                    ),
                    "entry_strategy_snapshot": (
                        strategy_snapshot
                    ),
                    "entry_genome": genome,
                    "exit_reason": trade.get("exit_reason"),
                }
            )

    return {
        "observations": observations,
        "windows_read": len(windows),
        "trade_records_seen": trade_records_seen,
        "trade_records_normalized": len(observations),
        "trade_records_skipped": trade_records_skipped,
    }


async def run_historical_validation_adapter(
    *,
    experiment_id: UUID,
    research_repository: Any,
    learning_repository: Any,
) -> dict[str, Any]:
    experiment = await research_repository.get_experiment(
        experiment_id=experiment_id
    )
    if experiment is None:
        raise HistoricalValidationAdapterError(
            f"Research experiment not found: {experiment_id}"
        )

    status = str(experiment.get("status") or "")
    if status != "completed":
        print(
            "learning_adapter "
            "action=blocked_not_completed "
            f"research_experiment_id={experiment_id} "
            f"status={status or 'unknown'}",
            flush=True,
        )
        raise HistoricalValidationAdapterError(
            "Historical validation adapter only accepts completed "
            f"experiments; got status={status or 'unknown'}"
        )

    existing_run_id = (
        await learning_repository.get_research_analysis_run_id(
            research_experiment_id=experiment_id,
            analyzer_version=ANALYZER_VERSION,
            analysis_policy_version=ANALYSIS_POLICY_VERSION,
            feature_registry_version=FEATURE_REGISTRY_VERSION,
        )
    )
    if existing_run_id is not None:
        print(
            "learning_adapter "
            "action=skip "
            "reason=analysis_exists "
            f"research_experiment_id={experiment_id} "
            f"analysis_run_id={existing_run_id} "
            f"analyzer_version={ANALYZER_VERSION} "
            f"analysis_policy_version={ANALYSIS_POLICY_VERSION} "
            f"feature_registry_version={FEATURE_REGISTRY_VERSION}",
            flush=True,
        )
        return {
            "adapter_status": "skipped_existing",
            "run_id": existing_run_id,
            "research_experiment_id": str(experiment_id),
            "analyzer_version": ANALYZER_VERSION,
            "analysis_policy_version": ANALYSIS_POLICY_VERSION,
            "feature_registry_version": FEATURE_REGISTRY_VERSION,
        }

    windows = await research_repository.get_experiment_windows(
        experiment_id=experiment_id
    )
    from app.services.historical_validation_preflight import (
        evaluate_historical_validation_preflight,
    )

    preflight = evaluate_historical_validation_preflight(
        experiment=experiment,
        windows=windows,
        existing_run_id=None,
    )
    if not preflight["can_run"]:
        blocking_codes = [
            issue["code"]
            for issue in preflight["issues"]
            if issue["severity"] == "blocking"
        ]
        print(
            "learning_adapter "
            "action=blocked_preflight "
            f"research_experiment_id={experiment_id} "
            f"blocking={','.join(blocking_codes)}",
            flush=True,
        )
        raise HistoricalValidationAdapterError(
            "Historical validation preflight failed: "
            + ", ".join(blocking_codes)
        )

    normalized = normalize_historical_validation_observations(
        experiment=experiment,
        windows=windows,
    )
    observations = normalized["observations"]

    result = analyze_learning_observations(
        observations,
        data_source="historical_validation",
        lineage=experiment.get("lineage"),
        symbol=experiment.get("symbol"),
    )
    result["research_experiment_id"] = str(experiment_id)
    result["preflight"] = preflight
    result["normalization"] = {
        key: value
        for key, value in normalized.items()
        if key != "observations"
    }

    run_id, created = (
        await learning_repository.save_analysis_run_with_status(
            result=result,
            config_snapshot={
                "research_experiment_id": str(experiment_id),
                "research_experiment_name": experiment.get("name"),
                "research_experiment_status": status,
                "preflight_version": preflight["preflight_version"],
                "preflight_status": preflight["status"],
                "preflight_warning_count": sum(
                    1
                    for issue in preflight["issues"]
                    if issue["severity"] == "warning"
                ),
                "strategy_version": experiment.get(
                    "strategy_version"
                ),
                "windows_read": normalized["windows_read"],
                "trade_records_seen": normalized[
                    "trade_records_seen"
                ],
                "trade_records_normalized": normalized[
                    "trade_records_normalized"
                ],
                "trade_records_skipped": normalized[
                    "trade_records_skipped"
                ],
            },
            research_experiment_id=experiment_id,
        )
    )
    result["run_id"] = run_id
    result["adapter_status"] = (
        "created" if created else "skipped_existing"
    )

    print(
        "learning_adapter "
        f"action={'created' if created else 'skip'} "
        f"research_experiment_id={experiment_id} "
        f"analysis_run_id={run_id} "
        f"samples={result['sample_size']} "
        f"windows={normalized['windows_read']}",
        flush=True,
    )
    return result
