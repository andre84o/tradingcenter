"""Research Hub → full candidate validation → Challenger (2026-10-24)."""
import json
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services.full_candidate_validation import (
    KIND,
    candidate_batches,
    full_validation_entry,
    full_validation_refusals,
)
from app.services.research_queue import Queue

CANDIDATE = "40c5ec76-b90f-5758-8f23-d1b8491ccbd5"
OWNER = {"id": "11111111-1111-4111-8111-111111111111", "email": "owner@example.com"}
OTHER = {"id": "22222222-2222-4222-8222-222222222222", "email": "someone@example.com"}


def _batch(symbol, classification="passed", generation=0, state="completed", candidate=CANDIDATE):
    return {
        "batch_id": f"mf-{symbol[:3].lower()}-g{generation}", "candidate_id": candidate,
        "generation": generation, "symbol": symbol, "state": state,
        "strategy_family": "multi-factor-trend-a-4h", "spec_version": "multi-factor-trend-candidates-v2",
        "parameter_overrides": {},
        "development": {"evidence": {"classification": classification}},
    }


def _candidate(**changes):
    row = {"id": UUID(CANDIDATE), "status": "draft", "origin_type": "manual",
           "strategy_type": "research_rule_spec_v1", "genome": {"x": 1},
           "validation_summary": {}, "updated_at": "2026-10-24T20:00:00+00:00"}
    row.update(changes)
    return row


PASSED = [_batch("BTC/USD"), _batch("ETH/USD")]


def test_offered_only_when_btc_and_eth_both_passed_in_the_newest_generation():
    ok = (True, [])
    assert full_validation_refusals(candidate=_candidate(), batches=PASSED, entries=[], paper_compatibility=ok) == []
    assert full_validation_refusals(
        candidate=_candidate(), batches=[_batch("BTC/USD")], entries=[], paper_compatibility=ok
    ) == ["eth_usd_not_tested"]
    assert full_validation_refusals(
        candidate=_candidate(), batches=[_batch("BTC/USD"), _batch("ETH/USD", "insufficient_trades")],
        entries=[], paper_compatibility=ok,
    ) == ["eth_usd_insufficient_trades"]
    assert full_validation_refusals(
        candidate=_candidate(), batches=[_batch("BTC/USD", state="running"), _batch("ETH/USD")],
        entries=[], paper_compatibility=ok,
    ) == ["btc_usd_test_not_finished"]
    # The newest generation decides; an older passing one does not count.
    summaries = PASSED + [_batch("BTC/USD", "failed", 1), _batch("ETH/USD", "passed", 1)]
    assert [b["generation"] for b in candidate_batches(summaries, CANDIDATE)] == [1, 1]


def test_refused_up_front_when_paper_cannot_run_it_or_it_is_already_promoted():
    refusals = full_validation_refusals(
        candidate=_candidate(), batches=PASSED, entries=[],
        paper_compatibility=(False, ["research_exit_policy_not_paper_supported:breakeven"]),
    )
    assert refusals == ["paper_incompatible:research_exit_policy_not_paper_supported:breakeven"]
    assert full_validation_refusals(candidate=_candidate(status="challenger"), batches=PASSED,
                                    entries=[], paper_compatibility=(True, [])) == ["already_challenger"]
    assert "already_validated" in full_validation_refusals(
        candidate=_candidate(status="validated"), batches=PASSED, entries=[], paper_compatibility=(True, []))
    active = [{"kind": KIND, "candidate_id": CANDIDATE, "status": "pending", "id": "x"}]
    assert full_validation_refusals(candidate=_candidate(), batches=PASSED, entries=active,
                                    paper_compatibility=(True, [])) == ["full_validation_already_queued"]
    assert full_validation_refusals(candidate=None, batches=PASSED, entries=[],
                                    paper_compatibility=None) == ["candidate_not_found"]


@pytest.mark.parametrize("status", ["completed", "rejected"])
def test_a_tested_version_gets_one_full_validation(status):
    """2026-10-29: the autopilot re-queued a rejected full validation of the
    same version every few hours; the verdict would be the same."""
    ok = (True, [])
    done = [{"kind": KIND, "candidate_id": CANDIDATE, "status": status, "id": "fv",
             "source_batch_ids": sorted(b["batch_id"] for b in PASSED)}]
    assert full_validation_refusals(candidate=_candidate(), batches=PASSED, entries=done,
                                    paper_compatibility=ok) == ["full_validation_already_ran"]
    # A later generation (other batches) may take the path again.
    later = [_batch("BTC/USD", generation=1), _batch("ETH/USD", generation=1)]
    assert full_validation_refusals(candidate=_candidate(), batches=later, entries=done,
                                    paper_compatibility=ok) == []
    # A technical failure gave no verdict and does not block a new run.
    failed = [{**done[0], "status": "failed"}]
    assert full_validation_refusals(candidate=_candidate(), batches=PASSED, entries=failed,
                                    paper_compatibility=ok) == []


