"""Independent derivation of V2_BASELINE rows from LEGACY_BASELINE rows.

Kept separate from score_agent so the expected post-fix scores follow from
the two documented mechanisms alone:

1. chief reserve: in Python-Chief mode the legacy-retained-v1 denominator
   loses |w_chief|; active-contributors-v2 already excluded it.
2. numerator: an unavailable component's term is removed.
"""

from decimal import Decimal

from tests.agent_score_golden_values import PYTHON_CHIEF

LEGACY_POLICY = "legacy-retained-v1"
ONE = Decimal("1")


def _weight(weights: dict, role: str) -> Decimal:
    return Decimal(str(weights.get(role, "1")))


def derive_v2(case: tuple, weights: dict) -> dict:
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
        _legacy_score,
        legacy_denominator,
    ) = case[:11]
    python_chief = engine == PYTHON_CHIEF
    w = {
        role: _weight(weights, role)
        for role in ("quant", "news", "macro", "chief")
    }
    values = {
        "quant": Decimal(quant),
        "news": Decimal(news) if news is not None else Decimal("0"),
        "macro": Decimal(macro) if macro is not None else Decimal("0"),
        "chief": (
            Decimal(chief)
            if not python_chief and chief is not None
            else Decimal("0")
        ),
    }
    available = {
        "quant": True,
        "news": news_available,
        "macro": macro_available,
        "chief": not python_chief and chief is not None,
    }

    denominator = Decimal(legacy_denominator)
    reserve_removed = python_chief and policy == LEGACY_POLICY
    if reserve_removed:
        denominator -= abs(w["chief"])

    numerator = None
    removed = []
    for role in ("quant", "news", "macro", "chief"):
        term = values[role] * w[role]
        if not available[role]:
            if term != 0:
                removed.append(role)
            continue
        numerator = term if numerator is None else numerator + term
    if numerator is None:
        numerator = Decimal("0")

    score = max(-ONE, min(ONE, numerator / denominator))
    labels = []
    if reserve_removed:
        labels.append("chief_reserve_removed_from_denominator")
    if removed:
        labels.append(
            "unavailable_numerator_terms_removed:" + ",".join(removed)
        )
    change = "+".join(labels) if labels else "unchanged"
    return {
        "score": score,
        "denominator": denominator,
        "change": change,
    }
