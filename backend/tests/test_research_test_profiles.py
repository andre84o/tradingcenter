"""Research test profiles, the pre-run data check and the Research Hub queue."""

import asyncio
import importlib.util
import json
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.config import Settings
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services import research_data_check
from app.services.research_hub_queue import (
    HubQueueConflict,
    add_profile_test,
    queue_approved_rerun,
    queue_jobs,
)
from app.services.research_queue import Queue, QueueError, validate_entry
from app.services.research_test_profiles import (
    PROFILES,
    TEST_STEPS,
    ResearchProfileError,
    describe_profiles,
    is_retired_profile,
    next_step_entry,
    profile_entry,
)

DATABASE_URL = os.getenv("TEST_DATABASE_URL")
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
_SPEC = importlib.util.spec_from_file_location(
    "run_research_orchestrator_profiles", SCRIPTS / "run_research_orchestrator.py"
)
orchestrator = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(orchestrator)
USER_ID = "22222222-2222-4222-8222-222222222222"


def test_steps_are_sequential_and_never_overlap():
    assert [(s["start"], s["end"]) for s in TEST_STEPS] == [
        ("2020-01-01", "2021-12-31"),
        ("2022-01-01", "2023-12-31"),
        ("2024-01-01", "2026-06-30"),
    ]
    assert [s["kind"] for s in TEST_STEPS] == ["in_sample", "out_of_sample", "out_of_sample_2"]
    for earlier, later in zip(TEST_STEPS, TEST_STEPS[1:]):
        assert earlier["end"] < later["start"]


ACTIVE_PROFILES = sorted(key for key in PROFILES if not is_retired_profile(key))


@pytest.mark.parametrize("key", sorted(PROFILES))
def test_every_profile_resolves_to_its_frozen_candidate_and_timeframe(key):
    profile = PROFILES[key]
    runner = orchestrator.resolve_runner(profile["strategy_family"], profile["spec_version"])
    assert runner["signal_interval_minutes"] == profile["timeframe_minutes"]
    if is_retired_profile(key):
        # Its stored tests still resolve; no new test may be queued
        # (tests/test_retired_research_profiles.py).
        with pytest.raises(ResearchProfileError, match="retired"):
            profile_entry(key, symbol="BTC/USD", existing_ids=set())
        return
    entry = profile_entry(key, symbol="BTC/USD", existing_ids=set())
    orchestrator.check_profile_timeframe(entry, runner)
    env = orchestrator.entry_environment(entry, runner, base={})
    assert env["INTELLIGENCE_POLL_SECONDS"] == str(profile["intelligence_poll_seconds"])
    assert env["RESEARCH_VALIDATION_START_DATE"] == "2020-01-01"
    assert env["RESEARCH_VALIDATION_END_DATE"] == "2021-12-31"


def test_breakout_trend_v2_decides_on_every_closed_1h_candle():
    entry = profile_entry("breakout-trend-v2", symbol="BTC/USD", existing_ids=set())
    assert entry["intelligence_poll_seconds"] == 3600
    assert entry["id"] == "breakout-trend-v2-btc-usd-s0"
    assert describe_profiles()[0]["timeframe"] == "1h"


@pytest.mark.parametrize(
    "changes",
    [
        {"test_period": {"start": "2020-01-01", "end": "2022-06-30"}},
        {"intelligence_poll_seconds": 86400},
        {"spec_version": "v1"},
        {"symbols": ["SOL/USD"]},
        {"step": 3},
        {"profile": "unknown"},
    ],
)
def test_a_profile_entry_cannot_be_changed_outside_its_profile(changes):
    entry = profile_entry("breakout-trend-v2", symbol="BTC/USD", existing_ids=set())
    entry.update(changes)
    with pytest.raises(QueueError):
        validate_entry(entry)


def test_profile_timeframe_mismatch_fails_closed():
    entry = profile_entry("trend-following", symbol="BTC/USD", existing_ids=set())
    with pytest.raises(QueueError, match="timeframe"):
        orchestrator.check_profile_timeframe(entry, {"signal_interval_minutes": 60})


