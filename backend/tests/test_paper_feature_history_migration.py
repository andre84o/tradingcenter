from pathlib import Path


def test_paper_feature_history_runtime_migration_is_append_only() -> None:
    migration = Path(
        "postgres/migrations/045_paper_feature_history_runtime.sql"
    ).read_text(encoding="utf-8").lower()

    assert (
        "create table public.finalized_feature_history_candles"
        in migration
    )
    assert (
        "create table public.paper_feature_history_audits"
        in migration
    )
    assert "finalized_feature_history_candles_append_only" in migration
    assert "paper_feature_history_audits_append_only" in migration
    assert "reject_strategy_history_mutation" in migration
    assert "feature_history_fingerprint" in migration
    assert "history_requirement_fingerprint" in migration
