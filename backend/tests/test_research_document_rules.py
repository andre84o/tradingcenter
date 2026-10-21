"""Section-by-section rule extraction for PDF/EPUB sources
(docs/research-document-books.md)."""

from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from uuid import UUID, uuid4

import pytest

from app.ai.providers import ProviderResult
from app.config import Settings
from app.services.research_document_analysis import (
    BLOCKER_HYPOTHESIS,
    BLOCKER_PARAMETERS_MISSING,
    USER_NOTES_HEADER,
    ResearchDocumentError,
    build_document_review_evidence,
    build_section_evidence,
    document_candidate_record,
    figures_by_section,
    merge_section_results,
    numbers_in_text,
    section_fingerprint,
    validate_section_extraction,
)
from app.services.research_rules import candidate_record
from app.workers import research as research_worker

SOURCE_ID = UUID("11111111-2222-3333-4444-555555555555")
JOB_ID = UUID("99999999-8888-7777-6666-555555555555")

TEXTS = [
    "Chapter 7 Breakouts. Buy when the RSI(14) drops below 30 on the "
    "daily chart and the close is above the 200-day EMA.",
    "Volume confirmation. A breakout is real only when the RSI(14) drops "
    "below 30 on the daily chart and price closes above the 200-day EMA.",
    "Psychology. Trading is mostly about patience and discipline.",
]


def make_segment(index: int, text: str, **metadata) -> dict:
    return {
        "segment_index": index,
        "start_seconds": 0,
        "end_seconds": 0,
        "transcript": text,
        "visual_summary": metadata.pop("visual_summary", None),
        "concepts": [],
        "metadata": {
            "source_kind": "document",
            "format": "pdf",
            "locator": {
                "pdf": {"page_start": 40 + index, "page_end": 41 + index},
                "heading_path": ["Part II", f"Chapter {7 + index}"],
                "part": 1,
                "parts": 1,
            },
            "text_sha256": sha256(text.encode("utf-8")).hexdigest(),
            "split_version": "doc-split-v1",
            **metadata,
        },
    }


def rsi_rule(value=30, citations=None, feature="rsi_14") -> dict:
    return {
        "timeframe_minutes": 1440,
        "feature": feature,
        "operator": "lt",
        "value": value,
        "rationale": "book rule",
        "citations": citations or [],
        "evidence_type": "source_text",
    }


def book_candidate(index: int, quote: str, *, title="RSI dip", rules=None) -> dict:
    return {
        "title": title,
        "hypothesis": "Oversold RSI dips above the long EMA recover.",
        "direction": "long",
        "trading_style": "swing",
        "entry_rules": rules
        if rules is not None
        else [rsi_rule(citations=[{"segment_index": index, "quote": quote}])],
        "exit_rules": [],
        "risk_rules": {"max_hold_minutes": None},
        "required_features": [],
        "citations": [{"segment_index": index, "quote": quote}],
        "evidence_type": "source_text",
    }


# ---------------------------------------------------------------------------
# Fingerprint
# ---------------------------------------------------------------------------


def test_section_fingerprint_is_stable_and_tracks_real_inputs() -> None:
    segment = make_segment(0, TEXTS[0])
    base = section_fingerprint(segment, model="deepseek-flash")
    assert base == section_fingerprint(make_segment(0, TEXTS[0]), model="deepseek-flash")

    moved = make_segment(0, TEXTS[0])
    moved["metadata"]["char_start"] = 999
    moved["metadata"]["locator"]["heading_path"] = ["renamed"]
    assert section_fingerprint(moved, model="deepseek-flash") == base

    assert section_fingerprint(make_segment(0, TEXTS[1]), model="deepseek-flash") != base
    assert section_fingerprint(segment, model="other-model") != base
    assert section_fingerprint(segment, model="deepseek-flash", prompt_version="v9") != base
    assert section_fingerprint(segment, model="deepseek-flash", schema_version="x") != base
    with_figure = make_segment(0, TEXTS[0], visual_summary="A chart", vision_frame_ids=[5])
    assert section_fingerprint(with_figure, model="deepseek-flash") != base
    assert (
        section_fingerprint(segment, model="deepseek-flash", reextraction_token="r1")
        != base
    )


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------


def test_section_evidence_marks_locator_figures_and_user_notes() -> None:
    segment = make_segment(2, TEXTS[0])
    evidence = build_section_evidence(
        segment,
        figures={7: "Chart shows a breakout above 100"},
        user_notes="I trade this on BTC",
        max_chars=60000,
    )
    assert evidence.startswith("SECTION 2 [pages 42-43 | Part II > Chapter 9]")
    assert TEXTS[0] in evidence
    assert "VISUAL EVIDENCE" in evidence and "FIGURE 7:" in evidence
    assert USER_NOTES_HEADER in evidence


