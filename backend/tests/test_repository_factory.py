from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.services.backtest_repository import SupabaseBacktestRepository
from app.services.postgres_repositories import PostgresBacktestRepository
from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
)
from app.services.repository_factory import (
    create_backtest_repository,
    create_research_results_repository,
)


def test_database_backend_defaults_to_supabase() -> None:
    settings = Settings(
        supabase_url="https://example.supabase.co",
        supabase_secret_key="secret",
    )

    repository = create_backtest_repository(settings)

    assert settings.database_backend == "supabase"
    assert isinstance(repository, SupabaseBacktestRepository)


def test_postgres_backend_requires_database_url() -> None:
    with pytest.raises(
        ValidationError,
        match="DATABASE_URL is required",
    ):
        Settings(database_backend="postgres")


def test_unknown_database_backend_is_rejected() -> None:
    with pytest.raises(
        ValidationError,
        match="DATABASE_BACKEND must be supabase or postgres",
    ):
        Settings(database_backend="sqlite")


def test_postgres_backend_uses_postgres_repository() -> None:
    settings = Settings(
        database_backend="postgres",
        database_url=(
            "postgresql://tradingcenter:secret@127.0.0.1:5432/"
            "tradingcenter"
        ),
    )

    repository = create_backtest_repository(settings)

    assert isinstance(repository, PostgresBacktestRepository)
    assert repository.database_url.endswith("/tradingcenter")


def test_local_schema_contains_no_supabase_runtime_roles() -> None:
    migration = Path(
        "postgres/migrations/001_initial.sql"
    ).read_text(encoding="utf-8").lower()

    assert "enable row level security" not in migration
    assert "service_role" not in migration
    assert "authenticated" not in migration
    assert " anon" not in migration
    assert "create table public.historical_candles" in migration
    assert "create table public.historical_market_structure" in migration



def test_postgres_backend_uses_research_results_repository() -> None:
    settings = Settings(
        database_backend="postgres",
        database_url=(
            "postgresql://tradingcenter:secret@127.0.0.1:5432/"
            "tradingcenter"
        ),
    )

    repository = create_research_results_repository(settings)

    assert isinstance(
        repository,
        PostgresResearchResultsRepository,
    )


def test_research_results_repository_requires_postgres() -> None:
    settings = Settings(
        supabase_url="https://example.supabase.co",
        supabase_secret_key="secret",
    )

    with pytest.raises(
        ValueError,
        match="Research results require PostgreSQL",
    ):
        create_research_results_repository(settings)
