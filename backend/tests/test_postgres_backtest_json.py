import asyncio
import json
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from app.services import postgres_repositories
from app.services.postgres_repositories import (
    PostgresBacktestRepository,
)


def test_backtest_save_run_serializes_nested_decimal_json(
    monkeypatch,
) -> None:
    repository = PostgresBacktestRepository(
        database_url="postgresql://test.invalid/tradingcenter"
    )
    captured: dict[str, object] = {}

    def strict_json(value):
        # Reproduce the serializer boundary that previously raised:
        # "Object of type Decimal is not JSON serializable".
        json.dumps(value)
        captured["json_result"] = value
        return value

    async def fake_fetchone(query, params=()):
        captured["params"] = params
        return {
            "id": UUID(
                "11111111-1111-1111-1111-111111111111"
            )
        }

    monkeypatch.setattr(
        postgres_repositories,
        "_json",
        strict_json,
    )
    monkeypatch.setattr(
        repository,
        "_fetchone",
        fake_fetchone,
    )

    created_at = datetime(
        2026,
        10,
        6,
        14,
        43,
        tzinfo=timezone.utc,
    )
    audit_id = UUID(
        "22222222-2222-2222-2222-222222222222"
    )
    result = {
        "symbol": "BTC/USD",
        "interval_minutes": 15,
        "signal_source": (
            "historical_registered_research_rule_spec_v1"
        ),
        "candle_count": 120,
        "initial_capital_usd": Decimal("100"),
        "ending_net_equity_usd": Decimal("96.618319145"),
        "return_pct": Decimal("-3.381680855"),
        "max_drawdown_pct": Decimal("4.125"),
        "trade_count": 3,
        "wins": 1,
        "losses": 2,
        "exchange_fee_usd": Decimal("0.25"),
        "slippage_cost_usd": Decimal("0.10"),
        "ai_cost_usd": Decimal("0"),
        "score_diagnostics": {
            "positive_mean_return": Decimal("-3.381680855"),
            "nested": [
                Decimal("1.25"),
                {
                    "benchmark_delta": Decimal("-19.84296429"),
                    "created_at": created_at,
                    "audit_id": audit_id,
                },
            ],
        },
    }

    saved_id = asyncio.run(
        repository.save_run(
            agent_id=None,
            lineage="decimal-json-regression",
            result=result,
        )
    )

    assert saved_id == UUID(
        "11111111-1111-1111-1111-111111111111"
    )
    payload = captured["json_result"]
    assert isinstance(payload, dict)
    assert payload["initial_capital_usd"] == "100"
    assert payload["return_pct"] == "-3.381680855"
    assert payload["score_diagnostics"][
        "positive_mean_return"
    ] == "-3.381680855"
    assert payload["score_diagnostics"]["nested"][0] == "1.25"
    assert payload["score_diagnostics"]["nested"][1][
        "benchmark_delta"
    ] == "-19.84296429"
    assert payload["score_diagnostics"]["nested"][1][
        "created_at"
    ] == created_at.isoformat()
    assert payload["score_diagnostics"]["nested"][1][
        "audit_id"
    ] == str(audit_id)

    # JSON sanitization is for persistence only. The caller's
    # backtest result remains unchanged for subsequent validation logic.
    assert isinstance(result["return_pct"], Decimal)
    assert isinstance(
        result["score_diagnostics"]["positive_mean_return"],
        Decimal,
    )