def test_section_evidence_never_truncates_silently() -> None:
    segment = make_segment(0, "word " * 5000)
    with pytest.raises(ResearchDocumentError, match="evidence limit"):
        build_section_evidence(segment, figures={}, user_notes="", max_chars=10000)


# ---------------------------------------------------------------------------
# Citations, parameters, hypotheses
# ---------------------------------------------------------------------------


def validate(candidates, *, index=0, text=TEXTS[0], figures=None, notes="") -> dict:
    return validate_section_extraction(
        {"source_summary": "s", "concepts": [], "candidates": candidates},
        segment=make_segment(index, text),
        figures=figures or {},
        user_notes=notes,
        max_candidates=6,
    )


def test_quote_present_with_other_whitespace_is_kept_and_absent_is_dropped() -> None:
    quote = "Buy when the RSI(14)\n  drops below 30 on the daily chart"
    candidate = book_candidate(0, quote)
    candidate["citations"].append({"segment_index": 0, "quote": "this sentence is not in the book"})
    candidate["citations"].append({"segment_index": 0, "quote": "buy when the rsi(14) drops"})
    result = validate([candidate])
    doc = result["candidates"][0]["document_evidence"]
    quotes = [item["quote"] for item in doc["citations"]]
    assert quotes == ["Buy when the RSI(14) drops below 30 on the daily chart"]
    assert doc["kind"] == "source_rule"
    assert doc["evidence_type"] == "source_text"


def test_figure_quote_is_checked_against_that_figures_stored_text() -> None:
    figures = {5: "Breakout above resistance at 120 with RSI below 30"}
    candidate = book_candidate(0, "x", rules=[])
    candidate["citations"] = [
        {"segment_index": 0, "figure_frame_id": 5, "quote": "RSI below 30"},
        {"segment_index": 0, "figure_frame_id": 6, "quote": "RSI below 30"},
    ]
    result = validate([candidate], text="Unrelated text only.", figures=figures)
    doc = result["candidates"][0]["document_evidence"]
    assert doc["citations"] == [
        {
            "segment_index": 0,
            "quote": "RSI below 30",
            "evidence_type": "visual",
            "figure_frame_id": 5,
        }
    ]
    assert doc["kind"] == "source_rule" and doc["evidence_type"] == "visual"


def test_stated_numbers_are_kept_and_unstated_numbers_are_removed() -> None:
    quote = "Buy when the RSI(14) drops below 30 on the daily chart"
    stated = rsi_rule(30, [{"segment_index": 0, "quote": quote}])
    guessed = rsi_rule(25, [{"segment_index": 0, "quote": quote}], feature="rsi_14")
    guessed["operator"] = "lte"
    candidate = book_candidate(0, quote, rules=[stated, guessed])
    result = validate([candidate])
    item = result["candidates"][0]
    doc = item["document_evidence"]
    assert item["entry_rules"] == [
        {k: v for k, v in stated.items() if k not in {"citations", "evidence_type"}}
    ]
    assert doc["parameters_stated"]["rsi_14.period"] == 14
    assert doc["parameters_stated"]["rsi_14.lt.value"] == 30
    assert "rsi_14.lte.value" in doc["parameters_missing"]
    moved = item["unresolved_rules"]["entry_rules"]
    assert moved and moved[0]["value"] is None
    assert BLOCKER_PARAMETERS_MISSING in doc["document_blockers"]
    assert item["feature_complete"] is False


def test_indicator_period_not_in_quote_is_missing() -> None:
    text = "Buy when RSI is oversold below 30."
    rule = rsi_rule(30, [{"segment_index": 0, "quote": "RSI is oversold below 30"}])
    result = validate([book_candidate(0, "RSI is oversold below 30", rules=[rule])], text=text)
    doc = result["candidates"][0]["document_evidence"]
    assert "rsi_14.period" in doc["parameters_missing"]
    assert doc["parameters_stated"] == {"rsi_14.lt.value": 30}
    assert result["candidates"][0]["entry_rules"] == []


def test_candidate_without_book_citation_is_a_hypothesis() -> None:
    candidate = book_candidate(0, "a quote the book never says", rules=[
        {
            "timeframe_minutes": 1440,
            "feature": "candle_color",
            "operator": "eq",
            "value": "bullish",
            "citations": [],
        }
    ])
    result = validate([candidate])
    item = result["candidates"][0]
    doc = item["document_evidence"]
    assert doc["kind"] == "hypothesis"
    assert doc["evidence_type"] == "ai_inference"
    assert BLOCKER_HYPOTHESIS in doc["document_blockers"]
    assert item["feature_complete"] is False


