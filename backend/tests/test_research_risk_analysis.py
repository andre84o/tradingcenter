"""Research risk analysis: CVaR / Expected Shortfall, liquidity stress and
decision-time regime performance (app.services.research_risk_analysis) and
their use by the Research Hub batches, the batch AI analysis, Research
Learning and the Strategy Advisor.

Covers: CVaR figures and insufficient samples (small, dependent, flat
tails), daily mark-to-market observations (not trade results), liquidity
stress with partial fills and skipped orders, regime comparison and its
evidence floors, lookahead protection of the regime label, holdout
exclusion, the AI's evidence and citations, unchanged existing results, and
no PAPER, Risk Guard or LIVE authority.
"""

from __future__ import annotations

import copy
import inspect
import json
import math
import random
from datetime import datetime, timedelta, timezone

import pytest

from app.config import Settings
from app.services import research_risk_analysis as rra
from app.services import research_validation_batches as batches
from app.services.research_ai_proposals import ground_citations, parse_batch_answer
from app.services.research_hub_queue import add_profile_test, append_generation
from tests.research_risk_fixtures import CAPITAL, block_results, candles, trade
from tests.test_research_validation_v2 import (
    SETTINGS,
    SYMBOL,
    FakeProvider,
    _fake_ai,  # noqa: F401 - autouse fixture: no real AI call
    batch,
    new_queue,
    orchestrator,
    result_for,
)

UTC = timezone.utc
DRIFT = {"trend_up": 0.015, "volatile": -0.015}


def _ppm(values):
    return [int(round(v * rra.PPM)) for v in values]


# --- CVaR / Expected Shortfall ------------------------------------------------------


def test_var_and_cvar_are_the_historical_tail_of_daily_returns():
    rng = random.Random(3)
    values = [rng.gauss(0.001, 0.01) for _ in range(400)]
    out = rra.historical_var_cvar(_ppm(values))
    assert out["status"] == rra.OK and out["reasons"] == []
    ordered = sorted(int(round(v * rra.PPM)) / rra.PPM for v in values)
    k = math.ceil(400 * 0.05)
    assert out["tail_observations"] == k == 20
    assert out["var_95_pct"] == pytest.approx(-ordered[k - 1] * 100, abs=1e-4)
    assert out["cvar_95_pct"] == pytest.approx(-sum(ordered[:k]) / k * 100, abs=1e-4)
    assert out["cvar_95_pct"] >= out["var_95_pct"]  # the shortfall is beyond VaR
    low, high = out["cvar_95_ci_90_pct"]
    assert low <= out["cvar_95_pct"] <= high
    assert out["method"] == "historical_simulation"
    assert out["observation"] == "daily_mark_to_market_return_after_costs"
    assert out["is_safety_rating"] is False
    # Deterministic: the same input gives the same interval.
    assert rra.historical_var_cvar(_ppm(values))["cvar_95_ci_90_pct"] == out["cvar_95_ci_90_pct"]


def test_cvar_small_sample_is_insufficient_evidence_without_a_figure():
    out = rra.historical_var_cvar(_ppm([0.01, -0.02, 0.005] * 30))
    assert out["status"] == rra.INSUFFICIENT_EVIDENCE
    assert "observations_below_250" in out["reasons"]
    assert out["var_95_pct"] is None and out["cvar_95_pct"] is None and out["cvar_95_ci_90_pct"] is None
    assert out["observations"] == 90  # what was there is still reported


def test_cvar_dependent_observations_reduce_the_effective_sample():
    rng = random.Random(11)
    value, series = 0.0, []
    for _ in range(400):
        value = 0.95 * value + rng.gauss(0, 0.004)  # strongly autocorrelated days
        series.append(value)
    out = rra.historical_var_cvar(_ppm(series))
    assert out["lag1_autocorrelation"] > 0.8
    assert out["effective_observations"] < rra.MIN_EFFECTIVE_OBSERVATIONS
    assert out["status"] == rra.INSUFFICIENT_EVIDENCE
    assert "effective_observations_below_200" in out["reasons"]


def test_cvar_of_mostly_flat_days_is_insufficient_never_safe():
    # 300 days, the strategy was in the market on 20: a flat tail says
    # nothing about losses and must never look like a riskless strategy.
    values = [0.0] * 280 + [0.002] * 15 + [-0.001] * 5
    out = rra.historical_var_cvar(_ppm(values))
    assert out["status"] == rra.INSUFFICIENT_EVIDENCE
    assert "active_days_below_60" in out["reasons"]
    assert "tail_mostly_flat_days" in out["reasons"]
    assert out["cvar_95_pct"] is None and out["is_safety_rating"] is False


