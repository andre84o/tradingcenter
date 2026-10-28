"""A follow-up Shadow run must reach the Promotion Gate (fix 2026-10-28).

complete_run recorded ``shadow_completed`` only when the challenger had
never had one, so a follow-up run after DEFERRED completed without the
event and the gate never decided it (#280 and #368 on 2026-10-28). The
event is now once per run, and ``reconcile_missing_completions`` appends
the event a stuck run never got.
"""
import asyncio
import os
from uuid import uuid4

import pytest

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")

RESULT = {
    "champion_metrics": {"observation_count": 192},
    "challenger_metrics": {"observation_count": 192},
    "comparison_metrics": {"observation_count": 192},
    "observation_start": "2026-10-26T12:00:00+00:00",
    "observation_end": "2026-10-27T12:00:00+00:00",
    "provenance": {"descriptive_only": True},
}


async def _challenger(registry):
    suffix = uuid4().hex[:10]
    provenance = {"test": True}
    champion = await registry.create_strategy_version(
        lineage=f"ci-followup-champion-{suffix}", version="v1",
        strategy_type="weighted_signal_v1", config_snapshot={"lineage": "c"}, provenance=provenance,
    )
    version = await registry.create_strategy_version(
        lineage=f"ci-followup-challenger-{suffix}", version="v1",
        strategy_type="weighted_signal_v1", config_snapshot={"lineage": "x"}, provenance=provenance,
    )
    challenger = await registry.create_challenger(
        strategy_version_id=version["id"], parent_champion_version_id=champion["id"],
        source_kind="manual", provenance=provenance,
    )
    return champion, version, challenger


async def _run(registry, champion, version, challenger):
    run = await registry.create_paper_shadow_run(
        challenger_id=challenger["id"], champion_strategy_version_id=champion["id"],
        challenger_strategy_version_id=version["id"], provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(paper_shadow_run_id=run["id"], event_type="started")
    await registry.append_challenger_event(
        challenger_id=challenger["id"], event_type="shadow_started", source="paper_shadow",
    )
    return run


async def _events(challenger_id):
    import psycopg

    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        cur = await conn.execute(
            "select event_type, source_ref ->> 'paper_shadow_run_id' from public.challenger_events"
            " where challenger_id = %s order by created_at, id",
            (challenger_id,),
        )
        return await cur.fetchall()


def test_every_run_records_its_own_completion():
    from app.services.challenger_repository import PostgresChallengerRepository
    from app.services.paper_shadow import PostgresPaperShadowRepository

    async def scenario():
        registry = PostgresChallengerRepository(database_url=DATABASE_URL)
        shadow = PostgresPaperShadowRepository(database_url=DATABASE_URL)
        champion, version, challenger = await _challenger(registry)
        first = await _run(registry, champion, version, challenger)
        await shadow.complete_run(paper_shadow_run_id=first["id"], result=RESULT)
        await registry.append_challenger_event(
            challenger_id=challenger["id"], event_type="promotion_deferred", source="policy",
        )
        second = await _run(registry, champion, version, challenger)
        await shadow.complete_run(paper_shadow_run_id=second["id"], result=RESULT)
        return first, second, await _events(challenger["id"])

    first, second, events = asyncio.run(scenario())
    completed = [run for kind, run in events if kind == "shadow_completed"]
    assert completed == [str(first["id"]), str(second["id"])]
    assert events[-1][0] == "shadow_completed"  # the gate sees the follow-up run


def test_reconciliation_unsticks_a_completed_follow_up_run_once():
    import psycopg

    from app.services.challenger_repository import PostgresChallengerRepository
    from app.services.paper_shadow import PostgresPaperShadowRepository

    async def scenario():
        registry = PostgresChallengerRepository(database_url=DATABASE_URL)
        shadow = PostgresPaperShadowRepository(database_url=DATABASE_URL)
        champion, version, challenger = await _challenger(registry)
        first = await _run(registry, champion, version, challenger)
        await shadow.complete_run(paper_shadow_run_id=first["id"], result=RESULT)
        second = await _run(registry, champion, version, challenger)
        # The state the old code left behind: the run completed with a
        # result, but no shadow_completed event for it.
        await registry.save_paper_shadow_result(
            paper_shadow_run_id=second["id"], evaluator_version="paper-shadow-signal-quality-v1",
            champion_metrics={}, challenger_metrics={}, comparison_metrics={},
            provenance={"descriptive_only": True},
        )
        await registry.append_paper_shadow_event(paper_shadow_run_id=second["id"], event_type="completed")
        before = await _events(challenger["id"])
        appended = await shadow.reconcile_missing_completions()
        again = await shadow.reconcile_missing_completions()
        return second, before, appended, again, await _events(challenger["id"])

    second, before, appended, again, after = asyncio.run(scenario())
    assert before[-1][0] == "shadow_started"
    assert appended >= 1 and again == 0
    assert after[-1] == ("shadow_completed", str(second["id"]))
