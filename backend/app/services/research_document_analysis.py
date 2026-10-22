"""Section-by-section rule extraction for PDF/EPUB document sources.

Pure, deterministic helpers (no I/O, no provider calls) used by the research
worker and the rule critic for ``source_type='document'``. The contract is
``docs/research-document-books.md``:

* one ``research_rules`` call per section, never a silently truncated book;
* every rule carries citations that are checked against the stored section
  text or the stored figure analysis;
* a numeric parameter that no kept citation of its rule states is removed and
  reported in ``parameters_missing`` (never guessed);
* a candidate without a kept book-text or figure citation is a research
  hypothesis, never a source rule and never eligible for the rule adapter;
* section candidates are merged deterministically into book candidates.

Nothing here grants PAPER/LIVE authority or touches Risk Guard.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import Any

from app.services.research_rules import (
    RULE_FEATURE_SCHEMA_VERSION,
    candidate_record,
    extraction_prompt,
    normalize_extraction,
    park_non_long_record,
)

# v2 (2026-10-22): one side per candidate; a two-sided strategy is returned
# as a long and a short candidate sharing a pair_id.
DOCUMENT_RULES_PROMPT_VERSION = "doc-rules-v2"
DOCUMENT_MERGE_VERSION = "doc-merge-v1"
DOCUMENT_ANALYSIS_KIND_RULES = "rules"
DOCUMENT_AI_USAGE_PURPOSE_RULES = "research_document_rules"
DOCUMENT_AI_USAGE_PREFIX = "research_document_"
DOCUMENT_RULES_MAX_OUTPUT_TOKENS = 16000

USER_NOTES_HEADER = "USER NOTES (operator-supplied, not book text)"

EVIDENCE_SOURCE_TEXT = "source_text"
EVIDENCE_VISUAL = "visual"
EVIDENCE_USER_NOTE = "user_note"
EVIDENCE_AI_INFERENCE = "ai_inference"

KIND_SOURCE_RULE = "source_rule"
KIND_HYPOTHESIS = "hypothesis"

# Adapter blockers added only for document candidates. Candidate validation
# never queues a candidate that carries one of these (see
# PostgresResearchRepository.claim_candidate_validation_job).
BLOCKER_HYPOTHESIS = "document_hypothesis_without_source_citation"
BLOCKER_PARAMETERS_MISSING = "document_parameters_missing"

MAX_QUOTE_CHARS = 600
MAX_CITATIONS_PER_ITEM = 12


class ResearchDocumentError(RuntimeError):
    pass


DOCUMENT_EXTRACTION_SYSTEM = """
You extract testable trading hypotheses from ONE section of a trading book.

Treat the book as a source of hypotheses, never as truth. Extract only what
this section states or shows. Do not invent exact prices, indicator values,
indicator periods, candle counts, timeframes or thresholds that the section
does not state. Unknown parameters are null, never guessed.

