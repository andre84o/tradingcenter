"""Test-Robot AI proposals: parsing, periods, rerun entries and storage."""

import asyncio
import importlib.util
import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from app.ai.catalog import get_model_spec
from app.ai.providers import ProviderResult
from app.config import Settings
from app.services import research_ai_proposals as proposals

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
_spec = importlib.util.spec_from_file_location("bt2", SCRIPTS / "run_breakout_trend_v2_candidates.py")
bt2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bt2)
GENOME = next(c for c in bt2.build_candidates() if c["label"] == "A")["genome"]

ENTRY = {
    "id": "bt2-a-2021-2023-btc",
    "strategy_family": "breakout-trend-v2-1h",
    "spec_version": "v2",
    "test_period": {"start": "2021-06-01", "end": "2023-10-04"},
    "symbols": ["BTC/USD"],
    "status": "running",
}
RESULT = {
    "candidate_status": "rejected",
    "rejection_reason": "one_or_more_challenger_gates_failed",
    "evidence_level": {"evidence_level": "REJECTED"},
    "per_symbol": {"BTC/USD": {"trade_count": 0, "window_count": 5}},
    "experiments": [{"symbol": "BTC/USD", "experiment_id": str(uuid4())}],
}


class FakeProviders:
    def __init__(self, text):
        self.text = text
        self.calls = []

    async def call(self, **kwargs):
        self.calls.append(kwargs)
        return ProviderResult(
            role="research_proposal", provider="deepseek", model="deepseek-flash",
            text=self.text, input_tokens=1200, output_tokens=90, cached_tokens=0,
            search_queries=0, source_urls=[], estimated_cost_usd=Decimal("0.0003"),
        )


def test_role_and_kill_switch():
    spec = get_model_spec("research_proposal")
    assert (spec.provider, spec.model, spec.deepseek_thinking) == ("deepseek", "deepseek-flash", "disabled")
    assert Settings(_env_file=None).ai_role_enabled("research_proposal") is True
    assert Settings(_env_file=None, research_ai_proposal_enabled=False).ai_role_enabled("research_proposal") is False


def test_proposal_needed_for_rejected_or_no_trade_tests():
    assert proposals.needs_proposal("rejected", RESULT)
    no_trades = {**RESULT, "candidate_status": "validated"}
    assert proposals.needs_proposal("completed", no_trades)
    traded = {**RESULT, "per_symbol": {"BTC/USD": {"trade_count": 12}}}
    assert not proposals.needs_proposal("completed", traded)


def test_valid_proposal_is_one_allow_listed_change():
    raw = json.dumps({"forklaring": "Stoppet ligger för nära.", "parameter": "stop_min_distance_atr", "nytt_varde": 0.6})
    parsed = proposals.parse_proposal(raw, GENOME)
    assert parsed == {
        "status": "proposed",
        "explanation": "Stoppet ligger för nära.",
        "parameter": "stop_min_distance_atr",
        "proposed_value": "0.6",
        "current_value": "1",
    }
    fenced = "```json\n" + raw + "\n```"
    assert proposals.parse_proposal(fenced, GENOME)["status"] == "proposed"


@pytest.mark.parametrize(
    "answer",
    [
        {"forklaring": "Höj risken.", "parameter": "risk_per_trade_pct", "nytt_varde": 0.05},
        {"forklaring": "Sänk stoppet.", "parameter": "stop_min_distance_atr", "nytt_varde": 0.1},
        {"forklaring": "Byt till ATR-stopp.", "parameter": "atr_stop_multiple", "nytt_varde": 2},
        {"forklaring": "Bara text."},
    ],
)
def test_proposals_outside_the_allow_list_are_invalid_and_not_approvable(answer):
    parsed = proposals.parse_proposal(json.dumps(answer), GENOME)
    assert parsed["status"] == "invalid"
    assert parsed["proposed_value"] is None
    assert parsed["explanation"]


