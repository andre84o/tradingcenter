"""Operator deletions from the dashboard (docs/deletion.md)."""

import asyncio
import os
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.config import Settings
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services import operator_deletion as od
from app.services.operator_deletion import (
    DeletionBlocked,
    DeletionNotFound,
    active_hub_candidate_ids,
    candidate_protection,
    candidate_reason,
    source_reason,
)
from app.services.research_hub_queue import delete_test, hub_test_reason, queue_jobs
from app.services.research_queue import Queue, QueueEntryNotFound

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
USER_ID = "22222222-2222-4222-8222-222222222222"
OTHER_ID = "33333333-3333-4333-8333-333333333333"


def _candidate(status="draft", **flags):
    return {"id": flags.pop("id", str(uuid4())), "status": status, **flags}


# ---- rules -----------------------------------------------------------------

@pytest.mark.parametrize(
    "status,flags,reason",
    [
        ("draft", {}, None),
        ("rejected", {}, None),
        ("needs_feature", {}, None),
        ("archived", {}, None),
        ("queued_backtest", {}, "in_validation"),
        ("backtesting", {}, "in_validation"),
        ("walk_forward", {}, "in_validation"),
        ("validated", {}, "validated"),
        ("challenger", {}, "is_challenger"),
        ("promoted", {}, "is_champion"),
        ("rejected", {"has_challenger": True}, "is_challenger"),
        ("rejected", {"has_strategy_version": True}, "is_challenger"),
        ("rejected", {"has_champion": True, "has_challenger": True}, "is_champion"),
        ("rejected", {"has_evolution_run": True}, "has_dependent_tests"),
        ("rejected", {"experiment_referenced": True}, "has_dependent_tests"),
        ("draft", {"lab_built": True}, "has_dependent_tests"),
        ("mystery", {}, "has_dependent_tests"),
    ],
)
def test_candidate_reason(status, flags, reason):
    assert candidate_reason(_candidate(status, **flags), active_hub_candidates=set()) == reason


def test_candidate_with_a_waiting_or_running_hub_test_or_an_unreadable_queue_is_running():
    row = _candidate("rejected")
    entries = [
        {"status": "pending", "candidate_id": row["id"]},
        {"status": "completed", "result": {"candidate_id": "other"}},
    ]
    assert active_hub_candidate_ids(entries) == {row["id"]}
    assert candidate_reason(row, active_hub_candidates=active_hub_candidate_ids(entries)) == "running"
    assert candidate_reason(row, active_hub_candidates=None) == "running"
    # Protection wins over the queue.
    assert candidate_reason(_candidate("validated"), active_hub_candidates=None) == "validated"


@pytest.mark.parametrize(
    "state,reasons,expected",
    [
        ({}, [], None),
        ({}, [None, None], None),
        ({"job_running": True}, [], "running"),
        ({"review_running": True}, [], "running"),
        ({"reextraction_queued": True}, [], "running"),
        ({"analysis_reserved": True}, [], "running"),
        ({}, [None, "in_validation"], "in_validation"),
        ({"job_running": True}, ["is_challenger"], "is_challenger"),
        ({}, ["has_dependent_tests", "validated"], "validated"),
    ],
)
def test_source_reason(state, reasons, expected):
    state = {"owner_user_id": USER_ID, **state}
    assert source_reason(state, owner_user_id=USER_ID, candidate_reasons=reasons) == expected


def test_source_of_another_owner_is_not_owner():
    assert source_reason({"owner_user_id": OTHER_ID}, owner_user_id=USER_ID, candidate_reasons=[]) == "not_owner"


def test_deletion_blocked_detail_and_unknown_reason():
    exc = DeletionBlocked("is_challenger")
    assert exc.detail() == {"reason": "is_challenger", "message": od.MESSAGES["is_challenger"]}
    with pytest.raises(ValueError):
        DeletionBlocked("because")


# ---- Research Hub tests ------------------------------------------------------

def _entry(entry_id, status, *, parent_id=None, candidate_id=None, result_candidate=None):
    entry = {
        "id": entry_id,
        "strategy_family": "breakout-trend-v2-1h",
        "spec_version": "v2",
        "test_period": {"start": "2020-01-01", "end": "2021-12-31"},
        "symbols": ["BTC/USD"],
        "status": status,
    }
    if parent_id:
        entry["parent_id"] = parent_id
    if candidate_id:
        entry["candidate_id"] = candidate_id
    if result_candidate:
        entry["result"] = {"candidate_id": result_candidate, "per_symbol": {}}
    return entry


