from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import pytest

from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.knowledge_retrieval import (
    RETRIEVAL_VERSION,
    build_retrieval_query,
    rank_relevant_knowledge,
    retrieve_relevant_knowledge,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")


def _item(
    *,
    item_id: str,
    knowledge_type: str = "FEATURE_OUTCOME_ASSOCIATION",
    subject_key: str = "feature:support_15m_distance_pct",
    subject: dict | None = None,
    claim: dict | None = None,
    symbols: list[str] | None = None,
    timeframes: list[str] | None = None,
    regimes: list[str] | None = None,
    lineage: str | None = "momentum-day",
    strategy_version: str | None = "v1",
    evidence_type: str = "association",
    evidence_state: str = "ASSOCIATION_ONLY",
    effect_direction: str = "positive",
    evidence_quality: str = "medium",
    sample_size: int = 20,
) -> dict:
    symbols = symbols if symbols is not None else ["BTC/USD"]
    timeframes = (
        timeframes if timeframes is not None else ["15m"]
    )
    regimes = regimes if regimes is not None else []
    subject = subject or {
        "kind": "feature",
        "feature_key": "support_15m_distance_pct",
        "dimension": "entry",
    }
    claim = claim or {
        "predicate": "outcome_association",
        "direction": "higher_in_wins",
    }
    scope = {
        "symbols": symbols,
        "timeframes": timeframes,
        "regimes": regimes,
        "lineage": lineage,
        "strategy_version": strategy_version,
    }
    return {
        "id": item_id,
        "knowledge_type": knowledge_type,
        "subject_key": subject_key,
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": symbols,
        "timeframe_scope": timeframes,
        "regime_scope": regimes,
        "lineage": lineage,
        "strategy_version": strategy_version,
        "strategy_version_id": None,
        "evidence_state": evidence_state,
        "evidence_type": evidence_type,
        "effect_direction": effect_direction,
        "evidence_quality": evidence_quality,
        "sample_size": sample_size,
        "metrics": {},
        "source_kind": "pytest",
        "source_id": f"source-{item_id}",
        "source_fingerprint": canonical_fingerprint(
            {"source": item_id}
        ),
        "claim_fingerprint": canonical_fingerprint(
            {
                "subject": subject,
                "claim": claim,
                "scope": scope,
            }
        ),
        "projector_name": "pytest",
        "projector_version": "v1",
        "provenance": {},
    }


def _strategy_item(
    *,
    item_id: str,
    symbols: list[str] | None = None,
    timeframes: list[str] | None = None,
    lineage: str = "momentum-day",
) -> dict:
    return _item(
        item_id=item_id,
        knowledge_type="STRATEGY_HISTORICAL_VALIDATION",
        subject_key=(
            "strategy:momentum-day:weighted_signal_v1"
        ),
        subject={
            "kind": "strategy",
            "lineage": lineage,
            "strategy_type": "weighted_signal_v1",
        },
        claim={
            "predicate": "historical_validation_performance",
            "scope_kind": "aggregate",
        },
        symbols=symbols,
        timeframes=timeframes,
        lineage=lineage,
        evidence_type="historical_validation",
        evidence_state="OBSERVED",
        evidence_quality="strong",
        sample_size=100,
    )


def test_direct_evidence_ranks_before_strategy_context() -> None:
    anchor = _item(item_id="anchor")
    direct = _item(
        item_id="direct",
        symbols=["ETH/USD"],
        effect_direction="negative",
    )
    context = _strategy_item(
        item_id="context",
        symbols=["BTC/USD"],
    )

    query = build_retrieval_query(anchor)
    result = rank_relevant_knowledge(
        query=query,
        candidates=[context, direct],
        limit=10,
    )

    assert result["blocked_count"] == 0
    assert result["matched_count"] == 2
    assert result["items"][0]["retrieval_role"] == (
        "direct_evidence"
    )
    assert result["items"][0]["normalized"][
        "knowledge_item_id"
    ] == "direct"
    assert result["items"][1]["retrieval_role"] == (
        "strategy_context"
    )


def test_family_verdict_does_not_block_retrieval() -> None:
    anchor = _strategy_item(item_id="anchor")
    verdict = _item(
        item_id="verdict",
        knowledge_type="STRATEGY_FAMILY_VERDICT",
        subject_key="strategy_family:mean_reversion",
        subject={
            "kind": "strategy_family",
            "strategy_family": "mean_reversion",
            "verdict_code": "MEAN_REVERSION_NO_EDGE",
        },
        claim={
            "predicate": "strategy_family_has_edge_after_costs",
            "supported": False,
        },
        lineage=None,
        strategy_version=None,
        evidence_type="historical_validation",
        evidence_state="TESTED_NOT_SUPPORTED",
        effect_direction="negative",
    )

    class FakeRepository:
        async def find_retrieval_candidates(self, **kwargs):
            return [verdict]

    result = asyncio.run(
        retrieve_relevant_knowledge(
            repository=FakeRepository(),
            anchor_item=anchor,
            limit=500,
            candidate_limit=500,
        )
    )
    assert result["candidate_count"] == 1
    assert result["blocked_count"] == 0
    assert result["retrieval_complete"] is True
    assert result["matched_count"] == 0  # family verdict is not lineage evidence


def test_cross_symbol_direct_evidence_is_not_hidden() -> None:
    anchor = _item(item_id="anchor")
    eth = _item(
        item_id="eth",
        symbols=["ETH/USD"],
        effect_direction="negative",
    )

    result = rank_relevant_knowledge(
        query=build_retrieval_query(anchor),
        candidates=[eth],
        limit=10,
    )

    assert result["matched_count"] == 1
    assert result["items"][0]["retrieval_role"] == (
        "direct_evidence"
    )
    assert "SYMBOL_SCOPE_OVERLAP" not in (
        result["items"][0]["reason_codes"]
    )


def test_effect_direction_does_not_change_relevance_score() -> None:
    anchor = _item(item_id="anchor")
    positive = _item(
        item_id="positive",
        effect_direction="positive",
        sample_size=20,
    )
    negative = _item(
        item_id="negative",
        effect_direction="negative",
        sample_size=20,
    )

    result = rank_relevant_knowledge(
        query=build_retrieval_query(anchor),
        candidates=[positive, negative],
        limit=10,
    )

    assert len(result["items"]) == 2
    assert (
        result["items"][0]["relevance_score"]
        == result["items"][1]["relevance_score"]
    )


def test_unrelated_feature_is_not_retrieved_from_scope_alone() -> None:
    anchor = _item(item_id="anchor")
    unrelated = _item(
        item_id="unrelated",
        subject_key="feature:resistance_room_15m_pct",
        subject={
            "kind": "feature",
            "feature_key": "resistance_room_15m_pct",
            "dimension": "entry",
        },
    )

    result = rank_relevant_knowledge(
        query=build_retrieval_query(anchor),
        candidates=[unrelated],
        limit=10,
    )

    assert result["matched_count"] == 0
    assert result["items"] == []


def test_strategy_context_must_be_scope_compatible() -> None:
    anchor = _item(item_id="anchor")
    incompatible = _strategy_item(
        item_id="context",
        symbols=["ETH/USD"],
    )

    result = rank_relevant_knowledge(
        query=build_retrieval_query(anchor),
        candidates=[incompatible],
        limit=10,
    )

    assert result["matched_count"] == 0


def test_query_fingerprint_is_independent_of_anchor_id() -> None:
    first = build_retrieval_query(
        _item(item_id="first")
    )
    second = build_retrieval_query(
        _item(item_id="second")
    )

    assert first["retrieval_version"] == RETRIEVAL_VERSION
    assert (
        first["query_fingerprint"]
        == second["query_fingerprint"]
    )


@pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)
def test_postgres_retrieval_uses_current_structural_candidates() -> None:
    asyncio.run(_exercise_postgres_retrieval())


