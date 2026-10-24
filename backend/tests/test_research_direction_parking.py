"""Research candidate direction: one side per candidate, short and ambiguous
candidates parked as needs_feature/short_side_execution (never rejected for
their side, never guessed into long). docs/research-document-books.md,
"Direction"; docs/architecture.md, "Research candidate direction"."""

from __future__ import annotations

import asyncio
import inspect
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

from app.services.capability_analysis import assess_repair
from app.services.capability_diagnosis import diagnose_capability_case
from app.services.research_direction import (
    SHORT_SIDE_FEATURE,
    SHORT_SIDE_GAP_CODE,
    normalize_direction,
    normalize_pair_key,
    pair_id_for,
)
from app.services.research_document_analysis import (
    DOCUMENT_RULES_PROMPT_VERSION,
    document_candidate_record,
    document_extraction_prompt,
    merge_section_results,
    validate_section_extraction,
)
from app.services.research_repository import PostgresResearchRepository
from app.services.research_rules import (
    RULE_FEATURE_SCHEMA_VERSION,
    attach_reviews,
    candidate_record,
    extraction_prompt,
    normalize_extraction,
)

SOURCE_ID = UUID("11111111-2222-3333-4444-555555555555")
MIGRATION = (
    Path(__file__).parents[1]
    / "postgres"
    / "migrations"
    / "099_research_short_side_parking.sql"
)


def _raw(direction, *, title="Turtle 20-day breakout", pair_id=None, operator="gt"):
    raw = {
        "title": title,
        "hypothesis": "Breakouts of the 20-day range continue.",
        "trading_style": "swing",
        "entry_rules": [
            {
                "timeframe_minutes": 15,
                "feature": "macd_histogram",
                "operator": operator,
                "value": 0,
                "rationale": "book",
            }
        ],
        "exit_rules": [],
        "evidence_segment_indexes": [0],
    }
    if direction is not None:
        raw["direction"] = direction
    if pair_id is not None:
        raw["pair_id"] = pair_id
    return raw


def _normalize(*raws):
    return normalize_extraction(
        {"candidates": list(raws)},
        valid_segment_indexes={0},
        max_candidates=6,
    )["candidates"]


def _record(candidate, index=0):
    finalized = attach_reviews({"candidates": [candidate]}, {"reviews": {}})
    return candidate_record(
        source_id=SOURCE_ID,
        candidate_index=index,
        candidate=finalized["candidates"][0],
        concepts=[],
        source_summary="s",
    )


# --- prompts ----------------------------------------------------------------


def test_extraction_prompt_asks_for_split_sides_with_pair_id() -> None:
    prompt = extraction_prompt(evidence_bundle="E", max_candidates=4)
    assert 'Never return "both"' in prompt
    assert "TWO candidates" in prompt
    assert '"pair_id"' in prompt
    assert '"direction": "long|short"' in prompt
    assert "long|short|both" not in prompt
    assert '"direction": "unspecified"' in prompt


def test_document_prompt_asks_for_split_sides_and_version_bumped() -> None:
    prompt = document_extraction_prompt(evidence_bundle="E", max_candidates=4)
    assert '6. Direction is "long" or "short", never "both"' in prompt
    assert DOCUMENT_RULES_PROMPT_VERSION == "doc-rules-v2"
    # The rule feature schema is unchanged (no automatic re-extraction).
    assert RULE_FEATURE_SCHEMA_VERSION == "price-action-v2"


# --- normalisation ------------------------------------------------------------


def test_normalize_keeps_long_and_short_with_pair_key() -> None:
    long_c, short_c = _normalize(
        _raw("long", pair_id="Turtle 20!"),
        _raw("SHORT", title="Turtle 20-day breakdown", pair_id="turtle-20", operator="lt"),
    )
    assert long_c["direction"] == "long"
    assert short_c["direction"] == "short"
    assert long_c["direction_ambiguous"] is False
    assert short_c["direction_ambiguous"] is False
    assert long_c["pair_key"] == short_c["pair_key"] == "turtle-20"


def test_normalize_marks_missing_or_both_as_ambiguous_never_both_default() -> None:
    missing, both, odd = _normalize(
        _raw(None, pair_id="x"), _raw("both", pair_id="x"), _raw("sideways")
    )
    assert missing["direction"] == "unspecified"
    assert missing["direction_ambiguous"] is True
    assert both["direction"] == "both"
    assert both["direction_ambiguous"] is True
    assert odd["direction"] == "unspecified"
    # An ambiguous candidate carries no pair: it is not one side of a pair.
    assert missing["pair_key"] is None and both["pair_key"] is None


