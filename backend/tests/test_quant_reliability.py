from decimal import Decimal

import pytest

from app.services.quant_reliability import (
    QUANT_RELIABILITY_SQL,
    normalize_quant_reliability,
)


def test_quant_reliability_counts_first_retries_and_fallbacks():
    item = normalize_quant_reliability({
        "first_calls": 90,
        "retry_calls": 66,
        "saved_provider_outputs": 88,
        "invalid_output_fallbacks": 2,
        "estimated_cost_usd": Decimal("0.46135"),
    })
    assert item["available"] is True
    assert item["period"] == "utc_day"
    assert item["retry_calls"] == 66
    assert item["invalid_output_fallbacks"] == 2
    assert item["estimated_cost_usd"] == "0.46135"
    assert item["billing_reconciled"] is False
    assert item["execution_authority"] is False


@pytest.mark.parametrize("change", [
    {"retry_calls": 91},
    {"first_calls": -1},
    {"first_calls": 89},
    {"saved_provider_outputs": 90},
    {"invalid_output_fallbacks": True},
])
def test_quant_reliability_cannot_misrepresent_inconsistent_counts(change):
    row = {
        "first_calls": 90,
        "retry_calls": 66,
        "saved_provider_outputs": 88,
        "invalid_output_fallbacks": 2,
    }
    row.update(change)
    with pytest.raises(ValueError):
        normalize_quant_reliability(row)


def test_quant_telemetry_only_reads_utc_day_existing_ledgers():
    lowered = QUANT_RELIABILITY_SQL.lower()
    assert "from public.ai_usage" in lowered
    assert "from public.intelligence_outputs" in lowered
    assert "time zone 'utc'" in lowered
    assert "insert into" not in lowered
    assert "delete from" not in lowered
    assert "update public" not in lowered