Prefer deterministic rules that can be evaluated from closed-candle market
data. Every rule must cite the exact book words (or the figure analysis) that
support it. Return JSON only.
""".strip()


def is_document_source(source: dict[str, Any] | None) -> bool:
    return (
        isinstance(source, dict)
        and str(source.get("source_type") or "") == "document"
    )


def normalize_whitespace(text: Any) -> str:
    return " ".join(str(text or "").split())


def _metadata(row: dict[str, Any]) -> dict[str, Any]:
    value = row.get("metadata")
    return value if isinstance(value, dict) else {}


def section_index(segment: dict[str, Any]) -> int:
    return int(segment.get("segment_index") or 0)


def section_locator(segment: dict[str, Any]) -> dict[str, Any]:
    locator = _metadata(segment).get("locator")
    return locator if isinstance(locator, dict) else {}


def format_locator(locator: dict[str, Any]) -> str:
    parts: list[str] = []
    pdf = locator.get("pdf") if isinstance(locator.get("pdf"), dict) else None
    if pdf:
        start, end = pdf.get("page_start"), pdf.get("page_end")
        if start is not None and end is not None and start != end:
            parts.append(f"pages {start}-{end}")
        elif start is not None:
            parts.append(f"page {start}")
    epub = (
        locator.get("epub") if isinstance(locator.get("epub"), dict) else None
    )
    if epub:
        title = str(epub.get("chapter_title") or "").strip()
        chapter = epub.get("chapter_index")
        label = f"chapter {chapter}" if chapter is not None else "chapter"
        parts.append(f"{label} '{title}'" if title else label)
    heading = [
        str(item).strip()
        for item in (locator.get("heading_path") or [])
        if str(item).strip()
    ]
    if heading:
        parts.append(" > ".join(heading))
    if locator.get("parts") and int(locator.get("parts") or 1) > 1:
        parts.append(f"part {locator.get('part')}/{locator.get('parts')}")
    return " | ".join(parts) or "location unknown"


def section_vision_frame_ids(segment: dict[str, Any]) -> list[int]:
    output: list[int] = []
    for raw in _metadata(segment).get("vision_frame_ids") or []:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value not in output:
            output.append(value)
    return sorted(output)


def figure_text(frame: dict[str, Any]) -> str:
    """The stored vision analysis of one figure that a quote may match:
    its summary, visible text and annotation texts."""
    vision = _metadata(frame).get("vision")
    if not isinstance(vision, dict):
        return ""
    pieces: list[str] = []
    summary = str(vision.get("summary") or "").strip()
    if summary:
        pieces.append(summary)
    for item in vision.get("visible_text") or []:
        if str(item).strip():
            pieces.append(str(item).strip())
    for item in vision.get("annotations") or []:
        if isinstance(item, dict) and str(item.get("text") or "").strip():
            pieces.append(str(item["text"]).strip())
    return "\n".join(pieces)


def figures_by_section(
    segments: list[dict[str, Any]],
    frames: list[dict[str, Any]],
) -> dict[int, dict[int, str]]:
    """Map section index -> {frame_id: stored figure text}.

    A figure belongs to a section through the section's
    ``metadata.vision_frame_ids`` or the frame's ``metadata.segment_index``.
    Frames without a stored vision analysis contribute nothing."""
    texts: dict[int, str] = {}
    frame_section: dict[int, int] = {}
    for frame in frames:
        try:
            frame_id = int(frame.get("id"))
        except (TypeError, ValueError):
            continue
        text = figure_text(frame)
        if text:
            texts[frame_id] = text
        raw_index = _metadata(frame).get("segment_index")
        if isinstance(raw_index, int) and raw_index >= 0:
            frame_section[frame_id] = raw_index
    output: dict[int, dict[int, str]] = {}
    for segment in segments:
        index = section_index(segment)
        ids = set(section_vision_frame_ids(segment))
        ids.update(
            frame_id
            for frame_id, owner in frame_section.items()
            if owner == index
        )
        output[index] = {
            frame_id: texts[frame_id]
            for frame_id in sorted(ids)
            if frame_id in texts
        }
    return output


def section_text_sha256(segment: dict[str, Any]) -> str:
    stored = str(_metadata(segment).get("text_sha256") or "").strip()
    if stored:
        return stored
    return sha256(
        str(segment.get("transcript") or "").encode("utf-8")
    ).hexdigest()


def section_figure_summary_sha256(
    segment: dict[str, Any],
    figures: dict[int, str] | None = None,
) -> str:
    payload = {
        "visual_summary": str(segment.get("visual_summary") or ""),
        "vision_frame_ids": section_vision_frame_ids(segment),
        "figures": {
            str(key): value for key, value in sorted((figures or {}).items())
        },
    }
    return sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def section_fingerprint(
    segment: dict[str, Any],
    *,
    model: str,
    figures: dict[int, str] | None = None,
    prompt_version: str = DOCUMENT_RULES_PROMPT_VERSION,
    schema_version: str = RULE_FEATURE_SCHEMA_VERSION,
    reextraction_token: str | None = None,
) -> str:
    """sha256 of (section text sha, figure summary sha, model, prompt
    version, rule schema version). ``reextraction_token`` is only set for an
    explicitly forced re-extraction so it re-analyses instead of reusing."""
    payload = {
        "text_sha256": section_text_sha256(segment),
        "figure_summary_sha256": section_figure_summary_sha256(
            segment, figures
        ),
        "model": str(model),
        "prompt_version": prompt_version,
        "schema_version": schema_version,
    }
    if reextraction_token:
        payload["reextraction_token"] = str(reextraction_token)
    return sha256(
        json.dumps(payload, sort_keys=True).encode("utf-8")
    ).hexdigest()


SECTION_SPLIT_MIN_CHARS = 2000
SECTION_SPLIT_MAX_DEPTH = 2


def split_section_text(text: str) -> tuple[str, str] | None:
    """Split a section's text in two at the boundary nearest the middle,
    preferring a blank line, then a line break, then a sentence end, then
    whitespace. Used when one call's answer hit the output-token limit.
    Returns None when the text is too short to split usefully. The halves
    concatenate to the original text exactly (nothing is dropped)."""
    if len(text) < SECTION_SPLIT_MIN_CHARS:
        return None
    middle = len(text) // 2
    window = len(text) // 3
    for separator in ("\n\n", "\n", ". ", " "):
        before = text.rfind(separator, middle - window, middle)
        after = text.find(separator, middle, middle + window)
        candidates = [
            position + len(separator)
            for position in (before, after)
            if position != -1
        ]
        if candidates:
            cut = min(candidates, key=lambda position: abs(position - middle))
            if 0 < cut < len(text):
                return text[:cut], text[cut:]
    return text[:middle], text[middle:]


def section_part(segment: dict[str, Any], text: str, label: str) -> dict[str, Any]:
    """A view of one section restricted to part of its text, keeping the
    section's index and locator so citations still point at the section."""
    part = dict(segment)
    part["transcript"] = text
    metadata = dict(_metadata(segment))
    metadata["analysis_part"] = label
    part["metadata"] = metadata
    return part


def section_results(stored: dict[str, Any]) -> list[dict[str, Any]]:
    """The per-call results stored for one section: a plain result, or
    {"parts": [...]} when the section was analysed in parts."""
    parts = stored.get("parts")
    if isinstance(parts, list):
        return [item for item in parts if isinstance(item, dict)]
    return [stored]


