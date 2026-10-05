from pathlib import Path


def test_evidence_calibration_schema_is_append_only_and_non_executing() -> None:
    migration = Path(
        "postgres/migrations/040_evidence_calibration_infrastructure.sql"
    ).read_text(encoding="utf-8").lower()

    assert "create table public.research_data_usage" in migration
    assert (
        "create table public.data_independence_evaluations"
        in migration
    )
    assert "canonical_pair_key text not null" in migration
    assert (
        "unique (canonical_pair_key, evaluation_sequence_number)"
        in migration
    )
    assert (
        "unique (canonical_pair_key, validator_version)"
        in migration
    )
    assert "evaluation_sequence_number" in migration
    assert "previous_evaluation_id" in migration
    assert "pg_advisory_xact_lock" in migration

    assert "create table public.evidence_sets" in migration
    assert "create table public.evidence_set_members" in migration
    assert (
        "create table public.evidence_set_independence_evaluations"
        in migration
    )
    assert "evidence_set_fingerprint" in migration
    assert "reject_frozen_evidence_set_child_insert" in migration
    assert "validate_frozen_evidence_set" in migration

    assert "create table public.calibration_runs" in migration
    for status in (
        "insufficient_evidence",
        "candidate_thresholds",
        "unstable_thresholds",
        "calibration_ready",
    ):
        assert status in migration

    for authority in (
        "policy_mutation_authority",
        "promotion_policy_mutation_authority",
        "paper_mutation_authority",
        "risk_guard_mutation_authority",
        "genome_mutation_authority",
        "live_execution_authority",
    ):
        assert authority in migration
        assert f"check ({authority} = false)" in migration

    for trigger in (
        "research_data_usage_append_only",
        "data_independence_evaluations_append_only",
        "evidence_sets_append_only",
        "evidence_set_members_append_only",
        "evidence_set_independence_append_only",
        "calibration_runs_append_only",
    ):
        assert trigger in migration
