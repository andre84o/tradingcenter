"""The owner's research brief for Strategy Lab discovery (decision
2026-10-28): its text reaches every model and its signal timeframes are
enforced in code."""

import asyncio
import json

import pytest

from app.config import Settings
from app.services.strategy_lab_brief import BRIEFS, DEFAULT_BRIEF, brief_timeframes, research_brief
from app.services.strategy_lab_discovery import run_discovery
from tests.strategy_lab_fakes import FakeLabRepository, raw_proposal
from tests.test_strategy_lab_discovery import Providers, Reader

UNIVERSE = {"BTC/USD": [5, 60, 240, 1440], "ETH/USD": [60]}


def settings(**changes):
    values = dict(strategy_lab_discovery_enabled=True)
    values.update(changes)
    return Settings(_env_file=None, **values)


def discover(providers, cfg, repo=None, asked=None):
    async def loader(symbols, timeframes):
        if asked is not None:
            asked.append(list(timeframes))
        return {"symbols": dict(UNIVERSE), "holdout_covered": dict(UNIVERSE), "not_testable": []}

    repo = repo or FakeLabRepository()
    outcome = asyncio.run(run_discovery(
        settings=cfg, repository=repo, reader=Reader(), providers=providers,
        queue_payload=None, universe_loader=loader, force=True,
    ))
    return outcome, repo


def answer(*proposals):
    return json.dumps({"lessons": [], "proposals": list(proposals)}, ensure_ascii=False)


def test_the_default_brief_is_the_owners_slow_trend_brief():
    assert Settings(_env_file=None).strategy_lab_research_brief == DEFAULT_BRIEF == "slow-trend-v3"
    brief = research_brief(Settings(_env_file=None))
    assert brief["signal_timeframes"] == [240, 1440]
    assert research_brief(settings(strategy_lab_research_brief="")) is None
    assert brief_timeframes([1, 5, 60, 240, 1440], brief) == [240, 1440]
    assert brief_timeframes([5, 60], None) == [5, 60]


def test_the_brief_reaches_the_prompt_and_only_its_timeframes_are_offered():
    asked = []
    proposal = raw_proposal(symbols=["BTC/USD"], timeframes=[240], contradicting_evidence=[
        {"ref": "R1", "note": "trendtestet förlorade"}, {"ref": "K1", "note": "mean reversion utan fördel"}])
    providers = Providers([answer(proposal)])
    outcome, repo = discover(providers, settings(), asked=asked)
    assert asked == [[240, 1440]]
    prompt = providers.calls[0]["prompt"]
    assert "[INRIKTNING]" in prompt and BRIEFS["slow-trend-v3"]["text"] in prompt
    assert '"ETH/USD"' not in prompt.split("[UNIVERSUM]")[1].split("\n")[0]  # only 1h there
    assert repo.runs[0]["evidence_summary"]["research_brief"] == "slow-trend-v3"
    assert outcome["status"] == "completed" and len(outcome["created"]) == 1


def test_a_proposal_outside_the_brief_is_refused_even_if_the_loader_offers_it():
    providers = Providers([answer(raw_proposal(symbols=["BTC/USD"], timeframes=[60]))])
    outcome, repo = discover(providers, settings())
    assert outcome["created"] == [] and outcome["invalid"]
    assert not [r for r in repo.rows.values() if r["status"] == "proposed"]


def test_a_new_brief_is_a_new_analysis_and_an_unknown_one_refuses():
    first, repo = discover(Providers([answer()]), settings())
    second, _ = discover(Providers([answer()]), settings(strategy_lab_research_brief=""), repo=repo)
    assert repo.runs[0]["evidence_fingerprint"] != repo.runs[1]["evidence_fingerprint"]
    unknown, _ = discover(Providers([]), settings(strategy_lab_research_brief="nobody-wrote-this"))
    assert unknown["status"] == "skipped" and "unknown research brief" in unknown["reason"]


def test_the_reviewers_are_told_to_check_the_brief():
    from app.services.strategy_lab_panel import REVIEW_SYSTEM

    assert "[INRIKTNING]" in REVIEW_SYSTEM


@pytest.mark.parametrize("name", sorted(BRIEFS))
def test_every_brief_is_complete(name):
    brief = BRIEFS[name]
    assert brief["version"] == name and brief["text"] and brief["signal_timeframes"]


def test_the_current_brief_never_asks_for_fewer_trades_than_the_floors():
    """slow-trend-v1 asked for at most about 20 trades and the proposals set
    min_trades below the thesis floor of 10 (2026-10-28); v2 names the
    floors the gate applies anyway."""
    from app.config import EVIDENCE_MINIMUMS
    from app.services.strategy_lab_thesis import FALSIFICATION_BOUNDS

    text = BRIEFS[DEFAULT_BRIEF]["text"]
    assert f"min_trades måste vara minst {FALSIFICATION_BOUNDS['min_trades'][0]}" in " ".join(text.split())
    assert f"minst {int(EVIDENCE_MINIMUMS['research_challenger_symbol_min_trades'])} per symbol" in text