def test_next_step_keeps_profile_and_symbol_and_stops_at_the_last_step():
    parent = profile_entry("breakout-trend-v2", symbol="ETH/USD", existing_ids=set())
    rerun = next_step_entry(
        parent,
        parameter_overrides={"stop_min_distance_atr": "0.6"},
        proposal_id="p1",
        existing_ids={parent["id"]},
    )
    assert rerun["step"] == 1
    assert rerun["test_period"] == {"start": "2022-01-01", "end": "2023-12-31"}
    assert rerun["symbols"] == ["ETH/USD"]
    assert rerun["parameter_overrides"] == {"stop_min_distance_atr": "0.6"}
    assert (rerun["parent_id"], rerun["proposal_id"]) == (parent["id"], "p1")
    validate_entry(rerun)
    last = {**rerun, "step": 2, "test_period": {"start": "2024-01-01", "end": "2026-06-30"}}
    with pytest.raises(ResearchProfileError, match="last step"):
        next_step_entry(last, parameter_overrides={"stop_min_distance_atr": "0.5"},
                        proposal_id="p2", existing_ids=set())


START, END = research_data_check.period_bounds("2020-01-01", "2021-12-31")


def test_data_check_rules():
    def assess(first, last, count, interval=60):
        return research_data_check.assess(
            interval_minutes=interval, start=START, end=END, first=first, last=last, count=count,
        )

    full = int((END - START) / timedelta(hours=1))
    assert assess(START, END - timedelta(hours=1), full)["ok"] is True
    assert assess(None, None, 0)["reason"] == "no_candles"
    assert assess(START + timedelta(days=200), END - timedelta(hours=1), full // 2)["reason"] == (
        "starts_after_period_start"
    )
    assert assess(START, END - timedelta(days=30), full - 720)["reason"] == "ends_before_period_end"
    assert assess(START, END - timedelta(hours=1), full // 2)["reason"] == "too_many_missing_candles"
    # A synthesized research timeframe is checked on its source.
    assert research_data_check.check_timeframes([30, 60, 180, 240]) == [15, 60, 240]


def _queue(tmp_path, *entries):
    path = tmp_path / "queue.json"
    path.write_text(json.dumps({"version": orchestrator.QUEUE_VERSION, "entries": list(entries)}))
    return Queue(path)


def test_insufficient_data_skips_the_entry_and_the_run_continues(tmp_path, monkeypatch):
    doge = profile_entry("trend-following", symbol="DOGE/USD", existing_ids=set())
    btc = profile_entry("trend-following", symbol="BTC/USD", existing_ids={doge["id"]})
    queue = _queue(tmp_path, doge, btc)
    calls = []

    def check(entry, runner):
        ok = entry["symbols"] != ["DOGE/USD"]
        return {"ok": ok, "missing": [] if ok else ["DOGE/USD 1440m: no_candles"]}

    def fake_run(command, cwd, env, stdout, stderr, check):
        calls.append(command[2])
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(orchestrator, "data_check_for", check)
    monkeypatch.setattr(orchestrator.subprocess, "run", fake_run)
    monkeypatch.setattr(orchestrator, "import_approved_proposals", lambda q: [])
    orchestrator.cmd_run(SimpleNamespace(queue=str(queue.path), output_dir=str(tmp_path / "runs"),
                                         limit=None, entry=None))
    entries = {e["id"]: e for e in queue.load()["entries"]}
    assert entries[doge["id"]]["status"] == "skipped_insufficient_data"
    assert entries[doge["id"]]["data_check"]["missing"] == ["DOGE/USD 1440m: no_candles"]
    # The next entry still ran (and failed in the fake create step).
    assert calls == ["create"]
    assert entries[btc["id"]]["status"] == "failed"


def test_hub_queue_adds_step_zero_once_and_lists_jobs(tmp_path):
    queue = _queue(tmp_path)
    entry = add_profile_test(queue, profile="breakout-trend-v2", symbol="BTC/USD")
    assert entry["step"] == 0 and entry["status"] == "pending"
    # Research Validation v2: one batch of five blocks.
    assert len(entry["batch_entry_ids"]) == 5
    with pytest.raises(HubQueueConflict):
        add_profile_test(queue, profile="breakout-trend-v2", symbol="BTC/USD")
    with pytest.raises(ResearchProfileError):
        add_profile_test(queue, profile="breakout-trend-v2", symbol="SOL/USD")
    # A batch whose blocks were all skipped for missing data may be queued again.
    for entry_id in entry["batch_entry_ids"]:
        queue.update_entry(entry_id, {"status": "skipped_insufficient_data",
                                      "data_check": {"ok": False, "missing": ["x"]}})
    again = add_profile_test(queue, profile="breakout-trend-v2", symbol="BTC/USD")
    assert again["id"] == "breakout-trend-v2-btc-usd-g0-2-b1"
    jobs = queue_jobs(queue.load())
    assert [j["id"] for j in jobs][4] == again["id"]
    assert [j["id"] for j in jobs][-1] == entry["id"]
    assert jobs[-1]["missing_data"] == ["x"]
    assert jobs[0]["profile_label"] == PROFILES["breakout-trend-v2"]["label"]


def _rejected(queue, step=0):
    entry = profile_entry("breakout-trend-v2", symbol="BTC/USD", existing_ids=set())
    if step:
        entry = {**entry, "id": f"{entry['id']}-s{step}", "step": step,
                 "test_period": {k: TEST_STEPS[step][k] for k in ("start", "end")},
                 "parameter_overrides": {"stop_buffer_atr": "0.3"}}
    entry.update(
        status="rejected",
        result={"candidate_id": "c1", "candidate_status": "rejected",
                "evidence_level": {"evidence_level": "REJECTED"},
                "per_symbol": {"BTC/USD": {"trade_count": 0, "net_pnl_usd": 0}},
                "experiments": [{"symbol": "BTC/USD", "experiment_id": "e1"}]},
        ai_proposal={"status": "proposed", "explanation": "Stoppet är för nära."},
    )
    queue.update(lambda payload: payload["entries"].append(entry))
    return entry


def _proposal(entry, status="proposed"):
    return {
        "id": uuid4(), "queue_entry_id": entry["id"], "status": status,
        "strategy_family": entry["strategy_family"], "spec_version": entry["spec_version"],
        "symbols": entry["symbols"], "test_period_start": entry["test_period"]["start"],
        "test_period_end": entry["test_period"]["end"],
        "base_parameter_overrides": entry.get("parameter_overrides") or {},
        "explanation": "Stoppet är för nära.", "parameter": "stop_min_distance_atr",
        "current_value": Decimal("1.00000000"), "proposed_value": Decimal("0.60000000"),
        "rerun_entry_id": None,
        "approved_at": datetime(2026, 10, 21, tzinfo=timezone.utc),
    }


def test_job_shows_result_and_approvable_proposal_only_with_a_next_step(tmp_path):
    queue = _queue(tmp_path)
    first, last = _rejected(queue), _rejected(queue, step=2)
    proposals = {first["id"]: _proposal(first), last["id"]: _proposal(last)}
    jobs = {j["id"]: j for j in queue_jobs(queue.load(), proposals=proposals,
                                          names={"c1": {"full_name": "Björn Bengtsson", "strategy_number": 7}})}
    job = jobs[first["id"]]
    assert job["result"]["trade_count"] == 0 and job["result"]["net_pnl_usd"] == "0"
    assert job["strategy_full_name"] == "Björn Bengtsson"
    assert job["ai_proposal"]["can_approve"] is True
    assert job["ai_proposal"]["proposed_value"] == "0.6"
    assert jobs[last["id"]]["ai_proposal"]["can_approve"] is False
    assert jobs[last["id"]]["ai_proposal"]["has_next_step"] is False


def test_approved_rerun_goes_to_the_next_step_once(tmp_path):
    queue = _queue(tmp_path)
    parent = _rejected(queue)
    proposal = {**_proposal(parent), "status": "approved"}
    entry_id = queue_approved_rerun(queue, proposal)
    assert queue_approved_rerun(queue, proposal) == entry_id
    rerun = next(e for e in queue.load()["entries"] if e["id"] == entry_id)
    assert rerun["step"] == 1 and rerun["status"] == "pending"
    assert rerun["test_period"] == {"start": "2022-01-01", "end": "2023-12-31"}
    assert rerun["parameter_overrides"] == {"stop_min_distance_atr": "0.6"}
    # The robot's import of approved proposals uses the same rule.
    from app.services.research_ai_proposals import rerun_entry

    again = rerun_entry(proposal, existing_ids={entry_id}, today=datetime(2026, 10, 21).date(),
                        parent=parent)
    assert again["step"] == 1 and again["id"] != entry_id


class FakeProposals:
    def __init__(self, rows):
        self.rows = {row["id"]: row for row in rows}
        self.queued = []

    async def get(self, *, proposal_id):
        return self.rows.get(proposal_id)

    async def approve(self, *, proposal_id, approved_by):
        row = self.rows.get(proposal_id)
        if row is None or row["status"] != "proposed":
            return None
        row.update(status="approved", approved_by=approved_by)
        return dict(row)

    async def mark_queued(self, *, proposal_id, rerun_entry_id):
        self.rows[proposal_id].update(status="queued", rerun_entry_id=rerun_entry_id)
        self.queued.append(rerun_entry_id)

    async def for_entries(self, *, entry_ids):
        return {row["queue_entry_id"]: row for row in self.rows.values()
                if row["queue_entry_id"] in entry_ids and not row.get("batch_id")}

    async def for_batches(self, *, batch_ids):
        out = {}
        for row in sorted(self.rows.values(), key=lambda r: r.get("proposal_index", 0)):
            if row.get("batch_id") in batch_ids:
                out.setdefault(row["batch_id"], []).append(dict(row))
        return out

    async def decline(self, *, proposal_id, declined_by):
        row = self.rows.get(proposal_id)
        if row is None or row["status"] != "proposed":
            return None
        row.update(status="declined", declined_by=declined_by)
        return dict(row)


class FakeHub:
    async def strategy_names(self, *, candidate_ids):
        return {}


def _client(monkeypatch, tmp_path, proposals):
    async def user():
        return {"id": USER_ID}

    settings = Settings(_env_file=None, database_backend="postgres",
                        database_url="postgresql://test/test",
                        research_orchestrator_queue_path=str(tmp_path / "queue.json"))
    app.dependency_overrides[require_authenticated_user] = user
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "_require_research_results_repository", lambda: None)
    monkeypatch.setattr(main_module, "_research_proposal_repository", lambda s: proposals)
    monkeypatch.setattr(main_module, "_research_hub_repository", lambda s: FakeHub())
    return TestClient(app)


