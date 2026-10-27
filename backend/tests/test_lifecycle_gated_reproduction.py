"""S2: gated reproduction (LIFECYCLE_GATED_REPRODUCTION_ENABLED).

docs/self-improving-system-plan.md, "S2. Stäng sidodörrarna". With the flag
off nothing changes: an agent over the reproduction threshold clones a
mutated child. With it on, neither lifecycle path clones: the agent keeps
trading and strategy evolution reaches PAPER only through the validated
Challenger path.
"""
import asyncio
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.workers import colony

AGENT = {
    "id": "00000000-0000-0000-0000-0000000000b1",
    "generation": 0,
    "birth_capital_usd": "1000",
    "net_equity_usd": "3500",
    "genome": {"risk_per_trade_pct": 0.01, "entry_threshold": 0.3},
    "lifecycle_state": "ACTIVE",
}


class FakeRepository:
    def __init__(self):
        self.clones = []
        self.account_reads = 0

    async def get_agent(self, agent_id):
        return dict(AGENT)

    async def get_account(self, agent_id):
        self.account_reads += 1
        return {"cash_balance_usd": "5000", "reserved_margin_usd": "0",
                "insolvency_deficit_usd": "0"}

    async def clone_agent(self, *, parent_id, child_genome):
        self.clones.append(child_genome)
        return "child-1"

    async def refresh_agent_equity(self, *, agent, exchange):
        return None

    # Lifecycle v1 repository surface
    async def get_lifecycle_outcomes(self, *, agent_id):
        return []

    async def apply_lifecycle_transition(self, **_):
        raise AssertionError("no transition expected")

    async def update_probation_evidence_status(self, **_):
        return None


def settings(gated):
    return SimpleNamespace(lifecycle_gated_reproduction_enabled=gated)


def run_legacy(gated):
    repository = FakeRepository()
    result = asyncio.run(colony._process_legacy_lifecycle(
        repository=repository, agent=dict(AGENT), exchange="kraken", settings=settings(gated),
    ))
    return result, repository


@pytest.fixture
def v1_eligible(monkeypatch):
    evaluation = SimpleNamespace(
        probation_evidence_status=None, transition_applied=False, to_state=None,
    )
    monkeypatch.setattr(colony, "evaluate_lifecycle_v1", lambda **_: evaluation)
    monkeypatch.setattr(colony, "reproduction_eligible_v1", lambda **_: True)


def run_v1(gated):
    repository = FakeRepository()
    result = asyncio.run(colony._process_lifecycle_v1(
        repository=repository, agent=dict(AGENT), exchange="kraken", settings=settings(gated),
    ))
    return result, repository


def test_legacy_path_unchanged_when_the_flag_is_off():
    result, repository = run_legacy(False)
    assert result == "reproduced:child-1" and len(repository.clones) == 1


def test_legacy_path_never_clones_when_gated():
    result, repository = run_legacy(True)
    assert result == colony.REPRODUCTION_GATED
    assert repository.clones == [] and repository.account_reads == 0


def test_v1_path_unchanged_when_the_flag_is_off(v1_eligible):
    result, repository = run_v1(False)
    assert result == "reproduced:child-1" and len(repository.clones) == 1


def test_v1_path_never_clones_when_gated(v1_eligible):
    result, repository = run_v1(True)
    assert result == colony.REPRODUCTION_GATED and repository.clones == []


def test_gated_result_is_not_counted_as_a_birth():
    assert not colony.REPRODUCTION_GATED.startswith("reproduced:")


def test_flag_defaults_off():
    from app.config import Settings

    assert Settings(_env_file=None).lifecycle_gated_reproduction_enabled is False
    assert colony._reproduction_gated(SimpleNamespace()) is False
    assert Decimal(AGENT["net_equity_usd"]) >= Decimal(AGENT["birth_capital_usd"]) * 3
