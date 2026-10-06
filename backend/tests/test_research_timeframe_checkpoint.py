import app.services.research_validation_checkpoint as module
from app.config import Settings


def _candidate(timeframe: int) -> dict:
    return {
        "id": "11111111-1111-4111-8111-111111111111",
        "lineage": "timeframe-checkpoint-test",
        "strategy_type": "research_rule_spec_v1",
        "genome": {
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "rule_spec": {
                "entry_rules": [
                    {
                        "timeframe_minutes": timeframe,
                        "feature": "candle_close",
                        "operator": "gt",
                        "value": 0,
                    }
                ],
                "exit_rules": [],
                "required_features": [],
            },
        },
    }


def test_native_checkpoint_ignores_synthesis_version(
    monkeypatch,
) -> None:
    settings = Settings()
    candidate = _candidate(60)
    original = module.validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=settings,
    )

    monkeypatch.setattr(
        module,
        "TIMEFRAME_SYNTHESIS_VERSION",
        "research-timeframe-synthesis-v999",
    )
    changed = module.validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=settings,
    )

    assert original == changed


def test_synthetic_checkpoint_tracks_synthesis_version(
    monkeypatch,
) -> None:
    settings = Settings()
    candidate = _candidate(180)
    original = module.validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=settings,
    )

    monkeypatch.setattr(
        module,
        "TIMEFRAME_SYNTHESIS_VERSION",
        "research-timeframe-synthesis-v999",
    )
    changed = module.validation_checkpoint_fingerprint(
        candidate=candidate,
        settings=settings,
    )

    assert original != changed
