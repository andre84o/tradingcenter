from __future__ import annotations

from decimal import Decimal
from typing import Any


CORRELATED_EXPOSURE_VERSION = "correlated-exposure-context-v1"
DEFAULT_CORRELATION_THRESHOLD = Decimal("0.70")
DEFAULT_MIN_OVERLAP = 12


def _d(value: Any) -> Decimal | None:
    try:
        if value is None:
            return None
        return Decimal(str(value))
    except Exception:
        return None


def _metric(value: Decimal | None) -> str | None:
    return None if value is None else str(value.quantize(Decimal("0.00000001")))


def _returns_by_time(rows: list[dict[str, Any]]) -> dict[str, Decimal]:
    normalized: list[tuple[str, Decimal]] = []
    for row in rows:
        close = _d(row.get("close"))
        when = row.get("open_time")
        if close is None or close <= 0 or when is None:
            continue
        key = when.isoformat() if hasattr(when, "isoformat") else str(when)
        normalized.append((key, close))
    normalized.sort(key=lambda item: item[0])

    result: dict[str, Decimal] = {}
    previous: Decimal | None = None
    for when, close in normalized:
        if previous is not None and previous > 0:
            result[when] = (close / previous) - Decimal("1")
        previous = close
    return result


def _pearson(
    left: list[Decimal],
    right: list[Decimal],
) -> Decimal | None:
    if len(left) != len(right) or len(left) < 3:
        return None
    n = Decimal(len(left))
    mean_left = sum(left, Decimal("0")) / n
    mean_right = sum(right, Decimal("0")) / n
    numerator = sum(
        (a - mean_left) * (b - mean_right)
        for a, b in zip(left, right)
    )
    left_ss = sum(
        (value - mean_left) ** 2
        for value in left
    )
    right_ss = sum(
        (value - mean_right) ** 2
        for value in right
    )
    if left_ss <= 0 or right_ss <= 0:
        return None
    return numerator / (left_ss * right_ss).sqrt()


def build_correlated_exposure_context(
    *,
    exposures_by_symbol: dict[str, Decimal],
    price_series_by_symbol: dict[str, list[dict[str, Any]]],
    correlation_threshold: Decimal = DEFAULT_CORRELATION_THRESHOLD,
    min_overlap: int = DEFAULT_MIN_OVERLAP,
) -> dict[str, Any]:
    exposures = {
        str(symbol): abs(Decimal(str(value)))
        for symbol, value in exposures_by_symbol.items()
        if Decimal(str(value)) != 0
    }
    symbols = sorted(exposures)
    raw_total = sum(exposures.values(), Decimal("0"))
    authority = {
        "observational_only": True,
        "risk_guard_effect": False,
        "sizing_effect": False,
        "paper_mutation": False,
        "live_execution": False,
    }
    if len(symbols) < 2:
        return {
            "version": CORRELATED_EXPOSURE_VERSION,
            "status": "INSUFFICIENT_SYMBOLS",
            "raw_total_exposure_usd": _metric(raw_total),
            "pairwise_correlations": [],
            "largest_correlated_cluster": symbols,
            "largest_correlated_cluster_exposure_usd": _metric(raw_total),
            "correlation_weighted_overlap_usd": "0.00000000",
            "effective_correlated_exposure_usd": _metric(raw_total),
            "authority": authority,
        }

    returns = {
        symbol: _returns_by_time(price_series_by_symbol.get(symbol, []))
        for symbol in symbols
    }
    pairs: list[dict[str, Any]] = []
    weighted_overlap = Decimal("0")
    edges: list[tuple[str, str]] = []

    for index, left_symbol in enumerate(symbols):
        for right_symbol in symbols[index + 1:]:
            left_map = returns[left_symbol]
            right_map = returns[right_symbol]
            common = sorted(set(left_map) & set(right_map))
            if len(common) < min_overlap:
                correlation = None
            else:
                correlation = _pearson(
                    [left_map[key] for key in common],
                    [right_map[key] for key in common],
                )
            pairs.append(
                {
                    "left_symbol": left_symbol,
                    "right_symbol": right_symbol,
                    "overlap_count": len(common),
                    "correlation": _metric(correlation),
                }
            )
            if correlation is not None and correlation > 0:
                weighted_overlap += (
                    correlation
                    * min(
                        exposures[left_symbol],
                        exposures[right_symbol],
                    )
                )
            if (
                correlation is not None
                and correlation >= correlation_threshold
            ):
                edges.append((left_symbol, right_symbol))

    parent = {symbol: symbol for symbol in symbols}

    def find(symbol: str) -> str:
        while parent[symbol] != symbol:
            parent[symbol] = parent[parent[symbol]]
            symbol = parent[symbol]
        return symbol

    def union(left: str, right: str) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    for left_symbol, right_symbol in edges:
        union(left_symbol, right_symbol)

    clusters: dict[str, list[str]] = {}
    for symbol in symbols:
        clusters.setdefault(find(symbol), []).append(symbol)
    cluster_rows = [
        {
            "symbols": sorted(members),
            "exposure_usd": sum(
                (exposures[symbol] for symbol in members),
                Decimal("0"),
            ),
        }
        for members in clusters.values()
    ]
    largest = max(
        cluster_rows,
        key=lambda row: (row["exposure_usd"], row["symbols"]),
    )
    valid_pair_count = sum(
        1 for row in pairs
        if row["correlation"] is not None
    )

    return {
        "version": CORRELATED_EXPOSURE_VERSION,
        "status": "READY" if valid_pair_count else "INSUFFICIENT_DATA",
        "correlation_threshold": _metric(correlation_threshold),
        "min_overlap": min_overlap,
        "raw_total_exposure_usd": _metric(raw_total),
        "pairwise_correlations": pairs,
        "valid_pair_count": valid_pair_count,
        "largest_correlated_cluster": largest["symbols"],
        "largest_correlated_cluster_exposure_usd": _metric(
            largest["exposure_usd"]
        ),
        "correlation_weighted_overlap_usd": _metric(weighted_overlap),
        "effective_correlated_exposure_usd": _metric(
            raw_total + weighted_overlap
        ),
        "authority": authority,
    }


__all__ = [
    "CORRELATED_EXPOSURE_VERSION",
    "DEFAULT_CORRELATION_THRESHOLD",
    "DEFAULT_MIN_OVERLAP",
    "build_correlated_exposure_context",
]
