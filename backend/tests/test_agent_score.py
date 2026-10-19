import copy
from decimal import Decimal

import pytest

from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
    evaluate_agent_signal,
    score_agent,
)
from app.services.backtest import (
    FAITHFUL_HISTORICAL_COMPONENT_AVAILABILITY,
    quant_only_strategy_score,
)
from tests.agent_score_golden_values import (
    LIVE_SCORE_GOLDEN,
    PYTHON_CHIEF,
    REPLAY_SCORE_GOLDEN,
    SYMBOL,
    build_intelligence_run,
)
from tests.agent_score_v2_baseline import V2_BASELINE
from tests.seed_genome_history import pre_step4_seed_genomes

# The legacy, V2 and V3 baselines were frozen with the pre-step-4
# macro-swing genome (see tests/seed_genome_history.py).
SEED_AGENT_GENOMES = pre_step4_seed_genomes()

SEED_LINEAGES = [genome["lineage"] for genome in SEED_AGENT_GENOMES]

# score-agent-availability-v2 intentionally changed the Python-Chief legacy
# denominator and removed unavailable numerator terms. The step-1
# equivalence checks below therefore cover only the golden rows that fix left
# unchanged; the changed rows are verified against V2_BASELINE in
# test_agent_score_v2.py.
UNCHANGED_LIVE_GOLDEN = [
    legacy
    for legacy, v2 in zip(LIVE_SCORE_GOLDEN, V2_BASELINE)
    if v2[11] == "unchanged"
]


def _genome(lineage: str, policy: str) -> dict:
    genome = copy.deepcopy(
        next(
            item
            for item in SEED_AGENT_GENOMES
            if item["lineage"] == lineage
        )
    )
    if policy == SCORE_NORMALIZATION_ACTIVE_V2:
        genome["score_normalization_policy"] = policy
    return genome


def _optional(value: str | None) -> Decimal | None:
    return None if value is None else Decimal(value)


def _live_inputs(case: tuple) -> dict:
    """Map a golden row to the exact score_agent inputs live passes."""
    (
        _lineage,
        policy,
        engine,
        quant,
        news,
        macro,
        chief,
        news_available,
        macro_available,
        _score,
        _denominator,
    ) = case
    python_chief = engine == PYTHON_CHIEF
    chief_value = (
        Decimal("0")
        if python_chief or chief is None
        else Decimal(chief)
    )
    return {
        "quant": Decimal(quant),
        "news": Decimal("0") if news is None else Decimal(news),
        "macro": Decimal("0") if macro is None else Decimal(macro),
        "chief": chief_value,
        "component_availability": {
            "quant": True,
            "news": news_available,
            "macro": macro_available,
            "chief": not python_chief and chief is not None,
        },
        "normalization_policy": policy,
        "exclude_python_chief_reserve": python_chief,
    }


def test_golden_values_cover_every_seed_and_policy():
    live = {(row[0], row[1]) for row in LIVE_SCORE_GOLDEN}
    replay = {(row[0], row[1]) for row in REPLAY_SCORE_GOLDEN}
    expected = {
        (lineage, policy)
        for lineage in SEED_LINEAGES
        for policy in (
            SCORE_NORMALIZATION_LEGACY_V1,
            SCORE_NORMALIZATION_ACTIVE_V2,
        )
    }

    assert live == expected
    assert replay == expected


@pytest.mark.parametrize("case", UNCHANGED_LIVE_GOLDEN)
def test_live_signal_score_matches_pre_refactor_golden(case):
    (
        lineage,
        policy,
        engine,
        quant,
        news,
        macro,
        chief,
        news_available,
        macro_available,
        score,
        denominator,
    ) = case
    signal = evaluate_agent_signal(
        genome=_genome(lineage, policy),
        symbol=SYMBOL,
        intelligence_run=build_intelligence_run(
            engine=engine,
            quant=quant,
            news=news,
            macro=macro,
            chief=chief,
            news_available=news_available,
            macro_available=macro_available,
        ),
    )

    assert str(signal.score) == score
    assert (
        Decimal(str(signal.snapshot["score_denominator"]))
        == Decimal(denominator)
    )


