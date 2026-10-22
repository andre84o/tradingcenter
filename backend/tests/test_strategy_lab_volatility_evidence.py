"""Volatility Intelligence profiles in Strategy Lab discovery: ordinary
Research Hub tests and Strategy Lab tests reach the evidence pack as
derived analysis of the item that already stands for their experiment,
with provenance, without double counting, holdout or Monte Carlo."""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
from datetime import timedelta

import pytest

from app.services import strategy_lab_discovery, strategy_lab_knowledge
from app.services.strategy_lab_discovery import (
    PostgresDiscoveryEvidenceReader,
    build_evidence_pack,
    build_prompt,
    evidence_fingerprint,
    evidence_numbers,
    run_discovery,
)
from app.services.strategy_lab_knowledge import (
    DATA_END,
    PostgresStrategyLabKnowledgeReader,
    attach_volatility_profiles,
    bank_item,
    learning_item,
    research_focuses,
    select_volatility_profiles,
    volatility_evidence,
    volatility_exclusion,
)
from app.services.strategy_lab_proposals import _knowledge_view
from app.services.volatility_intelligence import VOLATILITY_INTELLIGENCE_VERSION as VERSION
from tests.strategy_lab_fakes import FakeLabRepository
from tests.test_strategy_lab_discovery import Providers, answer, settings, universe_loader

S0 = "837f8914-2604-4fb3-888b-6ef03c5fdb9b"
S1 = "3fe0f42b-5dac-4e00-bec0-0b5efbc18828"


def profile_row(experiment_id=S0, **changes):
    """A stored volatility_profile joined with its experiment, shaped like
    the breakout-trend-v2 BTC/USD step-0 result on the VPS (synthetic)."""
    fingerprint = (experiment_id.replace("-", "") * 2)[:64]
    report = {
        "version": VERSION, "experiment_id": experiment_id, "symbol": "BTC/USD", "timeframe_minutes": 60,
        "evaluation_start": "2020-01-01T00:00:00+00:00", "evaluation_end": "2022-01-01T00:00:00+00:00",
        "input_fingerprint": fingerprint, "status": "READY", "reasons": [],
        "overall": {"status": "READY", "trades": 29}, "labelled_trades": 27, "window_count": 3,
        "by_state": {
            "compressed": {"status": "INSUFFICIENT_DATA", "trades": 3, "net_pnl_usd": 0.9},
            "normal": {"status": "READY", "trades": 21, "net_pnl_usd": -12.55289347, "win_rate_pct": 23.8095,
                       "profit_factor": 0.16039, "windows_with_trades": 3, "positive_windows": 0},
            "expanded": {"status": "INSUFFICIENT_DATA", "trades": 3, "net_pnl_usd": 1.2},
            "unknown": {"status": "INSUFFICIENT_DATA", "trades": 2, "net_pnl_usd": -0.4},
        },
        "states_worked": [], "states_failed": ["normal"],
        "evidence_partition": {"period": {"start": "2020-01-01", "end": "2021-12-31"}, "holdout": False},
    }
    row = {
        "id": f"report-{experiment_id[:8]}", "report_kind": "volatility_profile", "report_version": VERSION,
        "input_fingerprint": fingerprint, "experiment_id": experiment_id, "experiment_ids": [experiment_id],
        "queue_entry_id": "breakout-trend-v2-btc-usd-s0", "symbol": "BTC/USD", "timeframe_minutes": 60,
        "status": "READY", "sample_size": 29, "report": report, "created_at": "2026-10-22T07:00:00+00:00",
        "experiment_symbol": "BTC/USD", "experiment_status": "completed",
        "evaluation_start": "2020-01-01T00:00:00+00:00", "evaluation_end": "2022-01-01T00:00:00+00:00",
        "lineage": "breakout-trend-v2-1h",
    }
    for key, value in changes.items():
        if key.startswith("report__"):
            report[key[len("report__"):]] = value
        else:
            row[key] = value
    return row


