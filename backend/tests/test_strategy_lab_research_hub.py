"""Built Strategy Lab strategies in the Research Hub and the Test-Robot:
dynamic profiles, the lab runner, next-step tests and the API."""

import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.config import Settings
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services.research_hub_queue import (
    HubQueueConflict,
    add_next_step,
    add_profile_test,
    queue_jobs,
)
from app.services.research_queue import Queue, QueueError, validate_entry
from app.services.research_test_profiles import (
    ResearchProfileError,
    describe_profiles,
    lab_poll_seconds,
    parse_lab_profile_key,
    profile_entry,
)
from app.services.strategy_lab import classify_origin, research_hub_profile_for
from app.services.strategy_lab_proposals import approve_and_build, lab_profiles_from
from tests.strategy_lab_fakes import FakeCandidateRepository, FakeLabRepository, stored_proposal

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


orchestrator = _load("run_research_orchestrator_lab", SCRIPTS / "run_research_orchestrator.py")
lab_runner = _load("run_strategy_lab_candidates_test", SCRIPTS / "run_strategy_lab_candidates.py")
USER = {"id": "11111111-1111-4111-8111-111111111111", "email": "operator@example.com"}


def built_lab(timeframes=(5,), symbols=("BTC/USD", "ETH/USD")):
    proposal = stored_proposal(timeframes=list(timeframes), symbols=list(symbols))
    repo, candidates = FakeLabRepository([proposal]), FakeCandidateRepository()
    row = asyncio.run(approve_and_build(repository=repo, candidate_repository=candidates,
                                        proposal_id=proposal["id"], user=USER))
    return row, repo, candidates


def test_lab_profile_keys_encode_family_spec_and_cadence():
    parsed = parse_lab_profile_key("strategy-lab-3f2a9c1e0000-v1-4h")
    assert parsed == {"strategy_family": "strategy-lab-3f2a9c1e0000", "spec_version": "v1-4h",
                      "timeframe_minutes": 240, "intelligence_poll_seconds": 3600}
    assert [lab_poll_seconds(t) for t in (5, 15, 30, 60, 1440)] == [900, 900, 1800, 3600, 3600]
    for bad in ("strategy-lab-xyz-v1-5m", "strategy-lab-3f2a9c1e0000-v1-60m", "strategy-lab-3f2a9c1e0000-1h"):
        with pytest.raises(ResearchProfileError):
            parse_lab_profile_key(bad)


def test_a_built_strategy_is_a_research_hub_profile_without_hand_written_code():
    row, _, _ = built_lab()
    profiles = lab_profiles_from([row])
    described = describe_profiles(profiles)
    lab = [p for p in described if p["source"] == "strategy_lab"]
    assert len(lab) == 1 and lab[0]["timeframe"] == "5m" and lab[0]["steps"][-1]["holdout"] is True
    assert lab[0]["strategy_lab_proposal_id"] == str(row["id"])
    # The Research Hub shows when it was built; a fixed profile when it was
    # added to the code (its first commit).
    assert lab[0]["built_at"] == row["build"]["built_at"]
    fixed = [p for p in described if p["source"] == "profile"]
    assert fixed and all(p["built_at"] for p in fixed)


def test_lab_queue_entries_are_validated_and_cannot_be_tampered(tmp_path):
    row, _, _ = built_lab()
    profiles = lab_profiles_from([row])
    key = next(iter(profiles))
    queue = Queue(tmp_path / "queue.json")
    entry = add_profile_test(queue, profile=key, symbol="BTC/USD", lab_profiles=profiles)
    assert entry["step"] == 0 and entry["intelligence_poll_seconds"] == 900
    assert entry["strategy_lab_proposal_id"] == str(row["id"])
    with pytest.raises(HubQueueConflict):
        add_profile_test(queue, profile=key, symbol="BTC/USD", lab_profiles=profiles)
    with pytest.raises(ResearchProfileError):
        add_profile_test(queue, profile=key, symbol="BTC/USD", lab_profiles={})
    with pytest.raises(ResearchProfileError):
        add_profile_test(queue, profile=key, symbol="XRP/USD", lab_profiles=profiles)
    for change in ({"spec_version": "v2-5m"}, {"intelligence_poll_seconds": 60},
                   {"test_period": {"start": "2024-01-01", "end": "2026-06-30"}}):
        with pytest.raises(QueueError):
            validate_entry({**entry, **change})


