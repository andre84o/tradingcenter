from pathlib import Path


def test_paper_experiment_migration_is_append_only_and_non_authoritative() -> None:
    sql = Path(
        "postgres/migrations/068_paper_experiment_assignment.sql"
    ).read_text(encoding="utf-8").lower()

    for table in (
        "paper_experiments",
        "paper_experiment_events",
        "paper_experiment_assignments",
        "paper_experiment_exposures",
    ):
        assert f"create table public.{table}" in sql

    assert "fixed_pre_start_v1" in sql
    assert "check (execution_authority = false)" in sql
    assert "check (paper_mutation_authority = false)" in sql
    assert "check (risk_guard_mutation_authority = false)" in sql
    assert "check (promotion_authority = false)" in sql
    assert "check (live_execution_authority = false)" in sql
    assert "paper_experiments_immutable" in sql
    assert "paper_experiment_events_append_only" in sql
    assert "paper_experiment_assignments_immutable" in sql
    assert "paper_experiment_exposures_append_only" in sql


def test_paper_experiment_variant_guard_uses_valid_plpgsql_quotes() -> None:
    sql = Path(
        "postgres/migrations/068_paper_experiment_assignment.sql"
    ).read_text(encoding="utf-8").lower()

    assert "language plpgsql\nas $$" in sql
    assert "end;\n$$;" in sql
    assert "language plpgsql\nas $\ndeclare" not in sql