def test_direction_helpers() -> None:
    assert normalize_direction("Long") == ("long", False)
    assert normalize_direction(None) == ("unspecified", True)
    assert normalize_pair_key("  ") is None
    assert pair_id_for(SOURCE_ID, "a") == pair_id_for(SOURCE_ID, "a")
    assert pair_id_for(SOURCE_ID, "a") != pair_id_for(SOURCE_ID, "b")
    assert pair_id_for(SOURCE_ID, None) is None


# --- parking at creation ------------------------------------------------------


def test_long_candidate_stays_draft_and_eligible() -> None:
    (candidate,) = _normalize(_raw("long"))
    record = _record(candidate)
    assert record["status"] == "draft"
    assert "validation_summary" not in record
    assert record["genome"]["rule_spec"]["direction"] == "long"
    testability = record["evidence"]["deterministic_testability"]
    assert "long_only_spot_adapter" not in testability["adapter_blockers"]


def test_short_candidate_is_parked_at_creation_with_pair_id() -> None:
    long_c, short_c = _normalize(
        _raw("long", pair_id="turtle"),
        _raw("short", title="Turtle breakdown", pair_id="turtle", operator="lt"),
    )
    long_record = _record(long_c, 0)
    short_record = _record(short_c, 1)
    assert long_record["status"] == "draft"
    assert short_record["status"] == "needs_feature"
    summary = short_record["validation_summary"]
    assert summary["final_status"] == "needs_feature"
    assert summary["feature_gap"]["feature"] == SHORT_SIDE_FEATURE
    assert summary["feature_gap"]["reason"] == "short_side_execution_not_supported"
    assert summary["challenger_eligibility"]["eligible"] is False
    assert "rejection_reason" not in summary
    assert long_record["hypothesis"]["pair_id"] == short_record["hypothesis"]["pair_id"]
    assert short_record["hypothesis"]["pair_id"].startswith("pair-")
    # Pair id stays out of the executable rule spec.
    assert "pair_id" not in short_record["genome"]["rule_spec"]


def test_ambiguous_candidate_is_parked_never_converted_to_long() -> None:
    (candidate,) = _normalize(_raw("both"))
    record = _record(candidate)
    assert record["status"] == "needs_feature"
    assert record["genome"]["rule_spec"]["direction"] == "both"
    gap = record["validation_summary"]["feature_gap"]
    assert gap["reason"] == "direction_ambiguous"
    assert gap["direction_ambiguous"] is True
    assert record["hypothesis"]["direction_ambiguous"] is True


def test_legacy_cached_both_candidate_without_flag_is_still_parked() -> None:
    (candidate,) = _normalize(_raw("long"))
    candidate = {**candidate, "direction": "both"}
    candidate.pop("direction_ambiguous")
    assert _record(candidate)["status"] == "needs_feature"


# --- documents ----------------------------------------------------------------

TEXT = (
    "Turtle rules. Buy when price breaks above the 20-day high. "
    "Sell short when price breaks below the 20-day low."
)


def _section(candidates):
    segment = {
        "segment_index": 0,
        "transcript": TEXT,
        "metadata": {"source_kind": "document", "locator": {}},
    }
    return validate_section_extraction(
        {"source_summary": "s", "concepts": [], "candidates": candidates},
        segment=segment,
        figures={},
        user_notes="",
        max_candidates=6,
    ), segment


def _book(direction, quote, *, pair_id="turtle-20"):
    raw = _raw(direction, title=f"Turtle {direction}", pair_id=pair_id)
    raw["citations"] = [{"segment_index": 0, "quote": quote}]
    raw["evidence_type"] = "source_text"
    raw["entry_rules"][0]["citations"] = [{"segment_index": 0, "quote": quote}]
    raw["risk_rules"] = {"max_hold_minutes": None}
    return raw


def test_document_merge_never_merges_different_directions() -> None:
    long_raw = _book("long", "Buy when price breaks above the 20-day high")
    short_raw = _book("short", "Buy when price breaks above the 20-day high")
    # Identical rules and citations, only the side differs.
    both_raw = _book("both", "Buy when price breaks above the 20-day high")
    result, _ = _section([long_raw, short_raw, both_raw])
    merged = merge_section_results([result, result], max_candidates=24)
    directions = sorted(item["direction"] for item in merged["candidates"])
    assert directions == ["both", "long", "short"]


def test_document_candidate_record_parks_short_book_rule() -> None:
    result, segment = _section(
        [
            _book("long", "Buy when price breaks above the 20-day high"),
            _book("short", "Sell short when price breaks below the 20-day low"),
        ]
    )
    merged = merge_section_results([result], max_candidates=24)
    finalized = attach_reviews(merged, {"reviews": {}})
    source = {"id": str(SOURCE_ID), "content_sha256": "abc", "metadata": {}}
    records = {
        candidate["direction"]: document_candidate_record(
            source=source,
            candidate_index=index,
            candidate=candidate,
            concepts=[],
            source_summary="s",
            segments_by_index={0: segment},
        )
        for index, candidate in enumerate(finalized["candidates"])
    }
    assert records["long"]["status"] == "draft"
    assert records["short"]["status"] == "needs_feature"
    assert (
        records["short"]["validation_summary"]["feature_gap"]["feature"]
        == SHORT_SIDE_FEATURE
    )
    assert records["long"]["hypothesis"]["pair_id"] == records["short"]["hypothesis"]["pair_id"]