def test_user_notes_never_count_as_source_text_or_state_parameters() -> None:
    notes = "Use RSI 14 below 30 on BTC"
    rule = rsi_rule(30, [{"segment_index": None, "user_note": True, "quote": "RSI 14 below 30"}])
    candidate = book_candidate(0, "x", rules=[rule])
    candidate["citations"] = [{"segment_index": None, "user_note": True, "quote": "Use RSI 14"}]
    # The notes text is not in the section: a source_text claim on it is dropped.
    candidate["citations"].append({"segment_index": 0, "quote": "Use RSI 14 below 30"})
    result = validate([candidate], text="A chapter about patience.", notes=notes)
    doc = result["candidates"][0]["document_evidence"]
    assert doc["kind"] == "hypothesis"
    assert doc["user_notes_used"] is True
    assert doc["evidence_type"] == "user_note"
    assert {item["evidence_type"] for item in doc["citations"]} == {"user_note"}
    assert "rsi_14.period" in doc["parameters_missing"]


def test_numbers_in_text_reads_digits_and_words() -> None:
    values = numbers_in_text("wait three candles, RSI(14) below 30.5 and 1,000 shares")
    assert {Decimal(3), Decimal(14), Decimal("30.5"), Decimal(1000)} <= values


# ---------------------------------------------------------------------------
# Merge
# ---------------------------------------------------------------------------


def section_result(index: int, text: str, candidates: list[dict]) -> dict:
    result = validate(candidates, index=index, text=text)
    return result


def test_identical_rule_sets_merge_into_one_candidate_with_all_citations() -> None:
    first = section_result(0, TEXTS[0], [book_candidate(0, "Buy when the RSI(14) drops below 30")])
    second = section_result(
        1,
        TEXTS[1],
        [book_candidate(1, "the RSI(14) drops below 30", title="Volume RSI")],
    )
    merged = merge_section_results([second, first], max_candidates=24, document_title="Book")
    assert len(merged["candidates"]) == 1
    doc = merged["candidates"][0]["document_evidence"]
    assert doc["section_indexes"] == [0, 1]
    assert {item["segment_index"] for item in doc["citations"]} == {0, 1}
    assert merged["candidates"][0]["title"] == "RSI dip"  # first section wins
    assert merged["document_merge"]["candidates_before_cap"] == 1


def test_merge_caps_with_source_rules_first_and_more_citations_first() -> None:
    hypothesis = book_candidate(2, "not in book", title="Idea", rules=[
        {"timeframe_minutes": 60, "feature": "candle_color", "operator": "eq", "value": "bullish"}
    ])
    one_cite = book_candidate(0, "Buy when the RSI(14) drops below 30", title="One")
    two_cites = book_candidate(0, "Buy when the RSI(14) drops below 30", title="Two", rules=[
        rsi_rule(30, [{"segment_index": 0, "quote": "the close is above the 200-day EMA"}])
        | {"operator": "lte"}
    ])
    two_cites["citations"].append({"segment_index": 0, "quote": "on the daily chart"})
    results = [
        section_result(0, TEXTS[0], [one_cite, two_cites]),
        section_result(2, TEXTS[2] + " not in book", [hypothesis]),
    ]
    merged = merge_section_results(results, max_candidates=2)
    titles = [item["title"] for item in merged["candidates"]]
    assert titles == ["Two", "One"]
    assert merged["document_merge"]["candidates_dropped_by_cap"] == 1
    assert merged == merge_section_results(list(reversed(results)), max_candidates=2)


def test_document_candidate_record_keeps_critic_id_and_contract_evidence() -> None:
    result = section_result(0, TEXTS[0], [book_candidate(0, "Buy when the RSI(14) drops below 30")])
    merged = merge_section_results([result], max_candidates=24)
    candidate = merged["candidates"][0]
    source = {
        "id": str(SOURCE_ID),
        "content_sha256": "abc",
        "metadata": {"document": {"format": "pdf"}},
    }
    record = document_candidate_record(
        source=source,
        candidate_index=0,
        candidate=candidate,
        concepts=[],
        source_summary="s",
        segments_by_index={0: make_segment(0, TEXTS[0])},
    )
    plain = candidate_record(
        source_id=SOURCE_ID, candidate_index=0, candidate=candidate, concepts=[], source_summary="s"
    )
    assert record["id"] == plain["id"]
    evidence = record["evidence"]
    assert evidence["kind"] == "source_rule"
    assert evidence["document"] == {"source_id": str(SOURCE_ID), "content_sha256": "abc", "format": "pdf"}
    assert evidence["citations"][0]["locator"]["pdf"] == {"page_start": 40, "page_end": 41}
    assert evidence["citations"][0]["evidence_type"] == "source_text"
    assert evidence["user_notes_used"] is False
    assert set(evidence) >= {"parameters_stated", "parameters_missing", "review", "deterministic_testability"}


# ---------------------------------------------------------------------------
# Critic evidence
# ---------------------------------------------------------------------------


