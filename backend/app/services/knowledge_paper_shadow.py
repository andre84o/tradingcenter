from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from app.services.knowledge_bank import (
    INSUFFICIENT,
    OBSERVED,
    canonical_fingerprint,
)


PROJECTOR_NAME = "paper-shadow-forward"
PROJECTOR_VERSION = "v1"
SOURCE_KIND = "paper_shadow_result"


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _effect_direction(
    comparison: dict[str, Any],
) -> str:
    for key in (
        "mean_action_quality_delta_pct",
        "positive_action_rate_delta_pct",
    ):
        value = _decimal(comparison.get(key))
        if value is None:
            continue
        if value > 0:
            return "positive"
        if value < 0:
            return "negative"
        return "neutral"
    return "unknown"


def shadow_source_fingerprint(
    result: dict[str, Any],
) -> str:
    return canonical_fingerprint(
        {
            key: result.get(key)
            for key in (
                "id",
                "paper_shadow_run_id",
                "evaluator_version",
                "observation_start",
                "observation_end",
                "champion_metrics",
                "challenger_metrics",
                "comparison_metrics",
                "provenance",
                "challenger_id",
                "execution_authority",
                "shadow_config_snapshot",
                "shadow_run_provenance",
                "champion_strategy_version_id",
                "challenger_strategy_version_id",
                "challenger_lineage",
                "challenger_strategy_version",
                "challenger_strategy_type",
                "champion_lineage",
                "champion_strategy_version",
                "champion_strategy_type",
                "observation_count",
                "symbols",
            )
        }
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


def build_shadow_result_items(
    *,
    result: dict[str, Any],
) -> tuple[str, str, list[dict[str, Any]]]:
    source_id = str(result.get("id") or "").strip()
    if not source_id:
        raise ValueError("PAPER Shadow result id is required")
    if bool(result.get("execution_authority")):
        raise ValueError(
            "PAPER Shadow result unexpectedly has execution authority"
        )

    challenger_version_id = str(
        result.get("challenger_strategy_version_id")
        or ""
    ).strip()
    champion_version_id = str(
        result.get("champion_strategy_version_id")
        or ""
    ).strip()
    if not challenger_version_id or not champion_version_id:
        raise ValueError(
            "PAPER Shadow strategy version provenance is required"
        )

    comparison = result.get("comparison_metrics")
    comparison = (
        dict(comparison)
        if isinstance(comparison, dict)
        else {}
    )
    if bool(comparison.get("promotion_authority")):
        raise ValueError(
            "PAPER Shadow comparison unexpectedly has promotion authority"
        )
    if bool(comparison.get("automatic_winner_selection")):
        raise ValueError(
            "PAPER Shadow comparison unexpectedly auto-selects a winner"
        )

    symbols = sorted(
        {
            str(value).strip()
            for value in (result.get("symbols") or [])
            if str(value or "").strip()
        }
    )
    observation_count = int(
        result.get("observation_count")
        or comparison.get("observation_count")
        or 0
    )
    source_fingerprint = shadow_source_fingerprint(result)
    run_key = projection_run_key(
        source_id=source_id,
        source_fingerprint=source_fingerprint,
    )
    lineage = str(
        result.get("challenger_lineage") or ""
    ).strip() or None
    strategy_version = str(
        result.get("challenger_strategy_version") or ""
    ).strip() or None
    subject = {
        "kind": "paper_shadow_comparison",
        "paper_shadow_run_id": str(
            result.get("paper_shadow_run_id") or ""
        ),
        "challenger_strategy_version_id": (
            challenger_version_id
        ),
        "champion_strategy_version_id": champion_version_id,
    }
    claim = {
        "predicate": "shadow_forward_signal_quality",
        "scope_kind": "champion_vs_challenger",
        "descriptive_only": True,
        "promotion_authority": False,
    }
    scope = {
        "symbols": symbols,
        "timeframes": [],
        "regimes": [],
        "lineage": lineage,
        "strategy_version": strategy_version,
    }

    item = {
        "knowledge_type": "PAPER_SHADOW_FORWARD_RESULT",
        "subject_key": (
            "paper_shadow:"
            f"{challenger_version_id}:vs:{champion_version_id}"
        ),
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": symbols,
        "timeframe_scope": [],
        "regime_scope": [],
        "lineage": lineage,
        "strategy_version": strategy_version,
        "strategy_version_id": challenger_version_id,
        "evidence_state": (
            OBSERVED if observation_count > 0 else INSUFFICIENT
        ),
        "evidence_type": "shadow_forward",
        "effect_direction": _effect_direction(comparison),
        "evidence_quality": (
            "unknown" if observation_count > 0 else "insufficient"
        ),
        "sample_size": max(observation_count, 0),
        "metrics": {
            "champion_metrics": result.get("champion_metrics"),
            "challenger_metrics": result.get(
                "challenger_metrics"
            ),
            "comparison_metrics": comparison,
        },
        "evidence_period_start": result.get(
            "observation_start"
        ),
        "evidence_period_end": result.get("observation_end"),
        "source_kind": SOURCE_KIND,
        "source_id": source_id,
        "source_fingerprint": source_fingerprint,
        "claim_fingerprint": canonical_fingerprint(
            {
                "subject": subject,
                "claim": claim,
                "scope": scope,
            }
        ),
        "projector_name": PROJECTOR_NAME,
        "projector_version": PROJECTOR_VERSION,
        "provenance": {
            "paper_shadow_result_id": source_id,
            "paper_shadow_run_id": str(
                result.get("paper_shadow_run_id") or ""
            ),
            "challenger_id": str(
                result.get("challenger_id") or ""
            ),
            "evaluator_version": result.get(
                "evaluator_version"
            ),
            "champion_lineage": result.get(
                "champion_lineage"
            ),
            "champion_strategy_version": result.get(
                "champion_strategy_version"
            ),
            "champion_strategy_type": result.get(
                "champion_strategy_type"
            ),
            "challenger_strategy_type": result.get(
                "challenger_strategy_type"
            ),
            "shadow_config_snapshot": result.get(
                "shadow_config_snapshot"
            ),
            "shadow_run_provenance": result.get(
                "shadow_run_provenance"
            ),
            "result_provenance": result.get("provenance"),
            "execution_authority": False,
            "recomputed_by_projector": False,
        },
    }

    return source_fingerprint, run_key, [item]
