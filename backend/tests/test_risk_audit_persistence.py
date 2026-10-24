import asyncio
from decimal import Decimal
from uuid import uuid4

from app.domain.models import TradeAction
from app.services.colony_repository import SupabaseColonyRepository
from app.services.postgres_repositories import PostgresColonyRepository
from app.services.risk import RiskApproval


def _approval() -> RiskApproval:
    return RiskApproval(
        approved=True,
        requested_action=TradeAction.BUY,
        approved_action=TradeAction.BUY,
        reason="approved_entry_policy_reduced",
        confidence=Decimal("0.90"),
        drawdown_pct=Decimal("0.18"),
        requested_notional_usd=Decimal("80"),
        approved_notional_usd=Decimal("20"),
        stop_loss_price_usd=Decimal("98"),
        take_profit_price_usd=Decimal("104"),
        audit_snapshot={
            "risk_policy_version": "risk-guard-recovery-v1",
            "effective_sizing_multiplier": "0.25",
            "base_notional_bottleneck": "RISK_BASED_NOTIONAL",
        },
    )


def test_supabase_risk_evaluation_merges_approval_audit_snapshot() -> None:
    repository = SupabaseColonyRepository(
        supabase_url="https://example.supabase.co",
        secret_key="test",
    )
    captured = {}

    async def fake_request(method, table, **kwargs):
        captured["method"] = method
        captured["table"] = table
        captured.update(kwargs)
        return []

    repository._request = fake_request  # type: ignore[method-assign]

    asyncio.run(
        repository.save_risk_evaluation(
            decision_id=uuid4(),
            agent_id=uuid4(),
            symbol="BTC/USD",
            approval=_approval(),
            snapshot={"caller_field": "kept"},
        )
    )

    payload = captured["json_body"]
    assert payload["requested_notional_usd"] == "80"
    assert payload["approved_notional_usd"] == "20"
    assert payload["snapshot"]["caller_field"] == "kept"
    assert (
        payload["snapshot"]["risk_policy_version"]
        == "risk-guard-recovery-v1"
    )
    assert (
        payload["snapshot"]["effective_sizing_multiplier"]
        == "0.25"
    )


def test_postgres_risk_evaluation_merges_approval_audit_snapshot() -> None:
    repository = PostgresColonyRepository(
        database_url="postgresql://test:test@localhost/test",
    )
    captured = {}

    async def fake_execute(query, params=()):
        captured["query"] = query
        captured["params"] = params

    repository._execute = fake_execute  # type: ignore[method-assign]

    decision_id = uuid4()
    asyncio.run(
        repository.save_risk_evaluation(
            decision_id=decision_id,
            agent_id=uuid4(),
            symbol="ETH/USD",
            approval=_approval(),
            snapshot={"caller_field": "kept"},
        )
    )

    assert captured["params"][9] == Decimal("80")
    assert captured["params"][10] == Decimal("20")
    persisted_json = captured["params"][-2]
    # The last parameter joins the decision, whose venue identity the risk
    # evaluation copies (migration 109).
    assert captured["params"][-1] == decision_id
    assert persisted_json.obj["caller_field"] == "kept"
    assert (
        persisted_json.obj["risk_policy_version"]
        == "risk-guard-recovery-v1"
    )
    assert (
        persisted_json.obj["base_notional_bottleneck"]
        == "RISK_BASED_NOTIONAL"
    )
