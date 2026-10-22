"""The mandatory trading thesis: steps A-F, real references only, no hidden
contradictions, no invented profitability, and the falsification verdict."""

import pytest

from app.services.strategy_lab_spec import StrategySpecError, normalize_proposal
from app.services.strategy_lab_thesis import evaluate_falsification
from tests.strategy_lab_fakes import R1_ROW, UNIVERSE, raw_proposal, raw_thesis, thesis_context

SOURCE = {"key": "S:c1", "kind": "S",
          "item": {"source": "Trading Breakouts", "kind": "source_rule", "verification": "untested_source_claim",
                   "citations": [{"quote": "Buy the breakout only when volume is high.", "evidence_type": "book_quote"}]},
          "meta": {"families": ["breakout"], "outcome": "untested", "source": "book_quote"},
          "provenance": {"type": "research_source", "source_id": "s1"}}
MARKET = {"key": "M:BTC/USD", "kind": "M", "item": {"symbol": "BTC/USD"},
          "meta": {"symbols": ["BTC/USD"], "outcome": "insufficient", "source": "market"}}


def normalize(raw, **context):
    ctx = thesis_context(**context)
    return normalize_proposal(raw, universe=UNIVERSE, evidence_refs=set(ctx["refs"]),
                              evidence_numbers=ctx["numbers"], thesis_context=ctx)


def code(raw, **context):
    with pytest.raises(StrategySpecError) as exc:
        normalize(raw, **context)
    return exc.value.code


def test_a_complete_thesis_is_kept_with_resolved_references():
    out = normalize(raw_proposal())
    assert out["thesis"]["edge_basis"] == "mechanism_hypothesis"
    assert out["thesis"]["falsification"]["min_trades"] == 30
    assert [r["ref"] for r in out["knowledge_refs"]] == ["R1", "R1"]
    assert {r["role"] for r in out["knowledge_refs"]} == {"supports", "contradicts"}


def test_a_strategy_without_a_thesis_is_refused():
    raw = raw_proposal()
    raw.pop("thesis")
    assert code(raw) == "thesis_missing"
    for field in ("market_problem", "edge_hypothesis", "rule_rationale"):
        assert code(raw_proposal(thesis=raw_thesis(**{field: "kort"}))) == "thesis_incomplete"
    assert code(raw_proposal(thesis=raw_thesis(do_not_use_when=[]))) == "thesis_incomplete"
    assert code(raw_proposal(thesis=raw_thesis(falsification=None))) == "thesis_incomplete"
    assert code(raw_proposal(thesis=raw_thesis(causality="proven_cause"))) == "thesis_incomplete"


def test_falsification_criteria_are_bounded():
    bad = raw_thesis(falsification={**raw_thesis()["falsification"], "min_net_return_pct": -5})
    assert code(raw_proposal(thesis=bad)) == "out_of_range"
    bad = raw_thesis(falsification={**raw_thesis()["falsification"], "min_trades": 2})
    assert code(raw_proposal(thesis=bad)) == "out_of_range"


def test_invented_references_and_quotes_are_refused():
    assert code(raw_proposal(supporting_evidence=[{"ref": "R9", "note": "påhittad"}])) == "unknown_evidence_ref"
    assert code(raw_proposal(thesis=raw_thesis(prior_research={"supports": ["S7"], "contradicts": [],
                                                                "missing": "allt"}))) == "unknown_evidence_ref"
    refs = {"R1": R1_ROW, "S1": SOURCE}
    fake = raw_proposal(supporting_evidence=[{"ref": "S1", "note": "boken", "quote": "Always buy every breakout."}])
    assert code(fake, refs=refs) == "fabricated_quote"
    real = raw_proposal(supporting_evidence=[{"ref": "S1", "note": "boken", "quote": "only when volume is high"}])
    assert normalize(real, refs=refs)["knowledge_refs"][0]["provenance"]["source_id"] == "s1"


def test_market_statistics_alone_are_no_research_basis():
    raw = raw_proposal(supporting_evidence=[{"ref": "M1", "note": "trend"}], contradicting_evidence=[],
                       thesis=raw_thesis(prior_research={"supports": ["M1"], "contradicts": [], "missing": "allt saknas"}))
    assert code(raw, refs={"M1": MARKET}) == "insufficient_research_basis"


