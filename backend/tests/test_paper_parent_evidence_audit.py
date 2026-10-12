"""Read-only historical provenance inventory, not outcome-based admission."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import timedelta

import pytest

from app.services.paper_parent_evidence_audit import (
    AUDIT_VERSION,
    audit_paper_parent_evidence,
)
from tests.test_paper_entry_parent_provenance import CLOSED, sample


def _fixture():
    known, known_decision = sample()
    original, unrecoverable_decision = sample()
    recovered, verifiable_decision = sample()

    known["entry_genome"] = deepcopy(known_decision["decision_strategy_snapshot"]["agent_genome"])
    known["opened_at"] = CLOSED - timedelta(days=2)
    original["opened_at"] = CLOSED - timedelta(days=1)
    unrecoverable_decision["decision_strategy_snapshot"] = {}
    recovered["opened_at"] = CLOSED - timedelta(minutes=40)

    return (
        [known, original, recovered],
        {
            original["id"]: [unrecoverable_decision],
            recovered["id"]: [verifiable_decision],
        },
    )


class Repository:
    def __init__(self, rows, decisions, epoch):
        self.rows = rows
        self.decisions = decisions
        self.epoch = epoch
        self.reads = []

    async def get_paper_observations(self, *, lineage, symbol):
        self.reads.append("observations")
        assert lineage == "momentum-day" and symbol == "ETH/USD"
        return self.rows

    async def get_paper_entry_decision_provenance(self, *, outcome_ids):
        self.reads.append("original_decisions")
        return {str(item): self.decisions.get(str(item), []) for item in outcome_ids}

    async def get_latest_paper_parent_epoch(self, *, lineage, symbol):
        self.reads.append("epoch_read")
        return self.epoch

    async def get_paper_parent_epoch_coverage(self, *, lineage, symbol, started_at):
        self.reads.append("coverage_read")
        assert started_at == self.epoch
        return {
            "closed_episodes": 1,
            "missing_outcomes": 0,
            "mismatched_outcomes": 0,
            "buy_missing_provenance": 0,
            "unlinked_fills": 0,
        }


def _audit(repo):
    return asyncio.run(audit_paper_parent_evidence(
        repository=repo, lineage="momentum-day", symbol="ETH/USD",
    ))


def test_census_keeps_unattributable_losses_and_prospective_boundary():
    rows, decisions = _fixture()
    epoch = CLOSED - timedelta(hours=1)
    repo = Repository(rows, decisions, epoch)
    audit = _audit(repo)

    assert audit["version"] == AUDIT_VERSION
    assert audit["total_outcomes"] == 3
    assert audit["evidence_counts"] == {
        "recorded_outcome_genome": 1,
        "verified_original_decision_readthrough": 1,
        "unattributable": 1,
    }
    assert audit["source_blockers"] == {
        "original_entry_decision_genome_missing": 1,
    }
    assert audit["parent_cohort_status"] == "blocked"
    assert audit["parent_cohort_reason"] == "missing_trade_parent_provenance"
    assert audit["prospective_epoch"]["counts"]["before_epoch"] == 2
    assert audit["prospective_epoch"]["counts"]["prospective"] == 1
    assert audit["prospective_epoch"]["research_eligibility"] == (
        "requires_existing_prospective_parent_gate"
    )
    assert {item["outcome_id"] for item in audit["outcomes"]} == {
        item["id"] for item in rows
    }
    gap = next(item for item in audit["outcomes"] if item["evidence_status"] == "unattributable")
    assert gap["outcome_id"] == rows[1]["id"]
    assert gap["unattributable_reason"] == "original_entry_decision_genome_missing"
    assert gap["entry_fingerprint_present"] is True
    assert rows[2]["entry_genome"] == {}  # Read-through is in-memory only.
    assert repo.reads == [
        "observations", "original_decisions", "epoch_read", "coverage_read",
    ]
    assert audit["selection_by_pnl"] is False
    assert audit["historical_parent_imputation"] is False
    assert audit["database_mutation"] is False
    assert audit["paper_execution_authority"] is False
    assert audit["live_execution_authority"] is False


def test_census_is_independent_of_returns_profitability_and_order():
    rows, decisions = _fixture()
    epoch = CLOSED - timedelta(hours=1)
    original = _audit(Repository(rows, decisions, epoch))
    altered = deepcopy(rows)
    altered[0]["outcome"] = "win"
    altered[1]["net_trade_pnl_usd"] = 999999999
    altered[2]["outcome"] = "loss"
    altered.reverse()
    again = _audit(Repository(altered, decisions, epoch))
    assert original["ledger_fingerprint"] == again["ledger_fingerprint"]
    assert original["outcomes"] == again["outcomes"]
    assert original["source_blockers"] == again["source_blockers"]


def test_census_does_not_enrol_an_epoch_if_missing():
    rows, decisions = _fixture()
    repo = Repository(rows, decisions, None)
    report = _audit(repo)
    assert report["prospective_epoch"]["status"] == "not_registered"
    assert report["prospective_epoch"]["coverage"] is None
    assert report["prospective_epoch"]["counts"]["no_registered_epoch"] == 3
    assert "coverage_read" not in repo.reads


def test_census_keeps_unknown_date_outside_future_verified_cohort():
    rows, decisions = _fixture()
    rows[2].pop("opened_at")
    audit = _audit(Repository(rows, decisions, CLOSED - timedelta(hours=1)))
    assert audit["prospective_epoch"]["counts"]["unknown_open_time"] == 1
    entry = next(item for item in audit["outcomes"] if item["outcome_id"] == rows[2]["id"])
    assert entry["epoch_scope"] == "unknown_open_time"


def test_census_rejects_duplicate_outcomes_without_silent_deduplication():
    rows, decisions = _fixture()
    rows.append(deepcopy(rows[0]))
    with pytest.raises(ValueError, match="Duplicate PAPER outcome ids"):
        _audit(Repository(rows, decisions, None))


def test_census_unavailable_provenance_source_is_explicit():
    rows, _ = _fixture()

    class NoDecisionRepository:
        async def get_paper_observations(self, *, lineage, symbol):
            return rows

        async def get_latest_paper_parent_epoch(self, *, lineage, symbol):
            return None

    report = _audit(NoDecisionRepository())
    assert report["evidence_counts"]["unattributable"] == 2
    assert report["source_blockers"]["provenance_repository_unavailable"] == 2
    assert len(report["outcomes"]) == 3