async def _exercise_postgres_retrieval() -> None:
    assert DATABASE_URL is not None
    repository = PostgresKnowledgeRepository(
        database_url=DATABASE_URL
    )
    token = uuid4().hex[:12]
    lineage = f"retrieval-{token}"
    symbol = f"C2TEST-{token.upper()}/USD"
    timeframe = "137m"
    feature = f"support_137m_distance_pct_{token}"
    subject_key = f"feature:{feature}"

    anchor = _item(
        item_id=str(uuid4()),
        subject_key=subject_key,
        subject={
            "kind": "feature",
            "feature_key": feature,
            "dimension": "entry",
        },
        symbols=[symbol],
        timeframes=[timeframe],
        lineage=lineage,
    )
    direct = _item(
        item_id=str(uuid4()),
        subject_key=subject_key,
        subject={
            "kind": "feature",
            "feature_key": feature,
            "dimension": "entry",
        },
        claim={
            "predicate": "outcome_association",
            "direction": "higher_in_losses",
        },
        symbols=[symbol],
        timeframes=[timeframe],
        lineage=lineage,
        effect_direction="negative",
    )
    context = _strategy_item(
        item_id=str(uuid4()),
        symbols=[symbol],
        timeframes=[timeframe],
        lineage=lineage,
    )

    source_id = f"retrieval-source-{token}"
    source_fingerprint = canonical_fingerprint(
        {"source_id": source_id}
    )
    run_key = canonical_fingerprint(
        {
            "projector": "retrieval-ci",
            "source_id": source_id,
        }
    )
    for item in (anchor, direct, context):
        item["source_kind"] = "retrieval-ci"
        item["source_id"] = source_id
        item["source_fingerprint"] = source_fingerprint
        item["projector_name"] = "retrieval-ci"
        item["projector_version"] = "v1"

    projected = await repository.project_items(
        run_key=run_key,
        projector_name="retrieval-ci",
        projector_version="v1",
        source_kind="retrieval-ci",
        source_id=source_id,
        source_fingerprint=source_fingerprint,
        items=[anchor, direct, context],
    )
    assert projected["item_count"] == 3

    rows = await repository.find_retrieval_candidates(
        subject_key=subject_key,
        symbols=[symbol],
        timeframes=[timeframe],
        regimes=[],
        lineage=lineage,
        limit=500,
    )
    # Keyset paging: the second page starts after the first page's last row.
    first = await repository.find_retrieval_candidates(
        subject_key=subject_key, symbols=[symbol], timeframes=[timeframe],
        regimes=[], lineage=lineage, limit=1,
    )
    second = await repository.find_retrieval_candidates(
        subject_key=subject_key, symbols=[symbol], timeframes=[timeframe],
        regimes=[], lineage=lineage, limit=1,
        before_created_at=first[0]["created_at"], before_id=str(first[0]["id"]),
    )
    assert [r["id"] for r in first + second] == [r["id"] for r in rows[:2]]
    with pytest.raises(ValueError):
        await repository.find_retrieval_candidates(
            subject_key=subject_key, limit=1, before_id=str(first[0]["id"]),
        )
    persisted_anchor = next(
        row
        for row in rows
        if row["claim_fingerprint"]
        == anchor["claim_fingerprint"]
    )

    result = await retrieve_relevant_knowledge(
        repository=repository,
        anchor_item=persisted_anchor,
        limit=10,
        candidate_limit=500,
    )

    assert result["retrieval_complete"] is True
    assert result["eligible_for_downstream_reasoning"] is True
    assert result["blocked_count"] == 0
    roles = {
        row["retrieval_role"]
        for row in result["items"]
    }
    assert "direct_evidence" in roles
    assert "strategy_context" in roles
    assert result["authority"] == {
        "candidate_creation": False,
        "paper": False,
        "promotion": False,
        "live": False,
    }