def test_api_profiles_and_start_test_only_append_to_the_queue(tmp_path, monkeypatch):
    try:
        client = _client(monkeypatch, tmp_path, FakeProposals([]))
        profiles = client.get("/v1/research/profiles").json()["profiles"]
        assert {p["key"] for p in profiles} == set(ACTIVE_PROFILES)
        response = client.post("/v1/research/queue", json={"profile": "trend-following", "symbol": "ETH/USD"})
        assert response.status_code == 200, response.text
        assert response.json()["entry"]["step"] == 0
        assert client.post("/v1/research/queue", json={"profile": "trend-following",
                                                       "symbol": "ETH/USD"}).status_code == 409
        assert client.post("/v1/research/queue", json={"profile": "nope",
                                                       "symbol": "ETH/USD"}).status_code == 400
        body = client.get("/v1/research/queue").json()
        jobs = body["jobs"]
        # One validation batch: five block jobs, one batch view.
        assert [(j["profile"], j["status"], j["symbols"], j["block"]) for j in jobs] == [
            ("trend-following", "pending", ["ETH/USD"], block) for block in (5, 4, 3, 2, 1)
        ]
        assert len(body["batches"]) == 1
        assert body["batches"][0]["progress"] == {"done": 0, "total": 5}
        assert body["batches"][0]["proposals"] == []
        assert not (tmp_path / "runs").exists()
    finally:
        app.dependency_overrides.clear()