def test_next_step_tests_the_unchanged_spec_once_and_stops_at_the_holdout(tmp_path):
    row, _, _ = built_lab()
    profiles = lab_profiles_from([row])
    key = next(iter(profiles))
    queue = Queue(tmp_path / "queue.json")
    # A new test is a validation batch: its blocks run by themselves, so a
    # block has no "next step".
    batch = add_profile_test(queue, profile=key, symbol="BTC/USD", lab_profiles=profiles)
    queue.update_entry(batch["id"], {"status": "rejected", "result": {"per_symbol": {}}})
    assert {j["id"]: j for j in queue_jobs(queue.load())}[batch["id"]]["can_run_next_step"] is False
    with pytest.raises(HubQueueConflict):
        add_next_step(queue, batch["id"])
    # The legacy step flow stays valid for entries queued before Validation v2.
    first = profile_entry(key, symbol="BTC/USD", existing_ids=set(), lab_profiles=profiles)
    queue.update(lambda payload: payload.update(entries=[first]))
    with pytest.raises(HubQueueConflict):
        add_next_step(queue, first["id"])  # still pending
    queue.update_entry(first["id"], {"status": "rejected", "result": {"per_symbol": {}}})
    jobs = {j["id"]: j for j in queue_jobs(queue.load())}
    assert jobs[first["id"]]["can_run_next_step"] is True
    second = add_next_step(queue, first["id"])
    assert second["step"] == 1 and second["parent_id"] == first["id"] and "parameter_overrides" not in second
    with pytest.raises(HubQueueConflict):
        add_next_step(queue, first["id"])
    queue.update_entry(second["id"], {"status": "completed", "result": {"per_symbol": {}}})
    third = add_next_step(queue, second["id"])
    queue.update_entry(third["id"], {"status": "completed", "result": {"per_symbol": {}}})
    jobs = {j["id"]: j for j in queue_jobs(queue.load())}
    assert jobs[third["id"]]["holdout"] is True and jobs[third["id"]]["can_run_next_step"] is False
    assert jobs[first["id"]]["source"] == "strategy_lab"
    with pytest.raises(HubQueueConflict):
        add_next_step(queue, third["id"])


def test_next_step_is_only_for_strategy_lab_tests(tmp_path):
    queue = Queue(tmp_path / "queue.json")
    entry = add_profile_test(queue, profile="trend-following", symbol="BTC/USD")
    queue.update_entry(entry["id"], {"status": "rejected"})
    with pytest.raises(HubQueueConflict):
        add_next_step(queue, entry["id"])


def _db_rows(candidates):
    def fetch(family, spec):
        return [
            {**row, "strategy_type": "research_rule_spec_v1", "hypothesis": {}}
            for row in candidates.rows.values()
            if row["lineage"] == family and row["evidence"]["design_version"].endswith(spec)
        ]
    return fetch


def test_the_robot_runs_a_lab_strategy_with_its_own_rules(monkeypatch, tmp_path):
    row, _, candidates = built_lab(timeframes=(5, 60))
    fetch = _db_rows(candidates)
    module = orchestrator._runner_module(orchestrator.LAB_RUNNER)
    monkeypatch.setattr(module, "load_candidates",
                        lambda family, spec: lab_runner.load_candidates(family, spec, fetch=fetch))
    built = row["build"]["candidates"][1]
    family = row["build"]["lineage"]
    runner = orchestrator.resolve_runner(family, built["spec_version"])
    assert runner["script"] == "run_strategy_lab_candidates.py"
    assert runner["candidate_id"] == built["candidate_id"]
    assert runner["signal_interval_minutes"] == 60
    profiles = lab_profiles_from([row])
    entry = profile_entry(built["profile_key"], symbol="ETH/USD", existing_ids=set(), lab_profiles=profiles)
    monkeypatch.setattr(orchestrator, "check_lab_symbols", lambda entry: None)
    orchestrator.check_profile_timeframe(entry, runner)
    env = orchestrator.entry_environment(entry, runner, base={})
    assert env["INTELLIGENCE_POLL_SECONDS"] == "3600" and env["MARKET_DATA_SYMBOLS"] == "ETH/USD"
    commands = dict(orchestrator.step_commands(entry, runner, tmp_path))
    assert commands["validate"][2:7] == ["validate", "--family", family, "--spec", "v1-1h"]
    genome = orchestrator._candidate_genome(entry, runner)
    assert genome["rule_spec"]["entry_rules"][0]["timeframe_minutes"] == 60
    # An approved AI parameter change runs as a derived candidate.
    derived = orchestrator.resolve_runner(family, built["spec_version"], {"atr_stop_multiple": "2.5"})
    assert derived["candidate_id"] != runner["candidate_id"]


