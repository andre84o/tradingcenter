"""What PAPER runs, as Strategy Lab discovery and the dashboard see it
(strategy_lab_paper_capabilities): derived from PAPER's own check, never a
hand-written list."""

import asyncio
from datetime import timedelta

import pytest

from app.services import paper_activation
from app.services import strategy_lab_paper_capabilities as caps_module
from app.services.strategy_lab_discovery import build_prompt, evidence_fingerprint, run_discovery
from app.services.strategy_lab_paper_capabilities import (
    CADENCE_BLOCKER,
    _paper_capabilities,
    paper_capabilities,
    proposal_paper_readiness,
    spec_elements,
    tempo_block,
    tempo_of,
    tempos_of,
)
from app.services.strategy_lab_proposals import proposal_view
from app.services.strategy_lab_spec import normalize_proposal
from tests.strategy_lab_fakes import UNIVERSE, FakeLabRepository, raw_proposal, stored_proposal
from tests.test_strategy_lab_discovery import Providers, Reader, answer, settings, universe_loader


@pytest.fixture(autouse=True)
def fresh_capabilities():
    _paper_capabilities.cache_clear()
    yield
    _paper_capabilities.cache_clear()


def spec(**risk_changes):
    risk = {"stop": {"type": "atr", "atr_multiple": 2}, "take_profit_rr": 2, "max_hold_hours": 48}
    risk.update(risk_changes)
    raw = raw_proposal(timeframes=[60], risk=risk)
    return normalize_proposal(raw, universe=UNIVERSE, evidence_refs={"R1"})["spec"]


def test_capabilities_come_from_papers_own_check():
    caps = paper_capabilities()
    # PAPER runs the ATR chandelier trail (with or without activation_r) and
    # refuses breakeven, partial exit and unresolved features (2026-10-25).
    assert {"stop_atr", "stop_percent", "trailing_stop", "trailing_stop_activation_r",
            "comparison_rule", "confirmation_timeframe", "exit_rule"} <= set(caps["supported"])
    assert set(caps["not_supported"]) == {"breakeven", "partial_exit", "new_capability"}
    assert caps["not_supported"]["breakeven"] == ["research_exit_policy_not_paper_supported:breakeven"]
    # Below 15m PAPER decides on its runtime poll, not every closed candle.
    # 3h is a synthesized research candle the feed has no interval for; 30m
    # is synthesized too, but PAPER fetches Kraken's native 30m candle.
    assert caps["timeframes_supported"] == ["15m", "30m", "1h", "4h", "1d"]
    assert caps["timeframes_not_supported"]["5m"] == [CADENCE_BLOCKER]
    assert caps["timeframes_not_supported"]["3h"] == ["synthetic_research_timeframe_not_paper_supported:3h"]
    assert set(caps["timeframes_not_supported"]) == {"1m", "5m", "3h"}


def test_a_synthetic_timeframe_is_paper_ready_only_where_the_feed_has_it(monkeypatch):
    from app.services import strategy_lab_paper_capabilities as module

    thirty = normalize_proposal(raw_proposal(timeframes=[30]), universe={"BTC/USD": [30], "ETH/USD": [30]},
                                evidence_refs={"R1"})["spec"]
    assert proposal_paper_readiness(thirty)["paper_ready"] is True
    # Without a native 30m interval it would be blocked like 3h.
    monkeypatch.setattr(module, "MARKET_DATA_CANDLE_INTERVALS", frozenset({1, 5, 15, 60, 240, 1440}))
    _paper_capabilities.cache_clear()
    assert proposal_paper_readiness(thirty)["missing"] == ["timeframe:30m"]


def test_a_rule_paper_learns_changes_the_list_and_its_fingerprint(monkeypatch):
    before = paper_capabilities()
    real = paper_activation.paper_runtime_compatibility

    def learned_breakeven(*, genome, strategy_type):
        ok, reasons = real(genome=genome, strategy_type=strategy_type)
        reasons = [r for r in reasons if not r.endswith(":breakeven")]
        return not reasons, reasons

    monkeypatch.setattr(paper_activation, "paper_runtime_compatibility", learned_breakeven)
    _paper_capabilities.cache_clear()
    after = paper_capabilities()
    assert "breakeven" in after["supported"] and "breakeven" not in after["not_supported"]
    assert after["fingerprint"] != before["fingerprint"]
    # And an existing proposal is relabelled without any other step.
    assert proposal_paper_readiness(spec(breakeven={"trigger_r": 1, "offset_r": 0}))["paper_ready"] is True


