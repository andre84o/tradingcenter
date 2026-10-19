import copy
from decimal import Decimal

import pytest

from app.services.agent_strategy import (
    SCORE_FORMULA_VERSION,
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
    evaluate_agent_signal,
    score_agent,
)
from tests.agent_score_golden_values import (
    LEGACY_CHIEF,
    PYTHON_CHIEF,
    SYMBOL,
    build_intelligence_run,
)
from tests.agent_score_v2_baseline import LEGACY_BASELINE, V2_BASELINE
from tests.agent_score_v2_derivation import derive_v2
from tests.seed_genome_history import pre_step4_seed_genomes

# The legacy, V2 and V3 baselines were frozen with the pre-step-4
# macro-swing genome (see tests/seed_genome_history.py).
SEED_AGENT_GENOMES = pre_step4_seed_genomes()

CHIEF_RESERVE = "chief_reserve_removed_from_denominator"
NUMERATOR = "unavailable_numerator_terms_removed"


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


def _pairs():
    assert len(LEGACY_BASELINE) == len(V2_BASELINE)
    for legacy, v2 in zip(LEGACY_BASELINE, V2_BASELINE):
        assert legacy[:9] == v2[:9]
        yield legacy, v2


@pytest.mark.parametrize("case", V2_BASELINE)
def test_live_signal_score_matches_v2_baseline(case):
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
        _change,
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
    assert signal.snapshot["score_formula_version"] == SCORE_FORMULA_VERSION


@pytest.mark.parametrize(
    "legacy,v2",
    list(_pairs()),
)
def test_v2_baseline_is_derived_from_legacy_baseline(legacy, v2):
    derived = derive_v2(legacy, _genome(legacy[0], legacy[1])["weights"])

    assert derived["score"] == Decimal(v2[9])
    assert derived["denominator"] == Decimal(v2[10])
    assert derived["change"] == v2[11]


@pytest.mark.parametrize(
    "legacy,v2",
    list(_pairs()),
)
def test_every_score_change_is_explained_by_a_mechanism(legacy, v2):
    if v2[11] == "unchanged":
        assert v2[9] == legacy[9]
        assert Decimal(v2[10]) == Decimal(legacy[10])
    if Decimal(v2[9]) != Decimal(legacy[9]):
        assert v2[11] != "unchanged"


@pytest.mark.parametrize(
    "legacy,v2",
    [
        pair
        for pair in _pairs()
        if pair[0][2] == LEGACY_CHIEF
    ],
)
def test_legacy_ai_chief_engine_is_unchanged(legacy, v2):
    assert v2[11] == "unchanged"
    assert v2[9] == legacy[9]
    assert v2[10] == legacy[10]


@pytest.mark.parametrize(
    "legacy,v2",
    [
        pair
        for pair in _pairs()
        if pair[0][1] == SCORE_NORMALIZATION_ACTIVE_V2
        and pair[0][7]
        and pair[0][8]
    ],
)
def test_v2_policy_already_excluded_chief_reserve(legacy, v2):
    assert CHIEF_RESERVE not in v2[11]
    assert v2[9] == legacy[9]


def test_chief_reserve_change_covers_every_python_chief_legacy_row():
    for legacy, v2 in _pairs():
        affected = (
            legacy[2] == PYTHON_CHIEF
            and legacy[1] == SCORE_NORMALIZATION_LEGACY_V1
        )
        assert (CHIEF_RESERVE in v2[11]) is affected


def test_unavailable_valued_components_no_longer_reach_score_one():
    case = next(
        row
        for row in V2_BASELINE
        if row[0] == "macro-swing"
        and row[1] == SCORE_NORMALIZATION_ACTIVE_V2
        and NUMERATOR in row[11]
    )
    legacy = next(
        row for row in LEGACY_BASELINE if row[:9] == case[:9]
    )

    assert legacy[9] == "1"
    assert Decimal(case[9]) == Decimal("0.5")


def _score(**overrides):
    inputs = {
        "genome": _genome("momentum-day", SCORE_NORMALIZATION_LEGACY_V1),
        "quant": Decimal("1"),
        "news": Decimal("1"),
        "macro": Decimal("1"),
        "chief": Decimal("0"),
        "component_availability": {
            "quant": True,
            "news": True,
            "macro": True,
            "chief": False,
        },
        "normalization_policy": SCORE_NORMALIZATION_LEGACY_V1,
        "exclude_python_chief_reserve": True,
    }
    inputs.update(overrides)
    return score_agent(**inputs)


def test_unavailable_component_adds_no_numerator_term_whatever_its_value():
    result = _score(
        component_availability={
            "quant": True,
            "news": False,
            "macro": True,
            "chief": False,
        },
    )

    assert "news" not in result.weighted_terms
    assert result.numerator == Decimal("1.5") + Decimal("0.3")
    assert result.denominator == Decimal("2.3")


