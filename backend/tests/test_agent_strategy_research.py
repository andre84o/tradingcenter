import pytest

from app.services.agent_strategy_research import (
    AGENT_STRATEGY_RESEARCH_PROFILES,
    get_agent_strategy_research_profile,
)


def test_all_five_seed_lineages_have_research_profiles() -> None:
    assert set(AGENT_STRATEGY_RESEARCH_PROFILES) == {
        "momentum-day",
        "balanced-day",
        "news-reactive-day",
        "conservative-day",
        "macro-swing",
    }


def test_profiles_freeze_distinct_strategy_families() -> None:
    families = {
        profile["strategy_family"]
        for profile in AGENT_STRATEGY_RESEARCH_PROFILES.values()
    }
    assert len(families) == 5


def test_dynamic_stop_hypotheses_match_agent_roles() -> None:
    momentum = get_agent_strategy_research_profile(
        "momentum-day"
    )
    news = get_agent_strategy_research_profile(
        "news-reactive-day"
    )
    conservative = get_agent_strategy_research_profile(
        "conservative-day"
    )
    macro = get_agent_strategy_research_profile(
        "macro-swing"
    )

    assert momentum["stop_loss_research"]["atr_multiples"] == [
        1.5,
        2.0,
        2.5,
    ]
    assert news["stop_loss_research"]["atr_multiples"] == [
        2.0,
        2.5,
        3.0,
    ]
    assert (
        conservative["stop_loss_research"]["primary_model"]
        == "below_liquidity_sweep_low"
    )
    assert (
        macro["stop_loss_research"]["primary_model"]
        == "market_structure_shift_higher_low"
    )
    assert (
        conservative["stop_loss_research"]["runtime_status"]
        == "research_testable"
    )


def test_profile_lookup_returns_copy_and_rejects_unknown() -> None:
    first = get_agent_strategy_research_profile("momentum-day")
    first["indicators"].append("mutated")

    second = get_agent_strategy_research_profile("momentum-day")
    assert "mutated" not in second["indicators"]

    with pytest.raises(ValueError):
        get_agent_strategy_research_profile("unknown")


def test_directional_swing_research_is_linked_to_all_seed_profiles() -> None:
    for lineage, profile in AGENT_STRATEGY_RESEARCH_PROFILES.items():
        assert profile["directional_swing_policy_version"] == (
            "support-resistance-directional-swing-v1.1"
        )
        if lineage == "news-reactive-day":
            assert profile["directional_swing_status"] == (
                "blocked_historical_event_context"
            )
        else:
            assert profile["directional_swing_status"] == (
                "research_testable"
            )