def test_observations_are_daily_equity_changes_not_trade_results():
    start = datetime(2024, 1, 1, tzinfo=UTC)
    rows = candles(start, 12, seed=2)
    entry_t, exit_t = start + timedelta(hours=10), start + timedelta(days=3, hours=5)
    price = lambda t: next(  # noqa: E731 - close of the candle that closes at t
        r["close"] for r in rows if datetime.fromisoformat(r["open_time"]) + timedelta(hours=1) == t
    )
    one = trade(entry_t, exit_t, price(entry_t), price(exit_t), CAPITAL)
    result = {
        "window": {"index": 1, "test_start": start.isoformat(), "test_end": (start + timedelta(days=10)).isoformat()},
        "strategy": {"initial_capital_usd": "100", "trade_audit": [one],
                     "liquidity_model": {"max_volume_participation_pct": "0.10"}},
    }
    out = rra.analyze_block([result], candles=rows, interval_minutes=60, scenarios=())
    daily = out["daily"]["returns"]
    assert len(daily) == 10  # one observation per day, not one per trade
    assert out["daily"]["active_days"] == 4  # days 1-4 hold the position
    assert daily[4:] == [0] * 6  # flat after the exit
    # Day 1 ends with the position marked at the close; day 4 realises the
    # recorded net P&L; the days compound to the trade's result.
    q, fill = float(one["quantity"]), float(one["entry_fill_price_usd"])
    entry_fee = float(one["exchange_fee_usd"]) * fill / (fill + float(one["exit_fill_price_usd"]))
    mark = CAPITAL + q * (price(start + timedelta(days=1)) - fill) - entry_fee
    assert daily[0] == int(round((mark / CAPITAL - 1) * rra.PPM))
    growth = 1.0
    for value in daily:
        growth *= 1 + value / rra.PPM
    assert growth * CAPITAL == pytest.approx(CAPITAL + float(one["net_pnl_usd"]), abs=1e-3)


# --- liquidity stress ---------------------------------------------------------------


def _block(**kwargs):
    results, rows = block_results(datetime(2020, 1, 1, tzinfo=UTC), windows=2, days=60, **kwargs)
    return results, rows


def test_stress_baseline_reproduces_the_recorded_result_exactly():
    results, rows = _block(regime_drift={"trend_up": 0.01, "range": 0.01, "volatile": 0.01})
    out = rra.analyze_block(results, candles=rows, interval_minutes=60)
    recorded = sum(float(t["net_pnl_usd"]) for r in results for t in r["strategy"]["trade_audit"])
    scenarios = out["liquidity_stress"]["scenarios"]
    assert scenarios["baseline"]["net_pnl_usd"] == pytest.approx(recorded, abs=1e-6)
    assert scenarios["baseline"]["trades"]["full"] == scenarios["baseline"]["trades"]["requested"]
    # Costlier execution never improves a fully filled strategy.
    for name in ("wider_spread", "higher_slippage", "higher_fees"):
        assert scenarios[name]["net_pnl_usd"] < scenarios["baseline"]["net_pnl_usd"]
        assert scenarios[name]["trades"]["full"] == scenarios[name]["trades"]["requested"]
    combined = rra.combine_blocks([(1, "development", out)])
    stress = combined["liquidity_stress"]
    assert stress["baseline_source"] == "historical_backtest"
    assert stress["scenario_source"] == "simulated_assumptions"
    assert stress["scenarios"]["higher_fees"]["execution_cost_delta_usd"] > 0
    assert stress["scenarios"]["wider_spread"]["assumptions"]["extra_spread_bps"] == 10.0
    assert "assumptions" not in stress["scenarios"]["baseline"]  # the baseline is not an assumption


def test_thin_market_partially_fills_and_skips_entries_with_the_backtest_liquidity_model():
    results, rows = _block(regime_drift={"trend_up": 0.01, "range": 0.01, "volatile": 0.01})
    # Candle volume 50 at price ~100, 10 % participation: $500 per candle.
    # 5 % of the volume leaves $25 for a ~$100 order: partial fills.
    out = rra.analyze_block(results, candles=rows, interval_minutes=60, scenarios=(
        rra.StressScenario("thin", volume_factor=0.05),
        rra.StressScenario("thin_min_fill", volume_factor=0.05, min_fill_fraction=0.5),
        rra.StressScenario("no_volume", volume_factor=0.001, min_fill_fraction=0.01),
    ))
    rows_ = out["liquidity_stress"]["scenarios"]
    requested = rows_["baseline"]["trades"]["requested"]
    assert rows_["thin"]["trades"]["partial"] == requested and rows_["thin"]["trades"]["skipped"] == 0
    # A profitable strategy earns less when it can only buy part of its order.
    assert 0 < rows_["thin"]["net_pnl_usd"] < rows_["baseline"]["net_pnl_usd"]
    # Fills below the scenario's minimum are not taken: no P&L, no cost.
    assert rows_["thin_min_fill"]["trades"]["skipped"] == requested
    assert rows_["thin_min_fill"]["net_pnl_usd"] == 0 and rows_["thin_min_fill"]["fees_usd"] == 0
    assert rows_["no_volume"]["trades"]["skipped"] == requested
    combined = rra.combine_blocks([(1, "development", out)])["liquidity_stress"]["scenarios"]
    assert combined["thin_min_fill"]["executable_share"] == 0.0