def test_api_approve_queues_the_next_step_and_refuses_the_last(tmp_path, monkeypatch):
    queue = Queue(tmp_path / "queue.json")
    first = _rejected(queue)
    last = _rejected(queue, step=2)
    p_first, p_last = _proposal(first), _proposal(last)
    proposals = FakeProposals([p_first, p_last])
    try:
        client = _client(monkeypatch, tmp_path, proposals)
        response = client.post(f"/v1/research/proposals/{p_first['id']}/approve")
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "queued"
        rerun = next(e for e in queue.load()["entries"] if e["id"] == body["rerun_entry_id"])
        assert (rerun["step"], rerun["status"]) == (1, "pending")
        assert proposals.rows[p_first["id"]]["status"] == "queued"
        assert client.post(f"/v1/research/proposals/{p_first['id']}/approve").status_code == 409
        assert client.post(f"/v1/research/proposals/{p_last['id']}/approve").status_code == 409
        assert proposals.rows[p_last["id"]]["status"] == "proposed"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_data_check_reads_historical_candles():
    asyncio.run(_exercise_data_check())


async def _exercise_data_check():
    from psycopg import AsyncConnection

    symbol = f"T{uuid4().hex[:6].upper()}/USD"
    start = datetime(2020, 1, 1, tzinfo=timezone.utc)
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.cursor() as cur:
            for day in range(731):
                at = start + timedelta(days=day)
                await cur.execute(
                    """
                    insert into public.historical_candles
                      (exchange, symbol, interval_minutes, open_time,
                       open, high, low, close)
                    values ('kraken', %s, 1440, %s, 1, 1, 1, 1)
                    """,
                    (symbol, at),
                )
        await conn.commit()
    ok = await research_data_check.check_entry_data(
        database_url=DATABASE_URL, exchange="kraken", symbols=[symbol],
        timeframes=[1440], start="2020-01-01", end="2021-12-31",
    )
    assert ok["ok"] is True, ok
    missing = await research_data_check.check_entry_data(
        database_url=DATABASE_URL, exchange="kraken", symbols=[symbol],
        timeframes=[1440, 60], start="2020-01-01", end="2021-12-31",
    )
    assert missing["ok"] is False
    assert missing["missing"] == [f"{symbol} 60m: no_candles"]


