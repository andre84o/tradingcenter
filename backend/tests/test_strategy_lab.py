"""Strategy Lab: origin, reusability status, grouping and Research Hub links.

Pure functions over stored rows; no validation, backtest or queue write.
"""

import importlib.util
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import pytest

from app.services.strategy_lab import (
    ELIGIBLE_FOR_CHALLENGER,
    NOT_ELIGIBLE,
    PAPER_ELIGIBLE,
    REQUIRES_VALIDATION,
    RESEARCH_ONLY,
    REUSABLE_FOR_TESTING,
    UNKNOWN,
    build_strategy,
    classify_origin,
    evaluate_reusability,
    experiment_metrics,
    runner_for_design_version,
    strategy_lab_page,
    research_hub_profile_for,
)

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
NOW = datetime(2026, 10, 21, tzinfo=timezone.utc)
CANDIDATE_ID = UUID("aaaaaaaa-0000-4000-8000-000000000001")


def _load(name):
    spec = importlib.util.spec_from_file_location(
        f"strategy_lab_{name}", SCRIPTS / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def trend_v3():
    """The frozen trend-following v3 spec as its runner builds it."""
    module = _load("run_trend_following_candidates")
    return module.build_candidates("trend-following-candidates-v3")[0]


def _runner_candidate(spec, **overrides):
    return {
        "id": CANDIDATE_ID,
        "origin_type": "manual",
        "research_source_id": None,
        "title": spec["title"],
        "strategy_type": spec["strategy_type"],
        "lineage": spec["lineage"],
        "hypothesis": spec["hypothesis"],
        "genome": spec["genome"],
        "evidence": spec["evidence"],
        "status": "draft",
        "validation_summary": {},
        "created_at": NOW,
        **overrides,
    }


def _eligible_summary():
    return {
        "final_status": "validated",
        "challenger_eligibility_version": "challenger-eligibility-v2",
        "challenger_eligibility": {
            "version": "challenger-eligibility-v2",
            "eligible": True,
            "risk_adjusted_checks": {
                "minimum_window_sharpe": {"per_symbol": {"BTC/USD": "0.8"}}
            },
        },
    }


# --------------------------------------------------------------- origin ---


def test_runner_candidate_is_system_hypothesis_not_a_person(trend_v3) -> None:
    origin = classify_origin(_runner_candidate(trend_v3))

    assert origin["creator"] == "system"
    assert origin["creator_detail"] == "research_runner"
    assert origin["source_kind"] == "system_hypothesis"
    assert origin["approved_by"] is None
    assert origin["runner"] == {
        "script": "backend/scripts/run_trend_following_candidates.py",
        "spec_version": "trend-following-candidates-v3",
        "spec": "v3",
    }
    assert origin["rule_definition"]["strategy_type"] == "research_rule_spec_v1"
    assert origin["hypothesis"] == trend_v3["hypothesis"]["statement"]
    assert origin["hypothesis_source"].startswith("operator proposal")
    assert origin["created_at"] == NOW


def test_manual_without_recognized_evidence_is_unknown() -> None:
    origin = classify_origin(
        {
            "id": CANDIDATE_ID,
            "origin_type": "manual",
            "title": "Legacy manual candidate",
            "strategy_type": None,
            "hypothesis": {},
            "evidence": {},
            "created_at": None,
        }
    )

    assert origin["creator"] == UNKNOWN
    assert origin["source_kind"] == UNKNOWN
    assert origin["runner"] is None
    assert origin["rule_definition"] is None
    assert "evidence=no_recognized_origin" in origin["basis"]
    # The title is shown as the hypothesis, never an invented statement.
    assert origin["hypothesis"] == "Legacy manual candidate"


def test_legacy_candidate_with_null_metadata_does_not_fail() -> None:
    origin = classify_origin(
        {
            "id": CANDIDATE_ID,
            "origin_type": None,
            "hypothesis": None,
            "evidence": None,
            "genome": None,
        }
    )
    status = evaluate_reusability(
        {"id": CANDIDATE_ID, "origin_type": None, "status": None,
         "genome": None, "validation_summary": None}
    )

    assert origin["creator"] == UNKNOWN
    assert origin["hypothesis"] is None
    assert status["status"] == RESEARCH_ONLY
    assert "no_genome_snapshot" in status["reasons"]


def test_ai_proposal_derived_candidate(trend_v3) -> None:
    from app.services.research_parameter_overrides import derive_candidate

    derived = derive_candidate(
        {**trend_v3, "id": CANDIDATE_ID}, {"atr_stop_multiple": "2.5"}
    )
    origin = classify_origin(_runner_candidate(derived))

    assert origin["creator"] == "ai"
    assert origin["creator_detail"] == "research_ai_proposal"
    assert origin["approved_by"] == "operator"
    assert origin["source_kind"] == "derived_from_candidate"
    assert origin["parent_candidate_id"] == str(CANDIDATE_ID)
    assert origin["source"] == {"parameter_overrides": {"atr_stop_multiple": "2.5"}}
    # A derived candidate is not the Hub profile's frozen spec.
    assert research_hub_profile_for(_runner_candidate(derived))["exact"] is False


def test_operator_manual_design() -> None:
    origin = classify_origin(
        {
            "id": CANDIDATE_ID,
            "origin_type": "manual",
            "evidence": {
                "schema_version": "manual-research-candidate-design-v1",
                "manual_design_fingerprint": "f" * 64,
                "source_candidate_id": "bbbbbbbb-0000-4000-8000-000000000002",
            },
            "hypothesis": {"statement": "Gate improves results"},
        }
    )

    assert origin["creator"] == "operator"
    assert origin["approved_by"] == "operator"
    assert origin["parent_candidate_id"] == "bbbbbbbb-0000-4000-8000-000000000002"


@pytest.mark.parametrize(
    ("source_type", "kind"), [("youtube", "youtube"), ("upload", "document")]
)
def test_research_source_candidate(source_type, kind) -> None:
    origin = classify_origin(
        {
            "id": CANDIDATE_ID,
            "origin_type": "research_source",
            "research_source_id": UUID("cccccccc-0000-4000-8000-000000000003"),
            "evidence": {},
            "hypothesis": {"statement": "Buy the retest"},
        },
        research_source={
            "source_type": source_type,
            "title": "Video",
            "source_url": "https://example.test/v",
        },
    )

    assert origin["creator"] == "research_learning"
    assert origin["source_kind"] == kind
    assert origin["source"]["research_source_id"] == (
        "cccccccc-0000-4000-8000-000000000003"
    )


def test_research_source_without_readable_source_stays_unknown() -> None:
    origin = classify_origin(
        {"id": CANDIDATE_ID, "origin_type": "research_source",
         "research_source_id": None, "evidence": {}}
    )

    assert origin["creator"] == "research_learning"
    assert origin["source_kind"] == UNKNOWN


@pytest.mark.parametrize(
    ("created_by", "detail"),
    [
        ("post-trade-candidate-v2", "paper_learning_analysis"),
        ("autonomous-strategy-evolution-v1", "autonomous_strategy_evolution"),
        ("agent-strategy-advisor-v2", "strategy_advisor"),
    ],
)
def test_post_trade_paths(created_by, detail) -> None:
    origin = classify_origin(
        {
            "id": CANDIDATE_ID,
            "origin_type": "post_trade",
            "evidence": {
                "data_source": "paper",
                "source_analysis_run_id": "run-1",
                "provenance": {"created_by": created_by},
            },
        }
    )

    assert origin["creator"] == "system"
    assert origin["creator_detail"] == detail
    assert origin["source_kind"] == "paper_trading_results"


def test_post_trade_without_provenance_has_unknown_creator() -> None:
    origin = classify_origin(
        {"id": CANDIDATE_ID, "origin_type": "post_trade", "evidence": {}}
    )

    assert origin["creator"] == UNKNOWN
    assert origin["source_kind"] == UNKNOWN


def test_runner_lookup() -> None:
    assert runner_for_design_version("mean-reversion-candidates-v6")["spec"] == "v6"
    assert runner_for_design_version("breakout-trend-v2-candidates-v2")["script"].endswith(
        "run_breakout_trend_v2_candidates.py"
    )
    assert runner_for_design_version("something-else-v1") is None
    assert runner_for_design_version(None) is None


# ---------------------------------------------------------- reusability ---


def test_profitable_but_unvalidated_strategy_is_never_paper_eligible(trend_v3) -> None:
    candidate = _runner_candidate(trend_v3, status="walk_forward")

    status = evaluate_reusability(candidate, test_profile=research_hub_profile_for(candidate))

    assert status["status"] == REQUIRES_VALIDATION
    assert status["status"] != PAPER_ELIGIBLE


def test_validated_manual_candidate_needs_operator_for_challenger(trend_v3) -> None:
    candidate = _runner_candidate(
        trend_v3, status="validated", validation_summary=_eligible_summary()
    )

    status = evaluate_reusability(candidate)

    assert status["status"] == ELIGIBLE_FOR_CHALLENGER
    assert status["operator_approval_required"] is True
    assert status["paper_runtime_compatible"] is True


def test_validated_without_sharpe_is_reusable_for_testing(trend_v3) -> None:
    summary = _eligible_summary()
    summary["challenger_eligibility"]["risk_adjusted_checks"] = {
        "minimum_window_sharpe": {"per_symbol": {"BTC/USD": "0.2"}}
    }
    candidate = _runner_candidate(trend_v3, status="validated", validation_summary=summary)

    status = evaluate_reusability(candidate, test_profile=research_hub_profile_for(candidate))

    assert status["status"] == REUSABLE_FOR_TESTING
    assert "no_symbol_with_window_sharpe_gte_0_5" in status["reasons"]


def test_rejected_strategy_with_and_without_hub_profile(trend_v3) -> None:
    candidate = _runner_candidate(
        trend_v3,
        status="rejected",
        validation_summary={
            "final_status": "rejected",
            "rejection_reason": "walk_forward_underperformed",
            "failed_challenger_checks": ["minimum_trades"],
        },
    )

    with_profile = evaluate_reusability(candidate, test_profile=research_hub_profile_for(candidate))
    without_profile = evaluate_reusability(candidate, test_profile=None)

    assert with_profile["status"] == REUSABLE_FOR_TESTING
    assert "rejection_reason:walk_forward_underperformed" in with_profile["reasons"]
    assert "failed_check:minimum_trades" in with_profile["reasons"]
    assert without_profile["status"] == NOT_ELIGIBLE


def test_paper_eligible_only_after_promotion_gate(trend_v3) -> None:
    candidate = _runner_candidate(trend_v3, status="challenger")

    shadow = evaluate_reusability(
        candidate,
        challenger={"id": "c1", "latest_event": "shadow_started", "promotion_decision": None},
    )
    promoted = evaluate_reusability(
        candidate,
        challenger={"id": "c1", "latest_event": "promoted", "promotion_decision": "PROMOTED"},
    )
    rejected = evaluate_reusability(
        candidate,
        challenger={"id": "c1", "latest_event": "rejected", "promotion_decision": "REJECTED"},
    )

    assert shadow["status"] == ELIGIBLE_FOR_CHALLENGER
    assert "paper_shadow_and_promotion_gate_pending" in shadow["reasons"]
    assert promoted["status"] == PAPER_ELIGIBLE
    assert "activation_authority_gate_decides_paper" in promoted["reasons"]
    assert rejected["status"] == NOT_ELIGIBLE


def test_promoted_but_paper_incompatible_is_not_paper_eligible() -> None:
    v2 = _load("run_breakout_trend_v2_candidates").build_candidates(
        "breakout-trend-v2-candidates-v2"
    )[0]
    candidate = _runner_candidate(v2, status="challenger")

    status = evaluate_reusability(
        candidate,
        challenger={"id": "c1", "latest_event": "promoted", "promotion_decision": "PROMOTED"},
    )

    assert status["status"] == ELIGIBLE_FOR_CHALLENGER
    assert status["paper_runtime_compatible"] is False


def test_paper_incompatible_draft_is_research_only() -> None:
    v2 = _load("run_breakout_trend_v2_candidates").build_candidates(
        "breakout-trend-v2-candidates-v2"
    )[0]

    status = evaluate_reusability(_runner_candidate(v2, status="draft"))

    assert status["status"] == RESEARCH_ONLY
    assert any(r.startswith("paper_incompatible:") for r in status["reasons"])


def test_research_source_needs_evidence_policy_support() -> None:
    candidate = {
        "id": CANDIDATE_ID,
        "origin_type": "research_source",
        "status": "validated",
        "strategy_type": "research_rule_spec_v1",
        "genome": {"strategy_type": "research_rule_spec_v1"},
        "validation_summary": {
            "final_status": "validated",
            "challenger_eligibility": {"eligible": True},
        },
    }

    unsupported = evaluate_reusability(candidate, evidence_policy_status="INSUFFICIENT_EVIDENCE")
    supported = evaluate_reusability(candidate, evidence_policy_status="EVIDENCE_SUPPORTED")

    assert unsupported["status"] == REQUIRES_VALIDATION
    assert "evidence_policy_not_supported" in unsupported["reasons"]
    assert supported["status"] == ELIGIBLE_FOR_CHALLENGER
    assert supported["operator_approval_required"] is False


def test_post_trade_hypothesis_without_genome_is_research_only() -> None:
    status = evaluate_reusability(
        {"id": CANDIDATE_ID, "origin_type": "post_trade", "status": "draft", "genome": {}}
    )

    assert status["status"] == RESEARCH_ONLY
    assert "challenger_only_via_autonomous_evolution" in status["reasons"]


def test_experiments_without_candidate_are_research_only() -> None:
    assert evaluate_reusability(None)["status"] == RESEARCH_ONLY


# -------------------------------------------------- grouping and history ---


def _experiment(exp_id, symbol, created, *, candidate_id=CANDIDATE_ID, **summary):
    return {
        "id": UUID(exp_id),
        "candidate_id": candidate_id,
        "name": f"run {symbol}",
        "experiment_type": "walk_forward",
        "status": "completed",
        "symbol": symbol,
        "lineage": "trend-following-1d",
        "strategy_type": "research_rule_spec_v1",
        "mode": "research",
        "evaluation_start": datetime(2020, 1, 1, tzinfo=timezone.utc),
        "evaluation_end": datetime(2021, 12, 31, tzinfo=timezone.utc),
        "strategy_version": "trend-following-1d",
        "experiment_number": int(exp_id[-1]),
        "created_at": created,
        "completed_at": created,
        "timeframe_minutes": "1440",
        "spec_version": "trend-following-candidates-v3",
        "parameter_overrides": None,
        "error_metadata": {},
        "summary": summary,
    }


BTC_RUN = "eeeeeeee-0000-4000-8000-000000000001"
ETH_RUN = "eeeeeeee-0000-4000-8000-000000000002"


def test_btc_and_eth_runs_are_one_strategy(trend_v3) -> None:
    candidate = _runner_candidate(trend_v3, status="rejected", full_name="Isak Jonsson",
                                  strategy_number=12)
    raw = {
        "total": 1,
        "identities": [
            {"candidate_id": CANDIDATE_ID, "orphan_lineage": None,
             "experiment_count": 2, "last_tested_at": NOW}
        ],
        "candidates": [candidate],
        "experiments": [
            _experiment(BTC_RUN, "BTC/USD", datetime(2026, 10, 20, tzinfo=timezone.utc),
                        strategy={"trade_count": 7, "net_pnl_usd": "-12.5",
                                  "win_rate_pct": "42.8", "profit_factor": "0.8",
                                  "worst_max_drawdown_pct": "-9.1",
                                  "compound_return_pct": "-1.2"},
                        evidence_level="REJECTED",
                        evidence_level_detail={"reason": "negative_net_pnl"}),
            _experiment(ETH_RUN, "ETH/USD", NOW,
                        strategy={"trade_count": 5, "net_pnl_usd": "30"}),
        ],
        "windows": [
            {"experiment_id": UUID(BTC_RUN), "window_index": 1,
             "test_start": NOW, "test_end": NOW, "strategy_return_pct": "1.0",
             "trade_count": 3, "wins": 1, "losses": 2},
        ],
    }

    page = strategy_lab_page(raw, queue_jobs=[], limit=20, offset=0)

    assert page["total"] == 1 and page["has_more"] is False
    [strategy] = page["strategies"]
    assert strategy["candidate_id"] == str(CANDIDATE_ID)
    assert strategy["strategy_full_name"] == "Isak Jonsson"
    assert strategy["history"]["run_count"] == 2
    assert strategy["history"]["single_run"] is False
    assert strategy["history"]["symbols"] == ["BTC/USD", "ETH/USD"]
    eth, btc = strategy["history"]["runs"]  # newest first
    assert eth["symbol"] == "ETH/USD"
    assert btc["metrics"] == {
        "trade_count": 7,
        "net_pnl_usd": "-12.5",
        "execution_cost_usd": None,
        "return_pct": "-1.2",
        "win_rate_pct": "42.8",
        "profit_factor": "0.8",
        "max_drawdown_pct": "-9.1",
    }
    assert btc["rejection_reason"] == "negative_net_pnl"
    assert btc["timeframe_minutes"] == 1440
    assert btc["spec_version"] == "trend-following-candidates-v3"
    assert btc["window_count"] == 1
    assert eth["window_count"] == 0
    assert strategy["research_hub"]["available"] is True
    assert strategy["research_hub"]["jobs"] == []
    assert strategy["research_hub"]["profile"]["key"] == "trend-following"


def test_single_run_and_orphan_lineage() -> None:
    raw = {
        "total": 3,
        "identities": [
            {"candidate_id": None, "orphan_lineage": "baseline-v1",
             "experiment_count": 1, "last_tested_at": NOW}
        ],
        "candidates": [],
        "experiments": [
            _experiment(BTC_RUN, "BTC/USD", NOW, candidate_id=None,
                        return_pct="2.0", trade_count=4)
            | {"lineage": "baseline-v1", "timeframe_minutes": None}
        ],
        "windows": [],
    }

    page = strategy_lab_page(raw, queue_jobs=None, limit=1, offset=0)

    [strategy] = page["strategies"]
    assert page["has_more"] is True
    assert page["research_hub_available"] is False
    assert strategy["id"] == "lineage:baseline-v1"
    assert strategy["candidate_id"] is None
    assert strategy["origin"]["creator"] == UNKNOWN
    assert strategy["reusability"]["status"] == RESEARCH_ONLY
    assert strategy["history"]["single_run"] is True
    run = strategy["history"]["runs"][0]
    assert run["timeframe_minutes"] is None
    assert run["metrics"]["return_pct"] == "2.0"
    assert strategy["research_hub"] == {"available": False, "profile": None, "jobs": [],
                                       "batches": []}


def test_experiment_metrics_prefers_walk_forward_strategy_block() -> None:
    metrics = experiment_metrics(
        {"strategy": {"trade_count": 0, "net_pnl_usd": "0"}, "trade_count": 9}
    )
    assert metrics["trade_count"] == 0
    assert experiment_metrics({})["trade_count"] is None


# ------------------------------------------------------- Research Hub ---


def test_hub_jobs_link_by_candidate_experiment_or_pending_profile(trend_v3) -> None:
    candidate = _runner_candidate(trend_v3, status="rejected")
    jobs = [
        {"id": "by-candidate", "profile": "trend-following", "status": "rejected",
         "step": 0, "symbols": ["BTC/USD"], "result": {"candidate_id": str(CANDIDATE_ID)}},
        {"id": "by-experiment", "profile": None, "status": "completed", "step": None,
         "symbols": ["ETH/USD"], "result": {"experiment_ids": [BTC_RUN]}},
        {"id": "pending", "profile": "trend-following", "status": "pending",
         "step": 1, "symbols": ["ETH/USD"], "result": None},
        {"id": "pending-ai", "profile": "trend-following", "status": "pending",
         "step": 1, "symbols": ["ETH/USD"], "result": None,
         "parameter_overrides": {"atr_stop_multiple": "2.5"}},
        {"id": "other", "profile": "mean-reversion", "status": "pending",
         "step": 0, "symbols": ["BTC/USD"], "result": None},
    ]

    strategy = build_strategy(
        identity={"candidate_id": CANDIDATE_ID, "last_tested_at": NOW},
        candidate=candidate,
        experiments=[_experiment(BTC_RUN, "BTC/USD", NOW)],
        windows={},
        queue_jobs=jobs,
    )

    assert [j["id"] for j in strategy["research_hub"]["jobs"]] == [
        "by-candidate", "by-experiment", "pending",
    ]


def test_strategy_without_hub_profile() -> None:
    strategy = build_strategy(
        identity={"candidate_id": CANDIDATE_ID, "last_tested_at": None},
        candidate={"id": CANDIDATE_ID, "origin_type": "manual", "lineage": "custom-x",
                   "status": "draft", "evidence": {}, "genome": {}},
        experiments=[],
        windows={},
        queue_jobs=[],
    )

    assert strategy["research_hub"] == {"available": True, "profile": None, "jobs": [],
                                       "batches": []}
    assert strategy["history"]["run_count"] == 0


def test_a_strategy_shows_its_research_hub_outcome_not_the_holdout(trend_v3) -> None:
    # Strategy Lab labels a Research Hub-tested strategy by its batches'
    # development evidence (hub_batch_verdict), never by the candidate
    # row's status or the holdout block.
    from app.services.strategy_lab import hub_batch_verdict

    summary = {
        "batch_id": "b-g0", "candidate_id": str(CANDIDATE_ID), "generation": 0,
        "symbol": "BTC/USD", "state": "completed", "progress": {"done": 5, "total": 5},
        "development": {"blocks": [1, 2, 3, 4],
                        "evidence": {"classification": "passed",
                                     "reasons": ["risk_adjusted_challenger_gates_passed"]}},
        "holdout": {"metrics": {"trade_count": 2}, "used_for_ai": False},
    }
    verdict = hub_batch_verdict(summary)
    assert verdict["classification"] == "passed"
    assert verdict["development_blocks"] == [1, 2, 3, 4]
    assert "holdout" not in verdict
    other = {**verdict, "batch_id": "x", "candidate_id": "someone-else"}
    newer = {**verdict, "batch_id": "b-g1", "generation": 1, "classification": "failed"}
    raw = {
        "total": 1,
        "identities": [{"candidate_id": CANDIDATE_ID, "orphan_lineage": None,
                        "experiment_count": 0, "last_tested_at": NOW}],
        "candidates": [_runner_candidate(trend_v3, status="rejected")],
        "experiments": [],
        "windows": [],
    }
    page = strategy_lab_page(raw, queue_jobs=[], limit=20, offset=0,
                             hub_batches=[verdict, other, newer])
    [strategy] = page["strategies"]
    assert [b["batch_id"] for b in strategy["research_hub"]["batches"]] == ["b-g1", "b-g0"]
    assert strategy_lab_page(raw, queue_jobs=[], limit=20, offset=0)["strategies"][0][
        "research_hub"]["batches"] == []


def test_full_validation_is_offered_when_btc_and_eth_passed(trend_v3) -> None:
    from app.services.strategy_lab import hub_batch_verdict

    def verdict(symbol, classification):
        return hub_batch_verdict({
            "batch_id": f"b-{symbol}", "candidate_id": str(CANDIDATE_ID), "generation": 0,
            "symbol": symbol, "state": "completed",
            "development": {"blocks": [1, 2, 3, 4], "evidence": {"classification": classification}},
        })

    raw = {
        "total": 1,
        "identities": [{"candidate_id": CANDIDATE_ID, "orphan_lineage": None,
                        "experiment_count": 0, "last_tested_at": NOW}],
        "candidates": [_runner_candidate(trend_v3, status="draft")],
        "experiments": [], "windows": [],
    }

    def promotion(batches, entries=()):
        page = strategy_lab_page(raw, queue_jobs=[], limit=20, offset=0,
                                 hub_batches=batches, queue_entries=list(entries))
        return page["strategies"][0]["promotion"]

    both = [verdict("BTC/USD", "passed"), verdict("ETH/USD", "passed")]
    assert promotion(both)["full_validation_offered"] is True
    one = promotion([verdict("BTC/USD", "passed"), verdict("ETH/USD", "insufficient_trades")])
    assert one["full_validation_offered"] is False
    assert one["full_validation_refusals"] == ["eth_usd_insufficient_trades"]
    queued = promotion(both, [{"id": "fv", "kind": "candidate_validation",
                               "candidate_id": str(CANDIDATE_ID), "status": "running"}])
    assert queued["full_validation_entry"] == {"id": "fv", "status": "running", "run_now_requested_at": None}
    assert queued["full_validation_offered"] is False


def test_passed_ranking_needs_both_symbols_of_the_newest_generation_and_sorts_by_the_weaker_one() -> None:
    from app.services.strategy_lab import passed_order, passed_ranking

    def batch(cid, symbol, *, generation=0, classification="passed", sharpe=1.0, trades=30, state="completed"):
        return {"candidate_id": cid, "symbol": symbol, "generation": generation, "state": state,
                "classification": classification, "window_sharpe": sharpe, "trade_count": trades}

    batches = [
        batch("a", "BTC/USD", sharpe=2.0), batch("a", "ETH/USD", sharpe=0.6, trades=20),
        batch("b", "BTC/USD", sharpe=1.0), batch("b", "ETH/USD", sharpe=0.9),
        batch("c", "BTC/USD"),  # ETH missing
        batch("d", "BTC/USD"), batch("d", "ETH/USD", classification="failed"),
        # e passed in generation 0, but its newest generation failed on ETH.
        batch("e", "BTC/USD"), batch("e", "ETH/USD"),
        batch("e", "BTC/USD", generation=1), batch("e", "ETH/USD", generation=1, classification="failed"),
        batch("f", "BTC/USD"), batch("f", "ETH/USD", state="running"),
    ]
    ranking = passed_ranking(batches)
    assert set(ranking) == {"a", "b"}
    assert ranking["a"] == {"min_window_sharpe": 0.6, "trade_count": 50, "generation": 0}
    ordered = passed_order([{"candidate_id": "a"}, {"candidate_id": "b"}], ranking)
    # b's weaker symbol (0.9) beats a's (0.6), whatever a's BTC figure.
    assert [s["candidate_id"] for s in ordered] == ["b", "a"]
    assert ordered[0]["passed"]["min_window_sharpe"] == 0.9


def test_passed_ranking_reads_the_stored_string_figures_as_numbers() -> None:
    # The batch summary stores window_sharpe and trade_count as strings. min()
    # over strings compares lexicographically ("10.2" < "9.5") and the sort
    # key's unary minus raised TypeError (500 on ?passed=true, 2026-10-25).
    from app.services.strategy_lab import passed_order, passed_ranking

    def batch(cid, symbol, sharpe, trades="30"):
        return {"candidate_id": cid, "symbol": symbol, "generation": 0, "state": "completed",
                "classification": "passed", "window_sharpe": sharpe, "trade_count": trades}

    ranking = passed_ranking([
        batch("a", "BTC/USD", "1.1304"), batch("a", "ETH/USD", "0.8425", trades="22"),
        # Lexicographically "10.2" < "9.5"; numerically 9.5 is the weaker one.
        batch("b", "BTC/USD", "10.2"), batch("b", "ETH/USD", "9.5"),
        batch("c", "BTC/USD", "1.5"), batch("c", "ETH/USD", None),
        batch("d", "BTC/USD", "2.0"), batch("d", "ETH/USD", "not-a-number"),
    ])
    assert ranking["a"] == {"min_window_sharpe": 0.8425, "trade_count": 52, "generation": 0}
    assert ranking["b"]["min_window_sharpe"] == 9.5
    assert ranking["c"]["min_window_sharpe"] is None
    assert ranking["d"]["min_window_sharpe"] is None
    ordered = passed_order([{"candidate_id": c} for c in "abcd"], ranking)
    assert [s["candidate_id"] for s in ordered][:2] == ["b", "a"]
    assert {s["candidate_id"] for s in ordered[2:]} == {"c", "d"}
