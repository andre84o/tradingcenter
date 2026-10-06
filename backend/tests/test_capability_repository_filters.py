import asyncio
import os

import pytest

from app.services.capability_approval import (
    CAPABILITY_APPROVAL_GATE_VERSION,
)
from app.services.capability_operationalization import (
    CAPABILITY_OPERATIONALIZATION_POLICY_VERSION,
)
from app.services.research_repository import PostgresResearchRepository


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_capability_version_filters_have_typed_postgres_parameters() -> None:
    asyncio.run(_exercise_version_filters())


async def _exercise_version_filters() -> None:
    assert DATABASE_URL is not None
    repository = PostgresResearchRepository(
        database_url=DATABASE_URL
    )

    operationalization = (
        await repository.list_capability_operationalization_decisions(
            policy_version=(
                CAPABILITY_OPERATIONALIZATION_POLICY_VERSION
            )
        )
    )
    approvals = await repository.list_capability_approval_requests(
        gate_version=CAPABILITY_APPROVAL_GATE_VERSION
    )

    assert isinstance(operationalization, list)
    assert isinstance(approvals, list)
