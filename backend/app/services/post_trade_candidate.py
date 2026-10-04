from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

from app.services.post_trade_parameter_policy import (
    mapped_parameter_for_feature,
)
from app.services.strategy_baseline import get_strategy_baseline
from app.services.strategy_candidate_repository import (
    PostgresStrategyCandidateRepository,
)


POST_TRADE_CANDIDATE_VERSION = "post-trade-candidate-v2"


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _candidate_finding(
    analysis: dict[str, Any],
    *,
    baseline_genome: dict[str, Any],
) -> tuple[dict[str, Any], str] | None:
    ranked: list[tuple[Decimal, Decimal, int, dict[str, Any]]] = []
    for raw in analysis.get("feature_findings") or []:
        if not isinstance(raw, dict):
            continue
        direction = str(raw.get("direction") or "")
        if direction not in {"higher_in_wins", "lower_in_wins"}:
            continue
        effect = _decimal(raw.get("effect_size"))
        if effect is None:
            continue
        winner_samples = int(raw.get("winner_samples") or 0)
        loser_samples = int(raw.get("loser_samples") or 0)
        if winner_samples <= 0 or loser_samples <= 0:
            continue
        feature = str(raw.get("feature") or "")
        parameter = mapped_parameter_for_feature(
            feature=feature,
            genome=baseline_genome,
        )
        if parameter is None:
            continue
        consistency = _decimal(raw.get("direction_consistency"))
        ranked.append(
            (
                abs(effect),
                consistency if consistency is not None else Decimal("-1"),
                winner_samples + loser_samples,
                {**raw, "_mapped_parameter": parameter},
            )
        )

    if not ranked:
        return None

    ranked.sort(
        key=lambda item: (item[0], item[1], item[2]),
        reverse=True,
    )
    selected = dict(ranked[0][3])
    parameter = str(selected.pop("_mapped_parameter"))
    return selected, parameter


def build_post_trade_candidate(
    *,
    analysis: dict[str, Any],
    analysis_run_id: UUID,
) -> dict[str, Any] | None:
    if analysis.get("data_source") != "paper":
        return None
    if str(analysis.get("evidence_quality") or "") not in {
        "weak",
        "medium",
        "strong",
    }:
        return None

    lineage = str(analysis.get("lineage") or "").strip()
    baseline = get_strategy_baseline(lineage)
    if baseline is None:
        return None

    selected = _candidate_finding(
        analysis,
        baseline_genome=baseline.genome,
    )
    if selected is None:
        return None

    finding, parameter = selected
    feature = str(finding["feature"])
    direction = str(finding["direction"])

    hypothesis = {
        "schema_version": POST_TRADE_CANDIDATE_VERSION,
        "hypothesis_type": "feature_direction",
        "feature": feature,
        "direction": direction,
        "winner_mean": finding.get("winner_mean"),
        "loser_mean": finding.get("loser_mean"),
        "observed_effect_size": finding.get("effect_size"),
        "observed_consistency": finding.get("direction_consistency"),
        "sample_size": (
            int(finding.get("winner_samples") or 0)
            + int(finding.get("loser_samples") or 0)
        ),
        "source_analysis_run_id": str(analysis_run_id),
        "source_experiment_id": None,
        "authority_level": "none",
        "suggested_experiment": {
            "experiment_type": "parameter_sensitivity",
            "feature": feature,
            "parameter": parameter,
            "baseline": None,
            "proposed": None,
            "observed_direction": direction,
            "validation_required": True,
            "parameter_value_policy": (
                "not_selected_at_hypothesis_stage"
            ),
        },
    }
    evidence = {
        "schema_version": POST_TRADE_CANDIDATE_VERSION,
        "source_analysis_run_id": str(analysis_run_id),
        "source_experiment_id": None,
        "data_source": analysis.get("data_source"),
        "analyzer_version": analysis.get("analyzer_version"),
        "analysis_policy_version": analysis.get(
            "analysis_policy_version"
        ),
        "feature_registry_version": analysis.get(
            "feature_registry_version"
        ),
        "evidence_quality": analysis.get("evidence_quality"),
        "lineage": analysis.get("lineage"),
        "symbol": analysis.get("symbol"),
        "strategy_version": analysis.get("strategy_version"),
        "observation_start": analysis.get("observation_start"),
        "observation_end": analysis.get("observation_end"),
        "sample_size": int(analysis.get("sample_size") or 0),
        "winner_count": int(analysis.get("winner_count") or 0),
        "loser_count": int(analysis.get("loser_count") or 0),
        "selected_feature_finding": finding,
        "baseline_source": baseline.source,
        "baseline_strategy_type": baseline.strategy_type,
        "provenance": {
            "created_by": POST_TRADE_CANDIDATE_VERSION,
            "execution_authority": False,
            "paper_mutation_allowed": False,
        },
    }

    return {
        "id": uuid4(),
        "title": (
            f"Post-trade hypothesis: {feature} {direction}"
        ),
        "strategy_type": baseline.strategy_type,
        "lineage": baseline.lineage,
        "hypothesis": hypothesis,
        "genome": {},
        "evidence": evidence,
    }


async def create_post_trade_candidate_from_analysis(
    *,
    analysis: dict[str, Any],
    analysis_run_id: UUID,
    repository: PostgresStrategyCandidateRepository,
) -> dict[str, Any]:
    candidate = build_post_trade_candidate(
        analysis=analysis,
        analysis_run_id=analysis_run_id,
    )
    if candidate is None:
        return {
            "status": "skipped",
            "reason": "no_descriptive_feature_hypothesis",
        }

    row, created = await repository.create_post_trade_candidate(
        candidate_id=candidate["id"],
        source_analysis_run_id=analysis_run_id,
        title=candidate["title"],
        strategy_type=candidate["strategy_type"],
        lineage=candidate["lineage"],
        hypothesis=candidate["hypothesis"],
        genome=candidate["genome"],
        evidence=candidate["evidence"],
    )
    return {
        "status": "created" if created else "existing",
        "candidate_id": str(row["id"]),
        "candidate_status": str(row["status"]),
        "origin_type": str(row["origin_type"]),
        "feature": candidate["hypothesis"]["feature"],
    }