def test_enough_volume_is_a_full_fill_not_a_rounding_partial():
    results, rows = _block(regime_drift=DRIFT)
    # 90 % of the volume still covers every order (about $450 per candle).
    out = rra.analyze_block(results, candles=rows, interval_minutes=60,
                            scenarios=(rra.StressScenario("ample", volume_factor=0.9),))
    ample = out["liquidity_stress"]["scenarios"]["ample"]
    assert ample["trades"]["partial"] == 0 and ample["trades"]["full"] == ample["trades"]["requested"]
    assert ample["net_pnl_usd"] == pytest.approx(out["liquidity_stress"]["scenarios"]["baseline"]["net_pnl_usd"])


def test_stress_without_candle_volumes_is_flagged_not_guessed():
    results, _ = _block()
    out = rra.analyze_block(results, candles=None, interval_minutes=60,
                            scenarios=(rra.StressScenario("thin", volume_factor=0.1),))
    thin = out["liquidity_stress"]["scenarios"]["thin"]["trades"]
    assert thin["capacity_unknown"] == thin["requested"] > 0


def test_protective_exits_are_not_volume_capped_like_in_the_backtest():
    start = datetime(2024, 1, 1, tzinfo=UTC)
    rows = candles(start, 5, seed=4, volume=50.0)
    t0, t1 = start + timedelta(hours=5), start + timedelta(hours=30)
    stop = trade(t0, t1, 100.0, 99.0, CAPITAL, intrabar=True)
    rule = trade(t0, t1, 100.0, 99.0, CAPITAL, intrabar=False)
    result = lambda t: {  # noqa: E731
        "window": {"index": 1, "test_start": start.isoformat(), "test_end": (start + timedelta(days=4)).isoformat()},
        "strategy": {"initial_capital_usd": "100", "trade_audit": [t],
                     "liquidity_model": {"max_volume_participation_pct": "0.10"}},
    }
    scenario = (rra.StressScenario("exit_penalty", volume_factor=0.5, unfilled_exit_penalty_bps=500),)
    s = rra.analyze_block([result(stop)], candles=rows, interval_minutes=60, scenarios=scenario)
    r = rra.analyze_block([result(rule)], candles=rows, interval_minutes=60, scenarios=scenario)
    # Entry capacity $250 covers the order either way; only the rule exit
    # meets an exit remainder... none here, so both are equal.
    assert s["liquidity_stress"]["scenarios"]["exit_penalty"]["net_pnl_usd"] == pytest.approx(
        r["liquidity_stress"]["scenarios"]["exit_penalty"]["net_pnl_usd"]
    )
    # A thin exit candle: the rule exit can sell only part of the position
    # and its remainder pays the penalty; the stop exit is never capped
    # (protective exits are not volume-limited in the backtest either).
    for row in rows:
        if datetime.fromisoformat(row["open_time"]) + timedelta(hours=1) == t1:
            row["volume_base"] = 5.0
    tiny = (rra.StressScenario("tiny", volume_factor=0.02, unfilled_exit_penalty_bps=500),)
    s = rra.analyze_block([result(stop)], candles=rows, interval_minutes=60, scenarios=tiny)
    r = rra.analyze_block([result(rule)], candles=rows, interval_minutes=60, scenarios=tiny)
    assert s["liquidity_stress"]["scenarios"]["tiny"]["trades"]["partial"] == 1
    assert r["liquidity_stress"]["scenarios"]["tiny"]["net_pnl_usd"] < s["liquidity_stress"]["scenarios"]["tiny"]["net_pnl_usd"]


def test_stress_scenarios_are_configurable_and_validated():
    custom = rra.parse_stress_scenarios('[{"name": "x2_slip", "slippage_multiplier": 2}]')
    assert custom == (rra.StressScenario("x2_slip", slippage_multiplier=2.0),)
    assert rra.parse_stress_scenarios("") == rra.DEFAULT_STRESS_SCENARIOS
    for bad in ("not json", "[]", '[{"name": "a", "slippage_multiplier": 0.5}]',
                '[{"name": "a", "colour": 1}]', '[{"name": "a"}, {"name": "a"}]',
                '[{"name": "baseline"}]', '[{"name": "a", "volume_factor": 0}]'):
        with pytest.raises(rra.ResearchRiskAnalysisError):
            rra.parse_stress_scenarios(bad)
    with pytest.raises(ValueError):
        Settings(_env_file=None, research_liquidity_stress_scenarios="[1]")


