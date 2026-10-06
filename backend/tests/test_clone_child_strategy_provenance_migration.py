from pathlib import Path


MIGRATION = (
    Path(__file__).parents[1]
    / "postgres"
    / "migrations"
    / "062_clone_child_strategy_provenance.sql"
)


def _sql() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def test_clone_function_keeps_runtime_signature() -> None:
    sql = _sql()
    assert (
        "create or replace function public.clone_paper_agent(\n"
        "  p_parent_id uuid,\n"
        "  p_child_genome jsonb\n"
        ")"
    ) in sql
    assert "p_parent_strategy_version_id" not in sql


def test_active_champion_is_not_blanket_blocked_in_database() -> None:
    sql = _sql()
    assert "if parent_row.execution_role = 'champion'" not in sql


def test_clone_child_never_inherits_champion_authority() -> None:
    sql = _sql()
    assert (
        "execution_role,\n"
        "    strategy_version_id,\n"
        "    strategy_version_id_at_birth"
    ) in sql
    assert (
        "'evolution',\n"
        "    null,\n"
        "    parent_row.strategy_version_id"
    ) in sql


def test_reproduction_event_records_exact_parent_strategy() -> None:
    sql = _sql()
    assert "create table if not exists public.reproduction_events" in sql
    assert "parent_strategy_version_id uuid" in sql
    assert (
        "parent_row.strategy_version_id,\n"
        "    parent_row.lifecycle_state"
    ) in sql
    assert "reproduction_events_append_only" in sql


def test_birth_strategy_provenance_is_nullable_for_legacy_agents() -> None:
    sql = _sql()
    assert (
        "add column if not exists strategy_version_id_at_birth uuid"
        in sql
    )
    assert "strategy_version_id_at_birth uuid not null" not in sql


def test_birth_strategy_provenance_cannot_be_rewritten() -> None:
    sql = _sql()
    assert "enforce_agent_birth_strategy_immutable" in sql
    assert "agents_birth_strategy_immutable" in sql
    assert (
        "before update of strategy_version_id_at_birth on public.agents"
        in sql
    )
