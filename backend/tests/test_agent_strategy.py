from decimal import Decimal

from app.domain.models import TradeAction
from app.services.agent_strategy import (
    NEWS_SCORE_VERSION,
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
    SEED_AGENT_GENOMES,
    _news_score,
    evaluate_agent_signal,
)


def _run(*, python_chief: bool = False):
    run = {
        "outputs": [
            {
                "role": "quant",
                "output": {
                    "symbols": {
                        "BTC/USD": {
                            "bias": "bullish",
                            "strength": 1.0,
                        }
                    }
                },
            },
            {
                "role": "news",
                "output": {
                    "events": [
                        {
                            "impact": "bearish",
                            "confidence": 1.0,
                            "event_risk": 1.0,
                            "symbols": ["BTC/USD"],
                        }
                    ]
                },
            },
            {
                "role": "macro",
                "output": {"macro_regime": "neutral"},
            },
            {
                "role": "critic",
                "output": {
                    "risk_level": "low",
                    "per_symbol": {
                        "BTC/USD": {
                            "risk_level": "low",
                            "block_entry": False,
                            "warning": "",
                        }
                    },
                },
            },
        ],
        "final_decisions": {
            "decisions": [
                {
                    "symbol": "BTC/USD",
                    "action": "hold",
                    "confidence": 0.8,
                }
            ]
        },
    }
    if python_chief:
        run["final_decisions"]["decision_engine"] = "python_agent_strategy_v2"
    return run


def _genome(lineage: str) -> dict:
    return next(
        genome
        for genome in SEED_AGENT_GENOMES
        if genome["lineage"] == lineage
    )


def _bullish_run() -> dict:
    run = _run()
    for output in run["outputs"]:
        if output["role"] == "news":
            output["output"]["events"] = [
                {
                    "impact": "bullish",
                    "confidence": 1.0,
                    "event_risk": 1.0,
                    "symbols": ["BTC/USD"],
                }
            ]
        elif output["role"] == "macro":
            output["output"]["macro_regime"] = "risk_on"

    run["final_decisions"]["decisions"][0] = {
        "symbol": "BTC/USD",
        "action": "buy",
        "confidence": 1.0,
    }
    run["quant_context"] = {
        "BTC/USD": {
            "1": {"score": 1.0, "bias": "bullish"},
            "5": {"score": 1.0, "bias": "bullish"},
            "15": {"score": 1.0, "bias": "bullish"},
            "60": {"score": 1.0, "bias": "bullish"},
            "240": {
                "score": 0.5,
                "bias": "bullish",
                "market_structure_version": "test-v1",
                "nearest_support": "95",
                "nearest_support_distance_pct": "5",
                "nearest_resistance": "110",
                "nearest_resistance_distance_pct": "10",
            },
            "1440": {
                "score": 0.3,
                "bias": "neutral",
                "market_structure_version": "test-v1",
                "nearest_support": "90",
                "nearest_support_distance_pct": "10",
                "nearest_resistance": "120",
                "nearest_resistance_distance_pct": "20",
            },
        }
    }
    return run


def test_news_score_v2_uses_event_strength_not_confidence_normalization() -> None:
    news = {
        "events": [
            {
                "impact": "bearish",
                "confidence": 0.95,
                "event_risk": 0.18,
                "symbols": ["BTC/USD"],
            }
        ]
    }

    assert _news_score(news, "BTC/USD") == Decimal("-0.18")


def test_news_score_v2_ignores_neutral_and_observation_events() -> None:
    news = {
        "events": [
            {
                "impact": "bullish",
                "event_risk": 0.22,
                "symbols": ["BTC/USD"],
            },
            {
                "impact": "neutral",
                "event_risk": 0.90,
                "symbols": ["BTC/USD"],
            },
            {
                "impact": "bearish",
                "event_risk": 0.80,
                "is_observation": True,
                "symbols": ["BTC/USD"],
            },
        ]
    }

    assert _news_score(news, "BTC/USD") == Decimal("0.22")


