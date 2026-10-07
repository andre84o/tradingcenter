from __future__ import annotations

from math import e, sqrt
from statistics import NormalDist
from typing import Any, Iterable


SELECTION_BIAS_EVIDENCE_VERSION = "selection-bias-evidence-v1"
DEFLATED_SHARPE_METHOD = "deflated_sharpe_trial_count_proxy_v1"
MIN_SELECTION_BIAS_OBSERVATIONS = 4
_EULER_GAMMA = 0.5772156649015329
_EPSILON = 1e-12


def _metric(value: float | None) -> str | None:
    if value is None:
        return None
    return f"{value:.8f}"


def _authority() -> dict[str, bool]:
    return {
        "observational_only": True,
        "challenger_gate_effect": False,
        "promotion_gate_effect": False,
        "risk_guard_effect": False,
        "sizing_effect": False,
        "paper_mutation": False,
        "live_execution": False,
    }


def _moments(values: list[float]) -> tuple[float, float, float, float]:
    n = len(values)
    mean_value = sum(values) / n
    centered = [value - mean_value for value in values]
    variance = sum(value * value for value in centered) / (n - 1)
    std = sqrt(max(variance, 0.0))
    if std <= _EPSILON:
        return mean_value, std, 0.0, 0.0

    standardized = [value / std for value in centered]
    skewness = sum(value ** 3 for value in standardized) / n
    kurtosis = sum(value ** 4 for value in standardized) / n
    return mean_value, std, skewness, kurtosis


def build_selection_bias_evidence(
    *,
    window_returns_pct: Iterable[float],
    trial_count: int = 1,
) -> dict[str, Any]:
    """Describe search bias in OOS walk-forward returns without trade authority."""

    values = [
        float(value)
        for value in window_returns_pct
    ]
    trials = max(1, int(trial_count))
    base = {
        "version": SELECTION_BIAS_EVIDENCE_VERSION,
        "observation_unit": "walk_forward_test_window",
        "observation_count": len(values),
        "trial_count": trials,
        "multiple_comparisons_method": (
            DEFLATED_SHARPE_METHOD
            if trials > 1
            else "probabilistic_sharpe_single_trial_v1"
        ),
        "pbo": {
            "status": "NOT_COMPUTED_MATCHED_VARIANTS_REQUIRED",
            "reason": (
                "PBO requires matched competing strategy variants across "
                "the same evaluation partitions."
            ),
        },
        "cpcv": {
            "status": "DEFERRED_COMBINATORIAL_PATHS_NOT_PERSISTED",
            "reason": (
                "CPCV requires a separately frozen combinatorial path "
                "protocol; ordinary rolling walk-forward windows are not "
                "silently relabeled as CPCV."
            ),
        },
        "expected_max_sharpe_method": (
            "single_strategy_sharpe_se_trial_count_proxy_v1"
            if trials > 1
            else "not_required_single_trial"
        ),
        "methodology_note": (
            "The v1 multiple-trial adjustment uses the current strategy's "
            "Sharpe estimator uncertainty as a conservative proxy because "
            "matched cross-variant Sharpe dispersion is not yet persisted. "
            "It is diagnostic evidence, not a promotion threshold."
        ),
        "authority": _authority(),
    }

    if len(values) < MIN_SELECTION_BIAS_OBSERVATIONS:
        return {
            **base,
            "status": "INSUFFICIENT_WINDOWS",
            "minimum_observations": MIN_SELECTION_BIAS_OBSERVATIONS,
            "raw_sharpe_ratio": None,
            "expected_max_sharpe_ratio": None,
            "probabilistic_sharpe_ratio": None,
            "deflated_sharpe_ratio": None,
            "skewness": None,
            "kurtosis": None,
        }

    mean_value, std, skewness, kurtosis = _moments(values)
    if std <= _EPSILON:
        return {
            **base,
            "status": "ZERO_VARIANCE",
            "minimum_observations": MIN_SELECTION_BIAS_OBSERVATIONS,
            "mean_window_return_pct": _metric(mean_value),
            "window_return_std_pct": _metric(std),
            "raw_sharpe_ratio": None,
            "expected_max_sharpe_ratio": None,
            "probabilistic_sharpe_ratio": None,
            "deflated_sharpe_ratio": None,
            "skewness": _metric(skewness),
            "kurtosis": _metric(kurtosis),
        }

    sharpe = mean_value / std
    n = len(values)
    sharpe_variance = (
        1.0
        - skewness * sharpe
        + ((kurtosis - 1.0) / 4.0) * (sharpe ** 2)
    ) / (n - 1)
    sharpe_variance = max(sharpe_variance, _EPSILON)
    sharpe_std = sqrt(sharpe_variance)
    normal = NormalDist()

    probabilistic_sharpe = normal.cdf(sharpe / sharpe_std)

    expected_max_sharpe = 0.0
    if trials > 1:
        first_quantile = normal.inv_cdf(1.0 - (1.0 / trials))
        second_quantile = normal.inv_cdf(
            1.0 - (1.0 / (trials * e))
        )
        expected_max_sharpe = sharpe_std * (
            (1.0 - _EULER_GAMMA) * first_quantile
            + _EULER_GAMMA * second_quantile
        )

    deflated_sharpe = normal.cdf(
        (sharpe - expected_max_sharpe) / sharpe_std
    )

    return {
        **base,
        "status": "READY",
        "minimum_observations": MIN_SELECTION_BIAS_OBSERVATIONS,
        "mean_window_return_pct": _metric(mean_value),
        "window_return_std_pct": _metric(std),
        "raw_sharpe_ratio": _metric(sharpe),
        "expected_max_sharpe_ratio": _metric(expected_max_sharpe),
        "probabilistic_sharpe_ratio": _metric(probabilistic_sharpe),
        "deflated_sharpe_ratio": _metric(deflated_sharpe),
        "skewness": _metric(skewness),
        "kurtosis": _metric(kurtosis),
    }


def build_walk_forward_selection_bias_evidence(
    results: list[dict[str, Any]],
    *,
    trial_count: int = 1,
) -> dict[str, Any]:
    returns: list[float] = []
    for item in results:
        strategy = (
            item.get("strategy")
            if isinstance(item.get("strategy"), dict)
            else {}
        )
        value = strategy.get("return_pct")
        if value is None:
            continue
        try:
            returns.append(float(value))
        except (TypeError, ValueError):
            continue

    return build_selection_bias_evidence(
        window_returns_pct=returns,
        trial_count=trial_count,
    )


__all__ = [
    "DEFLATED_SHARPE_METHOD",
    "MIN_SELECTION_BIAS_OBSERVATIONS",
    "SELECTION_BIAS_EVIDENCE_VERSION",
    "build_selection_bias_evidence",
    "build_walk_forward_selection_bias_evidence",
]