# --- regime performance -----------------------------------------------------------------


def test_regimes_are_compared_with_positive_negative_and_insufficient_evidence():
    a, rows_a = block_results(datetime(2020, 1, 1, tzinfo=UTC), regime_drift=DRIFT)
    b, rows_b = block_results(datetime(2022, 7, 1, tzinfo=UTC), seed=9, regime_drift=DRIFT)
    block_a = rra.analyze_block(a, candles=rows_a, interval_minutes=60, scenarios=())
    block_b = rra.analyze_block(b, candles=rows_b, interval_minutes=60, scenarios=())
    combined = rra.combine_blocks([(1, "development", block_a), (3, "validation", block_b)])
    regimes = combined["regimes"]
    assert regimes["source"] == "decision_time_point_in_time_regime"
    assert regimes["best"] == ["trend_up"]
    assert set(regimes["worst"]) >= {"volatile"}
    up = regimes["by_regime"]["trend_up"]
    assert up["evidence"] == rra.POSITIVE_EVIDENCE and up["consistent_across_blocks"] is True
    assert up["net_pnl_usd"] > 0 and up["t_stat"] >= rra.REGIME_T_THRESHOLD
    assert "consistent_earlier_and_later_blocks" in up["reasons"]
    for key in ("net_pnl_usd", "max_drawdown_pct", "trades", "positive_window_share"):
        assert up[key] is not None
    # Regime trades add up to the strategy's total.
    total = sum(r["net_pnl_usd"] for r in regimes["by_regime"].values())
    assert total == pytest.approx(combined["liquidity_stress"]["scenarios"]["baseline"]["net_pnl_usd"], abs=1e-4)


def test_too_few_trades_is_insufficient_and_never_a_recommendation():
    a, rows = block_results(datetime(2020, 1, 1, tzinfo=UTC), windows=1, days=20,
                            regime_drift={"trend_up": 0.05, "range": 0.05, "volatile": 0.05}, every_hours=60)
    block = rra.analyze_block(a, candles=rows, interval_minutes=60, scenarios=())
    combined = rra.combine_blocks([(1, "development", block), (3, "validation", block)])
    regimes = combined["regimes"]
    assert regimes["best"] == [] and regimes["worst"] == []
    for row in regimes["by_regime"].values():
        assert row["evidence"] == rra.INSUFFICIENT_EVIDENCE
        assert any(r.startswith("trades_below") or r.startswith("windows_below") for r in row["reasons"])
    assert combined["risk"]["status"] == rra.INSUFFICIENT_EVIDENCE


def test_a_positive_regime_needs_both_earlier_and_later_blocks_to_agree():
    up = {"trend_up": 0.01, "range": 0.0, "volatile": 0.0}
    down = {"trend_up": -0.01, "range": 0.0, "volatile": 0.0}
    a, rows_a = block_results(datetime(2020, 1, 1, tzinfo=UTC), regime_drift=up)
    b, rows_b = block_results(datetime(2022, 7, 1, tzinfo=UTC), seed=9, regime_drift=down)
    block_a = rra.analyze_block(a, candles=rows_a, interval_minutes=60, scenarios=())
    block_b = rra.analyze_block(b, candles=rows_b, interval_minutes=60, scenarios=())
    combined = rra.combine_blocks([(1, "development", block_a), (3, "validation", block_b)])
    row = combined["regimes"]["by_regime"]["trend_up"]
    assert row["consistent_across_blocks"] is False
    assert row["evidence"] != rra.POSITIVE_EVIDENCE
    assert "trend_up" not in combined["regimes"]["best"]


def test_regime_labels_without_the_point_in_time_marker_are_never_evidence():
    results, rows = _block(regime_drift=DRIFT)
    for r in results:
        for t in r["strategy"]["trade_audit"]:
            t["entry_market_regime"] = {"primary_regime": "trend_up"}  # e.g. a retrospective label
    block = rra.analyze_block(results, candles=rows, interval_minutes=60, scenarios=())
    assert list(block["regimes"]) == [rra.UNVERIFIED_REGIME]
    combined = rra.combine_blocks([(1, "development", block), (3, "validation", block)])
    row = combined["regimes"]["by_regime"][rra.UNVERIFIED_REGIME]
    assert row["evidence"] == rra.INSUFFICIENT_EVIDENCE and "no_point_in_time_regime_label" in row["reasons"]


