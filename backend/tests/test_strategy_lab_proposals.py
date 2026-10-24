"""Strategy Lab approval, rejection and the idempotent automatic builder."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.services.research_test_profiles import parse_lab_profile_key
from app.services.strategy_lab_proposals import (
    StrategyLabConflict,
    approve_and_build,
    approve_code_work,
    approver_allowed,
    build_proposal,
    code_prompt,
    estimate_code_cost_usd,
    lab_profiles_from,
    lab_test_results,
    proposal_view,
    reject,
)
from tests.strategy_lab_fakes import FakeCandidateRepository, FakeLabRepository, stored_proposal

USER = {"id": "11111111-1111-4111-8111-111111111111", "email": "operator@example.com"}


def run(coro):
    return asyncio.run(coro)


async def coverage(symbols, timeframes):
    return {str(tf): {"testable": [s for s in symbols if s == "BTC/USD"], "missing": ["ETH/USD 5m"]}
            for tf in timeframes}


def test_only_configured_operators_may_decide():
    assert approver_allowed(USER, ["Operator@Example.com"]) is True
    assert approver_allowed(USER, []) is False  # fail closed
    assert approver_allowed({"email": "someone@else.se"}, ["operator@example.com"]) is False
    assert approver_allowed({}, ["operator@example.com"]) is False


def test_approve_builds_a_versioned_research_strategy():
    proposal = stored_proposal(timeframes=[5, 15], symbols=["BTC/USD"])
    repo, candidates = FakeLabRepository([proposal]), FakeCandidateRepository()
    built = run(approve_and_build(repository=repo, candidate_repository=candidates,
                                  proposal_id=proposal["id"], user=USER, data_check=coverage))
    assert built["status"] == "ready_for_test"
    assert built["decided_by_email"] == USER["email"]
    build = built["build"]
    assert build["research_only"] is True and build["paper_authority"] is False
    assert [c["spec_version"] for c in build["candidates"]] == ["v1-5m", "v1-15m"]
    for item in build["candidates"]:
        parsed = parse_lab_profile_key(item["profile_key"])
        assert parsed["strategy_family"] == build["lineage"]
        assert item["testable_symbols"] == ["BTC/USD"]
    events = [e["event_type"] for e in run(repo.events(proposal_id=proposal["id"]))]
    assert events == ["approved", "build_started", "built"]


def test_repeated_clicks_never_build_twice():
    proposal = stored_proposal()
    repo, candidates = FakeLabRepository([proposal]), FakeCandidateRepository()
    first = run(approve_and_build(repository=repo, candidate_repository=candidates,
                                  proposal_id=proposal["id"], user=USER))
    again = run(approve_and_build(repository=repo, candidate_repository=candidates,
                                  proposal_id=proposal["id"], user=USER))
    assert first["status"] == again["status"] == "ready_for_test"
    assert candidates.calls == 1
    assert [e["event_type"] for e in repo.events_log].count("built") == 1


def test_concurrent_approvals_build_once():
    proposal = stored_proposal()
    repo, candidates = FakeLabRepository([proposal]), FakeCandidateRepository()

    async def both():
        return await asyncio.gather(*[
            approve_and_build(repository=repo, candidate_repository=candidates,
                              proposal_id=proposal["id"], user=USER)
            for _ in range(2)
        ], return_exceptions=True)

    results = run(both())
    assert all(not isinstance(r, Exception) for r in results)
    assert [e["event_type"] for e in repo.events_log].count("approved") == 1
    assert len(candidates.rows) == 1


def test_a_build_in_progress_is_not_taken_over_until_stale():
    proposal = stored_proposal()
    proposal.update(status="building", build_started_at=datetime.now(timezone.utc), decided_at=datetime.now(timezone.utc))
    repo, candidates = FakeLabRepository([proposal]), FakeCandidateRepository()
    current = run(build_proposal(repository=repo, candidate_repository=candidates,
                                 proposal_id=proposal["id"], actor="research-orchestrator"))
    assert current["status"] == "building" and candidates.calls == 0
    repo.rows[proposal["id"]]["build_started_at"] -= timedelta(hours=1)
    assert [r["id"] for r in run(repo.builds_to_resume())] == [proposal["id"]]
    resumed = run(build_proposal(repository=repo, candidate_repository=candidates,
                                 proposal_id=proposal["id"], actor="research-orchestrator"))
    assert resumed["status"] == "ready_for_test"


def test_reject_and_conflicts():
    proposal = stored_proposal()
    repo = FakeLabRepository([proposal])
    rejected = run(reject(repository=repo, proposal_id=proposal["id"], user=USER, reason="för likt R1"))
    assert rejected["status"] == "rejected" and rejected["decision_reason"] == "för likt R1"
    assert run(reject(repository=repo, proposal_id=proposal["id"], user=USER, reason=None))["status"] == "rejected"
    with pytest.raises(StrategyLabConflict):
        run(approve_and_build(repository=repo, candidate_repository=FakeCandidateRepository(),
                              proposal_id=proposal["id"], user=USER))


def test_a_failed_build_is_recorded_and_can_be_retried():
    proposal = stored_proposal()
    repo = FakeLabRepository([proposal])

    class Broken(FakeCandidateRepository):
        async def create_manual_research_candidate(self, **kwargs):
            raise RuntimeError("database down")

    failed = run(approve_and_build(repository=repo, candidate_repository=Broken(),
                                   proposal_id=proposal["id"], user=USER))
    assert failed["status"] == "build_failed" and "database down" in failed["build_error"]
    view = proposal_view(failed, can_decide=True)
    assert view["can_retry_build"] and view["can_reject"] and not view["can_approve"]
    retried = run(build_proposal(repository=repo, candidate_repository=FakeCandidateRepository(),
                                 proposal_id=proposal["id"], actor="operator"))
    assert retried["status"] == "ready_for_test" and retried["build_attempts"] == 2


def _missing_capability_proposal():
    return stored_proposal(
        entry_rules=[{"feature": "keltner_squeeze", "operator": "eq", "value": True},
                     {"feature": "rsi_14", "operator": "gt", "value": 50}],
        new_capabilities=[{"name": "keltner_squeeze", "description": "Bollinger inuti Keltner-kanalen",
                           "why": "fångar lugn före utbrott"}],
    )


class FakeCapabilityCenter:
    def __init__(self, resolved=False):
        self.resolved = resolved
        self.calls = 0

    async def analyze(self, candidate):
        self.calls += 1
        if self.resolved:
            genome = dict(candidate["genome"])
            genome["rule_spec"] = {**genome["rule_spec"], "required_features": [],
                                   "entry_rules": [r for r in genome["rule_spec"]["entry_rules"]
                                                   if r["feature"] != "keltner_squeeze"]}
            return {"resolved": True, "genome": genome, "analysis": []}
        return {"resolved": False, "candidate_id": str(candidate["id"]), "analysis": [
            {"feature": "keltner_squeeze", "status": "pending", "reason": "unknown_feature",
             "gap_code": "CAPABILITY_MISSING", "gap_domain": "external_gap"}]}


def test_a_missing_capability_goes_to_the_capability_center_and_waits_for_code_approval():
    proposal = _missing_capability_proposal()
    repo = FakeLabRepository([proposal])
    result = run(approve_and_build(repository=repo, candidate_repository=FakeCandidateRepository(),
                                   proposal_id=proposal["id"], user=USER,
                                   capability_center=FakeCapabilityCenter()))
    assert result["status"] == "awaiting_code_approval"
    analysis = result["capability_analysis"]
    assert analysis["missing"] == ["keltner_squeeze"]
    assert analysis["complexity"] == "medium"
    assert "keltner_squeeze" in analysis["prompt"] and "Bollinger inuti Keltner" in analysis["prompt"]
    assert "merga eller deploya inte" in analysis["prompt"]
    assert result["estimated_code_cost_usd"] > 0
    view = proposal_view(result, can_decide=True)
    assert view["can_approve_code_work"] and not view["can_retry_build"]
    approved = run(approve_code_work(repository=repo, proposal_id=proposal["id"], user=USER))
    assert approved["status"] == "code_work_approved"
    # Approving the code work builds nothing; the operator retries later.
    assert approved["build"] is None
    assert proposal_view(approved, can_decide=True)["can_retry_build"]


def test_without_a_capability_center_the_build_stops_as_needs_capability():
    proposal = _missing_capability_proposal()
    repo = FakeLabRepository([proposal])
    result = run(approve_and_build(repository=repo, candidate_repository=FakeCandidateRepository(),
                                   proposal_id=proposal["id"], user=USER))
    assert result["status"] == "needs_capability"


def test_a_capability_the_center_resolves_is_built_without_code():
    proposal = _missing_capability_proposal()
    repo = FakeLabRepository([proposal])
    result = run(approve_and_build(repository=repo, candidate_repository=FakeCandidateRepository(),
                                   proposal_id=proposal["id"], user=USER,
                                   capability_center=FakeCapabilityCenter(resolved=True)))
    assert result["status"] == "ready_for_test"


def test_code_cost_estimate_and_prompt():
    assert estimate_code_cost_usd(["PATTERN_DEFINITION_MISSING"]) > estimate_code_cost_usd(["SOURCE_PARAMETER_MISSING"])
    prompt = code_prompt({"id": "x", "name": "N", "symbols": ["BTC/USD"], "timeframes": [60], "spec": {}},
                         [{"feature": "f", "gap_code": "CAPABILITY_MISSING", "status": "pending"}])
    assert "1h" in prompt and "ingen look-ahead" in prompt


def test_view_flags_follow_status_and_permission():
    proposal = stored_proposal()
    view = proposal_view(proposal, can_decide=True)
    assert view["hypothesis_only"] is True
    assert view["can_approve"] and view["can_reject"]
    assert not proposal_view(proposal, can_decide=False)["can_approve"]


def test_lab_profiles_and_test_results_for_the_research_hub():
    proposal = stored_proposal(symbols=["BTC/USD"])
    repo = FakeLabRepository([proposal])
    built = run(approve_and_build(repository=repo, candidate_repository=FakeCandidateRepository(),
                                  proposal_id=proposal["id"], user=USER))
    profiles = lab_profiles_from([built])
    key = built["build"]["candidates"][0]["profile_key"]
    assert list(profiles) == [key]
    # A BTC-only proposal is tested on ETH/USD as well (lab_profile).
    assert profiles[key]["symbols"] == ("BTC/USD", "ETH/USD")
    assert profiles[key]["intelligence_poll_seconds"] == 900
    assert "Ada Lind" in profiles[key]["label"]
    costs = {"fee_bps_per_side": 10.0, "slippage_bps_per_side": 5.0}
    other = "strategy-lab-aaaaaaaaaaaa-v1-5m"
    jobs = [
        {"id": "a", "profile": key, "strategy_lab_proposal_id": str(proposal["id"]), "status": "completed",
         "symbols": ["BTC/USD"], "step": 0, "test_period": {"start": "2020-01-01", "end": "2021-12-31"},
         "result": {"net_pnl_usd": "3.1", "costs": costs}},
        {"id": "b", "profile": other, "strategy_lab_proposal_id": "other", "status": "rejected",
         "symbols": ["BTC/USD"], "step": 0, "test_period": {"start": "2020-01-01", "end": "2021-12-31"},
         "result": {"net_pnl_usd": "-2", "costs": costs}},
        {"id": "c", "profile": key, "strategy_lab_proposal_id": str(proposal["id"]), "status": "completed",
         "symbols": ["BTC/USD"], "step": 1, "test_period": {"start": "2022-01-01", "end": "2023-12-31"},
         "result": {"net_pnl_usd": "-1"}},
    ]
    results = lab_test_results(jobs)[str(proposal["id"])]
    assert results["finished"] == 2 and results["positive"] == 1
    by_job = {t["job_id"]: t for t in results["tests"]}
    assert by_job["a"]["tested_on_same_data"] == 2  # two strategies on the same data
    assert by_job["c"]["comparable"] is False  # unknown costs: not compared


def test_a_lab_profile_adds_the_standard_symbols_unless_their_data_is_missing():
    from app.services.research_test_profiles import lab_profile

    proposal = {"id": "p", "name": "BTC idea", "symbols": ["BTC/USD"]}
    built = {"profile_key": "strategy-lab-b0845eb68bd2-v1-4h", "testable_symbols": ["BTC/USD"]}
    assert lab_profile(proposal, built)["symbols"] == ("BTC/USD", "ETH/USD")
    no_eth = {**built, "missing_data": ["ETH/USD 4h"]}
    assert lab_profile(proposal, no_eth)["symbols"] == ("BTC/USD",)
    other = {"id": "p", "name": "XRP idea", "symbols": ["XRP/USD"]}
    assert lab_profile(other, {**built, "testable_symbols": ["XRP/USD"]})["symbols"] == (
        "XRP/USD", "BTC/USD", "ETH/USD",
    )