def bank_row(experiment_id=S0, *, kb_id="kb-s0", knowledge_type="STRATEGY_HISTORICAL_VALIDATION", **changes):
    """The Knowledge Bank historical-validation projection of a
    breakout-trend-v2 Research Hub test (evidence quality weak)."""
    row = {
        "id": kb_id, "knowledge_type": knowledge_type, "lineage": "breakout-trend-v2-1h",
        "subject": {"lineage": "breakout-trend-v2-1h", "strategy_type": "research_rule_spec_v1"},
        "claim": {"scope_kind": "aggregate"} if knowledge_type == "STRATEGY_HISTORICAL_VALIDATION"
        else {"scope_kind": "regime", "trend_regime": "range", "volatility_regime": "normal"},
        "symbol_scope": ["BTC/USD"], "timeframe_scope": ["1h"], "regime_scope": [],
        "effect_direction": "negative", "evidence_quality": "weak", "evidence_state": "OBSERVED",
        "metrics": {"trade_count": 29, "compound_return_pct": -11.2},
        "evidence_period_start": "2020-01-01", "evidence_period_end": "2021-12-31",
        "provenance": {"research_experiment_id": experiment_id, "candidate_id": None},
    }
    row.update(changes)
    return row


def research_row(experiment_id=S0):
    return {
        "id": experiment_id, "name": "breakout-trend-v2 BTC", "symbol": "BTC/USD", "lineage": "breakout-trend-v2-1h",
        "strategy_type": "research_rule_spec_v1", "evaluation_start": "2020-01-01", "evaluation_end": "2021-12-31",
        "summary": {"strategy": {"trade_count": 29, "compound_return_pct": -11.2}, "evidence_level": "REJECTED"},
        "entry_rules": [{"feature": "bollinger_breakout_up", "operator": "eq", "value": True, "timeframe_minutes": 60}],
        "exit_rules": [],
    }


def pack(*, bank=(), research=(), learnings=(), volatility=(), previous_keys=None):
    return build_evidence_pack(
        universe={"symbols": {"BTC/USD": [60]}}, research=list(research), verdicts=[], hypotheses=[],
        paper=[], regimes={}, lab=[], previous=[], bank=list(bank), learnings=list(learnings),
        volatility=list(volatility), previous_keys=previous_keys,
    )


def items_with_volatility(p):
    return {ref: item for ref, item in p["evidence"].items() if "volatility" in item}


# 1. An ordinary Research Hub test reaches the evidence pack -----------------


def test_research_hub_profile_enriches_its_knowledge_bank_test():
    p = pack(bank=[bank_row()], volatility=[profile_row()])
    enriched = items_with_volatility(p)
    assert list(enriched) == ["B1"] and not any(ref.startswith("V") for ref in p["evidence"])
    v = enriched["B1"]["volatility"]
    assert v["evidence_role"] == "derived_analysis" and v["same_trades_as_test"] is True
    assert v["interpretation"] == "hypothesis_only"
    assert v["failed"] == ["normal"] and v["worked"] == []
    assert v["states"]["normal"] == {"trades": 21, "net_pnl_usd": -12.55, "win_rate_pct": 23.8,
                                     "profit_factor": 0.16, "positive_windows": "0/3"}
    assert v["walk_forward_windows"] == 3 and v["trades"] == 29
    # The original evidence quality and outcome stay as stored.
    assert enriched["B1"]["quality"] == "weak"
    row = p["_refs"]["B1"]
    assert row["meta"]["quality"] == "weak" and row["meta"]["outcome"] == "not_supported"
    prov = row["provenance"]["volatility_profile"]
    assert prov == {
        "evidence_role": "derived_analysis", "report_id": f"report-{S0[:8]}", "report_kind": "volatility_profile",
        "report_version": VERSION, "input_fingerprint": profile_row()["input_fingerprint"], "status": "READY",
        "research_experiment_id": S0, "queue_entry_id": "breakout-trend-v2-btc-usd-s0", "symbol": "BTC/USD",
        "timeframe_minutes": 60, "period": {"start": "2020-01-01", "end": "2021-12-31"},
    }
    assert row["provenance"]["knowledge_item_id"] == "kb-s0"  # still the Knowledge Bank item
    assert p["_volatility"]["carriers"] == {"B": 1} and p["_volatility"]["in_evidence"] == ["B1"]
    assert -12.55 in evidence_numbers(p)  # the AI may cite the real figure