def _queue(tmp_path, *entries):
    queue = Queue(tmp_path / "queue.json")
    queue.update(lambda payload: payload["entries"].extend(entries))
    return queue


def test_hub_test_rules():
    c = str(uuid4())
    payload = {"entries": [
        _entry("p", "pending"), _entry("f", "failed"), _entry("s", "skipped_insufficient_data"),
        _entry("r", "running"), _entry("done", "completed", result_candidate=c),
        _entry("parent", "rejected"), _entry("child", "pending", parent_id="parent"),
        _entry("bare", "completed"),
    ]}
    by_id = {e["id"]: e for e in payload["entries"]}
    for entry_id in ("p", "f", "s", "bare"):
        assert hub_test_reason(payload, by_id[entry_id], {}) is None
    assert hub_test_reason(payload, by_id["r"], {}) == "running"
    assert hub_test_reason(payload, by_id["parent"], {}) == "has_dependent_tests"
    assert hub_test_reason(payload, by_id["done"], {c: None}) is None
    assert hub_test_reason(payload, by_id["done"], {c: "is_challenger"}) == "is_challenger"
    # Without protections the finished test is undecided, never allowed.
    assert hub_test_reason(payload, by_id["done"], None) is False
    jobs = {j["id"]: j for j in queue_jobs(payload)}
    assert jobs["done"]["deletion"] == {"allowed": False, "reason": None}
    assert jobs["p"]["deletion"] == {"allowed": True, "reason": None}
    assert jobs["r"]["deletion"] == {"allowed": False, "reason": "running"}
    # The old "Ta bort" flag is unchanged.
    assert (jobs["p"]["can_remove"], jobs["done"]["can_remove"]) == (True, False)


def test_delete_test_rechecks_under_the_queue_lock(tmp_path, monkeypatch):
    c = str(uuid4())
    queue = _queue(tmp_path, _entry("a", "pending"), _entry("b", "completed", result_candidate=c))
    calls = []
    original = Queue.update

    def recording(self, mutate):
        calls.append(self.lock_path)
        return original(self, mutate)

    monkeypatch.setattr(Queue, "update", recording)
    # The robot started "a" after the list was read: refused on the locked queue.
    queue.update_entry("a", {"status": "running"})
    with pytest.raises(DeletionBlocked) as blocked:
        delete_test(queue, "a", {})
    assert blocked.value.reason == "running"
    # A protection read in the transaction refuses the finished test.
    with pytest.raises(DeletionBlocked) as blocked:
        delete_test(queue, "b", {c: "validated"})
    assert blocked.value.reason == "validated"
    # Protections that do not cover the candidate: refused, re-check.
    with pytest.raises(DeletionBlocked):
        delete_test(queue, "b", {})
    removed = delete_test(queue, "b", {c: None})
    assert removed["id"] == "b"
    with pytest.raises(QueueEntryNotFound):
        delete_test(queue, "b", {c: None})
    assert [e["id"] for e in queue.load()["entries"]] == ["a"]
    assert calls and all(p == queue.lock_path for p in calls)


# ---- API (fake repository) ---------------------------------------------------