def test_missing_availability_entry_adds_no_numerator_term():
    result = _score(component_availability={"quant": True})

    assert set(result.weighted_terms) == {"quant"}
    assert result.numerator == Decimal("1.5")


def test_available_component_without_value_is_an_error():
    with pytest.raises(ValueError, match="news is available"):
        _score(news=None)


def test_python_chief_reserve_only_excluded_when_requested():
    excluded = _score()
    retained = _score(exclude_python_chief_reserve=False)

    assert excluded.denominator_components["chief"] == Decimal("0")
    assert excluded.denominator == Decimal("2.3")
    assert retained.denominator_components["chief"] == Decimal("0.9")
    assert retained.denominator == Decimal("3.2")


def test_v2_ignores_python_chief_reserve_flag():
    v2 = _score(normalization_policy=SCORE_NORMALIZATION_ACTIVE_V2)
    v2_retained = _score(
        normalization_policy=SCORE_NORMALIZATION_ACTIVE_V2,
        exclude_python_chief_reserve=False,
    )

    assert v2.denominator == v2_retained.denominator == Decimal("2.3")
    assert v2.score == v2_retained.score


# Decision A (score-agent-availability-v2): with the legacy AI-chief engine
# every input production writes (available components, or unavailable ones
# carrying the neutral fallback values) must score exactly as the pre-fix
# legacy formula: all four weights in the denominator, all terms counted.
_LEGACY_CHIEF_FINAL_DECISIONS = {
    "final_decisions_missing": None,
    "final_decisions_empty": {},
    "decisions_missing": {"note": "no decisions key"},
    "decisions_empty": {"decisions": []},
    "other_symbol_only": {
        "decisions": [
            {"symbol": "ETH/USD", "action": "buy", "confidence": 1}
        ]
    },
    "hold": {
        "decisions": [
            {"symbol": SYMBOL, "action": "hold", "confidence": 0.8}
        ]
    },
    "sell": {
        "decisions": [
            {"symbol": SYMBOL, "action": "sell", "confidence": 0.6}
        ]
    },
    "buy_without_confidence": {
        "decisions": [{"symbol": SYMBOL, "action": "buy"}]
    },
    "invalid_action": {
        "decisions": [
            {"symbol": SYMBOL, "action": "maybe", "confidence": 1}
        ]
    },
}
_NEUTRAL_UNAVAILABLE_OUTPUTS = {
    "available": (
        {"events": [{"impact": "bearish", "event_risk": 0.4}]},
        {"macro_regime": "risk_on"},
    ),
    "missing": (None, None),
    "neutral_unavailable": (
        {"events": [], "provider_budget_reason": "budget"},
        {"macro_regime": "neutral", "agent_disabled": True},
    ),
}


@pytest.mark.parametrize(
    "lineage",
    [genome["lineage"] for genome in SEED_AGENT_GENOMES],
)
@pytest.mark.parametrize("decisions_key", list(_LEGACY_CHIEF_FINAL_DECISIONS))
@pytest.mark.parametrize("outputs_key", list(_NEUTRAL_UNAVAILABLE_OUTPUTS))
def test_legacy_ai_chief_engine_scores_like_pre_fix_formula(
    lineage,
    decisions_key,
    outputs_key,
):
    genome = _genome(lineage, SCORE_NORMALIZATION_LEGACY_V1)
    news_output, macro_output = _NEUTRAL_UNAVAILABLE_OUTPUTS[outputs_key]
    outputs = []
    if news_output is not None:
        outputs.append({"role": "news", "output": news_output})
    if macro_output is not None:
        outputs.append({"role": "macro", "output": macro_output})
    run = {
        "outputs": outputs,
        "quant_context": {
            SYMBOL: {
                interval: {"score": 0.6}
                for interval in ("1", "5", "15", "60")
            }
        },
    }
    final_decisions = _LEGACY_CHIEF_FINAL_DECISIONS[decisions_key]
    if final_decisions is not None:
        run["final_decisions"] = final_decisions

    signal = evaluate_agent_signal(
        genome=genome,
        symbol=SYMBOL,
        intelligence_run=run,
    )

    snapshot = signal.snapshot
    assert snapshot["python_chief_trader_enabled"] is False
    weights = {
        role: Decimal(str(genome["weights"][role]))
        for role in ("quant", "news", "macro", "chief")
    }
    values = {
        role: Decimal(str(snapshot["components"][role]))
        for role in ("quant", "news", "macro", "chief")
    }
    expected = max(
        Decimal("-1"),
        min(
            Decimal("1"),
            sum((values[r] * weights[r] for r in weights), Decimal("0"))
            / sum(weights.values(), Decimal("0")),
        ),
    )
    assert signal.score == expected
    assert snapshot["score_denominator"] == float(
        sum(weights.values(), Decimal("0"))
    )