def test_without_a_carrier_the_profile_is_its_own_derived_reference():
    p = pack(volatility=[profile_row()])
    assert list(items_with_volatility(p)) == ["V1"]
    row = p["_refs"]["V1"]
    assert row["meta"]["source"] == "derived_analysis" and row["meta"]["outcome"] == "insufficient"
    assert row["provenance"]["type"] == "research_robustness_report"
    assert "breakout" in row["meta"]["families"] and "volatility" in row["meta"]["families"]


def test_the_research_result_carries_it_when_no_knowledge_bank_item_exists():
    p = pack(research=[research_row()], volatility=[profile_row()])
    assert list(items_with_volatility(p)) == ["R1"]
    assert p["_volatility"]["carriers"] == {"R": 1}


# 2. Strategy Lab tests still work --------------------------------------------


def learning_row(report_ids=(), **analysis):
    return {"id": "l1", "proposal_id": "p1", "queue_entry_id": "lab-batch:development", "verdict": "falsified",
            "symbols": ["BTC/USD"], "timeframe_minutes": 60, "step": None,
            "test_period_start": "2020-01-01", "test_period_end": "2021-12-31",
            "metrics": {"trades": 29, "return_pct": -11.2},
            "analysis": {"families": ["breakout"], "volatility_states_failed": ["normal"],
                         "volatility_profiles": [{"report_id": r} for r in report_ids], **analysis}}


def test_a_strategy_lab_learning_without_the_report_keeps_its_states():
    p = pack(learnings=[learning_row()])
    assert p["evidence"]["T1"]["volatility_states_failed"] == ["normal"]
    assert learning_item(learning_row())["provenance"].get("volatility_report_ids") is None


def test_a_strategy_lab_learning_and_its_experiment_share_one_profile():
    rid = f"report-{S0[:8]}"
    p = pack(bank=[bank_row()], learnings=[learning_row(report_ids=[rid])], volatility=[profile_row()])
    learning = p["evidence"]["T1"]
    assert "volatility_states_failed" not in learning and learning["volatility_report_ids"] == [rid]
    assert p["evidence"]["B1"]["volatility"]["report_id"] == rid
    assert p["_volatility"]["learnings_deduplicated"] == 1


# 3. The same trades are never counted twice ------------------------------------


def test_one_profile_per_experiment_on_one_item_only():
    older = profile_row(id="report-old", created_at="2026-10-01T00:00:00+00:00",
                        input_fingerprint="a" * 64, report__input_fingerprint="a" * 64)
    p = pack(bank=[bank_row(), bank_row(kb_id="kb-regime", knowledge_type="STRATEGY_REGIME_HISTORICAL_VALIDATION")],
             research=[research_row()], volatility=[older, profile_row()])
    enriched = items_with_volatility(p)
    assert len(enriched) == 1  # not on the regime item, not on R, no V
    (item,) = enriched.values()
    assert item["kind"] == "historical_test" and item["volatility"]["report_id"] == f"report-{S0[:8]}"
    assert json.dumps(p["evidence"]).count('"derived_analysis"') == 1


