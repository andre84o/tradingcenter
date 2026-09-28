from app.domain.models import TradeAction
from app.services.agent_strategy import (
    SEED_AGENT_GENOMES,
    evaluate_agent_signal,
)


def _run():
    return {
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
    signal = evaluate_agent_signal(
        genome=SEED_AGENT_GENOMES[0],
        symbol="BTC/USD",
        intelligence_run=_run(),
    )

    assert signal.snapshot["components"]["quant"] == 1.0
    assert signal.snapshot["components"]["news"] == -1.0
    assert "chief" in signal.snapshot["components"]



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
