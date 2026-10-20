from copy import deepcopy

import pytest

from app.config import Settings as _Settings
from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SEED_AGENT_GENOMES,
)
from app.services.component_reachability_audit import (
    AUDIT_VERSION,
    build_component_reachability_audit,
)


def Settings(**overrides):  # noqa: N802
    """These tests pin the legacy denominator they were written for; the
    PAPER runtime policy has its own tests in test_paper_score_normalization.
    """
    overrides.setdefault("paper_score_normalization_policy", "legacy-retained-v1")
    return _Settings(**overrides)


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
    # score-agent-availability-v2: the structurally absent Python-Chief
    # reserve no longer sits in the legacy denominator.
    assert chief["retained_in_denominator"] is False


def test_default_runtime_finds_conservative_day_structurally_reachable() -> None:
    # score-agent-availability-v2 removed the Python-Chief reserve from the
    # legacy denominator. Before the fix conservative-day maxed out at
    # 1.5 / 3.4 < 0.48 and was the only structurally unreachable lineage.
    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=_intelligence_run(),
    )
    by_lineage = _by_lineage(report)

    assert report["unreachable_lineages"] == []

    assert by_lineage["momentum-day"][
        "max_reachable_buy_score"
    ] == pytest.approx(1.8 / 2.3)
    assert by_lineage["balanced-day"][
        "max_reachable_buy_score"
    ] == pytest.approx(1.7 / 2.6)
    assert by_lineage["news-reactive-day"][
        "max_reachable_buy_score"
    ] == pytest.approx(1.3 / 2.9)

    conservative = by_lineage["conservative-day"]
    assert conservative["entry_threshold"] == 0.48
    assert conservative["max_reachable_buy_score"] == pytest.approx(
        1.5 / 2.0
    )
    assert conservative["buy_reachable"] is True
    assert conservative["blocked_components"] == ["news"]

    # Step 4: macro-swing macro weight 1.7 -> 0.5 (previously 2.3 / 3.1).
    assert by_lineage["macro-swing"][
        "max_reachable_buy_score"
    ] == pytest.approx(1.1 / 1.9)


def test_enabling_news_restores_conservative_day_reachability() -> None:
    report = build_component_reachability_audit(
        settings=Settings(market_event_feeds_enabled=True),
        intelligence_run=_intelligence_run(include_news=True),
    )
    conservative = _by_lineage(report)["conservative-day"]

    assert report["components"]["news"]["availability"] == "available"
    # Previously 2.0 / 3.4; the Python-Chief reserve is no longer counted.
    assert conservative["max_reachable_buy_score"] == pytest.approx(
        2.0 / 2.0
    )
    assert conservative["buy_reachable"] is True
    assert conservative["blocked_components"] == []


def test_disabling_macro_exposes_quant_only_reachability() -> None:
    report = build_component_reachability_audit(
        settings=Settings(claude_macro_enabled=False),
        intelligence_run=_intelligence_run(),
    )

    assert report["components"]["macro"]["availability"] == "disabled"
    # Without the Python-Chief reserve, quant alone reaches balanced-day
    # (1.0 / 2.6 >= 0.34) and conservative-day (1.0 / 2.0 >= 0.48).
    assert report["unreachable_lineages"] == [
        "news-reactive-day",
        "macro-swing",
    ]


def test_audit_does_not_mutate_seed_genomes() -> None:
    before = deepcopy(SEED_AGENT_GENOMES)

    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=_intelligence_run(),
    )

    assert report["normalization_policy"]["score_behavior_changed"] is False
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



def test_runtime_state_reachability_separates_structural_from_current() -> None:
    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=_intelligence_run(),
    )
    by_lineage = _by_lineage(report)

    # Denominators exclude the Python-Chief reserve since
    # score-agent-availability-v2 (previously 3.2 / 3.7 / 3.7 / 3.4 / 4.0).
    momentum = by_lineage["momentum-day"]
    assert momentum["reachability_status"] == "CURRENTLY_REACHABLE"
    assert momentum["current_state_max_score"] == pytest.approx(
        1.5 / 2.3
    )
    assert momentum["required_quant_score"] == pytest.approx(
        (0.26 * 2.3) / 1.5
    )
    assert momentum["required_macro_state"] == "current"

    balanced = by_lineage["balanced-day"]
    assert balanced["buy_reachable"] is True
    assert balanced["reachability_status"] == "CURRENTLY_REACHABLE"
    assert balanced["current_state_max_score"] == pytest.approx(
        1.0 / 2.6
    )
    assert balanced["required_quant_score"] == pytest.approx(0.884)
    assert balanced["required_macro_state"] == "current"

    news_reactive = by_lineage["news-reactive-day"]
    assert news_reactive["buy_reachable"] is True
    assert news_reactive["reachability_status"] == "CURRENTLY_UNREACHABLE"
    assert news_reactive["current_state_max_score"] == pytest.approx(
        0.7 / 2.9
    )
    assert news_reactive["required_quant_score"] == pytest.approx(
        (0.31 * 2.9) / 0.7
    )
    assert (
        news_reactive["required_macro_state"]
        == "bullish_or_risk_on"
    )

    conservative = by_lineage["conservative-day"]
    assert conservative["buy_reachable"] is True
    assert (
        conservative["reachability_status"]
        == "CURRENTLY_REACHABLE"
    )
    assert conservative["current_state_max_score"] == pytest.approx(
        1.0 / 2.0
    )
    assert conservative["required_quant_score"] == pytest.approx(0.96)
    assert conservative["required_macro_state"] == "current"

    macro_swing = by_lineage["macro-swing"]
    assert macro_swing["buy_reachable"] is True
    assert (
        macro_swing["reachability_status"]
        == "CURRENTLY_UNREACHABLE"
    )
    # Step 4: macro weight 0.5 and entry threshold 0.35 (previously
    # 0.6 / 3.1 and required Quant 1.55 at threshold 0.30).
    assert macro_swing["current_state_max_score"] == pytest.approx(
        0.6 / 1.9
    )
    assert macro_swing["required_quant_score"] == pytest.approx(
        0.35 * 1.9 / 0.6
    )
    assert macro_swing["required_macro_state"] == "bullish_or_risk_on"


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