# --- repository -----------------------------------------------------------------


class _FakeCursor:
    def __init__(self, rows=None) -> None:
        self.rows = list(rows or [])
        self.executed: list[tuple[str, Any]] = []
        self.many: list[tuple[str, list[Any]]] = []
        self.rowcount = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, sql, params=None):
        self.executed.append((" ".join(sql.split()), params))

    async def executemany(self, sql, params):
        self.many.append((" ".join(sql.split()), list(params)))

    async def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    async def fetchall(self):
        rows, self.rows = self.rows, []
        return rows


def _repository(rows=None):
    repository = PostgresResearchRepository(database_url="postgresql://fake")
    cursor = _FakeCursor(rows)

    class _Conn:
        def cursor(self):
            return cursor

    @asynccontextmanager
    async def connection():
        yield _Conn()

    repository._connection = connection  # type: ignore[method-assign]
    return repository, cursor


def test_save_candidates_stores_parked_summary_and_records_gap(monkeypatch) -> None:
    import app.services.research_repository as module

    async def no_name(conn, candidate_id):
        return None

    monkeypatch.setattr(module, "name_strategy_best_effort", no_name)
    long_c, short_c = _normalize(
        _raw("long", pair_id="t"), _raw("short", title="down", pair_id="t", operator="lt")
    )
    records = [_record(long_c, 0), _record(short_c, 1)]
    repository, cursor = _repository()
    asyncio.run(
        repository.save_strategy_candidates(source_id=SOURCE_ID, candidates=records)
    )
    (insert_sql, insert_rows), (gap_sql, gap_rows) = cursor.many
    assert "validation_summary" in insert_sql
    assert [row["status"] for row in insert_rows] == ["draft", "needs_feature"]
    assert insert_rows[1]["validation_summary"].obj["feature_gap"]["feature"] == (
        SHORT_SIDE_FEATURE
    )
    assert "insert into public.research_feature_gaps" in gap_sql
    assert f"'{SHORT_SIDE_GAP_CODE}'" in gap_sql
    assert "'external_gap'" in gap_sql
    assert "'short-side-park-v1'" in gap_sql
    assert "c.status = 'needs_feature'" in gap_sql
    assert [row["candidate_id"] for row in gap_rows] == [records[1]["id"]]
    assert gap_rows[0]["resolution"].obj["auto_repair"] is False


def test_validation_safety_net_records_gap_only_for_parked_summary() -> None:
    from app.services.research_direction import short_side_park_summary

    repository, cursor = _repository()
    cursor.rowcount = 1  # the candidate row was updated (not frozen)
    candidate_id = UUID("aaaaaaaa-0000-0000-0000-000000000001")
    asyncio.run(
        repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="needs_feature",
            validation_summary=short_side_park_summary(direction="short"),
        )
    )
    assert len(cursor.executed) == 2
    assert "insert into public.research_feature_gaps" in cursor.executed[1][0]
    repository, cursor = _repository()
    cursor.rowcount = 1
    asyncio.run(
        repository.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="needs_feature",
            validation_summary={"final_status": "needs_feature", "feature_gap": {"reason": "feature_support_required"}},
        )
    )
    assert len(cursor.executed) == 1


def _sql(method) -> str:
    return " ".join(inspect.getsource(method).split())


def test_claim_query_never_queues_parked_candidates() -> None:
    sql = _sql(PostgresResearchRepository.claim_candidate_validation_job)
    match = re.search(r"set status = 'queued_backtest'.*?status in \((.*?)\)", sql)
    assert match is not None
    assert "needs_feature" not in match.group(1)
    assert "'draft'" in match.group(1)


def test_feature_builder_and_reextraction_skip_parked_candidates() -> None:
    from app.services.research_direction import parked_short_side_sql

    assert "not ({_PARKED_C})" in _sql(
        PostgresResearchRepository.get_next_needs_feature_candidate
    )
    assert parked_short_side_sql("c") in _sql(
        PostgresResearchRepository.get_next_legacy_spec_ready_candidate
    )
    reextract = _sql(PostgresResearchRepository.queue_schema_reextraction)
    assert reextract.count(parked_short_side_sql()) == 2
    for method in (
        PostgresResearchRepository.list_capability_gap_observation_rows,
    ):
        assert "resolver_version = 'short-side-park-v1'" in _sql(method)


