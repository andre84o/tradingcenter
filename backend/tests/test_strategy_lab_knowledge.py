"""Strategy Lab knowledge retrieval: books and other research sources,
Knowledge Bank results and test learnings reach discovery, ranked for a
research focus, with provenance, evidence types and without the holdout."""

import asyncio
import inspect
import json

from app.services.knowledge_retrieval import rank_for_research_focus
from app.services.strategy_lab_discovery import (
    PostgresDiscoveryEvidenceReader,
    build_evidence_pack,
    build_prompt,
    evidence_fingerprint,
)
from app.services.strategy_lab_knowledge import (
    DATA_END,
    PostgresStrategyLabKnowledgeReader,
    bank_item,
    families_of,
    learning_item,
    research_focuses,
    source_item,
)

BOOK_QUOTE = "Buy the breakout only when volume is at least twice the average."


def book_row(**changes):
    row = {
        "candidate_id": "c-book", "title": "Volume breakout", "lineage": "research-video-abc",
        "hypothesis": {"statement": "A breakout with high volume continues."},
        "genome": {"rule_spec": {
            "entry_rules": [{"feature": "bollinger_breakout_up", "operator": "eq", "value": True, "timeframe_minutes": 15},
                            {"feature": "volume_ratio_20", "operator": "gte", "value": 2, "timeframe_minutes": 15}],
            "exit_rules": []}},
        "evidence": {
            "kind": "source_rule",
            "citations": [{"segment_index": 12, "quote": BOOK_QUOTE, "evidence_type": "source_text",
                           "locator": {"pdf": {"page_start": 41, "page_end": 43},
                                       "heading_path": ["Chapter 7 Breakouts"]}}],
            "parameters_missing": ["breakout lookback candles"],
            "review": {"verdict": "plausible", "overclaim_risks": ["no costs considered"]},
        },
        "updated_at": "2026-10-20T10:00:00",
        "source_id": "s-book", "source_type": "document", "source_title": "Trading Breakouts",
        "content_sha256": "f" * 64, "source_metadata": {"document": {"title": "Trading Breakouts", "author": "A. Author"}},
        "tests": [],
    }
    row.update(changes)
    return row


def test_a_book_rule_becomes_a_traceable_untested_source_item():
    row = source_item(book_row())
    item = row["item"]
    assert row["kind"] == "S" and item["kind"] == "source_rule" and item["source_type"] == "book"
    assert item["verification"] == "untested_source_claim"  # a book is no proof
    citation = item["citations"][0]
    assert citation["quote"] == BOOK_QUOTE and citation["evidence_type"] == "book_quote"
    assert "41" in citation["where"] and "Chapter 7 Breakouts" in citation["where"]
    assert row["provenance"]["source_id"] == "s-book" and row["provenance"]["candidate_id"] == "c-book"
    assert row["meta"]["families"] == ["breakout"] and row["meta"]["timeframes"] == [15]
    assert row["meta"]["source"] == "book_quote"


def test_evidence_types_stay_distinct():
    figure = source_item(book_row(evidence={"kind": "source_rule", "citations": [
        {"segment_index": 2, "quote": "chart shows a squeeze", "evidence_type": "visual", "locator": {}}]}))
    assert figure["item"]["citations"][0]["evidence_type"] == "figure_analysis"
    unsourced = source_item(book_row(evidence={"kind": "hypothesis", "citations": []}))
    assert unsourced["item"]["kind"] == "hypothesis" and unsourced["item"]["verification"] == "unsourced_hypothesis"
    # A "source_rule" without any verified citation is never presented as sourced.
    claimed = source_item(book_row(evidence={"kind": "source_rule", "citations": []}))
    assert claimed["item"]["kind"] == "hypothesis"
    video = source_item(book_row(source_type="youtube", evidence={"concepts": [{"name": "breakout"}]}))
    assert video["item"]["kind"] == "ai_extracted_rule" and video["meta"]["source"] == "ai_interpretation"