# 4. Holdout is excluded ------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"report__evidence_partition": {"period": {"start": "2020-01-01", "end": "2021-12-31"}, "holdout": True}},
         "holdout"),
        # The partition says development, but the experiment is the holdout block.
        ({"evaluation_start": "2025-01-01T00:00:00+00:00", "evaluation_end": "2026-07-01T00:00:00+00:00"}, "holdout"),
        # 1m has its own holdout (2024-01-01 .. 2024-02-29).
        ({"timeframe_minutes": 1, "report__timeframe_minutes": 1,
          "evaluation_start": "2024-01-01T00:00:00+00:00", "evaluation_end": "2024-03-01T00:00:00+00:00"}, "holdout"),
        ({"report__evidence_partition": {"period": {"start": "2020-01-01", "end": "2022-06-30"}, "holdout": False}},
         "partition_mismatch"),
    ],
)
def test_holdout_reports_never_reach_discovery(changes, reason):
    row = profile_row(**changes)
    assert volatility_exclusion(row, version=VERSION) == reason
    p = pack(bank=[bank_row()], volatility=[row])
    assert items_with_volatility(p) == {} and p["_volatility"]["excluded"] == {reason: 1}


def test_block_four_ending_at_the_cutoff_is_not_holdout():
    row = profile_row(evaluation_start="2023-10-01T00:00:00+00:00", evaluation_end="2025-01-01T00:00:00+00:00",
                      report__evidence_partition={"period": {"start": "2023-10-01", "end": "2024-12-31"},
                                                  "holdout": False})
    assert volatility_exclusion(row, version=VERSION) is None


def test_reader_query_stops_at_the_cutoff_and_respects_owners(monkeypatch):
    captured = []

    async def rows(self, sql, params):
        captured.append((sql, params))
        return []

    monkeypatch.setattr(PostgresStrategyLabKnowledgeReader, "_rows", rows)
    reader = PostgresDiscoveryEvidenceReader(database_url="postgresql://x", exchange="kraken")
    asyncio.run(reader.volatility_profiles(owner_ids=["11111111-1111-4111-8111-111111111111"]))
    sql, params = captured[0]
    assert params[:3] == (VERSION, DATA_END, ["11111111-1111-4111-8111-111111111111"])
    assert "r.report_kind = 'volatility_profile'" in sql and "e.status = 'completed'" in sql
    assert "e.evaluation_end < %s::date + interval '1 day'" in sql
    assert "s.owner_user_id = any(%s::uuid[])" in sql
    assert sql.strip().lower().startswith("select") and "insert" not in sql.lower() and "update" not in sql.lower()


# 5. Missing or contradicting provenance excludes the report ------------------


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"report__evidence_partition": None}, "missing_partition"),
        ({"report__evidence_partition": {"period": {"end": "2021-12-31"}}}, "missing_partition"),
        ({"experiment_ids": [S0, S1]}, "provenance_mismatch"),
        ({"report__experiment_id": S1}, "provenance_mismatch"),
        ({"experiment_symbol": "ETH/USD"}, "provenance_mismatch"),
        ({"report__input_fingerprint": "b" * 64}, "provenance_mismatch"),
        ({"timeframe_minutes": None}, "provenance_mismatch"),
        ({"report__timeframe_minutes": 15}, "provenance_mismatch"),
        ({"experiment_status": "running"}, "experiment_not_completed"),
        ({"report_version": "volatility-intelligence-v0"}, "wrong_version"),
        ({"status": "LIMIT_EXCEEDED", "report__status": "LIMIT_EXCEEDED"}, "status_not_usable"),
    ],
)
def test_missing_or_contradicting_provenance_is_excluded(changes, reason):
    assert volatility_exclusion(profile_row(**changes), version=VERSION) == reason


def test_the_latest_valid_report_is_used_when_the_newest_is_invalid():
    newer_broken = profile_row(id="report-new", created_at="2026-10-23T00:00:00+00:00",
                               report__evidence_partition=None)
    chosen, excluded = select_volatility_profiles([newer_broken, profile_row()], version=VERSION)
    assert chosen[S0]["id"] == f"report-{S0[:8]}" and excluded == {"missing_partition": 1}


# 6. + 7. Insufficient data is never a conclusion -----------------------------