def test_a_higher_timeframe_filter_first_does_not_change_the_signal_timeframe(monkeypatch):
    # The VWAP-long case (2026-10-24): the spec lists its 4h trend filter
    # before the 1h signal rule, and the compiler keeps that order.
    genome = {"rule_spec": {
        "entry_rules": [
            {"timeframe_minutes": 240, "feature": "trend_direction", "operator": "eq", "value": "uptrend"},
            {"timeframe_minutes": 60, "feature": "lab_close_price_gt_vwap_20", "operator": "eq", "value": True},
            {"timeframe_minutes": 240, "feature": "ema_200_warmup_complete", "operator": "eq", "value": True},
        ],
        "exit_rules": [
            {"timeframe_minutes": 60, "feature": "lab_close_price_lt_vwap_20", "operator": "eq", "value": True},
        ],
    }}
    candidate = {"id": "c1", "label": "VWAP", "fingerprint": "f", "genome": genome}
    monkeypatch.setattr(orchestrator, "_lab_candidates", lambda family, spec: [candidate])
    runner = orchestrator._resolve_lab_runner("strategy-lab-1b5d280bb6b2", "v1-1h", None)
    assert runner["signal_interval_minutes"] == 60
    monkeypatch.setattr(orchestrator, "check_lab_symbols", lambda entry: None)
    entry = {"id": "e1", "profile": "strategy-lab-1b5d280bb6b2-v1-1h"}
    orchestrator.check_profile_timeframe(entry, runner)


def test_the_lab_runner_fails_closed():
    with pytest.raises(lab_runner.StrategyLabCandidateMissing):
        lab_runner.load_candidates("breakout-trend-v2-1h", "v1-5m", fetch=lambda f, s: [])
    with pytest.raises(lab_runner.StrategyLabCandidateMissing):
        lab_runner.load_candidates("strategy-lab-3f2a9c1e0000", "v1-5m", fetch=lambda f, s: [])
    foreign = {"id": "11111111-1111-4111-8111-111111111111", "evidence": {"origin": "system_hypothesis"}}
    with pytest.raises(lab_runner.StrategyLabCandidateMissing):
        lab_runner.load_candidates("strategy-lab-3f2a9c1e0000", "v1-5m", fetch=lambda f, s: [foreign])
    with pytest.raises(QueueError):
        orchestrator._resolve_lab_runner("strategy-lab-3f2a9c1e0000", "v1-5m", None)


def test_outcome_records_the_cost_assumptions(tmp_path):
    import json

    runner = {"candidate_id": "c1", "label": "A", "script": "s", "spec_version": "x", "signal_interval_minutes": 5}
    for name, payload in (
        ("validate", {"validated": [{"id": "c1", "status": "rejected"}]}),
        ("report", {"candidates": [{"evidence_level": {"evidence_level": "REJECTED"}, "per_symbol": {}}]}),
        ("persist", {"persisted": []}),
        ("diagnose", {}),
    ):
        (tmp_path / f"{name}.json").write_text(json.dumps(payload))
    entry = {"id": "e", "strategy_family": "f", "spec_version": "v1", "symbols": ["BTC/USD"],
             "test_period": {"start": "2020-01-01", "end": "2021-12-31"}}
    costs = {"fee_bps_per_side": 10.0, "slippage_bps_per_side": 5.0}
    changes = orchestrator.outcome_from_outputs(entry, runner, tmp_path, costs=costs)
    assert changes["result"]["costs"] == costs


