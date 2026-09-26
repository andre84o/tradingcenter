from app.services.agent_strategy import (
    SEED_AGENT_GENOMES,
    evaluate_agent_signal,
)


def _intelligence_run():
    return {
        "quant_context": {
            "BTC/USD": {
                "1": {"score": 1.0},
                "5": {"score": 1.0},
                "15": {"score": -1.0},
                "60": {"score": -1.0},
            }
        },
        "outputs": [
            {
                "role": "quant",
                "output": {
                    "symbols": {
                        "BTC/USD": {
                            "bias": "neutral",
                            "strength": 0.0,
                        }
                    }
                },
            },
            {"role": "news", "output": {"events": []}},
            {
                "role": "macro",
                "output": {"macro_regime": "neutral"},
            },
        ],
        "final_decisions": {
            "decisions": [
                {
                    "symbol": "BTC/USD",
                    "action": "hold",
                    "confidence": 0.5,
                }
            ]
        },
    }


def test_day_and_swing_agents_weight_timeframes_differently() -> None:
    momentum = next(
        item
        for item in SEED_AGENT_GENOMES
        if item["lineage"] == "momentum-day"
    )
    swing = next(
        item
        for item in SEED_AGENT_GENOMES
        if item["lineage"] == "macro-swing"
    )

    day_signal = evaluate_agent_signal(
        genome=momentum,
        symbol="BTC/USD",
        intelligence_run=_intelligence_run(),
    )
    swing_signal = evaluate_agent_signal(
        genome=swing,
        symbol="BTC/USD",
        intelligence_run=_intelligence_run(),
    )

    assert day_signal.snapshot["components"]["quant"] > 0
    assert swing_signal.snapshot["components"]["quant"] < 0
    assert day_signal.snapshot["timeframe_scores"]["1"] == 1.0
    assert swing_signal.snapshot["timeframe_scores"]["60"] == -1.0