def test_readiness_of_a_proposal_uses_its_own_compiled_genomes():
    trail = proposal_paper_readiness(spec(trailing_stop={"atr_multiple": 3, "activation_r": 1}))
    assert trail["paper_ready"] is True and trail["missing"] == [] and trail["ready_timeframes"] == ["1h"]

    breakeven = proposal_paper_readiness(spec(breakeven={"trigger_r": 1, "offset_r": 0},
                                              partial_exit={"trigger_r": 1.5, "fraction": 0.5}))
    assert breakeven["paper_ready"] is False
    assert breakeven["missing"] == ["breakeven", "partial_exit"]

    fast = normalize_proposal(raw_proposal(timeframes=[5, 60]), universe=UNIVERSE, evidence_refs={"R1"})["spec"]
    readiness = proposal_paper_readiness(fast)
    assert readiness["paper_ready"] is False
    assert readiness["missing"] == ["timeframe:5m"] and readiness["ready_timeframes"] == ["1h"]
    assert proposal_paper_readiness(None) is None


def test_spec_elements_name_what_a_spec_uses():
    used = spec_elements(spec(trailing_stop={"atr_multiple": 3, "activation_r": None}))
    assert used == ["stop_atr", "max_hold", "exit_rule", "comparison_rule", "trailing_stop"]


def test_tempos():
    assert [tempo_of(t) for t in (1, 5, 15, 30, 60, 180, 240, 1440)] == [
        "fast", "fast", "fast", "medium", "medium", "medium", "medium", "slow"]
    assert tempos_of([1440, 5, 60]) == ["fast", "medium", "slow"]
    previous = [{"timeframes": ["5m"]}, {"timeframes": ["15m", "1h"]}, {"timeframes": ["4h"]}]
    block = tempo_block(previous, {"BTC/USD": [5, 60, 1440]})
    assert block["tidigare_per_tempo"] == {"fast": 2, "medium": 2, "slow": 0}
    # The fast tempo is never prioritised (owner 2026-10-26).
    assert block["prioritera"] == ["slow", "medium"]
    # A tempo without testable data is never asked for.
    assert tempo_block(previous, {"BTC/USD": [60]})["prioritera"] == ["medium"]


def test_untried_paper_ready_timeframes_come_first():
    previous = [{"timeframes": ["1h"]}, {"timeframes": ["4h"]}, {"timeframes": ["4h"]}]
    block = tempo_block(previous, {"BTC/USD": [5, 15, 30, 60, 180, 240, 1440]}, paper_capabilities())
    # 5m and 3h are not PAPER-ready, 15m is fast tempo: left out; never-tried
    # first, the longer timeframe first on a tie.
    assert [f["tidsram"] for f in block["prova_tidsramar"]] == ["1d", "30m", "1h", "4h"]
    assert block["prova_tidsramar"][-1] == {"tidsram": "4h", "tidigare_forslag": 2}
    assert "prova_tidsramar" not in tempo_block(previous, {"BTC/USD": [30]})


def discover(repo, providers):
    return asyncio.run(run_discovery(
        settings=settings(), repository=repo, reader=Reader(), providers=providers,
        queue_payload=None, universe_loader=universe_loader,
    ))


def test_discovery_tells_the_ai_what_paper_runs_and_which_tempo_to_cover():
    repo, providers = FakeLabRepository(), Providers([answer(raw_proposal())])
    outcome = discover(repo, providers)
    assert outcome["status"] == "completed"
    prompt = providers.calls[0]["prompt"]
    assert "[PAPER]" in prompt and "breakeven" in prompt.split("[PAPER]")[1].split("[TEMPO]")[0]
    assert "[TEMPO]" in prompt and "prioritera" in prompt and "prova_tidsramar" in prompt
    assert "[PAPER]" in providers.calls[0]["system"]
    summary = repo.runs[0]["evidence_summary"]
    assert summary["paper_capabilities"]["fingerprint"] == paper_capabilities()["fingerprint"]
    assert summary["tempo"]["prioritera"]


def test_a_new_paper_rule_makes_the_next_run_a_new_analysis(monkeypatch):
    repo = FakeLabRepository()
    discover(repo, Providers([answer()]))
    repo.runs[0]["started_at"] -= timedelta(days=2)
    # Nothing changed: no new AI call.
    assert discover(repo, Providers([]))["status"] == "skipped"
    repo.runs[-1]["started_at"] -= timedelta(days=2)

    changed = {**paper_capabilities(), "fingerprint": "paper-learned-a-rule"}
    monkeypatch.setattr(caps_module, "paper_capabilities", lambda: dict(changed))
    providers = Providers([answer()])
    assert discover(repo, providers)["status"] == "completed" and len(providers.calls) == 1