class FakeDeletions:
    def __init__(self, *, source_owner=USER_ID, block=None, storage_key=None):
        self.source_owner = source_owner
        self.block = block
        self.storage_key = storage_key
        self.audit = []
        self.protections: dict = {}
        self.deletions: dict = {}
        self.committed = False

    async def source_deletions(self, *, owner_user_id, source_ids):
        return {str(s): od.decision(self.block) for s in source_ids}

    async def delete_research_source(self, *, owner_user_id, source_id, deleted_by):
        if self.source_owner is None:
            raise DeletionNotFound(str(source_id))
        if str(owner_user_id) != self.source_owner:
            raise DeletionBlocked("not_owner")
        if self.block:
            raise DeletionBlocked(self.block)
        self.audit.append(("research_source", str(source_id), str(deleted_by)))
        self.committed = True
        return {"storage_key": self.storage_key, "counts": {}}

    async def candidate_protections(self, *, candidate_ids):
        return {c: self.protections.get(c) for c in candidate_ids if c in self.protections}

    async def candidate_deletions(self, *, candidate_ids, active_hub_candidates):
        return {c: self.deletions.get(c, od.decision(None)) for c in candidate_ids}

    async def delete_strategy_candidate(self, *, candidate_id, deleted_by, active_hub_candidates):
        cid = str(candidate_id)
        if cid not in self.deletions:
            raise DeletionNotFound(cid)
        reason = self.deletions[cid]["reason"]
        if cid in (active_hub_candidates or set()):
            reason = "running"
        if reason:
            raise DeletionBlocked(reason)
        self.audit.append(("strategy_candidate", cid, str(deleted_by)))
        return {}

    async def delete_hub_test(self, *, entry_id, candidate_ids, deleted_by, remove):
        protections = {c: self.protections.get(c) for c in candidate_ids}
        removed = remove(protections)
        self.audit.append(("research_hub_test", entry_id, removed["status"]))
        return {}


def _client(monkeypatch, tmp_path, fake, user_id=USER_ID):
    async def user():
        return {"id": user_id}

    settings = Settings(
        _env_file=None, database_backend="postgres", database_url="postgresql://test/test",
        research_orchestrator_queue_path=str(tmp_path / "queue.json"),
        research_data_dir=str(tmp_path / "research"),
        research_learning_enabled=True,
    )
    app.dependency_overrides[require_authenticated_user] = user
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "_operator_deletion_repository", lambda s: fake)
    return TestClient(app), settings


def _source_files(settings, source_id):
    root = __import__("pathlib").Path(settings.research_data_dir)
    paths = []
    for area in ("uploads", "frames", "audio"):
        path = root / area / str(source_id) / "x.bin"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        paths.append(path)
    return paths


def test_api_source_delete_removes_files_only_after_the_commit(tmp_path, monkeypatch):
    source_id = uuid4()
    fake = FakeDeletions(storage_key=f"uploads/{source_id}/x.bin")
    try:
        client, settings = _client(monkeypatch, tmp_path, fake)
        files = _source_files(settings, source_id)
        response = client.post(f"/v1/research/sources/{source_id}/delete")
        assert response.status_code == 200, response.text
        assert response.json() == {"deleted": True, "resource_type": "research_source",
                                   "resource_id": str(source_id)}
        assert fake.committed and fake.audit == [("research_source", str(source_id), USER_ID)]
        assert not any(p.exists() for p in files)
        assert not any(p.parent.exists() for p in files)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("reason", ["running", "in_validation", "validated", "is_challenger", "is_champion"])
def test_api_source_delete_refused_keeps_files(tmp_path, monkeypatch, reason):
    source_id = uuid4()
    fake = FakeDeletions(block=reason)
    try:
        client, settings = _client(monkeypatch, tmp_path, fake)
        files = _source_files(settings, source_id)
        response = client.post(f"/v1/research/sources/{source_id}/delete")
        assert response.status_code == 409
        assert response.json()["detail"]["reason"] == reason
        assert response.json()["detail"]["message"]
        assert all(p.exists() for p in files) and fake.audit == []
    finally:
        app.dependency_overrides.clear()


def test_api_source_delete_not_found_and_not_owner(tmp_path, monkeypatch):
    try:
        client, _ = _client(monkeypatch, tmp_path, FakeDeletions(source_owner=None))
        assert client.post(f"/v1/research/sources/{uuid4()}/delete").status_code == 404
        client, _ = _client(monkeypatch, tmp_path, FakeDeletions(source_owner=OTHER_ID))
        response = client.post(f"/v1/research/sources/{uuid4()}/delete")
        assert response.status_code == 409
        assert response.json()["detail"]["reason"] == "not_owner"
    finally:
        app.dependency_overrides.clear()