def test_a_tested_source_rule_reports_its_test_result():
    failed = source_item(book_row(tests=[{"symbol": "BTC/USD", "start": "2020-01-01", "end": "2021-12-31",
                                          "trades": 40, "return_pct": -3.5, "evidence_level": "REJECTED"}]))
    assert failed["item"]["verification"] == "tested_not_supported" and failed["meta"]["outcome"] == "not_supported"


def test_families_are_catalog_based():
    assert families_of({"bollinger_breakout_up"}) == ["breakout"]
    assert families_of(set(), "Mean reversion v6") == ["mean_reversion"]
    assert "trend" in families_of({"ema_200", "adx_14"})


def _breakout_rows():
    test = {"key": "R:old-breakout", "kind": "R", "item": {"strategy": "Breakout 15m", "return_pct": -2.0},
            "meta": {"symbols": ["BTC/USD"], "timeframes": [15], "families": ["breakout"],
                     "outcome": "not_supported", "state": "TESTED_NOT_SUPPORTED", "source": "tested"}}
    other = {"key": "R:mr-eth", "kind": "R", "item": {"strategy": "MR ETH 1h"},
             "meta": {"symbols": ["ETH/USD"], "timeframes": [60], "families": ["mean_reversion"],
                      "outcome": "insufficient", "source": "tested"}}
    return [source_item(book_row()), test, other]


def test_breakout_on_btc_15m_finds_earlier_breakout_tests_failures_and_book_rules():
    rows = _breakout_rows()
    focuses = research_focuses(rows, universe={"BTC/USD": [15, 60], "ETH/USD": [60]}, count=2)
    assert focuses[0]["family"] == "breakout" and focuses[0]["symbol"] == "BTC/USD"
    assert focuses[0]["timeframe_minutes"] == 15
    ranked = rank_for_research_focus(focuses=[focuses[0]], items=rows, limit=2)
    kept = [r["key"] for r in ranked["items"]]
    assert set(kept) == {"R:old-breakout", rows[0]["key"]}  # the unrelated ETH result is dropped
    failed = next(r for r in ranked["items"] if r["key"] == "R:old-breakout")
    assert "CONTRADICTING_EVIDENCE" in failed["reason_codes"]


def test_pack_lists_sources_bank_learnings_focus_and_contradictions():
    bank = {"id": "k1", "knowledge_type": "STRATEGY_REGIME_HISTORICAL_VALIDATION", "lineage": "breakout-x",
            "subject": {"lineage": "breakout-trend-v2-1h"}, "claim": {"scope_kind": "regime",
            "trend_regime": "downtrend", "volatility_regime": "high"}, "symbol_scope": ["BTC/USD"],
            "timeframe_scope": ["15m"], "regime_scope": ["downtrend"], "effect_direction": "negative",
            "evidence_quality": "medium", "evidence_state": "OBSERVED",
            "metrics": {"trade_count": 30, "compound_return_pct": -6.1},
            "evidence_period_start": "2020-01-01", "evidence_period_end": "2021-12-31", "provenance": {}}
    learning = {"id": "l1", "proposal_id": "p1", "queue_entry_id": "q1", "verdict": "falsified",
                "symbols": ["BTC/USD"], "timeframe_minutes": 15, "step": 0,
                "test_period_start": "2020-01-01", "test_period_end": "2021-12-31",
                "metrics": {"trades": 44, "return_pct": -3.0}, "analysis": {"families": ["breakout"],
                "problems": ["stops_dominate_exits"]}}
    pack = build_evidence_pack(
        universe={"symbols": {"BTC/USD": [15]}}, research=[], verdicts=[], hypotheses=[], paper=[],
        regimes={}, lab=[], previous=[], sources=[book_row()], bank=[bank], learnings=[learning],
    )
    assert {"S1", "B1", "T1"} <= set(pack["evidence"])
    assert pack["focus"][0]["family"] == "breakout"
    assert set(pack["contradictions"]["F1"]) == {"B1", "T1"}
    assert pack["evidence"]["T1"]["problems"] == ["stops_dominate_exits"]
    prompt = build_prompt(pack, max_proposals=2)
    assert "[FOKUS]" in prompt and "[MOTSTRID]" in prompt and BOOK_QUOTE in prompt
    assert "_refs" not in prompt and "item_keys" not in prompt  # internals never reach the AI


