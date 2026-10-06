from pathlib import Path


def test_knowledge_reevaluation_migration_is_append_only() -> None:
    migration = (
        Path(__file__).parents[1]
        / "postgres"
        / "migrations"
        / "055_knowledge_reevaluation_triggers.sql"
    ).read_text(encoding="utf-8").lower()

    assert "create table public.knowledge_reevaluation_triggers" in migration
    assert "trigger_fingerprint text not null unique" in migration
    assert "anchor_knowledge_id uuid not null" in migration
    assert "prior_knowledge_id uuid not null" in migration
    assert "knowledge_reevaluation_triggers_append_only" in migration
    assert "reject_knowledge_history_mutation()" in migration
