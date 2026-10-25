"""Strategy Lab "Arkivera" / "Återställ" (2026-10-24)."""
import os
from datetime import datetime, timezone

import pytest

from app.services.strategy_archive import archive_refusal, archived_summary, restored

NOW = datetime(2026, 10, 24, 22, 0, tzinfo=timezone.utc)


def test_only_strategies_outside_paper_and_without_a_running_test_are_archived():
    ok = dict(status="rejected", has_challenger=False, has_strategy_version=False, test_active=False)
    assert archive_refusal(**ok) is None
    assert archive_refusal(**{**ok, "status": "draft"}) is None
    assert archive_refusal(**{**ok, "status": "archived"}) == "already_archived"
    assert archive_refusal(**{**ok, "status": "challenger"}) == "is_challenger"
    assert archive_refusal(**{**ok, "has_strategy_version": True}) == "is_challenger"
    assert archive_refusal(**{**ok, "test_active": True}) == "test_running"


def test_restoring_puts_the_previous_status_back_and_keeps_the_decision():
    summary = archived_summary({"final_status": "rejected"}, previous_status="rejected", actor="owner", now=NOW)
    assert summary["final_status"] == "rejected"
    assert summary["archive"]["previous_status"] == "rejected" and summary["archive"]["archived_by"] == "owner"
    status, back = restored(summary, actor="owner", now=NOW)
    assert status == "rejected"
    assert "archive" not in back and back["final_status"] == "rejected"
    assert back["archive_history"][0]["previous_status"] == "rejected"
    assert back["archive_history"][0]["restored_by"] == "owner"
    # Without a record (or a nonsense one) it comes back as a draft.
    assert restored({}, actor="x", now=NOW)[0] == "draft"
    assert restored({"archive": {"previous_status": "archived"}}, actor="x", now=NOW)[0] == "draft"


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_an_archived_strategy_leaves_the_library_and_comes_back():
    import asyncio
    from uuid import uuid4

    from app.services.research_repository import PostgresResearchRepository
    from app.services.research_results_repository import PostgresResearchResultsRepository
    from app.services.strategy_archive import ArchiveRefused, PostgresStrategyArchive

    async def run():
        research = PostgresResearchRepository(database_url=DATABASE_URL)
        results = PostgresResearchResultsRepository(database_url=DATABASE_URL)
        archive = PostgresStrategyArchive(database_url=DATABASE_URL)
        source_id, candidate_id = uuid4(), uuid4()
        await research.create_upload_source(source_id=source_id, owner_user_id=uuid4(),
                                            original_filename="archive.mp4", mime_type="video/mp4")
        try:
            await research.save_strategy_candidates(source_id=source_id, candidates=[{
                "id": candidate_id, "title": "Archive me", "strategy_type": "research_rule_spec_v1",
                "lineage": f"test-archive-{candidate_id}", "hypothesis": {"statement": "x"},
                "genome": {"strategy_type": "research_rule_spec_v1", "research_only": True},
                "evidence": {}, "status": "draft",
            }])

            def ids(page):
                return {str(i["candidate_id"]) for i in page["identities"] if i["candidate_id"]}

            assert str(candidate_id) in ids(await results.get_strategy_lab_page(include_untested=True, limit=100))
            assert await archive.hidden_ids([str(candidate_id)]) == set()
            await archive.archive(candidate_id=candidate_id, actor="owner", active_test_candidates=set())
            # The Research Hub picker leaves an archived or deleted strategy out.
            gone = str(uuid4())
            assert await archive.hidden_ids([str(candidate_id), gone]) == {str(candidate_id), gone}
            assert await archive.hidden_ids([]) == set()
            assert str(candidate_id) not in ids(await results.get_strategy_lab_page(include_untested=True, limit=100))
            assert str(candidate_id) in ids(await results.get_strategy_lab_page(
                include_untested=True, limit=100, archived=True))
            with pytest.raises(ArchiveRefused):
                await archive.archive(candidate_id=candidate_id, actor="owner", active_test_candidates=set())
            assert (await archive.unarchive(candidate_id=candidate_id, actor="owner"))["status"] == "draft"
            assert await archive.hidden_ids([str(candidate_id)]) == set()
            assert str(candidate_id) in ids(await results.get_strategy_lab_page(include_untested=True, limit=100))
        finally:
            async with research._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute("delete from public.research_sources where id = %s", (source_id,))

    asyncio.run(run())