def test_new_knowledge_is_marked_and_statuses_do_not_change_the_fingerprint():
    kwargs = dict(universe={"symbols": {"BTC/USD": [15]}}, research=[], verdicts=[], hypotheses=[],
                  paper=[], regimes={}, lab=[], sources=[book_row()])
    first = build_evidence_pack(previous=[{"id": "p", "name": "x", "status": "proposed"}], **kwargs)
    again = build_evidence_pack(previous=[{"id": "p", "name": "x", "status": "ready_for_test"}],
                                previous_keys=set(first["_keys"]), **kwargs)
    assert evidence_fingerprint(first) == evidence_fingerprint(again)
    assert again["new_since_last_run"] == []
    updated = build_evidence_pack(previous=[], previous_keys=set(first["_keys"]),
                                  **{**kwargs, "sources": [book_row(updated_at="2026-10-21T09:00:00")]})
    assert updated["new_since_last_run"] == ["S1"]  # a re-extracted source is new knowledge


def test_the_pack_is_capped_to_keep_the_cost_down():
    sources = [book_row(candidate_id=f"c{n}", title=f"Rule {n}") for n in range(30)]
    pack = build_evidence_pack(universe={"symbols": {"BTC/USD": [15]}}, research=[], verdicts=[],
                               hypotheses=[], paper=[], regimes={}, lab=[], previous=[],
                               sources=sources, max_items=8)
    assert len([r for r in pack["evidence"] if r.startswith("S")]) <= 8 and pack["_dropped"] >= 22


def test_learnings_and_bank_items_keep_their_provenance():
    t = learning_item({"id": "l1", "proposal_id": "p1", "queue_entry_id": "q1", "verdict": "promising",
                       "symbols": ["BTC/USD"], "timeframe_minutes": 15, "metrics": {"trades": 80},
                       "analysis": {"families": ["breakout"]}})
    assert t["provenance"]["queue_entry_id"] == "q1" and t["item"]["proposal_id"] == "p1"
    assert t["meta"]["outcome"] == "supported"
    b = bank_item({"id": "k9", "knowledge_type": "CANDIDATE_FAILURE_DIAGNOSIS", "claim": {"overall_diagnosis": "late entries"},
                   "metrics": {}, "provenance": {"research_experiment_id": "e9"}})
    assert b["provenance"] == {"type": "knowledge_item", "knowledge_item_id": "k9",
                               "knowledge_type": "CANDIDATE_FAILURE_DIAGNOSIS", "research_experiment_id": "e9"}
    assert b["meta"]["outcome"] == "not_supported"


def test_sources_of_other_users_are_never_read_without_permission(monkeypatch):
    captured = []

    async def rows(self, sql, params):
        captured.append((sql, params))
        return []

    monkeypatch.setattr(PostgresStrategyLabKnowledgeReader, "_rows", rows)
    reader = PostgresDiscoveryEvidenceReader(database_url="postgresql://x", exchange="kraken")
    assert asyncio.run(reader.research_source_knowledge(owner_ids=[])) == []
    assert captured == []  # no permission: not even a query
    asyncio.run(reader.research_source_knowledge(owner_ids=["11111111-1111-4111-8111-111111111111"]))
    sql, params = captured[-1]
    assert "s.owner_user_id = any(%s::uuid[])" in sql and params[1] == ["11111111-1111-4111-8111-111111111111"]
    # Research results and Knowledge Bank items of another user's source are excluded too.
    assert "s.owner_user_id = any" in inspect.getsource(PostgresDiscoveryEvidenceReader.research_results)
    assert "s.owner_user_id = any" in inspect.getsource(PostgresStrategyLabKnowledgeReader.knowledge_bank_results)


