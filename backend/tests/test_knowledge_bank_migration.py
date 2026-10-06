from pathlib import Path


def _migration() -> str:
    return (
        Path(__file__).parents[1]
        / "postgres"
        / "migrations"
        / "048_knowledge_bank.sql"
    ).read_text(encoding="utf-8").lower()


def test_knowledge_bank_schema_has_separate_claim_and_source_identity() -> None:
    migration = _migration()

    assert "create table public.knowledge_projection_runs" in migration
    assert "create table public.knowledge_items" in migration
    assert "create table public.knowledge_relations" in migration
    assert "claim_fingerprint text not null" in migration
    assert "source_fingerprint text not null" in migration
    assert "subject_key text not null" in migration
    assert "evidence_period_start timestamptz" in migration
    assert "evidence_period_end timestamptz" in migration


def test_knowledge_items_and_relations_are_append_only() -> None:
    migration = _migration()

    assert "create trigger knowledge_items_append_only" in migration
    assert "create trigger knowledge_relations_append_only" in migration
    assert "reject_knowledge_history_mutation" in migration


def test_knowledge_retrieval_columns_are_indexed() -> None:
    migration = _migration()

    assert "knowledge_items_subject_created_idx" in migration
    assert "knowledge_items_symbol_scope_gin_idx" in migration
    assert "knowledge_items_timeframe_scope_gin_idx" in migration
    assert "knowledge_items_regime_scope_gin_idx" in migration


def test_evidence_state_and_relation_state_are_not_mixed() -> None:
    migration = _migration()

    evidence_block = migration.split(
        "evidence_state text not null", 1
    )[1].split("evidence_type text not null", 1)[0]
    relation_block = migration.split(
        "relation_type text not null", 1
    )[1].split("relation_fingerprint text not null", 1)[0]

    assert "'replicated'" not in evidence_block
    assert "'contradicted'" not in evidence_block
    assert "'superseded'" not in evidence_block
    assert "'replicates'" in relation_block
    assert "'contradicts'" in relation_block
    assert "'supersedes'" in relation_block
