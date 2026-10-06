from pathlib import Path


def test_knowledge_maintenance_migration_is_append_only() -> None:
    migration = Path(
        "postgres/migrations/058_knowledge_maintenance_runs.sql"
    ).read_text(encoding="utf-8").lower()

    assert "create table if not exists public.knowledge_maintenance_runs" in migration
    assert "'daily_consolidation'" in migration
    assert "'weekly_reevaluation'" in migration
    assert "knowledge_maintenance_runs_append_only" in migration
    assert "reject_knowledge_history_mutation()" in migration