@pytest.mark.parametrize("case", UNCHANGED_LIVE_GOLDEN)
def test_score_agent_matches_pre_refactor_golden(case):
    lineage, policy = case[0], case[1]
    inputs = _live_inputs(case)

    result = score_agent(genome=_genome(lineage, policy), **inputs)

    assert str(result.score) == case[9]
    assert result.denominator == Decimal(case[10])


@pytest.mark.parametrize("case", UNCHANGED_LIVE_GOLDEN)
def test_none_component_scores_like_zero_under_same_availability(case):
    lineage, policy, _engine, _quant, news, macro = case[:6]
    inputs = _live_inputs(case)
    inputs["news"] = _optional(news)
    inputs["macro"] = _optional(macro)

    result = score_agent(genome=_genome(lineage, policy), **inputs)

    assert result.score == Decimal(case[9])
    assert result.denominator == Decimal(case[10])
    if news is None:
        assert "news" not in result.weighted_terms
    if macro is None:
        assert "macro" not in result.weighted_terms


@pytest.mark.parametrize("case", REPLAY_SCORE_GOLDEN)
def test_replay_score_matches_pre_refactor_golden(case):
    lineage, policy, quant, score = case

    assert str(
        quant_only_strategy_score(
            quant_score=Decimal(quant),
            genome=_genome(lineage, policy),
        )
    ) == score


@pytest.mark.parametrize("lineage", SEED_LINEAGES)
def test_score_agent_legacy_retains_every_weight_in_denominator(lineage):
    genome = _genome(lineage, SCORE_NORMALIZATION_LEGACY_V1)

    result = score_agent(
        genome=genome,
        quant=Decimal("1"),
        news=None,
        macro=None,
        chief=None,
        component_availability=dict(
            FAITHFUL_HISTORICAL_COMPONENT_AVAILABILITY
        ),
        normalization_policy=SCORE_NORMALIZATION_LEGACY_V1,
        exclude_python_chief_reserve=False,
    )

    weights = {
        role: Decimal(str(genome["weights"][role]))
        for role in ("quant", "news", "macro", "chief")
    }
    assert result.weights == weights
    assert result.denominator == sum(weights.values(), Decimal("0"))
    assert result.weighted_terms == {"quant": weights["quant"]}
    assert result.numerator == weights["quant"]
    assert result.score == weights["quant"] / result.denominator
    assert result.component_contributions == {"quant": result.score}


@pytest.mark.parametrize("lineage", SEED_LINEAGES)
def test_score_agent_v2_excludes_unavailable_weights(lineage):
    genome = _genome(lineage, SCORE_NORMALIZATION_ACTIVE_V2)

    result = score_agent(
        genome=genome,
        quant=Decimal("0.5"),
        news=None,
        macro=None,
        chief=None,
        component_availability=dict(
            FAITHFUL_HISTORICAL_COMPONENT_AVAILABILITY
        ),
        normalization_policy=SCORE_NORMALIZATION_ACTIVE_V2,
        exclude_python_chief_reserve=False,
    )

    quant_weight = Decimal(str(genome["weights"]["quant"]))
    assert result.denominator_components == {
        "quant": quant_weight,
        "news": Decimal("0"),
        "macro": Decimal("0"),
        "chief": Decimal("0"),
    }
    assert result.score == Decimal("0.5")


def test_score_agent_missing_availability_entry_is_unavailable():
    genome = _genome("momentum-day", SCORE_NORMALIZATION_ACTIVE_V2)

    result = score_agent(
        genome=genome,
        quant=Decimal("1"),
        news=None,
        macro=None,
        chief=None,
        component_availability={},
        normalization_policy=SCORE_NORMALIZATION_ACTIVE_V2,
        exclude_python_chief_reserve=False,
    )

    # Since score-agent-availability-v2 a missing entry also removes the
    # numerator term (previously quant still contributed and scored 1).
    assert result.denominator == Decimal("1")
    assert result.weighted_terms == {}
    assert result.score == Decimal("0")
