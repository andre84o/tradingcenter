from pathlib import Path


def test_knowledge_retrieval_lineage_index_exists() -> None:
    migration = (
        Path(__file__).parents[1]
        / "postgres"
        / "migrations"
        / "054_knowledge_retrieval.sql"
    ).read_text(encoding="utf-8").lower()

    assert "knowledge_items_lineage_created_idx" in migration
    assert "where lineage is not null" in migration
