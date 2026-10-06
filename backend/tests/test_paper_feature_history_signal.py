from app.domain.models import TradeAction
from app.services.agent_strategy import evaluate_agent_signal


def _history_genome() -> dict:
    return {
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "rule_spec": {
            "direction": "long",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "above_mean",
                    "operator": "eq",
                    "value": True,
                }
            ],
            "exit_rules": [],
            "feature_adapters": {
                "above_mean": {
                    "feature_key": "above_mean",
                    "mode": "pattern_geometry",
                    "value_type": "boolean",
                    "primitive_features": ["candle_close"],
                    "history_spec": {
                        "lookback_bars": 3,
                        "parameter_provenance": {
                            "source": "source_evidence",
                            "segment_indexes": [0],
                        },
                        "expression": {
                            "op": "gt",
                            "args": [
                                {"field": "candle_close"},
                                {
                                    "rolling": {
                                        "op": "mean",
                                        "field": "candle_close",
                                        "lookback": 3,
                                        "offset": 0,
                                    }
                                },
                            ],
                        },
                    },
                }
            },
        },
    }


def test_authorized_registered_strategy_receives_feature_history() -> None:
    signal = evaluate_agent_signal(
        genome=_history_genome(),
        symbol="BTC/USD",
        intelligence_run={
            "quant_context": {
                "BTC/USD": {
                    "15": {
                        "close_price": "110",
                        "source_candle_open_time": (
                            "2026-10-06T00:30:00+00:00"
                        ),
                    }
                }
            },
            "outputs": [],
            "final_decisions": {},
        },
        paper_execution_authorized=True,
        feature_history={
            15: [
                {
                    "open_time": "2026-10-06T00:00:00+00:00",
                    "open": "99",
                    "high": "101",
                    "low": "98",
                    "close": "100",
                },
                {
                    "open_time": "2026-10-06T00:15:00+00:00",
                    "open": "100",
                    "high": "102",
                    "low": "99",
                    "close": "101",
                },
                {
                    "open_time": "2026-10-06T00:30:00+00:00",
                    "open": "101",
                    "high": "111",
                    "low": "100",
                    "close": "110",
                },
            ]
        },
    )

    assert signal.action == TradeAction.BUY
    assert signal.snapshot["paper_execution_authorized"] is True