def test_the_entry_is_the_tested_version_on_both_symbols_over_the_whole_period():
    entry = full_validation_entry(
        candidate_id=CANDIDATE, batches=PASSED, existing_ids=set(),
        start="2019-01-01", end="2026-07-01", requested_by="owner@example.com", now="t",
    )
    assert entry["kind"] == KIND and entry["candidate_id"] == CANDIDATE
    assert entry["symbols"] == ["BTC/USD", "ETH/USD"]
    assert entry["test_period"] == {"start": "2019-01-01", "end": "2026-07-01"}
    assert entry["parameter_overrides"] is None
    # Decision A: the holdout years are in the period, labelled as already seen.
    assert entry["validation_context"]["holdout_independent"] is False
    again = full_validation_entry(
        candidate_id=CANDIDATE, batches=PASSED, existing_ids={entry["id"]},
        start="2019-01-01", end="2026-07-01", requested_by="x", now="t",
    )
    assert again["id"] != entry["id"]


@pytest.fixture
def api(tmp_path, monkeypatch):
    queue = Queue(tmp_path / "queue.json")
    settings = SimpleNamespace(
        challenger_approver_email_list=["owner@example.com"], database_url="postgresql://x",
        research_validation_start_date="2019-01-01", research_validation_end_date="2026-07-01",
    )
    state = SimpleNamespace(candidate=_candidate(), summaries=list(PASSED), user=OWNER)
    monkeypatch.setattr(main_module, "get_settings", lambda: settings)
    monkeypatch.setattr(main_module, "_research_queue", lambda _settings: queue)
    monkeypatch.setattr(main_module, "batch_entries", lambda payload: {s["batch_id"]: [s] for s in state.summaries})
    monkeypatch.setattr(main_module, "batch_summary", lambda entries: entries[0])

    async def candidate_row(_settings, _id):
        return state.candidate

    monkeypatch.setattr(main_module, "_strategy_candidate_row", candidate_row)
    monkeypatch.setattr("app.services.paper_activation.paper_runtime_compatibility",
                        lambda **_: (True, []))
    app.dependency_overrides[require_authenticated_user] = lambda: state.user
    yield SimpleNamespace(client=TestClient(app), queue=queue, state=state)
    app.dependency_overrides.clear()


def test_api_queues_a_full_validation_and_never_runs_it(api, monkeypatch):
    monkeypatch.setattr("subprocess.run", lambda *a, **k: pytest.fail("the API never runs a test"))
    response = api.client.post(f"/v1/research/strategies/{CANDIDATE}/full-validation")
    assert response.status_code == 200, response.text
    [entry] = api.queue.load()["entries"]
    assert entry["kind"] == KIND and entry["status"] == "pending"
    assert entry["requested_by"] == "owner@example.com"
    # A second request while it waits is refused with the reason.
    again = api.client.post(f"/v1/research/strategies/{CANDIDATE}/full-validation")
    assert again.status_code == 409
    assert "full_validation_already_queued" in json.dumps(again.json())


def test_api_refuses_others_and_strategies_that_did_not_pass(api):
    api.state.user = OTHER
    assert api.client.post(f"/v1/research/strategies/{CANDIDATE}/full-validation").status_code == 403
    api.state.user = OWNER
    api.state.summaries = [_batch("BTC/USD"), _batch("ETH/USD", "failed")]
    response = api.client.post(f"/v1/research/strategies/{CANDIDATE}/full-validation")
    assert response.status_code == 409
    assert response.json()["detail"]["refusals"] == ["eth_usd_failed"]
    assert api.queue.load()["entries"] == []


def test_promotion_needs_the_owner_and_the_previewed_evidence(api, monkeypatch):
    calls = []

    class Service:
        def __init__(self, **_):
            pass

        async def plan(self, *, candidate_id):
            return {"allowed": True, "refusals": [], "qualifying_symbols": ["BTC/USD", "ETH/USD"]}

        async def promote(self, **kwargs):
            calls.append(kwargs)
            return {"challenger_id": "c1"}

    monkeypatch.setattr("app.services.operator_manual_challenger.PostgresOperatorManualChallengerService", Service)
    preview = api.client.get(f"/v1/research/strategies/{CANDIDATE}/challenger-preview").json()
    assert preview["allowed"] is True and preview["can_promote"] is True
    body = {"motivation": "Klarar BTC och ETH i Research Hub och full validering.",
            "evidence_fingerprint": preview["evidence_fingerprint"]}
    api.state.user = OTHER
    assert api.client.post(f"/v1/research/strategies/{CANDIDATE}/promote-challenger", json=body).status_code == 403
    api.state.user = OWNER
    # The candidate changed after the preview: refused, nothing promoted.
    api.state.candidate = _candidate(updated_at="2026-10-24T21:00:00+00:00")
    assert api.client.post(f"/v1/research/strategies/{CANDIDATE}/promote-challenger", json=body).status_code == 409
    assert calls == []
    api.state.candidate = _candidate()
    response = api.client.post(f"/v1/research/strategies/{CANDIDATE}/promote-challenger", json=body)
    assert response.status_code == 200, response.text
    assert calls[0]["operator_approved"] is True and calls[0]["operator_id"] == "owner@example.com"


def test_the_queue_api_exposes_a_full_validation_job(tmp_path):
    # The Research Hub shows "queued" on the test popup from these fields.
    from app.services.research_hub_queue import add_full_validation, queue_jobs

    queue = Queue(tmp_path / "queue.json")
    entry = full_validation_entry(
        candidate_id=CANDIDATE, batches=PASSED, existing_ids=set(),
        start="2019-01-01", end="2026-07-01", requested_by="owner@example.com", now="t",
    )
    add_full_validation(queue, entry)
    [job] = queue_jobs(queue.load())
    assert job["kind"] == KIND and job["candidate_id"] == CANDIDATE and job["status"] == "pending"
