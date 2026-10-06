from pathlib import Path


def test_automatic_rollback_migration_supports_seeded_target() -> None:
    migration = Path(
        "postgres/migrations/057_automatic_champion_rollback.sql"
    ).read_text(encoding="utf-8").lower()

    assert "source_seed_champion_history_id" in migration
    assert "paper_strategy_activations_source_check" in migration
    assert "source_activation_id is not null" in migration
    assert "source_seed_champion_history_id is not null" in migration
    assert (
        "create or replace view public.current_paper_strategy_activations"
        in migration
    )


def test_paper_shadow_setup_installs_rollback_default_off() -> None:
    setup = Path("../deploy/setup-paper-shadow.sh").read_text(
        encoding="utf-8"
    )

    assert "057_automatic_champion_rollback.sql" in setup
    assert (
        'set_env "PAPER_AUTOMATIC_ROLLBACK_ENABLED" "false"'
        in setup
    )
