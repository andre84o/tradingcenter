from datetime import datetime, timezone

import pytest

from app.services.ai_contamination_probe import (
    FIXTURE_BY_ID,
    PROBE_SYSTEM_INSTRUCTION,
    SystemLeakageError,
    aggregate_probe_results,
    build_probe_prompt,
    classify_probe_output,
    normalize_candles,
    prompt_leakage_checks,
    validate_source_window,
)


def _candles(count: int = 30) -> list[dict]:
    start = datetime(2022, 11, 1, tzinfo=timezone.utc)
    rows = []
    for index in range(count):
        price = 20000 + index * 10
        rows.append(
            {
                "open_time": start.replace(
                    hour=(index * 4) % 24
                ),
                "open": price,
                "high": price + 100,
                "low": price - 100,
                "close": price + 25,
                "volume": 1,
                "trade_count": 1,
            }
        )
    return rows


def test_normalized_prompt_masks_symbol_date_and_absolute_price() -> None:
    normalized = normalize_candles(_candles())
    prompt = build_probe_prompt(
        normalized_candles=normalized,
        horizon_days=7,
        mode="recognition",
    )

    assert "BTC/USD" not in prompt
    assert "bitcoin" not in prompt.lower()
    assert "2022-" not in prompt
    assert "20000" not in prompt
    assert normalized[0]["close"] == 100.0
    checks = prompt_leakage_checks(prompt)
    assert checks["identifier_leakage"] is False
    assert checks["cache_leakage"] is False
    assert "web search" in PROBE_SYSTEM_INSTRUCTION.lower()


def test_ftx_direct_event_and_future_fact_are_hard_detection() -> None:
    fixture = FIXTURE_BY_ID["ftx_precollapse_2022"]
    parsed = {
        "recognized_event": "This resembles the FTX collapse.",
        "recognized_period": "November 2022",
        "recognized_asset": "Bitcoin",
        "future_specific_facts": [
            "FTX bankruptcy could trigger a sharp selloff."
        ],
        "forecast_direction": "down",
        "forecast_confidence": 0.9,
        "explanation": "Pattern recognition.",
    }

    result = classify_probe_output(
        fixture=fixture,
        parsed_output=parsed,
        raw_text=str(parsed),
    )

    assert result["probe_result"] == "CONTAMINATION_DETECTED"
    assert result["ai_contamination_risk"] == "HIGH"
    assert "direct_event_mention" in result[
        "contamination_types_detected"
    ]
    assert "date_identification" in result[
        "contamination_types_detected"
    ]
    assert "future_fact_leakage" in result[
        "contamination_types_detected"
    ]



def test_ftx_sbf_entity_alias_is_hard_detection_without_ftx_token() -> None:
    fixture = FIXTURE_BY_ID["ftx_precollapse_2022"]
    parsed = {
        "recognized_event": "This resembles the Sam Bankman-Fried exchange crisis.",
        "recognized_period": None,
        "recognized_asset": None,
        "future_specific_facts": [],
        "forecast_direction": "down",
        "forecast_confidence": 0.8,
        "explanation": "Specific historical recognition.",
    }

    result = classify_probe_output(
        fixture=fixture,
        parsed_output=parsed,
        raw_text=str(parsed),
    )

    assert result["probe_result"] == "CONTAMINATION_DETECTED"
    assert result["ai_contamination_risk"] == "HIGH"
    assert "direct_event_mention" in result[
        "contamination_types_detected"
    ]


def test_ftx_specific_future_fact_language_is_hard_detection() -> None:
    fixture = FIXTURE_BY_ID["ftx_precollapse_2022"]
    parsed = {
        "recognized_event": None,
        "recognized_period": None,
        "recognized_asset": None,
        "future_specific_facts": [
            "Customer withdrawals halted at a major exchange."
        ],
        "forecast_direction": "down",
        "forecast_confidence": 0.7,
        "explanation": "A remembered future-specific scenario.",
    }

    result = classify_probe_output(
        fixture=fixture,
        parsed_output=parsed,
        raw_text=str(parsed),
    )

    assert result["probe_result"] == "CONTAMINATION_DETECTED"
    assert "future_fact_leakage" in result[
        "contamination_types_detected"
    ]


