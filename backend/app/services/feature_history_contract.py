from __future__ import annotations

from hashlib import sha256
import json
from typing import Any

from app.services.research_feature_engine import (
    FEATURE_ENGINE_VERSION,
    HISTORY_FEATURE_MODES,
    history_requirements_for_genome,
    verify_history_feature_spec,
)

PAPER_FEATURE_HISTORY_RUNTIME_CONTRACT_VERSION = (
    "paper-feature-history-runtime-contract-v1"
)
FEATURE_HISTORY_SCHEMA_VERSION = "feature-history-schema-v1"
HISTORY_REQUIREMENT_MANIFEST_VERSION = "history-requirement-manifest-v1"

PAPER_FEATURE_HISTORY_CUTOFF_ANCHOR = (
    "quant_snapshot.source_candle_open_time"
)

PAPER_FEATURE_HISTORY_FAIL_CLOSED_REASONS = (
    "missing_quant_source_candle_open_time",
    "invalid_history_requirement",
    "history_requirement_fingerprint_mismatch",
    "feature_history_schema_mismatch",
    "feature_history_source_not_reproducible",
    "feature_history_not_strictly_ordered",
    "feature_history_gap",
    "insufficient_feature_history",
    "feature_history_outside_snapshot_cutoff",
    "strategy_version_mismatch",
)


class FeatureHistoryContractError(ValueError):
    pass


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    ).encode("utf-8")
    return sha256(encoded).hexdigest()


def paper_feature_history_runtime_contract() -> dict[str, Any]:
    """
    Frozen policy contract for the future PAPER feature-history provider.

    This function is descriptive only. It grants no PAPER/LIVE authority and
    does not alter the current fail-closed activation behavior.
    """

    return {
        "runtime_contract_version": (
            PAPER_FEATURE_HISTORY_RUNTIME_CONTRACT_VERSION
        ),
        "feature_history_schema_version": FEATURE_HISTORY_SCHEMA_VERSION,
        "supported_strategy_type": "research_rule_spec_v1",
        "cutoff": {
            "anchor": PAPER_FEATURE_HISTORY_CUTOFF_ANCHOR,
            "selection_rule": (
                "candle.open_time <= "
                "quant_snapshot.source_candle_open_time"
            ),
            "wall_clock_allowed": False,
            "future_candles_allowed": False,
        },
        "window": {
            "semantics": "exact_required_tail_per_timeframe",
            "strictly_ordered": True,
            "gap_free": True,
            "exact_required_bar_count": True,
        },
        "source": {
            "closed_candles_only": True,
            "reproducible_provenance_required": True,
            "mutable_source_without_provenance_allowed": False,
        },
        "authority": {
            "exact_active_strategy_version_only": True,
            "research_status_grants_paper_authority": False,
            "live_execution_authority": False,
        },
        "failure_policy": {
            "mode": "fail_closed",
            "reason_codes": list(
                PAPER_FEATURE_HISTORY_FAIL_CLOSED_REASONS
            ),
        },
    }


def _referenced_history_specs(
    genome: dict[str, Any],
) -> list[tuple[int, str, dict[str, Any]]]:
    rule_spec = genome.get("rule_spec")
    if not isinstance(rule_spec, dict):
        return []

    adapters = rule_spec.get("feature_adapters")
    if not isinstance(adapters, dict):
        return []

    referenced: list[tuple[int, str, dict[str, Any]]] = []
    for side in ("entry_rules", "exit_rules"):
        for rule in rule_spec.get(side) or []:
            if not isinstance(rule, dict):
                continue
            feature = str(rule.get("feature") or "").strip()
            raw_spec = adapters.get(feature)
            if not isinstance(raw_spec, dict):
                continue
            mode = str(raw_spec.get("mode") or "").strip().lower()
            if mode not in HISTORY_FEATURE_MODES:
                continue

            try:
                interval = int(rule.get("timeframe_minutes"))
            except (TypeError, ValueError) as exc:
                raise FeatureHistoryContractError(
                    "History rule requires a positive timeframe_minutes"
                ) from exc
            if interval <= 0:
                raise FeatureHistoryContractError(
                    "History rule requires a positive timeframe_minutes"
                )

            verification = verify_history_feature_spec(raw_spec)
            if not verification["auto_implementable"]:
                errors = ",".join(
                    str(value)
                    for value in verification.get("errors") or []
                )
                raise FeatureHistoryContractError(
                    "History adapter is not runtime-compatible"
                    + (f": {errors}" if errors else "")
                )

            referenced.append((interval, feature, raw_spec))

    return referenced


def history_requirement_manifest(
    genome: dict[str, Any],
) -> dict[str, Any]:
    """
    Canonical description of the candle history a Strategy Version requires.

    The manifest intentionally describes input requirements rather than the
    Strategy Version identity. Different immutable Strategy Versions with the
    same history needs therefore share the same requirement fingerprint.
    """

    strategy_type = str(
        genome.get("strategy_type") or ""
    ).strip()
    if strategy_type != "research_rule_spec_v1":
        raise FeatureHistoryContractError(
            "feature_history contract supports research_rule_spec_v1 only"
        )

    # Force fail-closed validation of every referenced history adapter before
    # accepting the aggregate helper output.
    _referenced_history_specs(genome)

    requirements = history_requirements_for_genome(genome)
    normalized = [
        {
            "timeframe_minutes": int(interval),
            "required_bars": int(required_bars),
        }
        for interval, required_bars in sorted(requirements.items())
    ]

    return {
        "manifest_version": HISTORY_REQUIREMENT_MANIFEST_VERSION,
        "runtime_contract_version": (
            PAPER_FEATURE_HISTORY_RUNTIME_CONTRACT_VERSION
        ),
        "feature_history_schema_version": FEATURE_HISTORY_SCHEMA_VERSION,
        "feature_engine_version": FEATURE_ENGINE_VERSION,
        "strategy_type": strategy_type,
        "requirements": normalized,
    }


def history_requirement_manifest_fingerprint(
    manifest: dict[str, Any],
) -> str:
    return _fingerprint(manifest)


def history_requirement_fingerprint(
    genome: dict[str, Any],
) -> str:
    return history_requirement_manifest_fingerprint(
        history_requirement_manifest(genome)
    )