def test_news_score_v2_accumulates_directional_evidence_and_caps() -> None:
    news = {
        "events": [
            {
                "impact": "bullish",
                "event_risk": 0.40,
                "symbols": ["BTC/USD"],
            },
            {
                "impact": "bullish",
                "event_risk": 0.35,
                "symbols": ["BTC/USD"],
            },
            {
                "impact": "bearish",
                "event_risk": 0.10,
                "symbols": ["BTC/USD"],
            },
        ]
    }

    assert _news_score(news, "BTC/USD") == Decimal("0.65")

    news["events"].append(
        {
            "impact": "bullish",
            "event_risk": 0.80,
            "symbols": ["BTC/USD"],
        }
    )
    assert _news_score(news, "BTC/USD") == Decimal("1")


def test_news_score_v2_fails_closed_when_event_strength_missing() -> None:
    news = {
        "events": [
            {
                "impact": "bullish",
                "confidence": 1.0,
                "symbols": ["BTC/USD"],
            }
        ]
    }

    assert _news_score(news, "BTC/USD") == Decimal("0")


def test_seed_genomes_have_staged_entry_cash_limits() -> None:
    by_lineage = {
        genome["lineage"]: genome["entry_cash_pct"]
        for genome in SEED_AGENT_GENOMES
    }

    assert by_lineage == {
        "momentum-day": 0.10,
        "balanced-day": 0.08,
        "news-reactive-day": 0.08,
        "conservative-day": 0.05,
        "macro-swing": 0.07,
    }


def test_seed_genomes_configure_higher_timeframe_entry_filters() -> None:
    balanced = _genome("balanced-day")
    conservative = _genome("conservative-day")
    macro_swing = _genome("macro-swing")

    assert balanced["higher_timeframe_entry_filter"]["rules"] == [
        {
            "timeframe_minutes": 240,
            "allowed_biases": ["bullish", "neutral"],
        }
    ]
    assert conservative["higher_timeframe_entry_filter"]["rules"] == [
        {
            "timeframe_minutes": 240,
            "allowed_biases": ["bullish"],
        }
    ]
    assert macro_swing["timeframe_weights"] == {
        "15": 0.40,
        "60": 0.60,
    }
    assert macro_swing["higher_timeframe_entry_filter"]["rules"] == [
        {
            "timeframe_minutes": 240,
            "allowed_biases": ["bullish"],
        },
        {
            "timeframe_minutes": 1440,
            "allowed_biases": ["bullish", "neutral"],
        },
    ]