def test_the_decision_time_regime_uses_only_candles_closed_before_the_decision():
    """Lookahead: changing every candle after a decision leaves the regime
    of that decision unchanged (the classifier reads closed snapshots)."""
    from app.services.backtest import prepare_multitimeframe_backtest
    from app.services.market_regime import classify_point_in_time_regime

    start = datetime(2024, 1, 1, tzinfo=UTC)
    base = candles(start, 40, seed=21, interval_minutes=60)
    slow = candles(start, 40, seed=22, interval_minutes=240)

    def regimes_until(sets, cutoff):
        prepared = prepare_multitimeframe_backtest(
            candle_sets=sets, symbol=SYMBOL, base_interval_minutes=60, evaluation_interval_minutes=60,
            history_candles=60, min_candles=40,
            evaluation_start=start + timedelta(days=20), evaluation_end=start + timedelta(days=30),
        )
        return {now: classify_point_in_time_regime(snaps) for _, now, snaps in prepared.evaluation_points
                if now <= cutoff}

    cutoff = start + timedelta(days=25)
    before = regimes_until({60: base, 240: slow}, cutoff)

    def shocked(rows, interval):
        out = []
        for row in rows:
            row = dict(row)
            if datetime.fromisoformat(row["open_time"]) + timedelta(minutes=interval) > cutoff:
                for key in ("open", "high", "low", "close"):
                    row[key] = row[key] * 3  # a future the decision cannot know
                row["volume_base"] = row["volume_base"] * 20
            out.append(row)
        return out

    after = regimes_until({60: shocked(base, 60), 240: shocked(slow, 240)}, cutoff)
    assert before and before == after
    assert all(r["point_in_time_only"] is True for r in before.values())


# --- batches: holdout, readiness, AI evidence ---------------------------------------


def _analysed_result(entry, *, seed, drift=DRIFT, marker=None):
    period = entry["test_period"]
    start = datetime.fromisoformat(period["start"]).replace(tzinfo=UTC)
    results, rows = block_results(start, windows=4, days=90, seed=seed, regime_drift=drift)
    analysis = rra.analyze_block(results, candles=rows, interval_minutes=60)
    if marker is not None:
        analysis["daily"]["returns"] = [marker] * len(analysis["daily"]["returns"])
    return {**result_for(entry), "research_analysis": {SYMBOL: analysis}}


def _finish_all(queue, *, holdout_marker=None, drift=DRIFT):
    for entry in batch(queue):
        marker = holdout_marker if entry["block"] == 5 else None
        queue.update_entry(entry["id"], {
            "status": "completed", "finished_at": "2026-10-22T03:00:00+00:00",
            "result": _analysed_result(entry, seed=entry["block"], drift=drift, marker=marker),
        })


def test_combine_refuses_the_holdout_block():
    with pytest.raises(rra.ResearchRiskAnalysisError):
        rra.combine_blocks([(5, "holdout", {"daily": {}, "version": rra.RISK_ANALYSIS_VERSION})])


def test_batch_analysis_waits_for_every_planned_block_and_excludes_the_holdout(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile="breakout-trend-v2", symbol=SYMBOL)
    entries = batch(queue)
    for entry in entries[:4]:
        queue.update_entry(entry["id"], {"status": "completed", "finished_at": "x",
                                         "result": _analysed_result(entry, seed=entry["block"])})
    # Four of five blocks: no combined analysis is shown yet.
    assert batches.batch_summary(batch(queue), settings=SETTINGS)["development"]["analysis"] is None
    # The holdout finishes with absurd daily losses: the combined analysis
    # (blocks 1-4) must not move.
    holdout = batch(queue)[4]
    queue.update_entry(holdout["id"], {"status": "completed", "finished_at": "x",
                                       "result": _analysed_result(holdout, seed=5, marker=-900_000)})
    analysis = batches.batch_summary(batch(queue), settings=SETTINGS)["development"]["analysis"]
    assert analysis is not None and analysis["blocks"] == [1, 2, 3, 4]
    assert analysis["holdout_included"] is False and analysis["independent_validation"] is False
    assert analysis["risk"]["worst_day_pct"] > -90
    direct = rra.combine_blocks([
        (e["block"], "development" if e["block"] <= 2 else "validation", e["result"]["research_analysis"][SYMBOL])
        for e in batch(queue)[:4]
    ])
    assert analysis["risk"] == direct["risk"]
    # The AI payload carries the compact analyses, never the holdout.
    payload = batches.analysis_payload(batch(queue), settings=SETTINGS, current_parameters={},
                                       tested_versions=[], parent_comparison=None, variants=1)
    assert payload["analyses"]["risk"]["cvar_95_pct"] == analysis["risk"]["cvar_95_pct"]
    assert payload["analyses"]["regimes_best"] == analysis["regimes"]["best"]
    assert "returns" not in json.dumps(payload["analyses"])  # no raw observations
    assert "-900" not in json.dumps(payload["analyses"])
    # Research Learning reads the same development analysis.
    dev = batches.development_entry(batch(queue), settings=SETTINGS)
    assert dev["result"]["research_analysis"]["risk"] == analysis["risk"]