# Keyset paging (2026-10-25: one page of 500 made daily maintenance fail
# closed once the bank grew) --------------------------------------------------

class _PagedRepository:
    """Honours the keyset cursor like PostgresKnowledgeRepository."""

    def __init__(self, count: int, *, ignore_cursor: bool = False):
        from datetime import datetime, timedelta, timezone

        base = datetime(2026, 10, 25, tzinfo=timezone.utc)
        self.rows = [
            dict(_item(item_id=f"{index:05d}", subject_key="feature:other",
                       subject={"kind": "feature", "feature_key": "other",
                                "dimension": "entry"}),
                 created_at=base - timedelta(seconds=index))
            for index in range(count)
        ]
        self.ignore_cursor = ignore_cursor
        self.calls: list[dict] = []

    async def find_retrieval_candidates(self, *, limit, before_created_at=None,
                                        before_id=None, **_):
        self.calls.append({"limit": limit, "before_id": before_id})
        rows = self.rows
        if before_created_at is not None and not self.ignore_cursor:
            rows = [r for r in rows
                    if (r["created_at"], str(r["id"])) < (before_created_at, before_id)]
        return [dict(r) for r in rows[:limit]]


def _retrieve(repository, candidate_limit):
    return asyncio.run(retrieve_relevant_knowledge(
        repository=repository, anchor_item=_item(item_id="anchor"),
        limit=10, candidate_limit=candidate_limit,
    ))


def test_scan_reads_every_page_and_is_complete_under_the_limit():
    repository = _PagedRepository(1200)
    result = _retrieve(repository, 10000)
    assert result["candidate_count"] == 1200
    assert result["candidate_scan_truncated"] is False
    assert result["retrieval_complete"] is True
    assert [c["limit"] for c in repository.calls] == [500, 500, 500]
    assert repository.calls[0]["before_id"] is None
    assert repository.calls[1]["before_id"] == "00499"


def test_scan_is_truncated_only_when_more_items_exist():
    exact = _retrieve(_PagedRepository(1000), 1000)
    assert exact["candidate_count"] == 1000
    assert exact["retrieval_complete"] is True
    over = _retrieve(_PagedRepository(1001), 1000)
    assert over["candidate_count"] == 1000
    assert over["candidate_scan_truncated"] is True
    assert over["retrieval_complete"] is False


def test_a_repository_that_repeats_a_page_fails_closed():
    result = _retrieve(_PagedRepository(1200, ignore_cursor=True), 10000)
    assert result["candidate_scan_truncated"] is True
    assert result["retrieval_complete"] is False
    assert result["candidate_count"] == 500