def test_review_evidence_uses_cited_sections_only_and_never_truncates() -> None:
    segments = [make_segment(i, text) for i, text in enumerate(TEXTS)]
    extracted = {
        "candidates": [
            {"document_evidence": {"citations": [{"segment_index": 1, "quote": "the RSI(14) drops"}]}}
        ]
    }
    evidence = build_document_review_evidence(
        extracted, segments=segments, figures={}, user_notes="", max_chars=60000
    )
    assert "SECTION 1 [" in evidence and TEXTS[1] in evidence
    assert TEXTS[0] not in evidence and TEXTS[2] not in evidence

    long_segments = [make_segment(0, "filler. " * 3000 + "the RSI(14) drops below 30. " + "tail. " * 3000)]
    extracted = {
        "candidates": [
            {"document_evidence": {"citations": [{"segment_index": 0, "quote": "the RSI(14) drops below 30."}]}}
        ]
    }
    excerpt = build_document_review_evidence(
        extracted, segments=long_segments, figures={}, user_notes="", max_chars=10000, excerpt_chars=500
    )
    assert excerpt.startswith("EXCERPTS:") and "EXCERPT chars" in excerpt
    with pytest.raises(ResearchDocumentError):
        build_document_review_evidence(
            extracted, segments=long_segments, figures={}, user_notes="", max_chars=1000, excerpt_chars=5000
        )


# ---------------------------------------------------------------------------
# Worker flow with a fake provider and a fake repository
# ---------------------------------------------------------------------------


class FakeProviders:
    def __init__(self, *, fail_on: set[int] | None = None, truncate_above: dict[int, int] | None = None,
                 truncate_first: dict[int, int] | None = None) -> None:
        # section index -> the first N answers for it hit the output limit
        self.truncate_first = dict(truncate_first or {})
        self.calls: list[int] = []
        self.fail_on = set(fail_on or ())
        # section index -> the answer hits the output limit while the
        # section text sent is longer than this many characters
        self.truncate_above = dict(truncate_above or {})
        self.sent_chars: list[tuple[int, int]] = []

    async def call(self, **kwargs) -> ProviderResult:
        assert kwargs["role"] == "research_rules"
        match = re.search(r"^SECTION (\d+) \[", kwargs["prompt"], re.MULTILINE)
        index = int(match.group(1))
        self.calls.append(index)
        if index in self.fail_on:
            raise TimeoutError("provider timed out")
        body = kwargs["prompt"].split("BOOK TEXT (cite with this segment_index):", 1)[1]
        self.sent_chars.append((index, len(body)))
        truncated_first = self.truncate_first.get(index, 0) > 0
        if truncated_first:
            self.truncate_first[index] -= 1
        if truncated_first or (index in self.truncate_above and len(body) > self.truncate_above[index]):
            return ProviderResult(
                role="research_rules", provider="deepseek", model="deepseek-flash",
                text='{"candidates": [', input_tokens=9000, output_tokens=16000, cached_tokens=0,
                search_queries=0, source_urls=[], estimated_cost_usd=Decimal("0.01"), finish_reason="length",
            )
        if index in (0, 1):
            quote = "the RSI(14) drops below 30"
            payload = {
                "source_summary": f"section {index}",
                "concepts": [{"name": "rsi_dip", "description": "RSI dip", "confidence": 0.7, "segment_indexes": [index]}],
                "candidates": [
                    book_candidate(index, quote, title="RSI dip 1")
                    if index == 1
                    else book_candidate(index, "RSI(14) drops below 30")
                ],
            }
        else:
            payload = {"source_summary": "no strategy", "concepts": [], "candidates": []}
        return ProviderResult(
            role="research_rules",
            provider="deepseek",
            model="deepseek-flash",
            text=json.dumps(payload),
            input_tokens=1000,
            output_tokens=500,
            cached_tokens=0,
            search_queries=0,
            source_urls=[],
            estimated_cost_usd=Decimal("0.001"),
            finish_reason="stop",
        )