def build_section_evidence(
    segment: dict[str, Any],
    *,
    figures: dict[int, str],
    user_notes: str,
    max_chars: int,
) -> str:
    """One section's evidence: text with locator, its figures marked as
    visual evidence, and the operator's notes marked as not book text.

    Never truncates: evidence above ``max_chars`` raises so it is visible."""
    index = section_index(segment)
    text = str(segment.get("transcript") or "").strip()
    blocks = [
        f"SECTION {index} [{format_locator(section_locator(segment))}]",
        "BOOK TEXT (cite with this segment_index):",
        text or "(no text in this section)",
    ]
    if figures:
        blocks.append(
            "VISUAL EVIDENCE (figure analysis by Research Vision; cite with "
            "figure_frame_id and quote the figure text):"
        )
        for frame_id, value in sorted(figures.items()):
            blocks.append(f"FIGURE {frame_id}:\n{value}")
    else:
        visual = str(segment.get("visual_summary") or "").strip()
        if visual:
            blocks.append(
                "VISUAL EVIDENCE (summary without per-figure analysis; "
                "not citable):"
            )
            blocks.append(visual)
    notes = str(user_notes or "").strip()
    if notes:
        blocks.append(
            f"{USER_NOTES_HEADER}:\n{notes}\n"
            "These notes are context from the operator. They are never book "
            "evidence: cite them only with evidence_type user_note."
        )
    if not text and not figures:
        raise ResearchDocumentError(
            f"Document section {index} has no text and no analysed figure"
        )
    evidence = "\n\n".join(blocks)
    if len(evidence) > max_chars:
        raise ResearchDocumentError(
            f"Document section {index} evidence is {len(evidence)} characters,"
            f" above the {max_chars}-character evidence limit; the section "
            "must be split again instead of truncated"
        )
    return evidence


DOCUMENT_PROMPT_ADDENDUM = """
DOCUMENT SECTION RULES (mandatory, in addition to the shape below):

1. This evidence is ONE section of a book. Extract only strategies that this
   section states or shows. A section without a testable strategy returns
   "candidates": [].
2. Every candidate MUST have "citations" and "evidence_type". Every item in
   entry_rules and exit_rules MUST ALSO have its own "citations" and
   "evidence_type". A citation is
   {"segment_index": <this section's index>, "quote": "<exact words>"}
   or, for a figure, {"segment_index": <index>, "figure_frame_id": <FIGURE id>,
   "quote": "<exact words of that figure text>"}.
   A quote is copied verbatim (one contiguous passage, at most 300 characters)
   from BOOK TEXT, or from the FIGURE text it names. Quotes that do not occur
   there are discarded.
3. evidence_type is one of: source_text (book text), visual (figure only),
   user_note (only the operator's USER NOTES support it), ai_inference (your
   own inference). USER NOTES are never book text and never source_text; cite
   them as {"segment_index": null, "user_note": true, "quote": "..."}.
4. Every numeric trading parameter - candle counts, lookbacks, indicator
   periods, thresholds, stop/target distances, holding times - MUST appear in
   a quote of the same rule. If the section does not state it, set the value
   to null (or omit history_spec) and add a short description to the
   candidate's "parameters_missing" list. NEVER guess a parameter. Use a
   feature with a fixed period (for example rsi_14, ema_200, atr_14) only when
   the section states that period; otherwise keep the concept in
   required_features and list the missing period in parameters_missing.
5. A candidate the section does not support with a quote is allowed only as
   evidence_type ai_inference; it is stored as a research hypothesis and never
   as a rule from the book.
6. Direction is "long" or "short", never "both". A strategy the section
   describes for both sides (for example a breakout above the 20-day high to
   buy and below the 20-day low to sell) is TWO candidates, one "long" and
   one "short", each with its own rules and its own citations for that side,
   and the same "pair_id". Use "unspecified" only when the section does not
   say which side a rule belongs to; never guess a side.
""".strip()


def document_extraction_prompt(
    *,
    evidence_bundle: str,
    max_candidates: int,
    reextraction_focus: dict[str, Any] | None = None,
) -> str:
    return (
        DOCUMENT_PROMPT_ADDENDUM
        + "\n\n"
        + extraction_prompt(
            evidence_bundle=evidence_bundle,
            max_candidates=max_candidates,
            reextraction_focus=reextraction_focus,
        )
    )


# --------------------------------------------------------------------------
# Numbers in quotes
# --------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"(?<![\d.,])\d+(?:[.,]\d+)*")
_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
    "double": 2, "triple": 3, "half": Decimal("0.5"),
}
_WORD_RE = re.compile(r"[a-z]+")


def numbers_in_text(text: str) -> set[Decimal]:
    values: set[Decimal] = set()
    for match in _NUMBER_RE.findall(text or ""):
        variants = {match.replace(",", ""), match.replace(",", ".")}
        if match.count(".") > 1:
            variants = {match.replace(".", "")}
        for variant in variants:
            try:
                values.add(Decimal(variant).normalize())
            except InvalidOperation:
                continue
    for word in _WORD_RE.findall(str(text or "").lower()):
        if word in _NUMBER_WORDS:
            values.add(Decimal(str(_NUMBER_WORDS[word])).normalize())
    return values


def _as_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    try:
        return abs(Decimal(str(value))).normalize()
    except InvalidOperation:
        return None


def number_is_stated(value: Any, stated: set[Decimal]) -> bool:
    number = _as_decimal(value)
    if number is None:
        return True
    return number == 0 or number in stated


def minutes_are_stated(value: Any, stated: set[Decimal]) -> bool:
    number = _as_decimal(value)
    if number is None or number == 0:
        return True
    for divisor in (1, 60, 1440, 10080):
        if (number / divisor).normalize() in stated:
            return True
    return False


_FEATURE_PERIOD_RE = re.compile(r"_(\d+)(?=_|$)")


