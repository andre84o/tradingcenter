"""Full-chain regression coverage for evidence-backed, bounded Advisor retries."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.config import Settings
from app.services.agent_advisor import build_agent_advisor_report
from app.services.agent_advisor_autonomy import run_advisor_autonomous_learning_once
from app.services.agent_advisor_retry import (
    MAX_RETRIES,
    build_retry_candidate,
    next_retry_window,
    retry_identity,
)
from app.services.autonomous_parameter_evolution import (
    AutonomousParameterEvolutionBlocked, build_parameter_evolution_plan,
)
from app.services.autonomous_strategy_evolution import (
    MUTATION_KIND_NUMERIC, build_advisor_parameter_candidate,
)
from tests.test_agent_advisor import NOW
from tests.test_agent_advisor_phase3 import (
    _AdvisorRepository, _CandidateRepository, _EvolutionRepository,
    _Settings, _autonomy_evidence, WEAK,
)
from tests.test_agent_advisor_v2 import _agent_row, _seed_agent


PREVIOUS_END = date(2026, 7, 1)
NEW_END = date(2026, 9, 29)
RUN_ID = uuid4()


def _plan() -> dict:
    return {
        "periods": {
            "discovery": {"evaluation_start": "2019-01-01T00:00:00+00:00"},
            "holdout": {"evaluation_start": "2022-10-01T00:00:00+00:00",
                        "evaluation_end": "2026-07-01T00:00:00+00:00"},
        },
        "symbols": ["BTC/USD", "ETH/USD"],
        "validation_protocols": {"holdout": {
            symbol: {"train_days": 365, "test_days": 90,
                     "purge_minutes": 1440, "embargo_days": 7}
            for symbol in ["BTC/USD", "ETH/USD"]
        }},
    }


def _coverage(*, new: bool = True, complete: bool = True) -> dict:
    # Last closed 4h candle of the extended window, not a speculative clock.
    latest = datetime(2026, 9, 28, 20, tzinfo=timezone.utc) if new else datetime(2026, 8, 30, 20, tzinfo=timezone.utc)
    count = 540 if complete else 100
    return {
        "latest": {"BTC/USD": latest, "ETH/USD": latest},
        "counts": {"BTC/USD": count, "ETH/USD": count},
    }


def _recommendation() -> dict:
    report = build_agent_advisor_report(_autonomy_evidence([_seed_agent(reachability=WEAK)]))
    return next(
        item for item in _agent_row(report)["recommendations"]
        if item["code"] == "test_lower_entry_threshold"
    )


def test_versioned_retry_is_immutable_and_runner_uses_new_window() -> None:
    rec = _recommendation()
    original = build_advisor_parameter_candidate(
        lineage=rec["lineage"], mutation_kind=MUTATION_KIND_NUMERIC,
        parameter="entry_threshold", direction="decrease", recommendation=rec,
    )["candidate"]
    base_identity = original["hypothesis_identity_fingerprint"]
    retry = build_retry_candidate(
        candidate=original, previous_run_id=str(RUN_ID),
        previous_end=PREVIOUS_END, new_end=NEW_END, attempt=1,
    )
    again = build_retry_candidate(
        candidate=original, previous_run_id=str(RUN_ID),
        previous_end=PREVIOUS_END, new_end=NEW_END, attempt=1,
    )
    assert retry["hypothesis_identity_fingerprint"] == again["hypothesis_identity_fingerprint"]
    assert retry["hypothesis_identity_fingerprint"] != base_identity
    assert retry["hypothesis"]["autonomous_evolution"]["retry"]["base_identity"] == base_identity
    with pytest.raises(ValueError):
        build_retry_candidate(candidate=original, previous_run_id=str(RUN_ID),
                              previous_end=PREVIOUS_END, new_end=date(2026, 10, 1), attempt=1)
    assert retry["evidence"]["autonomous_evolution"]["retry"]["new_end"] == "2026-09-29"
    assert original["hypothesis_identity_fingerprint"] == base_identity
    assert "retry" not in original["hypothesis"]["autonomous_evolution"]
    row = {
        **retry, "id": uuid4(), "origin_type": "post_trade", "status": "draft",
    }
    plan = build_parameter_evolution_plan(candidate=row, settings=Settings(_env_file=None))
    assert plan["periods"]["holdout"]["evaluation_end"].startswith("2026-09-29")
    assert plan["advisor_retry"]["previous_run_id"] == str(RUN_ID)
    assert plan["parent"]["genome_fingerprint"] == retry["hypothesis"]["autonomous_evolution"]["parent"]["genome_fingerprint"]
    assert plan["backtest_mode"] == "faithful"
    altered = deepcopy(row)
    altered["hypothesis"]["autonomous_evolution"]["retry"]["new_end"] = "2026-09-30"
    with pytest.raises(AutonomousParameterEvolutionBlocked):
        build_parameter_evolution_plan(candidate=altered, settings=Settings(_env_file=None))
    with pytest.raises(ValueError):
        build_retry_candidate(candidate=original, previous_run_id=str(RUN_ID), previous_end=PREVIOUS_END,
                              new_end=NEW_END, attempt=MAX_RETRIES + 1)


def test_new_historical_candles_are_required_for_all_symbols() -> None:
    symbols = ["BTC/USD", "ETH/USD"]
    assert next_retry_window(prior_plan=_plan(), coverage=_coverage(), symbols=symbols) == (PREVIOUS_END, NEW_END)
    assert next_retry_window(prior_plan=_plan(), coverage=_coverage(new=False), symbols=symbols) is None
    assert next_retry_window(prior_plan=_plan(), coverage=_coverage(complete=False), symbols=symbols) is None
    missing = _coverage()
    missing["counts"].pop("ETH/USD")
    assert next_retry_window(prior_plan=_plan(), coverage=missing, symbols=symbols) is None
    assert next_retry_window(prior_plan=_plan(), coverage=_coverage(), symbols=["BTC/USD"]) is None


class _RetrySettings(_Settings):
    market_data_symbol_list = ["BTC/USD", "ETH/USD"]
    market_data_provider = "kraken"
    quant_history_candles = 200
    research_validation_start_date = "2019-01-01"
    research_walk_forward_train_days = 365
    research_walk_forward_test_days = 90
    research_walk_forward_purge_minutes = 1440
    research_walk_forward_embargo_days = 7


class _RetryRepository(_AdvisorRepository):
    def __init__(self, evidence, *, latest, attempt=0, queued_today=0, new=True, complete=True, decision="INSUFFICIENT_EVIDENCE", missing_interval=None, missing_structure=False):
        super().__init__(evidence, last_at=NOW - timedelta(days=2), queued_today=queued_today)
        self.latest = latest
        self.attempt = attempt
        self.new = new
        self.complete = complete
        self.coverage_calls = []
        self.decision = decision
        self.missing_interval = missing_interval
        self.missing_structure = missing_structure

    async def latest_advisor_retry_context(self, *, base_identity):
        assert base_identity
        return {
            "run_id": RUN_ID,
            "run_status": "completed",
            "candidate_status": "rejected",
            "classification": "INCONCLUSIVE",
            "decision": self.decision,
            "attempt": self.attempt,
            "prior_plan": _plan(),
        }

    async def advisor_retry_candle_coverage(self, *, symbols, previous_end, through, interval_minutes=240):
        self.coverage_calls.append((symbols, previous_end, through, interval_minutes))
        if interval_minutes == self.missing_interval:
            return {"latest": {}, "counts": {}}
        if interval_minutes == 240:
            return _coverage(new=self.new, complete=self.complete)
        count = (90 * 1440 // interval_minutes) if self.complete else 100
        latest = datetime.combine(NEW_END, datetime.min.time(), tzinfo=timezone.utc) - timedelta(minutes=interval_minutes)
        return {"latest": dict.fromkeys(symbols, latest), "counts": dict.fromkeys(symbols, count)}

    async def advisor_retry_structure_coverage(self, *, symbols, previous_end, through,
                                                interval_minutes, history_candles,
                                                market_structure_version):
        if self.missing_structure:
            return {"latest": {}, "counts": {}}
        count = 90 * 1440 // interval_minutes
        latest = datetime.combine(NEW_END, datetime.min.time(), tzinfo=timezone.utc) - timedelta(minutes=interval_minutes)
        return {"latest": dict.fromkeys(symbols, latest), "counts": dict.fromkeys(symbols, count)}


def _inconclusive_evidence() -> dict:
    evidence = _autonomy_evidence([_seed_agent(reachability=WEAK)])
    report = build_agent_advisor_report(evidence)
    rec = next(
        item for item in _agent_row(report)["recommendations"]
        if item["code"] == "test_lower_entry_threshold"
    )
    identity = rec["hypothesis_identity_fingerprint"]
    evidence["validation_runs"] = [{
        "hypothesis_identity_fingerprint": identity, "run_id": RUN_ID,
        "run_status": "completed", "stage": "completed", "source_candidate_id": uuid4(),
        "candidate_status": "rejected", "final_status": "rejected",
        "created_by": "agent-strategy-advisor-v2",
    }]
    evidence["hypothesis_outcomes"] = [{
        "hypothesis_identity_fingerprint": identity,
        "evolution_run_id": RUN_ID, "stage": "rejected",
        "outcome": "inconclusive", "reason_code": "insufficient_evidence",
        "lesson": {"code": "validation_inconclusive"},
    }]
    return evidence


def test_inconclusive_retries_only_on_new_complete_history_and_daily_budget() -> None:
    evidence = _inconclusive_evidence()
    candidates, evolution = _CandidateRepository(), _EvolutionRepository()
    for options, expected in [
        ({"new": False}, "waiting_for_evidence"),
        ({"complete": False}, "waiting_for_evidence"),
        ({"missing_interval": 1}, "waiting_for_evidence"),
        ({"missing_structure": True}, "waiting_for_evidence"),
        ({"queued_today": 1}, "deferred"),
        ({"attempt": MAX_RETRIES}, "blocked"),
    ]:
        repo = _RetryRepository(evidence, latest=RUN_ID, **options)
        result = asyncio.run(run_advisor_autonomous_learning_once(
            settings=_RetrySettings(), advisor_repository=repo,
            candidate_repository=candidates, evolution_repository=evolution, now=NOW,
        ))
        assert result["hypotheses_queued"] == 0
        assert repo.saved[0][1]["status"] == expected
    repo = _RetryRepository(evidence, latest=RUN_ID)
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_RetrySettings(), advisor_repository=repo,
        candidate_repository=candidates, evolution_repository=evolution, now=NOW,
    ))
    assert result["hypotheses_queued"] == 1
    assert len(candidates.created) == 1 and len(evolution.queued) == 1
    queued = candidates.created[0]
    retry = queued["hypothesis"]["autonomous_evolution"]["retry"]
    assert retry["attempt"] == 1 and retry["previous_run_id"] == str(RUN_ID)
    assert retry["new_end"] == NEW_END.isoformat()
    identity = queued["hypothesis_identity_fingerprint"]
    assert identity == evolution.queued[0]["hypothesis_identity_fingerprint"]
    assert identity == retry_identity(
        base_identity=retry["base_identity"], previous_run_id=str(RUN_ID),
        previous_end=PREVIOUS_END.isoformat(), new_end=NEW_END.isoformat(), attempt=1,
    )
    assert repo.saved[0][1]["retry_attempt"] == 1
    assert {x[3] for x in repo.coverage_calls} >= {1, 5, 15, 60, 240}
    assert repo.saved[0][1]["historical_end_date"] == NEW_END.isoformat()


def test_economic_rejection_never_retries() -> None:
    evidence = _inconclusive_evidence()
    evidence["hypothesis_outcomes"][0]["outcome"] = "not_supported"
    repo = _RetryRepository(evidence, latest=RUN_ID)
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_RetrySettings(), advisor_repository=repo,
        candidate_repository=_CandidateRepository(),
        evolution_repository=_EvolutionRepository(), now=NOW,
    ))
    assert result["hypotheses_queued"] == 0
    assert not repo.coverage_calls

def test_inconclusive_integrity_failure_requires_review_not_retry() -> None:
    evidence = _inconclusive_evidence()
    repo = _RetryRepository(evidence, latest=RUN_ID, decision="RESEARCH_REVIEW_REQUIRED")
    candidates, evolution = _CandidateRepository(), _EvolutionRepository()
    result = asyncio.run(run_advisor_autonomous_learning_once(
        settings=_RetrySettings(), advisor_repository=repo,
        candidate_repository=candidates, evolution_repository=evolution, now=NOW,
    ))
    assert result["hypotheses_queued"] == 0
    assert repo.saved[0][1]["status"] == "blocked"
    assert repo.saved[0][1]["reason"] == "inconclusive_requires_research_integrity_review"
    assert not repo.coverage_calls
    assert not candidates.created and not evolution.queued

def test_deterministic_retry_boundary_blocks_variable_end_date() -> None:
    """A later archive arrival cannot create another attempt-1 identity."""
    snapshot = _coverage()
    future = deepcopy(snapshot)
    future["latest"] = dict.fromkeys(["BTC/USD", "ETH/USD"], datetime(2026, 10, 3, 20, tzinfo=timezone.utc))
    assert next_retry_window(prior_plan=_plan(), coverage=snapshot,
                             symbols=["BTC/USD", "ETH/USD"]) == (PREVIOUS_END, NEW_END)
    assert next_retry_window(prior_plan=_plan(), coverage=future,
                             symbols=["BTC/USD", "ETH/USD"]) == (PREVIOUS_END, NEW_END)


def test_higher_timeframe_filters_are_included_in_archive_preflight() -> None:
    from app.services.agent_advisor_retry import required_retry_intervals
    source, structure = required_retry_intervals(lineage="macro-swing")
    assert {1, 15, 60, 240, 1440}.issubset(source)
    assert {60, 240, 1440}.issubset(structure)


def test_queued_inconclusive_retry_is_waiting_not_failed_in_process() -> None:
    from app.services.agent_advisor_process import build_agent_process
    recommendation = _recommendation()
    recommendation["validation"].update(status="rejected", candidate_status="rejected")
    process = build_agent_process(
        root_cause={"classification": "weak_signal"},
        inactivity={
            "classification": "miscalibrated_threshold",
            "hypothesis": {"kind": "parameter", "parameter": "entry_threshold", "direction": "decrease"},
            "persisted": {"hand_off": {
                "status": "queued", "reason": "inconclusive_new_historical_evidence",
                "retry_attempt": 1, "historical_end_date": NEW_END.isoformat(),
            }},
        },
        recommendations=[recommendation],
        hypothesis_outcome={"stage": "rejected", "outcome": "inconclusive"},
        settings={
            "advisor_auto_hypothesis_enabled": True,
            "advisor_validation_queue_enabled": True,
            "research_auto_parameter_evolution_enabled": True,
        },
    )
    validation = next(step for step in process["steps"]
                      if step["step"] == "historical_validation")
    assert validation["status"] == "waiting"
    assert validation["reason"] == "inconclusive_new_historical_evidence"

def test_retry_requires_a_genuinely_new_holdout_test_window() -> None:
    from app.services.agent_advisor_retry import retry_has_new_holdout_window
    assert retry_has_new_holdout_window(
        prior_plan=_plan(), new_end=NEW_END, settings=_RetrySettings(),
    )
    class LongTestProtocol(_RetrySettings):
        research_walk_forward_test_days = 365
    assert not retry_has_new_holdout_window(
        prior_plan=_plan(), new_end=NEW_END, settings=LongTestProtocol(),
    )

def test_retry_rejects_changed_historical_protocol() -> None:
    from app.services.agent_advisor_retry import retry_has_new_holdout_window
    altered = _plan()
    altered["validation_protocols"]["holdout"]["BTC/USD"]["purge_minutes"] = 0
    assert not retry_has_new_holdout_window(
        prior_plan=altered, new_end=NEW_END, settings=_RetrySettings(),
    )