def test_api_reset_and_remove_only_change_failed_or_skipped_jobs(tmp_path, monkeypatch):
    queue = Queue(tmp_path / "queue.json")
    legacy = {
        "id": "breakout-trend-v2-1h-v2-2020-2021-btc",
        "strategy_family": "breakout-trend-v2-1h",
        "spec_version": "v2",
        "test_period": {"start": "2020-01-01", "end": "2021-12-31"},
        "symbols": ["BTC/USD"],
        "status": "failed",
        "error": {"step": "validate", "returncode": -15},
    }
    done = _rejected(queue)
    queue.update(lambda payload: payload["entries"].append(legacy))
    try:
        client = _client(monkeypatch, tmp_path, FakeProposals([]))
        jobs = {j["id"]: j for j in client.get("/v1/research/queue").json()["jobs"]}
        assert (jobs[legacy["id"]]["can_reset"], jobs[legacy["id"]]["can_remove"]) == (True, True)
        assert (jobs[done["id"]]["can_reset"], jobs[done["id"]]["can_remove"]) == (False, False)

        reset = client.post(f"/v1/research/queue/{legacy['id']}/reset")
        assert reset.status_code == 200, reset.text
        assert reset.json()["entry"]["status"] == "pending"
        assert reset.json()["entry"]["error"] is None
        assert client.post(f"/v1/research/queue/{legacy['id']}/reset").status_code == 409

        assert client.delete(f"/v1/research/queue/{legacy['id']}").status_code == 200
        assert client.delete(f"/v1/research/queue/{legacy['id']}").status_code == 404
        # A rejected test stays as the record of what was tested.
        assert client.delete(f"/v1/research/queue/{done['id']}").status_code == 409
        assert [e["id"] for e in queue.load()["entries"]] == [done["id"]]
        assert not (tmp_path / "runs").exists()
    finally:
        app.dependency_overrides.clear()


def test_run_continues_when_a_job_is_removed_while_it_waits(tmp_path, monkeypatch):
    first = profile_entry("trend-following", symbol="BTC/USD", existing_ids=set())
    second = profile_entry("trend-following", symbol="ETH/USD", existing_ids={first["id"]})
    queue = _queue(tmp_path, first, second)

    def check(entry, runner):
        if entry["id"] == first["id"]:
            queue.update(lambda payload: payload["entries"].remove(
                next(e for e in payload["entries"] if e["id"] == first["id"])))
        return {"ok": False, "missing": ["x"]}

    monkeypatch.setattr(orchestrator, "data_check_for", check)
    monkeypatch.setattr(orchestrator, "import_approved_proposals", lambda q: [])
    orchestrator.cmd_run(SimpleNamespace(queue=str(queue.path), output_dir=str(tmp_path / "runs"),
                                         limit=None, entry=None))
    entries = queue.load()["entries"]
    assert [(e["id"], e["status"]) for e in entries] == [(second["id"], "skipped_insufficient_data")]