def test_api_jobs_list_carries_the_source_deletion(tmp_path, monkeypatch):
    source_id = uuid4()

    class Jobs:
        def __init__(self, database_url):
            pass

        async def list_jobs(self, *, owner_user_id, limit):
            return [{"id": str(uuid4()), "source_id": source_id, "status": "completed"}]

    fake = FakeDeletions(block="is_challenger")
    try:
        client, _ = _client(monkeypatch, tmp_path, fake)
        monkeypatch.setattr(main_module, "PostgresResearchRepository", Jobs)
        jobs = client.get("/v1/research/jobs").json()["jobs"]
        assert jobs[0]["deletion"] == {"allowed": False, "reason": "is_challenger"}
    finally:
        app.dependency_overrides.clear()


def test_api_queue_delete(tmp_path, monkeypatch):
    c = str(uuid4())
    queue = _queue(
        tmp_path,
        _entry("pend", "pending"),
        _entry("done", "completed", result_candidate=c),
        _entry("parent", "rejected"),
        _entry("child", "failed", parent_id="parent"),
        _entry("run", "running"),
    )
    fake = FakeDeletions()

    async def no_names(settings, rows=None):
        return {}, {}

    try:
        client, _ = _client(monkeypatch, tmp_path, fake)
        monkeypatch.setattr(main_module, "_lab_evidence_context", no_names)
        monkeypatch.setattr(main_module, "_research_proposal_repository", lambda s: None)
        monkeypatch.setattr(main_module, "_research_hub_repository", lambda s: None)
        jobs = {j["id"]: j for j in client.get("/v1/research/queue").json()["jobs"]}
        assert jobs["done"]["deletion"] == {"allowed": True, "reason": None}
        assert jobs["parent"]["deletion"] == {"allowed": False, "reason": "has_dependent_tests"}
        assert jobs["run"]["deletion"] == {"allowed": False, "reason": "running"}

        assert client.post("/v1/research/queue/nope/delete").status_code == 404
        response = client.post("/v1/research/queue/run/delete")
        assert response.status_code == 409 and response.json()["detail"]["reason"] == "running"
        response = client.post("/v1/research/queue/parent/delete")
        assert response.json()["detail"]["reason"] == "has_dependent_tests"
        # Race: the candidate became a Challenger after the list was read.
        fake.protections[c] = "is_challenger"
        response = client.post("/v1/research/queue/done/delete")
        assert response.status_code == 409 and response.json()["detail"]["reason"] == "is_challenger"
        fake.protections[c] = None
        assert client.post("/v1/research/queue/done/delete").status_code == 200
        assert client.post("/v1/research/queue/pend/delete").status_code == 200
        assert [e["id"] for e in queue.load()["entries"]] == ["parent", "child", "run"]
        assert [a[:2] for a in fake.audit] == [("research_hub_test", "done"), ("research_hub_test", "pend")]
        # The existing "Ta bort" still works without an audit row.
        assert client.delete("/v1/research/queue/child").status_code == 200
    finally:
        app.dependency_overrides.clear()


def test_api_strategy_delete(tmp_path, monkeypatch):
    allowed, protected, waiting = str(uuid4()), str(uuid4()), str(uuid4())
    fake = FakeDeletions()
    fake.deletions = {
        allowed: od.decision(None),
        protected: od.decision("is_champion"),
        waiting: od.decision(None),
    }
    _queue(tmp_path, _entry("w", "pending", candidate_id=waiting))
    try:
        client, _ = _client(monkeypatch, tmp_path, fake)
        response = client.post("/v1/research/strategies/lineage:baseline/delete")
        assert response.status_code == 409
        assert response.json()["detail"]["reason"] == "has_dependent_tests"
        assert client.post("/v1/research/strategies/not-a-uuid/delete").status_code == 404
        assert client.post(f"/v1/research/strategies/{uuid4()}/delete").status_code == 404
        response = client.post(f"/v1/research/strategies/{protected}/delete")
        assert response.json()["detail"]["reason"] == "is_champion"
        response = client.post(f"/v1/research/strategies/{waiting}/delete")
        assert response.json()["detail"]["reason"] == "running"
        response = client.post(f"/v1/research/strategies/{allowed}/delete")
        assert response.status_code == 200, response.text
        assert response.json()["resource_type"] == "strategy_candidate"
        assert fake.audit == [("strategy_candidate", allowed, USER_ID)]
    finally:
        app.dependency_overrides.clear()


