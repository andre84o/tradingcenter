from pathlib import Path


def test_position_episode_identity_migration_contract() -> None:
    migration = Path(
        "postgres/migrations/068_position_episode_identity.sql"
    ).read_text(encoding="utf-8").lower()

    assert "create table public.position_episodes" in migration
    assert "position_episode_id uuid" in migration
    assert "paper_positions_position_episode_unique" in migration
    assert "trades_position_episode_idx" in migration
    assert "enforce_position_episode_integrity" in migration


def test_realtime_market_observation_migration_contract() -> None:
    migration = Path(
        "postgres/migrations/069_realtime_market_observations.sql"
    ).read_text(encoding="utf-8").lower()

    assert "create table public.realtime_market_observations" in migration
    assert "unique (exchange, symbol, observed_at)" in migration
    assert "agent_decisions_market_observation_idx" in migration
    assert "trades_market_observation_idx" in migration
    assert "realtime_market_observations_append_only" in migration
