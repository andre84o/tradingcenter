from pathlib import Path


def test_closed_learning_evolution_migration_has_idempotent_queue() -> None:
    migration = (
        Path(__file__).resolve().parents[1]
        / "postgres"
        / "migrations"
        / "058_closed_learning_evolution_runs.sql"
    ).read_text(encoding="utf-8").lower()

    assert "closed_learning_evolution_runs" in migration
    assert "trigger_id bigint not null unique" in migration
    assert "trigger_fingerprint text not null unique" in migration
    assert "synthesis_fingerprint text not null" in migration
    assert "hypothesis_identity_fingerprint text not null" in migration
    assert "'queued'" in migration
    assert "'running'" in migration
    assert "'completed'" in migration
    assert "'blocked'" in migration
    assert "'failed'" in migration
    assert "result_knowledge_projection_run_id" in migration