def test_requested_runs_skip_strategy_lab_maintenance(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(orchestrator, "strategy_lab_maintenance", lambda queue, **kw: calls.append(1))
    monkeypatch.setattr(orchestrator, "import_approved_proposals", lambda q: [])
    queue = Queue(tmp_path / "queue.json")
    args = SimpleNamespace(queue=str(queue.path), output_dir=str(tmp_path / "runs"), limit=None, entry=None)
    orchestrator.cmd_run(SimpleNamespace(**vars(args), requested=True))
    assert calls == []
    orchestrator.cmd_run(args)
    assert calls == [1]


def test_strategy_lab_origin_and_hub_link():
    row, _, candidates = built_lab()
    candidate = next(iter(candidates.rows.values()))
    candidate = {**candidate, "origin_type": "manual", "strategy_type": "research_rule_spec_v1", "hypothesis": {}}
    origin = classify_origin(candidate)
    assert (origin["creator"], origin["creator_detail"], origin["approved_by"]) == ("ai", "strategy_lab_discovery", "operator")
    assert origin["source"]["strategy_lab_proposal_id"] == str(row["id"])
    link = research_hub_profile_for(candidate)
    assert link["key"] == row["build"]["candidates"][0]["profile_key"] and link["exact"] is True


# --- API --------------------------------------------------------------------


def _client(monkeypatch, tmp_path, repo, *, approvers="operator@example.com", user=USER):
    async def current_user():
        return user

    settings = Settings(_env_file=None, database_backend="postgres", database_url="postgresql://test/test",
                        research_orchestrator_queue_path=str(tmp_path / "queue.json"),
                        strategy_lab_approver_emails=approvers)
    app.dependency_overrides[require_authenticated_user] = current_user
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "_strategy_lab_repository", lambda s: repo)
    monkeypatch.setattr(main_module, "_strategy_lab_builder", lambda s: {
        "candidate_repository": FakeCandidateRepository(), "capability_center": None, "data_check": None})
    return TestClient(app)


def test_api_approval_needs_a_configured_operator(monkeypatch, tmp_path):
    proposal = stored_proposal()
    repo = FakeLabRepository([proposal])
    try:
        client = _client(monkeypatch, tmp_path, repo, approvers="")
        assert client.post(f"/v1/strategy-lab/proposals/{proposal['id']}/approve").status_code == 403
        client = _client(monkeypatch, tmp_path, repo, user={"id": USER["id"], "email": "intruder@example.com"})
        assert client.post(f"/v1/strategy-lab/proposals/{proposal['id']}/approve").status_code == 403
        listing = client.get("/v1/strategy-lab/proposals").json()
        assert listing["can_decide"] is False and listing["proposals"][0]["can_approve"] is False
        assert repo.rows[proposal["id"]]["status"] == "proposed"
    finally:
        app.dependency_overrides.clear()


