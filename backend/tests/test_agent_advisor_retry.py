"""Phase 4.1: evidence-backed, bounded Advisor retry contract."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.config import Settings
from app.services.agent_advisor import build_agent_advisor_report
from app.services.agent_advisor_autonomy import run_advisor_autonomous_learning_once
from app.services.agent_advisor_process import build_agent_process
from app.services.agent_advisor_queue import queue_inconclusive_advisor_retry
from app.services.agent_advisor_retry import (
    MAX_RETRIES, MIN_NEW_DAYS, build_retry_candidate,
    next_retry_window, settings_for_retry_plan,
)
from app.services.autonomous_parameter_evolution import build_parameter_evolution_plan
from app.services.autonomous_strategy_evolution import (
    MUTATION_KIND_NUMERIC, build_advisor_parameter_candidate,
)
from tests.test_agent_advisor_phase3 import (
    WEAK, _AdvisorRepository, _CandidateRepository,
    _EvolutionRepository, _Settings, _autonomy_evidence,
)
from tests.test_agent_advisor_v2 import _agent_row, _seed_agent


def _base_recommendation():
    evidence = _autonomy_evidence([_seed_agent(reachability=WEAK)])
    report = build_agent_advisor_report(evidence)
    rec = next(
        item for item in report["recommendations"]
        if item["code"] == "test_lower_entry_threshold"
    )
    return evidence, rec


def _prior_end():
    now = datetime.now(timezone.utc)
    return (now - timedelta(days=125)).replace(hour=0, minute=0, second=0, microsecond=0)


def _retry_evidence():
    evidence, rec = _base_recommendation()
    old_id = uuid4()
    identity = rec["hypothesis_identity_fingerprint"]
    evidence["validation_runs"] = [{
        "run_id": old_id,
        "hypothesis_identity_fingerprint": identity,
        "run_status": "completed",
        "stage": "completed",
        "source_candidate_id": uuid4(),
        "candidate_status": "rejected",
        "final_status": "rejected",
        "created_by": "agent-strategy-advisor-v2",
    }]
    evidence["hypothesis_outcomes"] = [{
        "hypothesis_identity_fingerprint": identity,
        "evolution_run_id": old_id,
        "stage": "rejected",
        "outcome": "inconclusive",
        "reason_code": "insufficient_evidence",
        "lesson": {"code": "validation_inconclusive"},
    }]
    return evidence, identity, old_id


class _RetrySettings(_Settings):
    market_data_symbol_list = ["BTC/USD", "ETH/USD"]


class _RetryAdvisorRepository(_AdvisorRepository):
    def __init__(self, evidence, *, old_id, days_new=100, attempt=0, classification="INCONCLUSIVE", decision="INSUFFICIENT_EVIDENCE", queued_today=0):
        super().__init__(evidence, last_at=datetime.now(timezone.utc) - timedelta(days=2), queued_today=queued_today)
        self.old_id = old_id
        self.previous_end = _prior_end()
        self.days_new = days_new
        self.attempt = attempt
        self.classification = classification
        self.decision = decision
        self.retry_lookups = []
        self.coverage_calls = []

    async def latest_advisor_retry_context(self, *, base_identity):
        self.retry_lookups.append(base_identity)
        return {
            "run_id": self.old_id,
            "run_status": "completed",
            "candidate_status": "rejected",
            "classification": self.classification,
            "decision": self.decision,
            "attempt": self.attempt,
            "prior_plan": {
                "periods": {"holdout": {"evaluation_end": self.previous_end.isoformat()}},
                "symbols": ["BTC/USD", "ETH/USD"],
            },
        }

    async def advisor_retry_candle_coverage(self, *, symbols, previous_end, through):
        self.coverage_calls.append((previous_end, through))
        actual_end = min(
            through,
            self.previous_end + timedelta(days=self.days_new),
        )
        days = max(0, (actual_end - previous_end).days)
        return {
            "latest": {s: actual_end - timedelta(hours=4) for s in symbols} if days else {},
            "counts": {s: days * 6 for s in symbols},
        }


def _run_cycle(evidence, old_id, *, days_new=100, attempt=0, classification="INCONCLUSIVE", decision="INSUFFICIENT_EVIDENCE", queued_today=0):
    repo = _RetryAdvisorRepository(
        evidence, old_id=old_id, days_new=days_new, attempt=attempt,
        classification=classification, decision=decision, queued_today=queued_today,
    )
    candidates, evolutions = _CandidateRepository(), _EvolutionRepository()
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_RetrySettings(),
        advisor_repository=repo,
        candidate_repository=candidates,
        evolution_repository=evolutions,
        now=datetime.now(timezone.utc),
    ))
    return result, repo, candidates, evolutions


def test_retry_queues_one_new_identity_after_complete_90_day_archive():
    evidence, base, old_id = _retry_evidence()
    result, repo, candidates, evolutions = _run_cycle(evidence, old_id, days_new=100)
    assert result["status"] == "ran" and result["hypotheses_queued"] == 1
    assert len(repo.coverage_calls) == 2
    assert len(candidates.created) == len(evolutions.queued) == 1
    created = candidates.created[0]
    new_identity = evolutions.queued[0]["hypothesis_identity_fingerprint"]
    assert new_identity != base
    assert created["hypothesis"]["autonomous_evolution"]["hypothesis_identity_fingerprint"] == new_identity
    envelope = created["hypothesis"]["autonomous_evolution"]["retry"]
    assert envelope["base_identity"] == base
    assert envelope["previous_run_id"] == str(old_id)
    assert envelope["attempt"] == 1
    assert created["evidence"]["provenance"]["execution_authority"] is False
    assert repo.saved[0][1]["status"] == "queued"


@pytest.mark.parametrize("days", [0, 35, MIN_NEW_DAYS - 1])
def test_retry_never_replays_unchanged_or_insufficient_history(days):
    evidence, _, old_id = _retry_evidence()
    result, repo, candidates, evolutions = _run_cycle(evidence, old_id, days_new=days)
    assert result["hypotheses_queued"] == 0
    assert result["agents_waiting_for_evidence"] == 1
    assert repo.saved[0][1]["status"] == "waiting_for_evidence"
    assert not candidates.created and not evolutions.queued


def test_retry_daily_cap_and_retry_limit_fail_closed():
    evidence, _, old_id = _retry_evidence()
    for kwargs, reason in [
        ({"queued_today": 1}, "daily_limit_reached"),
        ({"attempt": MAX_RETRIES}, "inconclusive_retry_limit_reached"),
    ]:
        result, repo, candidates, evolutions = _run_cycle(evidence, old_id, **kwargs)
        assert result["hypotheses_queued"] == 0
        assert repo.saved[0][1]["reason"] == reason
        assert not candidates.created and not evolutions.queued


def test_retry_only_accepts_true_historical_inconclusive_rejection():
    evidence, _, old_id = _retry_evidence()
    result, repo, candidates, evolutions = _run_cycle(
        evidence, old_id, classification="FAILED_SUCCESS_CRITERIA"
    )
    assert result["hypotheses_queued"] == 0
    assert not candidates.created and not evolutions.queued
    # Integrity failure is NOT missing evidence and must not be retried.
    _, repo, candidates, evolutions = _run_cycle(
        evidence, old_id, decision="RESEARCH_REVIEW_REQUIRED"
    )
    assert repo.saved[0][1]["reason"] == "retry_not_supported_for_latest_run"
    assert not candidates.created and not evolutions.queued


def test_retry_is_stable_unique_and_runner_uses_extended_history():
    evidence, rec = _base_recommendation()
    built = build_advisor_parameter_candidate(
        lineage=rec["lineage"], mutation_kind=MUTATION_KIND_NUMERIC,
        parameter="entry_threshold", direction="decrease", recommendation=rec,
    )
    assert built["status"] == "candidate"
    base = built["candidate"]
    end = _prior_end().date()
    previous_run_id = str(uuid4())
    retry = build_retry_candidate(
        candidate=base, previous_run_id=previous_run_id,
        previous_end=end, new_end=end + timedelta(days=100), attempt=1,
    )
    duplicate = build_retry_candidate(
        candidate=base, previous_run_id=previous_run_id,
        previous_end=end, new_end=end + timedelta(days=100), attempt=1,
    )
    assert retry["hypothesis_identity_fingerprint"] == duplicate["hypothesis_identity_fingerprint"]
    assert retry["hypothesis_identity_fingerprint"] != base["hypothesis_identity_fingerprint"]
    # Pre-existing immutable candidate remains unchanged.
    assert "retry" not in base["hypothesis"]["autonomous_evolution"]

    settings = Settings(_env_file=None).model_copy(
        update={"research_validation_end_date": end.isoformat()}
    )
    planned = settings_for_retry_plan(
        block=retry["hypothesis"]["autonomous_evolution"],
        settings=settings, lineage="momentum-day",
        parent_fingerprint=base["hypothesis"]["autonomous_evolution"]["parent"]["genome_fingerprint"],
    )
    assert planned.research_validation_end_date == (end + timedelta(days=100)).isoformat()
    candidate_row = {
        **retry, "id": retry["id"], "origin_type": "post_trade", "status": "draft",
    }
    plan = build_parameter_evolution_plan(candidate=candidate_row, settings=settings)
    assert plan["advisor_retry"]["attempt"] == 1
    assert plan["periods"]["holdout"]["evaluation_end"].startswith(
        (end + timedelta(days=100)).isoformat()
    )
    assert plan["parent"]["genome"] == base["hypothesis"]["autonomous_evolution"]["parent"]["genome"]
    assert all(v["mutation"]["changed_paths"] == ["entry_threshold"] for v in plan["variants"])
    assert plan["authority"]["execution_authority"] is False


def test_retry_envelope_cannot_change_parent_parameter_or_window():
    _, rec = _base_recommendation()
    base = build_advisor_parameter_candidate(
        lineage=rec["lineage"], mutation_kind=MUTATION_KIND_NUMERIC,
        parameter="entry_threshold", direction="decrease", recommendation=rec,
    )["candidate"]
    end = _prior_end().date()
    retry = build_retry_candidate(
        candidate=base, previous_run_id=str(uuid4()),
        previous_end=end, new_end=end + timedelta(days=95), attempt=1,
    )
    settings = Settings(_env_file=None).model_copy(
        update={"research_validation_end_date": end.isoformat()}
    )
    block = retry["hypothesis"]["autonomous_evolution"]
    fp = block["parent"]["genome_fingerprint"]
    for changed in (
        {**block, "parameter": "exit_threshold"},
        {**block, "retry": {**block["retry"], "new_end": end.isoformat()}},
        {**block, "retry": {**block["retry"], "attempt": MAX_RETRIES + 1}},
        {**block, "retry": {**block["retry"], "base_identity": "f" * 64}},
    ):
        with pytest.raises(ValueError):
            settings_for_retry_plan(
                block=changed, settings=settings, lineage="momentum-day", parent_fingerprint=fp,
            )


def test_report_resolves_latest_attempt_under_original_hypothesis_family():
    evidence, base, old_id = _retry_evidence()
    newer_id = uuid4()
    retry_identity = "f" * 64
    evidence["validation_runs"].insert(0, {
        "run_id": newer_id,
        "hypothesis_identity_fingerprint": retry_identity,
        "base_hypothesis_identity_fingerprint": base,
        "retry_attempt": 1,
        "run_status": "running",
        "candidate_status": "walk_forward",
        "source_candidate_id": uuid4(),
        "created_by": "agent-strategy-advisor-v2",
    })
    evidence["hypothesis_outcomes"].insert(0, {
        "hypothesis_identity_fingerprint": retry_identity,
        "base_hypothesis_identity_fingerprint": base,
        "evolution_run_id": newer_id,
        "stage": "running",
        "outcome": "pending",
        "reason_code": "running",
    })
    row = _agent_row(build_agent_advisor_report(evidence))
    rec = next(x for x in row["recommendations"] if x["code"] == "test_lower_entry_threshold")
    assert rec["validation"]["run_id"] == str(newer_id)
    assert rec["validation"]["retry_attempt"] == 1
    assert rec["validation"]["follow_up"]["evolution_run_id"] == str(newer_id)
    assert row["process"]["current_step"] == "historical_validation"


def test_inconclusive_awaits_new_history_not_a_negative_economic_verdict():
    evidence, _, _ = _retry_evidence()
    row = _agent_row(build_agent_advisor_report(evidence))
    process = row["process"]
    validation = next(s for s in process["steps"] if s["step"] == "historical_validation")
    assert validation["status"] == "waiting"
    assert validation["reason"] == "inconclusive_retry_awaiting_new_historical_evidence"
    assert process["terminal"] is False


def test_no_synthetic_retry_when_archive_symbols_or_candles_missing():
    previous = _prior_end()
    end = previous + timedelta(days=100)
    plan = {
        "periods": {"holdout": {"evaluation_end": previous.isoformat()}},
        "symbols": ["BTC/USD", "ETH/USD"],
    }
    coverage = {
        "latest": {"BTC/USD": end - timedelta(hours=4)},
        "counts": {"BTC/USD": 600, "ETH/USD": 600},
    }
    assert next_retry_window(prior_plan=plan, coverage=coverage,
                             symbols=["BTC/USD", "ETH/USD"]) is None
    coverage["latest"]["ETH/USD"] = end - timedelta(hours=4)
    coverage["counts"]["ETH/USD"] = 150
    assert next_retry_window(prior_plan=plan, coverage=coverage,
                             symbols=["BTC/USD", "ETH/USD"]) is None


def test_duplicate_retry_identity_reuses_existing_run_without_new_candidate():
    _, rec = _base_recommendation()
    old_id, existing_id = uuid4(), uuid4()
    updated = deepcopy(rec)
    updated["validation"].update({
        "status": "rejected", "run_id": str(old_id),
        "candidate_status": "rejected",
    })
    before = _prior_end().date()
    base = build_advisor_parameter_candidate(
        lineage=rec["lineage"], mutation_kind=MUTATION_KIND_NUMERIC,
        parameter="entry_threshold", direction="decrease", recommendation=updated,
    )["candidate"]
    expected = build_retry_candidate(
        candidate=base, previous_run_id=str(old_id),
        previous_end=before, new_end=before + timedelta(days=100), attempt=1,
    )["hypothesis_identity_fingerprint"]
    class ExistingEvolution(_EvolutionRepository):
        async def get_parameter_hypothesis_run(self, *, hypothesis_identity_fingerprint):
            assert hypothesis_identity_fingerprint == expected
            return {"id": existing_id, "status": "queued"}
    c, e = _CandidateRepository(), ExistingEvolution()
    result = asyncio.run(queue_inconclusive_advisor_retry(
        recommendation=updated, queue_enabled=True, previous_run_id=str(old_id),
        previous_end=before, new_end=before + timedelta(days=100), attempt=1,
        candidate_repository=c, evolution_repository=e,
    ))
    assert result["status"] == "existing"
    assert str(result["evolution_run_id"]) == str(existing_id)
    assert not c.created and not e.queued
