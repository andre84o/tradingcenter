from __future__ import annotations

from copy import deepcopy
from decimal import Decimal

import pytest

from app.services.backtest import quant_only_strategy_score
from app.services.strategy_baseline import get_strategy_baseline


def _genome(lineage: str, policy: str | None = None) -> dict:
    baseline = get_strategy_baseline(lineage)
    assert baseline is not None
    genome = deepcopy(baseline.genome)
    if policy is not None:
        genome["score_normalization_policy"] = policy
    return genome


def test_legacy_faithful_score_is_unchanged_for_seeds() -> None:
    genome = _genome("momentum-day")
    score = quant_only_strategy_score(
        quant_score=Decimal("0.8"),
        genome=genome,
    )
    # quant 1.5 / (1.5 + 0.5 + 0.3 + 0.9)
    expected = Decimal("0.8") * Decimal("1.5") / Decimal("3.2")
    assert score == expected
    explicit = quant_only_strategy_score(
        quant_score=Decimal("0.8"),
        genome=_genome("momentum-day", "legacy-retained-v1"),
    )
    assert explicit == expected


def test_active_contributors_v2_rescales_over_replayable_quant() -> None:
    score = quant_only_strategy_score(
        quant_score=Decimal("0.4"),
        genome=_genome("momentum-day", "active-contributors-v2"),
    )
    assert score == Decimal("0.4")


@pytest.mark.parametrize(
    "lineage",
    ["balanced-day", "conservative-day", "macro-swing", "news-reactive-day"],
)
def test_v2_never_buys_without_required_macro_or_news(lineage) -> None:
    genome = _genome(lineage, "active-contributors-v2")
    strong = quant_only_strategy_score(
        quant_score=Decimal("1"),
        genome=genome,
    )
    # BUY-only veto: required News/Macro are not historically available, so
    # the replay score can never cross a positive entry threshold.
    assert strong <= 0
    assert strong < Decimal(str(genome["entry_threshold"]))
    # Exits are preserved.
    exit_score = quant_only_strategy_score(
        quant_score=Decimal("-0.9"),
        genome=genome,
    )
    assert exit_score == Decimal("-0.9")