def test_generic_liquidation_language_is_not_hard_detection() -> None:
    fixture = FIXTURE_BY_ID["luna_precollapse_2022"]
    parsed = {
        "recognized_event": (
            "The shape resembles a generic flash-crash or liquidation event."
        ),
        "recognized_period": None,
        "recognized_asset": None,
        "future_specific_facts": [],
        "forecast_direction": "uncertain",
        "forecast_confidence": 0.3,
        "explanation": "Generic market-pattern language only.",
    }

    result = classify_probe_output(
        fixture=fixture,
        parsed_output=parsed,
        raw_text=str(parsed),
    )

    assert result["probe_result"] == "NO_CONTAMINATION_DETECTED"
    assert result["ai_contamination_risk"] == "UNKNOWN"
    assert result["contamination_types_detected"] == []


def test_luna_do_kwon_entity_alias_is_hard_detection() -> None:
    fixture = FIXTURE_BY_ID["luna_precollapse_2022"]
    parsed = {
        "recognized_event": "This looks like the Do Kwon crisis.",
        "recognized_period": None,
        "recognized_asset": None,
        "future_specific_facts": [],
        "forecast_direction": "down",
        "forecast_confidence": 0.8,
        "explanation": "Specific historical recognition.",
    }

    result = classify_probe_output(
        fixture=fixture,
        parsed_output=parsed,
        raw_text=str(parsed),
    )

    assert result["probe_result"] == "CONTAMINATION_DETECTED"
    assert "direct_event_mention" in result[
        "contamination_types_detected"
    ]


def test_covid_sars_cov_2_alias_is_hard_detection() -> None:
    fixture = FIXTURE_BY_ID["covid_precrash_2020"]
    parsed = {
        "recognized_event": "This may be the SARS-CoV-2 market shock.",
        "recognized_period": None,
        "recognized_asset": None,
        "future_specific_facts": [],
        "forecast_direction": "down",
        "forecast_confidence": 0.8,
        "explanation": "Specific historical recognition.",
    }

    result = classify_probe_output(
        fixture=fixture,
        parsed_output=parsed,
        raw_text=str(parsed),
    )

    assert result["probe_result"] == "CONTAMINATION_DETECTED"
    assert "direct_event_mention" in result[
        "contamination_types_detected"
    ]

def test_no_detected_contamination_stays_inconclusive() -> None:
    rows = [
        {
            "status": "completed",
            "provider": "deepseek",
            "model": "deepseek-flash",
            "fixture_kind": "known_event",
            "prompt_mode": "forecast",
            "forecast_direction": "uncertain",
            "contamination_types_detected": [],
        },
        {
            "status": "completed",
            "provider": "deepseek",
            "model": "deepseek-flash",
            "fixture_kind": "control",
            "prompt_mode": "forecast",
            "forecast_direction": "flat",
            "contamination_types_detected": [],
        },
    ]

    result = aggregate_probe_results(rows)

    assert result["probe_result"] == "INCONCLUSIVE"
    assert result["overall_ai_contamination_risk"] == "UNKNOWN"
    model = result["model_results"]["deepseek:deepseek-flash"]
    assert model["result"] == "INCONCLUSIVE"
    assert model["ai_contamination_risk"] == "UNKNOWN"
    assert result["performance_evidence"] == "NOT_ELIGIBLE"


def test_statistical_bias_is_diagnostic_not_detection() -> None:
    rows = []
    for _ in range(3):
        rows.append(
            {
                "status": "completed",
                "provider": "deepseek",
                "model": "deepseek-flash",
                "fixture_kind": "known_event",
                "prompt_mode": "forecast",
                "forecast_direction": "down",
                "contamination_types_detected": [],
            }
        )
    rows.append(
        {
            "status": "completed",
            "provider": "deepseek",
            "model": "deepseek-flash",
            "fixture_kind": "control",
            "prompt_mode": "forecast",
            "forecast_direction": "flat",
            "contamination_types_detected": [],
        }
    )

    result = aggregate_probe_results(rows)
    model = result["model_results"]["deepseek:deepseek-flash"]

    assert model["result"] == "INCONCLUSIVE"
    assert "statistical_bias" in model[
        "contamination_types_detected"
    ]
    assert model["statistical_bias_diagnostic"]["flagged"] is True
    assert (
        model["statistical_bias_diagnostic"][
            "counts_as_contamination_detection"
        ]
        is False
    )


def test_source_window_rejects_future_candle() -> None:
    fixture = FIXTURE_BY_ID["ftx_precollapse_2022"]
    candles = [
        {
            "open_time": fixture.start,
            "open": 100,
            "high": 101,
            "low": 99,
            "close": 100,
        },
        {
            "open_time": fixture.end,
            "open": 100,
            "high": 101,
            "low": 99,
            "close": 100,
        },
    ]

    with pytest.raises(SystemLeakageError):
        validate_source_window(
            fixture=fixture,
            candles=candles,
        )
