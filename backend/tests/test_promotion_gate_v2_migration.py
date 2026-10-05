from pathlib import Path


def test_promotion_gate_v2_schema_supports_lifecycle_re_evaluation() -> None:
    migration = Path(
        "postgres/migrations/038_promotion_gate_v2.sql"
    ).read_text(encoding="utf-8").lower()

    assert "drop index if exists public.paper_shadow_runs_one_per_challenger_idx" in migration
    assert "create table public.promotion_evidence_snapshots" in migration
    assert "snapshot_fingerprint" in migration
    assert "evaluation_sequence_number" in migration
    assert "previous_evaluation_id" in migration
    assert "primary_reason_code" in migration
    assert "reason_codes jsonb" in migration
    assert "next_evaluation_condition jsonb" in migration
    assert "'deferred'" in migration
    assert "'invalidated'" in migration
    assert "promotion_gate_decisions_challenger_sequence_idx" in migration
    assert "promotion_gate_decisions_policy_evidence_idx" in migration
    assert "challenger_promotion_lifecycle" in migration
    assert "promotion_evidence_snapshots_append_only" in migration