def test_a_block_without_analysis_makes_the_batch_insufficient_not_guessed(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile="breakout-trend-v2", symbol=SYMBOL)
    for entry in batch(queue):
        result = _analysed_result(entry, seed=entry["block"])
        if entry["block"] == 2:
            result["research_analysis"] = {SYMBOL: {"status": "unavailable", "reason": "boom"}}
        queue.update_entry(entry["id"], {"status": "completed", "finished_at": "x", "result": result})
    analysis = batches.batch_summary(batch(queue), settings=SETTINGS)["development"]["analysis"]
    assert analysis["status"] == rra.INSUFFICIENT_EVIDENCE and analysis["missing_blocks"] == [2]
    assert analysis["risk"]["status"] == rra.INSUFFICIENT_EVIDENCE and "blocks_missing" in analysis["risk"]["reasons"]
    assert analysis["liquidity_stress"]["status"] == rra.INSUFFICIENT_EVIDENCE


def test_the_batch_ai_reads_the_analyses_and_its_citations_are_grounded(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile="breakout-trend-v2", symbol=SYMBOL)
    _finish_all(queue, holdout_marker=-777_777)
    FakeProvider.answer = {
        "forklaring": "Vinner i trend_up, förlorar i volatile.",
        "risker": [{"risk": "Stora dagliga förluster i svansen.", "analys": "risk"},
                   {"risk": "Kanten försvinner med bredare spread.", "analys": "likviditet"}],
        "forslag": [{"parameter": "trail_atr_multiple", "nytt_varde": 4, "motivering": "Volatile förlorar.",
                     "analyser": ["regim", "risk", "påhittad"]}],
    }
    stored = orchestrator.batch_analysis_for(queue, batch(queue)[0]["batch_id"], settings=SETTINGS)
    prompt = FakeProvider.calls[0]["prompt"]
    assert '"analyses"' in prompt and "cvar_95_pct" in prompt and "trend_up" in prompt
    assert "-77.7777" not in prompt and "777777" not in prompt
    assert stored["status"] == "completed"
    assert stored["analysis_basis"] == {"risk": "ok", "liquidity_stress": "ok", "regime": "ok"}
    assert [r["analysis"] for r in stored["risks"]] == ["risk", "liquidity_stress"]
    assert all(r["grounded"] for r in stored["risks"])
    proposal = stored["proposals"][0]
    assert proposal["analyses_used"] == ["regime", "risk"]  # an unknown name is never kept
    assert proposal["unsupported_analyses"] == []


def test_grounding_drops_citations_of_insufficient_analyses():
    answer = parse_batch_answer(json.dumps({
        "forklaring": "x",
        "risker": [{"risk": "svans", "analys": "risk"}, "plain text risk"],
        "forslag": [{"parameter": "p", "nytt_varde": 1, "motivering": "m", "analyser": ["risk", "regim"]}],
    }))
    grounded = ground_citations(answer, usable={"regime"})
    assert grounded["proposals"][0]["analyses_used"] == ["regime"]
    assert grounded["proposals"][0]["unsupported_analyses"] == ["risk"]
    assert grounded["risks"][0]["grounded"] is False and grounded["risks"][1]["grounded"] is True


def test_generations_compare_their_analyses_on_the_same_blocks(tmp_path):
    queue = new_queue(tmp_path)
    root = add_profile_test(queue, profile="breakout-trend-v2", symbol=SYMBOL)
    _finish_all(queue)
    proposal = {"id": "p-1", "batch_id": root["batch_id"], "parameter": "trail_atr_multiple",
                "proposed_value": "4", "resulting_overrides": {"trail_atr_multiple": "4"}, "status": "approved"}
    queue.update(lambda p: append_generation(p, proposal, added_by="test"))
    child = next(e for e in queue.load()["entries"] if e.get("generation") == 1)["batch_id"]
    for entry in batch(queue, child):
        queue.update_entry(entry["id"], {"status": "completed", "finished_at": "x",
                                         "result": _analysed_result(entry, seed=entry["block"] + 20)})
    result = batches.compare_generations(batch(queue, child), batch(queue, root["batch_id"]))
    analyses = result["analyses"]
    assert analyses["comparable"] is True and analyses["needs_verification"] is True
    assert "baseline" in analyses["stress_net_pnl_usd"] and "trend_up" in analyses["regimes"]


