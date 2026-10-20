import copy
import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest

from app.domain.models import TradeAction
from app.services.agent_strategy import (
    SCORE_NORMALIZATION_ACTIVE_V2,
    SEED_AGENT_GENOMES,
    evaluate_agent_signal,
)
from app.services.backtest import (
    REPLAY_SEMANTICS_LIVE_ALIGNED,
    BacktestMode,
    quant_only_strategy_score,
    weighted_replay_decision,
)
from app.services.strategy_registry import (
    TREND_PULLBACK_RESEARCH_GENOME,
    required_timeframes_for_genome,
)
from tests.agent_score_golden_values import SYMBOL, build_intelligence_run
from tests.agent_score_v4_baseline import (
    V4_LIVE_BASELINE,
    V4_REPLAY_BASELINE,
)
from tests.agent_score_v5_baseline import (
    V5_LIVE_BASELINE,
    V5_REPLAY_BASELINE,
)
from tests.agent_score_v5_derivation import (
    derive_v5_live_decision,
    derive_v5_replay_vetoes,
    live_change_label,
)
from tests.seed_genome_history import STEP5_KEYS, pre_step5_seed_genomes

STEP5_LINEAGES = {
    "balanced-day",
    "news-reactive-day",
    "conservative-day",
    "macro-swing",
}
ONE_MINUTE_REMOVED = {"balanced-day", "news-reactive-day", "conservative-day"}