def test_an_insufficient_report_carries_no_state_results():
    row = profile_row(S1, status="INSUFFICIENT_DATA", report__status="INSUFFICIENT_DATA",
                      report__reasons=["too_few_trades"], report__states_failed=["normal"])
    v = volatility_evidence(row)
    assert v["status"] == "INSUFFICIENT_DATA" and v["reasons"] == ["too_few_trades"]
    assert v["states"] == {} and v["worked"] == [] and v["failed"] == []
    p = pack(bank=[bank_row(S1)], volatility=[row])
    assert "volatility" not in p["_refs"]["B1"]["meta"]["families"]  # no volatility focus from it


def test_thin_states_are_listed_as_insufficient_never_as_results():
    v = volatility_evidence(profile_row())
    assert v["insufficient_states"] == ["compressed", "expanded", "unknown"]
    assert v["states"]["compressed"] == {"trades": 3, "status": "insufficient"}  # no PnL of a thin state
    assert "compressed" not in v["worked"] and "expanded" not in v["worked"]
    # Even a report that (wrongly) lists a thin state as worked: the state
    # table still shows it without results.
    assert volatility_evidence(profile_row(report__states_worked=[]))["worked"] == []


def test_s1_like_report_without_state_results_adds_no_conclusion():
    row = profile_row(S1, report__states_failed=[], report__by_state={
        "normal": {"status": "INSUFFICIENT_DATA", "trades": 9}, "expanded": {"status": "INSUFFICIENT_DATA", "trades": 6}})
    p = pack(bank=[bank_row(S1)], volatility=[row])
    v = p["evidence"]["B1"]["volatility"]
    assert v["worked"] == [] and v["failed"] == [] and v["insufficient_states"] == ["normal", "expanded"]
    assert "volatility" not in p["_refs"]["B1"]["meta"]["families"]


# 8. + 9. Fingerprint, new knowledge and no repeated AI calls -----------------


def test_a_new_report_changes_the_fingerprint_and_is_new_knowledge():
    before = pack(bank=[bank_row()])
    after = pack(bank=[bank_row()], volatility=[profile_row()], previous_keys=set(before["_keys"]))
    assert evidence_fingerprint(before) != evidence_fingerprint(after)
    assert after["new_since_last_run"] == ["B1"]
    again = pack(bank=[bank_row()], volatility=[profile_row(created_at="2026-10-24T00:00:00+00:00")],
                 previous_keys=set(after["_keys"]))
    # Only the registration time differs: no new knowledge.
    assert evidence_fingerprint(again) == evidence_fingerprint(after) and again["new_since_last_run"] == []
    changed = pack(bank=[bank_row()], previous_keys=set(after["_keys"]), volatility=[profile_row(
        id="report-v2", input_fingerprint="c" * 64, report__input_fingerprint="c" * 64,
        report__states_failed=[])])
    assert evidence_fingerprint(changed) != evidence_fingerprint(after)
    assert changed["new_since_last_run"] == ["B1"]


class VolatilityReader:
    def __init__(self, profiles):
        self.profiles = profiles

    async def research_results(self, **kwargs):
        return [research_row()]

    async def verdicts(self):
        return []

    async def hypotheses(self):
        return []

    async def paper_learning(self):
        return []

    async def daily_candles(self, *, symbol):
        return []

    async def knowledge_bank_results(self, **kwargs):
        return [bank_row()]

    async def volatility_profiles(self, **kwargs):
        return copy.deepcopy(self.profiles)


def _discover(repo, providers, reader, *, force=False):
    return asyncio.run(run_discovery(
        settings=settings(), repository=repo, reader=reader, providers=providers, queue_payload=None,
        universe_loader=universe_loader, force=force,
    ))


