"""Operator path for validated manual candidates to Challenger.

Decision 2026-10-20: a validated manual candidate (trend-following v3) can
become a Challenger only by explicit operator approval, with
challenger-eligibility-v2 eligible and a symbol at Sharpe >= 0.5. Promotion
Gate then accepts the recorded substitute in place of a missing Evidence
Policy evaluation, and nothing else.
"""

import asyncio
import os
from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.config import Settings
from app.services.operator_manual_challenger import (
    OperatorManualChallengerError,
    PostgresOperatorManualChallengerService,
    manual_promotion_refusals,
    qualifying_symbols,
)
from app.services.promotion_gate import (
    _evidence_policy_substitute,
    evaluate_promotion_policy,
)
from app.services.research_validation import (
    CHALLENGER_ELIGIBILITY_V2,
    challenger_eligibility,
)
from tests.test_challenger_eligibility_v2 import _symbol, _trend_v3
from tests.test_paper_research_max_hold import _trend_v3_genome
from tests.test_promotion_gate_risk_adjusted import (
    _eligibility,
    _historical,
    _passing_metrics,
)

DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def _candidate(**overrides) -> dict:
    eligibility = _eligibility(_trend_v3())
    candidate = {
        "id": str(uuid4()),
        "origin_type": "manual",
        "status": "validated",
        "strategy_type": "research_rule_spec_v1",
        "lineage": "trend-following-1d",
        "genome": _trend_v3_genome(),
        "validation_summary": {
            "final_status": "validated",
            "challenger_eligibility_version": CHALLENGER_ELIGIBILITY_V2,
            "challenger_eligibility": eligibility,
            "per_symbol": _trend_v3(),
        },
    }
    candidate.update(overrides)
    return candidate


def test_validated_manual_trend_v3_may_take_the_path():
    candidate = _candidate()

    assert manual_promotion_refusals(candidate) == []
    symbols = qualifying_symbols(
        candidate["validation_summary"]["challenger_eligibility"]
    )
    assert set(symbols) == {"BTC/USD", "ETH/USD"}
    assert symbols["BTC/USD"].startswith("0.6498")


def test_rejected_candidate_is_refused():
    weak = deepcopy(_trend_v3())
    weak["BTC/USD"]["walk_forward"]["windows"][0]["strategy"]["return_pct"] = (
        "-12"
    )
    eligibility = _eligibility(weak)
    assert eligibility["eligible"] is False
    candidate = _candidate(
        status="rejected",
        validation_summary={
            "final_status": "rejected",
            "challenger_eligibility_version": CHALLENGER_ELIGIBILITY_V2,
            "challenger_eligibility": eligibility,
        },
    )

    refusals = manual_promotion_refusals(candidate)
    assert "status_rejected_not_validated" in refusals
    assert "challenger_eligibility_not_eligible" in refusals


def test_candidate_without_a_symbol_at_sharpe_0_5_is_refused():
    # Beats both benchmarks (raw path, so eligible) but every Sharpe < 0.5.
    volatile = ["12", "-9", "11", "-8", "10", "-7", "9", "-6"]
    per_symbol = {
        "BTC/USD": _symbol(
            volatile, trades=40, drawdown="9", bh_delta="0.5", sma_delta="0.4"
        )
    }
    eligibility = challenger_eligibility(
        per_symbol=per_symbol,
        settings=Settings(),
        version=CHALLENGER_ELIGIBILITY_V2,
    )
    assert eligibility["eligible"] is True
    candidate = _candidate(
        validation_summary={
            "final_status": "validated",
            "challenger_eligibility_version": CHALLENGER_ELIGIBILITY_V2,
            "challenger_eligibility": eligibility,
        }
    )

    assert qualifying_symbols(eligibility) == {}
    assert manual_promotion_refusals(candidate) == [
        "no_symbol_with_window_sharpe_gte_0_5"
    ]


def test_per_symbol_verdicts_count_only_validated_symbols():
    eligibility = {
        "symbol_mode": "per_symbol",
        "symbols": [
            {"symbol": "BTC/USD", "status": "validated", "window_sharpe": "0.65"},
            {"symbol": "ETH/USD", "status": "validated", "window_sharpe": "1.09"},
            {"symbol": "XRP/USD", "status": "rejected", "window_sharpe": "0.38"},
            {"symbol": "DOGE/USD", "status": "insufficient_data"},
        ],
    }

    assert qualifying_symbols(eligibility) == {
        "BTC/USD": "0.65",
        "ETH/USD": "1.09",
    }