def test_strategy_list_deletion_field(monkeypatch):
    cid = str(uuid4())
    fake = FakeDeletions()
    fake.deletions = {cid: od.decision("validated")}
    settings = SimpleNamespace(database_url="postgresql://test/test")
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "_operator_deletion_repository", lambda s: fake)
    strategies = [{"candidate_id": cid}, {"candidate_id": None, "id": "lineage:x"}]
    asyncio.run(main_module._add_strategy_deletions(strategies, {"entries": []}))
    assert strategies[0]["deletion"] == {"allowed": False, "reason": "validated"}
    assert strategies[1]["deletion"] == {"allowed": False, "reason": "has_dependent_tests"}

    class Broken(FakeDeletions):
        async def candidate_deletions(self, **kwargs):
            raise RuntimeError("db down")

    monkeypatch.setattr(main_module, "_operator_deletion_repository", lambda s: Broken())
    asyncio.run(main_module._add_strategy_deletions(strategies, {"entries": []}))
    assert strategies[0]["deletion"] == {"allowed": False, "reason": None}


# ---- PostgreSQL ---------------------------------------------------------------

pg = pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")


async def _seed_source(cur, *, owner, candidate_status="rejected", job_status="completed"):
    source_id, job_id, candidate_id = uuid4(), uuid4(), uuid4()
    await cur.execute(
        "insert into public.research_sources (id, owner_user_id, source_type, original_filename, "
        "status, storage_key) values (%s, %s, 'upload', 'book.mp4', 'completed', %s)",
        (source_id, owner, f"uploads/{source_id}/source.mp4"),
    )
    await cur.execute(
        "insert into public.research_jobs (id, source_id, owner_user_id, status) values (%s, %s, %s, %s)",
        (job_id, source_id, owner, job_status),
    )
    await cur.execute(
        "insert into public.research_segments (source_id, job_id, segment_index, start_seconds, end_seconds) "
        "values (%s, %s, 0, 0, 1)",
        (source_id, job_id),
    )
    await cur.execute(
        "insert into public.strategy_candidates (id, origin_type, research_source_id, title, status) "
        "values (%s, 'research_source', %s, 'CI deletion', %s)",
        (candidate_id, source_id, candidate_status),
    )
    await cur.execute(
        """
        insert into public.research_experiments (
          candidate_id, name, experiment_type, status, symbol, lineage,
          strategy_type, mode, evaluation_start, evaluation_end
        ) values (%s, 'CI deletion', 'walk_forward', 'completed', 'BTC/USD',
                  'ci-deletion', 'research_rule_spec_v1', 'faithful',
                  '2020-01-01T00:00:00Z', '2021-01-01T00:00:00Z')
        """,
        (candidate_id,),
    )
    return source_id, job_id, candidate_id


async def _count(cur, sql, *params):
    await cur.execute(sql, params)
    return (await cur.fetchone())[0]


async def _exercise_source_delete():
    from psycopg import AsyncConnection

    owner = uuid4()
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.cursor() as cur:
            ok_source, _, ok_candidate = await _seed_source(cur, owner=owner)
            held_source, _, held_candidate = await _seed_source(cur, owner=owner, candidate_status="validated")
            busy_source, _, _ = await _seed_source(cur, owner=owner, job_status="extracting_rules")
        await conn.commit()

    repo = od.PostgresOperatorDeletionRepository(database_url=DATABASE_URL)
    decisions = await repo.source_deletions(
        owner_user_id=owner, source_ids=[ok_source, held_source, busy_source]
    )
    assert decisions[str(ok_source)] == {"allowed": True, "reason": None}
    assert decisions[str(held_source)] == {"allowed": False, "reason": "validated"}
    assert decisions[str(busy_source)] == {"allowed": False, "reason": "running"}
    other = await repo.source_deletions(owner_user_id=uuid4(), source_ids=[ok_source])
    assert other[str(ok_source)]["reason"] == "not_owner"

    with pytest.raises(DeletionBlocked):
        await repo.delete_research_source(owner_user_id=owner, source_id=held_source, deleted_by=owner)
    with pytest.raises(DeletionNotFound):
        await repo.delete_research_source(owner_user_id=owner, source_id=uuid4(), deleted_by=owner)
    summary = await repo.delete_research_source(owner_user_id=owner, source_id=ok_source, deleted_by=owner)
    assert summary["counts"]["segments"] == 1 and summary["counts"]["candidates"] == 1
    assert summary["counts"]["experiments"] == 1

    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.cursor() as cur:
            assert await _count(cur, "select count(*) from public.research_sources where id = %s", ok_source) == 0
            assert await _count(cur, "select count(*) from public.strategy_candidates where id = %s", ok_candidate) == 0
            assert await _count(
                cur, "select count(*) from public.research_experiments where candidate_id = %s", ok_candidate
            ) == 0
            assert await _count(
                cur, "select count(*) from public.operator_deletions where resource_type = 'research_source' "
                "and resource_id = %s", str(ok_source)
            ) == 1
            # A refused delete leaves every row and writes no audit row.
            assert await _count(cur, "select count(*) from public.strategy_candidates where id = %s", held_candidate) == 1
            assert await _count(
                cur, "select count(*) from public.operator_deletions where resource_id = %s", str(held_source)
            ) == 0
            await cur.execute(
                "update public.strategy_candidates set status = 'rejected' where research_source_id = any(%s)",
                ([held_source, busy_source],),
            )
            await cur.execute(
                "update public.research_jobs set status = 'completed' where source_id = %s", (busy_source,)
            )
        await conn.commit()
    for source_id in (held_source, busy_source):
        await repo.delete_research_source(owner_user_id=owner, source_id=source_id, deleted_by=owner)


