"""GET /v1/research/strategies and its repository page query."""

import asyncio
import os
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services.research_queue import QueueError
from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
    ResearchResultsRepositoryError,
)

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
CANDIDATE_ID = UUID("aaaaaaaa-0000-4000-8000-0000000000aa")
EXPERIMENT_ID = UUID("eeeeeeee-0000-4000-8000-0000000000ee")
NOW = datetime(2026, 10, 21, tzinfo=timezone.utc)


class FakeRepository:
    def __init__(self, fail: bool = False) -> None:
        self.calls = []
        self.fail = fail

    async def get_strategy_lab_page(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise ResearchResultsRepositoryError("down")
        return {
            "total": 1,
            "identities": [
                {"candidate_id": CANDIDATE_ID, "orphan_lineage": None,
                 "experiment_count": 1, "last_tested_at": NOW}
            ],
            "candidates": [
                {
                    "id": CANDIDATE_ID,
                    "origin_type": "manual",
                    "research_source_id": None,
                    "title": "Trend following v3",
                    "strategy_type": "research_rule_spec_v1",
                    "lineage": "trend-following-1d",
                    "hypothesis": {"statement": "Daily trend"},
                    "genome": {},
                    "evidence": {"origin": "system_hypothesis",
                                 "design_version": "trend-following-candidates-v3"},
                    "status": "rejected",
                    "validation_summary": {"final_status": "rejected"},
                    "full_name": "Isak Jonsson",
                    "last_name": "Jonsson",
                    "strategy_number": 12,
                    "created_at": NOW,
                    "research_source": None,
                    "challenger": None,
                    "evidence_policy_status": None,
                }
            ],
            "experiments": [
                {
                    "id": EXPERIMENT_ID,
                    "candidate_id": CANDIDATE_ID,
                    "name": "Trend following v3 BTC/USD walk-forward",
                    "experiment_type": "walk_forward",
                    "status": "completed",
                    "symbol": "BTC/USD",
                    "lineage": "trend-following-1d",
                    "strategy_type": "research_rule_spec_v1",
                    "mode": "research",
                    "evaluation_start": NOW,
                    "evaluation_end": NOW,
                    "strategy_version": "trend-following-1d",
                    "experiment_number": 7,
                    "created_at": NOW,
                    "completed_at": NOW,
                    "summary": {"strategy": {"trade_count": 4}},
                    "error_metadata": {},
                    "timeframe_minutes": "1440",
                    "spec_version": None,
                    "parameter_overrides": None,
                }
            ],
            "windows": [],
        }


class FakeQueue:
    def __init__(self, payload=None, fail=False):
        self.payload = payload
        self.fail = fail

    def load(self):
        if self.fail:
            raise QueueError("unreadable")
        return self.payload


def _client(monkeypatch, repository, queue):
    async def authenticated_user():
        return {"id": "22222222-2222-4222-8222-222222222222"}

    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(
        main_module,
        "get_settings",
        lambda: SimpleNamespace(
            database_backend="postgres",
            database_url="postgresql://test",
            research_orchestrator_queue_path="/nonexistent",
        ),
    )
    monkeypatch.setattr(
        main_module, "create_research_results_repository", lambda settings: repository
    )
    monkeypatch.setattr(main_module, "_research_queue", lambda settings: queue)
    return TestClient(app)


def _queue_payload():
    return {
        "entries": [
            {
                "id": "trend-following-btc-usd-s0",
                "profile": "trend-following",
                "step": 0,
                "strategy_family": "trend-following-1d",
                "spec_version": "v3",
                "test_period": {"start": "2020-01-01", "end": "2021-12-31"},
                "symbols": ["BTC/USD"],
                "status": "rejected",
                "result": {"candidate_id": str(CANDIDATE_ID),
                           "experiments": [{"experiment_id": str(EXPERIMENT_ID)}]},
            }
        ]
    }


def test_strategies_endpoint_groups_and_links_hub(monkeypatch) -> None:
    repository = FakeRepository()
    client = _client(monkeypatch, repository, FakeQueue(_queue_payload()))
    try:
        response = client.get(
            "/v1/research/strategies", params={"limit": 5, "offset": 10}
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert repository.calls == [{"include_untested": False, "limit": 5, "offset": 10, "archived": False,
                                  "without_strategy": False, "candidate_ids": None}]
    assert payload["version"] == "strategy-lab-v1"
    assert payload["research_hub_available"] is True
    [strategy] = payload["strategies"]
    assert strategy["strategy_full_name"] == "Isak Jonsson"
    assert strategy["origin"]["creator"] == "system"
    assert strategy["history"]["single_run"] is True
    assert strategy["history"]["runs"][0]["experiment_number"] == 7
    assert strategy["history"]["runs"][0]["spec_version"] == "trend-following-candidates-v3"
    assert strategy["research_hub"]["jobs"][0]["id"] == "trend-following-btc-usd-s0"
    # No genome snapshot: research only, never PAPER.
    assert strategy["reusability"]["status"] != "paper_eligible"


def test_unreadable_queue_is_reported_not_hidden(monkeypatch) -> None:
    client = _client(monkeypatch, FakeRepository(), FakeQueue(fail=True))
    try:
        response = client.get("/v1/research/strategies")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    assert payload["research_hub_available"] is False
    assert payload["strategies"][0]["research_hub"]["available"] is False


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_strategies_endpoint_rejects_bad_paging(monkeypatch, params) -> None:
    client = _client(monkeypatch, FakeRepository(), FakeQueue(_queue_payload()))
    try:
        response = client.get("/v1/research/strategies", params=params)
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 400


def test_strategies_endpoint_unavailable(monkeypatch) -> None:
    client = _client(monkeypatch, FakeRepository(fail=True), FakeQueue(_queue_payload()))
    try:
        response = client.get("/v1/research/strategies")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_strategy_lab_page_query_groups_runs_per_candidate() -> None:
    asyncio.run(_exercise_page_query())


async def _exercise_page_query() -> None:
    from psycopg import AsyncConnection
    from psycopg.types.json import Jsonb

    tag = uuid4().hex[:8]
    lineage = f"pytest-strategy-lab-{tag}"
    orphan_lineage = f"pytest-strategy-lab-baseline-{tag}"
    candidate_id = uuid4()
    untested_id = uuid4()
    experiment_ids = []
    async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
        await conn.execute(
            """
            insert into public.strategy_candidates
              (id, origin_type, title, strategy_type, lineage, hypothesis,
               genome, evidence, status, validation_summary, created_at)
            values (%s, 'manual', 'pytest legacy', null, %s, '{}', '{}', '{}',
                    'rejected', %s, now() - interval '1 day'),
                   (%s, 'manual', 'pytest untested', null, %s, '{}', '{}',
                    '{}', 'draft', '{}', now() + interval '1 day')
            """,
            (candidate_id, lineage,
             Jsonb({"final_status": "rejected", "rejection_reason": "r",
                    "per_symbol": {"BTC/USD": {"huge": True}}}),
             untested_id, lineage),
        )
        for symbol, cid, lin in (
            ("BTC/USD", candidate_id, lineage),
            ("ETH/USD", candidate_id, lineage),
            ("BTC/USD", None, orphan_lineage),
        ):
            row = await (
                await conn.execute(
                    """
                    insert into public.research_experiments
                      (candidate_id, name, experiment_type, status, symbol,
                       lineage, strategy_type, mode, evaluation_start,
                       evaluation_end, config_snapshot, summary)
                    values (%s, %s, 'walk_forward', 'completed', %s, %s,
                            'research_rule_spec_v1', 'research',
                            '2020-01-01', '2021-12-31', %s, %s)
                    returning id
                    """,
                    (cid, f"pytest {symbol}", symbol, lin,
                     Jsonb({"genome": {"rule_spec": {"entry_rules": [
                         {"timeframe_minutes": 1440}]}}}),
                     Jsonb({"strategy": {"trade_count": 3},
                            "windows": [{"big": "payload"}],
                            "diagnosis": {"big": "payload"}})),
                )
            ).fetchone()
            experiment_ids.append(row[0])
        await conn.execute(
            """
            insert into public.research_experiment_windows
              (experiment_id, window_index, train_start, train_end,
               test_start, test_end, embargo_end, trade_count, wins, losses)
            values (%s, 1, '2020-01-01', '2020-06-30', '2020-07-01',
                    '2020-09-30', '2020-10-07', 2, 1, 1)
            """,
            (experiment_ids[0],),
        )
    try:
        repository = PostgresResearchResultsRepository(database_url=DATABASE_URL)
        page = await repository.get_strategy_lab_page(limit=100, offset=0)
        mine = [
            r for r in page["identities"]
            if r["candidate_id"] in {candidate_id, untested_id}
            or r["orphan_lineage"] == orphan_lineage
        ]
        # Runs without a strategy have their own list (2026-10-24).
        assert {(r["candidate_id"], r["orphan_lineage"], r["experiment_count"])
                for r in mine} == {(candidate_id, None, 2)}
        orphans = await repository.get_strategy_lab_page(limit=100, offset=0, without_strategy=True)
        assert (None, orphan_lineage, 1) in {
            (r["candidate_id"], r["orphan_lineage"], r["experiment_count"]) for r in orphans["identities"]
        }
        assert all(r["candidate_id"] is None for r in orphans["identities"])
        [candidate] = [c for c in page["candidates"] if c["id"] == candidate_id]
        assert candidate["validation_summary"]["rejection_reason"] == "r"
        assert "per_symbol" not in candidate["validation_summary"]
        assert candidate["challenger"] is None
        runs = [e for e in page["experiments"] + orphans["experiments"] if e["id"] in experiment_ids]
        assert len(runs) == 3
        assert all("windows" not in e["summary"] for e in runs)
        assert all("diagnosis" not in e["summary"] for e in runs)
        assert {e["timeframe_minutes"] for e in runs} == {"1440"}
        assert [w["experiment_id"] for w in page["windows"]
                if w["experiment_id"] in experiment_ids] == [experiment_ids[0]]

        # Untested candidates sort by creation time; this one is newest.
        with_untested = await repository.get_strategy_lab_page(
            include_untested=True, limit=1, offset=0
        )
        assert with_untested["identities"][0]["candidate_id"] == untested_id
        assert with_untested["identities"][0]["experiment_count"] == 0
        assert with_untested["total"] > page["total"]

        first = await repository.get_strategy_lab_page(limit=1, offset=0)
        assert len(first["identities"]) == 1
        assert first["total"] == page["total"]
    finally:
        async with await AsyncConnection.connect(DATABASE_URL, autocommit=True) as conn:
            await conn.execute(
                "delete from public.research_experiment_windows where experiment_id = any(%s)",
                (experiment_ids,),
            )
            await conn.execute(
                "delete from public.research_experiments where id = any(%s)",
                (experiment_ids,),
            )
            await conn.execute(
                "delete from public.strategy_candidates where id = any(%s)",
                ([candidate_id, untested_id],),
            )


class IdeasRepository:
    def __init__(self):
        self.calls = []

    async def get_strategy_ideas(self, **kwargs):
        self.calls.append(kwargs)
        return {"total": 1, "ideas": [{
            "id": CANDIDATE_ID, "full_name": "Ellen Samuelsson", "strategy_number": 359,
            "lineage": "research-video-14b46b072919", "status": "needs_feature",
            "origin_type": "research_source", "created_at": NOW, "final_status": "needs_feature",
            "rejection_reason": None, "required_features": ["predicted_event_impact_direction", None],
            "title": "Event impact", "source_id": UUID("bbbbbbbb-0000-4000-8000-0000000000bb"),
            "source_type": "video", "source_title": "Some video", "source_filename": "v.mp4",
        }]}


def test_strategy_ideas_lists_untested_candidates_with_source_and_reason(monkeypatch):
    # The library lists tested strategies only; the never-tested research
    # ideas have their own list (2026-10-24).
    repository = IdeasRepository()
    client = _client(monkeypatch, repository, FakeQueue({"entries": []}))
    monkeypatch.setattr(main_module, "_add_strategy_deletions", _no_deletions)
    response = client.get("/v1/research/strategy-ideas?limit=50")
    assert response.status_code == 200, response.text
    body = response.json()
    assert repository.calls == [{"limit": 50, "offset": 0}]
    [idea] = body["ideas"]
    assert idea["candidate_id"] == str(CANDIDATE_ID) and idea["status"] == "needs_feature"
    assert idea["required_features"] == ["predicted_event_impact_direction"]
    assert idea["source_title"] == "Some video" and body["has_more"] is False
    assert client.get("/v1/research/strategy-ideas?limit=500").status_code == 400
    app.dependency_overrides.clear()


async def _no_deletions(strategies, queue_payload):
    for strategy in strategies:
        strategy["deletion"] = {"allowed": True, "reason": None}


def test_passed_view_lists_only_ranked_strategies(monkeypatch) -> None:
    repository = FakeRepository()
    ranking = {str(CANDIDATE_ID): {"min_window_sharpe": 0.8, "trade_count": 64, "generation": 1}}
    monkeypatch.setattr(main_module, "passed_ranking", lambda batches: ranking)
    client = _client(monkeypatch, repository, FakeQueue(_queue_payload()))
    try:
        response = client.get("/v1/research/strategies", params={"passed": "true", "limit": 5})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    payload = response.json()
    # Read whole (it is short), then sorted and paged by the API.
    assert repository.calls[0]["candidate_ids"] == [str(CANDIDATE_ID)]
    assert repository.calls[0]["limit"] == 100 and repository.calls[0]["offset"] == 0
    assert payload["total"] == 1 and payload["has_more"] is False
    assert payload["strategies"][0]["passed"] == ranking[str(CANDIDATE_ID)]


def test_passed_view_ranks_the_stored_string_sharpes_numerically(monkeypatch) -> None:
    # The real ranking over batch summaries as the queue stores them: the
    # development aggregate's figures are strings. This returned 500
    # (TypeError in passed_order) before passed_ranking parsed them.
    def summary(symbol, sharpe, trades):
        return {"batch_id": f"b-{symbol}", "candidate_id": str(CANDIDATE_ID), "generation": 0,
                "symbol": symbol, "state": "completed",
                "development": {"evidence": {"classification": "passed", "reasons": []},
                                "aggregate": {"window_sharpe": sharpe, "trade_count": trades}}}

    summaries = {"btc": summary("BTC/USD", "1.1304", "40"), "eth": summary("ETH/USD", "0.8425", "24")}
    monkeypatch.setattr(main_module, "batch_entries", lambda payload: {k: k for k in summaries})
    monkeypatch.setattr(main_module, "batch_summary", lambda key: summaries[key])
    repository = FakeRepository()
    client = _client(monkeypatch, repository, FakeQueue(_queue_payload()))
    try:
        response = client.get("/v1/research/strategies", params={"passed": "true"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    assert repository.calls[0]["candidate_ids"] == [str(CANDIDATE_ID)]
    [strategy] = response.json()["strategies"]
    assert strategy["passed"] == {"min_window_sharpe": 0.8425, "trade_count": 64, "generation": 0}


def test_passed_view_is_empty_without_a_passing_strategy_and_fails_closed_without_queue(monkeypatch) -> None:
    repository = FakeRepository()
    monkeypatch.setattr(main_module, "passed_ranking", lambda batches: {})
    client = _client(monkeypatch, repository, FakeQueue(_queue_payload()))
    try:
        empty = client.get("/v1/research/strategies", params={"passed": "true"})
    finally:
        app.dependency_overrides.clear()
    assert empty.status_code == 200 and empty.json()["strategies"] == [] and empty.json()["total"] == 0
    assert repository.calls == []  # nothing to read

    client = _client(monkeypatch, FakeRepository(), FakeQueue(fail=True))
    try:
        unreadable = client.get("/v1/research/strategies", params={"passed": "true"})
    finally:
        app.dependency_overrides.clear()
    assert unreadable.status_code == 503