def test_balanced_day_uses_4h_as_entry_filter_not_score_weight() -> None:
    run = _bullish_run()
    run["quant_context"]["BTC/USD"]["240"]["bias"] = "bearish"
    run["quant_context"]["BTC/USD"]["240"]["score"] = -1.0

    signal = evaluate_agent_signal(
        genome=_genome("balanced-day"),
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert signal.score == 1
    assert signal.snapshot["components"]["quant"] == 1.0
    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["higher_timeframe_veto_applied"] is True
    gate = signal.snapshot["higher_timeframe_entry_filter"]
    assert gate["reason"] == "bias_not_allowed"
    assert gate["context"]["240"]["nearest_support"] == "95"


def test_conservative_day_requires_bullish_4h_for_new_entry() -> None:
    run = _bullish_run()
    run["quant_context"]["BTC/USD"]["240"]["bias"] = "neutral"

    blocked = evaluate_agent_signal(
        genome=_genome("conservative-day"),
        symbol="BTC/USD",
        intelligence_run=run,
    )
    assert blocked.action == TradeAction.HOLD
    assert blocked.snapshot["higher_timeframe_veto_applied"] is True

    run["quant_context"]["BTC/USD"]["240"]["bias"] = "bullish"
    allowed = evaluate_agent_signal(
        genome=_genome("conservative-day"),
        symbol="BTC/USD",
        intelligence_run=run,
    )
    assert allowed.action == TradeAction.BUY
    assert allowed.snapshot["higher_timeframe_veto_applied"] is False


def test_macro_swing_scores_15m_60m_and_filters_with_4h_1d() -> None:
    run = _bullish_run()
    run["quant_context"]["BTC/USD"]["1"]["score"] = -1.0
    run["quant_context"]["BTC/USD"]["5"]["score"] = -1.0

    allowed = evaluate_agent_signal(
        genome=_genome("macro-swing"),
        symbol="BTC/USD",
        intelligence_run=run,
    )
    assert allowed.action == TradeAction.BUY
    assert allowed.snapshot["timeframe_scores"] == {
        "15": 1.0,
        "60": 1.0,
    }

    run["quant_context"]["BTC/USD"]["1440"]["bias"] = "bearish"
    blocked = evaluate_agent_signal(
        genome=_genome("macro-swing"),
        symbol="BTC/USD",
        intelligence_run=run,
    )
    assert blocked.action == TradeAction.HOLD
    assert blocked.snapshot["higher_timeframe_veto_applied"] is True


def test_higher_timeframe_filter_fails_closed_when_context_missing() -> None:
    run = _bullish_run()
    del run["quant_context"]["BTC/USD"]["240"]

    signal = evaluate_agent_signal(
        genome=_genome("balanced-day"),
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert signal.action == TradeAction.HOLD
    gate = signal.snapshot["higher_timeframe_entry_filter"]
    assert gate["passed"] is False
    assert gate["reason"] == "missing_required_timeframe"


def test_higher_timeframe_filter_never_blocks_exit_signal() -> None:
    run = _bullish_run()
    del run["quant_context"]["BTC/USD"]["240"]
    for interval in ("1", "5", "15", "60"):
        run["quant_context"]["BTC/USD"][interval] = {
            "score": -1.0,
            "bias": "bearish",
        }
    for output in run["outputs"]:
        if output["role"] == "news":
            output["output"]["events"][0]["impact"] = "bearish"
        elif output["role"] == "macro":
            output["output"]["macro_regime"] = "risk_off"
    run["final_decisions"]["decisions"][0] = {
        "symbol": "BTC/USD",
        "action": "sell",
        "confidence": 1.0,
    }

    signal = evaluate_agent_signal(
        genome=_genome("balanced-day"),
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert signal.action == TradeAction.SELL
    assert signal.snapshot["higher_timeframe_veto_applied"] is False
    assert signal.snapshot["higher_timeframe_entry_filter"]["passed"] is False


def test_seed_genomes_can_reach_different_conclusions() -> None:
    by_lineage = {
        genome["lineage"]: evaluate_agent_signal(
            genome=genome,
            symbol="BTC/USD",
            intelligence_run=_run(),
        )
        for genome in SEED_AGENT_GENOMES
    }

    assert by_lineage["momentum-day"].action == TradeAction.BUY
    assert by_lineage["news-reactive-day"].action == TradeAction.HOLD
    assert (
        by_lineage["conservative-day"].action
        == TradeAction.HOLD
    )


def test_strategy_snapshot_contains_shared_components() -> None:
    legacy = evaluate_agent_signal(
        genome=SEED_AGENT_GENOMES[0],
        symbol="BTC/USD",
        intelligence_run=_run(),
    )
    python_signal = evaluate_agent_signal(
        genome=SEED_AGENT_GENOMES[0],
        symbol="BTC/USD",
        intelligence_run=_run(python_chief=True),
    )

    assert legacy.snapshot["components"]["quant"] == 1.0
    assert legacy.snapshot["components"]["news"] == -1.0
    assert "chief" in legacy.snapshot["components"]
    assert legacy.snapshot["decision_engine"] == "legacy_ai_chief_v1"
    legacy_regime = legacy.snapshot["deterministic_market_regime"]
    assert legacy_regime["point_in_time_only"] is True
    assert legacy_regime["decision_effect"] == "metadata_only"

    assert "chief" not in python_signal.snapshot["components"]
    assert python_signal.snapshot["decision_engine"] == "python_weighted_v2"
    assert python_signal.snapshot["llm_synthesis_used_for_decision"] is False
    assert python_signal.snapshot["critic_risk_level"] == "low"
    assert python_signal.snapshot["news_score_version"] == NEWS_SCORE_VERSION



def test_unweighted_macro_structure_does_not_change_quant_score() -> None:
    intelligence_run = _run()
    intelligence_run["quant_context"] = {
        "BTC/USD": {
            "1": {"score": 1.0},
            "5": {"score": 1.0},
            "15": {"score": 1.0},
            "60": {"score": 1.0},
            "240": {"score": -1.0},
            "1440": {"score": -1.0},
        }
    }

    signal = evaluate_agent_signal(
        genome=SEED_AGENT_GENOMES[0],
        symbol="BTC/USD",
        intelligence_run=intelligence_run,
    )

    assert signal.snapshot["components"]["quant"] == 1.0


def test_openai_final_decision_is_ignored_by_python_strategy() -> None:
    bullish_run = _run(python_chief=True)
    bullish_run["final_decisions"]["decisions"][0] = {
        "symbol": "BTC/USD",
        "action": "buy",
        "confidence": 1.0,
    }
    bearish_run = _run(python_chief=True)
    bearish_run["final_decisions"]["decisions"][0] = {
        "symbol": "BTC/USD",
        "action": "sell",
        "confidence": 1.0,
    }

    bullish = evaluate_agent_signal(
        genome=SEED_AGENT_GENOMES[0],
        symbol="BTC/USD",
        intelligence_run=bullish_run,
    )
    bearish = evaluate_agent_signal(
        genome=SEED_AGENT_GENOMES[0],
        symbol="BTC/USD",
        intelligence_run=bearish_run,
    )

    assert bullish.action == bearish.action
    assert bullish.score == bearish.score


def test_critic_block_vetoes_python_buy_before_risk_guard() -> None:
    run = _run(python_chief=True)
    for output in run["outputs"]:
        if output["role"] == "critic":
            output["output"]["per_symbol"]["BTC/USD"] = {
                "risk_level": "high",
                "block_entry": True,
                "warning": "Evidence conflict is too high.",
            }

    signal = evaluate_agent_signal(
        genome=SEED_AGENT_GENOMES[0],
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["critic_risk_level"] == "high"
    assert signal.snapshot["critic_block_entry"] is True
    assert signal.snapshot["critic_veto_applied"] is True


def test_legacy_normalization_excludes_python_chief_reserve() -> None:
    # score-agent-availability-v2: the structurally absent Python-Chief
    # reserve no longer dilutes legacy-retained-v1. Previously both engines
    # shared denominator 3.2 and the same score; the legacy AI-chief engine
    # is unchanged.
    genome = dict(SEED_AGENT_GENOMES[0])
    genome["score_normalization_policy"] = (
        SCORE_NORMALIZATION_LEGACY_V1
    )
    legacy = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=_run(),
    )
    python_signal = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=_run(python_chief=True),
    )

    assert legacy.snapshot["score_denominator"] == 3.2
    assert legacy.score == Decimal("1.0") / Decimal("3.2")
    assert python_signal.score == Decimal("1.0") / Decimal("2.3")
    assert python_signal.snapshot["weights"]["neutral_reserve"] == 0.9
    assert (
        python_signal.snapshot["score_normalization_policy"]
        == SCORE_NORMALIZATION_LEGACY_V1
    )
    assert python_signal.snapshot["score_denominator"] == 2.3
    assert (
        python_signal.snapshot["score_denominator_components"]["chief"]
        == 0.0
    )


def test_active_normalization_excludes_unavailable_components() -> None:
    genome = dict(_genome("conservative-day"))
    genome["score_normalization_policy"] = (
        SCORE_NORMALIZATION_ACTIVE_V2
    )
    run = _bullish_run()
    run["final_decisions"]["decision_engine"] = (
        "python_agent_strategy_v2"
    )
    run["outputs"] = [
        item
        for item in run["outputs"]
        if item["role"] != "news"
    ]

    signal = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert (
        signal.snapshot["score_normalization_policy"]
        == SCORE_NORMALIZATION_ACTIVE_V2
    )
    assert signal.snapshot["score_denominator"] == 1.5
    assert signal.snapshot["score_denominator_components"] == {
        "quant": 1.0,
        "news": 0.0,
        "macro": 0.5,
        "chief": 0.0,
    }
    assert signal.snapshot["score_contribution_available"] == {
        "quant": True,
        "news": False,
        "macro": True,
        "chief": False,
    }
    assert signal.score == 1
    # conservative-day requires News. v2 rescales the score over available
    # contributors, but the required-component gate still blocks the entry.
    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["required_component_veto_applied"] is True
    assert signal.snapshot["required_component_gate"][
        "missing_required_components"
    ] == ["news"]


def test_active_v2_never_bypasses_required_macro_contract() -> None:
    genome = dict(_genome("balanced-day"))
    genome["score_normalization_policy"] = SCORE_NORMALIZATION_ACTIVE_V2
    run = _bullish_run()
    run["final_decisions"]["decision_engine"] = "python_agent_strategy_v2"
    for output in run["outputs"]:
        if output["role"] == "macro":
            output["output"] = {
                "macro_regime": "neutral",
                "agent_disabled": True,
                "disabled_reason": "snapshot missing",
            }

    signal = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert signal.score >= Decimal(str(genome["entry_threshold"]))
    assert signal.action == TradeAction.HOLD
    gate = signal.snapshot["required_component_gate"]
    assert gate["mode"] == "enforced"
    assert gate["missing_required_components"] == ["macro"]
    assert "required_component_gate=block:macro" in signal.rationale


def test_active_v2_buys_when_required_components_available() -> None:
    genome = dict(_genome("balanced-day"))
    genome["score_normalization_policy"] = SCORE_NORMALIZATION_ACTIVE_V2
    run = _bullish_run()
    run["final_decisions"]["decision_engine"] = "python_agent_strategy_v2"

    signal = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert signal.action == TradeAction.BUY
    assert signal.snapshot["required_component_gate"]["passed"] is True
    assert signal.snapshot["required_component_veto_applied"] is False


def test_active_v2_fails_closed_without_resolvable_contract() -> None:
    genome = dict(_genome("momentum-day"))
    genome["lineage"] = "unknown-lineage"
    genome["score_normalization_policy"] = SCORE_NORMALIZATION_ACTIVE_V2
    run = _bullish_run()
    run["final_decisions"]["decision_engine"] = "python_agent_strategy_v2"

    signal = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["required_component_gate"]["reason"] == (
        "required_component_contract_unresolved"
    )


def test_legacy_enforces_required_gate_for_seed_contract() -> None:
    # required-component-gate-v2: a resolvable seed contract is enforced
    # under legacy-retained-v1 too. Before v2 this gate was observe_only and
    # balanced-day bought without its required Macro.
    genome = dict(_genome("balanced-day"))
    run = _bullish_run()
    run["final_decisions"]["decision_engine"] = "python_agent_strategy_v2"
    for output in run["outputs"]:
        if output["role"] == "macro":
            output["output"] = {
                "macro_regime": "neutral",
                "agent_disabled": True,
            }

    signal = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=run,
    )

    gate = signal.snapshot["required_component_gate"]
    assert gate["mode"] == "enforced"
    assert gate["passed"] is False
    assert gate["reason"] == "required_component_unavailable"
    assert gate["missing_required_components"] == ["macro"]
    assert signal.snapshot["required_component_veto_applied"] is True
    assert signal.score >= Decimal(str(genome["entry_threshold"]))
    assert signal.action == TradeAction.HOLD


def test_legacy_can_opt_in_to_enforced_required_gate() -> None:
    genome = dict(_genome("balanced-day"))
    genome["required_component_gate_policy"] = "required-component-gate-v1"
    run = _bullish_run()
    run["final_decisions"]["decision_engine"] = "python_agent_strategy_v2"
    for output in run["outputs"]:
        if output["role"] == "macro":
            output["output"] = {
                "macro_regime": "neutral",
                "agent_disabled": True,
            }

    signal = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["required_component_gate"]["mode"] == "enforced"


def test_required_gate_never_blocks_exit_signal() -> None:
    genome = dict(_genome("balanced-day"))
    genome["score_normalization_policy"] = SCORE_NORMALIZATION_ACTIVE_V2
    run = _bullish_run()
    run["final_decisions"]["decision_engine"] = "python_agent_strategy_v2"
    run["quant_context"]["BTC/USD"] = {
        key: {**value, "score": -1.0, "bias": "bearish"}
        for key, value in run["quant_context"]["BTC/USD"].items()
    }
    run["outputs"] = [
        item for item in run["outputs"] if item["role"] not in {"macro", "news"}
    ]

    signal = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert signal.action == TradeAction.SELL
    assert signal.snapshot["required_component_veto_applied"] is False


def test_missing_normalization_policy_defaults_to_legacy_v1() -> None:
    genome = dict(_genome("conservative-day"))
    genome.pop("score_normalization_policy", None)
    run = _bullish_run()
    run["final_decisions"]["decision_engine"] = (
        "python_agent_strategy_v2"
    )
    run["outputs"] = [
        item
        for item in run["outputs"]
        if item["role"] != "news"
    ]

    signal = evaluate_agent_signal(
        genome=genome,
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert (
        signal.snapshot["score_normalization_policy"]
        == SCORE_NORMALIZATION_LEGACY_V1
    )
    # score-agent-availability-v2: the Python-Chief reserve (1.4) is no
    # longer in the legacy denominator, while unavailable News keeps its
    # weight. Before the fix this was 1.5 / 3.4 (HOLD below 0.48).
    assert signal.snapshot["score_denominator"] == 2.0
    assert signal.score == Decimal("1.5") / Decimal("2.0")
    # required-component-gate-v2 now enforces the seed contract, so the
    # missing required News blocks the BUY the score alone would allow.
    assert signal.snapshot["required_component_veto_applied"] is True
    assert signal.action == TradeAction.HOLD


def test_seed_genomes_remain_legacy_until_validation() -> None:
    assert all(
        "score_normalization_policy" not in genome
        for genome in SEED_AGENT_GENOMES
    )


def test_python_chief_carries_event_risk_to_risk_guard_metadata() -> None:
    run = _run(python_chief=True)
    for output in run["outputs"]:
        if output["role"] == "news":
            output["output"]["event_risk"] = 0.82

    signal = evaluate_agent_signal(
        genome=SEED_AGENT_GENOMES[0],
        symbol="BTC/USD",
        intelligence_run=run,
    )

    assert signal.snapshot["event_risk"] == 0.82


def test_regime_metadata_does_not_change_weighted_signal() -> None:
    baseline_run = _run()
    regime_run = _run()
    regime_run["quant_context"] = {
        "BTC/USD": {
            "1": {
                "score": 1.0,
                "bias": "bullish",
                "close_price": "100",
                "atr_14": "1",
                "volatility_20_pct": "0.4",
            },
            "5": {
                "score": 1.0,
                "bias": "bullish",
                "close_price": "100",
                "atr_14": "1",
                "volatility_20_pct": "0.5",
            },
            "15": {
                "score": 1.0,
                "bias": "bullish",
                "close_price": "100",
                "atr_14": "1",
                "volatility_20_pct": "0.6",
            },
            "60": {
                "score": 1.0,
                "bias": "bullish",
                "close_price": "100",
                "atr_14": "1",
                "volatility_20_pct": "0.7",
            },
            "240": {
                "score": 0.4,
                "bias": "bullish",
                "close_price": "100",
                "atr_14": "2",
                "volatility_20_pct": "0.8",
            },
            "1440": {
                "score": 0.3,
                "bias": "bullish",
                "close_price": "100",
                "atr_14": "3",
                "volatility_20_pct": "1.0",
            },
        }
    }

    baseline = evaluate_agent_signal(
        genome=SEED_AGENT_GENOMES[0],
        symbol="BTC/USD",
        intelligence_run=baseline_run,
    )
    enriched = evaluate_agent_signal(
        genome=SEED_AGENT_GENOMES[0],
        symbol="BTC/USD",
        intelligence_run=regime_run,
    )

    assert enriched.snapshot[
        "deterministic_market_regime"
    ]["primary_regime"] == "trend_up"
    assert enriched.action == baseline.action
    assert enriched.score == baseline.score
    assert enriched.snapshot["components"]["quant"] == 1.0
