from pathlib import Path


def _migration() -> str:
    return (
        Path(__file__).parents[1]
        / "postgres"
        / "migrations"
        / "047_research_candidate_rejection_reason_backfill.sql"
    ).read_text(encoding="utf-8").lower()


def test_rejection_reason_backfill_is_diagnostic_only() -> None:
    migration = _migration()

    assert "update public.strategy_candidates" in migration
    assert "validation_summary = jsonb_set" in migration
    assert "rejection_reason" in migration
    assert "failed_challenger_checks" in migration
    assert "challenger_eligibility" in migration
    assert "status = 'rejected'" in migration
    assert "final_status' = 'rejected'" in migration
    assert "delete from public.strategy_candidates" not in migration
    assert "truncate" not in migration
    assert "drop table" not in migration


def test_rejection_reason_backfill_only_targets_missing_reason() -> None:
    migration = _migration()

    assert "validation_summary ->> 'rejection_reason'" in migration
    assert ") = ''" in migration
    assert "->> 'eligible'" in migration
    assert ") = false" in migration
