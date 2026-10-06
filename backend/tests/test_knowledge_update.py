from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_update import (
    KNOWLEDGE_UPDATE_VERSION,
    process_knowledge_item_update,
)


BASE_TIME = datetime(2026, 10, 6, 8, 0, tzinfo=timezone.utc)


def _item(
    *,
    item_id: str,
    created_at: datetime,
    source_id: str,
) -> dict:
    subject = {
        "kind": "feature",
        "feature_key": "bounce_confirmation_count",
        "dimension": "entry",
    }
    claim = {
        "predicate": "feature_loss_association",
        "direction": "higher_value_associated_with_win",
    }
    scope = {
        "symbols": ["BTC/USD"],
        "timeframes": ["15m"],
        "regimes": [],
        "lineage": "momentum-day",
        "strategy_version": "v1",
    }
    return {
        "id": item_id,
        "created_at": created_at,
        "knowledge_type": "FEATURE_LOSS_ASSOCIATION",
        "subject_key": "feature:bounce_confirmation_count",
        "subject": subject,
        "claim": claim,
        "scope": scope,
        "symbol_scope": ["BTC/USD"],
        "timeframe_scope": ["15m"],
        "regime_scope": [],
        "lineage": "momentum-day",
        "strategy_version": "v1",
        "strategy_version_id": None,
        "evidence_state": "OBSERVED",
        "evidence_type": "association",
        "effect_direction": "positive",
        "evidence_quality": "medium",
        "sample_size": 30,
        "metrics": {},
        "source_kind": "pytest",
        "source_id": source_id,
        "source_fingerprint": canonical_fingerprint(
            {"source": source_id}
        ),
        "claim_fingerprint": canonical_fingerprint(
            {
                "subject": subject,
                "claim": claim,
                "scope": scope,
                "source": source_id,
            }
        ),
        "projector_name": "pytest",
        "projector_version": "v1",
        "provenance": {},
    }


class _Repository:
    def __init__(self, prior: dict) -> None:
        self.prior = prior
        self.find_calls = 0

    async def find_retrieval_candidates(self, **_: object):
        self.find_calls += 1
        return [self.prior]

    async def persist_relation(self, **kwargs):
        return {
            "relation_id": 1,
            "relation_type": kwargs["relation_type"],
            "relation_fingerprint": kwargs[
                "relation_fingerprint"
            ],
            "reused": False,
        }

    async def persist_contradiction(self, **kwargs):
        raise AssertionError("no contradiction expected")

    async def persist_reevaluation_trigger(self, **kwargs):
        raise AssertionError("no re-evaluation trigger expected")


def test_event_update_reuses_one_c2_lookup() -> None:
    prior = _item(
        item_id="11111111-1111-4111-8111-111111111111",
        created_at=BASE_TIME,
        source_id="prior",
    )
    anchor = _item(
        item_id="22222222-2222-4222-8222-222222222222",
        created_at=BASE_TIME + timedelta(hours=1),
        source_id="anchor",
    )
    repository = _Repository(prior)

    result = asyncio.run(
        process_knowledge_item_update(
            repository=repository,
            anchor_item=anchor,
            candidate_limit=10,
            persist=True,
        )
    )

    assert result["update_version"] == KNOWLEDGE_UPDATE_VERSION
    assert result["retrieval"]["retrieval_complete"] is True
    assert repository.find_calls == 1
    assert result["relations"]["relation_count"] == 1
    assert result["reevaluation"]["trigger_count"] == 0
    assert not any(result["authority"].values())