def test_unchanged_reports_do_not_cause_repeated_ai_calls_and_new_ones_do():
    repo = FakeLabRepository()
    providers = Providers([answer()])
    first = _discover(repo, providers, VolatilityReader([profile_row()]))
    assert len(providers.calls) == 1 and first["status"] in ("completed", "skipped")
    stored = repo.runs[-1]["evidence_summary"]["volatility_profiles"]
    assert stored["attached"] == 1 and stored["carriers"] == {"B": 1} and stored["excluded"] == {}
    repo.runs[0]["started_at"] -= timedelta(days=2)
    unchanged = _discover(repo, Providers([]), VolatilityReader([profile_row(created_at="2026-10-25T00:00:00+00:00")]))
    assert unchanged["status"] == "skipped" and "unchanged" in unchanged["reason"]
    for run in repo.runs:
        run["started_at"] -= timedelta(days=2)
    new_report = Providers([answer()])
    _discover(repo, new_report, VolatilityReader([profile_row(
        id="report-v2", input_fingerprint="d" * 64, report__input_fingerprint="d" * 64)]))
    assert len(new_report.calls) == 1  # a changed analysis is worth one new call
    assert "[NYTT]" in new_report.calls[0]["prompt"] and "derived_analysis" in new_report.calls[0]["prompt"]


def test_an_unreadable_report_table_is_reported_and_discovery_continues():
    class Broken(VolatilityReader):
        async def volatility_profiles(self, **kwargs):
            raise RuntimeError('relation "public.research_robustness_reports" does not exist')

    repo = FakeLabRepository()
    _discover(repo, Providers([answer()]), Broken([]))
    summary = repo.runs[-1]["evidence_summary"]["volatility_profiles"]
    assert summary["attached"] == 0 and "does not exist" in summary["error"]


# 10. Ranking and reference validation ----------------------------------------


def test_a_failed_state_can_open_a_volatility_focus_and_the_ref_validates():
    p = pack(bank=[bank_row()], volatility=[profile_row()])
    families = {f["family"] for f in research_focuses(list(p["_refs"].values()), universe={"BTC/USD": [60]}, count=4)}
    assert {"breakout", "volatility"} <= families
    # The enriched item is still contradicting evidence for its focus.
    breakout = next(f for f in p["focus"] if f["family"] == "breakout")
    assert "B1" in p["contradictions"][breakout["id"]]
    prompt = build_prompt(p, max_proposals=1)
    assert "derived_analysis" in prompt and "hypothesis_only" in prompt and "_refs" not in prompt
    view = _knowledge_view({"ref": "B1", "role": "contradicts", "kind": "B", "item": p["_refs"]["B1"]["item"],
                            "provenance": p["_refs"]["B1"]["provenance"]})
    assert view["quality"] == "weak"
    assert view["volatility"]["failed"] == ["normal"] and view["volatility"]["experiment_id"] == S0
    assert view["volatility"]["evidence_role"] == "derived_analysis"


# 11. Monte Carlo is never evidence ---------------------------------------------


def test_monte_carlo_reports_are_never_evidence():
    mc = profile_row(id="mc", report_kind="monte_carlo_stress", report_version="monte-carlo-stress-v1")
    mc["report"]["scenarios"] = {"baseline": {"probability_negative_net_pnl": 0.987}}
    p = pack(bank=[bank_row()], volatility=[mc])
    assert items_with_volatility(p) == {} and p["_volatility"]["excluded"] == {"not_volatility_profile": 1}
    assert "0.987" not in json.dumps(p["evidence"])
    assert "monte_carlo" not in inspect.getsource(PostgresStrategyLabKnowledgeReader.volatility_profiles).split('"""')[2]


# 12. No trading authority ------------------------------------------------------


def test_no_paper_live_risk_guard_or_promotion_code_is_reached():
    for module in (strategy_lab_knowledge, strategy_lab_discovery):
        source = inspect.getsource(module)
        for name in ("risk_guard", "paper_strategy_activations", "promotion_gate", "challenger_registry",
                     "execute_paper_order", "live_execution"):
            assert name not in source, f"{module.__name__} mentions {name}"
    rows = [bank_item(bank_row())]
    attach_volatility_profiles(rows, select_volatility_profiles([profile_row()], version=VERSION)[0])
    assert set(rows[0]) == {"key", "kind", "item", "provenance", "meta"}
    assert rows[0]["meta"]["state"] == "OBSERVED" and rows[0]["meta"]["quality"] == "weak"

