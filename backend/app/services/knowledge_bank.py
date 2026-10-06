from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import Any
from uuid import UUID


PROJECTOR_NAME = "learning-analysis"
PROJECTOR_VERSION = "v1.1"
SOURCE_KIND = "learning_analysis"

OBSERVED = "OBSERVED"
ASSOCIATION_ONLY = "ASSOCIATION_ONLY"
TESTED_SUPPORTED = "TESTED_SUPPORTED"
TESTED_NOT_SUPPORTED = "TESTED_NOT_SUPPORTED"
INSUFFICIENT = "INSUFFICIENT"

_TIMEFRAME_TOKEN = re.compile(
    r"(?:^|[._-])(?P<value>\d+)(?P<unit>[mhd])(?=$|[._-])"
)
_SAFE_TOKEN = re.compile(r"[^a-z0-9._:-]+")


def to_json_compatible(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            return str(value)
        integral = value.to_integral_value()
        if value == integral:
            return int(integral)
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        return {
            str(key): to_json_compatible(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [to_json_compatible(item) for item in value]
    if isinstance(value, set):
        normalized = [
            to_json_compatible(item)
            for item in value
        ]
        return sorted(
            normalized,
            key=lambda item: json.dumps(
                item,
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    return str(value)


def canonical_fingerprint(value: Any) -> str:
    payload = json.dumps(
        to_json_compatible(value),
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def normalize_feature_name(value: str) -> str:
    normalized = _SAFE_TOKEN.sub(
        "_",
        str(value or "").strip().lower(),
    ).strip("_")
    if not normalized:
        raise ValueError("feature name is required")
    return normalized


def _canonical_timeframe(value: str, unit: str) -> str:
    amount = int(value)
    if unit == "m":
        minutes = amount
    elif unit == "h":
        minutes = amount * 60
    elif unit == "d":
        minutes = amount * 1440
    else:
        raise ValueError(f"unsupported timeframe unit: {unit}")
    return f"{minutes}m"


def infer_timeframes(feature_name: str) -> list[str]:
    found = {
        _canonical_timeframe(
            match.group("value"),
            match.group("unit"),
        )
        for match in _TIMEFRAME_TOKEN.finditer(feature_name)
    }
    return sorted(
        found,
        key=lambda item: int(item[:-1]),
    )


def infer_timeframe(feature_name: str) -> str | None:
    timeframes = infer_timeframes(feature_name)
    return timeframes[0] if timeframes else None


def infer_dimension(feature_name: str) -> str:
    if feature_name.startswith("entry_"):
        return "entry"
    if feature_name.startswith("exit_"):
        return "exit"
    return "unspecified"


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        stripped = value.strip()
        return [stripped] if stripped else []
    if isinstance(value, (list, tuple, set)):
        return sorted(
            {
                str(item).strip()
                for item in value
                if str(item).strip()
            }
        )
    return []


def _evidence_state(finding_status: str) -> str:
    if finding_status == "signal":
        return ASSOCIATION_ONLY
    if finding_status == "no_signal":
        return TESTED_NOT_SUPPORTED
    if finding_status in {"no_data", "unscored"}:
        return INSUFFICIENT
    return OBSERVED


def _effect_direction(
    *,
    finding_status: str,
    direction: str | None,
) -> str:
    if finding_status == "no_signal":
        return "unknown"

    normalized = str(direction or "").strip().lower()
    if normalized in {
        "higher_in_wins",
        "higher_in_winners",
        "positive",
        "positive_association",
    }:
        return "positive"
    if normalized in {
        "higher_in_losses",
        "higher_in_losers",
        "lower_in_wins",
        "lower_in_winners",
        "negative",
        "negative_association",
    }:
        return "negative"
    if normalized in {"neutral", "none"}:
        return "neutral"
    if normalized in {"mixed", "inconsistent"}:
        return "mixed"
    return "unknown"


def _sample_size(
    *,
    run: dict[str, Any],
    finding: dict[str, Any],
    finding_status: str,
) -> int:
    try:
        winner_samples = int(finding.get("winner_samples") or 0)
        loser_samples = int(finding.get("loser_samples") or 0)
    except (TypeError, ValueError):
        winner_samples = 0
        loser_samples = 0

    finding_sample = winner_samples + loser_samples
    if finding_sample > 0:
        return finding_sample
    if finding_status == "no_data":
        return 0

    try:
        return max(int(run.get("sample_size") or 0), 0)
    except (TypeError, ValueError):
        return 0


def _scope(
    *,
    run: dict[str, Any],
    timeframes: list[str],
) -> dict[str, Any]:
    return {
        "symbols": _string_list(run.get("symbol")),
        "timeframes": timeframes,
        "regimes": _string_list(run.get("regime_scope")),
        "lineage": run.get("lineage"),
        "strategy_version": run.get("strategy_version"),
    }


def learning_analysis_source_fingerprint(
    *,
    run: dict[str, Any],
    findings: list[dict[str, Any]],
) -> str:
    source_snapshot = {
        "run": {
            key: run.get(key)
            for key in (
                "id",
                "analyzer_version",
                "analysis_policy_version",
                "feature_registry_version",
                "strategy_version",
                "data_source",
                "lineage",
                "symbol",
                "observation_start",
                "observation_end",
                "sample_size",
                "features_tested",
                "comparisons_performed",
                "multiple_comparisons_method",
                "evidence_quality",
                "result_json",
            )
        },
        "findings": sorted(
            [dict(row) for row in findings],
            key=lambda row: (
                str(row.get("feature_name") or ""),
                str(row.get("id") or ""),
            ),
        ),
    }
    return canonical_fingerprint(source_snapshot)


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


def build_learning_analysis_items(
    *,
    run: dict[str, Any],
    findings: list[dict[str, Any]],
) -> tuple[str, str, list[dict[str, Any]]]:
    source_id = str(run.get("id") or "").strip()
    if not source_id:
        raise ValueError("learning analysis run id is required")

    source_fingerprint = learning_analysis_source_fingerprint(
        run=run,
        findings=findings,
    )
    run_key = projection_run_key(
        source_id=source_id,
        source_fingerprint=source_fingerprint,
    )
    items: list[dict[str, Any]] = []

    for finding in sorted(
        [dict(row) for row in findings],
        key=lambda row: str(row.get("feature_name") or ""),
    ):
        feature_name = normalize_feature_name(
            str(finding.get("feature_name") or "")
        )
        timeframes = infer_timeframes(feature_name)
        finding_status = str(
            finding.get("status") or ""
        ).strip().lower()
        direction = (
            str(finding.get("direction"))
            if finding.get("direction") is not None
            else None
        )
        subject = {
            "kind": "feature",
            "feature_key": feature_name,
            "dimension": infer_dimension(feature_name),
        }
        claim = {
            "predicate": "outcome_association",
            "finding_status": finding_status,
            "direction": direction,
        }
        scope = _scope(
            run=run,
            timeframes=timeframes,
        )
        claim_fingerprint = canonical_fingerprint(
            {
                "subject": subject,
                "claim": claim,
                "scope": scope,
            }
        )

        items.append(
            {
                "knowledge_type": "FEATURE_OUTCOME_ASSOCIATION",
                "subject_key": f"feature:{feature_name}",
                "subject": subject,
                "claim": claim,
                "scope": scope,
                "symbol_scope": scope["symbols"],
                "timeframe_scope": scope["timeframes"],
                "regime_scope": scope["regimes"],
                "lineage": run.get("lineage"),
                "strategy_version": run.get("strategy_version"),
                "strategy_version_id": None,
                "evidence_state": _evidence_state(finding_status),
                "evidence_type": "association",
                "effect_direction": _effect_direction(
                    finding_status=finding_status,
                    direction=direction,
                ),
                "evidence_quality": str(
                    run.get("evidence_quality") or "unknown"
                ).lower(),
                "sample_size": _sample_size(
                    run=run,
                    finding=finding,
                    finding_status=finding_status,
                ),
                "metrics": {
                    "winner_samples": finding.get("winner_samples"),
                    "loser_samples": finding.get("loser_samples"),
                    "winner_mean": finding.get("winner_mean"),
                    "loser_mean": finding.get("loser_mean"),
                    "effect_size": finding.get("effect_size"),
                    "direction_consistency": finding.get(
                        "direction_consistency"
                    ),
                    "partitions_observed": finding.get(
                        "partitions_observed"
                    ),
                },
                "evidence_period_start": run.get(
                    "observation_start"
                ),
                "evidence_period_end": run.get(
                    "observation_end"
                ),
                "source_kind": SOURCE_KIND,
                "source_id": source_id,
                "source_fingerprint": source_fingerprint,
                "claim_fingerprint": claim_fingerprint,
                "projector_name": PROJECTOR_NAME,
                "projector_version": PROJECTOR_VERSION,
                "provenance": {
                    "learning_analysis_run_id": source_id,
                    "learning_analysis_finding_id": (
                        str(finding.get("id"))
                        if finding.get("id") is not None
                        else None
                    ),
                    "analyzer_version": run.get(
                        "analyzer_version"
                    ),
                    "analysis_policy_version": run.get(
                        "analysis_policy_version"
                    ),
                    "feature_registry_version": run.get(
                        "feature_registry_version"
                    ),
                    "data_source": run.get("data_source"),
                    "research_experiment_id": (
                        str(run.get("research_experiment_id"))
                        if run.get("research_experiment_id")
                        is not None
                        else None
                    ),
                },
            }
        )

    return source_fingerprint, run_key, items
