from datetime import datetime, timezone
from uuid import UUID

import pytest

from app.services.evidence_calibration import (
    CALIBRATION_VERSION,
    EvidenceCalibrationError,
    build_calibration_result,
    build_evidence_set_manifest,
    canonical_pair,
    evaluate_data_independence,
)


def _usage(
    *,
    usage_id: int,
    symbol: str = "BTC/USD",
    role: str = "DISCOVERY",
    start: str = "2020-01-01T00:00:00+00:00",
    end: str = "2021-01-01T00:00:00+00:00",
) -> dict:
    return {
        "id": usage_id,
        "experiment_id": (
            f"00000000-0000-4000-8000-{usage_id:012d}"
        ),
        "strategy_version_id": None,
        "symbol": symbol,
        "data_source": "historical_research",
        "period_start": datetime.fromisoformat(start),
        "period_end": datetime.fromisoformat(end),
        "usage_role": role,
    }


def test_canonical_pair_is_order_independent() -> None:
    left = _usage(usage_id=2)
    right = _usage(usage_id=1)

    subject, reference, pair_key = canonical_pair(
        left,
        right,
    )

    assert subject["id"] == 1
    assert reference["id"] == 2
    assert pair_key == "1:2"


def test_non_overlapping_same_symbol_is_independent() -> None:
    first = _usage(
        usage_id=1,
        start="2020-01-01T00:00:00+00:00",
        end="2021-01-01T00:00:00+00:00",
    )
    second = _usage(
        usage_id=2,
        role="REPLICATION",
        start="2021-01-01T00:00:00+00:00",
        end="2022-01-01T00:00:00+00:00",
    )

    result = evaluate_data_independence(
        first,
        second,
    )

    assert result["canonical_pair_key"] == "1:2"
    assert result["relation"] == "INDEPENDENT"
    assert (
        result["independence_result"]
        == "INDEPENDENT"
    )
    assert result["overlap_duration_seconds"] == 0
    assert result["overlap_pct"] == 0


def test_overlap_with_discovery_is_not_independent() -> None:
    discovery = _usage(
        usage_id=1,
        role="DISCOVERY",
        start="2020-01-01T00:00:00+00:00",
        end="2022-01-01T00:00:00+00:00",
    )
    replication = _usage(
        usage_id=2,
        role="REPLICATION",
        start="2021-01-01T00:00:00+00:00",
        end="2023-01-01T00:00:00+00:00",
    )

    result = evaluate_data_independence(
        replication,
        discovery,
    )

    assert result["relation"] == "OVERLAPS"
    assert (
        result["independence_result"]
        == "NOT_INDEPENDENT"
    )
    assert (
        result["reason_code"]
        == "overlaps_with_discovery"
    )
    assert result["overlap_pct"] > 0


def test_policy_validation_overlap_is_not_untouched() -> None:
    calibration = _usage(
        usage_id=1,
        role="CALIBRATION",
    )
    validation = _usage(
        usage_id=2,
        role="POLICY_VALIDATION",
        start="2020-06-01T00:00:00+00:00",
        end="2021-06-01T00:00:00+00:00",
    )

    result = evaluate_data_independence(
        calibration,
        validation,
    )

    assert (
        result["independence_result"]
        == "NOT_UNTOUCHED"
    )
    assert (
        result["reason_code"]
        == "policy_validation_overlap"
    )


def test_cross_symbol_temporal_overlap_is_not_same_data_test() -> None:
    btc = _usage(
        usage_id=1,
        symbol="BTC/USD",
    )
    eth = _usage(
        usage_id=2,
        symbol="ETH/USD",
        role="REPLICATION",
    )

    result = evaluate_data_independence(
        btc,
        eth,
    )

    assert (
        result["independence_result"]
        == "NOT_APPLICABLE"
    )
    assert result["reason_code"] == "different_symbol"


def test_evidence_set_fingerprint_is_order_stable() -> None:
    first = _usage(usage_id=1)
    second = _usage(
        usage_id=2,
        role="REPLICATION",
        start="2021-01-01T00:00:00+00:00",
        end="2022-01-01T00:00:00+00:00",
    )
    evaluation = {
        "id": 7,
        "canonical_pair_key": "1:2",
        "evaluation_sequence_number": 1,
        "validator_version": "data-independence-v1",
        "relation": "INDEPENDENT",
        "independence_result": "INDEPENDENT",
        "reason_code": "non_overlapping_periods",
    }

    members = [
        {
            "data_usage": first,
            "inclusion_status": "INCLUDED",
            "exclusion_reason": None,
        },
        {
            "data_usage": second,
            "inclusion_status": "INCLUDED",
            "exclusion_reason": None,
        },
    ]
    manifest_a, fingerprint_a = (
        build_evidence_set_manifest(
            purpose="CALIBRATION",
            policy_version="calibration-policy-v1",
            strategy_version="strategy-v1",
            members=members,
            independence_evaluations=[evaluation],
        )
    )
    manifest_b, fingerprint_b = (
        build_evidence_set_manifest(
            purpose="CALIBRATION",
            policy_version="calibration-policy-v1",
            strategy_version="strategy-v1",
            members=list(reversed(members)),
            independence_evaluations=[evaluation],
        )
    )

    assert manifest_a == manifest_b
    assert fingerprint_a == fingerprint_b
    assert len(fingerprint_a) == 64


@pytest.mark.parametrize(
    (
        "evidence_sufficient",
        "thresholds",
        "stability_assessed",
        "thresholds_stable",
        "expected",
    ),
    [
        (
            False,
            {},
            False,
            None,
            "INSUFFICIENT_EVIDENCE",
        ),
        (
            True,
            {"min_trades": 25},
            False,
            None,
            "CANDIDATE_THRESHOLDS",
        ),
        (
            True,
            {"min_trades": 25},
            True,
            False,
            "UNSTABLE_THRESHOLDS",
        ),
        (
            True,
            {"min_trades": 25},
            True,
            True,
            "CALIBRATION_READY",
        ),
    ],
)
def test_calibration_status_is_observation_only(
    evidence_sufficient,
    thresholds,
    stability_assessed,
    thresholds_stable,
    expected,
) -> None:
    result = build_calibration_result(
        evidence_set_id=UUID(
            "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        ),
        evidence_set_fingerprint="a" * 64,
        evidence_sufficient=evidence_sufficient,
        candidate_thresholds=thresholds,
        stability_assessed=stability_assessed,
        thresholds_stable=thresholds_stable,
    )

    assert result["calibration_version"] == (
        CALIBRATION_VERSION
    )
    assert result["status"] == expected
    snapshot = result["result_snapshot"]
    assert snapshot["observation_only"] is True
    assert snapshot["policy_mutation_authority"] is False
    assert (
        snapshot["promotion_policy_mutation_authority"]
        is False
    )
    assert snapshot["paper_mutation_authority"] is False
    assert (
        snapshot["risk_guard_mutation_authority"]
        is False
    )
    assert snapshot["genome_mutation_authority"] is False
    assert snapshot["live_execution_authority"] is False


def test_insufficient_evidence_cannot_publish_thresholds() -> None:
    with pytest.raises(
        EvidenceCalibrationError,
        match="Insufficient evidence",
    ):
        build_calibration_result(
            evidence_set_id=UUID(
                "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
            ),
            evidence_set_fingerprint="a" * 64,
            evidence_sufficient=False,
            candidate_thresholds={
                "min_trades": 25,
            },
        )
