"""Holdout evidence status: development vs exposed vs unverified holdout."""

from datetime import datetime, timezone

from app.services.research_evidence_status import (
    DEVELOPMENT,
    HOLDOUT_CHAIN_UNSEEN,
    HOLDOUT_EXPOSED,
    HOLDOUT_FILTER_VERSION,
    HOLDOUT_INDEPENDENCE_UNVERIFIED,
    VALIDATION,
    classify_jobs,
    lab_chains,
    lab_provenance,
    touches_holdout,
)
from app.services.research_hub_queue import queue_jobs

STEP0 = {"start": "2020-01-01", "end": "2021-12-31"}
STEP1 = {"start": "2022-01-01", "end": "2023-12-31"}
HOLD = {"start": "2024-01-01", "end": "2026-06-30"}
GOOD_RUN = {"evidence_summary": {"holdout_filter_version": HOLDOUT_FILTER_VERSION, "data_until": "2023-12-31"}}


def t(day):
    return datetime(2026, 10, day, tzinfo=timezone.utc).isoformat()


def job(jid, *, step, period, pid="p1", family="strategy-lab-aaaaaaaaaaaa", added=1, finished=2,
        status="completed", profile=None):
    return {
        "id": jid, "step": step, "test_period": period, "status": status,
        "profile": profile or f"{family}-v1-5m", "strategy_family": family,
        "strategy_lab_proposal_id": pid, "added_at": t(added), "finished_at": t(finished) if finished else None,
    }


def proposal(pid, **extra):
    return {"id": pid, "created_at": t(1), "logic_fingerprint": f"logic-{pid}", **extra}


def test_holdout_overlap_is_period_based_and_unknown_is_assumed_to_overlap() -> None:
    assert not touches_holdout(STEP1)
    assert touches_holdout(HOLD)
    # Research Validation v2: the holdout is block 5 (from 2025-01-01).
    assert touches_holdout({"start": "2024-12-01", "end": "2025-01-15"})
    assert not touches_holdout({"start": "2023-12-01", "end": "2024-01-15"})
    # ... and for 1m its own short holdout period.
    assert touches_holdout({"start": "2023-12-01", "end": "2024-01-15"}, 1)
    assert touches_holdout(None)


def test_development_and_validation_steps() -> None:
    out = classify_jobs([job("a", step=0, period=STEP0), job("b", step=1, period=STEP1)])
    assert out["a"]["status"] == DEVELOPMENT and out["b"]["status"] == VALIDATION


def test_first_holdout_look_with_verified_provenance_is_chain_unseen_not_independent() -> None:
    prov = {"p1": lab_provenance(proposal("p1"), GOOD_RUN)}
    out = classify_jobs([job("h", step=2, period=HOLD, added=5, finished=6)], provenance=prov)
    assert out["h"]["status"] == HOLDOUT_CHAIN_UNSEEN
    assert "INDEPENDENT" not in out["h"]["status"]


def test_missing_or_old_provenance_is_unverified() -> None:
    hold = job("h", step=2, period=HOLD)
    assert classify_jobs([hold])["h"]["status"] == HOLDOUT_INDEPENDENCE_UNVERIFIED
    old_run = {"evidence_summary": {"data_until": "2023-12-31"}}  # before holdout filter v2
    prov = {"p1": lab_provenance(proposal("p1"), old_run)}
    out = classify_jobs([hold], provenance=prov)["h"]
    assert out["status"] == HOLDOUT_INDEPENDENCE_UNVERIFIED
    assert out["reasons"] == ["discovery_before_holdout_filter_v2"]
    assert lab_provenance(proposal("p1"), None)["reason"] == "discovery_run_missing"
    leaked = {"evidence_summary": {"holdout_filter_version": HOLDOUT_FILTER_VERSION, "data_until": "2025-03-01"}}
    assert lab_provenance(proposal("p1"), leaked)["reason"] == "discovery_data_reaches_holdout"


def test_fixed_profiles_never_claim_an_unseen_holdout() -> None:
    fixed = job("f", step=2, period=HOLD, pid=None, family="breakout-trend-v2", profile="breakout-trend-v2-1h")
    out = classify_jobs([fixed])["f"]
    assert out["status"] == HOLDOUT_INDEPENDENCE_UNVERIFIED and out["reasons"] == ["no_development_provenance"]


def test_a_second_look_at_the_holdout_in_the_same_chain_is_exposed() -> None:
    prov = {"p1": lab_provenance(proposal("p1"), GOOD_RUN)}
    first = job("h1", step=2, period=HOLD, added=3, finished=4)
    # The same strategy family run on the holdout again (e.g. a derived
    # rerun after an approved parameter change seen on the holdout).
    again = job("h2", step=2, period=HOLD, added=5, finished=6)
    out = classify_jobs([first, again], provenance=prov)
    assert out["h1"]["status"] == HOLDOUT_CHAIN_UNSEEN
    assert out["h2"]["status"] == HOLDOUT_EXPOSED
    assert "chain_already_tested_on_holdout" in out["h2"]["reasons"]


def test_an_improved_strategy_inherits_the_exposure_of_its_parent() -> None:
    # A tests on the holdout; B is a later proposal that learned from A
    # (cites A's Strategy Lab result) and is then tested on the same period.
    parent = proposal("aaaaaaaa-0000-0000-0000-000000000001")
    child = proposal(
        "bbbbbbbb-0000-0000-0000-000000000002",
        created_at=t(10),
        supporting_evidence=[{"ref": "L1", "item": {"proposal_id": parent["id"]}}],
    )
    chains = lab_chains([parent, child])
    assert chains[parent["id"]] == chains[child["id"]]
    prov = {p["id"]: lab_provenance(p, GOOD_RUN) for p in (parent, child)}
    jobs = [
        job("a2", step=2, period=HOLD, pid=parent["id"], family="strategy-lab-aaaaaaaaaaaa", added=3, finished=4),
        job("b2", step=2, period=HOLD, pid=child["id"], family="strategy-lab-bbbbbbbbbbbb", added=11, finished=12),
    ]
    out = classify_jobs(jobs, provenance=prov, chains=chains)
    assert out["a2"]["status"] == HOLDOUT_CHAIN_UNSEEN
    assert out["b2"]["status"] == HOLDOUT_EXPOSED
    assert "proposed_after_chain_holdout_result" in out["b2"]["reasons"]


def test_same_idea_on_another_timeframe_shares_the_chain() -> None:
    a = proposal("p1", logic_fingerprint="same")
    b = proposal("p2", logic_fingerprint="same")
    c = proposal("p3", duplicate_of="p1")
    chains = lab_chains([a, b, c])
    assert chains["p1"] == chains["p2"] == chains["p3"]


def test_queue_jobs_carry_the_evidence_status() -> None:
    payload = {"entries": [{
        "id": "e1", "profile": "strategy-lab-aaaaaaaaaaaa-v1-5m", "strategy_family": "strategy-lab-aaaaaaaaaaaa",
        "spec_version": "v1-5m", "step": 2, "test_period": HOLD, "symbols": ["BTC/USD"],
        "status": "completed", "added_at": t(5), "finished_at": t(6), "strategy_lab_proposal_id": "p1",
    }]}
    plain = queue_jobs(payload)[0]
    assert plain["evidence_status"]["status"] == HOLDOUT_INDEPENDENCE_UNVERIFIED
    verified = queue_jobs(payload, provenance={"p1": lab_provenance(proposal("p1"), GOOD_RUN)})[0]
    assert verified["evidence_status"]["status"] == HOLDOUT_CHAIN_UNSEEN
