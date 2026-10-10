"""Research-only, fail-closed PAPER parent provenance recovery regression tests."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from uuid import uuid4

import pytest

from app.services.knowledge_bank import canonical_fingerprint
from app.services.paper_parent_cohort_recovery import plan_paper_parent_cohort_recovery
from app.services.paper_entry_parent_provenance import (
    hydrate_missing_entry_genomes,
    recover_entry_genome_from_decisions,
)
from app.services.strategy_baseline import get_strategy_baseline


AGENT_ID = str(uuid4())
CLOSED = datetime(2026, 8, 1, 12, tzinfo=timezone.utc)


def sample(*, genome=None):
    genome = genome if genome is not None else get_strategy_baseline("momentum-day").genome
    decision_id = str(uuid4())
    row = {
        "id": str(uuid4()),
        "lineage": "momentum-day",
        "symbol": "ETH/USD",
        "agent_id": AGENT_ID,
        "outcome": "loss",
        "closed_at": CLOSED,
        "entry_decision_ids": [decision_id],
        "entry_genome": {},
        "entry_strategy_snapshot": {},
        "entry_genome_fingerprint": canonical_fingerprint(genome),
    }
    decision = {
        "expected_decision_id": decision_id,
        "decision_id": decision_id,
        "decision_agent_id": AGENT_ID,
        "decision_symbol": "ETH/USD",
        "decision_action": "buy",
        "decision_at": CLOSED - timedelta(minutes=35),
        "decision_strategy_snapshot": {"agent_genome": deepcopy(genome)},
        "decision_genome_fingerprint": canonical_fingerprint(genome),
        "decision_strategy_version_id": None,
    }
    return row, decision


def test_original_entry_decision_recovers_exact_frozen_genome_only():
    baseline = get_strategy_baseline("momentum-day")
    genome = deepcopy(baseline.genome)
    genome.pop("entry_cash_pct")
    outcome, decision = sample(genome=genome)
    verdict = recover_entry_genome_from_decisions(
        observation=outcome, decision_rows=[decision],
    )
    assert verdict["status"] == "verified"
    assert verdict["genome"] == genome
    assert verdict["source"] == "persisted_original_entry_decision_strategy_snapshot"
    assert verdict["database_mutation"] is False


@pytest.mark.parametrize("change, expected_reason", [
    ({"decision_agent_id": str(uuid4())}, "entry_decision_agent_mismatch"),
    ({"decision_symbol": "BTC/USD"}, "entry_decision_symbol_mismatch"),
    ({"decision_action": "sell"}, "entry_decision_action_mismatch"),
    ({"decision_at": CLOSED + timedelta(minutes=1)}, "entry_decision_after_trade_closed"),
    ({"decision_strategy_snapshot": {}}, "original_entry_decision_genome_missing"),
    ({"decision_genome_fingerprint": "f" * 64}, "decision_genome_fingerprint_conflict"),
    ({"decision_id": None}, "entry_decision_missing"),
])
def test_conflicting_or_incomplete_decision_is_never_reconstructed(change, expected_reason):
    outcome, decision = sample()
    decision.update(change)
    verdict = recover_entry_genome_from_decisions(
        observation=outcome, decision_rows=[decision],
    )
    assert verdict["status"] == "blocked"
    assert verdict["reason"] == expected_reason


def test_missing_or_duplicate_decision_links_fail_closed():
    observation, decision = sample()
    observation["entry_decision_ids"] = []
    assert recover_entry_genome_from_decisions(
        observation=observation, decision_rows=[]
    )["status"] == "blocked"
    observation["entry_decision_ids"] = [decision["decision_id"]] * 2
    assert recover_entry_genome_from_decisions(
        observation=observation, decision_rows=[decision]
    )["status"] == "blocked"


def test_mixed_multientry_strategy_is_blocked():
    outcome, first = sample()
    second = deepcopy(first)
    second_id = str(uuid4())
    second["decision_id"] = second_id
    second["expected_decision_id"] = second_id
    other = deepcopy(first["decision_strategy_snapshot"]["agent_genome"])
    other["entry_threshold"] = 0.95
    second["decision_strategy_snapshot"]["agent_genome"] = other
    second["decision_genome_fingerprint"] = canonical_fingerprint(other)
    outcome["entry_decision_ids"].append(second_id)
    result = recover_entry_genome_from_decisions(
        observation=outcome, decision_rows=[first, second],
    )
    assert result["reason"] == "mixed_genomes_in_entry_decisions"


def test_recorded_outcome_identity_cannot_be_overridden():
    outcome, decision = sample()
    outcome["entry_genome_fingerprint"] = "e" * 64
    assert recover_entry_genome_from_decisions(
        observation=outcome, decision_rows=[decision],
    )["reason"] == "outcome_genome_fingerprint_conflict"


def test_seventeen_legacy_episodes_can_regain_provenance_without_mutating_database():
    legacy_genome = deepcopy(get_strategy_baseline("momentum-day").genome)
    legacy_genome.pop("entry_cash_pct")
    cases = [sample(genome=legacy_genome) for _ in range(17)]
    outcomes = [case[0] for case in cases]
    for row in outcomes[:11]:
        row["entry_genome"] = deepcopy(legacy_genome)
    by_id = {str(row["id"]): [decision] for row, decision in cases}
    original_missing = [dict(row) for row in outcomes[11:]]

    class Repo:
        async def get_paper_entry_decision_provenance(self, *, outcome_ids):
            return {str(id_): by_id[str(id_)] for id_ in outcome_ids}

    hydrated, report = asyncio.run(hydrate_missing_entry_genomes(
        repository=Repo(), observations=outcomes,
    ))
    assert report["verified"] == 6
    assert report["blocked_reasons"] == {}
    assert all(not row["entry_genome"] for row in outcomes[11:])
    assert all(row["entry_genome"] for row in hydrated)
    assert all("entry_genome_recovery" in row for row in hydrated[11:])
    assert all(not row["entry_genome"] for row in original_missing)
    plan = plan_paper_parent_cohort_recovery(
        lineage="momentum-day", observations=hydrated,
        allow_fully_verified_rehydration=report["verified"] > 0,
    )
    # The whole now-consistent 17-trade sample is accepted by existing
    # parent checks, so normal research must run on this rehydrated dataset.
    assert plan["status"] == "recoverable"
    assert len(plan["selected_observations"]) == 17
    assert plan["cohorts"][0]["status"] == "faithful_enough_samples"


def test_missing_original_snapshot_remains_blocked():
    outcome, decision = sample()
    decision["decision_strategy_snapshot"] = {}
    class Repo:
        async def get_paper_entry_decision_provenance(self, *, outcome_ids):
            return {str(outcome_ids[0]): [decision]}
    recovered, report = asyncio.run(hydrate_missing_entry_genomes(
        repository=Repo(), observations=[outcome],
    ))
    assert report["verified"] == 0
    assert report["blocked_reasons"]["original_entry_decision_genome_missing"] == 1
    assert recovered[0]["entry_genome"] == {}


def test_original_decision_strategy_version_disagreement_is_blocked():
    outcome, first = sample()
    second = deepcopy(first)
    second_id = str(uuid4())
    second["expected_decision_id"] = second_id
    second["decision_id"] = second_id
    first["decision_strategy_version_id"] = str(uuid4())
    second["decision_strategy_version_id"] = str(uuid4())
    outcome["entry_decision_ids"].append(second_id)
    assert recover_entry_genome_from_decisions(
        observation=outcome, decision_rows=[first, second],
    )["reason"] == "entry_decision_strategy_version_conflict"
