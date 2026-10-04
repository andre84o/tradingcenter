from app.domain.models import TradeAction
from app.services.agent_strategy import (
    SEED_AGENT_GENOMES,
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


def test_python_chief_preserves_neutral_legacy_score_scale() -> None:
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

    assert legacy.score == python_signal.score
    assert legacy.action == python_signal.action
    assert python_signal.snapshot["weights"]["neutral_reserve"] == 0.9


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
