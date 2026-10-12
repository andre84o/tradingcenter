from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

from app.services.historical_candidate_precommit import (
    build_historical_candidate_precommit,
)
from app.services.historical_independent_validation import (
    build_independent_validation_preflight,
    run_independent_validation_preflight_once,
)


def fixture():
    experiment_id = uuid4()
    created = datetime(2026, 10, 12, 13, 36, tzinfo=timezone.utc)
    hypothesis = {
        "id": 17,
        "identity_fingerprint": "source-fingerprint",
        "source_experiment_id": experiment_id,
        "created_at": created,
        "strategy_type": "weighted_signal_v1",
        "symbol": "BTC/USD",
        "lineage": "momentum-day",
        "hypothesis_kind": "retrospective_regime_underperformance",
        "evidence": {
            "source_evaluation_end": "2026-07-01T00:00:00+00:00",
            "source_reuse_as_holdout_prohibited": True,
            "retrospective_regime_labels_only": True,
        },
        "proposal": {
            "independent_validation_after": "2026-07-01T00:00:00+00:00",
            "status": "unvalidated_research_hypothesis",
            "no_hindsight_regime_filter": True,
            "precommitted_signal_required": True,
            "execution_authority": False,
            "paper_authority": False,
            "live_authority": False,
        },
    }
    experiment = {
        "id": experiment_id,
        "experiment_type": "walk_forward",
        "status": "completed",
        "lineage": "momentum-day",
        "symbol": "BTC/USD",
        "strategy_type": "weighted_signal_v1",
        "evaluation_end": "2026-07-01T00:00:00+00:00",
    }
    precommit = build_historical_candidate_precommit(
        hypothesis=hypothesis,
        parameter="entry_threshold",
        direction="increase",
        child_value="0.30",
    )
    precommit["id"] = 100
    precommit["committed_at"] = created + timedelta(minutes=10)
    config = {
        "precommit": precommit,
        "hypothesis": hypothesis,
        "source_experiment": experiment,
        "latest_by_interval": {
            1: datetime(2026, 7, 1, tzinfo=timezone.utc),
            5: datetime(2026, 7, 1, tzinfo=timezone.utc),
        },
        "train_days": 365,
        "test_days": 90,
        "min_windows": 4,
        "embargo_days": 7,
    }
    return config


def test_new_validation_starts_after_hypothesis_creation_and_old_history():
    result = build_independent_validation_preflight(**fixture())
    assert result["status"] == "blocked"
    assert result["reason"] == "waiting_for_new_independent_history"
    assert result["independent_start"] == "2026-10-13T00:00:00+00:00"
    assert result["source_cutoff"] == "2026-10-12T13:46:00+00:00"
    assert result["required_windows_per_half"] == 4
    assert result["required_train_days"] == 365
    assert result["required_test_days"] == 90
    assert result["required_embargo_days"] == 7
    assert result["source_window_reuse_forbidden"] is True
    assert result["eligible_for_validation_queue"] is False
    assert result["execution_authority"] is False
    assert result["paper_authority"] is False
    assert result["live_authority"] is False
    assert result["historical_jobs_started"] == 0
    assert result["candidate_created"] is False
    start = datetime.fromisoformat(result["independent_start"])
    discovery = datetime.fromisoformat(result["discovery_end"])
    holdout = datetime.fromisoformat(result["holdout_end"])
    days_per_half = 365 + 90 * 4 + 7 * 4
    assert discovery - start == timedelta(days=days_per_half)
    assert holdout - discovery == timedelta(days=days_per_half)


def test_protocol_identity_deterministic_with_no_dynamic_time():
    config = fixture()
    a = build_independent_validation_preflight(**config)
    b = build_independent_validation_preflight(**deepcopy(config))
    assert a == b
    assert len(a["protocol_fingerprint"]) == 64


def test_both_independent_intervals_required_and_latest_is_not_integrity():
    config = fixture()
    cutoff = datetime(2034, 1, 1, tzinfo=timezone.utc)
    config["latest_by_interval"] = {1: cutoff, 5: None}
    assert build_independent_validation_preflight(
        **config
    )["reason"] == "waiting_for_new_independent_history"
    config["latest_by_interval"][5] = cutoff
    result = build_independent_validation_preflight(**config)
    assert result["reason"] == "fresh_timestamps_not_continuity_or_candidate_proof"
    assert result["status"] == "blocked"
    assert result["eligible_for_validation_queue"] is False


def test_source_and_hypothesis_policy_must_agree():
    for kind in (
        "source_experiment_id",
        "policy",
        "source_strategy",
        "hindsight",
        "future_temporal",
        "incomplete",
    ):
        config = fixture()
        if kind == "source_experiment_id":
            config["source_experiment"]["id"] = uuid4()
        elif kind == "policy":
            config["hypothesis"]["proposal"]["execution_authority"] = True
        elif kind == "source_strategy":
            config["source_experiment"]["strategy_type"] = "trend_pullback_v1"
        elif kind == "hindsight":
            config["hypothesis"]["proposal"]["no_hindsight_regime_filter"] = False
        elif kind == "future_temporal":
            config["source_experiment"]["evaluation_end"] = "2026-06-01T00:00:00Z"
        elif kind == "incomplete":
            config["source_experiment"]["status"] = "running"
        item = build_independent_validation_preflight(**config)
        assert item["status"] == "blocked", kind
        assert "protocol_fingerprint" not in item, kind