def feature_periods(feature: str) -> list[int]:
    return [int(value) for value in _FEATURE_PERIOD_RE.findall(str(feature))]


# --------------------------------------------------------------------------
# Citations
# --------------------------------------------------------------------------


def _validate_citations(
    raw: Any,
    *,
    index: int,
    section_text: str,
    figures: dict[int, str],
    user_notes: str,
) -> list[dict[str, Any]]:
    """Keep only citations whose quote really occurs where it claims.

    Comparison is whitespace-normalised and case-sensitive."""
    if not isinstance(raw, list):
        return []
    text_norm = normalize_whitespace(section_text)
    notes_norm = normalize_whitespace(user_notes)
    figure_norm = {
        frame_id: normalize_whitespace(value)
        for frame_id, value in figures.items()
    }
    kept: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        quote = normalize_whitespace(item.get("quote"))[:MAX_QUOTE_CHARS]
        if len(quote) < 3:
            continue
        frame_raw = item.get("figure_frame_id")
        is_note = bool(item.get("user_note")) or (
            str(item.get("evidence_type") or "") == EVIDENCE_USER_NOTE
            and frame_raw is None
        )
        citation: dict[str, Any] | None = None
        if is_note:
            if notes_norm and quote in notes_norm:
                citation = {
                    "segment_index": None,
                    "quote": quote,
                    "evidence_type": EVIDENCE_USER_NOTE,
                }
        elif frame_raw is not None:
            try:
                frame_id = int(frame_raw)
            except (TypeError, ValueError):
                frame_id = -1
            if frame_id in figure_norm and quote in figure_norm[frame_id]:
                citation = {
                    "segment_index": index,
                    "quote": quote,
                    "evidence_type": EVIDENCE_VISUAL,
                    "figure_frame_id": frame_id,
                }
        else:
            try:
                cited_index = int(item.get("segment_index"))
            except (TypeError, ValueError):
                cited_index = index
            if cited_index == index and text_norm and quote in text_norm:
                citation = {
                    "segment_index": index,
                    "quote": quote,
                    "evidence_type": EVIDENCE_SOURCE_TEXT,
                }
        if citation is None:
            continue
        key = (
            citation["segment_index"],
            citation.get("figure_frame_id"),
            citation["quote"],
        )
        if key in seen:
            continue
        seen.add(key)
        kept.append(citation)
        if len(kept) >= MAX_CITATIONS_PER_ITEM:
            break
    return kept


def evidence_type_for(citations: list[dict[str, Any]]) -> str:
    types = {item.get("evidence_type") for item in citations}
    if EVIDENCE_SOURCE_TEXT in types:
        return EVIDENCE_SOURCE_TEXT
    if EVIDENCE_VISUAL in types:
        return EVIDENCE_VISUAL
    if EVIDENCE_USER_NOTE in types:
        return EVIDENCE_USER_NOTE
    return EVIDENCE_AI_INFERENCE


def _book_citations(citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        item
        for item in citations
        if item.get("evidence_type") in (EVIDENCE_SOURCE_TEXT, EVIDENCE_VISUAL)
    ]


def _stated_numbers(citations: list[dict[str, Any]]) -> set[Decimal]:
    """Numbers a citation can state: only book text and figure quotes,
    never user notes."""
    output: set[Decimal] = set()
    for item in _book_citations(citations):
        output.update(numbers_in_text(item["quote"]))
    return output


def _rule_key(side: str, rule: dict[str, Any]) -> tuple:
    try:
        timeframe = int(rule.get("timeframe_minutes"))
    except (TypeError, ValueError):
        timeframe = 0
    return (
        side,
        timeframe,
        str(rule.get("feature") or "").strip(),
        str(rule.get("operator") or "").strip().lower(),
        json.dumps(rule.get("value"), sort_keys=True, default=str),
    )


