from copy import deepcopy
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest

from app.services.historical_candidate_precommit import (
    HistoricalCandidatePrecommitBlocked,
    build_historical_candidate_precommit,
    verify_persisted_precommit,
)


def example():
    return {
        "id": 12,
        "source_experiment_id": uuid4(),
        "identity_fingerprint": "b" * 64,
        "lineage": "momentum-day",
        "symbol": "BTC/USD",
        "strategy_type": "weighted_signal_v1",
        "hypothesis_kind": "retrospective_regime_underperformance",
        "evidence": {"source_reuse_as_holdout_prohibited": True},
        "proposal": {
            "status": "unvalidated_research_hypothesis",
            "paper_authority": False,
            "live_authority": False,
        },
    }


def test_explicit_parent_and_child_fingerprints_are_frozen():
    h = example()
    first = build_historical_candidate_precommit(
        hypothesis=h, parameter="entry_threshold",
        direction="increase", child_value="0.30",
    )
    second = build_historical_candidate_precommit(
        hypothesis=deepcopy(h), parameter="entry_threshold",
        direction="increase", child_value=0.30,
    )
    assert first == second
    assert first["parent_genome"]["entry_threshold"] == 0.26
    assert first["child_genome"]["entry_threshold"] == 0.30
    assert first["parent_genome_fingerprint"] != first["child_genome_fingerprint"]
    assert len(first["identity_fingerprint"]) == 64
    assert not first["candidate_authority"]
    assert not first["historical_queue_authority"]
    assert not first["paper_authority"]
    assert not first["live_authority"]
    assert not first["execution_authority"]
    assert verify_persisted_precommit(hypothesis=h, record=first)


@pytest.mark.parametrize(
    "parameter,direction,child_value",
    [
        ("entry_cash_pct", "increase", "0.08"),
        ("risk_per_trade_pct", "increase", "0.02"),
        ("max_position_pct", "decrease", "0.15"),
        ("weights.news", "increase", "1.1"),
        ("trend_regime", "increase", "1"),
        ("entry_threshold", "increase", "0.20"),
        ("entry_threshold", "decrease", "0.35"),
        ("entry_threshold", "increase", "2.0"),
        ("entry_threshold", "increase", "NaN"),
        ("entry_threshold", "increase", True),
        ("entry_threshold", "both", "0.35"),
        ("entry_threshold", "increase", "0.26"),
    ],
)
def test_unsafe_candidate_rejected(parameter, direction, child_value):
    with pytest.raises(HistoricalCandidatePrecommitBlocked):
        build_historical_candidate_precommit(
            hypothesis=example(), parameter=parameter,
            direction=direction, child_value=child_value,
        )


def test_no_runtime_seed_or_strategy_mismatch_is_allowed():
    for key, value in [
        ("lineage", "not-a-seed"),
        ("strategy_type", "trend_pullback_v1"),
        ("hypothesis_kind", "invented"),
    ]:
        h = example()
        h[key] = value
        with pytest.raises(HistoricalCandidatePrecommitBlocked):
            build_historical_candidate_precommit(
                hypothesis=h, parameter="entry_threshold",
                direction="increase", child_value="0.30",
            )


def test_immutable_source_and_parent_identity_cannot_be_modified():
    h = example()
    record = build_historical_candidate_precommit(
        hypothesis=h, parameter="entry_threshold",
        direction="increase", child_value="0.30",
    )
    for key, value in [
        ("child_value", "0.31"),
        ("parameter", "min_confidence"),
        ("parent_genome_fingerprint", "b" * 64),
        ("child_genome", {"entry_threshold": 0.30}),
        ("identity_fingerprint", "0" * 64),
        ("candidate_authority", True),
    ]:
        tampered = deepcopy(record)
        tampered[key] = value
        assert not verify_persisted_precommit(hypothesis=h, record=tampered)


def test_postgres_uuid_source_identity_round_trip():
    h = example()
    item = build_historical_candidate_precommit(
        hypothesis=h, parameter="entry_threshold",
        direction="increase", child_value="0.30",
    )
    item["source_experiment_id"] = UUID(item["source_experiment_id"])
    assert verify_persisted_precommit(hypothesis=h, record=item)
    item["source_experiment_id"] = uuid4()
    assert not verify_persisted_precommit(hypothesis=h, record=item)


def test_missing_provenance_policy_never_creates_candidate():
    h = example()
    h["evidence"] = {"source_reuse_as_holdout_prohibited": False}
    with pytest.raises(HistoricalCandidatePrecommitBlocked):
        build_historical_candidate_precommit(
            hypothesis=h, parameter="entry_threshold",
            direction="increase", child_value="0.30",
        )