def test_missing_created_at_or_naive_dates_fail_closed():
    for variant in ("missing", "naive"):
        config = fixture()
        config["hypothesis"]["created_at"] = (
            None if variant == "missing" else datetime(2026, 10, 12)
        )
        assert build_independent_validation_preflight(
            **config
        )["reason"] == "unverifiable_source_temporal_boundary"


def test_newer_experiment_cutoff_takes_precedence():
    config = fixture()
    config["source_experiment"]["evaluation_end"] = "2026-11-05T00:00:00+00:00"
    result = build_independent_validation_preflight(**config)
    assert result["independent_start"] == "2026-11-06T00:00:00+00:00"


def test_invalid_window_floors_fail_closed():
    for key, value in [
        ("train_days", 0), ("test_days", -3), ("min_windows", 1),
        ("embargo_days", -1), ("min_windows", True),
    ]:
        config = fixture()
        config[key] = value
        assert build_independent_validation_preflight(
            **config
        )["reason"] == "invalid_unchanged_validation_floors"


class FakeHypotheses:
    def __init__(self, hypotheses, latest):
        self.hypotheses = hypotheses
        self.latest = latest
        self.coverage_queries = []

    async def candidate_precommit(self, *, hypothesis_id):
        hypothesis = next((h for h in self.hypotheses if h["id"] == hypothesis_id), None)
        if hypothesis is None:
            return None
        item = build_historical_candidate_precommit(
            hypothesis=hypothesis,
            parameter="entry_threshold",
            direction="increase",
            child_value="0.30",
        )
        item["id"] = hypothesis_id + 100
        item["committed_at"] = hypothesis["created_at"] + timedelta(minutes=10)
        return item

    async def recent_hypotheses(self):
        return self.hypotheses

    async def latest_historical_candles(self, *, symbol):
        self.coverage_queries.append(symbol)
        return self.latest


class FakeExperiments:
    def __init__(self, experiment):
        self.experiment = experiment
        self.requests = []

    async def get_experiment(self, *, experiment_id):
        self.requests.append(experiment_id)
        return self.experiment


def test_bounded_worker_preflight_never_enqueues_or_executes():
    f = fixture()
    other = deepcopy(f["hypothesis"])
    other["id"] = 18
    other["identity_fingerprint"] = "another"
    repo = FakeHypotheses([f["hypothesis"], other], f["latest_by_interval"])
    research = FakeExperiments(f["source_experiment"])
    settings = SimpleNamespace(
        research_walk_forward_train_days=365,
        research_walk_forward_test_days=90,
        research_challenger_min_windows=4,
        research_walk_forward_embargo_days=7,
    )
    result = asyncio.run(run_independent_validation_preflight_once(
        settings=settings,
        hypotheses_repository=repo,
        research_repository=research,
    ))
    assert result["reviewed"] == 2
    assert result["waiting_for_history"] == 2
    assert result["blocked"] == 2
    assert result["queued"] == 0
    assert result["jobs_started"] == 0
    assert repo.coverage_queries == ["BTC/USD"]
    assert len(research.requests) == 2


def test_empty_ledger_is_noop():
    f = fixture()
    repo = FakeHypotheses([], f["latest_by_interval"])
    research = FakeExperiments(f["source_experiment"])
    settings = SimpleNamespace(
        research_walk_forward_train_days=365,
        research_walk_forward_test_days=90,
        research_challenger_min_windows=4,
        research_walk_forward_embargo_days=7,
    )
    assert asyncio.run(run_independent_validation_preflight_once(
        settings=settings,
        hypotheses_repository=repo,
        research_repository=research,
    )) == {
        "reviewed": 0,
        "waiting_for_history": 0,
        "blocked": 0,
        "queued": 0,
        "jobs_started": 0,
        "protocols": [],
    }


def test_no_precommit_never_admits_historical_history():
    config = fixture()
    config["precommit"] = None
    result = build_independent_validation_preflight(**config)
    assert result["reason"] == "missing_or_invalid_frozen_candidate_precommit"
    assert result["eligible_for_validation_queue"] is False


def test_precommit_after_hypothesis_moves_frozen_boundary_forward():
    config = fixture()
    config["precommit"]["committed_at"] = datetime(2026, 11, 5, tzinfo=timezone.utc)
    result = build_independent_validation_preflight(**config)
    assert result["independent_start"] == "2026-11-06T00:00:00+00:00"
    assert result["candidate_parameter"] == "entry_threshold"
    assert result["candidate_parent_fingerprint"] != result["candidate_child_fingerprint"]


def test_precommit_drift_rejected_even_with_new_market_history():
    config = fixture()
    config["precommit"]["identity_fingerprint"] = "0" * 64
    config["latest_by_interval"] = {
        1: datetime(2034, 1, 1, tzinfo=timezone.utc),
        5: datetime(2034, 1, 1, tzinfo=timezone.utc),
    }
    result = build_independent_validation_preflight(**config)
    assert result["reason"] == "missing_or_invalid_frozen_candidate_precommit"
    assert "protocol_fingerprint" not in result


def test_backdated_precommit_cannot_claim_untouched_history():
    config = fixture()
    config["precommit"]["committed_at"] = datetime(2026, 10, 1, tzinfo=timezone.utc)
    result = build_independent_validation_preflight(**config)
    assert result["reason"] == "unverifiable_precommit_temporal_boundary"