def test_no_holdout_or_future_data_in_the_knowledge_queries(monkeypatch):
    captured = []

    async def rows(self, sql, params):
        captured.append((sql, params))
        return [{"id": "x", "queue_entry_id": "q", "test_period_start": "2024-11-01",
                 "test_period_end": "2025-02-28", "created_at": "2026-01-01"}]

    monkeypatch.setattr(PostgresStrategyLabKnowledgeReader, "_rows", rows)
    reader = PostgresStrategyLabKnowledgeReader(database_url="postgresql://x")
    asyncio.run(reader.research_source_knowledge(owner_ids=["11111111-1111-4111-8111-111111111111"]))
    asyncio.run(reader.knowledge_bank_results(owner_ids=[]))
    # A learning whose period reaches the holdout is dropped in Python too.
    assert asyncio.run(reader.test_learnings()) == []
    assert all(params[0] == DATA_END == "2024-12-31" for _, params in captured)
    assert "evidence_period_end is not null" in captured[1][0]
    assert "not holdout" in captured[2][0]


def test_book_rule_cited_by_the_ai_is_resolved_to_its_section():
    from app.services.strategy_lab_spec import normalize_proposal
    from tests.strategy_lab_fakes import raw_proposal, raw_thesis

    pack = build_evidence_pack(universe={"symbols": {"BTC/USD": [15]}}, research=[], verdicts=[],
                               hypotheses=[], paper=[], regimes={}, lab=[], previous=[], sources=[book_row()])
    from app.services.strategy_lab_discovery import thesis_context

    raw = raw_proposal(
        symbols=["BTC/USD"], timeframes=[15],
        entry_rules=[{"feature": "bollinger_breakout_up", "operator": "eq", "value": True},
                     {"feature": "volume_ratio_20", "operator": "gte", "value": 2}],
        supporting_evidence=[{"ref": "S1", "note": "boken", "quote": "volume is at least twice the average"}],
        contradicting_evidence=[],
        thesis=raw_thesis(edge_basis="documented_source_claim",
                          prior_research={"supports": ["S1"], "contradicts": [], "missing": "Inget test ännu."}),
    )
    normalized = normalize_proposal(raw, universe={"BTC/USD": [15]}, evidence_refs=set(pack["evidence"]),
                                    evidence_numbers=[], thesis_context=thesis_context(pack))
    ref = normalized["knowledge_refs"][0]
    assert ref["ref"] == "S1" and ref["provenance"]["source_id"] == "s-book"
    assert ref["verification"] == "untested_source_claim" and ref["evidence_source"] == "book_quote"
    assert json.dumps(ref["item"]["citations"][0]["where"]).find("41") > 0


def test_a_book_rule_is_never_crowded_out_by_many_test_results():
    tests = [{"key": f"T:{n}", "kind": "T", "item": {"n": n},
              "meta": {"symbols": ["BTC/USD"], "timeframes": [15], "families": ["breakout"],
                       "outcome": "supported", "source": "tested"}} for n in range(10)]
    focus = {"id": "F1", "family": "breakout", "symbol": "BTC/USD", "timeframe_minutes": 15}
    book = source_item(book_row())
    ranked = rank_for_research_focus(focuses=[focus], items=tests + [book], limit=4, min_per_kind=2)
    kinds = [r["kind"] for r in ranked["items"]]
    assert "S" in kinds and len(kinds) == 4


def test_short_and_two_sided_source_rules_are_not_long_knowledge():
    source = inspect.getsource(PostgresStrategyLabKnowledgeReader.research_source_knowledge)
    assert "'direction'" in source and "= 'long'" in source
