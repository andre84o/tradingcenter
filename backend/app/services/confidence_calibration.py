from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from app.services.knowledge_bank import canonical_fingerprint


CONFIDENCE_CALIBRATION_VERSION = "confidence-calibration-v1"
CONFIDENCE_LABEL_SEMANTICS = (
    "economic_pnl_after_entry_ai_cost_usd_gt_zero"
)
CONFIDENCE_PREDICTION_SEMANTICS = (
    "first_buy_decision_confidence_per_closed_position_episode"
)
MINIMUM_SCOPE_SAMPLES = 30
MINIMUM_CLASS_SAMPLES = 5
RELIABILITY_BIN_COUNT = 10

ZERO = Decimal("0")
ONE = Decimal("1")


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _metric(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def _primary_regime(value: Any) -> str:
    if not isinstance(value, dict):
        return "unknown"
    regime = value.get("primary_regime") or value.get("regime")
    normalized = str(regime or "").strip()
    return normalized or "unknown"


def build_confidence_calibration_observation(
    source: dict[str, Any],
) -> dict[str, Any]:
    action = str(source.get("entry_action") or "").strip().lower()
    if action != "buy":
        raise ValueError("confidence calibration requires a BUY entry")

    confidence = _d(source.get("entry_confidence"), "-1")
    if confidence < ZERO or confidence > ONE:
        raise ValueError("entry confidence must be between 0 and 1")

    economic_pnl = _d(
        source.get("economic_pnl_after_entry_ai_cost_usd")
    )
    success = economic_pnl > ZERO
    target = ONE if success else ZERO
    brier_component = (confidence - target) ** 2

    strategy_version_id = source.get("entry_strategy_version_id")
    position_episode_id = source.get("position_episode_id")

    return {
        "calibration_version": CONFIDENCE_CALIBRATION_VERSION,
        "trade_learning_outcome_id": str(source["id"]),
        "position_episode_id": (
            str(position_episode_id)
            if position_episode_id is not None
            else None
        ),
        "entry_decision_id": str(source["entry_decision_id"]),
        "agent_id": str(source["agent_id"]),
        "lineage": str(source.get("lineage") or "unknown"),
        "symbol": str(source["symbol"]),
        "strategy_version_id": (
            str(strategy_version_id)
            if strategy_version_id is not None
            else None
        ),
        "primary_regime": _primary_regime(
            source.get("entry_market_regime")
        ),
        "confidence": _metric(confidence),
        "success": success,
        "economic_pnl_usd": _metric(economic_pnl),
        "brier_component": _metric(brier_component),
        "closed_at": source["closed_at"],
    }


def _reliability_bucket_index(
    confidence: Decimal,
    bin_count: int,
) -> int:
    if confidence >= ONE:
        return bin_count - 1
    return min(
        bin_count - 1,
        max(0, int(confidence * Decimal(bin_count))),
    )


def _scope_metrics(
    rows: list[dict[str, Any]],
    *,
    minimum_samples: int,
    minimum_class_samples: int,
    bin_count: int,
) -> dict[str, Any]:
    sample_size = len(rows)
    if sample_size == 0:
        return {
            "sample_size": 0,
            "success_count": 0,
            "failure_count": 0,
            "class_support_sufficient": False,
            "evidence_status": "INSUFFICIENT",
            "mean_confidence": None,
            "observed_success_rate": None,
            "brier_score": None,
            "expected_calibration_error": None,
            "reliability_bins": [],
        }

    confidences = [_d(row["confidence"]) for row in rows]
    successes = [
        ONE if bool(row["success"]) else ZERO
        for row in rows
    ]
    brier = sum(
        (
            (confidence - success) ** 2
            for confidence, success in zip(
                confidences,
                successes,
                strict=True,
            )
        ),
        ZERO,
    ) / Decimal(sample_size)
    mean_confidence = sum(confidences, ZERO) / Decimal(
        sample_size
    )
    success_count = int(sum(successes, ZERO))
    failure_count = sample_size - success_count
    success_rate = Decimal(success_count) / Decimal(sample_size)
    class_support_sufficient = (
        success_count >= minimum_class_samples
        and failure_count >= minimum_class_samples
    )

    bucket_rows: dict[int, list[tuple[Decimal, Decimal]]] = (
        defaultdict(list)
    )
    for confidence, success in zip(
        confidences,
        successes,
        strict=True,
    ):
        bucket_rows[
            _reliability_bucket_index(confidence, bin_count)
        ].append((confidence, success))

    reliability_bins: list[dict[str, Any]] = []
    weighted_gap = ZERO
    for index in range(bin_count):
        items = bucket_rows.get(index) or []
        if not items:
            continue
        count = len(items)
        bucket_confidence = sum(
            (item[0] for item in items),
            ZERO,
        ) / Decimal(count)
        bucket_success = sum(
            (item[1] for item in items),
            ZERO,
        ) / Decimal(count)
        gap = abs(bucket_confidence - bucket_success)
        weighted_gap += (
            gap * Decimal(count) / Decimal(sample_size)
        )
        lower = Decimal(index) / Decimal(bin_count)
        upper = Decimal(index + 1) / Decimal(bin_count)
        reliability_bins.append(
            {
                "bin_index": index,
                "lower_bound": _metric(lower),
                "upper_bound": _metric(upper),
                "sample_size": count,
                "mean_confidence": _metric(bucket_confidence),
                "observed_success_rate": _metric(bucket_success),
                "absolute_gap": _metric(gap),
            }
        )

    return {
        "sample_size": sample_size,
        "success_count": success_count,
        "failure_count": failure_count,
        "class_support_sufficient": class_support_sufficient,
        "evidence_status": (
            "OBSERVATIONAL"
            if (
                sample_size >= minimum_samples
                and class_support_sufficient
            )
            else (
                "INSUFFICIENT_CLASS_SUPPORT"
                if sample_size >= minimum_samples
                else "INSUFFICIENT"
            )
        ),
        "mean_confidence": _metric(mean_confidence),
        "observed_success_rate": _metric(success_rate),
        "brier_score": _metric(brier),
        "expected_calibration_error": _metric(weighted_gap),
        "reliability_bins": reliability_bins,
    }


def summarize_confidence_calibration(
    observations: list[dict[str, Any]],
    *,
    minimum_samples: int = MINIMUM_SCOPE_SAMPLES,
    minimum_class_samples: int = MINIMUM_CLASS_SAMPLES,
    bin_count: int = RELIABILITY_BIN_COUNT,
) -> dict[str, Any]:
    if minimum_samples <= 0:
        raise ValueError("minimum_samples must be positive")
    if minimum_class_samples <= 0:
        raise ValueError("minimum_class_samples must be positive")
    if bin_count <= 1:
        raise ValueError("bin_count must be greater than 1")

    rows = sorted(
        observations,
        key=lambda row: (
            str(row.get("closed_at") or ""),
            str(row.get("trade_learning_outcome_id") or ""),
        ),
    )
    scopes: dict[
        tuple[str, tuple[tuple[str, str], ...]],
        list[dict[str, Any]],
    ] = defaultdict(list)

    for row in rows:
        agent_id = str(row.get("agent_id") or "")
        lineage = str(row.get("lineage") or "unknown")
        symbol = str(row.get("symbol") or "unknown")
        strategy_version_id = str(
            row.get("strategy_version_id") or "legacy"
        )
        regime = str(row.get("primary_regime") or "unknown")

        definitions = [
            ("agent", {"agent_id": agent_id}),
            ("lineage", {"lineage": lineage}),
            ("symbol", {"symbol": symbol}),
            ("regime", {"primary_regime": regime}),
            (
                "agent_strategy_regime",
                {
                    "agent_id": agent_id,
                    "strategy_version_id": strategy_version_id,
                    "primary_regime": regime,
                },
            ),
        ]
        if row.get("strategy_version_id") is not None:
            definitions.append(
                (
                    "strategy_version",
                    {
                        "strategy_version_id": (
                            strategy_version_id
                        )
                    },
                )
            )

        for scope_type, key in definitions:
            frozen_key = tuple(
                sorted((name, str(value)) for name, value in key.items())
            )
            scopes[(scope_type, frozen_key)].append(row)

    scope_summaries: list[dict[str, Any]] = []
    for (scope_type, frozen_key), scope_rows in sorted(
        scopes.items(),
        key=lambda item: (item[0][0], item[0][1]),
    ):
        scope_summaries.append(
            {
                "scope_type": scope_type,
                "scope_key": dict(frozen_key),
                **_scope_metrics(
                    scope_rows,
                    minimum_samples=minimum_samples,
                    minimum_class_samples=minimum_class_samples,
                    bin_count=bin_count,
                ),
            }
        )

    trained_through = (
        str(rows[-1].get("closed_at"))
        if rows
        else None
    )
    summary: dict[str, Any] = {
        "calibration_version": CONFIDENCE_CALIBRATION_VERSION,
        "prediction_semantics": CONFIDENCE_PREDICTION_SEMANTICS,
        "label_semantics": CONFIDENCE_LABEL_SEMANTICS,
        "execution_authority": False,
        "minimum_scope_samples": minimum_samples,
        "minimum_class_samples": minimum_class_samples,
        "reliability_bin_count": bin_count,
        "observation_count": len(rows),
        "trained_through_closed_at": trained_through,
        "global": _scope_metrics(
            rows,
            minimum_samples=minimum_samples,
            minimum_class_samples=minimum_class_samples,
            bin_count=bin_count,
        ),
        "scopes": scope_summaries,
    }
    summary["summary_fingerprint"] = canonical_fingerprint(summary)
    return summary