def test_other_candidates_are_refused():
    assert "not_a_manual_candidate" in manual_promotion_refusals(
        _candidate(origin_type="research_source")
    )
    weighted = _candidate(
        strategy_type="weighted_signal_v1",
        genome={"strategy_type": "weighted_signal_v1", "lineage": "x"},
    )
    assert "only_research_rule_spec_v1_candidates" in (
        manual_promotion_refusals(weighted)
    )
    v1_summary = _candidate()
    v1_summary["validation_summary"]["challenger_eligibility_version"] = (
        "challenger-eligibility-v1"
    )
    v1_summary["validation_summary"]["challenger_eligibility"].pop("version")
    assert "challenger_eligibility_not_v2" in manual_promotion_refusals(
        v1_summary
    )
    incompatible = _candidate(
        genome={
            **_trend_v3_genome(),
            "research_exit_policy": {
                "policy_version": "profit-protection-trailing-v1",
                "activation_pct": 0.02,
                "trail_pct": 0.06,
            },
        }
    )
    assert any(
        reason.startswith("paper_incompatible:")
        for reason in manual_promotion_refusals(incompatible)
    )


# --- Promotion Gate: substitute only for a missing evaluation ---------------


PROVENANCE = {
    "evidence_policy_substitute": {
        "kind": "paper_shadow_and_promotion_gate",
        "policy_version": "operator-manual-challenger-v1",
        "applies_only_without_evaluation": True,
    },
    "operator_decision": {
        "operator_approved": True,
        "operator_id": "andre",
        "decided_at": "2026-10-20T18:00:00+00:00",
        "motivation": "Validated on BTC and ETH via the risk-adjusted path.",
    },
}


def _gate(evidence_policy, substitute):
    champion, challenger, comparison = _passing_metrics()
    return evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence=_historical(_eligibility(_trend_v3())),
        evidence_policy=evidence_policy,
        evidence_policy_substitute=substitute,
    )


def test_substitute_is_honoured_only_for_operator_manual_challengers():
    substitute = _evidence_policy_substitute(
        source_kind="manual", challenger_provenance=PROVENANCE
    )
    assert substitute["operator_id"] == "andre"
    assert _evidence_policy_substitute(
        source_kind="strategy_candidate", challenger_provenance=PROVENANCE
    ) is None
    unapproved = deepcopy(PROVENANCE)
    unapproved["operator_decision"]["operator_approved"] = False
    assert _evidence_policy_substitute(
        source_kind="manual", challenger_provenance=unapproved
    ) is None

    promoted = _gate({}, substitute)
    assert promoted["decision"] == "PROMOTED"
    assert promoted["reason_details"]["evidence_policy_substitute"][
        "operator_id"
    ] == "andre"
    assert "missing_evidence_policy" in _gate({}, None)["reason_codes"]


def test_an_existing_evaluation_always_wins_over_the_substitute():
    substitute = _evidence_policy_substitute(
        source_kind="manual", challenger_provenance=PROVENANCE
    )

    result = _gate({"status": "DATA_QUALITY_BLOCKED"}, substitute)
    assert result["decision"] == "DEFERRED"
    assert "data_quality_blocked" in result["reason_codes"]


def test_substitute_does_not_skip_historical_or_shadow_checks():
    substitute = _evidence_policy_substitute(
        source_kind="manual", challenger_provenance=PROVENANCE
    )
    champion, challenger, comparison = _passing_metrics()

    weak_shadow = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics={**challenger, "mean_action_quality_pct": "-0.1"},
        comparison_metrics=comparison,
        historical_evidence=_historical(_eligibility(_trend_v3())),
        evidence_policy={},
        evidence_policy_substitute=substitute,
    )
    assert weak_shadow["decision"] == "REJECTED"
    no_history = evaluate_promotion_policy(
        champion_metrics=champion,
        challenger_metrics=challenger,
        comparison_metrics=comparison,
        historical_evidence={},
        evidence_policy={},
        evidence_policy_substitute=substitute,
    )
    assert no_history["decision"] == "DEFERRED"
    assert "missing_historical_evidence" in no_history["reason_codes"]


