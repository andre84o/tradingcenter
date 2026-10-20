import pytest

from app.services.knowledge_bank import TESTED_NOT_SUPPORTED
from app.services.knowledge_operator_verdict import (
    VERDICTS,
    VerdictEvidenceError,
    build_verdict_item,
    projection_run_key,
)

CODE = "MEAN_REVERSION_NO_EDGE"


def _candidate(status: str = "rejected", trades: int = 60) -> dict:
    return {
        "status": status,
        "validation_summary": {
            "rejection_reason": "positive_mean_return",
            "challenger_eligibility": {
                "reason": "one_or_more_challenger_gates_failed"
            },
            "checkpointing": {"fingerprint": "abc"},
            "per_symbol": {
                "BTC/USD": {
                    "walk_forward": {
                        "window_count": 5,
                        "strategy": {
                            "trade_count": trades,
                            "mean_return_pct": "-0.51",
                            "worst_max_drawdown_pct": "4.2",
                        },
                        "windows": [
                            {
                                "window": {
                                    "test_start": "2022-06-02T00:00:00+00:00",
                                    "test_end": "2022-08-31T00:00:00+00:00",
                                }
                            }
                        ],
                    }
                }
            },
        },
    }


def _all(**kwargs) -> dict:
    return {
        spec["id"]: _candidate(**kwargs)
        for spec in VERDICTS[CODE]["candidates"]
    }


def test_mean_reversion_verdict_item() -> None:
    item = build_verdict_item(verdict_code=CODE, candidates=_all())

    assert item["evidence_state"] == TESTED_NOT_SUPPORTED
    assert item["evidence_type"] == "historical_validation"
    assert item["effect_direction"] == "negative"
    assert item["subject_key"] == "strategy_family:mean_reversion"
    assert item["timeframe_scope"] == ["15m", "60m"]
    assert item["symbol_scope"] == ["BTC/USD"]
    assert item["sample_size"] == 6 * 60
    assert item["claim"]["tested_versions"] == [
        "v1", "v2", "v3", "v4", "v5", "v6"
    ]
    assert item["provenance"]["live_execution_allowed"] is False
    assert len(item["source_fingerprint"]) == 64
    assert len(projection_run_key(item)) == 64


def test_verdict_is_deterministic() -> None:
    first = build_verdict_item(verdict_code=CODE, candidates=_all())
    second = build_verdict_item(verdict_code=CODE, candidates=_all())
    assert projection_run_key(first) == projection_run_key(second)
    assert first["claim_fingerprint"] == second["claim_fingerprint"]


def test_verdict_fails_closed_on_missing_candidate() -> None:
    candidates = _all()
    candidates.pop(VERDICTS[CODE]["candidates"][0]["id"])
    with pytest.raises(VerdictEvidenceError):
        build_verdict_item(verdict_code=CODE, candidates=candidates)


def test_verdict_fails_closed_on_non_rejected_candidate() -> None:
    candidates = _all()
    candidates[VERDICTS[CODE]["candidates"][2]["id"]] = _candidate(
        status="validated"
    )
    with pytest.raises(VerdictEvidenceError):
        build_verdict_item(verdict_code=CODE, candidates=candidates)
