"""The loss-only research preflight validates data, not calendar completeness.

Natural no-trade 1m gaps are allowed when recorded 5m volume and trade counts
reconcile. No DB, historical experiment or broker is called by these tests.
"""
from __future__ import annotations

import asyncio
from uuid import uuid4

from app.services.loss_research_history_preflight import (
    evaluate_loss_history_audit,
    run_loss_history_preflight,
)


def _audit(**updates):
    row = {
        "five_minute_candles": 8627,
        "one_minute_buckets": 8627,
        "missing_one_minute_buckets": 0,
        "missing_five_minute_buckets": 0,
        "trade_count_mismatches": 0,
        "volume_mismatches": 0,
        "absent_but_reconciled_minutes": 4285,
    }
    row.update(updates)
    return row


def _plan():
    return {
        "research_budget": {"version": "bounded-loss-only-research-v1"},
        "symbols": ["BTC/USD", "ETH/USD"],
        "periods": {
            "discovery": {
                "evaluation_start": "2022-04-19T00:00:00+00:00",
                "evaluation_end": "2024-05-25T00:00:00+00:00",
            },
            "holdout": {
                "evaluation_start": "2024-05-25T00:00:00+00:00",
                "evaluation_end": "2026-07-01T00:00:00+00:00",
            },
        },
    }


def test_recorded_empty_minutes_are_not_an_integrity_failure():
    row = evaluate_loss_history_audit(symbol="ETH/USD", audit=_audit())
    assert row["status"] == "ready"
    assert row["absent_but_reconciled_minutes"] == 4285
    assert row["blockers"] == []


def test_missing_one_minute_bucket_blocks_replay():
    row = evaluate_loss_history_audit(
        symbol="ETH/USD", audit=_audit(missing_one_minute_buckets=1),
    )
    assert row["status"] == "blocked"
    assert "missing_one_minute_buckets:1" in row["blockers"]


def test_trade_or_volume_mismatch_blocks_replay():
    for key in ("trade_count_mismatches", "volume_mismatches",
                "missing_five_minute_buckets"):
        row = evaluate_loss_history_audit(
            symbol="BTC/USD", audit=_audit(**{key: 3}),
        )
        assert row["status"] == "blocked"
        assert f"{key}:3" in row["blockers"]


def test_unavailable_or_negative_aggregates_fail_closed():
    bad = evaluate_loss_history_audit(
        symbol="ETH/USD", audit={"five_minute_candles": 1}
    )
    assert bad["status"] == "blocked"
    assert bad["blockers"] == ["historical_integrity_aggregation_missing"]
    negative = evaluate_loss_history_audit(
        symbol="ETH/USD", audit=_audit(trade_count_mismatches=-1),
    )
    assert negative["status"] == "blocked"


def test_both_symbols_are_checked_over_identical_frozen_window():
    class Repository:
        def __init__(self):
            self.calls = []

        async def audit_historical_1m_5m_integrity(self, **kwargs):
            self.calls.append(kwargs)
            return _audit()

    async def go():
        repo = Repository()
        result = await run_loss_history_preflight(
            plan=_plan(), database_url="", repository=repo
        )
        return result, repo.calls

    result, calls = asyncio.run(go())
    assert result["status"] == "ready"
    assert [c["symbol"] for c in calls] == ["BTC/USD", "ETH/USD"]
    assert all(c["exchange"] == "kraken" for c in calls)
    assert len({c["start"] for c in calls}) == 1
    assert len({c["end"] for c in calls}) == 1
    assert result["live_authority"] is False


def test_bad_eth_blocks_entire_plan_without_selective_symbol_research():
    class Repository:
        async def audit_historical_1m_5m_integrity(self, **kwargs):
            return _audit(
                volume_mismatches=2 if kwargs["symbol"] == "ETH/USD" else 0
            )

    result = asyncio.run(run_loss_history_preflight(
        plan=_plan(), database_url="", repository=Repository(),
    ))
    assert result["status"] == "blocked"
    assert result["blockers"] == ["ETH/USD:volume_mismatches:2"]


def test_audit_failure_blocks_instead_of_silently_proceeding():
    class Repository:
        async def audit_historical_1m_5m_integrity(self, **kwargs):
            raise TimeoutError("historical DB busy")

    result = asyncio.run(run_loss_history_preflight(
        plan=_plan(), database_url="", repository=Repository(),
    ))
    assert result["status"] == "blocked"
    assert len(result["blockers"]) == 2
    assert all("historical_audit_error:TimeoutError" in x
               for x in result["blockers"])


def test_non_loss_research_does_not_run_expensive_audit():
    result = asyncio.run(run_loss_history_preflight(
        plan={"symbols": ["BTC/USD"]}, database_url="",
    ))
    assert result["status"] == "not_applicable"


def test_research_runner_blocks_before_any_expensive_experiment(monkeypatch):
    import app.services.autonomous_parameter_evolution as evolution
    from app.services.autonomous_parameter_evolution import (
        AutonomousParameterEvolutionBlocked, run_parameter_evolution,
    )
    from tests.test_bounded_loss_research_budget import _candidate, _settings

    candidate = _candidate()
    run = {
        "id": uuid4(),
        "source_candidate_id": candidate["id"],
        "hypothesis_identity_fingerprint":
            candidate["hypothesis"]["autonomous_evolution"][
                "hypothesis_identity_fingerprint"
            ],
    }

    class Candidates:
        async def get_candidate(self, *, candidate_id):
            assert candidate_id == candidate["id"]
            return candidate

        async def update_candidate_status(self, **kwargs):
            raise AssertionError("candidate must not change if data fail audit")

    class Evolution:
        def __init__(self):
            self.stages = []

        async def save_artifact(self, **kwargs):
            self.stages.append((kwargs["stage"], kwargs["artifact"]))

    async def fail_audit(**kwargs):
        return {
            "status": "blocked",
            "blockers": ["ETH/USD:trade_count_mismatches:3"],
        }

    async def no_replay(**kwargs):
        raise AssertionError("historical replay must not start")

    monkeypatch.setattr(evolution, "run_loss_history_preflight", fail_audit)
    repo = Evolution()

    async def run_once():
        return await run_parameter_evolution(
            evolution_run=run, settings=_settings(), worker_id="test-worker",
            evolution_repository=repo, candidate_repository=Candidates(),
            research_results_repository=object(), learning_repository=object(),
            evidence_repository=object(), executor=no_replay,
        )

    import pytest
    with pytest.raises(
        AutonomousParameterEvolutionBlocked,
        match="loss_only_historical_integrity_blocked",
    ):
        asyncio.run(run_once())
    assert [stage for stage, _ in repo.stages] == [
        "p1_plan", "p1_historical_integrity",
    ]
    assert repo.stages[-1][1]["status"] == "blocked"
