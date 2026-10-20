"""Migration 092 and PostgresResearchHubRepository against PostgreSQL."""

import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.research_hub_repository import (
    PostgresResearchHubRepository,
    ResearchHubExperimentNotFound,
)

DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


async def _experiment() -> str:
    import psycopg

    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        cur = await conn.execute(
            """
            insert into public.research_experiments (
                name, experiment_type, status, symbol, lineage,
                strategy_type, mode, evaluation_start, evaluation_end
            ) values (
                'hub test', 'walk_forward', 'completed', 'BTC/USD',
                'breakout-trend-v2-1h', 'research_rule_spec_v1', 'research',
                '2021-06-01T00:00:00+00:00', '2023-10-04T00:00:00+00:00'
            )
            returning id
            """
        )
        experiment_id = (await cur.fetchone())[0]
        await conn.commit()
        return experiment_id


def test_cards_and_explanations_round_trip() -> None:
    asyncio.run(_exercise())


async def _exercise() -> None:
    hub = PostgresResearchHubRepository(database_url=DATABASE_URL)
    experiment_id = await _experiment()

    assert await hub.add_card(experiment_id=experiment_id, added_by=None) is True
    assert await hub.add_card(experiment_id=experiment_id, added_by=None) is False
    with pytest.raises(ResearchHubExperimentNotFound):
        await hub.add_card(experiment_id=uuid4(), added_by=None)

    cards = [c for c in await hub.list_cards() if c["id"] == experiment_id]
    assert len(cards) == 1
    assert cards[0]["explanation_text"] is None

    fields = dict(
        experiment_id=experiment_id,
        experiment_version="v1",
        prompt_version="research-explain-v1",
        provider="deepseek",
        model="deepseek-flash",
        input_tokens=900,
        output_tokens=120,
        estimated_cost_usd=Decimal("0.00021"),
    )
    first = await hub.save_explanation(explanation="Första.", **fields)
    # A concurrent duplicate keeps the stored answer.
    second = await hub.save_explanation(explanation="Andra.", **fields)
    assert first["explanation"] == second["explanation"] == "Första."
    assert (await hub.get_explanation(
        experiment_id=experiment_id,
        experiment_version="v1",
        prompt_version="research-explain-v1",
    ))["explanation"] == "Första."
    assert await hub.get_explanation(
        experiment_id=experiment_id,
        experiment_version="v2",
        prompt_version="research-explain-v1",
    ) is None

    card = next(c for c in await hub.list_cards() if c["id"] == experiment_id)
    assert card["explanation_text"] == "Första."
    assert card["explanation_experiment_version"] == "v1"

    from app.services.research_ai_proposals import PostgresResearchProposalRepository

    proposals = PostgresResearchProposalRepository(database_url=DATABASE_URL)
    saved = await proposals.save(
        entry={
            "id": f"ci-hub-{experiment_id}",
            "strategy_family": "breakout-trend-v2-1h",
            "spec_version": "v2",
            "symbols": ["BTC/USD"],
            "test_period": {"start": "2021-06-01", "end": "2023-10-04"},
        },
        proposal={
            "status": "proposed", "explanation": "Stoppet ligger för nära.",
            "parameter": "stop_min_distance_atr", "current_value": "1",
            "proposed_value": "0.6", "provider": "deepseek",
            "model": "deepseek-flash", "input_tokens": 1, "output_tokens": 1,
            "estimated_cost_usd": "0.0003",
        },
        experiment_ids=[str(experiment_id)],
    )
    card = next(c for c in await hub.list_cards() if c["id"] == experiment_id)
    assert card["proposal_id"] == saved["id"]
    assert card["proposal_parameter"] == "stop_min_distance_atr"
    assert card["proposal_status"] == "proposed"

    assert await hub.remove_card(experiment_id=experiment_id) is True
    assert await hub.remove_card(experiment_id=experiment_id) is False
    assert not [c for c in await hub.list_cards() if c["id"] == experiment_id]
    # Removing the card keeps the stored explanation.
    assert await hub.get_explanation(
        experiment_id=experiment_id,
        experiment_version="v1",
        prompt_version="research-explain-v1",
    ) is not None
