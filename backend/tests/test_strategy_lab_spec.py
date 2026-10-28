"""Strategy Lab specs: strict validation of AI proposals and compilation to
runnable research_rule_spec_v1 candidates."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.models import BacktestMode
from app.services.backtest import run_multitimeframe_backtest
from app.services.paper_activation import paper_runtime_compatibility
from app.services.strategy_lab_spec import (
    StrategySpecError,
    check_genome,
    compile_candidates,
    compile_genome,
    logic_fingerprint,
    normalize_proposal,
    rule_signature,
    spec_fingerprint,
    unsupported_percent_claims,
)

UNIVERSE = {"BTC/USD": [5, 15, 60, 240], "ETH/USD": [5, 60]}
REFS = {"R1", "K1", "M1"}
PROPOSAL_ID = "3f2a9c1e-0000-4000-8000-000000000001"


def raw_proposal(**changes):
    raw = {
        "name": "EMA200 + RSI + ATR Momentum",
        "summary": "Köper bara över EMA200 när RSI bekräftar momentum. Otestad hypotes.",
        "why": "R1 visar att breakouts förlorar i svag trend; ett trendfilter kan ta bort dem.",
        "symbols": ["BTC/USD", "ETH/USD"],
        "timeframes": [5],
        "entry_rules": [
            {"feature": "close_price", "operator": "gt", "compare_to": "ema_200"},
            {"feature": "rsi_14", "operator": "between", "value": [70, 55]},
            {"feature": "adx_14", "operator": "gte", "value": 20, "timeframe": 60},
        ],
        "exit_rules": [{"feature": "rsi_14", "operator": "lt", "value": 45}],
        "risk": {
            "stop": {"type": "atr", "atr_multiple": 2},
            "take_profit_rr": 2,
            "trailing_stop": {"atr_multiple": 3, "activation_r": 1},
            "max_hold_hours": 48,
        },
        "risk_management": "ATR-stopp och trailing.",
        "market_conditions": {"intended": ["stark trend"], "risky": ["sidledes marknad"]},
        "supporting_evidence": [{"ref": "R1", "note": "breakouts förlorade"}, {"ref": "X9", "note": "påhittad"}],
        "contradicting_evidence": [{"ref": "K1", "note": "momentum var svagt"}],
        "complexity": "low",
    }
    raw.update(changes)
    return raw


def normalize(raw, numbers=None):
    return normalize_proposal(raw, universe=UNIVERSE, evidence_refs=REFS, evidence_numbers=numbers)


def test_a_valid_proposal_is_normalized():
    p = normalize(raw_proposal(), numbers=[])
    spec = p["spec"]
    assert spec["direction"] == "long"
    assert spec["symbols"] == ["BTC/USD", "ETH/USD"]
    assert spec["entry_rules"][1]["value"] == [55.0, 70.0]  # between sorted
    assert spec["entry_rules"][2]["timeframe"] == 60
    # Evidence the AI was not shown is dropped, never trusted.
    assert [e["ref"] for e in p["supporting_evidence"]] == ["R1"]
    assert p["indicators"] == ["adx_14", "atr_14", "close_price", "ema_200", "rsi_14"]


@pytest.mark.parametrize(
    "changes, code",
    [
        ({"direction": "short"}, "outside_trading_model"),
        ({"leverage": 3}, "outside_trading_model"),
        ({"symbols": ["DOGE/USD"]}, "untestable_symbol"),
        ({"timeframes": [2]}, "invalid_timeframe"),
        ({"timeframes": [15], "symbols": ["ETH/USD"]}, "untestable_timeframe"),
        ({"entry_rules": [{"feature": "magic_line", "operator": "gt", "value": 1}]}, "unknown_feature"),
        ({"entry_rules": [{"feature": "rsi_14", "operator": "gt", "value": 140}]}, "out_of_range"),
        ({"entry_rules": [{"feature": "rsi_14", "operator": "eq", "value": 50}]}, "invalid_operator"),
        ({"entry_rules": [{"feature": "ema_200", "operator": "gt", "value": 30000}]}, "invalid_rule"),
        ({"entry_rules": [{"feature": "macd_histogram", "operator": "gt", "value": 5}]}, "invalid_value"),
        ({"entry_rules": [{"feature": "close_price", "operator": "gt", "compare_to": "rsi_14"}]}, "invalid_comparison"),
        ({"entry_rules": [{"feature": "trend_direction", "operator": "eq", "value": "moon"}]}, "invalid_value"),
        ({"timeframes": [15], "symbols": ["BTC/USD"],
          "entry_rules": [{"feature": "rsi_14", "operator": "gt", "value": 50, "timeframe": 5}]}, "invalid_timeframe"),
        ({"entry_rules": []}, "invalid_rules"),
        ({"supporting_evidence": [{"ref": "Z1", "note": "x"}]}, "no_supporting_evidence"),
        ({"risk": {"stop": {"type": "percent", "percent": 2}, "max_hold_hours": 10}}, "invalid_stop"),
        ({"risk": {"stop": {"type": "atr", "atr_multiple": 9}, "max_hold_hours": 10}}, "out_of_range"),
        ({"risk": {"stop": {"type": "atr", "atr_multiple": 2}, "max_hold_hours": 9999}}, "out_of_range"),
        ({"name": "x"}, "invalid_field"),
    ],
)
def test_invalid_proposals_fail_closed(changes, code):
    with pytest.raises(StrategySpecError) as exc:
        normalize(raw_proposal(**changes))
    assert exc.value.code == code


def test_invented_figures_make_a_proposal_invalid():
    raw = raw_proposal(why="R1 gav 37 % avkastning, så detta bör fungera.")
    with pytest.raises(StrategySpecError) as exc:
        normalize(raw, numbers=[4.2, 12.0])
    assert exc.value.code == "unsupported_numeric_claim"
    # A figure that is in the evidence (rounded) is fine.
    assert normalize(raw_proposal(why="R1 förlorade 4,2 % netto."), numbers=[-4.21])
    assert unsupported_percent_claims(["12 %"], [12.0]) == []


def test_new_capabilities_must_be_declared_and_used():
    rule = {"feature": "keltner_squeeze", "operator": "eq", "value": True}
    with pytest.raises(StrategySpecError):
        normalize(raw_proposal(entry_rules=[rule]))
    p = normalize(raw_proposal(
        entry_rules=[rule],
        new_capabilities=[{"name": "keltner_squeeze", "description": "Bollinger inuti Keltner", "why": "squeeze"}],
    ))
    assert p["spec"]["entry_rules"][0]["unresolved"] is True
    with pytest.raises(StrategySpecError):
        normalize(raw_proposal(new_capabilities=[{"name": "unused_thing", "description": "x"}]))
    with pytest.raises(StrategySpecError):  # an existing feature is not new
        normalize(raw_proposal(new_capabilities=[{"name": "rsi_14", "description": "x"}]))


def test_fingerprints_ignore_the_name_and_separate_idea_from_scope():
    a = normalize(raw_proposal())
    renamed = normalize(raw_proposal(name="Something else entirely"))
    reordered = raw_proposal()
    reordered["entry_rules"] = list(reversed(reordered["entry_rules"]))
    other_scope = normalize(raw_proposal(symbols=["BTC/USD"], timeframes=[15]))
    assert a["spec_fingerprint"] == renamed["spec_fingerprint"]
    assert a["spec_fingerprint"] == normalize(reordered)["spec_fingerprint"]
    assert a["spec_fingerprint"] != other_scope["spec_fingerprint"]
    assert a["logic_fingerprint"] == other_scope["logic_fingerprint"]
    assert spec_fingerprint(a["spec"]) == a["spec_fingerprint"]
    assert logic_fingerprint(a["spec"]) == a["logic_fingerprint"]
    assert "rsi_14:between" in rule_signature(a["spec"]["entry_rules"])


def _proposal(**changes):
    p = normalize(raw_proposal(**changes))
    return {**p, "id": PROPOSAL_ID, "provider": "deepseek", "model": "deepseek-flash", "discovery_run_id": None}


def test_compile_produces_a_runnable_research_genome():
    candidates = compile_candidates(_proposal(timeframes=[5, 15], symbols=["BTC/USD"]))
    assert [c["spec_version"] for c in candidates] == ["v1-5m", "v1-15m"]
    five = candidates[0]["genome"]
    assert five["research_only"] is True
    assert five["strategy_type"] == "research_rule_spec_v1"
    assert five["lineage"] == "strategy-lab-3f2a9c1e0000"
    assert five["research_evaluation_interval_minutes"] == 5
    assert "research_evaluation_interval_minutes" not in candidates[1]["genome"]
    rules = five["rule_spec"]["entry_rules"]
    assert rules[0] == {"timeframe_minutes": 5, "feature": "lab_close_price_gt_ema_200", "operator": "eq", "value": True}
    assert {"timeframe_minutes": 5, "feature": "ema_200_warmup_complete", "operator": "eq", "value": True} in rules
    assert rules[2]["timeframe_minutes"] == 60  # confirmation timeframe kept
    adapter = five["rule_spec"]["feature_adapters"]["lab_close_price_gt_ema_200"]
    assert adapter["expression"] == {"op": "gt", "args": [{"field": "close_price"}, {"field": "ema_200"}]}
    assert five["research_entry_risk"] == {
        "policy_version": "atr-entry-risk-v1", "atr_timeframe_minutes": 5,
        "atr_multiple": 2.0, "take_profit_rr": 2.0,
    }
    assert five["research_exit_policy"]["atr_trail"] == {"atr_multiple": 3.0, "atr_timeframe": 5, "activation_r": 1.0}
    assert five["research_history_candles"] == 240
    for candidate in candidates:
        assert check_genome(candidate["genome"]) == []
        assert candidate["evidence"]["origin"] == "strategy_lab_ai"
        assert candidate["evidence"]["design_version"].startswith("strategy-lab-candidates-v1-")


def test_compile_is_deterministic_so_a_rebuild_is_idempotent():
    first = compile_candidates(_proposal())
    again = compile_candidates(_proposal())
    assert [(c["id"], c["fingerprint"]) for c in first] == [(c["id"], c["fingerprint"]) for c in again]
    assert compile_candidates(_proposal(), version=2)[0]["id"] != first[0]["id"]


def test_percent_stop_and_unresolved_capability():
    p = _proposal(risk={"stop": {"type": "percent", "percent": 1.5}, "take_profit_rr": 1.5, "max_hold_hours": 24})
    genome = compile_genome(p["spec"], timeframe=5, lineage="strategy-lab-x")
    assert genome["stop_loss_pct"] == 0.015 and genome["take_profit_rr"] == 1.5
    assert "research_entry_risk" not in genome and "research_exit_policy" not in genome
    missing = _proposal(
        entry_rules=[{"feature": "keltner_squeeze", "operator": "eq", "value": True}],
        new_capabilities=[{"name": "keltner_squeeze", "description": "squeeze"}],
    )
    genome = compile_candidates(missing)[0]["genome"]
    assert genome["rule_spec"]["required_features"] == ["keltner_squeeze"]
    assert any(p.startswith("missing_capability") for p in check_genome(genome))


def test_a_research_genome_gets_no_paper_authority():
    # Since 2026-10-24 PAPER can run the compiled exit (an ATR trail with
    # activation_r), so PAPER runtime compatibility is no longer what keeps a
    # Strategy Lab strategy out of PAPER. The genome is research-only and a
    # candidate only reaches PAPER through the operator Challenger path,
    # which refuses anything not fully validated (then PAPER Shadow and
    # Promotion Gate as for any Challenger).
    from app.services.operator_manual_challenger import manual_promotion_refusals

    genome = compile_candidates(_proposal())[0]["genome"]
    assert genome["research_only"] is True
    assert paper_runtime_compatibility(genome=genome, strategy_type="research_rule_spec_v1") == (True, [])
    refusals = manual_promotion_refusals({
        "origin_type": "manual", "status": "draft", "strategy_type": "research_rule_spec_v1",
        "genome": genome, "lineage": "strategy-lab-x", "validation_summary": {},
    })
    assert "status_draft_not_validated" in refusals and "challenger_eligibility_not_eligible" in refusals


START = datetime(2024, 1, 1, tzinfo=timezone.utc)


def _wave(interval: int, count: int) -> list[dict]:
    """A rising market with pullbacks, so trend and RSI rules both trigger."""
    rows = []
    price = Decimal(100)
    for index in range(count):
        cycle = index % 60
        drift = Decimal("0.35") if cycle < 40 else Decimal("-0.45")
        price += drift
        rows.append({
            "open_time": (START + timedelta(minutes=interval * index)).isoformat(),
            "open": str(price - drift),
            "high": str(price + Decimal("0.6")),
            "low": str(price - drift - Decimal("0.6")),
            "close": str(price),
            "vwap": str(price),
            "volume_base": "100",
            "trade_count": 100,
        })
    return rows


def _backtest(genome, candles, end=None):
    return run_multitimeframe_backtest(
        candle_sets={15: candles},
        genome=genome,
        symbol="BTC/USD",
        base_interval_minutes=15,
        initial_capital_usd=Decimal("100"),
        fee_bps=Decimal("10"),
        slippage_bps=Decimal("5"),
        mode=BacktestMode.RESEARCH,
        evaluation_interval_minutes=15,
        history_candles=240,
        min_candles=40,
        evaluation_end=end,
    )


def _ema50_strategy():
    p = _proposal(
        symbols=["BTC/USD"], timeframes=[15],
        entry_rules=[
            {"feature": "close_price", "operator": "gt", "compare_to": "ema_50"},
            {"feature": "rsi_14", "operator": "gte", "value": 50},
        ],
        exit_rules=[{"feature": "rsi_14", "operator": "lt", "value": 40}],
        risk={"stop": {"type": "atr", "atr_multiple": 3}, "take_profit_rr": 2, "max_hold_hours": 24},
    )
    return compile_candidates(p)[0]["genome"]


def test_a_compiled_strategy_runs_in_the_research_backtest():
    result = _backtest(_ema50_strategy(), _wave(15, 480))
    assert result["signal_source"] == "historical_registered_research_rule_spec_v1"
    assert result["trade_count"] > 0
    assert result["exchange_fee_usd"] is not None


def test_signals_never_use_future_candles():
    """The trades up to a cut-off are the same whether or not later candles
    exist (no look-ahead in features, adapters or exits)."""
    genome = _ema50_strategy()
    candles = _wave(15, 480)
    cut = datetime.fromisoformat(candles[380]["open_time"])
    short = _backtest(genome, deepcopy(candles[:381]), end=cut)
    full = _backtest(genome, deepcopy(candles), end=cut)

    def entries(result):
        return [(t.get("entry_time"), t.get("entry_price")) for t in result["trade_audit"]]

    assert entries(short) == entries(full)
    assert entries(short)


def test_a_rule_on_the_strategys_own_timeframe_number_means_signal():
    own = normalize(raw_proposal(timeframes=[60], symbols=["BTC/USD"], entry_rules=[
        {"feature": "rsi_14", "operator": "gt", "value": 50, "timeframe": 60}]))
    assert own["spec"]["entry_rules"][0]["timeframe"] == "signal"
    signal = normalize(raw_proposal(timeframes=[60], symbols=["BTC/USD"], entry_rules=[
        {"feature": "rsi_14", "operator": "gt", "value": 50}]))
    assert own["spec_fingerprint"] == signal["spec_fingerprint"]
    # With several strategy timeframes a number among them stays ambiguous.
    with pytest.raises(StrategySpecError) as exc:
        normalize(raw_proposal(timeframes=[15, 60], symbols=["BTC/USD"], entry_rules=[
            {"feature": "rsi_14", "operator": "gt", "value": 50, "timeframe": 60}]))
    assert exc.value.code == "invalid_timeframe"


# SMC as filter only (owner decision 2026-10-28) --------------------------------

SMC_DISCOUNT = {"feature": "in_premium", "operator": "eq", "value": False}
SMC_OB = {"feature": "bullish_order_block_age_bars", "operator": "lte", "value": 30}


def test_smc_may_filter_the_indicator_engine():
    raw = raw_proposal(entry_rules=raw_proposal()["entry_rules"] + [SMC_DISCOUNT])
    assert normalize(raw)["spec"]["entry_rules"][-1]["feature"] == "in_premium"


@pytest.mark.parametrize("entry, exits", [
    ([SMC_DISCOUNT], None),
    ([SMC_DISCOUNT, SMC_OB, {"feature": "rsi_14", "operator": "gt", "value": 50}], None),
    (None, [{"feature": "change_of_character", "operator": "eq", "value": "bearish"}]),
    ([{"feature": "close_price", "operator": "gt", "compare_to": "bullish_fvg_high"}], None),
])
def test_smc_is_never_the_engine(entry, exits):
    changes = {}
    if entry is not None:
        changes["entry_rules"] = entry
    if exits is not None:
        changes["exit_rules"] = exits
    with pytest.raises(StrategySpecError) as error:
        normalize(raw_proposal(**changes))
    assert error.value.code == "smc_not_a_filter"


def test_catalog_tells_the_ai_the_smc_role():
    from app.services.strategy_lab_discovery import SYSTEM_PROMPT
    from app.services.strategy_lab_spec import catalog

    smc = catalog()["smc_features"]
    assert smc["role"] == "filter_only" and "in_premium" in smc["features"]
    assert "smc_features" in SYSTEM_PROMPT and "aldrig motorn" in SYSTEM_PROMPT