def test_fingerprint_and_prompt_of_a_pack_without_capabilities_are_unchanged():
    pack = {"universe": {"BTC/USD": ["1h"]}, "previous": [], "_knowledge": [["R:x", {"a": 1}]],
            "evidence": {}, "focus": [], "contradictions": {}, "new_since_last_run": []}
    with_caps = {**pack, "_paper_fingerprint": "f", "paper": {"kan_kora": []}, "tempo": {"prioritera": []}}
    assert evidence_fingerprint(pack) != evidence_fingerprint(with_caps)
    assert "[PAPER]" not in build_prompt(pack, max_proposals=2)
    assert "[PAPER]" in build_prompt(with_caps, max_proposals=2)


def test_the_dashboard_view_carries_the_label_and_the_tempo():
    view = proposal_view(stored_proposal(timeframes=[5, 60]), can_decide=False)
    assert view["tempos"] == ["fast", "medium"]
    assert view["paper_readiness"]["paper_ready"] is False
    assert view["paper_readiness"]["missing"] == ["timeframe:5m"]
    # An unreadable spec gets no label instead of breaking the list.
    assert proposal_view({**stored_proposal(), "spec": {"timeframes": ["x"]}}, can_decide=False)["paper_readiness"] is None


# --- exploration focus (owner request 2026-10-25) ---------------------------------------

def _row(kind, families, outcome, timeframes=(), symbols=()):
    return {"key": f"{kind}:{families}:{outcome}:{timeframes}", "kind": kind,
            "meta": {"families": list(families), "outcome": outcome,
                     "timeframes": list(timeframes), "symbols": list(symbols)}}


def test_an_exploration_focus_goes_to_an_untried_timeframe_nobody_failed_on():
    from app.services.strategy_lab_knowledge import research_focuses

    rows = [
        _row("T", ["trend"], "falsified", [240], ["BTC/USD"]),
        _row("T", ["trend"], "falsified", [240], ["ETH/USD"]),
        _row("S", ["trend"], "insufficient"),
        _row("L", ["breakout"], "not_supported", [60], ["BTC/USD"]),
    ]
    universe = {"BTC/USD": [30, 60, 240, 1440], "ETH/USD": [30, 60, 240, 1440]}
    focuses = research_focuses(rows, universe=universe, count=2, exploration_timeframes=[1440, 30])
    knowledge = [f for f in focuses if not f.get("exploration")]
    [explore] = [f for f in focuses if f.get("exploration")]
    assert len(knowledge) == 2 and explore["id"] == "F3"
    assert (explore["family"], explore["symbol"], explore["timeframe_minutes"]) == ("trend", "BTC/USD", 1440)
    # Where the family failed, another family takes the same untried
    # timeframe; once every family failed there, the next timeframe.
    rows.append(_row("T", ["trend"], "falsified", [1440], ["BTC/USD", "ETH/USD"]))
    [explore] = [f for f in research_focuses(rows, universe=universe, count=2,
                                             exploration_timeframes=[1440, 30]) if f.get("exploration")]
    assert (explore["family"], explore["timeframe_minutes"]) == ("breakout", 1440)
    rows.append(_row("T", ["breakout"], "falsified", [1440], ["BTC/USD", "ETH/USD"]))
    [explore] = [f for f in research_focuses(rows, universe=universe, count=2,
                                             exploration_timeframes=[1440, 30]) if f.get("exploration")]
    assert (explore["family"], explore["timeframe_minutes"]) == ("trend", 30)
    assert not any(f.get("exploration") for f in research_focuses(rows, universe=universe, count=2))


def test_discovery_offers_the_exploration_focus_and_it_changes_the_fingerprint():
    repo, providers = FakeLabRepository(), Providers([answer(raw_proposal())])
    discover(repo, providers)
    prompt = providers.calls[0]["prompt"]
    focus = prompt.split("[FOKUS]")[1].split("[MOTSTRID]")[0]
    assert '"exploration":true' in focus
    assert "utforskningsfokus" in providers.calls[0]["system"]
    pack = {"universe": {"BTC/USD": ["1h"]}, "previous": [], "_knowledge": [], "evidence": {},
            "_paper_fingerprint": "f"}
    from app.services import strategy_lab_discovery as d
    before = d.evidence_fingerprint(pack)
    import pytest as _pytest
    mp = _pytest.MonkeyPatch()
    mp.setattr(d, "FOCUS_POLICY_VERSION", "other")
    try:
        assert d.evidence_fingerprint(pack) != before
    finally:
        mp.undo()
