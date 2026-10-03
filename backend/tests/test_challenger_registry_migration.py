from pathlib import Path


def test_challenger_registry_schema_is_append_only_and_shadow_safe() -> None:
    migration = Path(
        "postgres/migrations/023_challenger_registry.sql"
    ).read_text(encoding="utf-8").lower()

    for table in (
        "strategy_versions",
        "challengers",
        "challenger_events",
        "challenger_research_experiments",
        "paper_shadow_runs",
        "paper_shadow_events",
        "paper_shadow_observations",
        "paper_shadow_results",
        "champion_history",
    ):
        assert f"create table public.{table}" in migration

    assert "execution_authority = false" in migration
    assert "challenger_id, challenger_strategy_version_id" in migration
    assert "challenger_id, strategy_version_id" in migration
    assert "action <> 'promoted'" in migration
    assert "event_type <> 'rejected'" in migration
    assert "or reason_code is not null" in migration
    assert "reject_strategy_history_mutation" in migration
    assert "challengers_immutable" in migration
    assert "strategy_versions_immutable" in migration
    assert "paper_shadow_runs_immutable" in migration
    assert "champion_history_append_only" in migration