def test_regime_rankings_compare_only_identical_conditions_and_never_rank_insufficient(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile="breakout-trend-v2", symbol=SYMBOL)
    _finish_all(queue)
    add_profile_test(queue, profile="mean-reversion", symbol=SYMBOL)
    other = [e for e in queue.load()["entries"] if e["profile"] == "mean-reversion"]
    for entry in other:
        result = _analysed_result(entry, seed=entry["block"] + 40,
                                  drift={"trend_up": -0.015, "volatile": 0.015})
        result["costs"] = {"fee_bps_per_side": 26.0, "slippage_bps_per_side": 5.0}  # other costs
        queue.update_entry(entry["id"], {"status": "completed", "finished_at": "x", "result": result})
    profiles = batches.research_strategy_profiles(queue.load(), settings=SETTINGS)
    assert profiles["holdout_included"] is False and profiles["data"] == "development_blocks_only"
    assert len(profiles["profiles"]) == 2
    # Different costs: two comparison groups, never one ranking.
    assert len(profiles["rankings"]) == 2
    for group in profiles["rankings"]:
        assert group["strategies"] == 1
        for bucket in group["regimes"].values():
            for item in bucket["fits"]:
                assert item["t_stat"] >= rra.REGIME_T_THRESHOLD


# --- Research Learning and the Strategy Advisor -----------------------------------------


def test_research_learning_records_the_analyses_and_problems():
    from app.services.strategy_lab_learning import _analysis_problems, research_analyses

    results, rows = block_results(datetime(2020, 1, 1, tzinfo=UTC), regime_drift=DRIFT)
    block = rra.analyze_block(results, candles=rows, interval_minutes=60)
    combined = rra.combine_blocks([(1, "development", block), (3, "validation", block)])
    learned = research_analyses({"result": {"research_analysis": combined}})
    assert learned["regimes"]["positive"] == ["trend_up"]
    assert "volatile" in learned["regimes"]["negative"]
    assert learned["independent_validation"] is False
    assert "loses_in_regime:volatile" in _analysis_problems(learned)
    # A legacy one-symbol entry carries its own block analysis.
    legacy = research_analyses({"result": {"research_analysis": {SYMBOL: block}}})
    assert legacy["regimes"]["positive"] == []  # one block cannot confirm consistency
    assert research_analyses({"result": {}}) is None


def test_the_strategy_advisor_shows_regime_profiles_without_creating_issues(tmp_path):
    from app.services.agent_advisor import _research_analysis_findings
    from app.services.agent_advisor_issues import is_issue_finding

    queue = new_queue(tmp_path)
    add_profile_test(queue, profile="breakout-trend-v2", symbol=SYMBOL)
    _finish_all(queue)
    profiles = {"available": True, **batches.research_strategy_profiles(queue.load(), settings=SETTINGS)}
    findings = _research_analysis_findings(profiles)
    assert len(findings) == 1
    finding = findings[0]
    assert finding["severity"] == "info" and finding["category"] == "research"
    assert finding["evidence"]["regimes_best"] == ["trend_up"]
    assert "trend_up" in finding["title"]["en"] and "holdout excluded" in finding["detail"]["en"]
    assert not is_issue_finding(finding)
    assert _research_analysis_findings({"available": False, "profiles": []}) == []


def test_the_advisor_reads_an_unreadable_queue_as_unavailable(tmp_path):
    from app.services.agent_advisor_repository import PostgresAgentAdvisorRepository

    settings = Settings(_env_file=None, database_url="postgresql://x/y",
                        research_orchestrator_queue_path=str(tmp_path / "missing" / "queue.json"))
    repo = PostgresAgentAdvisorRepository(settings=settings)
    out = repo._research_strategy_analyses()
    assert out["available"] is True and out["profiles"] == []  # no queue yet: nothing to show
    (tmp_path / "bad.json").write_text("{not json")
    repo.settings = Settings(_env_file=None, database_url="postgresql://x/y",
                             research_orchestrator_queue_path=str(tmp_path / "bad.json"))
    assert repo._research_strategy_analyses()["available"] is False


# --- unchanged results and no execution authority ---------------------------------------


def test_the_analysis_never_mutates_the_stored_results():
    results, rows = _block(regime_drift=DRIFT)
    before = copy.deepcopy(results), copy.deepcopy(rows)
    rra.analyze_block(results, candles=rows, interval_minutes=60)
    assert (results, rows) == before


def test_the_orchestrator_stores_the_current_runs_analysis_per_symbol():
    diagnosis = {"trade_diagnosis": [
        {"symbol": SYMBOL, "run": "current", "research_analysis": {"version": "v", "daily": {}}},
        {"symbol": SYMBOL, "run": "previous", "research_analysis": {"version": "old"}},
        {"symbol": "ETH/USD", "research_analysis": {"version": "eth"}},
    ]}
    assert orchestrator.research_analyses(diagnosis, [SYMBOL]) == {SYMBOL: {"version": "v", "daily": {}}}


