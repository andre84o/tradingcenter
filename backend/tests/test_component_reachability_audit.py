from copy import deepcopy

import pytest

from app.config import Settings
from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SEED_AGENT_GENOMES,
)
from app.services.component_reachability_audit import (
    AUDIT_VERSION,
    build_component_reachability_audit,
)


def _intelligence_run(
    *,
    macro_regime: str = "neutral",
    include_news: bool = False,
) -> dict:
    outputs = [
        {
            "role": "macro",
            "output": {
                "macro_regime": macro_regime,
                "drivers": [],
            },
        },
    ]
    if include_news:
        outputs.append(
            {
                "role": "news",
                "output": {
                    "events": [],
                    "event_risk": 0.0,
                },
            }
        )

    return {
        "id": "run-1",
        "quant_context": {
            "BTC/USD": {
                "1": {"score": 0.1},
                "5": {"score": 0.2},
                "15": {"score": 0.3},
                "60": {"score": 0.4},
            }
        },
        "outputs": outputs,
        "final_decisions": {
            "decision_engine": "python_agent_strategy_v2",
            "decisions": [],
        },
    }


def _by_lineage(report: dict) -> dict[str, dict]:
    return {
        item["lineage"]: item
        for item in report["genomes"]
    }


def test_default_runtime_distinguishes_disabled_news_from_neutral_macro() -> None:
    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=_intelligence_run(),
    )

    assert report["audit_version"] == AUDIT_VERSION
    assert report["components"]["quant"]["availability"] == "available"

    news = report["components"]["news"]
    assert news["availability"] == "disabled"
    assert news["contribution_available"] is False
    assert news["retained_in_denominator"] is True

    macro = report["components"]["macro"]
    assert macro["availability"] == "available"
    assert macro["contribution_available"] is True
    assert macro["reason"] == "available_neutral"

    chief = report["components"]["chief"]
    assert chief["availability"] == "neutral_reserve"
    assert chief["contribution_available"] is False
    assert chief["retained_in_denominator"] is True


def test_default_runtime_v2_keeps_all_seed_lineages_reachable() -> None:
    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=_intelligence_run(),
    )
    by_lineage = _by_lineage(report)

    assert report["unreachable_lineages"] == []

    for item in by_lineage.values():
        assert (
            item["score_normalization_policy"]
            == SCORE_NORMALIZATION_ACTIVE_V2
        )
        assert item["max_reachable_buy_score"] == pytest.approx(1.0)
        assert item["buy_reachable"] is True
        assert item["blocking_components"] == []

    conservative = by_lineage["conservative-day"]
    assert conservative["entry_threshold"] == 0.48
    assert conservative["denominator_weight"] == pytest.approx(1.5)
    assert conservative["blocked_components"] == ["news"]


def test_enabling_news_restores_conservative_day_reachability() -> None:
    report = build_component_reachability_audit(
        settings=Settings(market_event_feeds_enabled=True),
        intelligence_run=_intelligence_run(include_news=True),
    )
    conservative = _by_lineage(report)["conservative-day"]

    assert report["components"]["news"]["availability"] == "available"
    assert conservative["max_reachable_buy_score"] == pytest.approx(1.0)
    assert conservative["denominator_weight"] == pytest.approx(2.0)
    assert conservative["buy_reachable"] is True
    assert conservative["blocked_components"] == []


def test_disabling_macro_exposes_quant_only_reachability() -> None:
    report = build_component_reachability_audit(
        settings=Settings(claude_macro_enabled=False),
        intelligence_run=_intelligence_run(),
    )

    assert report["components"]["macro"]["availability"] == "disabled"
    assert report["unreachable_lineages"] == []
    for item in report["genomes"]:
        assert item["max_reachable_buy_score"] == pytest.approx(1.0)


def test_audit_does_not_mutate_seed_genomes() -> None:
    before = deepcopy(SEED_AGENT_GENOMES)

    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=_intelligence_run(),
    )

    assert report["normalization_policy"]["score_behavior_changed"] is True
    assert (
        report["normalization_policy"]["seed_policy"]
        == SCORE_NORMALIZATION_ACTIVE_V2
    )
    assert report["authority"] == {
        "genome_mutation": False,
        "threshold_mutation": False,
        "paper": False,
        "live": False,
    }
    assert SEED_AGENT_GENOMES == before


def test_deepseek_kill_switch_does_not_disable_numeric_quant() -> None:
    report = build_component_reachability_audit(
        settings=Settings(deepseek_quant_enabled=False),
        intelligence_run=_intelligence_run(),
    )

    quant = report["components"]["quant"]
    assert quant["availability"] == "available"
    assert quant["contribution_available"] is True
    assert quant["deepseek_quant_enabled"] is False


def test_empty_macro_output_fails_closed_as_missing() -> None:
    run = _intelligence_run()
    run["outputs"][0]["output"] = {}

    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=run,
    )

    macro = report["components"]["macro"]
    assert macro["availability"] == "missing"
    assert macro["contribution_available"] is False



def test_runtime_state_reachability_uses_active_denominator() -> None:
    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=_intelligence_run(),
    )
    by_lineage = _by_lineage(report)

    expected = {
        "momentum-day": (1.8, 0.26 * 1.8 / 1.5, "CURRENTLY_REACHABLE"),
        "balanced-day": (1.7, 0.34 * 1.7 / 1.0, "CURRENTLY_REACHABLE"),
        "news-reactive-day": (
            1.3,
            0.31 * 1.3 / 0.7,
            "CURRENTLY_REACHABLE",
        ),
        "conservative-day": (
            1.5,
            0.48 * 1.5 / 1.0,
            "CURRENTLY_REACHABLE",
        ),
        "macro-swing": (
            2.3,
            0.30 * 2.3 / 0.6,
            "CURRENTLY_UNREACHABLE",
        ),
    }
    for lineage, (
        denominator,
        required_quant,
        status,
    ) in expected.items():
        item = by_lineage[lineage]
        assert item["denominator_weight"] == pytest.approx(denominator)
        assert item["required_quant_score"] == pytest.approx(required_quant)
        assert item["reachability_status"] == status
        assert item["buy_reachable"] is True

    assert (
        by_lineage["macro-swing"]["required_macro_state"]
        == "bullish_or_risk_on"
    )

def test_runtime_state_reports_actual_pre_veto_score_by_symbol() -> None:
    run = _intelligence_run()
    run["quant_context"]["ETH/USD"] = {
        "1": {"score": -0.1},
        "5": {"score": -0.2},
        "15": {"score": -0.3},
        "60": {"score": -0.4},
    }

    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=run,
    )
    balanced = _by_lineage(report)["balanced-day"]

    btc = balanced["current_state_by_symbol"]["BTC/USD"]
    eth = balanced["current_state_by_symbol"]["ETH/USD"]

    assert btc["current_score"] > 0
    assert eth["current_score"] < 0
    assert btc["current_state_max_score"] == pytest.approx(
        eth["current_state_max_score"]
    )
    assert report["normalization_policy"]["reachability_scope"] == (
        "pre_critic_pre_higher_timeframe_score_gate"
    )
    assert report["normalization_policy"]["change_is_explicitly_versioned"] is True