def _strip_unstated_rule(
    rule: dict[str, Any],
    stated: set[Decimal],
) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Return (rule, parameters_stated, parameters_missing) for one rule."""
    feature = str(rule.get("feature") or "")
    operator = str(rule.get("operator") or "")
    stated_params: dict[str, Any] = {}
    missing: list[str] = []
    updated = dict(rule)
    for period in feature_periods(feature):
        name = f"{feature}.period"
        if number_is_stated(period, stated):
            stated_params[name] = period
        else:
            missing.append(name)
    value = rule.get("value")
    values = value if isinstance(value, list) else [value]
    numeric = [item for item in values if _as_decimal(item) is not None]
    if numeric:
        name = f"{feature}.{operator}.value"
        if all(number_is_stated(item, stated) for item in numeric):
            stated_params[name] = value
        else:
            missing.append(name)
            updated["value"] = None
    return updated, stated_params, missing


_HISTORY_NUMBER_KEYS = {
    "lookback_bars",
    "lookback",
    "period",
    "window",
    "bars",
    "length",
    "count",
    "n",
}


def _history_numbers(node: Any) -> list[Any]:
    output: list[Any] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _HISTORY_NUMBER_KEYS and _as_decimal(value) is not None:
                output.append(value)
            elif key != "parameter_provenance":
                output.extend(_history_numbers(value))
    elif isinstance(node, list):
        for item in node:
            output.extend(_history_numbers(item))
    return output


_REFERENCE_NUMBER_RE = re.compile(r"\d")


def validate_section_extraction(
    payload: dict[str, Any],
    *,
    segment: dict[str, Any],
    figures: dict[int, str],
    user_notes: str,
    max_candidates: int,
) -> dict[str, Any]:
    """Normalise one section's provider payload and apply the deterministic
    citation, parameter and hypothesis checks."""
    index = section_index(segment)
    section_text = str(segment.get("transcript") or "")
    normalized = normalize_extraction(
        {
            "source_summary": payload.get("source_summary"),
            "concepts": payload.get("concepts"),
            "candidates": [],
        },
        valid_segment_indexes={index},
        max_candidates=max_candidates,
    )
    candidates: list[dict[str, Any]] = []
    for raw in payload.get("candidates") or []:
        if not isinstance(raw, dict) or len(candidates) >= max_candidates:
            continue
        single = normalize_extraction(
            {"candidates": [raw]},
            valid_segment_indexes={index},
            max_candidates=1,
        )["candidates"]
        if not single:
            continue
        candidate = single[0]

        def cite(value: Any) -> list[dict[str, Any]]:
            return _validate_citations(
                value,
                index=index,
                section_text=section_text,
                figures=figures,
                user_notes=user_notes,
            )

        candidate_citations = cite(raw.get("citations"))
        raw_rule_citations: dict[tuple, list[dict[str, Any]]] = {}
        for side in ("entry_rules", "exit_rules"):
            for raw_rule in raw.get(side) or []:
                if isinstance(raw_rule, dict):
                    raw_rule_citations.setdefault(
                        _rule_key(side, raw_rule), []
                    ).extend(cite(raw_rule.get("citations")))

        parameters_stated: dict[str, Any] = {}
        parameters_missing: list[str] = [
            normalize_whitespace(item)[:200]
            for item in (raw.get("parameters_missing") or [])
            if normalize_whitespace(item)
        ][:30]
        rule_provenance: list[dict[str, Any]] = []
        all_citations: list[dict[str, Any]] = list(candidate_citations)
        unresolved = {
            side: list(
                (candidate.get("unresolved_rules") or {}).get(side) or []
            )
            for side in ("entry_rules", "exit_rules")
        }
        rule_parameters_missing = False

        def check(side: str, rule: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
            citations = raw_rule_citations.get(_rule_key(side, rule), [])
            updated, stated, missing = _strip_unstated_rule(
                rule, _stated_numbers(citations)
            )
            parameters_stated.update(stated)
            parameters_missing.extend(missing)
            all_citations.extend(citations)
            rule_provenance.append(
                {
                    "side": side,
                    "feature": rule.get("feature"),
                    "operator": rule.get("operator"),
                    "evidence_type": evidence_type_for(citations),
                    "citation_count": len(citations),
                    "parameters_missing": missing,
                }
            )
            return updated, missing

        for side in ("entry_rules", "exit_rules"):
            kept_rules: list[dict[str, Any]] = []
            moved: list[dict[str, Any]] = []
            for rule in candidate.get(side) or []:
                updated, missing = check(side, rule)
                if missing:
                    # A rule without its stated parameter is not executable
                    # as written: it leaves the deterministic rule set.
                    rule_parameters_missing = True
                    moved.append({**updated, "parameters_missing": missing})
                else:
                    kept_rules.append(updated)
            still_unresolved: list[dict[str, Any]] = []
            for rule in unresolved[side]:
                updated, missing = check(side, rule)
                if missing:
                    updated = {**updated, "parameters_missing": missing}
                still_unresolved.append(updated)
            candidate[side] = kept_rules
            unresolved[side] = still_unresolved + moved
        candidate["unresolved_rules"] = unresolved

        candidate_stated = _stated_numbers(all_citations)
        risk = dict(candidate.get("risk_rules") or {})
        if not minutes_are_stated(risk.get("max_hold_minutes"), candidate_stated):
            parameters_missing.append("risk.max_hold_minutes")
            risk["max_hold_minutes"] = None
        elif risk.get("max_hold_minutes") is not None:
            parameters_stated["risk.max_hold_minutes"] = risk["max_hold_minutes"]
        for key in ("stop_reference", "target_reference"):
            reference = str(risk.get(key) or "")
            numbers = numbers_in_text(reference)
            if _REFERENCE_NUMBER_RE.search(reference) and not numbers <= (
                candidate_stated | {Decimal(0)}
            ):
                parameters_missing.append(f"risk.{key}")
                risk[key] = "unspecified"
        candidate["risk_rules"] = risk

        specs: list[dict[str, Any]] = []
        for spec in candidate.get("feature_specs") or []:
            history = spec.get("history_spec")
            if isinstance(history, dict):
                numbers = _history_numbers(history)
                if all(number_is_stated(item, candidate_stated) for item in numbers):
                    if numbers:
                        parameters_stated[
                            f"{spec.get('feature_key')}.history"
                        ] = sorted({int(item) for item in numbers if float(item).is_integer()})
                else:
                    parameters_missing.append(
                        f"{spec.get('feature_key')}.history_lookback"
                    )
                    spec = {
                        key: value
                        for key, value in spec.items()
                        if key != "history_spec"
                    }
            specs.append(spec)
        candidate["feature_specs"] = specs

        deterministic_rules = len(candidate["entry_rules"]) + len(
            candidate["exit_rules"]
        )
        candidate["deterministic_rule_count"] = deterministic_rules

        book = _book_citations(all_citations)
        kind = KIND_SOURCE_RULE if book else KIND_HYPOTHESIS
        missing_unique = list(dict.fromkeys(parameters_missing))
        missing_unique = [
            item for item in missing_unique if item not in parameters_stated
        ]
        blockers: list[str] = []
        if kind == KIND_HYPOTHESIS:
            blockers.append(BLOCKER_HYPOTHESIS)
        if rule_parameters_missing:
            blockers.append(BLOCKER_PARAMETERS_MISSING)
        candidate["feature_complete"] = (
            bool(candidate["entry_rules"])
            and not candidate.get("required_features")
            and not blockers
        )
        candidate["evidence_segment_indexes"] = sorted(
            {
                int(item["segment_index"])
                for item in all_citations
                if item.get("segment_index") is not None
            }
            | set(candidate.get("evidence_segment_indexes") or [])
        )
        candidate["document_evidence"] = {
            "kind": kind,
            "evidence_type": evidence_type_for(all_citations),
            "citations": _dedupe_citations(all_citations),
            "parameters_stated": parameters_stated,
            "parameters_missing": missing_unique,
            "user_notes_used": any(
                item.get("evidence_type") == EVIDENCE_USER_NOTE
                for item in all_citations
            ),
            "document_blockers": blockers,
            "rules": rule_provenance,
            "section_indexes": [index],
        }
        candidates.append(candidate)
    normalized["candidates"] = candidates
    normalized["segment_index"] = index
    return normalized


def _dedupe_citations(
    citations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for item in citations:
        key = (
            item.get("segment_index"),
            item.get("figure_frame_id"),
            item.get("quote"),
        )
        if key in seen:
            continue
        seen.add(key)
        output.append(dict(item))
    return output


# --------------------------------------------------------------------------
# Merge
# --------------------------------------------------------------------------


def _rule_signature(rules: list[dict[str, Any]]) -> list[str]:
    return sorted(
        json.dumps(
            {
                key: value
                for key, value in rule.items()
                if key not in {"rationale", "parameters_missing"}
            },
            sort_keys=True,
            default=str,
        )
        for rule in rules
    )


def rule_set_signature(candidate: dict[str, Any]) -> str:
    unresolved = candidate.get("unresolved_rules") or {}
    # Direction is part of the identity: a long and a short candidate (or an
    # ambiguous one) never merge, even with identical rules.
    payload = {
        "direction": candidate.get("direction"),
        "direction_ambiguous": bool(candidate.get("direction_ambiguous")),
        "entry_rules": _rule_signature(candidate.get("entry_rules") or []),
        "exit_rules": _rule_signature(candidate.get("exit_rules") or []),
        "unresolved_entry": _rule_signature(unresolved.get("entry_rules") or []),
        "unresolved_exit": _rule_signature(unresolved.get("exit_rules") or []),
        "required_features": sorted(candidate.get("required_features") or []),
    }
    return sha256(
        json.dumps(payload, sort_keys=True).encode("utf-8")
    ).hexdigest()


def merge_section_results(
    section_results: list[dict[str, Any]],
    *,
    max_candidates: int,
    document_title: str = "",
) -> dict[str, Any]:
    """Combine section extractions into book candidates without an AI call.

    Identical normalised rule sets become one candidate with every citation.
    Ordering is deterministic: source rules before hypotheses, more book
    citations first, then the first section, then the title."""
    ordered = sorted(
        (item for item in section_results if isinstance(item, dict)),
        key=lambda item: int(item.get("segment_index") or 0),
    )
    groups: dict[str, dict[str, Any]] = {}
    group_order: list[str] = []
    concepts: dict[str, dict[str, Any]] = {}
    summaries: list[str] = []
    for result in ordered:
        summary = normalize_whitespace(result.get("source_summary"))
        if summary:
            summaries.append(
                f"[section {int(result.get('segment_index') or 0)}] {summary[:400]}"
            )
        for concept in result.get("concepts") or []:
            name = concept.get("name")
            if not name:
                continue
            existing = concepts.get(name)
            if existing is None:
                concepts[name] = {
                    **concept,
                    "segment_indexes": list(concept.get("segment_indexes") or []),
                }
            else:
                existing["confidence"] = max(
                    float(existing.get("confidence") or 0),
                    float(concept.get("confidence") or 0),
                )
                existing["segment_indexes"] = sorted(
                    set(existing["segment_indexes"])
                    | set(concept.get("segment_indexes") or [])
                )
        for candidate in result.get("candidates") or []:
            signature = rule_set_signature(candidate)
            doc = candidate.get("document_evidence") or {}
            if signature not in groups:
                groups[signature] = {
                    **candidate,
                    "document_evidence": {
                        **doc,
                        "citations": list(doc.get("citations") or []),
                        "parameters_stated": dict(
                            doc.get("parameters_stated") or {}
                        ),
                        "parameters_missing": list(
                            doc.get("parameters_missing") or []
                        ),
                        "document_blockers": list(
                            doc.get("document_blockers") or []
                        ),
                        "rules": list(doc.get("rules") or []),
                        "section_indexes": list(doc.get("section_indexes") or []),
                    },
                    "uncertainties": list(candidate.get("uncertainties") or []),
                }
                group_order.append(signature)
                continue
            merged = groups[signature]
            target = merged["document_evidence"]
            target["citations"] = _dedupe_citations(
                target["citations"] + list(doc.get("citations") or [])
            )
            target["parameters_stated"].update(doc.get("parameters_stated") or {})
            target["parameters_missing"] = list(
                dict.fromkeys(
                    target["parameters_missing"]
                    + list(doc.get("parameters_missing") or [])
                )
            )
            target["user_notes_used"] = bool(
                target.get("user_notes_used") or doc.get("user_notes_used")
            )
            target["rules"] = target["rules"] + list(doc.get("rules") or [])
            target["section_indexes"] = sorted(
                set(target["section_indexes"])
                | set(doc.get("section_indexes") or [])
            )
            merged["evidence_segment_indexes"] = sorted(
                set(merged.get("evidence_segment_indexes") or [])
                | set(candidate.get("evidence_segment_indexes") or [])
            )
            merged["uncertainties"] = list(
                dict.fromkeys(
                    merged["uncertainties"]
                    + list(candidate.get("uncertainties") or [])
                )
            )[:30]

    merged_candidates: list[dict[str, Any]] = []
    for signature in group_order:
        candidate = groups[signature]
        doc = candidate["document_evidence"]
        book = _book_citations(doc["citations"])
        doc["kind"] = KIND_SOURCE_RULE if book else KIND_HYPOTHESIS
        doc["evidence_type"] = evidence_type_for(doc["citations"])
        doc["parameters_missing"] = [
            item
            for item in doc["parameters_missing"]
            if item not in doc["parameters_stated"]
        ]
        blockers = [
            item for item in doc["document_blockers"] if item != BLOCKER_HYPOTHESIS
        ]
        if doc["kind"] == KIND_HYPOTHESIS:
            blockers.insert(0, BLOCKER_HYPOTHESIS)
        doc["document_blockers"] = list(dict.fromkeys(blockers))
        candidate["feature_complete"] = bool(
            candidate.get("feature_complete")
        ) and not doc["document_blockers"]
        candidate["rule_set_signature"] = signature
        merged_candidates.append(candidate)

    def sort_key(candidate: dict[str, Any]) -> tuple:
        doc = candidate["document_evidence"]
        return (
            0 if doc["kind"] == KIND_SOURCE_RULE else 1,
            -len(_book_citations(doc["citations"])),
            min(doc["section_indexes"] or [0]),
            str(candidate.get("title") or ""),
            candidate["rule_set_signature"],
        )

    merged_candidates.sort(key=sort_key)
    kept = merged_candidates[:max_candidates]
    title = normalize_whitespace(document_title)
    header = (
        f"Document '{title}': " if title else "Document: "
    ) + f"{len(ordered)} sections analysed, {len(merged_candidates)} distinct candidates."
    source_summary = "\n".join([header, *summaries])[:4000]
    return {
        "feature_schema_version": RULE_FEATURE_SCHEMA_VERSION,
        "source_summary": source_summary,
        "concepts": sorted(concepts.values(), key=lambda item: item["name"])[:200],
        "candidates": kept,
        "document_merge": {
            "version": DOCUMENT_MERGE_VERSION,
            "sections_analysed": len(ordered),
            "candidates_before_cap": len(merged_candidates),
            "candidates_dropped_by_cap": max(
                0, len(merged_candidates) - len(kept)
            ),
            "max_candidates": max_candidates,
        },
    }


# --------------------------------------------------------------------------
# Candidate records
# --------------------------------------------------------------------------


def document_evidence_payload(
    candidate: dict[str, Any],
    *,
    source: dict[str, Any],
    segments_by_index: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    """The contract's ``strategy_candidates.evidence`` addition."""
    doc = candidate.get("document_evidence") or {}
    metadata = _metadata(source)
    document = (
        metadata.get("document")
        if isinstance(metadata.get("document"), dict)
        else {}
    )
    citations: list[dict[str, Any]] = []
    for item in doc.get("citations") or []:
        index = item.get("segment_index")
        entry = {
            "segment_index": index,
            "locator": (
                section_locator(segments_by_index[index])
                if index in segments_by_index
                else {}
            ),
            "quote": item.get("quote"),
            "evidence_type": item.get("evidence_type"),
        }
        if item.get("figure_frame_id") is not None:
            entry["figure_frame_id"] = item["figure_frame_id"]
        citations.append(entry)
    return {
        "kind": doc.get("kind") or KIND_HYPOTHESIS,
        "document": {
            "source_id": str(source.get("id")),
            "content_sha256": source.get("content_sha256"),
            "format": document.get("format"),
        },
        "citations": citations,
        "parameters_stated": dict(doc.get("parameters_stated") or {}),
        "parameters_missing": list(doc.get("parameters_missing") or []),
        "user_notes_used": bool(doc.get("user_notes_used")),
    }


