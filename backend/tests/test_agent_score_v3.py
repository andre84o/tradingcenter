import copy
from decimal import Decimal

import pytest

from app.domain.models import BacktestMode
from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
    evaluate_agent_signal,
)
from app.services.backtest import (
    REPLAY_SEMANTICS_LIVE_ALIGNED,
    quant_only_strategy_score,
    weighted_replay_decision,
)
from app.services.seed_genome_capability import (
    SEED_GENOME_CAPABILITY_CONTRACTS,
)
from tests.agent_score_golden_values import (
    REPLAY_SCORE_GOLDEN,
    SYMBOL,
    build_intelligence_run,
)
from tests.agent_score_v2_baseline import V2_BASELINE
from tests.agent_score_v3_baseline import (
    V3_LIVE_BASELINE,
    V3_REPLAY_BASELINE,
)
from tests.seed_genome_history import pre_step4_seed_genomes

# The legacy, V2 and V3 baselines were frozen with the pre-step-4
# macro-swing genome (see tests/seed_genome_history.py).
SEED_AGENT_GENOMES = pre_step4_seed_genomes()

GATE_CHANGE = "required_component_gate_enforced:"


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


def _run(case: tuple) -> dict:
    run = build_intelligence_run(
        engine=case[2],
        quant=case[3],
        news=case[4],
        macro=case[5],
        chief=case[6],
        news_available=case[7],
        macro_available=case[8],
    )
    if case[9] != "none":
        for interval in ("240", "1440"):
            run["quant_context"][SYMBOL][interval] = {
                "score": case[3],
                "bias": case[9],
            }
    return run


@pytest.mark.parametrize("case", V3_LIVE_BASELINE)
def test_live_decision_matches_v3_baseline(case):
    signal = evaluate_agent_signal(
        genome=_genome(case[0], case[1]),
        symbol=SYMBOL,
        intelligence_run=_run(case),
    )

    assert str(signal.score) == case[10]
    assert signal.action.value == case[12]


@pytest.mark.parametrize("case", V3_LIVE_BASELINE)
def test_every_live_v3_change_is_the_enforced_seed_contract(case):
    (
        lineage,
        policy,
        _engine,
        _quant,
        _news,
        _macro,
        _chief,
        news_available,
        macro_available,
        _htf,
        _score,
        v2_action,
        v3_action,
        change,
    ) = case
    available = {
        "quant": True,
        "news": news_available,
        "macro": macro_available,
    }
    missing = [
        role
        for role in SEED_GENOME_CAPABILITY_CONTRACTS[lineage]["required"]
        if not available[role]
    ]
    if change == "unchanged":
        assert v3_action == v2_action
        return
    assert change == GATE_CHANGE + ",".join(missing)
    assert policy == SCORE_NORMALIZATION_LEGACY_V1
    assert (v2_action, v3_action) == ("buy", "hold")


def test_live_v3_scores_equal_v2_baseline_scores():
    v2_scores = {row[:9]: row[9] for row in V2_BASELINE}

    for row in V3_LIVE_BASELINE:
        assert row[10] == v2_scores[row[:9]]


@pytest.mark.parametrize("case", V3_REPLAY_BASELINE)
def test_replay_scores_match_v3_baseline(case):
    lineage, policy, quant, v2_score, v3_score, _change, vetoes = case
    genome = _genome(lineage, policy)

    assert str(
        quant_only_strategy_score(
            quant_score=Decimal(quant),
            genome=genome,
            replay_semantics=REPLAY_SEMANTICS_LIVE_ALIGNED,
        )
    ) == v3_score
    # The default (legacy) replay semantics still reproduce V2 exactly.
    assert str(
        quant_only_strategy_score(
            quant_score=Decimal(quant),
            genome=genome,
        )
    ) == v2_score
    decision = weighted_replay_decision(
        genome=genome,
        quant_score=Decimal(quant),
        snapshots={},
        mode=BacktestMode.FAITHFUL,
        replay_semantics=REPLAY_SEMANTICS_LIVE_ALIGNED,
    )
    assert (",".join(decision["entry_vetoes"]) or "none") == vetoes


def test_v3_replay_v2_column_is_the_frozen_replay_golden():
    golden = {row[:3]: row[3] for row in REPLAY_SCORE_GOLDEN}

    for row in V3_REPLAY_BASELINE:
        assert row[3] == golden[row[:3]]


@pytest.mark.parametrize(
    "lineage",
    [genome["lineage"] for genome in SEED_AGENT_GENOMES],
)
def test_replay_vetoes_follow_seed_contract_with_supportive_context(lineage):
    genome = _genome(lineage, SCORE_NORMALIZATION_LEGACY_V1)
    decision = weighted_replay_decision(
        genome=genome,
        quant_score=Decimal("1"),
        snapshots={
            240: {"bias": "bullish"},
            1440: {"bias": "bullish"},
        },
        mode=BacktestMode.RESEARCH,
        replay_semantics=REPLAY_SEMANTICS_LIVE_ALIGNED,
    )

    replayable = set(
        SEED_GENOME_CAPABILITY_CONTRACTS[lineage]["required"]
    ) <= {"quant"}
    assert decision["entry_vetoes"] == (
        [] if replayable else ["required_component_gate"]
    )
    assert decision["score_source"] == "genome_live_aligned"