@pg
def test_postgres_source_delete():
    asyncio.run(_exercise_source_delete())


async def _exercise_candidate_delete():
    from psycopg import AsyncConnection

    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.cursor() as cur:
            ids = {}
            for status in ("draft", "walk_forward"):
                ids[status] = uuid4()
                await cur.execute(
                    "insert into public.strategy_candidates (id, origin_type, title, status) "
                    "values (%s, 'manual', 'CI deletion', %s)",
                    (ids[status], status),
                )
        await conn.commit()
    repo = od.PostgresOperatorDeletionRepository(database_url=DATABASE_URL)
    decisions = await repo.candidate_deletions(candidate_ids=list(ids.values()), active_hub_candidates=set())
    assert decisions[str(ids["draft"])]["allowed"] is True
    assert decisions[str(ids["walk_forward"])]["reason"] == "in_validation"
    with pytest.raises(DeletionBlocked):
        await repo.delete_strategy_candidate(
            candidate_id=ids["draft"], deleted_by=None, active_hub_candidates={str(ids["draft"])}
        )
    with pytest.raises(DeletionBlocked):
        await repo.delete_strategy_candidate(
            candidate_id=ids["walk_forward"], deleted_by=None, active_hub_candidates=set()
        )
    await repo.delete_strategy_candidate(candidate_id=ids["draft"], deleted_by=None, active_hub_candidates=set())
    assert await repo.candidate_states(candidate_ids=[ids["draft"]]) == {}
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "update public.strategy_candidates set status = 'rejected' where id = %s", (ids["walk_forward"],)
            )
        await conn.commit()
    await repo.delete_strategy_candidate(
        candidate_id=ids["walk_forward"], deleted_by=None, active_hub_candidates=set()
    )


@pg
def test_postgres_candidate_delete():
    asyncio.run(_exercise_candidate_delete())


async def _exercise_hub_audit_rolls_back_with_a_refused_remove():
    from psycopg import AsyncConnection

    entry_id = f"ci-{uuid4().hex[:12]}"
    repo = od.PostgresOperatorDeletionRepository(database_url=DATABASE_URL)

    def refuse(protections):
        raise DeletionBlocked("running")

    with pytest.raises(DeletionBlocked):
        await repo.delete_hub_test(entry_id=entry_id, candidate_ids=[], deleted_by=None, remove=refuse)
    await repo.delete_hub_test(
        entry_id=entry_id, candidate_ids=[], deleted_by=None,
        remove=lambda p: {"id": entry_id, "status": "failed", "profile": "x", "symbols": ["BTC/USD"]},
    )
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.cursor() as cur:
            assert await _count(
                cur, "select count(*) from public.operator_deletions where resource_type = 'research_hub_test' "
                "and resource_id = %s", entry_id
            ) == 1


@pg
def test_postgres_hub_audit():
    asyncio.run(_exercise_hub_audit_rolls_back_with_a_refused_remove())
