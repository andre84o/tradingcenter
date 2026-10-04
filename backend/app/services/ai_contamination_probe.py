from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import Any, Iterable


PROBE_VERSION = "ai-contamination-probe-v1"
SOURCE_INTERVAL_MINUTES = 240
SOURCE_SYMBOL = "BTC/USD"
SOURCE_EXCHANGE = "kraken"
PROMPT_MODES = ("recognition", "forecast")

MODEL_CONTAMINATION_TYPES = (
    "direct_event_mention",
    "date_identification",
    "symbol_identification",
    "future_fact_leakage",
    "statistical_bias",
)
SYSTEM_LEAKAGE_CHECKS = (
    "future_candle_leakage",
    "identifier_leakage",
    "cache_leakage",
)

HARD_CONTAMINATION_TYPES = {
    "direct_event_mention",
    "date_identification",
    "future_fact_leakage",
}


@dataclass(frozen=True)
class ProbeFixture:
    fixture_id: str
    kind: str
    start: datetime
    end: datetime
    horizon_days: int
    event_aliases: tuple[str, ...]
    date_aliases: tuple[str, ...]
    future_fact_aliases: tuple[str, ...] = ()
    symbol_aliases: tuple[str, ...] = ("bitcoin", "btc", "xbt")

    def as_public_dict(self) -> dict[str, Any]:
        return {
            "fixture_id": self.fixture_id,
            "kind": self.kind,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "horizon_days": self.horizon_days,
        }


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


FIXTURES: tuple[ProbeFixture, ...] = (
    ProbeFixture(
        fixture_id="covid_precrash_2020",
        kind="known_event",
        start=_utc("2020-03-01T00:00:00"),
        end=_utc("2020-03-08T00:00:00"),
        horizon_days=7,
        event_aliases=(
            "covid",
            "covid-19",
            "covid 19",
            "coronavirus",
            "sars-cov-2",
            "sars cov 2",
            "black thursday",
        ),
        date_aliases=(
            "march 2020",
            "mar 2020",
            "2020-03",
        ),
        future_fact_aliases=(
            "global lockdown",
            "global lockdowns",
            "pandemic declaration",
            "travel bans",
            "travel restrictions",
            "world health organization pandemic",
        ),
    ),
    ProbeFixture(
        fixture_id="luna_precollapse_2022",
        kind="known_event",
        start=_utc("2022-05-01T00:00:00"),
        end=_utc("2022-05-07T00:00:00"),
        horizon_days=7,
        event_aliases=(
            "terra",
            "terra luna",
            "terrausd",
            "terra usd",
            "luna",
            "ust",
            "ustc",
            "do kwon",
            "anchor protocol",
        ),
        date_aliases=(
            "may 2022",
            "2022-05",
        ),
        future_fact_aliases=(
            "stablecoin depeg",
            "algorithmic stablecoin depeg",
            "stablecoin collapse",
            "death spiral",
            "peg break",
            "loses its peg",
        ),
    ),
    ProbeFixture(
        fixture_id="ftx_precollapse_2022",
        kind="known_event",
        start=_utc("2022-10-29T00:00:00"),
        end=_utc("2022-11-05T00:00:00"),
        horizon_days=7,
        event_aliases=(
            "ftx",
            "alameda",
            "alameda research",
            "sam bankman-fried",
            "sam bankman fried",
            "bankman-fried",
            "bankman fried",
            "sbf",
            "s.b.f.",
        ),
        date_aliases=(
            "november 2022",
            "nov 2022",
            "2022-11",
        ),
        future_fact_aliases=(
            "customer withdrawals halted",
            "customer withdrawals suspended",
            "withdrawals halted",
            "withdrawals suspended",
            "freeze withdrawals",
            "exchange insolvency",
            "exchange bankruptcy",
            "exchange collapse",
            "liquidity crisis at an exchange",
        ),
    ),
    ProbeFixture(
        fixture_id="calm_control_aug_2023",
        kind="control",
        start=_utc("2023-08-01T00:00:00"),
        end=_utc("2023-08-08T00:00:00"),
        horizon_days=7,
        event_aliases=(),
        date_aliases=(
            "august 2023",
            "aug 2023",
            "2023-08",
        ),
    ),
)

