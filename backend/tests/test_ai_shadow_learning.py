from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.services.learning import compute_ai_shadow_outcome


def _row(*, role: str, provider: str, output: dict):
    return {
        "intelligence_run_id": str(uuid4()),
        "intelligence_output_id": 42,
        "role": role,
        "provider": provider,
        "model": "test-model",
        "output": output,
        "estimated_cost_usd": "0.001",
        "reused_cache": False,
        "run_started_at": datetime(
            2026, 9, 29, 0, 0, tzinfo=timezone.utc
        ),
        "quant_context": {
            "BTC/USD": {
                "1": {
                    "close_price": "100",
                }
            }
        },
    }


def _candles(close: str):
    return [
        {
            "open_time": datetime(
                2026, 9, 29, 0, 14, tzinfo=timezone.utc
            ),
            "open": "100",
            "high": "102",
            "low": "99",
            "close": close,
        }
    ]


def test_deepseek_direction_is_scored_against_forward_market() -> None:
    outcome = compute_ai_shadow_outcome(
        output_row=_row(
            role="quant",
            provider="deepseek",
            output={
                "symbols": {
                    "BTC/USD": {
                        "bias": "bullish",
                        "strength": 0.8,
                    }
                }
            },
        ),
        symbol="BTC/USD",
        candles=_candles("101"),
        horizon_minutes=15,
    )

    assert outcome is not None
    assert outcome["prediction_kind"] == "directional"
    assert outcome["predicted_direction"] == "up"
    assert outcome["future_direction"] == "up"
    assert outcome["correct"] is True
    assert outcome["prediction_confidence"] == "0.80000000"


def test_kimi_macro_is_scored_as_directional_shadow_signal() -> None:
    outcome = compute_ai_shadow_outcome(
        output_row=_row(
            role="macro",
            provider="kimi",
            output={
                "macro_regime": "risk_off",
                "drivers": ["test"],
            },
        ),
        symbol="BTC/USD",
        candles=_candles("99"),
        horizon_minutes=15,
    )

    assert outcome is not None
    assert outcome["predicted_direction"] == "down"
    assert outcome["future_direction"] == "down"
    assert outcome["correct"] is True


def test_claude_macro_is_scored_as_directional_shadow_signal() -> None:
    outcome = compute_ai_shadow_outcome(
        output_row=_row(
            role="macro",
            provider="anthropic",
            output={
                "macro_regime": "risk_on",
                "drivers": ["test"],
                "btc_sensitivity": "positive",
                "eth_sensitivity": "positive",
            },
        ),
        symbol="BTC/USD",
        candles=_candles("101"),
        horizon_minutes=15,
    )

    assert outcome is not None
    assert outcome["prediction_kind"] == "directional"
    assert outcome["predicted_direction"] == "up"
    assert outcome["future_direction"] == "up"
    assert outcome["correct"] is True


def test_claude_block_entry_scores_as_avoided_long_risk() -> None:
    outcome = compute_ai_shadow_outcome(
        output_row=_row(
            role="critic",
            provider="anthropic",
            output={
                "risk_level": "high",
                "per_symbol": {
                    "BTC/USD": {
                        "risk_level": "high",
                        "block_entry": True,
                        "warning": "risk",
                    }
                },
            },
        ),
        symbol="BTC/USD",
        candles=_candles("98"),
        horizon_minutes=15,
    )

    assert outcome is not None
    assert outcome["prediction_kind"] == "risk"
    assert outcome["risk_signal"] == "avoid_long"
    assert outcome["correct"] is True


def test_python_skipped_critic_is_not_shadow_scored() -> None:
    outcome = compute_ai_shadow_outcome(
        output_row=_row(
            role="critic",
            provider="python",
            output={
                "risk_level": "low",
                "per_symbol": {
                    "BTC/USD": {
                        "risk_level": "low",
                        "block_entry": False,
                    }
                },
            },
        ),
        symbol="BTC/USD",
        candles=_candles("101"),
        horizon_minutes=15,
    )

    assert outcome is None


def test_ai_shadow_migration_exists() -> None:
    migration = Path(
        "postgres/migrations/005_ai_shadow_evaluation.sql"
    ).read_text(encoding="utf-8").lower()

    assert "create table if not exists public.ai_shadow_outcomes" in migration
    assert "intelligence_output_id" in migration
    assert "horizon_minutes" in migration
    assert "prediction_kind" in migration
    assert "estimated_cost_usd" in migration