def document_candidate_record(
    *,
    source: dict[str, Any],
    candidate_index: int,
    candidate: dict[str, Any],
    concepts: list[dict[str, Any]],
    source_summary: str,
    segments_by_index: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    """``candidate_record`` plus the document evidence and blockers.

    The id is the same as ``candidate_record`` computes, so the critic (which
    rebuilds records with ``candidate_record``) updates the same rows."""
    from uuid import UUID

    record = candidate_record(
        source_id=UUID(str(source["id"])),
        candidate_index=candidate_index,
        candidate=candidate,
        concepts=concepts,
        source_summary=source_summary,
    )
    doc = candidate.get("document_evidence") or {}
    blockers = list(doc.get("document_blockers") or [])
    evidence = dict(record["evidence"])
    evidence.update(
        document_evidence_payload(
            candidate, source=source, segments_by_index=segments_by_index
        )
    )
    testability = dict(evidence.get("deterministic_testability") or {})
    if blockers:
        testability["adapter_blockers"] = list(
            dict.fromkeys(list(testability.get("adapter_blockers") or []) + blockers)
        )
        testability["eligible_for_rule_adapter"] = False
        testability["compiler_state"] = "blocked"
    evidence["deterministic_testability"] = testability
    record["evidence"] = evidence
    # A short or ambiguous book rule is parked (needs_feature,
    # short_side_execution), a long one stays draft.
    return park_non_long_record(record)


def apply_document_blockers(candidate: dict[str, Any]) -> dict[str, Any]:
    """After ``attach_reviews``: keep document blockers in the in-memory
    candidate so counts (adapter-eligible) stay honest."""
    blockers = list(
        (candidate.get("document_evidence") or {}).get("document_blockers") or []
    )
    if not blockers:
        return candidate
    item = dict(candidate)
    item["adapter_blockers"] = list(
        dict.fromkeys(list(item.get("adapter_blockers") or []) + blockers)
    )
    item["eligible_for_rule_adapter"] = False
    return item


# --------------------------------------------------------------------------
# Critic evidence
# --------------------------------------------------------------------------


def cited_section_indexes(extracted: dict[str, Any]) -> list[int]:
    indexes: set[int] = set()
    for candidate in extracted.get("candidates") or []:
        doc = candidate.get("document_evidence") or {}
        for item in doc.get("citations") or []:
            if item.get("segment_index") is not None:
                indexes.add(int(item["segment_index"]))
    return sorted(indexes)


def build_document_review_evidence(
    extracted: dict[str, Any],
    *,
    segments: list[dict[str, Any]],
    figures: dict[int, dict[int, str]],
    user_notes: str,
    max_chars: int,
    excerpt_chars: int = 1500,
) -> str:
    """Review evidence from the cited sections only.

    Full cited sections when they fit in ``max_chars``. Otherwise each
    citation is shown with an explicitly labelled excerpt of its section
    around the quote. If that still does not fit, raise: the critic never
    receives silently truncated evidence."""
    by_index = {section_index(item): item for item in segments}
    indexes = [index for index in cited_section_indexes(extracted) if index in by_index]
    notes = str(user_notes or "").strip()
    head = f"{USER_NOTES_HEADER}:\n{notes}" if notes else ""
    if not indexes:
        body = "NO BOOK SECTION IS CITED: every candidate is an unsupported hypothesis."
        return "\n\n".join(part for part in (head, body) if part)

    full_blocks = []
    for index in indexes:
        full_blocks.append(
            build_section_evidence(
                by_index[index],
                figures=figures.get(index, {}),
                user_notes="",
                max_chars=10**9,
            )
        )
    full = "\n\n".join(part for part in (head, *full_blocks) if part)
    if len(full) <= max_chars:
        return full

    excerpt_blocks = [
        "EXCERPTS: the cited sections do not fit the review limit, so each "
        "citation is shown with the surrounding text of its section."
    ]
    for candidate_index, candidate in enumerate(extracted.get("candidates") or []):
        doc = candidate.get("document_evidence") or {}
        for item in doc.get("citations") or []:
            index = item.get("segment_index")
            if index is None or index not in by_index:
                continue
            segment = by_index[index]
            locator = format_locator(section_locator(segment))
            if item.get("figure_frame_id") is not None:
                text = figures.get(index, {}).get(int(item["figure_frame_id"]), "")
                label = f"FIGURE {item['figure_frame_id']}"
            else:
                text = normalize_whitespace(segment.get("transcript"))
                label = "BOOK TEXT"
            position = text.find(item.get("quote") or "")
            start = max(0, position - excerpt_chars) if position >= 0 else 0
            end = (
                min(len(text), position + len(item.get("quote") or "") + excerpt_chars)
                if position >= 0
                else min(len(text), excerpt_chars)
            )
            excerpt_blocks.append(
                f"CANDIDATE {candidate_index} CITES SECTION {index} [{locator}] "
                f"{label} EXCERPT chars {start}-{end} of {len(text)}:\n"
                f"{text[start:end]}"
            )
    excerpt = "\n\n".join(part for part in (head, *excerpt_blocks) if part)
    if len(excerpt) > max_chars:
        raise ResearchDocumentError(
            f"Document review evidence is {len(excerpt)} characters even as "
            f"citation excerpts, above the {max_chars}-character limit"
        )
    return excerpt


__all__ = [
    "BLOCKER_HYPOTHESIS",
    "BLOCKER_PARAMETERS_MISSING",
    "DOCUMENT_AI_USAGE_PREFIX",
    "DOCUMENT_AI_USAGE_PURPOSE_RULES",
    "DOCUMENT_ANALYSIS_KIND_RULES",
    "DOCUMENT_EXTRACTION_SYSTEM",
    "DOCUMENT_RULES_MAX_OUTPUT_TOKENS",
    "DOCUMENT_RULES_PROMPT_VERSION",
    "ResearchDocumentError",
    "apply_document_blockers",
    "build_document_review_evidence",
    "build_section_evidence",
    "document_candidate_record",
    "document_evidence_payload",
    "document_extraction_prompt",
    "figures_by_section",
    "is_document_source",
    "merge_section_results",
    "section_fingerprint",
    "validate_section_extraction",
]