def test_active_v2_candidate_removes_unavailable_denominator_weight() -> None:
    candidates = deepcopy(SEED_AGENT_GENOMES)
    for genome in candidates:
        genome["score_normalization_policy"] = (
            SCORE_NORMALIZATION_ACTIVE_V2
        )

    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=_intelligence_run(),
        genomes=candidates,
    )
    by_lineage = _by_lineage(report)

    assert report["unreachable_lineages"] == []
    conservative = by_lineage["conservative-day"]
    assert (
        conservative["score_normalization_policy"]
        == SCORE_NORMALIZATION_ACTIVE_V2
    )
    assert conservative["denominator_weight"] == pytest.approx(1.5)
    assert conservative["max_reachable_buy_score"] == pytest.approx(1.0)
    assert conservative["buy_reachable"] is True
    assert conservative["blocked_components"] == ["news"]
    # v2 rescales the score, but the required-component contract still
    # blocks conservative-day while its required News is unavailable.
    assert conservative["blocking_components"] == ["news"]
    assert conservative["required_component_gate"]["mode"] == "enforced"
    assert conservative["classification"] == "component_blocked"
    assert conservative["required_quant_score"] == pytest.approx(0.72)

    macro_swing = by_lineage["macro-swing"]
    # Step 4: Quant 0.6 + Macro 0.5 (previously 0.6 + 1.7).
    assert macro_swing["denominator_weight"] == pytest.approx(1.1)
    assert macro_swing["max_reachable_buy_score"] == pytest.approx(1.0)
    assert macro_swing["buy_reachable"] is True


def test_classification_separates_component_blocked_and_unreachable() -> None:
    run = _intelligence_run()
    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run=run,
    )
    by_lineage = _by_lineage(report)

    for row in by_lineage.values():
        for symbol_state in row["current_state_by_symbol"].values():
            assert symbol_state["classification"] in {
                "technically_broken",
                "component_blocked",
                "mathematically_unreachable",
                "reachable_but_currently_below_threshold",
                "legitimately_hold",
                "ready",
            }
            assert symbol_state["blocking_gate"]
            assert "score_denominator_components" in symbol_state
            assert "higher_timeframe_filter" in symbol_state
            assert "critic_veto_applied" in symbol_state


def test_missing_quant_context_is_technically_broken() -> None:
    run = _intelligence_run()
    report = build_component_reachability_audit(
        settings=Settings(),
        intelligence_run={**run, "quant_context": {"BTC/USD": {}}},
    )

    for row in report["genomes"]:
        state = row["current_state_by_symbol"]["BTC/USD"]
        assert state["classification"] == "technically_broken"
        assert state["blocking_gate"] == "quant_context_missing"


def test_paper_nonzero_v3_runtime_matches_colony_denominator() -> None:
    # PAPER runtime policy: neutral Macro and disabled News leave the
    # denominator, so balanced-day can reach its threshold on Quant alone;
    # the audit uses the same rule as the colony.
    report = build_component_reachability_audit(
        settings=_Settings(
            paper_score_normalization_policy="paper-nonzero-contributors-v3"
        ),
        intelligence_run=_intelligence_run(),
    )
    balanced = _by_lineage(report)["balanced-day"]

    assert balanced["max_reachable_buy_score"] == pytest.approx(1.0)
    assert balanced["buy_reachable"] is True
    btc = balanced["current_state_by_symbol"]["BTC/USD"]
    # Current state: Macro is neutral (0), so only Quant counts.
    assert btc["current_state_max_score"] == pytest.approx(1.0)

    legacy = _by_lineage(
        build_component_reachability_audit(
            settings=Settings(), intelligence_run=_intelligence_run()
        )
    )["balanced-day"]["current_state_by_symbol"]["BTC/USD"]
    assert legacy["current_state_max_score"] == pytest.approx(1.0 / 2.6)
    assert btc["current_score"] == pytest.approx(
        legacy["current_score"] * 2.6
    )