def test_feature_builder_queue_sql_is_valid_after_formatting() -> None:
    repository, cursor = _repository()
    asyncio.run(
        repository.get_next_needs_feature_candidate(
            registry_fingerprint="r", builder_version="b"
        )
    )
    ((sql, params),) = cursor.executed
    assert "'{feature_builder,registry_fingerprint}'" in sql
    assert (
        "not (coalesce(c.validation_summary #>> '{feature_gap,feature}', '') "
        "= 'short_side_execution')"
    ) in sql
    assert params == ("r", "b")


# --- Capability Center ----------------------------------------------------------

NOW = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)


def _gap_row(**overrides):
    row = {
        "candidate_id": "11111111-1111-1111-1111-111111111111",
        "candidate_title": "Turtle breakdown",
        "candidate_status": "needs_feature",
        "candidate_parked_feature": SHORT_SIDE_FEATURE,
        "research_source_id": "22222222-2222-2222-2222-222222222222",
        "source_type": "document",
        "normalized_feature_key": SHORT_SIDE_FEATURE,
        "gap_status": "blocked",
        "gap_domain": "external_gap",
        "gap_code": SHORT_SIDE_GAP_CODE,
        "last_seen_at": NOW - timedelta(hours=1),
        "first_seen_at": NOW - timedelta(hours=1),
        "missing_requirements": [
            {"key": "execution.short_side", "type": "capability", "role": "target"}
        ],
    }
    row.update(overrides)
    return row


def test_short_side_gap_is_an_external_capability_gap_never_auto_repaired() -> None:
    case = diagnose_capability_case(_gap_row(), now=NOW)
    assert case["problem"]["class"] == "missing_capability"
    assert case["problem"]["cause_code"] == "short_side_execution_missing"
    assert case["problem"]["certainty"] == "verified"
    assert case["problem"]["impact_code"] == "short_side_candidate_parked"
    assert case["workflow"]["status"] == "needs_external_development"
    assert case["workflow"]["waiting_on"] == "short_side_execution"
    assert case["workflow"]["script"] is None
    assert case["action"]["code"] == "build_short_side_execution"
    assert case["action"]["auto_repair_allowed_by_class"] is False
    issue = {"problem": case["problem"], "workflow": case["workflow"], "stale": False}
    analysis = {
        "status": "valid",
        "ai_suitable_for_auto_repair": True,
        "risk": "low",
        "scope": "small",
        "plan": {"files": ["backend/app/services/research_feature_builder.py"]},
    }
    assessment = assess_repair(analysis, issue=issue, agent_enabled=True, budget_usd=1.0)
    assert assessment["auto_repair_eligible"] is False
    assert "class_needs_human_decision" in assessment["reasons"]


def test_other_gaps_of_a_parked_candidate_wait_closed() -> None:
    case = diagnose_capability_case(
        _gap_row(
            normalized_feature_key="bull_trap_sequence",
            gap_code="CAPABILITY_MISSING",
            gap_status="reextract_required",
            missing_requirements=[
                {"key": "feature.bull_trap_sequence", "type": "capability", "role": "target"}
            ],
        ),
        now=NOW,
    )
    assert case["workflow"]["status"] == "closed_no_action"
    assert case["workflow"]["waiting_on"] == "candidate_parked_short_side"
    assert case["action"]["code"] == "candidate_parked_short_side"
    assert case["problem"]["severity"] == "none"


# --- migration ------------------------------------------------------------------


def test_migration_parks_only_pure_long_only_rejections() -> None:
    sql = MIGRATION.read_text(encoding="utf-8").lower()
    manifest = (MIGRATION.parent / "manifest.txt").read_text(encoding="utf-8")
    assert MIGRATION.name in manifest.splitlines()
    assert sql.strip().startswith("--")
    assert "begin;" in sql and sql.rstrip().endswith("commit;")
    assert "and status = 'rejected'" in sql
    assert "validation_summary ->> 'rejection_reason' = 'long_only_spot_adapter'" in sql
    assert "= '[\"long_only_spot_adapter\"]'::jsonb" in sql
    assert "set\n  status = 'needs_feature'" in sql
    assert "'previous_rejection_reason', 'long_only_spot_adapter'" in sql
    assert "- 'rejection_reason'" in sql
    assert "'feature', 'short_side_execution'" in sql
    assert "insert into public.research_feature_gaps" in sql
    assert "on conflict (candidate_id, normalized_feature_key) do nothing" in sql
    assert "'short_side_execution'" in sql and "'external_gap'" in sql
    assert "'short-side-park-v1'" in sql
    for forbidden in (
        "delete from",
        "truncate",
        "drop table",
        "update public.paper",
        "risk_guard",
        "champion",
    ):
        assert forbidden not in sql
