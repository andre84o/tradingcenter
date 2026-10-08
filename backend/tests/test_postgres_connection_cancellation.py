"""Transaction lifecycle regressions without a real PostgreSQL connection."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app.services.postgres_repositories import _PostgresBase


def _run_scenario(error: BaseException | None) -> AsyncMock:
    async def scenario() -> AsyncMock:
        conn = AsyncMock()
        repository = _PostgresBase(database_url="mock://no-real-database")

        with patch(
            "app.services.postgres_repositories.AsyncConnection.connect",
            new_callable=AsyncMock,
            return_value=conn,
        ):
            if error is None:
                async with repository._connection():
                    pass
            else:
                with pytest.raises(type(error)):
                    async with repository._connection():
                        raise error
        return conn

    return asyncio.run(scenario())


def test_connection_commits_and_closes_on_success() -> None:
    conn = _run_scenario(None)

    conn.commit.assert_awaited_once()
    conn.rollback.assert_not_awaited()
    conn.close.assert_awaited_once()


def test_connection_rolls_back_and_closes_on_exception() -> None:
    conn = _run_scenario(RuntimeError("injected failure"))

    conn.commit.assert_not_awaited()
    conn.rollback.assert_awaited_once()
    conn.close.assert_awaited_once()


def test_connection_rolls_back_and_closes_on_cancellation() -> None:
    conn = _run_scenario(asyncio.CancelledError())

    conn.commit.assert_not_awaited()
    conn.rollback.assert_awaited_once()
    conn.close.assert_awaited_once()
