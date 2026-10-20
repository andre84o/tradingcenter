import copy
from decimal import Decimal

import pytest

from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SCORE_NORMALIZATION_LEGACY_V1,
    SEED_AGENT_GENOMES,
    evaluate_agent_signal,
)
from app.services.backtest import (
    REPLAY_SEMANTICS_LIVE_ALIGNED,
    quant_only_strategy_score,
)
from tests.agent_score_golden_values import SYMBOL, build_intelligence_run
from tests.agent_score_v3_baseline import (
    V3_LIVE_BASELINE,
    V3_REPLAY_BASELINE,
)
from tests.agent_score_v4_baseline import (
    V4_LIVE_BASELINE,
    V4_REPLAY_BASELINE,
)
from tests.agent_score_v4_derivation import derive_live_decision
from tests.seed_genome_history import (
    pre_step4_seed_genomes,
    pre_step5_seed_genomes,
)

STEP4_LABEL = "macro_weight_1.7_to_0.5+entry_threshold_0.30_to_0.35"
# V4_BASELINE was frozen before step 5; test it against those genomes.
V4_SEED_GENOMES = pre_step5_seed_genomes()


def _genome(lineage: str, policy: str, seeds=V4_SEED_GENOMES) -> dict:
    genome = copy.deepcopy(
        next(item for item in seeds if item["lineage"] == lineage)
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


def test_only_macro_swing_weight_and_threshold_changed():
    before = {g["lineage"]: g for g in pre_step4_seed_genomes()}
    after = {g["lineage"]: g for g in V4_SEED_GENOMES}

    for lineage, genome in after.items():
        if lineage != "macro-swing":
            assert genome == before[lineage]
    changed = {
        key
        for key in set(before["macro-swing"]) | set(after["macro-swing"])
        if before["macro-swing"].get(key) != after["macro-swing"].get(key)
    }
    assert changed == {"weights", "entry_threshold"}
    assert after["macro-swing"]["weights"] == {
        **before["macro-swing"]["weights"],
        "macro": 0.5,
    }
    assert after["macro-swing"]["entry_threshold"] == 0.35


@pytest.mark.parametrize("case", V4_LIVE_BASELINE)
def test_live_decision_matches_v4_baseline(case):
    signal = evaluate_agent_signal(
        genome=_genome(case[0], case[1]),
        symbol=SYMBOL,
        intelligence_run=_run(case),
    )

    assert str(signal.score) == case[12]
    assert signal.action.value == case[13]


@pytest.mark.parametrize(
    "v3,v4",
    list(zip(V3_LIVE_BASELINE, V4_LIVE_BASELINE)),
)
def test_v4_baseline_is_derived_independently(v3, v4):
    assert v3[:10] == v4[:10]
    assert (v4[10], v4[11]) == (v3[10], v3[12])
    old = derive_live_decision(v4, _genome(v4[0], v4[1], pre_step4_seed_genomes()))
    new = derive_live_decision(v4, _genome(v4[0], v4[1]))

    assert (old["score"], old["action"]) == (Decimal(v3[10]), v3[12])
    assert (new["score"], new["action"]) == (Decimal(v4[12]), v4[13])


@pytest.mark.parametrize("case", V4_LIVE_BASELINE)
def test_every_v4_change_is_macro_swing_and_labelled(case):
    if case[0] != "macro-swing":
        assert case[14] == "unchanged"
        assert (case[12], case[13]) == (case[10], case[11])
        return
    suffix = (
        "" if case[13] == case[11] else f":{case[11]}_to_{case[13]}"
    )
    assert case[14] == STEP4_LABEL + suffix


@pytest.mark.parametrize("case", V4_REPLAY_BASELINE)
def test_replay_scores_match_v4_baseline(case):
    lineage, policy, quant, v3_score, v4_score, change, _vetoes = case

    assert str(
        quant_only_strategy_score(
            quant_score=Decimal(quant),
            genome=_genome(lineage, policy),
            replay_semantics=REPLAY_SEMANTICS_LIVE_ALIGNED,
        )
    ) == v4_score
    if lineage != "macro-swing":
        assert change == "unchanged" and v4_score == v3_score


def test_v4_replay_v3_column_is_the_frozen_v3_baseline():
    assert [row[:3] + (row[4],) for row in V3_REPLAY_BASELINE] == [
        row[:4] for row in V4_REPLAY_BASELINE
    ]


def _macro_swing_score(quant: str, news: str, macro: str) -> Decimal:
    run = build_intelligence_run(
        engine="python_chief",
        quant=quant,
        news=news,
        macro=macro,
        chief=None,
        news_available=True,
        macro_available=True,
    )
    return evaluate_agent_signal(
        genome=_genome(
            "macro-swing",
            SCORE_NORMALIZATION_LEGACY_V1,
            SEED_AGENT_GENOMES,
        ),
        symbol=SYMBOL,
        intelligence_run=run,
    ).score


def test_macro_swing_needs_macro_confirmation_and_macro_is_not_enough():
    threshold = Decimal("0.35")

    # (0.6 + 0.5) / 1.9: Quant plus positive Macro reaches the threshold.
    assert _macro_swing_score("1", "0", "1") == Decimal("1.1") / Decimal("1.9")
    assert _macro_swing_score("1", "0", "1") >= threshold
    # 0.6 / 1.9: Quant alone does not.
    assert _macro_swing_score("1", "0", "0") < threshold
    # 0.5 / 1.9: Macro alone does not.
    assert _macro_swing_score("0", "0", "1") < threshold