def test_the_edge_basis_must_match_what_is_cited():
    documented = raw_proposal(thesis=raw_thesis(edge_basis="documented_source_claim"))
    assert code(documented) == "edge_basis_unsupported"  # R1 is no book rule
    observed = raw_proposal(thesis=raw_thesis(edge_basis="observed_test_result"))
    assert code(observed) == "edge_basis_unsupported"  # R1 lost money
    sourced = raw_proposal(supporting_evidence=[{"ref": "S1", "note": "boken"}],
                           thesis=raw_thesis(edge_basis="documented_source_claim"))
    assert normalize(sourced, refs={"R1": R1_ROW, "S1": SOURCE})["thesis"]["edge_basis"] == "documented_source_claim"


def test_contradicting_evidence_may_not_be_hidden():
    focus = {"id": "F1", "family": "trend", "symbol": "BTC/USD", "timeframe_minutes": 5}
    hidden = raw_proposal(contradicting_evidence=[],
                          thesis=raw_thesis(prior_research={"supports": ["R1"], "contradicts": [], "missing": "x" * 6}))
    assert code(hidden, focuses=[focus], contradictions={"F1": ["R1"]}) == "hidden_contradicting_evidence"
    out = normalize(raw_proposal(), focuses=[focus], contradictions={"F1": ["R1"]})
    assert out["focus"]["id"] == "F1"


def test_a_proposal_must_answer_a_focus_it_matches():
    focus = {"id": "F1", "family": "breakout", "symbol": "BTC/USD", "timeframe_minutes": 15}
    assert code(raw_proposal(focus="F9"), focuses=[focus]) == "focus_missing"
    assert code(raw_proposal(), focuses=[focus]) == "focus_mismatch"  # 5m trend, not 15m breakout


def test_no_invented_profitability():
    assert code(raw_proposal(thesis=raw_thesis(edge_hypothesis="Strategin är garanterat lönsam i trend."))) == "profit_claim"
    assert code(raw_proposal(thesis=raw_thesis(edge_hypothesis="Ger 37 % per år enligt historiken."))) == "unsupported_numeric_claim"
    # A figure that is in the evidence may be quoted.
    assert normalize(raw_proposal(thesis=raw_thesis(market_problem="R1 förlorade 4,21 % efter avgifter i svag trend.")))


def test_old_proposals_without_thesis_still_normalize_without_context():
    raw = raw_proposal()
    raw.pop("thesis")
    out = normalize_proposal(raw, universe=UNIVERSE, evidence_refs={"R1"})
    assert out["thesis"] is None and out["knowledge_refs"] == []


THESIS = normalize(raw_proposal())["thesis"]


def test_falsification_verdicts_separate_thin_evidence_from_refutation():
    thin = evaluate_falsification(THESIS, {"trades": 12, "return_pct": -9.0}, system_min_trades=10)
    assert thin["verdict"] == "insufficient_evidence"  # 12 < the thesis's 30: never "falsified"
    lost = evaluate_falsification(THESIS, {"trades": 80, "return_pct": -2.0, "max_drawdown_pct": 8.0},
                                  system_min_trades=10)
    assert lost["verdict"] == "falsified" and lost["failed"] == ["min_net_return_pct"]
    deep = evaluate_falsification(THESIS, {"trades": 80, "return_pct": 6.0, "max_drawdown_pct": 31.0},
                                  system_min_trades=10)
    assert deep["verdict"] == "falsified" and "max_drawdown_pct" in deep["failed"]
    hold = evaluate_falsification(THESIS, {"trades": 80, "return_pct": 6.0, "max_drawdown_pct": 8.0,
                                           "positive_window_share": 0.6, "beats_buy_and_hold": False},
                                  system_min_trades=10)
    assert hold["verdict"] == "falsified" and hold["failed"] == ["must_beat_buy_and_hold"]
    good = evaluate_falsification(THESIS, {"trades": 80, "return_pct": 6.0, "max_drawdown_pct": 8.0,
                                           "positive_window_share": 0.6, "beats_buy_and_hold": True},
                                  system_min_trades=10)
    assert good["verdict"] == "promising"
    assert evaluate_falsification(None, {"trades": 80}, system_min_trades=10)["verdict"] == "no_thesis"