def test_api_approve_build_test_in_research_hub(monkeypatch, tmp_path):
    proposal = stored_proposal(symbols=["BTC/USD"])
    repo = FakeLabRepository([proposal])
    try:
        client = _client(monkeypatch, tmp_path, repo)
        listing = client.get("/v1/strategy-lab/proposals").json()
        assert listing["discovery"]["enabled"] is False
        assert listing["proposals"][0]["can_approve"] is True
        response = client.post(f"/v1/strategy-lab/proposals/{proposal['id']}/approve")
        assert response.status_code == 200, response.text
        built = response.json()
        assert built["status"] == "ready_for_test" and built["hypothesis_only"] is True
        again = client.post(f"/v1/strategy-lab/proposals/{proposal['id']}/approve")
        assert again.status_code == 200 and again.json()["status"] == "ready_for_test"
        key = built["build"]["candidates"][0]["profile_key"]
        profiles = client.get("/v1/research/profiles").json()
        assert key in {p["key"] for p in profiles["profiles"]}
        started = client.post("/v1/research/queue", json={"profile": key, "symbol": "BTC/USD"})
        assert started.status_code == 200, started.text
        # A BTC-only proposal is tested on ETH/USD too (lab_profile); a
        # symbol outside BTC/ETH and the proposal is still refused.
        assert client.post("/v1/research/queue", json={"profile": key, "symbol": "ETH/USD"}).status_code == 200
        assert client.post("/v1/research/queue", json={"profile": key, "symbol": "XRP/USD"}).status_code == 400
        jobs = client.get("/v1/research/queue").json()["jobs"]
        assert jobs[0]["source"] == "strategy_lab" and jobs[0]["status"] == "pending"
        # Nothing ran: approval and "Run Test" only build and queue.
        assert not (tmp_path / "runs").exists()
        listing = client.get("/v1/strategy-lab/proposals").json()
        assert listing["proposals"][0]["tests"]["tests"][0]["status"] == "pending"
        detail = client.get(f"/v1/strategy-lab/proposals/{proposal['id']}").json()
        assert [e["event_type"] for e in detail["events"]] == ["approved", "build_started", "built"]
        entry_id = started.json()["entry"]["id"]
        assert client.post(f"/v1/research/queue/{entry_id}/next-step").status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_api_reject_and_unknown(monkeypatch, tmp_path):
    proposal = stored_proposal()
    repo = FakeLabRepository([proposal])
    try:
        client = _client(monkeypatch, tmp_path, repo)
        response = client.post(f"/v1/strategy-lab/proposals/{proposal['id']}/reject", json={"reason": "nej"})
        assert response.status_code == 200 and response.json()["status"] == "rejected"
        assert client.post(f"/v1/strategy-lab/proposals/{proposal['id']}/approve").status_code == 409
        missing = "00000000-0000-4000-8000-000000000000"
        assert client.post(f"/v1/strategy-lab/proposals/{missing}/reject", json={}).status_code == 404
        assert client.get(f"/v1/strategy-lab/proposals/{missing}").status_code == 404
        assert client.post(f"/v1/strategy-lab/proposals/{proposal['id']}/retry-build").status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_api_needs_postgres(monkeypatch, tmp_path):
    async def current_user():
        return USER

    settings = Settings(_env_file=None, research_orchestrator_queue_path=str(tmp_path / "q.json"))
    app.dependency_overrides[require_authenticated_user] = current_user
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    try:
        assert TestClient(app).get("/v1/strategy-lab/proposals").status_code == 503
    finally:
        app.dependency_overrides.clear()


def test_an_approved_ai_parameter_proposal_reruns_a_lab_test_on_the_next_step(tmp_path):
    from datetime import date

    from app.services.research_ai_proposals import rerun_entry

    row, _, _ = built_lab()
    profiles = lab_profiles_from([row])
    key = next(iter(profiles))
    queue = Queue(tmp_path / "queue.json")
    parent = add_profile_test(queue, profile=key, symbol="BTC/USD", lab_profiles=profiles)
    proposal = {"id": "p-1", "queue_entry_id": parent["id"], "parameter": "atr_stop_multiple",
                "proposed_value": "2.5", "base_parameter_overrides": {}}
    entry = rerun_entry(proposal, existing_ids={parent["id"]}, today=date(2026, 10, 21), parent=parent)
    assert entry["step"] == 1 and entry["profile"] == key
    assert entry["parameter_overrides"] == {"atr_stop_multiple": "2.5"}
    assert entry["strategy_lab_proposal_id"] == str(row["id"])
    validate_entry(entry)


def test_the_robot_allows_btc_and_eth_on_a_lab_entry_but_no_other_symbol(monkeypatch):
    import app.config as config_module
    import app.services.strategy_lab_proposals as proposals_module

    monkeypatch.setattr(
        config_module, "get_settings",
        lambda: SimpleNamespace(database_backend="postgres", database_url="postgresql://test"),
    )

    class Repo:
        def __init__(self, **_kwargs):
            pass

        async def get(self, *, proposal_id):
            return {"id": proposal_id, "status": "ready_for_test", "symbols": ["BTC/USD"]}

    monkeypatch.setattr(proposals_module, "PostgresStrategyLabRepository", Repo)
    for symbol in ("BTC/USD", "ETH/USD"):
        orchestrator.check_lab_symbols({"id": "e", "strategy_lab_proposal_id": "p", "symbols": [symbol]})
    with pytest.raises(QueueError, match="XRP/USD not in the Strategy Lab proposal"):
        orchestrator.check_lab_symbols({"id": "e", "strategy_lab_proposal_id": "p", "symbols": ["XRP/USD"]})