def test_research_risk_analysis_has_no_paper_risk_guard_or_live_authority():
    source = inspect.getsource(rra).lower()
    for word in ("public.paper", "risk_guard", "agent_strategy_assignments", "promotion_gate",
                 "activate_champion", "live_trading", "execute_paper_order", "insert into", "update public"):
        assert word not in source, word
    # Imports only the backtest's liquidity model and the domain enum.
    imports = {line.split()[1] for line in source.splitlines() if line.strip().startswith("from app.")}
    assert imports <= {"app.domain.models", "app.services.historical_liquidity"}


def test_the_diagnose_step_computes_the_analysis_on_the_backtest_base_interval():
    """``_trade_diagnosis_for``'s hook: the stored windows plus base-interval
    candles (loaded when the signal timeframe differs), never a backtest;
    a failure is recorded, never raised."""
    import asyncio
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "run_breakout_trend_candidates.py"
    spec = importlib.util.spec_from_file_location("rr_step5b", path)
    step5b = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(step5b)

    results, rows = _block(regime_drift=DRIFT)

    class Repo:
        calls: list[int] = []

        async def get_historical_candles_between(self, *, exchange, symbol, interval_minutes, start, end):
            Repo.calls.append(interval_minutes)
            return [r for r in rows if start <= datetime.fromisoformat(r["open_time"]) < end]

    candidate = {"validation_summary": {"per_symbol": {SYMBOL: {"base_interval_minutes": 60}}}}
    out = asyncio.run(step5b._research_analysis_for(
        backtest_repository=Repo(), settings=SETTINGS, candidate=candidate, symbol=SYMBOL,
        results=results, candles=[], interval=240,
    ))
    assert Repo.calls and set(Repo.calls) == {60}  # the base interval, per window
    assert out["inputs"]["candle_interval_minutes"] == 60 and out["inputs"]["candles"] > 0
    assert rra.is_block_analysis(out)
    bad = Settings(_env_file=None)
    object.__setattr__(bad, "research_liquidity_stress_scenarios", "[1]")
    failed = asyncio.run(step5b._research_analysis_for(
        backtest_repository=Repo(), settings=bad, candidate=candidate, symbol=SYMBOL,
        results=results, candles=rows, interval=60,
    ))
    assert failed["status"] == "unavailable" and not rra.is_block_analysis(failed)


def test_a_malformed_stored_analysis_never_hides_the_batch(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile="breakout-trend-v2", symbol=SYMBOL)
    _finish_all(queue)
    entry = batch(queue)[1]
    broken = dict(entry["result"])
    analysis = dict(broken["research_analysis"][SYMBOL])
    analysis["regimes"] = {"trend_up": {"trades": "many"}}
    broken["research_analysis"] = {SYMBOL: analysis}
    queue.update_entry(entry["id"], {"result": broken})
    summary = batches.batch_summary(batch(queue), settings=SETTINGS)
    assert summary["development"]["analysis"]["status"] == "unavailable"
    assert summary["development"]["evidence"]["classification"]  # the verdict is still there


def test_a_cut_off_batch_analysis_fails_closed_and_is_retried():
    # 2026-10-24: at 700 output tokens the answer stopped mid-JSON and the
    # raw text was shown as the explanation, with no risks.
    import asyncio
    from types import SimpleNamespace

    from app.services.research_ai_proposals import ResearchProposalError, analyze_batch

    cut = '{"forklaring": "Strategin har bara 9 affärer", "risker": [{"risk": "Likviditetsstress'
    with pytest.raises(ResearchProposalError):
        parse_batch_answer(cut)

    class Providers:
        def __init__(self, finish_reason):
            self.finish_reason = finish_reason

        async def call(self, **_):
            return SimpleNamespace(
                text=json.dumps({"forklaring": "x"}), finish_reason=self.finish_reason,
                provider="deepseek", model="deepseek-flash", input_tokens=1,
                output_tokens=2000, estimated_cost_usd=0,
            )

    with pytest.raises(ResearchProposalError, match="finish_reason=length"):
        asyncio.run(analyze_batch(payload={}, providers=Providers("length"),
                                  database_url=None, max_count=1))
    done = asyncio.run(analyze_batch(payload={}, providers=Providers("stop"),
                                     database_url=None, max_count=1))
    assert done["explanation"] == "x"

    stored_cut = {"status": "completed", "explanation": cut, "risks": [], "attempts": 1}
    assert orchestrator.cut_off_analysis(stored_cut) is True
    assert orchestrator.cut_off_analysis({**stored_cut, "explanation": "Strategin har…"}) is False
    assert orchestrator.cut_off_analysis({**stored_cut, "risks": [{"risk": "r"}]}) is False
    assert orchestrator.cut_off_analysis({**stored_cut, "status": "unavailable"}) is False
