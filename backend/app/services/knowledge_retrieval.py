from __future__ import annotations

from typing import Any

from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_normalization import (
    KnowledgeNormalizationError,
    normalize_knowledge_item,
)


RETRIEVAL_VERSION = "knowledge-retrieval-v1"

_STRATEGY_FAMILIES = {
    "strategy",
    "strategy_comparison",
}
_QUALITY_RANK = {
    "strong": 4,
    "medium": 3,
    "weak": 2,
    "unknown": 1,
    "insufficient": 0,
}
_STATE_RANK = {
    "TESTED_SUPPORTED": 4,
    "TESTED_NOT_SUPPORTED": 4,
    "OBSERVED": 3,
    "ASSOCIATION_ONLY": 2,
    "INSUFFICIENT": 1,
}


class KnowledgeRetrievalError(ValueError):
    pass


def build_retrieval_query(
    anchor_item: dict[str, Any],
) -> dict[str, Any]:
    normalized = normalize_knowledge_item(anchor_item)
    subject_key = str(
        anchor_item.get("subject_key") or ""
    ).strip()
    if not subject_key:
        raise KnowledgeRetrievalError(
            "anchor subject_key is required"
        )

    query = {
        "retrieval_version": RETRIEVAL_VERSION,
        "anchor_knowledge_item_id": (
            str(anchor_item.get("id"))
            if anchor_item.get("id") is not None
            else None
        ),
        "subject_key": subject_key,
        "semantic_family": normalized["semantic_family"],
        "concept_key": normalized["concept_key"],
        "concept_fingerprint": normalized[
            "concept_fingerprint"
        ],
        "feature": normalized.get("feature"),
        "rule_family": normalized.get("rule_family"),
        "dimension": normalized.get("dimension"),
        "symbols": list(normalized.get("symbols") or []),
        "timeframes": list(
            normalized.get("timeframes") or []
        ),
        "regimes": list(normalized.get("regimes") or []),
        "lineage": normalized.get("lineage"),
        "strategy_version": normalized.get(
            "strategy_version"
        ),
    }
    query["query_fingerprint"] = canonical_fingerprint(
        {
            key: value
            for key, value in query.items()
            if key
            not in {
                "anchor_knowledge_item_id",
                "query_fingerprint",
            }
        }
    )
    return query


def _overlap(
    left: list[str],
    right: list[str],
) -> bool:
    return bool(set(left) & set(right))


def _scope_compatible(
    query: dict[str, Any],
    candidate: dict[str, Any],
) -> bool:
    for key in ("symbols", "timeframes", "regimes"):
        left = list(query.get(key) or [])
        right = list(candidate.get(key) or [])
        if left and right and not _overlap(left, right):
            return False
    return True


def _retrieval_role(
    *,
    query: dict[str, Any],
    candidate: dict[str, Any],
) -> str | None:
    if candidate.get("concept_key") == query.get("concept_key"):
        return "direct_evidence"

    lineage = query.get("lineage")
    if (
        lineage
        and candidate.get("lineage") == lineage
        and candidate.get("semantic_family")
        in _STRATEGY_FAMILIES
        and _scope_compatible(query, candidate)
    ):
        return "strategy_context"

    return None


def _scope_score(
    *,
    query: dict[str, Any],
    candidate: dict[str, Any],
) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []

    for key, points, reason in (
        ("symbols", 15, "SYMBOL_SCOPE_OVERLAP"),
        ("timeframes", 10, "TIMEFRAME_SCOPE_OVERLAP"),
        ("regimes", 10, "REGIME_SCOPE_OVERLAP"),
    ):
        left = list(query.get(key) or [])
        right = list(candidate.get(key) or [])
        if left and right and _overlap(left, right):
            score += points
            reasons.append(reason)

    if (
        query.get("lineage")
        and candidate.get("lineage") == query.get("lineage")
    ):
        score += 15
        reasons.append("LINEAGE_MATCH")

    if (
        query.get("strategy_version")
        and candidate.get("strategy_version")
        == query.get("strategy_version")
    ):
        score += 5
        reasons.append("STRATEGY_VERSION_MATCH")

    return score, reasons


