"""Small, dependency-free statistics for the Strategy Advisor.

The advisor must separate an *observation* (a pattern in a handful of
trades) from a *statistically supported* conclusion. These helpers give
every quantitative finding an explicit tier and the statistic behind it.
They deliberately use conservative, well-known approximations so the
tiers are reproducible without scipy:

* mean returns: one-sample t statistic against zero;
* shares/proportions: Wilson 95 % interval against a null proportion.
"""

from __future__ import annotations

from decimal import Decimal
from math import sqrt
from typing import Any, Iterable


TIER_DETERMINISTIC = "deterministic"
TIER_OBSERVATION = "observation"
TIER_INDICATIVE = "indicative"
TIER_SUPPORTED = "statistically_supported"

MIN_N_INDICATIVE = 10
MIN_N_SUPPORTED = 30
T_INDICATIVE = 1.5
T_SUPPORTED = 2.0  # roughly two-sided 95 % for n >= 30
Z_95 = 1.96


def mean_test(values: Iterable[Any]) -> dict[str, Any]:
    """One-sample t statistic of ``values`` against a zero mean."""

    sample = [float(value) for value in values if value is not None]
    n = len(sample)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "t_stat": None, "tier": TIER_OBSERVATION}
    mean = sum(sample) / n
    if n < 2:
        return {"n": n, "mean": mean, "sd": None, "t_stat": None, "tier": TIER_OBSERVATION}
    variance = sum((value - mean) ** 2 for value in sample) / (n - 1)
    sd = sqrt(variance)
    t_stat = (mean / (sd / sqrt(n))) if sd > 0 else None
    tier = TIER_OBSERVATION
    if t_stat is not None:
        if n >= MIN_N_SUPPORTED and abs(t_stat) >= T_SUPPORTED:
            tier = TIER_SUPPORTED
        elif n >= MIN_N_INDICATIVE and abs(t_stat) >= T_INDICATIVE:
            tier = TIER_INDICATIVE
    elif n >= MIN_N_SUPPORTED and mean != 0:
        # Zero variance with a non-zero mean: every trade had the same sign
        # and size, which is as supported as a sample of that size gets.
        tier = TIER_SUPPORTED
    return {
        "n": n,
        "mean": mean,
        "sd": sd,
        "t_stat": t_stat,
        "tier": tier,
        "rule": (
            f"supported: n>={MIN_N_SUPPORTED} and |t|>={T_SUPPORTED}; "
            f"indicative: n>={MIN_N_INDICATIVE} and |t|>={T_INDICATIVE}"
        ),
    }


def wilson_interval(successes: int, n: int, z: float = Z_95) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 1.0
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def proportion_test(
    successes: int,
    n: int,
    *,
    null_p: float = 0.5,
) -> dict[str, Any]:
    """Is the observed share above ``null_p`` beyond sampling noise?"""

    if n <= 0:
        return {
            "n": 0,
            "share": None,
            "wilson_lower": None,
            "wilson_upper": None,
            "null_p": null_p,
            "tier": TIER_OBSERVATION,
        }
    share = successes / n
    lower, upper = wilson_interval(successes, n)
    if n >= MIN_N_SUPPORTED and lower > null_p:
        tier = TIER_SUPPORTED
    elif n >= MIN_N_INDICATIVE and lower > null_p:
        tier = TIER_INDICATIVE
    elif n >= MIN_N_INDICATIVE and share > null_p:
        tier = TIER_INDICATIVE if share - null_p >= 0.2 else TIER_OBSERVATION
    else:
        tier = TIER_OBSERVATION
    return {
        "n": n,
        "share": round(share, 4),
        "wilson_lower": round(lower, 4),
        "wilson_upper": round(upper, 4),
        "null_p": null_p,
        "tier": tier,
        "rule": (
            f"supported: n>={MIN_N_SUPPORTED} and Wilson lower bound > null; "
            f"indicative: n>={MIN_N_INDICATIVE} and lower bound > null"
        ),
    }


def weakest_tier(*tiers: str | None) -> str:
    order = [TIER_OBSERVATION, TIER_INDICATIVE, TIER_SUPPORTED, TIER_DETERMINISTIC]
    present = [tier for tier in tiers if tier in order]
    if not present:
        return TIER_OBSERVATION
    return min(present, key=order.index)


def decimal_or_none(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value)) if value is not None else None
    except Exception:
        return None


__all__ = [
    "TIER_DETERMINISTIC",
    "TIER_INDICATIVE",
    "TIER_OBSERVATION",
    "TIER_SUPPORTED",
    "mean_test",
    "proportion_test",
    "weakest_tier",
    "wilson_interval",
]
