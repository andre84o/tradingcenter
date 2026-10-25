"""Operator close of one PAPER agent's positions (scripts/close_agent_positions.py)."""

import asyncio
import importlib.util
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("close_agent_positions", ROOT / "scripts/close_agent_positions.py")
script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(script)


class Repo:
    def __init__(self, positions):
        self.positions = list(positions)

    async def get_active_agents(self):
        return [{"id": "rut", "agent_number": 3, "full_name": "Rut Isaksson", "lineage": "balanced-day"},
                {"id": "ellen", "agent_number": 4}]

    async def get_open_positions(self, agent_id):
        return self.positions if agent_id == "rut" else [{"symbol": "BTC/USD"}]


def args(**values):
    base = dict(agent_number=3, operator="andre", reason="switch to #280", operator_approved=False)
    base.update(values)
    return Namespace(**base)


def test_dry_run_lists_the_positions_and_closes_nothing():
    calls = []

    async def close_all(**kwargs):
        calls.append(kwargs)
        return True

    repo = Repo([{"symbol": "ETH/USD", "quantity": "0.0083"}])
    report = asyncio.run(script.run(args(), repository=repo, close_all=close_all))
    assert report["written"] is False and calls == []
    assert report["open_positions"][0]["symbol"] == "ETH/USD" and report["refusals"] == []


def test_approved_close_goes_through_the_colonys_forced_exit_for_that_agent_only():
    calls = []
    repo = Repo([{"symbol": "ETH/USD", "quantity": "0.0083"}])

    async def close_all(**kwargs):
        calls.append(kwargs)
        repo.positions = []
        return True

    report = asyncio.run(script.run(args(operator_approved=True), repository=repo, close_all=close_all))
    assert report["written"] is True and report["flat"] is True and report["remaining_positions"] == []
    [call] = calls
    assert call["agent"]["id"] == "rut"
    assert call["forced_exit_reason"] == "operator_close:andre:switch to #280"


def test_refusals():
    async def close_all(**kwargs):
        raise AssertionError("must not close")

    flat = asyncio.run(script.run(args(operator_approved=True), repository=Repo([]), close_all=close_all))
    assert flat["refusals"] == ["no_open_positions"] and flat["written"] is False
    missing = asyncio.run(script.run(args(agent_number=9, operator_approved=True), repository=Repo([]),
                                     close_all=close_all))
    assert missing["refusals"] == ["agent_not_active"]
    short = asyncio.run(script.run(args(reason="x", operator_approved=True),
                                   repository=Repo([{"symbol": "ETH/USD"}]), close_all=close_all))
    assert "reason_must_be_at_least_5_characters" in short["refusals"]