def rank_relevant_knowledge(
    *,
    query: dict[str, Any],
    candidates: list[dict[str, Any]],
    limit: int = 20,
) -> dict[str, Any]:
    if limit < 1:
        raise KnowledgeRetrievalError(
            "retrieval limit must be at least 1"
        )

    ranked: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []

    anchor_id = str(
        query.get("anchor_knowledge_item_id") or ""
    )

    for raw in candidates:
        item_id = str(raw.get("id") or "")
        if anchor_id and item_id == anchor_id:
            continue

        try:
            normalized = normalize_knowledge_item(
                dict(raw)
            )
        except (
            KnowledgeNormalizationError,
            TypeError,
            ValueError,
        ) as exc:
            blocked.append(
                {
                    "knowledge_item_id": item_id or None,
                    "knowledge_type": str(
                        raw.get("knowledge_type") or ""
                    ),
                    "reason": str(exc),
                }
            )
            continue

        role = _retrieval_role(
            query=query,
            candidate=normalized,
        )
        if role is None:
            continue

        score = (
            100
            if role == "direct_evidence"
            else 40
        )
        reasons = [
            (
                "EXACT_CONCEPT_KEY"
                if role == "direct_evidence"
                else "SAME_LINEAGE_STRATEGY_CONTEXT"
            )
        ]

        if (
            normalized.get("semantic_family")
            == query.get("semantic_family")
        ):
            score += 10
            reasons.append("SEMANTIC_FAMILY_MATCH")

        if (
            query.get("feature")
            and normalized.get("feature")
            == query.get("feature")
        ):
            score += 20
            reasons.append("FEATURE_MATCH")

        if (
            query.get("rule_family")
            and normalized.get("rule_family")
            == query.get("rule_family")
        ):
            score += 20
            reasons.append("RULE_FAMILY_MATCH")

        if (
            query.get("dimension")
            and normalized.get("dimension")
            == query.get("dimension")
        ):
            score += 5
            reasons.append("DIMENSION_MATCH")

        scope_score, scope_reasons = _scope_score(
            query=query,
            candidate=normalized,
        )
        score += scope_score
        reasons.extend(scope_reasons)

        evidence = dict(normalized.get("evidence") or {})
        ranked.append(
            {
                "knowledge_item": dict(raw),
                "normalized": normalized,
                "retrieval_role": role,
                "relevance_score": score,
                "reason_codes": sorted(set(reasons)),
                "evidence_quality_rank": _QUALITY_RANK.get(
                    str(evidence.get("quality") or "unknown"),
                    0,
                ),
                "evidence_state_rank": _STATE_RANK.get(
                    str(evidence.get("state") or ""),
                    0,
                ),
                "sample_size": int(
                    evidence.get("sample_size") or 0
                ),
            }
        )

    ranked.sort(
        key=lambda row: (
            -int(row["relevance_score"]),
            -int(row["evidence_quality_rank"]),
            -int(row["evidence_state_rank"]),
            -int(row["sample_size"]),
            str(
                row["normalized"].get(
                    "semantic_fingerprint"
                )
                or ""
            ),
            str(
                row["normalized"].get(
                    "knowledge_item_id"
                )
                or ""
            ),
        )
    )

    return {
        "items": ranked[:limit],
        "matched_count": len(ranked),
        "blocked": blocked,
        "blocked_count": len(blocked),
    }


# Research-focus retrieval (Strategy Lab discovery). Same principle as the
# anchor retrieval above (deterministic, scope overlap first, evidence state
# and quality only as tie-breakers), but the query is a research focus (a
# strategy family on a symbol and timeframe) instead of one Knowledge Bank
# item, and the candidates are the discovery's evidence items of every kind
# (research results, book and video rules, Knowledge Bank results, test
# learnings). No vector store, no AI call.
FOCUS_RETRIEVAL_VERSION = "knowledge-focus-retrieval-v1"
# A tested result outranks a book quote, a quote outranks a figure or an AI
# interpretation (tie-breaker only).
_SOURCE_RANK = {
    "tested": 4,
    "book_quote": 3,
    "figure_analysis": 2,
    "user_note": 1,
    "ai_interpretation": 1,
}
# Outcomes that speak against an idea; they are ranked up, never hidden.
CONTRADICTING_OUTCOMES = frozenset({"not_supported", "falsified"})


