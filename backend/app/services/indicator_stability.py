from __future__ import annotations

from typing import Any

from app.services.quant import (
    compute_quant_snapshot_from_prepared_frame,
    prepare_quant_frame,
)


INDICATOR_STABILITY_VERSION = "indicator-stability-v1"
HISTORY_LENGTHS = (60, 120, 250, 500, 1000)

_INDICATORS = {
    "rsi_14": {
        "min_history": 60,
        "scale": "points",
        "warning": 0.25,
        "fail": 1.00,
    },
    "ema_200": {
        "min_history": 250,
        "scale": "price_pct",
        "warning": 0.10,
        "fail": 0.50,
    },
    "ema_200_distance_pct": {
        "min_history": 250,
        "scale": "points",
        "warning": 0.10,
        "fail": 0.50,
    },
    "macd": {
        "min_history": 60,
        "scale": "price_pct",
        "warning": 0.05,
        "fail": 0.25,
    },
    "macd_signal": {
        "min_history": 60,
        "scale": "price_pct",
        "warning": 0.05,
        "fail": 0.25,
    },
    "macd_histogram": {
        "min_history": 60,
        "scale": "price_pct",
        "warning": 0.05,
        "fail": 0.25,
    },
    "atr_14": {
        "min_history": 60,
        "scale": "price_pct",
        "warning": 0.05,
        "fail": 0.25,
    },
}


def _drift(
    *,
    indicator: str,
    value: float,
    baseline: float,
    close_price: float,
) -> float:
    spec = _INDICATORS[indicator]
    absolute = abs(value - baseline)
    if spec["scale"] == "price_pct":
        denominator = max(abs(close_price), 1e-12)
        return absolute / denominator * 100.0
    return absolute


def analyze_indicator_stability(
    *,
    candles: list[dict[str, Any]],
    exchange: str,
    symbol: str,
    interval_minutes: int,
    history_lengths: tuple[int, ...] = HISTORY_LENGTHS,
) -> dict[str, Any]:
    frame = prepare_quant_frame(candles)
    available = len(frame)
    lengths = sorted(
        {
            int(length)
            for length in history_lengths
            if int(length) >= 40 and int(length) <= available
        }
    )
    if len(lengths) < 2:
        return {
            "version": INDICATOR_STABILITY_VERSION,
            "status": "INSUFFICIENT_HISTORY",
            "symbol": symbol,
            "interval_minutes": interval_minutes,
            "available_candles": available,
            "history_lengths": lengths,
            "indicators": [],
            "authority": {
                "observational_only": True,
                "execution_authority": False,
            },
        }

    snapshots: dict[int, dict[str, Any]] = {}
    for length in lengths:
        snapshots[length] = compute_quant_snapshot_from_prepared_frame(
            frame=frame.tail(length),
            order_book_imbalance=0.0,
            exchange=exchange,
            symbol=symbol,
            interval_minutes=interval_minutes,
            min_candles=40,
            include_market_structure=False,
            include_price_action=False,
        )

    baseline_length = lengths[-1]
    baseline = snapshots[baseline_length]
    close_price = float(baseline["close_price"])
    indicator_rows: list[dict[str, Any]] = []
    overall = "PASS"

    for indicator, spec in _INDICATORS.items():
        comparable = [
            length
            for length in lengths
            if length >= int(spec["min_history"])
        ]
        if len(comparable) < 2:
            continue

        baseline_value = float(baseline[indicator])
        drifts = [
            {
                "history_candles": length,
                "value": float(snapshots[length][indicator]),
                "drift": _drift(
                    indicator=indicator,
                    value=float(snapshots[length][indicator]),
                    baseline=baseline_value,
                    close_price=close_price,
                ),
            }
            for length in comparable
        ]
        max_drift = max(item["drift"] for item in drifts)
        if max_drift >= float(spec["fail"]):
            status = "FAIL"
            overall = "FAIL"
        elif max_drift >= float(spec["warning"]):
            status = "WARNING"
            if overall == "PASS":
                overall = "WARNING"
        else:
            status = "PASS"

        indicator_rows.append(
            {
                "indicator": indicator,
                "status": status,
                "scale": spec["scale"],
                "max_drift": max_drift,
                "warning_threshold": spec["warning"],
                "fail_threshold": spec["fail"],
                "baseline_history_candles": baseline_length,
                "samples": drifts,
            }
        )

    return {
        "version": INDICATOR_STABILITY_VERSION,
        "status": overall,
        "symbol": symbol,
        "interval_minutes": interval_minutes,
        "available_candles": available,
        "history_lengths": lengths,
        "baseline_history_candles": baseline_length,
        "source_candle_open_time": baseline["source_candle_open_time"],
        "indicators": indicator_rows,
        "authority": {
            "observational_only": True,
            "execution_authority": False,
        },
    }


__all__ = [
    "HISTORY_LENGTHS",
    "INDICATOR_STABILITY_VERSION",
    "analyze_indicator_stability",
]