# --- Service against PostgreSQL ---------------------------------------------


@pytest.mark.skipif(
    not DATABASE_URL, reason="TEST_DATABASE_URL is not configured"
)
def test_operator_path_creates_one_logged_challenger():
    asyncio.run(_exercise_service())


async def _insert(candidate: dict) -> None:
    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        await conn.execute(
            """
            insert into public.strategy_candidates (
              id, origin_type, title, strategy_type, lineage, genome,
              status, validation_summary
            )
            values (%s, %s, 'operator path test', %s, %s, %s, %s, %s)
            """,
            (
                candidate["id"],
                candidate["origin_type"],
                candidate["strategy_type"],
                candidate["lineage"],
                Jsonb(candidate["genome"]),
                candidate["status"],
                Jsonb(candidate["validation_summary"]),
            ),
        )


async def _exercise_service() -> None:
    service = PostgresOperatorManualChallengerService(database_url=DATABASE_URL)
    lineage = f"ci-operator-{uuid4().hex[:8]}"
    candidate = _candidate(
        lineage=lineage, genome={**_trend_v3_genome(), "lineage": lineage}
    )
    await _insert(candidate)
    candidate_id = candidate["id"]

    plan = await service.plan(candidate_id=candidate_id)
    assert plan["allowed"] is True
    with pytest.raises(OperatorManualChallengerError, match="approval"):
        await service.promote(
            candidate_id=candidate_id,
            operator_id="andre",
            motivation="Validated on BTC and ETH.",
            operator_approved=False,
        )
    with pytest.raises(OperatorManualChallengerError, match="motivation"):
        await service.promote(
            candidate_id=candidate_id,
            operator_id="andre",
            motivation="ok",
            operator_approved=True,
        )

    result = await service.promote(
        candidate_id=candidate_id,
        operator_id="andre",
        motivation="Validated on BTC and ETH via the risk-adjusted path.",
        operator_approved=True,
    )
    assert result["created"] is True
    again = await service.promote(
        candidate_id=candidate_id,
        operator_id="andre",
        motivation="Validated on BTC and ETH via the risk-adjusted path.",
        operator_approved=True,
    )
    assert again["created"] is False
    assert again["challenger_id"] == result["challenger_id"]

    async with await psycopg.AsyncConnection.connect(DATABASE_URL) as conn:
        cur = await conn.execute(
            "select source_kind, provenance from public.challengers "
            "where id = %s",
            (result["challenger_id"],),
        )
        source_kind, provenance = await cur.fetchone()
        cur = await conn.execute(
            "select event_type, source from public.challenger_events "
            "where challenger_id = %s order by id",
            (result["challenger_id"],),
        )
        events = await cur.fetchall()
        cur = await conn.execute(
            "select status from public.strategy_candidates where id = %s",
            (candidate_id,),
        )
        (status,) = await cur.fetchone()

    assert source_kind == "manual"
    decision = provenance["operator_decision"]
    assert decision["operator_id"] == "andre"
    assert decision["challenger_eligibility_version"] == (
        CHALLENGER_ELIGIBILITY_V2
    )
    assert set(decision["symbols"]) == {"BTC/USD", "ETH/USD"}
    assert decision["decided_at"]
    assert "promotion_evidence_override" not in provenance
    assert provenance["evidence_policy_substitute"]["kind"] == (
        "paper_shadow_and_promotion_gate"
    )
    assert events == [
        ("created", "manual"),
        ("validation_passed", "manual"),
        ("marked_eligible", "manual"),
    ]
    assert status == "challenger"

    rejected = _candidate(
        lineage=f"{lineage}-rejected",
        status="rejected",
        genome={**_trend_v3_genome(), "lineage": f"{lineage}-rejected"},
    )
    await _insert(rejected)
    with pytest.raises(OperatorManualChallengerError, match="not_validated"):
        await service.promote(
            candidate_id=rejected["id"],
            operator_id="andre",
            motivation="Should never be promoted.",
            operator_approved=True,
        )