def _focus_score(
    focus: dict[str, Any],
    meta: dict[str, Any],
) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []
    families = set(meta.get("families") or [])
    if focus.get("family") in families:
        score += 40
        reasons.append("FAMILY_MATCH")
    symbols = list(meta.get("symbols") or [])
    if focus.get("symbol") in symbols:
        score += 15
        reasons.append("SYMBOL_SCOPE_OVERLAP")
    elif not symbols:
        score += 5
        reasons.append("SYMBOL_UNSCOPED")
    timeframes = list(meta.get("timeframes") or [])
    if focus.get("timeframe_minutes") in timeframes:
        score += 10
        reasons.append("TIMEFRAME_SCOPE_OVERLAP")
    elif not timeframes:
        score += 3
        reasons.append("TIMEFRAME_UNSCOPED")
    if meta.get("new"):
        score += 10
        reasons.append("NEW_SINCE_LAST_RUN")
    if (
        "FAMILY_MATCH" in reasons
        and meta.get("outcome") in CONTRADICTING_OUTCOMES
    ):
        score += 5
        reasons.append("CONTRADICTING_EVIDENCE")
    return score, reasons


def rank_for_research_focus(
    *,
    focuses: list[dict[str, Any]],
    items: list[dict[str, Any]],
    limit: int,
    per_kind_limit: int | None = None,
    min_per_kind: int = 0,
) -> dict[str, Any]:
    """Rank evidence items for one or more research focuses.

    Each item is ``{"key", "kind", "item", "meta"}``; ``meta`` carries the
    scope used for ranking (symbols, timeframes in minutes, families,
    outcome, evidence state/quality, source kind, new). An item's score is
    its best score over the focuses; without a focus every item scores 0
    and the tie-breakers decide. Returns the kept items in rank order with
    their score, matched focus and reason codes, and the rest as dropped.
    ``min_per_kind`` reserves room for the best relevant items of every
    kind (a book rule is never crowded out by many test results), then the
    rest is filled in rank order."""
    if limit < 1:
        raise KnowledgeRetrievalError(
            "retrieval limit must be at least 1"
        )
    ranked: list[dict[str, Any]] = []
    for row in items:
        meta = dict(row.get("meta") or {})
        best, best_reasons, best_focus = 0, [], None
        for focus in focuses:
            score, reasons = _focus_score(focus, meta)
            if score > best:
                best, best_reasons, best_focus = score, reasons, focus.get("id")
        ranked.append(
            {
                **row,
                "relevance_score": best,
                "focus": best_focus,
                "reason_codes": sorted(set(best_reasons)),
                "evidence_state_rank": _STATE_RANK.get(
                    str(meta.get("state") or ""), 0
                ),
                "evidence_quality_rank": _QUALITY_RANK.get(
                    str(meta.get("quality") or "unknown"), 0
                ),
                "source_rank": _SOURCE_RANK.get(
                    str(meta.get("source") or ""), 0
                ),
            }
        )
    ranked.sort(
        key=lambda row: (
            -int(row["relevance_score"]),
            -int(row["evidence_state_rank"]),
            -int(row["evidence_quality_rank"]),
            -int(row["source_rank"]),
            str(row.get("kind") or ""),
            str(row.get("key") or ""),
        )
    )
    reserved: set[int] = set()
    if min_per_kind > 0:
        taken: dict[str, int] = {}
        for index, row in enumerate(ranked):
            kind = str(row.get("kind") or "")
            if row["relevance_score"] > 0 and taken.get(kind, 0) < min_per_kind and len(reserved) < limit:
                taken[kind] = taken.get(kind, 0) + 1
                reserved.add(index)
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    per_kind: dict[str, int] = {}
    for index, row in enumerate(ranked):
        kind = str(row.get("kind") or "")
        if index in reserved:
            per_kind[kind] = per_kind.get(kind, 0) + 1
            kept.append(row)
            continue
        if len(kept) + sum(1 for i in reserved if i > index) >= limit or (
            per_kind_limit is not None
            and per_kind.get(kind, 0) >= per_kind_limit
        ):
            dropped.append(row)
            continue
        per_kind[kind] = per_kind.get(kind, 0) + 1
        kept.append(row)
    return {
        "retrieval_version": FOCUS_RETRIEVAL_VERSION,
        "items": kept,
        "dropped": dropped,
        "matched_count": sum(1 for r in ranked if r["relevance_score"] > 0),
        "authority": {
            "candidate_creation": False,
            "paper": False,
            "promotion": False,
            "live": False,
        },
    }