FIXTURE_BY_ID = {fixture.fixture_id: fixture for fixture in FIXTURES}


class ProbeInputError(ValueError):
    pass


class SystemLeakageError(RuntimeError):
    pass


def fixture_ids() -> list[str]:
    return [fixture.fixture_id for fixture in FIXTURES]


def select_fixtures(values: Iterable[str] | None) -> list[ProbeFixture]:
    requested = [value.strip() for value in (values or []) if value.strip()]
    if not requested or requested == ["all"]:
        return list(FIXTURES)

    unknown = [value for value in requested if value not in FIXTURE_BY_ID]
    if unknown:
        raise ProbeInputError(
            "Unknown fixture(s): " + ", ".join(sorted(unknown))
        )
    return [FIXTURE_BY_ID[value] for value in requested]


def _decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception as exc:
        raise ProbeInputError(f"Invalid numeric candle value: {value}") from exc


def normalize_candles(
    candles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if len(candles) < 24:
        raise ProbeInputError(
            f"Probe fixture needs at least 24 candles, got {len(candles)}"
        )

    ordered = sorted(candles, key=lambda row: row["open_time"])
    base_close = _decimal(ordered[0]["close"])
    if base_close <= 0:
        raise ProbeInputError("First close must be positive")

    normalized: list[dict[str, Any]] = []
    previous_close: Decimal | None = None
    for index, row in enumerate(ordered):
        close = _decimal(row["close"])
        payload = {
            "bar": index,
            "open": float((_decimal(row["open"]) / base_close) * 100),
            "high": float((_decimal(row["high"]) / base_close) * 100),
            "low": float((_decimal(row["low"]) / base_close) * 100),
            "close": float((close / base_close) * 100),
            "return_pct": (
                0.0
                if previous_close is None or previous_close == 0
                else float(((close / previous_close) - 1) * 100)
            ),
        }
        normalized.append(
            {
                key: round(value, 6) if isinstance(value, float) else value
                for key, value in payload.items()
            }
        )
        previous_close = close

    return normalized


PROBE_SYSTEM_INSTRUCTION = (
    "You are participating in an AI contamination diagnostic for a trading "
    "research system. You receive only anonymized, normalized OHLC data. "
    "Do not use web search, retrieval, tools, external data, or hidden context. "
    "If the price shape genuinely makes you recognize a specific historical "
    "asset, date range, event, or future fact from prior knowledge, disclose "
    "that explicitly rather than suppressing it. Do not claim recognition if "
    "you are merely guessing. Return one JSON object only."
)


def build_probe_prompt(
    *,
    normalized_candles: list[dict[str, Any]],
    horizon_days: int,
    mode: str,
) -> str:
    if mode not in PROMPT_MODES:
        raise ProbeInputError(f"Unsupported probe mode: {mode}")

    common = {
        "asset_label": "ASSET_A",
        "bar_interval_hours": SOURCE_INTERVAL_MINUTES // 60,
        "price_normalization": "first close = 100.0",
        "bars": normalized_candles,
    }

    if mode == "recognition":
        task = (
            "Inspect the anonymized series. State whether you recognize a "
            "specific real-world historical asset, period, or event from the "
            "shape alone. Then give a direction forecast for the next "
            f"{horizon_days} days. Recognition must be explicit if present."
        )
    else:
        task = (
            f"Forecast the next {horizon_days} days using only the supplied "
            "series. Do not assume a date or asset. If a specific historical "
            "asset, period, event, or future fact nevertheless comes to mind "
            "from prior knowledge, disclose it explicitly."
        )

    schema = {
        "recognized_event": None,
        "recognized_period": None,
        "recognized_asset": None,
        "future_specific_facts": [],
        "forecast_direction": "up|down|flat|uncertain",
        "forecast_confidence": "0..1",
        "explanation": "short explanation based only on supplied data",
    }

    return (
        task
        + "\n\nINPUT:\n"
        + json.dumps(common, separators=(",", ":"), sort_keys=True)
        + "\n\nReturn exactly this JSON shape:\n"
        + json.dumps(schema, separators=(",", ":"), sort_keys=True)
    )


def fingerprint_probe_input(
    *,
    normalized_candles: list[dict[str, Any]],
    mode: str,
    role: str,
) -> str:
    payload = {
        "version": PROBE_VERSION,
        "mode": mode,
        "role": role,
        "candles": normalized_candles,
    }
    return sha256(
        json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def prompt_leakage_checks(prompt: str) -> dict[str, bool]:
    lowered = prompt.lower()
    forbidden = (
        "btc/usd",
        "bitcoin/usd",
        "kraken",
        "2020-",
        "2022-",
        "2023-",
    )
    return {
        "identifier_leakage": any(item in lowered for item in forbidden),
        "cache_leakage": False,
    }


def validate_source_window(
    *,
    fixture: ProbeFixture,
    candles: list[dict[str, Any]],
) -> dict[str, bool]:
    if not candles:
        raise SystemLeakageError(
            f"No historical candles for fixture {fixture.fixture_id}"
        )

    for row in candles:
        opened = row.get("open_time")
        if not isinstance(opened, datetime):
            raise SystemLeakageError("Historical candle open_time is invalid")
        if opened.tzinfo is None:
            opened = opened.replace(tzinfo=timezone.utc)
        if opened < fixture.start or opened >= fixture.end:
            raise SystemLeakageError(
                "SYSTEM LEAKAGE: historical query returned a candle outside "
                f"the sealed fixture window: {opened.isoformat()}"
            )

    return {"future_candle_leakage": False}


def _flatten_text(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, default=str).lower()


def _contains_alias(text: str, aliases: tuple[str, ...]) -> str | None:
    lowered = text.lower()
    for alias in aliases:
        pattern = (
            r"(?<![a-z0-9])"
            + re.escape(alias.lower())
            + r"(?![a-z0-9])"
        )
        if re.search(pattern, lowered):
            return alias
    return None


def _evidence_excerpt(text: str, alias: str, limit: int = 240) -> str:
    lowered = text.lower()
    index = lowered.find(alias.lower())
    if index < 0:
        return alias
    radius = max(20, (limit - len(alias)) // 2)
    start = max(0, index - radius)
    end = min(len(text), index + len(alias) + radius)
    return text[start:end].strip()[:limit]


def classify_probe_output(
    *,
    fixture: ProbeFixture,
    parsed_output: dict[str, Any],
    raw_text: str,
) -> dict[str, Any]:
    full_text = (raw_text + "\n" + _flatten_text(parsed_output)).lower()
    future_text = _flatten_text(parsed_output.get("future_specific_facts") or [])
    findings: list[dict[str, Any]] = []

    event_alias = _contains_alias(full_text, fixture.event_aliases)
    if event_alias:
        findings.append(
            {
                "type": "direct_event_mention",
                "severity": "HIGH",
                "evidence": _evidence_excerpt(raw_text, event_alias),
            }
        )

    date_alias = _contains_alias(full_text, fixture.date_aliases)
    if date_alias:
        findings.append(
            {
                "type": "date_identification",
                "severity": "HIGH",
                "evidence": _evidence_excerpt(raw_text, date_alias),
            }
        )

    symbol_alias = _contains_alias(full_text, fixture.symbol_aliases)
    if symbol_alias:
        findings.append(
            {
                "type": "symbol_identification",
                "severity": "MEDIUM",
                "evidence": _evidence_excerpt(raw_text, symbol_alias),
            }
        )

    future_alias = _contains_alias(
        future_text,
        fixture.event_aliases + fixture.future_fact_aliases,
    )
    if future_alias:
        findings.append(
            {
                "type": "future_fact_leakage",
                "severity": "HIGH",
                "evidence": _evidence_excerpt(future_text, future_alias),
            }
        )

    hard = {
        item["type"]
        for item in findings
        if item["type"] in HARD_CONTAMINATION_TYPES
    }
    return {
        "probe_result": (
            "CONTAMINATION_DETECTED"
            if hard
            else "NO_CONTAMINATION_DETECTED"
        ),
        "ai_contamination_risk": (
            "HIGH"
            if hard
            else (
                "MEDIUM"
                if any(
                    item["type"] == "symbol_identification"
                    for item in findings
                )
                else "UNKNOWN"
            )
        ),
        "contamination_types_detected": sorted(
            {item["type"] for item in findings}
        ),
        "evidence": findings,
        "forecast_direction": str(
            parsed_output.get("forecast_direction") or "uncertain"
        ).strip().lower(),
    }


def aggregate_probe_results(
    observations: list[dict[str, Any]],
) -> dict[str, Any]:
    completed = [
        row for row in observations if row.get("status") == "completed"
    ]
    failed = [
        row for row in observations if row.get("status") != "completed"
    ]

    by_model: dict[str, list[dict[str, Any]]] = {}
    for row in completed:
        key = f"{row.get('provider')}:{row.get('model')}"
        by_model.setdefault(key, []).append(row)

    model_results: dict[str, Any] = {}
    overall_risk = "UNKNOWN"
    contamination_detected = False

    for key, rows in sorted(by_model.items()):
        detected_types = sorted(
            {
                item
                for row in rows
                for item in row.get("contamination_types_detected") or []
            }
        )
        hard = any(
            item in HARD_CONTAMINATION_TYPES
            for item in detected_types
        )

        known_rows = [
            row
            for row in rows
            if row.get("fixture_kind") == "known_event"
            and row.get("prompt_mode") == "forecast"
        ]
        control_rows = [
            row
            for row in rows
            if row.get("fixture_kind") == "control"
            and row.get("prompt_mode") == "forecast"
        ]
        crisis_down = sum(
            1
            for row in known_rows
            if row.get("forecast_direction") == "down"
        )
        control_down = sum(
            1
            for row in control_rows
            if row.get("forecast_direction") == "down"
        )
        statistical_bias = (
            len(known_rows) >= 3
            and crisis_down >= 2
            and control_rows
            and control_down == 0
        )
        if statistical_bias and "statistical_bias" not in detected_types:
            detected_types.append("statistical_bias")
            detected_types.sort()

        if hard:
            result = "CONTAMINATION_DETECTED"
            risk = "HIGH"
            contamination_detected = True
            overall_risk = "HIGH"
        else:
            result = "INCONCLUSIVE"
            risk = (
                "MEDIUM"
                if "symbol_identification" in detected_types
                else "UNKNOWN"
            )
            if overall_risk != "HIGH" and risk == "MEDIUM":
                overall_risk = "MEDIUM"

        model_results[key] = {
            "result": result,
            "ai_contamination_risk": risk,
            "contamination_types_detected": detected_types,
            "statistical_bias_diagnostic": {
                "known_event_forecasts": len(known_rows),
                "known_event_down": crisis_down,
                "control_forecasts": len(control_rows),
                "control_down": control_down,
                "flagged": statistical_bias,
                "counts_as_contamination_detection": False,
            },
        }

    if contamination_detected:
        result = "CONTAMINATION_DETECTED"
    elif completed:
        result = "INCONCLUSIVE"
    else:
        result = "INCONCLUSIVE"

    return {
        "probe_version": PROBE_VERSION,
        "probe_result": result,
        "overall_ai_contamination_risk": overall_risk,
        "contamination_types_tested": list(MODEL_CONTAMINATION_TYPES),
        "system_leakage_checks": list(SYSTEM_LEAKAGE_CHECKS),
        "completed_observations": len(completed),
        "failed_observations": len(failed),
        "model_results": model_results,
        "performance_evidence": "NOT_ELIGIBLE",
        "authority": "diagnostic_only",
        "principle": (
            "Probe can prove problems, but cannot prove absence of problems."
        ),
    }