class FakeRepository:
    def __init__(self, segments, *, daily_spent=Decimal("0"), source_spent=Decimal("0")) -> None:
        self.segments = segments
        self.rows: dict[UUID, dict] = {}
        self.ai_usage: list[dict] = []
        self.daily_spent = daily_spent
        self.source_spent = source_spent
        self.events: list[tuple] = []
        self.candidates: list[dict] = []
        self.owned = True
        self.extraction = None

    async def get_transcript_segments(self, *, job_id):
        return [dict(item) for item in self.segments]

    async def get_vision_frames(self, *, job_id):
        return []

    async def get_queued_schema_reextraction(self, **kwargs):
        return None

    async def settle_stale_document_reservations(self, *, source_id, analysis_kind):
        count = 0
        for row in self.rows.values():
            if row["reserved_cost_usd"] > 0:
                row["unsettled_cost_usd"] += row["reserved_cost_usd"]
                row["reserved_cost_usd"] = Decimal(0)
                row["status"] = "failed"
                count += 1
        return count

    async def list_document_section_analyses(self, *, source_id, analysis_kind):
        return [dict(row) for row in self.rows.values()]

    async def get_or_create_document_section_analysis(self, *, source_id, segment_index, analysis_kind, analysis_fingerprint):
        for row in self.rows.values():
            if (row["segment_index"], row["analysis_fingerprint"]) == (segment_index, analysis_fingerprint):
                return dict(row)
        row_id = uuid4()
        self.rows[row_id] = {
            "id": row_id,
            "segment_index": segment_index,
            "analysis_kind": analysis_kind,
            "analysis_fingerprint": analysis_fingerprint,
            "status": "pending",
            "attempt_count": 0,
            "reserved_cost_usd": Decimal(0),
            "unsettled_cost_usd": Decimal(0),
            "cost_usd": Decimal(0),
            "result": None,
        }
        return dict(self.rows[row_id])

    def _open(self):
        return sum(
            (row["reserved_cost_usd"] + row["unsettled_cost_usd"] for row in self.rows.values()),
            Decimal(0),
        )

    async def reserve_document_section_cost(self, *, analysis_id, source_id, amount, daily_limit, source_limit):
        recorded = sum((row["cost_usd"] for row in self.rows.values()), Decimal(0))
        daily_used = self.daily_spent + sum((u["cost_usd"] for u in self.ai_usage), Decimal(0)) + self._open()
        source_used = self.source_spent + recorded + self._open()
        outcome = {"reserved": False, "reason": None, "daily_used": daily_used, "daily_limit": daily_limit,
                   "source_used": source_used, "source_limit": source_limit}
        if source_used + amount > source_limit:
            outcome["reason"] = "source_cost_cap"
            return outcome
        if daily_used + amount > daily_limit:
            outcome["reason"] = "daily_cost_cap"
            return outcome
        row = self.rows[analysis_id]
        assert row["status"] != "completed"
        row["status"] = "reserved"
        row["reserved_cost_usd"] += amount
        row["attempt_count"] += 1
        outcome["reserved"] = True
        return outcome

    async def complete_document_section(self, *, analysis_id, job_id, result, reserved_amount, provider, model,
                                        input_tokens, output_tokens, cached_tokens, cost_usd, purpose="research_document_rules"):
        row = self.rows[analysis_id]
        self.ai_usage.append({"purpose": purpose, "cost_usd": Decimal(str(cost_usd)), "job_id": job_id})
        row.update(status="completed", result=json.loads(json.dumps(result, default=str)))
        row["cost_usd"] += Decimal(str(cost_usd))
        row["reserved_cost_usd"] = max(Decimal(0), row["reserved_cost_usd"] - reserved_amount)

    async def record_document_section_call(self, *, analysis_id, job_id, reserved_amount, usage,
                                           purpose="research_document_rules"):
        row = self.rows[analysis_id]
        assert row["status"] != "completed"
        self.ai_usage.append({"purpose": purpose, "cost_usd": Decimal(str(usage["cost_usd"])), "job_id": job_id})
        row["cost_usd"] += Decimal(str(usage["cost_usd"]))
        row["reserved_cost_usd"] = max(Decimal(0), row["reserved_cost_usd"] - reserved_amount)
        row["status"] = "pending"

    async def finish_document_section(self, *, analysis_id, status, result, error=None):
        row = self.rows[analysis_id]
        assert row["reserved_cost_usd"] == 0
        row.update(status=status, result=json.loads(json.dumps(result, default=str)), error=error)

    async def fail_document_section(self, *, analysis_id, reserved_amount, unsettled, error, job_id=None, usage=None,
                                    purpose="research_document_rules"):
        row = self.rows[analysis_id]
        if usage is not None:
            self.ai_usage.append({"purpose": purpose, "cost_usd": Decimal(str(usage["cost_usd"]))})
            row["cost_usd"] += Decimal(str(usage["cost_usd"]))
        if unsettled:
            row["unsettled_cost_usd"] += min(reserved_amount, row["reserved_cost_usd"])
        row["reserved_cost_usd"] = max(Decimal(0), row["reserved_cost_usd"] - reserved_amount)
        row["status"] = "failed"

    async def get_document_section_progress(self, *, source_id, analysis_kind):
        return {"cost_usd": sum((row["cost_usd"] for row in self.rows.values()), Decimal(0))}

    async def heartbeat_document_job(self, *, job_id, worker_id, lease_minutes, progress_pct, progress_detail):
        assert 70 <= progress_pct <= 90
        self.events.append(("heartbeat", progress_pct, progress_detail["document"]["status"],
                            progress_detail["document"]["sections_done"]))
        return self.owned

    async def pause_document_job_for_budget(self, *, job_id, source_id, available_at, progress_detail):
        self.events.append(("pause", available_at, progress_detail))

    async def fail_document_job(self, *, job_id, source_id, error, progress_detail):
        self.events.append(("fail_document", error, progress_detail))

    async def save_document_rule_extraction(self, *, source_id, payload):
        self.extraction = payload

    async def save_segment_concepts(self, *, job_id, concepts_by_segment):
        self.events.append(("concepts", sorted(concepts_by_segment)))

    async def save_strategy_candidates(self, *, source_id, candidates):
        self.candidates = candidates

    async def complete_rule_extraction(self, **kwargs):
        self.events.append(("complete", kwargs))

    async def complete_schema_reextraction(self, **kwargs):
        return 0

    async def fail_or_retry_job(self, **kwargs):
        self.events.append(("retry", kwargs["error"]))
        return "ready_for_analysis"

    async def fail_schema_reextraction(self, **kwargs):
        return None

    def kinds(self) -> list[str]:
        return [event[0] for event in self.events]


def settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


def run(repository, providers, *, now=None, **setting_overrides) -> int:
    job = {"id": str(JOB_ID), "attempt_count": 1}
    source = {
        "id": str(SOURCE_ID),
        "source_type": "document",
        "content_sha256": "f" * 64,
        "metadata": {"document": {"format": "pdf", "title": "Book"}, "input": {"manual_text": ""}},
    }
    return asyncio.run(
        research_worker._process_document_rule_extraction(
            repository=repository,
            settings=settings(**setting_overrides),
            worker_id="host-research",
            job=job,
            source=source,
            providers=providers,
            now=now,
        )
    )


def segments():
    return [make_segment(i, text) for i, text in enumerate(TEXTS)]


def test_worker_analyses_every_section_then_merges_and_completes() -> None:
    repository = FakeRepository(segments())
    providers = FakeProviders()
    assert run(repository, providers) == 1
    assert providers.calls == [0, 1, 2]
    assert [u["purpose"] for u in repository.ai_usage] == ["research_document_rules"] * 3
    assert repository.kinds().count("complete") == 1
    completion = [event for event in repository.events if event[0] == "complete"][0][1]
    assert completion["candidate_count"] == len(repository.candidates) == 1
    record = repository.candidates[0]
    assert record["evidence"]["kind"] == "source_rule"
    assert {c["segment_index"] for c in record["evidence"]["citations"]} == {0, 1}
    assert repository.extraction["candidates"][0]["document_evidence"]["section_indexes"] == [0, 1]
    heartbeats = [event for event in repository.events if event[0] == "heartbeat"]
    assert heartbeats[-1][1:] == (90, "completed", 3)
    assert all(row["reserved_cost_usd"] == 0 for row in repository.rows.values())


def test_worker_resumes_after_interruption_without_redoing_finished_sections() -> None:
    repository = FakeRepository(segments())
    first = FakeProviders(fail_on={1})
    assert run(repository, first) == 0
    assert first.calls == [0, 1]
    assert "complete" not in repository.kinds() and "retry" in repository.kinds()
    failed = [row for row in repository.rows.values() if row["segment_index"] == 1][0]
    assert failed["status"] == "failed" and failed["unsettled_cost_usd"] > 0  # outcome unknown

    second = FakeProviders()
    assert run(repository, second) == 1
    assert second.calls == [1, 2]
    assert len(repository.rows) == 3  # no duplicate section rows
    assert sorted(row["segment_index"] for row in repository.rows.values()) == [0, 1, 2]
    assert repository.kinds().count("complete") == 1


def test_stale_reservation_from_a_crash_becomes_unsettled_and_section_reruns() -> None:
    repository = FakeRepository(segments())
    assert run(repository, FakeProviders()) == 1
    row = [r for r in repository.rows.values() if r["segment_index"] == 2][0]
    row.update(status="reserved", reserved_cost_usd=Decimal("0.05"), result=None)
    providers = FakeProviders()
    assert run(repository, providers) == 1
    assert providers.calls == [2]
    assert row["unsettled_cost_usd"] == Decimal("0.05")


def test_daily_budget_pauses_until_next_utc_day_and_never_completes_partial() -> None:
    now = datetime(2026, 10, 21, 15, 30, tzinfo=timezone.utc)
    repository = FakeRepository(segments())
    probe = FakeRepository(segments())
    run(probe, FakeProviders())
    per_call = max(row["cost_usd"] for row in probe.rows.values())
    assert per_call > 0
    # No room left today for even one section reservation.
    repository.daily_spent = Decimal("1.00") - Decimal("0.0001")
    providers = FakeProviders()
    assert run(repository, providers, now=now, research_document_daily_cost_limit_usd=Decimal("1.00")) == 0
    assert providers.calls == []
    pause = [event for event in repository.events if event[0] == "pause"][0]
    assert pause[1] == datetime(2026, 10, 22, tzinfo=timezone.utc)
    assert pause[2]["document"]["status"] == "paused_budget"
    assert pause[2]["document"]["sections_total"] == 3
    assert "complete" not in repository.kinds()

    repository.daily_spent = Decimal(0)  # next UTC day
    resumed = FakeProviders()
    assert run(repository, resumed) == 1
    assert resumed.calls == [0, 1, 2]