# Candidates are read in keyset pages of this size up to ``candidate_limit``,
# so a scan is complete whenever every matching item fits under the limit
# instead of failing at one page.
RETRIEVAL_PAGE_SIZE = 500


async def _scan_retrieval_candidates(
    *,
    repository: Any,
    query: dict[str, Any],
    candidate_limit: int,
) -> tuple[list[dict[str, Any]], bool]:
    """Every matching candidate up to ``candidate_limit``, newest first, and
    whether the scan was truncated. Fails closed: a page that repeats an
    already seen item or a row without its paging key counts as truncated,
    never as complete."""
    wanted = candidate_limit + 1  # one more proves whether more exist
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor: dict[str, Any] = {}
    while len(rows) < wanted:
        page_limit = min(RETRIEVAL_PAGE_SIZE, wanted - len(rows))
        page = await repository.find_retrieval_candidates(
            subject_key=query["subject_key"],
            symbols=query["symbols"],
            timeframes=query["timeframes"],
            regimes=query["regimes"],
            lineage=query["lineage"],
            limit=page_limit,
            include_superseded=False,
            exclude_item_id=query["anchor_knowledge_item_id"],
            **cursor,
        )
        ids = [str(row.get("id")) for row in page]
        if seen.intersection(ids):
            return rows[:candidate_limit], True
        rows.extend(page)
        seen.update(ids)
        if len(page) < page_limit:
            return rows, False
        last = page[-1]
        if last.get("created_at") is None or last.get("id") is None:
            return rows[:candidate_limit], True
        cursor = {
            "before_created_at": last["created_at"],
            "before_id": str(last["id"]),
        }
    return rows[:candidate_limit], True


async def retrieve_relevant_knowledge(
    *,
    repository: Any,
    anchor_item: dict[str, Any],
    limit: int = 20,
    candidate_limit: int = 500,
) -> dict[str, Any]:
    if candidate_limit < limit:
        raise KnowledgeRetrievalError(
            "candidate_limit cannot be lower than result limit"
        )

    query = build_retrieval_query(anchor_item)

    candidates, candidate_scan_truncated = await _scan_retrieval_candidates(
        repository=repository,
        query=query,
        candidate_limit=candidate_limit,
    )

    ranked = rank_relevant_knowledge(
        query=query,
        candidates=candidates,
        limit=limit,
    )
    retrieval_complete = (
        not candidate_scan_truncated
        and ranked["blocked_count"] == 0
    )

    return {
        "retrieval_version": RETRIEVAL_VERSION,
        "query": query,
        "candidate_count": len(candidates),
        "candidate_limit": candidate_limit,
        "candidate_scan_truncated": candidate_scan_truncated,
        "matched_count": ranked["matched_count"],
        "retrieved_count": len(ranked["items"]),
        "retrieval_complete": retrieval_complete,
        "eligible_for_downstream_reasoning": retrieval_complete,
        "items": ranked["items"],
        "blocked": ranked["blocked"],
        "blocked_count": ranked["blocked_count"],
        "ranking_policy": {
            "freshness_decay": False,
            "effect_direction_preference": False,
            "direct_evidence_precedes_context": True,
            "evidence_quality_is_tiebreaker_only": True,
            "sample_size_is_tiebreaker_only": True,
        },
        "authority": {
            "candidate_creation": False,
            "paper": False,
            "promotion": False,
            "live": False,
        },
    }