def test_api_run_now_marks_a_pending_job_and_writes_the_request_file(tmp_path, monkeypatch):
    queue = Queue(tmp_path / "queue.json")
    pending = add_profile_test(queue, profile="trend-following", symbol="ETH/USD")
    done = _rejected(queue)
    try:
        client = _client(monkeypatch, tmp_path, FakeProposals([]))
        jobs = {j["id"]: j for j in client.get("/v1/research/queue").json()["jobs"]}
        assert jobs[pending["id"]]["can_run_now"] is True
        assert jobs[pending["id"]]["run_now_requested_at"] is None
        assert jobs[done["id"]]["can_run_now"] is False

        response = client.post(f"/v1/research/queue/{pending['id']}/run-now")
        assert response.status_code == 200, response.text
        requested_at = response.json()["entry"]["run_now_requested_at"]
        assert requested_at
        request = json.loads(queue.run_now_path.read_text())
        assert request == {"entry_id": pending["id"], "requested_at": requested_at}
        # Idempotent while it waits; the job is still pending (nothing ran).
        again = client.post(f"/v1/research/queue/{pending['id']}/run-now")
        assert again.json()["entry"]["run_now_requested_at"] == requested_at
        jobs = {j["id"]: j for j in client.get("/v1/research/queue").json()["jobs"]}
        assert jobs[pending["id"]]["status"] == "pending"
        assert jobs[pending["id"]]["run_now_requested_at"] == requested_at

        assert client.post(f"/v1/research/queue/{done['id']}/run-now").status_code == 409
        assert client.post("/v1/research/queue/nope/run-now").status_code == 404
        assert not (tmp_path / "runs").exists()
    finally:
        app.dependency_overrides.clear()


def test_requested_run_takes_only_the_requested_jobs(tmp_path, monkeypatch):
    first = profile_entry("trend-following", symbol="BTC/USD", existing_ids=set())
    second = profile_entry("trend-following", symbol="ETH/USD", existing_ids={first["id"]})
    queue = _queue(tmp_path, first, {**second, "run_now_requested_at": "2026-10-21T12:00:00+00:00"})
    seen = []

    def check(entry, runner):
        seen.append(entry["id"])
        return {"ok": False, "missing": ["x"]}

    monkeypatch.setattr(orchestrator, "data_check_for", check)
    monkeypatch.setattr(orchestrator, "import_approved_proposals", lambda q: [])
    orchestrator.cmd_run(SimpleNamespace(queue=str(queue.path), output_dir=str(tmp_path / "runs"),
                                         limit=None, entry=None, requested=True))
    entries = {e["id"]: e for e in queue.load()["entries"]}
    assert seen == [second["id"]]
    assert entries[first["id"]]["status"] == "pending"
    assert entries[second["id"]]["status"] == "skipped_insufficient_data"


def test_job_result_explains_money_and_return() -> None:
    from app.services.research_hub_queue import job_result

    result = job_result(
        {
            "result": {
                "window_capital_usd": "100",
                "window_test_days": 90,
                "per_symbol": {
                    "BTC/USD": {
                        "window_count": 6,
                        "trade_count": 15,
                        "net_pnl_usd": 0.41707689,
                        "fees_and_slippage_usd": 4.5,
                        "compound_return_pct": 0.40204225679030037,
                        "win_rate_pct": 53.333333333333336,
                        "max_window_drawdown_pct": 1.71429241,
                    }
                },
            }
        }
    )

    assert result["trade_count"] == 15
    assert result["net_pnl_usd"] == "0.41707689"
    assert result["return_pct"].startswith("0.40204")
    assert result["win_rate_pct"].startswith("53.33")
    assert result["max_drawdown_pct"] == "1.71429241"
    assert result["fees_and_slippage_usd"] == "4.5"
    assert result["window_count"] == 6
    assert result["window_capital_usd"] == "100"
    assert result["window_test_days"] == 90


def test_job_result_for_older_and_multi_symbol_results() -> None:
    from app.services.research_hub_queue import job_result
    from app.services.research_test_profiles import RESEARCH_WINDOW_CAPITAL_USD

    older = job_result(
        {"result": {"per_symbol": {"BTC/USD": {"trade_count": 3, "net_pnl_usd": -1}}}}
    )
    multi = job_result(
        {
            "result": {
                "per_symbol": {
                    "BTC/USD": {"trade_count": 2, "compound_return_pct": 1, "window_count": 4},
                    "ETH/USD": {"trade_count": 1, "compound_return_pct": -2, "window_count": 4},
                }
            }
        }
    )

    # Validation has always used the same window capital; days are not guessed.
    assert older["window_capital_usd"] == format(RESEARCH_WINDOW_CAPITAL_USD, "f") == "100"
    assert older["window_test_days"] is None
    assert older["return_pct"] is None and older["fees_and_slippage_usd"] is None
    assert older["window_count"] is None
    # Several symbols: no misleading combined return; per symbol instead.
    assert multi["return_pct"] is None and multi["win_rate_pct"] is None
    assert multi["trade_count"] == 3 and multi["window_count"] == 8
    assert set(multi["per_symbol"]) == {"BTC/USD", "ETH/USD"}
    assert job_result({"result": None}) is None
