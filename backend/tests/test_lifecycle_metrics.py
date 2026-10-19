from decimal import Decimal

from app.services.lifecycle_metrics import (
    LIFECYCLE_METRIC_VERSION,
    compute_lifecycle_r_evidence,
)


def _outcome():
    return {
        "id": "11111111-1111-4111-8111-111111111111",
        "closing_trade_id": "22222222-2222-4222-8222-222222222222",
        "entry_trade_ids": [
            "33333333-3333-4333-8333-333333333333",
            "44444444-4444-4444-8444-444444444444",
        ],
        "net_trade_pnl_usd": Decimal("10"),
        "economic_pnl_after_entry_ai_cost_usd": Decimal("-90"),
        "ai_cost_scope": "entry_cycles_only",
    }


def _tranches():
    return [
        {
            "trade_id": "33333333-3333-4333-8333-333333333333",
            "decision_id": "55555555-5555-4555-8555-555555555555",
            "quantity": Decimal("0.5"),
            "average_price": Decimal("100"),
            "risk_approved": True,
            "risk_approved_action": "buy",
            "stop_loss_price_usd": Decimal("95"),
        },
        {
            "trade_id": "44444444-4444-4444-8444-444444444444",
            "decision_id": "66666666-6666-4666-8666-666666666666",
            "quantity": Decimal("0.25"),
            "average_price": Decimal("110"),
            "risk_approved": True,
            "risk_approved_action": "buy",
            "stop_loss_price_usd": Decimal("100"),
        },
    ]


def test_lifecycle_r_uses_actual_fill_and_stop_for_each_tranche() -> None:
    evidence = compute_lifecycle_r_evidence(
        outcome=_outcome(),
        entry_tranches=_tranches(),
    )

    assert evidence["lifecycle_evidence_reliable"] is True
    assert (
        evidence["lifecycle_metric_version"]
        == LIFECYCLE_METRIC_VERSION
    )
    assert Decimal(
        evidence["lifecycle_planned_risk_usd"]
    ) == Decimal("5")
    assert Decimal(evidence["lifecycle_pnl_usd"]) == Decimal("10")
    assert Decimal(evidence["lifecycle_r"]) == Decimal("2")
    assert (
        len(
            evidence["lifecycle_evidence_snapshot"][
                "entry_tranches"
            ]
        )
        == 2
    )


def test_lifecycle_r_excludes_ai_cost_from_pnl() -> None:
    outcome = _outcome()
    outcome["economic_pnl_after_entry_ai_cost_usd"] = Decimal("-999")
    evidence = compute_lifecycle_r_evidence(
        outcome=outcome, entry_tranches=_tranches()
    )
    assert evidence["lifecycle_evidence_reliable"] is True
    assert Decimal(evidence["lifecycle_pnl_usd"]) == Decimal("10")
    assert Decimal(evidence["lifecycle_r"]) == Decimal("2")


def test_lifecycle_r_blocks_when_one_entry_fill_is_missing() -> None:
    evidence = compute_lifecycle_r_evidence(
        outcome=_outcome(),
        entry_tranches=_tranches()[:1],
    )

    assert evidence["lifecycle_evidence_reliable"] is False
    assert (
        evidence["lifecycle_evidence_block_reason"]
        == "MISSING_ENTRY_FILL"
    )
    assert evidence["lifecycle_r"] is None


def test_lifecycle_r_blocks_when_risk_stop_is_missing() -> None:
    tranches = _tranches()
    tranches[1]["stop_loss_price_usd"] = None

    evidence = compute_lifecycle_r_evidence(
        outcome=_outcome(),
        entry_tranches=tranches,
    )

    assert evidence["lifecycle_evidence_reliable"] is False
    assert (
        evidence["lifecycle_evidence_block_reason"]
        == "MISSING_RISK_STOP"
    )


def test_lifecycle_r_blocks_invalid_long_risk_distance() -> None:
    tranches = _tranches()
    tranches[0]["stop_loss_price_usd"] = Decimal("101")

    evidence = compute_lifecycle_r_evidence(
        outcome=_outcome(),
        entry_tranches=tranches,
    )

    assert evidence["lifecycle_evidence_reliable"] is False
    assert (
        evidence["lifecycle_evidence_block_reason"]
        == "INVALID_ENTRY_RISK_DISTANCE"
    )


def test_lifecycle_r_requires_approved_buy_risk_evaluation() -> None:
    tranches = _tranches()
    tranches[0]["risk_approved"] = False

    evidence = compute_lifecycle_r_evidence(
        outcome=_outcome(),
        entry_tranches=tranches,
    )

    assert evidence["lifecycle_evidence_reliable"] is False
    assert (
        evidence["lifecycle_evidence_block_reason"]
        == "UNTRUSTWORTHY_RISK_EVALUATION"
    )