def _genome(lineage: str, policy: str = "legacy-retained-v1") -> dict:
    genome = copy.deepcopy(
        next(item for item in SEED_AGENT_GENOMES if item["lineage"] == lineage)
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


def test_only_the_step5_genome_fields_changed():
    before = {g["lineage"]: g for g in pre_step5_seed_genomes()}
    after = {g["lineage"]: g for g in SEED_AGENT_GENOMES}

    assert after["momentum-day"] == before["momentum-day"]
    for lineage in STEP5_LINEAGES:
        changed = {
            key
            for key in set(before[lineage]) | set(after[lineage])
            if before[lineage].get(key) != after[lineage].get(key)
        }
        expected = set(STEP5_KEYS)
        if lineage in ONE_MINUTE_REMOVED:
            expected.add("timeframe_weights")
        assert changed == expected


@pytest.mark.parametrize("lineage", sorted(ONE_MINUTE_REMOVED))
def test_one_minute_removed_and_weights_rescaled(lineage):
    old = next(
        g for g in pre_step5_seed_genomes() if g["lineage"] == lineage
    )["timeframe_weights"]
    new = _genome(lineage)["timeframe_weights"]

    assert "1" not in new
    assert set(new) == set(old) - {"1"}
    assert sum(Decimal(str(value)) for value in new.values()) == 1
    rest = sum(Decimal(str(old[key])) for key in new)
    for key, value in new.items():
        # Proportional rescale, rounded to at most three decimals.
        assert abs(Decimal(str(value)) - Decimal(str(old[key])) / rest) < (
            Decimal("0.0006")
        )


def test_primary_timeframes_are_weighted_and_momentum_day_has_none():
    expected = {
        "balanced-day": (15, [5, 60]),
        "news-reactive-day": (5, [15, 60]),
        "conservative-day": (15, [5, 60]),
        "macro-swing": (60, [15]),
    }
    for lineage, (primary, confirmations) in expected.items():
        genome = _genome(lineage)
        assert genome["primary_timeframe"] == primary
        assert genome["confirmation_timeframes"] == confirmations
        weighted = {int(key) for key in genome["timeframe_weights"]}
        assert {primary, *confirmations} == weighted
        assert genome["news_entry_filter"] == {
            "version": "news-entry-filter-v1",
            "veto_below": -0.5,
        }
    assert not set(STEP5_KEYS) & set(_genome("momentum-day"))


@pytest.mark.parametrize("case", V5_LIVE_BASELINE)
def test_live_decision_matches_v5_baseline(case):
    signal = evaluate_agent_signal(
        genome=_genome(case[0], case[1]),
        symbol=SYMBOL,
        intelligence_run=_run(case),
    )

    assert str(signal.score) == case[12]
    assert signal.action.value == case[13]


@pytest.mark.parametrize(
    "v4,v5",
    list(zip(V4_LIVE_BASELINE, V5_LIVE_BASELINE)),
)
def test_v5_baseline_is_derived_independently(v4, v5):
    assert v4[:10] == v5[:10]
    assert (v5[10], v5[11]) == (v4[12], v4[13])
    derived = derive_v5_live_decision(v5, _genome(v5[0], v5[1]))

    assert (derived["score"], derived["action"]) == (Decimal(v5[12]), v5[13])
    assert v5[14] == live_change_label(
        v4_action=v5[11], v5_action=v5[13], veto=derived["veto"]
    )


@pytest.mark.parametrize("case", V5_LIVE_BASELINE)
def test_every_v5_change_is_a_labelled_buy_veto(case):
    # Scores never change; only a V4 BUY can become a HOLD.
    assert case[12] == case[10]
    if case[14] == "unchanged":
        assert case[13] == case[11]
        return
    assert case[0] in STEP5_LINEAGES
    assert (case[11], case[13]) == ("buy", "hold")
    assert case[14] in {
        "primary_timeframe_veto:buy_to_hold",
        "news_veto:buy_to_hold",
    }


def _replay_snapshots(quant: str) -> dict:
    return {
        interval: {"score": quant, "bias": "bullish"}
        for interval in (5, 15, 60, 240, 1440)
    }


@pytest.mark.parametrize("case", V5_REPLAY_BASELINE)
def test_replay_matches_v5_baseline(case):
    lineage, policy, quant, v4_score, v5_score, change, vetoes = case
    genome = _genome(lineage, policy)

    assert v5_score == v4_score
    assert str(
        quant_only_strategy_score(
            quant_score=Decimal(quant),
            genome=genome,
            replay_semantics=REPLAY_SEMANTICS_LIVE_ALIGNED,
        )
    ) == v5_score
    decision = weighted_replay_decision(
        genome=genome,
        quant_score=Decimal(quant),
        snapshots=_replay_snapshots(quant),
        mode=BacktestMode.FAITHFUL,
        replay_semantics=REPLAY_SEMANTICS_LIVE_ALIGNED,
    )
    assert (",".join(decision["entry_vetoes"]) or "none") == vetoes
    assert vetoes == derive_v5_replay_vetoes(
        lineage=lineage, quant=quant, genome=genome
    )
    assert change == (
        "primary_timeframe_veto_added"
        if "primary_timeframe_filter" in vetoes
        else "unchanged"
    )


def test_v5_replay_v4_column_is_the_frozen_v4_baseline():
    assert [row[:3] + (row[4],) for row in V4_REPLAY_BASELINE] == [
        row[:4] for row in V5_REPLAY_BASELINE
    ]


# --- Behaviour of the two filters on hand-built runs -----------------------


def _signal(lineage: str, timeframe_scores: dict, *, news="0", macro="1",
            news_available=True):
    run = build_intelligence_run(
        engine="python_chief",
        quant="0",
        news=news,
        macro=macro,
        chief=None,
        news_available=news_available,
        macro_available=True,
    )
    run["quant_context"][SYMBOL] = {
        interval: {"score": score, "bias": "bullish"}
        for interval, score in timeframe_scores.items()
    }
    for interval in ("240", "1440"):
        run["quant_context"][SYMBOL][interval] = {
            "score": "1",
            "bias": "bullish",
        }
    return evaluate_agent_signal(
        genome=_genome(lineage), symbol=SYMBOL, intelligence_run=run
    )


def test_one_minute_alone_cannot_trigger_an_entry():
    signal = _signal(
        "balanced-day",
        {"1": "1", "5": "0", "15": "0", "60": "0"},
        news="1",
    )

    assert signal.snapshot["timeframe_scores"] == {
        "5": 0.0,
        "15": 0.0,
        "60": 0.0,
    }
    assert signal.action == TradeAction.HOLD


def test_strong_news_alone_cannot_trigger_an_entry():
    # (0.9 * 1 + 0.7 * 1) / 2.6 = 0.615 >= 0.34, but 15m is flat.
    signal = _signal(
        "balanced-day", {"5": "0", "15": "0", "60": "0"}, news="1"
    )

    assert signal.score >= Decimal("0.34")
    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["primary_timeframe_veto_applied"] is True
    assert signal.snapshot["primary_timeframe_entry_filter"]["reason"] == (
        "primary_timeframe_below_threshold"
    )


def test_primary_and_confirmation_allow_the_entry():
    signal = _signal(
        "balanced-day", {"5": "1", "15": "1", "60": "1"}, news="0"
    )

    assert signal.action == TradeAction.BUY
    assert signal.snapshot["primary_timeframe_entry_filter"]["passed"]


def test_entry_needs_a_positive_confirmation():
    # 15m alone is weighted 0.4, so the Quant score is 0.4.
    signal = _signal(
        "balanced-day", {"5": "0", "15": "1", "60": "0"}, news="1"
    )

    assert signal.score >= Decimal("0.34")
    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["primary_timeframe_entry_filter"]["reason"] == (
        "no_positive_confirmation"
    )


def test_missing_primary_timeframe_fails_closed():
    signal = _signal("balanced-day", {"5": "1", "60": "1"}, news="1")

    assert signal.action == TradeAction.HOLD
    assert signal.snapshot["primary_timeframe_entry_filter"]["reason"] == (
        "missing_primary_timeframe"
    )


def test_strongly_negative_news_blocks_an_entry():
    allowed = _signal(
        "conservative-day", {"5": "1", "15": "1", "60": "1"}, news="-0.5"
    )
    blocked = _signal(
        "conservative-day", {"5": "1", "15": "1", "60": "1"}, news="-0.6"
    )

    assert allowed.action == TradeAction.BUY
    assert blocked.action == TradeAction.HOLD
    assert blocked.snapshot["news_veto_applied"] is True


def test_unavailable_news_never_vetoes():
    genome = _genome("macro-swing")
    run = build_intelligence_run(
        engine="python_chief",
        quant="1",
        news="-1",
        macro="1",
        chief=None,
        news_available=False,
        macro_available=True,
    )
    for interval in ("240", "1440"):
        run["quant_context"][SYMBOL][interval] = {
            "score": "1",
            "bias": "bullish",
        }
    signal = evaluate_agent_signal(
        genome=genome, symbol=SYMBOL, intelligence_run=run
    )

    assert signal.action == TradeAction.BUY
    assert signal.snapshot["news_entry_filter"]["reason"] == (
        "news_unavailable"
    )


@pytest.mark.parametrize(
    "override",
    [
        {"primary_timeframe": "x"},
        {"confirmation_timeframes": []},
        {"confirmation_timeframes": [15]},
        {"news_entry_filter": {"version": "other", "veto_below": -0.5}},
    ],
)
def test_invalid_filter_configuration_fails_closed(override):
    genome = {**_genome("balanced-day"), **override}
    run = build_intelligence_run(
        engine="python_chief",
        quant="1",
        news="0",
        macro="1",
        chief=None,
        news_available=True,
        macro_available=True,
    )
    for interval in ("240", "1440"):
        run["quant_context"][SYMBOL][interval] = {
            "score": "1",
            "bias": "bullish",
        }

    assert evaluate_agent_signal(
        genome=genome, symbol=SYMBOL, intelligence_run=run
    ).action == TradeAction.HOLD


def test_replay_applies_the_same_primary_filter_as_live():
    genome = _genome("balanced-day")
    snapshots = {
        5: {"score": "1", "bias": "bullish"},
        15: {"score": "0.2", "bias": "bullish"},
        60: {"score": "1", "bias": "bullish"},
        240: {"score": "1", "bias": "bullish"},
    }
    decision = weighted_replay_decision(
        genome=genome,
        quant_score=Decimal("1"),
        snapshots=snapshots,
        mode=BacktestMode.FAITHFUL,
        replay_semantics=REPLAY_SEMANTICS_LIVE_ALIGNED,
    )

    assert "primary_timeframe_filter" in decision["entry_vetoes"]
    assert decision["primary_timeframe_entry_filter"]["reason"] == (
        "primary_timeframe_below_threshold"
    )


# --- Other strategy types are untouched ------------------------------------


def _load(name: str):
    path = Path(__file__).resolve().parents[1] / "scripts" / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _research_genomes() -> dict[str, dict]:
    breakout = _load("run_breakout_trend_candidates.py")
    mean_reversion = _load("run_mean_reversion_candidates.py")
    liquidity = _load("run_liquidity_sweep_candidates.py")
    candidates = {
        **{
            f"breakout-v3-{c['label']}": c
            for c in breakout.build_candidates("breakout-trend-candidates-v3")
        },
        **{
            f"mean-reversion-{version[-2:]}": c
            for version in (
                "mean-reversion-candidates-v1",
                "mean-reversion-candidates-v2",
            )
            for c in mean_reversion.build_candidates(version)
        },
        **{
            f"liquidity-sweep-{c['label']}": c
            for c in liquidity.build_candidates(
                "liquidity-sweep-candidates-v1"
            )
        },
    }
    return candidates


def test_research_rule_candidates_are_unchanged():
    candidates = _research_genomes()

    # Candidate ids are uuid5 of the full genome fingerprint, recorded on main
    # before step 5: equal ids mean byte-identical genomes and specs.
    assert {key: str(c["id"]) for key, c in candidates.items()} == {
        "breakout-v3-A": "890f768b-6826-5d69-9491-42681b2f85e5",
        "breakout-v3-B": "8a8f1cf6-8116-58d3-ae9a-2f2a6f1fe6b7",
        "breakout-v3-C": "168adab4-fddb-597f-8c91-03b0d8730dda",
        "breakout-v3-D": "fb1c5e6e-2ef6-5582-a4ad-9821d1d473bf",
        "mean-reversion-v1": "28df8de0-19d7-5b75-a3ca-1817c7d1c207",
        "mean-reversion-v2": "bc5a1f10-97f9-575e-a82d-d0c3e0a15644",
        "liquidity-sweep-A": "6f7412a6-c333-5f69-baed-11b31ab94085",
        "liquidity-sweep-B": "87dae641-fba7-52f1-8cd0-ba06ced96a24",
    }
    for candidate in candidates.values():
        assert not set(STEP5_KEYS) & set(candidate["genome"])


@pytest.mark.parametrize(
    "genome",
    [
        *[c["genome"] for c in _research_genomes().values()],
        TREND_PULLBACK_RESEARCH_GENOME,
    ],
    ids=lambda genome: genome["lineage"],
)
def test_non_weighted_strategies_never_reach_the_step5_filters(genome):
    run = build_intelligence_run(
        engine="python_chief",
        quant="1",
        news="-1",
        macro="1",
        chief=None,
        news_available=True,
        macro_available=True,
    )
    signal = evaluate_agent_signal(
        genome=genome,
        symbol=SYMBOL,
        intelligence_run=run,
        paper_execution_authorized=True,
    )

    assert "primary_timeframe_entry_filter" not in signal.snapshot
    assert "news_entry_filter" not in signal.snapshot
    stripped = {k: v for k, v in genome.items() if k not in STEP5_KEYS}
    assert required_timeframes_for_genome(genome) == (
        required_timeframes_for_genome(stripped)
    )
