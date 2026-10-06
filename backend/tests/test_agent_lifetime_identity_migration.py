from pathlib import Path


def test_agent_lifetime_identity_migration_is_stable() -> None:
    migration = (
        Path(__file__).parents[1]
        / "postgres"
        / "migrations"
        / "056_agent_lifetime_identity.sql"
    ).read_text(encoding="utf-8").lower()

    assert "add column agent_number bigint" in migration
    assert "row_number() over" in migration
    assert "order by born_at asc, created_at asc, id asc" in migration
    assert "create unique index agents_agent_number_unique" in migration
    assert "create table public.agent_number_counter" in migration
    assert "last_number = last_number + 1" in migration
    assert "create trigger agents_assign_agent_number" in migration
    assert "before insert on public.agents" in migration