def test_daily_budget_mid_book_keeps_finished_sections() -> None:
    repository = FakeRepository(segments())
    providers = FakeProviders()

    original = repository.reserve_document_section_cost
    calls = {"n": 0}

    async def reserve(**kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            return {"reserved": False, "reason": "daily_cost_cap"}
        return await original(**kwargs)

    repository.reserve_document_section_cost = reserve
    assert run(repository, providers) == 0
    assert providers.calls == [0]
    pause = [event for event in repository.events if event[0] == "pause"][0]
    assert pause[2]["document"]["sections_done"] == 1
    assert "complete" not in repository.kinds()

    repository.reserve_document_section_cost = original
    resumed = FakeProviders()
    assert run(repository, resumed) == 1
    assert resumed.calls == [1, 2]


def test_per_source_cap_fails_the_job_with_a_clear_error() -> None:
    repository = FakeRepository(segments(), source_spent=Decimal("3.00"))
    providers = FakeProviders()
    assert run(repository, providers) == 0
    assert providers.calls == []
    event = [event for event in repository.events if event[0] == "fail_document"][0]
    assert "RESEARCH_DOCUMENT_MAX_SOURCE_COST_USD" in event[1]
    assert event[2]["document"]["status"] == "source_cost_cap"
    assert "complete" not in repository.kinds()


def test_lost_lease_stops_without_completion() -> None:
    repository = FakeRepository(segments())
    repository.owned = False
    providers = FakeProviders()
    assert run(repository, providers) == 0
    assert providers.calls == [0]
    assert "complete" not in repository.kinds() and "retry" not in repository.kinds()


def test_figures_attach_by_frame_segment_index_and_vision_ids() -> None:
    segs = [make_segment(0, "a", vision_frame_ids=[3]), make_segment(1, "b")]
    frames = [
        {"id": 3, "metadata": {"vision": {"summary": "Chart A", "visible_text": ["RSI 30"]}}},
        {"id": 4, "metadata": {"segment_index": 1, "vision": {"summary": "Chart B"}}},
        {"id": 5, "metadata": {"segment_index": 1}},
    ]
    assert figures_by_section(segs, frames) == {0: {3: "Chart A\nRSI 30"}, 1: {4: "Chart B"}}


# ---------------------------------------------------------------------------
# Settings and SQL guards
# ---------------------------------------------------------------------------


def test_document_settings_defaults_and_validation() -> None:
    current = settings()
    assert current.research_document_daily_cost_limit_usd == Decimal("1.00")
    assert current.research_document_max_source_cost_usd == Decimal("3.00")
    assert current.research_document_max_candidates == 24
    for field, value in (
        ("research_document_daily_cost_limit_usd", Decimal("0")),
        ("research_document_max_source_cost_usd", Decimal("-1")),
        ("research_document_max_candidates", 0),
    ):
        with pytest.raises(ValueError):
            settings(**{field: value})


def test_candidate_validation_never_queues_document_hypotheses() -> None:
    import inspect

    from app.services.research_repository import PostgresResearchRepository

    sql = inspect.getsource(PostgresResearchRepository.claim_candidate_validation_job)
    assert BLOCKER_HYPOTHESIS in sql and BLOCKER_PARAMETERS_MISSING in sql


def test_document_reservation_in_postgres() -> None:
    dsn = os.getenv("TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("requires migrated isolated TEST_DATABASE_URL")
    from psycopg import AsyncConnection

    from app.services.research_repository import PostgresResearchRepository

    async def check() -> None:
        repo = PostgresResearchRepository(database_url=dsn)
        source_id = uuid4()
        async with await AsyncConnection.connect(dsn, autocommit=True) as conn:
            await conn.execute(
                "insert into public.research_sources (id, owner_user_id, source_type, status) "
                "values (%s, %s, 'document', 'processing')",
                (source_id, uuid4()),
            )
        try:
            first = await repo.get_or_create_document_section_analysis(
                source_id=source_id, segment_index=0, analysis_kind="rules", analysis_fingerprint="fp0"
            )
            again = await repo.get_or_create_document_section_analysis(
                source_id=source_id, segment_index=0, analysis_kind="rules", analysis_fingerprint="fp0"
            )
            assert first["id"] == again["id"]
            hold = await repo.reserve_document_section_cost(
                analysis_id=first["id"], source_id=source_id, amount=Decimal("0.4"),
                daily_limit=Decimal("100000"), source_limit=Decimal("1.0"),
            )
            assert hold["reserved"] is True
            second = await repo.get_or_create_document_section_analysis(
                source_id=source_id, segment_index=1, analysis_kind="rules", analysis_fingerprint="fp1"
            )
            blocked = await repo.reserve_document_section_cost(
                analysis_id=second["id"], source_id=source_id, amount=Decimal("0.7"),
                daily_limit=Decimal("100000"), source_limit=Decimal("1.0"),
            )
            assert blocked == blocked | {"reserved": False, "reason": "source_cost_cap"}
            await repo.complete_document_section(
                analysis_id=first["id"], job_id=None, result={"candidates": []},
                reserved_amount=Decimal("0.4"), provider="deepseek", model="deepseek-flash",
                input_tokens=1, output_tokens=1, cached_tokens=0, cost_usd=Decimal("0.01"),
            )
            hold = await repo.reserve_document_section_cost(
                analysis_id=second["id"], source_id=source_id, amount=Decimal("0.7"),
                daily_limit=Decimal("100000"), source_limit=Decimal("1.0"),
            )
            assert hold["reserved"] is True
            await repo.fail_document_section(
                analysis_id=second["id"], reserved_amount=Decimal("0.7"), unsettled=True, error="timeout"
            )
            progress = await repo.get_document_section_progress(source_id=source_id, analysis_kind="rules")
            assert progress["completed"] == 1 and progress["failed"] == 1
            assert progress["cost_usd"] == Decimal("0.01")
            assert progress["open_cost_usd"] == Decimal("0.7")
            daily = await repo.reserve_document_section_cost(
                analysis_id=second["id"], source_id=source_id, amount=Decimal("0.0001"),
                daily_limit=Decimal("0.00001"), source_limit=Decimal("100"),
            )
            assert daily["reason"] == "daily_cost_cap"
        finally:
            async with await AsyncConnection.connect(dsn, autocommit=True) as conn:
                await conn.execute(
                    "delete from public.ai_usage where purpose = 'research_document_rules' and research_job_id is null "
                    "and cost_usd = 0.01 and model = 'deepseek-flash' and input_tokens = 1"
                )
                await conn.execute("delete from public.research_sources where id = %s", (source_id,))

    asyncio.run(check())


def long_segments():
    paragraph = (
        "Psychology. Trading is mostly about patience and discipline, and a "
        "trader who waits for the setup does better than one who chases. "
    ) * 6
    long_text = "\n\n".join([paragraph] * 12)
    assert len(long_text) > 6000
    return [make_segment(0, TEXTS[0]), make_segment(1, TEXTS[1]), make_segment(2, long_text)]


def test_section_over_the_output_limit_is_split_not_retried() -> None:
    repository = FakeRepository(long_segments())
    providers = FakeProviders(truncate_first={2: 1})
    assert run(repository, providers) == 1
    # whole section once (cut at the output limit), then its two halves
    assert providers.calls == [0, 1, 2, 2, 2]
    sent = [chars for index, chars in providers.sent_chars if index == 2]
    assert sent[0] > max(sent[1:])
    # every call, including the truncated one, is recorded once
    assert len(repository.ai_usage) == 5
    row = next(r for r in repository.rows.values() if r["segment_index"] == 2)
    assert row["status"] == "completed"
    assert [part["analysis_part"] for part in row["result"]["parts"]] == ["1/1.a", "1/1.b"]
    assert row["reserved_cost_usd"] == 0
    sections = repository.extraction["document_sections"]
    assert sections["analysis_complete"] is True and sections["sections_skipped"] == []
    assert repository.kinds().count("complete") == 1


def test_section_still_too_long_after_splitting_is_skipped_and_book_marked_incomplete() -> None:
    repository = FakeRepository(long_segments())
    providers = FakeProviders(truncate_above={2: 0})
    assert run(repository, providers) == 1
    # whole section, first half, first quarter: then the depth limit stops it
    assert providers.calls.count(2) == 3
    row = next(r for r in repository.rows.values() if r["segment_index"] == 2)
    assert row["status"] == "skipped"
    assert "output_token_limit" in row["error"]
    sections = repository.extraction["document_sections"]
    assert sections["analysis_complete"] is False
    assert sections["sections_skipped"] == [2]
    assert sections["sections_analysed"] == 2
    # a resumed run never sends the skipped section again
    again = FakeProviders(truncate_above={2: 0})
    run(repository, again)
    assert 2 not in again.calls


def test_split_section_text_keeps_every_character() -> None:
    from app.services.research_document_analysis import split_section_text

    text = "\n\n".join(f"Paragraph {i}. " + "word " * 120 for i in range(10))
    halves = split_section_text(text)
    assert halves is not None
    assert halves[0] + halves[1] == text
    assert abs(len(halves[0]) - len(halves[1])) < len(text) // 3
    assert split_section_text("short text") is None
