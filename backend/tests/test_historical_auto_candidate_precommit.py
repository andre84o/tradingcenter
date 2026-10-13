from __future__ import annotations

import asyncio
from copy import deepcopy
from decimal import Decimal
from uuid import uuid4

import pytest

from app.services.historical_auto_candidate_precommit import (
    AUTO_SELECTION_POLICY_VERSION,
    propose_bounded_auto_candidate,
    run_auto_historical_candidate_precommit_once,
)
from app.services.historical_candidate_precommit import (
    HistoricalCandidatePrecommitBlocked,
    build_historical_candidate_precommit,
)
from app.services.historical_research_discovery import DISCOVERY_VERSION


def source(symbol: str = "BTC/USD", lineage: str = "momentum-day"):
    return {
        "id": 5 if symbol == "BTC/USD" else 6,
        "identity_fingerprint": uuid4().hex * 2,
        "source_experiment_id": uuid4(),
        "symbol": symbol,
        "lineage": lineage,
        "strategy_type": "weighted_signal_v1",
        "hypothesis_kind": "retrospective_regime_underperformance",
        "evidence": {
            "version": DISCOVERY_VERSION,
            "source_reuse_as_holdout_prohibited": True,
            "retrospective_regime_labels_only": True,
            "source_window_count": 24,
            "selected_regime": {
                "trend": "bear",
                "volatility": "high",
                "windows": 3,
                "trade_count": 12,
                "profitable_windows": 0,
                "mean_return_pct": "-8.3",
            },
        },
        "proposal": {
            "status": "unvalidated_research_hypothesis",
            "no_hindsight_regime_filter": True,
            "precommitted_signal_required": True,
            "no_automatic_backtest": True,
            "execution_authority": False,
            "paper_authority": False,
            "live_authority": False,
        },
    }


def test_one_predeclared_registry_step_and_no_execution_authority():
    hypothesis = source()
    proposal = propose_bounded_auto_candidate(hypothesis=hypothesis)
    assert proposal["version"] == AUTO_SELECTION_POLICY_VERSION
    assert proposal["parameter"] == "entry_threshold"
    assert proposal["direction"] == "increase"
    assert Decimal(proposal["child_value"]) == Decimal("0.273")
    assert proposal["selection_trial_count"] == 1
    assert proposal["expected_profit"] is None
    assert proposal["historical_selection_is_independent_evidence"] is False
    assert proposal["requires_future_unseen_validation"] is True
    assert proposal["queue_authority"] is False
    assert proposal["execution_authority"] is False
    assert proposal["paper_authority"] is False
    assert proposal["live_authority"] is False
    frozen = build_historical_candidate_precommit(
        hypothesis=hypothesis,
        parameter=proposal["parameter"],
        direction=proposal["direction"],
        child_value=proposal["child_value"],
    )
    assert frozen["identity_fingerprint"] == proposal["identity_fingerprint"]


def test_retrospective_regime_cannot_select_a_parameter_or_value():
    hypothesis = source()
    base = propose_bounded_auto_candidate(hypothesis=hypothesis)
    changed = deepcopy(hypothesis)
    changed["evidence"]["selected_regime"].update({
        "trend": "bull", "volatility": "normal",
        "mean_return_pct": "-300", "trade_count": 900,
    })
    assert propose_bounded_auto_candidate(hypothesis=changed) == base


@pytest.mark.parametrize("field,value", [
    ("version", "unknown"),
    ("retrospective_regime_labels_only", False),
    ("source_window_count", 1),
    ("selected_regime", {}),
])
def test_bad_evidence_fails_closed(field, value):
    hypothesis = source()
    hypothesis["evidence"][field] = value
    with pytest.raises(HistoricalCandidatePrecommitBlocked):
        propose_bounded_auto_candidate(hypothesis=hypothesis)


def test_no_backtest_authority_and_hindsight_rule_mandatory():
    hypothesis = source()
    for field, value in [
        ("no_automatic_backtest", False),
        ("precommitted_signal_required", False),
        ("paper_authority", True),
    ]:
        invalid = deepcopy(hypothesis)
        invalid["proposal"][field] = value
        with pytest.raises(HistoricalCandidatePrecommitBlocked):
            propose_bounded_auto_candidate(hypothesis=invalid)


def test_no_unsupported_strategy_or_unsupported_parent():
    hypothesis = source(lineage="nonexistent-seed")
    with pytest.raises(HistoricalCandidatePrecommitBlocked):
        propose_bounded_auto_candidate(hypothesis=hypothesis)
    hypothesis = source()
    hypothesis["strategy_type"] = "trend_pullback_v1"
    with pytest.raises(HistoricalCandidatePrecommitBlocked):
        propose_bounded_auto_candidate(hypothesis=hypothesis)


class FakeLedger:
    def __init__(self, items):
        self.items = items
        self.calls = 0

    async def recent_hypotheses(self, *, limit):
        self.calls += 1
        assert limit == 10
        return self.items


class FakeCandidates:
    def __init__(self, *, quotas=None):
        self.items = {}
        self.quotas = quotas or {}
        self.calls = []

    async def get_for_hypothesis(self, *, hypothesis_id):
        return self.items.get(hypothesis_id)

    async def create_auto_bounded(self, **kwargs):
        self.calls.append(kwargs)
        return self.quotas.get(kwargs["hypothesis_id"], "created")


def test_disabled_flag_is_strict_noop_even_with_pending_hypotheses():
    ledger = FakeLedger([source()])
    candidates = FakeCandidates()
    result = asyncio.run(run_auto_historical_candidate_precommit_once(
        hypotheses_repository=ledger, candidate_repository=candidates,
        enabled=False,
    ))
    assert result["created"] == 0
    assert result["queued"] == 0
    assert ledger.calls == 0
    assert candidates.calls == []


def test_bounded_admission_limits_and_quota_stop_no_historical_jobs():
    first, second = source("BTC/USD"), source("ETH/USD")
    third = source("ETH/USD")
    third["id"] = 7
    ledger = FakeLedger([first, second, third])
    candidates = FakeCandidates(quotas={7: "quota_blocked"})
    result = asyncio.run(run_auto_historical_candidate_precommit_once(
        hypotheses_repository=ledger, candidate_repository=candidates,
        enabled=True,
    ))
    assert result == {
        "created": 2, "existing": 0, "ineligible": 0,
        "quota_blocked": 1, "errors": 0,
        "queued": 0, "jobs_started": 0,
    }
    assert len(candidates.calls) == 3
    assert all(
        call["max_per_24h"] == 2
        for call in candidates.calls
    )


def test_ineligible_does_not_block_other_source():
    first = source(lineage="not-seed")
    other = source("ETH/USD")
    ledger = FakeLedger([first, other])
    candidates = FakeCandidates()
    result = asyncio.run(run_auto_historical_candidate_precommit_once(
        hypotheses_repository=ledger, candidate_repository=candidates,
        enabled=True,
    ))
    assert result["created"] == 1
    assert result["ineligible"] == 1
    assert len(candidates.calls) == 1