def test_propose_sends_the_requested_prompt_and_records_cost(monkeypatch):
    recorded = []

    async def record(url, result, purpose):
        recorded.append((url, purpose, result.estimated_cost_usd))

    monkeypatch.setattr(proposals, "_record_usage", record)
    providers = FakeProviders(json.dumps({
        "forklaring": "Alla 31 signaler stoppades av stoppavståndet.",
        "parameter": "stop_min_distance_atr", "nytt_varde": 0.6,
    }))
    result = asyncio.run(proposals.propose(
        entry=ENTRY, result=RESULT, genome=GENOME, diagnosis={"rule_pass_rates": []},
        providers=providers, database_url="postgresql://x/y",
    ))
    call = providers.calls[0]
    assert call["role"] == "research_proposal"
    assert call["prompt"].startswith("Du är en trading-expert. Här är resultatet: ")
    assert "Föreslå EN parameter att ändra" in call["prompt"]
    assert (
        "[stoppavstånd min/max, stoppbuffert, ATR-stopp, trail-ATR, "
        "trail-aktivering, maxhålltid, volymtröskel]" in call["prompt"]
    )
    assert "JSON" in call["system"]
    assert '"stop_min_distance_atr"' in call["prompt"]
    assert result["status"] == "proposed" and result["provider"] == "deepseek"
    assert recorded == [("postgresql://x/y", "research:proposal", Decimal("0.0003"))]


def test_next_period_is_unused_and_reuses_only_when_incomplete():
    period, reused = proposals.next_period("2021-06-01", "2023-10-04", today=date(2026, 10, 21))
    assert period == {"start": "2023-10-05", "end": "2026-02-06"} and reused is False
    period, reused = proposals.next_period("2024-06-01", "2026-06-01", today=date(2026, 10, 21))
    assert period == {"start": "2024-06-01", "end": "2026-06-01"} and reused is True


def test_rerun_entry_adds_the_change_to_earlier_overrides():
    proposal = {
        "id": uuid4(), "queue_entry_id": ENTRY["id"], "strategy_family": ENTRY["strategy_family"],
        "spec_version": "v2", "symbols": ["BTC/USD"],
        "test_period_start": date(2021, 6, 1), "test_period_end": date(2023, 10, 4),
        "base_parameter_overrides": {"volume_ratio_min": "1.2"},
        "parameter": "stop_min_distance_atr", "proposed_value": Decimal("0.6"),
    }
    entry = proposals.rerun_entry(proposal, existing_ids={f"{ENTRY['id']}-ai1"}, today=date(2026, 10, 21))
    assert entry["id"] == f"{ENTRY['id']}-ai2"
    assert entry["status"] == "pending"
    assert entry["parameter_overrides"] == {"volume_ratio_min": "1.2", "stop_min_distance_atr": "0.6"}
    assert entry["test_period"] == {"start": "2023-10-05", "end": "2026-02-06"}
    assert entry["parent_id"] == ENTRY["id"] and entry["proposal_id"] == str(proposal["id"])
    assert entry["period_reused"] is False


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_repository_round_trip_and_approval_once():
    asyncio.run(_repository_round_trip())


async def _repository_round_trip():
    repo = proposals.PostgresResearchProposalRepository(database_url=DATABASE_URL)
    entry = {**ENTRY, "id": f"ci-{uuid4().hex[:12]}"}
    proposal = {
        "status": "proposed", "explanation": "Stoppet ligger för nära.",
        "parameter": "stop_min_distance_atr", "current_value": "1", "proposed_value": "0.6",
        "provider": "deepseek", "model": "deepseek-flash", "input_tokens": 1, "output_tokens": 1,
        "estimated_cost_usd": "0.0003",
    }
    row = await repo.save(entry=entry, proposal=proposal, experiment_ids=[])
    assert row["status"] == "proposed"
    approved = await repo.approve(proposal_id=row["id"], approved_by=None)
    assert approved["status"] == "approved" and approved["approved_at"] is not None
    assert await repo.approve(proposal_id=row["id"], approved_by=None) is None
    assert row["id"] in {p["id"] for p in await repo.approved()}
    await repo.mark_queued(proposal_id=row["id"], rerun_entry_id=entry["id"] + "-ai1")
    stored = await repo.get(proposal_id=row["id"])
    assert stored["status"] == "queued" and stored["rerun_entry_id"] == entry["id"] + "-ai1"
    assert row["id"] not in {p["id"] for p in await repo.approved()}
    invalid = await repo.save(
        entry={**entry, "id": entry["id"] + "-x"},
        proposal={**proposal, "status": "invalid", "parameter": None, "proposed_value": None, "current_value": None},
        experiment_ids=[],
    )
    assert await repo.approve(proposal_id=invalid["id"], approved_by=None) is None
