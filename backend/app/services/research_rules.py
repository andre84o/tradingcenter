from __future__ import annotations

import json
import re
from hashlib import sha256
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from app.ai.providers import AIProviderClient, ProviderResult
from app.services.research_direction import (
    is_parked_direction,
    normalize_direction,
    normalize_pair_key,
    pair_id_for,
    short_side_park_summary,
)


class ResearchRuleError(RuntimeError):
    pass


RULE_FEATURE_SCHEMA_VERSION = "price-action-v2"


SUPPORTED_TIMEFRAMES = {
    1,
    5,
    15,
    30,
    60,
    180,
    240,
    1440,
}
SUPPORTED_OPERATORS = {
    "gt",
    "gte",
    "lt",
    "lte",
    "eq",
    "between",
}
SUPPORTED_FEATURES = {
    "close_price",
    "rsi_14",
    "rsi_7",
    "rsi_9",
    "rsi_10",
    "rsi_12",
    "ema_200",
    "ema_200_distance_pct",
    "ema_20",
    "ema_50",
    "ema_50_distance_pct",
    "adx_14",
    "plus_di_14",
    "minus_di_14",
    "choppiness_14",
    "ema_200_warmup_complete",
    "sma_200",
    "sma_200_distance_pct",
    "sma_200_warmup_complete",
    "bollinger_middle_20",
    "bollinger_upper_20",
    "bollinger_lower_20",
    "bollinger_bandwidth_pct",
    "bollinger_breakout_up",
    "bollinger_breakout_down",
    "volume_ratio_20",
    "macd",
    "macd_signal",
    "macd_histogram",
    "atr_14",
    "vwap_20",
    "momentum_10_pct",
    "volatility_20_pct",
    "support_20",
    "resistance_20",
    "order_book_imbalance",
    "score",
    "bias",
    "nearest_support",
    "nearest_support_strength",
    "nearest_support_distance_pct",
    "nearest_resistance",
    "nearest_resistance_strength",
    "nearest_resistance_distance_pct",
    "nearest_resistance_distance_atr",
    "candle_open",
    "candle_high",
    "candle_low",
    "candle_close",
    "candle_body_size",
    "candle_body_pct",
    "candle_range",
    "candle_range_pct",
    "body_to_range_ratio",
    "doji_ratio",
    "candle_color",
    "candle_direction",
    "consecutive_color_count",
    "consecutive_direction_count",
    "consecutive_candle_size",
    "swing_high",
    "previous_swing_high",
    "swing_low",
    "previous_swing_low",
    "higher_high",
    "higher_low",
    "lower_high",
    "lower_low",
    "equal_highs",
    "equal_lows",
    "structure_direction",
    "trend_direction",
    "market_structure",
    "range_high",
    "range_low",
    "support_resistance",
    "atr_contraction",
    "atr_expansion",
    "atr_contraction_ratio",
    "rsi_divergence",
    "fair_value_gap",
    "liquidity_sweep_reclaim",
    "liquidity_sweep_low",
    "liquidity_sweep_rejection",
    "liquidity_sweep_high",
    "breakout_retest_confirmation",
    "breakout_retest_level",
    "market_structure_shift_bullish",
    "market_structure_shift_higher_low",
    "market_structure_shift_break_level",
    "market_structure_shift_bearish",
    "market_structure_shift_lower_high",
    "market_structure_shift_bearish_break_level",
    # Smart Money Concepts (owner decision 2026-10-27; price_action.py,
    # compute_smart_money_features): structure breaks, fair value gap
    # zones, order blocks and the dealing range.
    "break_of_structure",
    "change_of_character",
    "structure_break_level",
    "bullish_fvg_low",
    "bullish_fvg_high",
    "bullish_fvg_age_bars",
    "price_in_bullish_fvg",
    "bearish_fvg_low",
    "bearish_fvg_high",
    "bearish_fvg_age_bars",
    "price_in_bearish_fvg",
    "bullish_order_block_low",
    "bullish_order_block_high",
    "bullish_order_block_age_bars",
    "price_in_bullish_order_block",
    "bearish_order_block_low",
    "bearish_order_block_high",
    "bearish_order_block_age_bars",
    "price_in_bearish_order_block",
    "dealing_range_low",
    "dealing_range_high",
    "equilibrium",
    "dealing_range_position_pct",
    "in_discount",
    "in_premium",
}

FEATURE_VALUE_GUIDANCE = {
    "candle_color": "bullish|bearish|neutral",
    "candle_direction": "bullish|bearish|neutral",
    "consecutive_candle_size": "growing|shrinking|flat|mixed|unknown",
    "structure_direction": "uptrend|downtrend|range|mixed|unknown",
    "trend_direction": "uptrend|downtrend|range|mixed|unknown",
    "market_structure": "uptrend|downtrend|range|mixed|unknown",
    "support_resistance": "both|support_only|resistance_only|none",
    "higher_high": "boolean",
    "higher_low": "boolean",
    "lower_high": "boolean",
    "lower_low": "boolean",
    "equal_highs": "boolean",
    "equal_lows": "boolean",
    "atr_contraction": "boolean",
    "atr_expansion": "boolean",
    "ema_200_warmup_complete": "boolean",
    "sma_200_warmup_complete": "boolean",
    "bollinger_breakout_up": "boolean",
    "bollinger_breakout_down": "boolean",
    "rsi_divergence": "bullish|bearish|none|unknown",
    "fair_value_gap": "bullish|bearish|none",
    "liquidity_sweep_reclaim": "boolean",
    "liquidity_sweep_rejection": "boolean",
    "breakout_retest_confirmation": "boolean",
    "market_structure_shift_bullish": "boolean",
    "market_structure_shift_bearish": "boolean",
    "break_of_structure": "bullish|bearish|none",
    "change_of_character": "bullish|bearish|none",
    "price_in_bullish_fvg": "boolean",
    "price_in_bearish_fvg": "boolean",
    "price_in_bullish_order_block": "boolean",
    "price_in_bearish_order_block": "boolean",
    "in_discount": "boolean",
    "in_premium": "boolean",
}
# Legacy reference only: extraction now emits exactly one side per
# candidate (see app.services.research_direction.normalize_direction).
SUPPORTED_DIRECTIONS = {
    "long",
    "short",
    "both",
}
SUPPORTED_STYLES = {
    "day",
    "swing",
    "unspecified",
}


EXTRACTION_SYSTEM = """
You extract testable trading hypotheses from a research-video evidence bundle.

Treat the video as a source of hypotheses, never as truth. Preserve uncertainty
and contradictions. Do not invent exact prices, indicator values, timeframes,
or rules that are not supported by the transcript/visual evidence.

Prefer deterministic rules that can be evaluated from closed-candle market
data. Every rule must identify a timeframe, feature, operator, value, and why
the source evidence supports it. If the source describes a useful concept that
cannot yet be represented by an available deterministic feature, include that
concept in required_features instead of pretending it is already implemented.

Return JSON only.
""".strip()


REVIEW_SYSTEM = """
You are an independent reviewer of trading hypotheses extracted from a video.

Do not improve the strategy by adding your own trading knowledge. Review only
whether each candidate is supported by the supplied source evidence, whether
it overclaims, contradicts itself, or leaves important rules underspecified.
A polished trading idea can still be weak evidence. Return JSON only.
""".strip()


def _strip_json_fence(text: str) -> str:
    value = text.strip()
    fence = chr(96) * 3
    if value.startswith(fence):
        value = re.sub(
            r"^" + re.escape(fence) + r"(?:json)?\s*",
            "",
            value,
            flags=re.IGNORECASE,
        )
        value = re.sub(
            r"\s*" + re.escape(fence) + r"$",
            "",
            value,
        )
    return value.strip()


def parse_json_payload(text: str) -> dict[str, Any]:
    cleaned = _strip_json_fence(text)

    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        payload = None

    if isinstance(payload, dict):
        return payload

    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char != "{":
            continue
        try:
            candidate, _ = decoder.raw_decode(
                cleaned[index:]
            )
        except json.JSONDecodeError:
            continue
        if isinstance(candidate, dict):
            return candidate

    raise ResearchRuleError(
        "Rule provider returned invalid or truncated JSON"
    )


def build_evidence_bundle(
    segments: list[dict[str, Any]],
    *,
    max_chars: int,
    source_notes: str = "",
) -> str:
    if max_chars < 1000:
        raise ValueError(
            "max_chars must be at least 1000"
        )

    parts: list[str] = []
    used = 0

    notes = source_notes.strip()
    if notes:
        block = (
            "SOURCE NOTES (user-provided context; not independently "
            "verified):\n"
            f"{notes}\n"
        )
        block = block[:max_chars]
        parts.append(block)
        used += len(block)

    for segment in segments:
        transcript = str(
            segment.get("transcript") or ""
        ).strip()
        visual = str(
            segment.get("visual_summary") or ""
        ).strip()
        if not transcript and not visual:
            continue

        metadata = (
            segment.get("metadata")
            if isinstance(
                segment.get("metadata"),
                dict,
            )
            else {}
        )
        source_kind = str(
            metadata.get("source_kind") or ""
        )
        manual_text = bool(
            metadata.get("manual_text")
        )
        transcript_limit = (
            12000
            if manual_text
            else 900
        )
        visual_limit = (
            4000
            if source_kind == "image"
            else 900
        )

        index = int(
            segment.get("segment_index") or 0
        )
        start = float(
            segment.get("start_seconds") or 0
        )
        end = float(
            segment.get("end_seconds") or start
        )
        block = (
            f"SEGMENT {index} [{start:.1f}-{end:.1f}s]\n"
            f"TRANSCRIPT_OR_NOTES: "
            f"{transcript[:transcript_limit] or '(none)'}\n"
            f"VISUAL_EVIDENCE: "
            f"{visual[:visual_limit] or '(none)'}\n"
        )
        remaining = max_chars - used
        if remaining <= 0:
            break
        if len(block) > remaining:
            block = block[:remaining]
        parts.append(block)
        used += len(block)

    if not parts:
        raise ResearchRuleError(
            "Research source has no transcript/visual evidence"
        )
    return "\n".join(parts)


def build_reextraction_focus(
    candidate: dict[str, Any] | None,
) -> dict[str, Any]:
    """Build a compact, evidence-preserving focus for feature re-extraction."""

    if not isinstance(candidate, dict):
        return {}

    genome = (
        candidate.get("genome")
        if isinstance(candidate.get("genome"), dict)
        else {}
    )
    rule_spec = (
        genome.get("rule_spec")
        if isinstance(genome.get("rule_spec"), dict)
        else {}
    )
    evidence = (
        candidate.get("evidence")
        if isinstance(candidate.get("evidence"), dict)
        else {}
    )
    validation_summary = (
        candidate.get("validation_summary")
        if isinstance(candidate.get("validation_summary"), dict)
        else {}
    )
    feature_builder = (
        evidence.get("feature_builder")
        if isinstance(evidence.get("feature_builder"), dict)
        else validation_summary.get("feature_builder")
        if isinstance(validation_summary.get("feature_builder"), dict)
        else {}
    )

    def feature_key(value: Any) -> str:
        return re.sub(
            r"[^a-z0-9_]+",
            "_",
            str(value or "")
            .strip()
            .lower()
            .replace("-", "_"),
        ).strip("_")

    resolutions = {
        feature_key(item.get("feature_key")): item
        for item in (feature_builder.get("resolutions") or [])
        if isinstance(item, dict)
        and feature_key(item.get("feature_key"))
    }
    unresolved = (
        rule_spec.get("unresolved_rules")
        if isinstance(rule_spec.get("unresolved_rules"), dict)
        else {}
    )
    rules_by_feature: dict[str, list[dict[str, Any]]] = {}
    for side in ("entry_rules", "exit_rules"):
        for rule in unresolved.get(side) or []:
            if not isinstance(rule, dict):
                continue
            key = feature_key(rule.get("feature"))
            if not key:
                continue
            rules_by_feature.setdefault(key, []).append(
                {
                    "side": side,
                    "timeframe_minutes": rule.get("timeframe_minutes"),
                    "operator": rule.get("operator"),
                    "value": rule.get("value"),
                    "rationale": str(rule.get("rationale") or "")[:1000],
                }
            )

    features: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in rule_spec.get("required_features") or []:
        key = feature_key(raw)
        if not key or key in seen:
            continue
        seen.add(key)
        resolution = resolutions.get(key) or {}
        spec = (
            resolution.get("spec")
            if isinstance(resolution.get("spec"), dict)
            else {}
        )
        source_indexes: set[int] = set()
        for item in resolution.get("source_evidence") or []:
            if not isinstance(item, dict):
                continue
            for raw_index in item.get("segment_indexes") or []:
                if isinstance(raw_index, int) and raw_index >= 0:
                    source_indexes.add(raw_index)

        features.append(
            {
                "feature_key": str(raw)[:200],
                "canonical_feature": str(
                    resolution.get("canonical_feature") or key
                )[:200],
                "prior_status": str(
                    resolution.get("status") or ""
                )[:100],
                "prior_reason": str(
                    resolution.get("reason") or ""
                )[:300],
                "prior_mode": str(spec.get("mode") or "")[:100],
                "required_context": [
                    str(value)[:300]
                    for value in (spec.get("required_context") or [])
                    if str(value).strip()
                ][:20],
                "source_evidence_segment_indexes": sorted(source_indexes),
                "unresolved_rules": rules_by_feature.get(key, [])[:20],
            }
        )
        if len(features) >= 30:
            break

    if not features:
        return {}

    return {
        "candidate_id": str(candidate.get("id") or ""),
        "title": str(candidate.get("title") or "")[:200],
        "hypothesis": str(candidate.get("hypothesis") or "")[:3000],
        "direction": str(rule_spec.get("direction") or "")[:50],
        "trading_style": str(
            rule_spec.get("trading_style")
            or genome.get("trading_style")
            or ""
        )[:50],
        "features": features,
    }


def extraction_prompt(
    *,
    evidence_bundle: str,
    max_candidates: int,
    reextraction_focus: dict[str, Any] | None = None,
) -> str:
    schema = {
        "source_summary": (
            "short factual summary of what the source teaches"
        ),
        "concepts": [
            {
                "name": "snake_case concept",
                "description": "what the source claims",
                "confidence": 0.0,
                "segment_indexes": [0],
            }
        ],
        "candidates": [
            {
                "title": "short strategy hypothesis name",
                "hypothesis": "falsifiable statement",
                "direction": "long|short",
                "pair_id": (
                    "short shared id for the long and the short "
                    "side of one two-sided strategy, else null"
                ),
                "trading_style": "day|swing|unspecified",
                "entry_rules": [
                    {
                        "timeframe_minutes": 15,
                        "feature": "macd_histogram",
                        "operator": "gt",
                        "value": 0,
                        "rationale": "source-supported reason",
                    }
                ],
                "exit_rules": [],
                "risk_rules": {
                    "stop_reference": (
                        "source wording or unspecified"
                    ),
                    "target_reference": (
                        "source wording or unspecified"
                    ),
                    "max_hold_minutes": None,
                },
                "required_features": [
                    (
                        "concepts the source needs that are "
                        "not in available features"
                    )
                ],
                "feature_specs": [
                    {
                        "feature_key": (
                            "snake_case required feature"
                        ),
                        "mode": (
                            "derived_expression|stateful_sequence|"
                            "pattern_geometry|contextual_boundary|"
                            "informational"
                        ),
                        "value_type": "boolean|number|string",
                        "primitive_features": [
                            (
                                "available deterministic "
                                "feature names only"
                            )
                        ],
                        "expression": {
                            "op": (
                                "and|or|not|eq|lt|lte|gt|gte|"
                                "add|sub|mul|div|abs|midpoint|"
                                "min|max"
                            ),
                            "args": [
                                {
                                    "field": (
                                        "available_feature_name"
                                    )
                                },
                                {
                                    "const": (
                                        "source-supported "
                                        "categorical value"
                                    )
                                },
                            ],
                        },
                        "required_context": [
                            (
                                "missing context when not "
                                "snapshot-derivable"
                            )
                        ],
                        "rationale": (
                            "source-grounded deterministic meaning"
                        ),
                        "limitations": [
                            "what the spec cannot prove"
                        ],
                        "history_spec": {
                            "lookback_bars": (
                                "<source-stated integer>"
                            ),
                            "parameter_provenance": {
                                "source": "source_evidence",
                                "segment_indexes": [0],
                            },
                            "expression": {
                                "op": "gt",
                                "args": [
                                    {
                                        "field": "candle_close"
                                    },
                                    {
                                        "rolling": {
                                            "op": "max",
                                            "field": "candle_high",
                                            "lookback": (
                                                "<source-stated integer>"
                                            ),
                                            "offset": 1,
                                        }
                                    },
                                ],
                            },
                            "sequence": [
                                {
                                    "condition": {
                                        "op": "lt",
                                        "args": [
                                            {
                                                "field": "candle_low"
                                            },
                                            {
                                                "rolling": {
                                                    "op": "min",
                                                    "field": "candle_low",
                                                    "lookback": (
                                                        "<source-stated integer>"
                                                    ),
                                                    "offset": 1,
                                                }
                                            },
                                        ],
                                    },
                                    "captures": {
                                        "boundary": {
                                            "rolling": {
                                                "op": "min",
                                                "field": "candle_low",
                                                "lookback": (
                                                    "<source-stated integer>"
                                                ),
                                                "offset": 1,
                                            }
                                        }
                                    },
                                },
                                {
                                    "condition": {
                                        "op": "gt",
                                        "args": [
                                            {
                                                "field": "candle_close"
                                            },
                                            {
                                                "capture": "boundary"
                                            },
                                        ],
                                    },
                                    "captures": {},
                                },
                            ],
                        },
                    }
                ],
                "evidence_segment_indexes": [0],
                "uncertainties": [
                    "what remains ambiguous"
                ],
            }
        ],
    }
    schema_json = json.dumps(
        schema,
        ensure_ascii=False,
        indent=2,
    )
    focus_block = ""
    if (
        isinstance(reextraction_focus, dict)
        and reextraction_focus.get("features")
    ):
        focus_json = json.dumps(
            reextraction_focus,
            ensure_ascii=False,
            indent=2,
            default=str,
        )
        focus_block = f"""
BOUNDED FEATURE-SPEC RE-EXTRACTION:
The prior candidate below was blocked because exact feature semantics were not
compiled. Re-examine the SOURCE EVIDENCE specifically for these feature keys
and unresolved rules. Preserve the same feature_key when the source meaning is
the same; do not rename a feature merely to escape an unsupported status.

If the source explicitly supplies enough deterministic semantics, emit a
feature_specs entry with exact source-grounded history_spec parameters and
parameter_provenance.segment_indexes. If any required numeric/history parameter
is absent, keep the feature unresolved and omit history_spec. Do not manufacture
lookbacks, pivot counts, tolerances, confirmation bars, line-fit rules or other
defaults. The re-extraction is evidence recovery, not strategy improvement.

REEXTRACTION_FOCUS:
{focus_json}
""".strip()

    return f"""
Available deterministic features:
{sorted(SUPPORTED_FEATURES)}

Categorical/boolean feature values:
{FEATURE_VALUE_GUIDANCE}

Supported timeframes in minutes:
{sorted(SUPPORTED_TIMEFRAMES)}

Supported comparison operators:
{sorted(SUPPORTED_OPERATORS)}

Extract at most {max_candidates} distinct strategy hypotheses.

DIRECTION (mandatory): every candidate is exactly one side, "long" or
"short". Never return "both". When the source describes a two-sided strategy
(for example buy the upside breakout and sell the downside breakout), return
TWO candidates: one "long" and one "short", each with its own entry_rules,
exit_rules, risk_rules, evidence and citations taken from the part of the
source that describes that side, and the same short "pair_id" string on
both. A one-sided candidate has "pair_id": null. If the source does not make
clear which side a rule belongs to, do not guess a side: return the candidate
with "direction": "unspecified" and say why in uncertainties. Both sides
count toward the candidate limit.

{focus_block}

Return JSON matching this shape:
{schema_json}

Do not convert vague source language into arbitrary numeric thresholds.
If a concept such as liquidity sweep/retest is described but no deterministic
feature above represents it, put it in required_features and keep the candidate.

For every required feature, preserve the original unsupported entry/exit rule
with its timeframe, operator, value and rationale. Also include feature_specs
when the concept can be described deterministically from the available
features. A derived_expression may reference only the listed deterministic
features and safe operators.

For stateful_sequence, pattern_geometry or contextual_boundary, include
history_spec only when every numeric history parameter is explicitly supported
by source evidence. Replace schema placeholders with the actual source-stated
integers. Set parameter_provenance.source to "source_evidence" and include only
supporting segment_indexes from the supplied evidence. history_spec may use
candle_open/high/low/close, lag, rolling min/max/mean, slope, safe
arithmetic/comparisons and sequence capture references. Numeric expression
constants other than zero are not executable.

CRITICAL HISTORY AST FORMAT: every history_spec.expression, sequence condition,
and sequence capture value MUST be a JSON object AST node, never a string.
Do not emit text expressions such as "candle_low < min(...)" or
"min(candle_low[-1], candle_low[-2])". Use object nodes such as
{{"field":"candle_low"}}, {{"capture":"boundary"}},
{{"rolling":{{"op":"min","field":"candle_low","lookback":3,"offset":1}}}},
and {{"op":"lt","args":[...]}} instead. The number 3 in this formatting example
is illustrative only; use it only when the source itself states 3. For a
source-stated previous N closed bars, use lookback=N and offset=1.

Do not make internal history helpers into separate required_features. Values
used only as rolling calculations, aliases, boundaries, or sequence captures
belong inside the executable history_spec. required_features must represent
unsupported features that are directly referenced by an unresolved entry or
exit rule.

For stateful_sequence use sequence and omit history_spec.expression. For
pattern_geometry/contextual_boundary use history_spec.expression and omit
history_spec.sequence. If the source does not define enough deterministic
history semantics, omit history_spec and list the missing context instead of
inventing it.

Symmetrical-triangle rules are history-dependent and MUST fail closed when
their geometry is ambiguous. For symmetrical_triangle_pattern,
symmetrical_triangle_upper_boundary, symmetrical_triangle_lower_boundary or
symmetrical_triangle_midline, emit history_spec only when the source explicitly
defines every numeric history parameter needed by the chosen supported method.
The history engine can represent source-stated rolling min/max/mean, slope and
safe arithmetic such as midpoint. It MUST NOT invent a pivot span, minimum pivot
count, line-fit policy, breakout tolerance, confirmation window or lookback.
If the source describes pivot/trendline geometry without those source-grounded
parameters, preserve the concept as unresolved. A midline may only be encoded
from two source-grounded boundary expressions, never from assumed boundaries.

Bear/bull trap rules are stateful and MUST fail closed when their historical
boundary is ambiguous. A bear_trap_reversal may be encoded only when the source
defines a deterministic prior-low boundary and reclaim/confirmation semantics.
A bull_trap_reversal may be encoded only when the source defines the symmetric
prior-high boundary and failure/confirmation semantics. When the source states
"previous N closed bars", encode that boundary with rolling min/max,
lookback=N and offset=1, capture the boundary on the break candle, and require
the later/current confirmation against that captured boundary. Do not translate
a vague phrase such as "previous swing low/high" into an invented N-bar
lookback or pivot rule. If the source does not specify deterministic swing/pivot
parameters, omit history_spec and preserve the feature as unresolved.

SOURCE EVIDENCE:
{evidence_bundle}
""".strip()


def review_prompt(
    *,
    extracted: dict[str, Any],
    evidence_bundle: str,
) -> str:
    compact = json.dumps(
        extracted,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return f"""
Review these extracted candidates against the evidence.

You MUST return exactly one review for every extracted candidate.
candidate_index values MUST cover every integer from 0 through
{len(extracted.get('candidates') or []) - 1} exactly once.

Return:
{{
  "reviews": [
    {{
      "candidate_index": 0,
      "verdict": "supported|weak|contradictory|underspecified",
      "confidence": 0.0,
      "notes": ["brief evidence-grounded notes"],
      "missing_evidence": ["missing support"],
      "overclaim_risks": ["where extraction went beyond source"]
    }}
  ],
  "source_notes": ["source-level limitations"]
}}

EXTRACTED:
{compact}

SOURCE EVIDENCE:
{evidence_bundle}
""".strip()


def _confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(
        0.0,
        min(1.0, number),
    )


def _segment_indexes(
    value: Any,
    *,
    valid_indexes: set[int],
    limit: int = 100,
) -> list[int]:
    if not isinstance(value, list):
        return []
    output: list[int] = []
    for raw in value:
        try:
            index = int(raw)
        except (TypeError, ValueError):
            continue
        if (
            index in valid_indexes
            and index not in output
        ):
            output.append(index)
        if len(output) >= limit:
            break
    return output


def normalize_extraction(
    payload: dict[str, Any],
    *,
    valid_segment_indexes: set[int],
    max_candidates: int,
) -> dict[str, Any]:
    concepts: list[dict[str, Any]] = []
    for raw in payload.get("concepts") or []:
        if not isinstance(raw, dict):
            continue
        name = re.sub(
            r"[^a-z0-9_]+",
            "_",
            str(raw.get("name") or "")
            .strip()
            .lower()
            .replace("-", "_"),
        ).strip("_")
        description = str(
            raw.get("description") or ""
        ).strip()[:1000]
        if not name or not description:
            continue
        concepts.append(
            {
                "name": name[:100],
                "description": description,
                "confidence": _confidence(
                    raw.get("confidence")
                ),
                "segment_indexes": _segment_indexes(
                    raw.get("segment_indexes"),
                    valid_indexes=(
                        valid_segment_indexes
                    ),
                ),
            }
        )
        if len(concepts) >= 50:
            break

    candidates: list[dict[str, Any]] = []
    for raw in payload.get("candidates") or []:
        if (
            not isinstance(raw, dict)
            or len(candidates) >= max_candidates
        ):
            continue

        title = str(
            raw.get("title") or ""
        ).strip()[:200]
        hypothesis = str(
            raw.get("hypothesis") or ""
        ).strip()[:3000]
        if not title or not hypothesis:
            continue

        # Never default to "both" and never guess a side: anything other
        # than long/short is kept but marked ambiguous (parked later).
        direction, direction_ambiguous = normalize_direction(
            raw.get("direction")
        )
        pair_key = (
            normalize_pair_key(raw.get("pair_id"))
            if not direction_ambiguous
            else None
        )

        style = str(
            raw.get("trading_style")
            or "unspecified"
        ).strip().lower()
        if style not in SUPPORTED_STYLES:
            style = "unspecified"

        rule_sets: dict[str, list[dict[str, Any]]] = {
            "entry_rules": [],
            "exit_rules": [],
        }
        unresolved_rule_sets: dict[
            str,
            list[dict[str, Any]],
        ] = {
            "entry_rules": [],
            "exit_rules": [],
        }
        missing_features: set[str] = set()

        for key in rule_sets:
            for rule in raw.get(key) or []:
                if not isinstance(rule, dict):
                    continue
                try:
                    timeframe = int(
                        rule.get(
                            "timeframe_minutes"
                        )
                    )
                except (TypeError, ValueError):
                    timeframe = 0
                feature = str(
                    rule.get("feature") or ""
                ).strip()
                operator = str(
                    rule.get("operator") or ""
                ).strip().lower()
                if (
                    timeframe
                    not in SUPPORTED_TIMEFRAMES
                    or operator
                    not in SUPPORTED_OPERATORS
                ):
                    continue
                value = rule.get("value")
                if operator == "between":
                    if (
                        not isinstance(value, list)
                        or len(value) != 2
                    ):
                        continue

                normalized_rule = {
                    "timeframe_minutes": timeframe,
                    "feature": feature,
                    "operator": operator,
                    "value": value,
                    "rationale": str(
                        rule.get("rationale")
                        or ""
                    )[:1000],
                }
                if feature not in SUPPORTED_FEATURES:
                    if feature:
                        missing_features.add(
                            feature
                        )
                        unresolved_rule_sets[
                            key
                        ].append(
                            normalized_rule
                        )
                    continue
                rule_sets[key].append(
                    normalized_rule
                )

        required_features = {
            str(value).strip()[:200]
            for value in (
                raw.get("required_features")
                or []
            )
            if str(value).strip()
        }
        required_features.update(
            missing_features
        )

        feature_specs: list[
            dict[str, Any]
        ] = []
        for raw_spec in (
            raw.get("feature_specs")
            or []
        ):
            if not isinstance(
                raw_spec,
                dict,
            ):
                continue
            feature_key = str(
                raw_spec.get(
                    "feature_key"
                )
                or raw_spec.get(
                    "feature"
                )
                or ""
            ).strip()[:200]
            if (
                not feature_key
                or feature_key
                not in required_features
            ):
                continue
            expression = raw_spec.get(
                "expression"
            )
            if not isinstance(
                expression,
                (dict, type(None)),
            ):
                expression = None
            history_spec = raw_spec.get(
                "history_spec"
            )
            if not isinstance(
                history_spec,
                (dict, type(None)),
            ):
                history_spec = None
            if isinstance(history_spec, dict):
                history_spec = dict(
                    history_spec
                )
                parameter_provenance = (
                    history_spec.get(
                        "parameter_provenance"
                    )
                )
                if isinstance(
                    parameter_provenance,
                    dict,
                ):
                    parameter_provenance = dict(
                        parameter_provenance
                    )
                    parameter_provenance[
                        "segment_indexes"
                    ] = _segment_indexes(
                        parameter_provenance.get(
                            "segment_indexes"
                        ),
                        valid_indexes=(
                            valid_segment_indexes
                        ),
                    )
                    history_spec[
                        "parameter_provenance"
                    ] = parameter_provenance
            feature_specs.append(
                {
                    "feature_key": feature_key,
                    "mode": str(
                        raw_spec.get("mode")
                        or "unimplemented_concept"
                    )[:100],
                    "value_type": str(
                        raw_spec.get(
                            "value_type"
                        )
                        or "boolean"
                    )[:50],
                    "primitive_features": [
                        str(value).strip()[:200]
                        for value in (
                            raw_spec.get(
                                "primitive_features"
                            )
                            or []
                        )
                        if str(value).strip()
                    ][:30],
                    "expression": expression,
                    **(
                        {
                            "history_spec": history_spec
                        }
                        if history_spec is not None
                        else {}
                    ),
                    "required_context": [
                        str(value).strip()[:300]
                        for value in (
                            raw_spec.get(
                                "required_context"
                            )
                            or []
                        )
                        if str(value).strip()
                    ][:30],
                    "rationale": str(
                        raw_spec.get(
                            "rationale"
                        )
                        or ""
                    )[:2000],
                    "limitations": [
                        str(value).strip()[:500]
                        for value in (
                            raw_spec.get(
                                "limitations"
                            )
                            or []
                        )
                        if str(value).strip()
                    ][:20],
                }
            )

        risk_raw = raw.get("risk_rules")
        risk = (
            risk_raw
            if isinstance(risk_raw, dict)
            else {}
        )
        max_hold = risk.get(
            "max_hold_minutes"
        )
        try:
            max_hold_value = (
                int(max_hold)
                if max_hold is not None
                else None
            )
        except (TypeError, ValueError):
            max_hold_value = None
        if (
            max_hold_value is not None
            and max_hold_value <= 0
        ):
            max_hold_value = None

        evidence_indexes = _segment_indexes(
            raw.get(
                "evidence_segment_indexes"
            ),
            valid_indexes=(
                valid_segment_indexes
            ),
        )
        uncertainties = [
            str(item).strip()[:500]
            for item in (
                raw.get("uncertainties")
                or []
            )
            if str(item).strip()
        ][:30]

        deterministic_rules = (
            len(rule_sets["entry_rules"])
            + len(rule_sets["exit_rules"])
        )
        candidates.append(
            {
                "title": title,
                "hypothesis": hypothesis,
                "direction": direction,
                "direction_ambiguous": direction_ambiguous,
                "pair_key": pair_key,
                "trading_style": style,
                **rule_sets,
                "risk_rules": {
                    "stop_reference": str(
                        risk.get(
                            "stop_reference"
                        )
                        or "unspecified"
                    )[:500],
                    "target_reference": str(
                        risk.get(
                            "target_reference"
                        )
                        or "unspecified"
                    )[:500],
                    "max_hold_minutes": (
                        max_hold_value
                    ),
                },
                "required_features": sorted(
                    required_features
                ),
                "unresolved_rules": (
                    unresolved_rule_sets
                ),
                "feature_specs": (
                    feature_specs
                ),
                "evidence_segment_indexes": (
                    evidence_indexes
                ),
                "uncertainties": uncertainties,
                "deterministic_rule_count": (
                    deterministic_rules
                ),
                "feature_complete": (
                    bool(rule_sets["entry_rules"])
                    and not required_features
                ),
            }
        )

    return {
        "feature_schema_version": (
            RULE_FEATURE_SCHEMA_VERSION
        ),
        "source_summary": str(
            payload.get("source_summary") or ""
        ).strip()[:4000],
        "concepts": concepts,
        "candidates": candidates,
    }


def normalize_review(
    payload: dict[str, Any],
    *,
    candidate_count: int,
) -> dict[str, Any]:
    allowed = {
        "supported",
        "weak",
        "contradictory",
        "underspecified",
    }
    reviews: dict[int, dict[str, Any]] = {}
    for raw in payload.get("reviews") or []:
        if not isinstance(raw, dict):
            continue
        try:
            index = int(
                raw.get("candidate_index")
            )
        except (TypeError, ValueError):
            continue
        if (
            index < 0
            or index >= candidate_count
            or index in reviews
        ):
            continue
        verdict = str(
            raw.get("verdict")
            or "underspecified"
        ).strip().lower()
        if verdict not in allowed:
            verdict = "underspecified"
        reviews[index] = {
            "status": "completed",
            "verdict": verdict,
            "confidence": _confidence(
                raw.get("confidence")
            ),
            "notes": [
                str(item).strip()[:500]
                for item in (
                    raw.get("notes")
                    or []
                )
                if str(item).strip()
            ][:20],
            "missing_evidence": [
                str(item).strip()[:500]
                for item in (
                    raw.get(
                        "missing_evidence"
                    )
                    or []
                )
                if str(item).strip()
            ][:20],
            "overclaim_risks": [
                str(item).strip()[:500]
                for item in (
                    raw.get(
                        "overclaim_risks"
                    )
                    or []
                )
                if str(item).strip()
            ][:20],
        }

    return {
        "reviews": reviews,
        "source_notes": [
            str(item).strip()[:500]
            for item in (
                payload.get("source_notes")
                or []
            )
            if str(item).strip()
        ][:30],
    }


def review_is_complete(
    review: dict[str, Any],
    *,
    candidate_count: int,
) -> bool:
    if candidate_count == 0:
        return True
    reviews = review.get("reviews")
    if not isinstance(reviews, dict):
        return False
    return set(reviews) == set(
        range(candidate_count)
    )


_STRUCTURE_FEATURES = {
    "structure_direction",
    "trend_direction",
    "market_structure",
}
_MUTUALLY_EXCLUSIVE_BOOLEAN_GROUPS = (
    ("higher_high", "lower_high", "equal_highs"),
    ("higher_low", "lower_low", "equal_lows"),
    ("atr_contraction", "atr_expansion"),
)


def _canonical_rule_feature(feature: str) -> str:
    return (
        "structure_direction"
        if feature in _STRUCTURE_FEATURES
        else feature
    )


def entry_rule_contradictions(
    rules: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return deterministic contradictions for ALL-entry rule sets."""

    normalized: list[dict[str, Any]] = []
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        try:
            timeframe = int(rule.get("timeframe_minutes"))
        except (TypeError, ValueError):
            continue
        normalized.append(
            {
                **rule,
                "timeframe_minutes": timeframe,
                "feature": _canonical_rule_feature(
                    str(rule.get("feature") or "")
                ),
                "operator": str(
                    rule.get("operator") or ""
                ).strip().lower(),
            }
        )

    contradictions: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()

    def add(
        *,
        code: str,
        timeframe: int,
        features: list[str],
        message: str,
    ) -> None:
        key = (
            code,
            timeframe,
            tuple(sorted(features)),
            message,
        )
        if key in seen:
            return
        seen.add(key)
        contradictions.append(
            {
                "code": code,
                "timeframe_minutes": timeframe,
                "features": features,
                "message": message,
            }
        )

    by_key: dict[
        tuple[int, str],
        list[dict[str, Any]],
    ] = {}
    for rule in normalized:
        key = (
            int(rule["timeframe_minutes"]),
            str(rule["feature"]),
        )
        by_key.setdefault(key, []).append(rule)

    for (timeframe, feature), grouped in by_key.items():
        eq_values = [
            rule.get("value")
            for rule in grouped
            if rule["operator"] == "eq"
        ]
        unique_eq = {
            json.dumps(value, sort_keys=True)
            for value in eq_values
        }
        if len(unique_eq) > 1:
            add(
                code="conflicting_equalities",
                timeframe=timeframe,
                features=[feature],
                message=(
                    f"{feature} cannot equal multiple values "
                    "inside one ALL-entry rule set"
                ),
            )

        numeric_rules: list[tuple[str, float | list[float]]] = []
        for rule in grouped:
            operator = rule["operator"]
            value = rule.get("value")
            try:
                if operator == "between":
                    if not isinstance(value, list) or len(value) != 2:
                        continue
                    numeric_rules.append(
                        (
                            operator,
                            [float(value[0]), float(value[1])],
                        )
                    )
                elif operator in {"gt", "gte", "lt", "lte", "eq"}:
                    numeric_rules.append((operator, float(value)))
            except (TypeError, ValueError):
                continue

        if numeric_rules:
            lower = float("-inf")
            lower_inclusive = False
            upper = float("inf")
            upper_inclusive = False
            exact: float | None = None

            for operator, raw_value in numeric_rules:
                if operator == "between":
                    low, high = raw_value
                    if low > high:
                        low, high = high, low
                    if low > lower:
                        lower = low
                        lower_inclusive = True
                    if high < upper:
                        upper = high
                        upper_inclusive = True
                elif operator == "gt":
                    value = float(raw_value)
                    if value >= lower:
                        lower = value
                        lower_inclusive = False
                elif operator == "gte":
                    value = float(raw_value)
                    if value > lower or (
                        value == lower and not lower_inclusive
                    ):
                        lower = value
                        lower_inclusive = True
                elif operator == "lt":
                    value = float(raw_value)
                    if value <= upper:
                        upper = value
                        upper_inclusive = False
                elif operator == "lte":
                    value = float(raw_value)
                    if value < upper or (
                        value == upper and not upper_inclusive
                    ):
                        upper = value
                        upper_inclusive = True
                elif operator == "eq":
                    exact = float(raw_value)

            impossible = (
                lower > upper
                or (
                    lower == upper
                    and not (
                        lower_inclusive
                        and upper_inclusive
                    )
                )
            )
            if exact is not None:
                impossible = impossible or exact < lower or exact > upper
                if exact == lower and not lower_inclusive:
                    impossible = True
                if exact == upper and not upper_inclusive:
                    impossible = True
            if impossible:
                add(
                    code="empty_numeric_intersection",
                    timeframe=timeframe,
                    features=[feature],
                    message=(
                        f"{feature} numeric constraints have no "
                        "possible intersection"
                    ),
                )

    timeframes = sorted(
        {
            int(rule["timeframe_minutes"])
            for rule in normalized
        }
    )
    for timeframe in timeframes:
        rows = [
            rule
            for rule in normalized
            if int(rule["timeframe_minutes"]) == timeframe
        ]
        true_features = {
            str(rule["feature"])
            for rule in rows
            if rule["operator"] == "eq"
            and rule.get("value") is True
        }

        for group in _MUTUALLY_EXCLUSIVE_BOOLEAN_GROUPS:
            active = [
                feature
                for feature in group
                if feature in true_features
            ]
            if len(active) > 1:
                add(
                    code="mutually_exclusive_state",
                    timeframe=timeframe,
                    features=active,
                    message=(
                        "Mutually exclusive deterministic states "
                        "cannot all be true"
                    ),
                )

        structure_values = {
            str(rule.get("value"))
            for rule in rows
            if rule["feature"] == "structure_direction"
            and rule["operator"] == "eq"
        }
        for structure in structure_values:
            forbidden: set[str] = set()
            if structure == "uptrend":
                forbidden = {
                    "lower_high",
                    "lower_low",
                    "equal_highs",
                    "equal_lows",
                }
            elif structure == "downtrend":
                forbidden = {
                    "higher_high",
                    "higher_low",
                    "equal_highs",
                    "equal_lows",
                }
            elif structure == "range":
                forbidden = {
                    "higher_high",
                    "higher_low",
                    "lower_high",
                    "lower_low",
                }
            active = sorted(
                forbidden & true_features
            )
            if active:
                add(
                    code="structure_state_conflict",
                    timeframe=timeframe,
                    features=[
                        "structure_direction",
                        *active,
                    ],
                    message=(
                        f"structure_direction={structure} conflicts "
                        "with required pivot states"
                    ),
                )

    return contradictions


def attach_reviews(
    extracted: dict[str, Any],
    review: dict[str, Any],
) -> dict[str, Any]:
    candidates: list[dict[str, Any]] = []
    review_map = review.get("reviews") or {}
    for index, candidate in enumerate(
        extracted.get("candidates") or []
    ):
        item = dict(candidate)
        item["review"] = review_map.get(
            index,
            {
                "status": "pending",
                "verdict": None,
                "confidence": None,
                "notes": [],
                "missing_evidence": [],
                "overclaim_risks": [],
            },
        )
        contradictions = entry_rule_contradictions(
            item.get("entry_rules") or []
        )
        item["logical_contradictions"] = contradictions
        adapter_blockers: list[str] = []
        if not item.get("feature_complete"):
            adapter_blockers.append(
                "missing_or_unsupported_features"
            )
        if item.get("direction") != "long":
            adapter_blockers.append(
                "long_only_spot_adapter"
            )
        if contradictions:
            adapter_blockers.append(
                "contradictory_entry_rules"
            )
        item["adapter_blockers"] = adapter_blockers
        item["eligible_for_rule_adapter"] = (
            not adapter_blockers
        )
        candidates.append(item)

    return {
        **extracted,
        "candidates": candidates,
        "source_review_notes": (
            review.get("source_notes") or []
        ),
    }


def candidate_record(
    *,
    source_id: UUID,
    candidate_index: int,
    candidate: dict[str, Any],
    concepts: list[dict[str, Any]],
    source_summary: str,
) -> dict[str, Any]:
    signature = json.dumps(
        {
            "source_id": str(source_id),
            "index": candidate_index,
            "title": candidate.get("title"),
            "hypothesis": (
                candidate.get("hypothesis")
            ),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    digest = sha256(
        signature.encode("utf-8")
    ).hexdigest()
    candidate_id = uuid5(
        NAMESPACE_URL,
        "tradingcenter:research-candidate:"
        + digest,
    )

    lineage = (
        "research-video-"
        + digest[:12]
    )
    direction, direction_ambiguous = normalize_direction(
        candidate.get("direction")
    )
    if candidate.get("direction_ambiguous"):
        direction_ambiguous = True
    pair_key = (
        normalize_pair_key(candidate.get("pair_key"))
        if not direction_ambiguous
        else None
    )
    pair_id = pair_id_for(source_id, pair_key)
    rule_spec = {
        "version": "research_rule_spec_v1",
        "direction": direction,
        "trading_style": candidate.get(
            "trading_style"
        ),
        "entry_rules": candidate.get(
            "entry_rules"
        )
        or [],
        "exit_rules": candidate.get(
            "exit_rules"
        )
        or [],
        "risk_rules": candidate.get(
            "risk_rules"
        )
        or {},
        "required_features": candidate.get(
            "required_features"
        )
        or [],
        "unresolved_rules": candidate.get(
            "unresolved_rules"
        )
        or {
            "entry_rules": [],
            "exit_rules": [],
        },
        "feature_specs": candidate.get(
            "feature_specs"
        )
        or [],
        "feature_adapters": {},
        "entry_logic": "all",
        "exit_logic": "any",
    }

    parked = is_parked_direction(direction)
    record = {
        "id": candidate_id,
        "extraction_schema_version": RULE_FEATURE_SCHEMA_VERSION,
        "title": candidate["title"],
        "strategy_type": (
            "research_rule_spec_v1"
        ),
        "lineage": lineage,
        "hypothesis": {
            "statement": candidate[
                "hypothesis"
            ],
            "direction": direction,
            "trading_style": candidate.get(
                "trading_style"
            ),
            "direction_ambiguous": direction_ambiguous,
            "pair_id": pair_id,
            "uncertainties": candidate.get(
                "uncertainties"
            )
            or [],
        },
        "genome": {
            "lineage": lineage,
            "strategy_type": (
                "research_rule_spec_v1"
            ),
            "research_only": True,
            "trading_style": candidate.get(
                "trading_style"
            )
            or "day",
            "rule_spec": rule_spec,
        },
        "evidence": {
            "source_summary": source_summary,
            "segment_indexes": (
                candidate.get(
                    "evidence_segment_indexes"
                )
                or []
            ),
            "concepts": concepts,
            "review": candidate.get(
                "review"
            )
            or {},
            "deterministic_testability": {
                "rule_count": candidate.get(
                    "deterministic_rule_count",
                    0,
                ),
                "feature_complete": bool(
                    candidate.get(
                        "feature_complete"
                    )
                ),
                "eligible_for_rule_adapter": bool(
                    candidate.get(
                        "eligible_for_rule_adapter"
                    )
                ),
                "missing_features": (
                    candidate.get(
                        "required_features"
                    )
                    or []
                ),
                "unresolved_rule_count": sum(
                    len(value)
                    for value in (
                        candidate.get(
                            "unresolved_rules"
                        )
                        or {}
                    ).values()
                    if isinstance(
                        value,
                        list,
                    )
                ),
                "feature_spec_count": len(
                    candidate.get(
                        "feature_specs"
                    )
                    or []
                ),
                "adapter_blockers": (
                    candidate.get(
                        "adapter_blockers"
                    )
                    or []
                ),
                "logical_contradictions": (
                    candidate.get(
                        "logical_contradictions"
                    )
                    or []
                ),
                "compiler_state": (
                    "ready_for_rule_adapter"
                    if candidate.get(
                        "eligible_for_rule_adapter"
                    )
                    else "blocked"
                ),
                "critic_review_policy": (
                    "advisory_only"
                ),
            },
            "direction": {
                "direction": direction,
                "direction_ambiguous": direction_ambiguous,
                "pair_id": pair_id,
                "pair_key": pair_key,
                "parked": parked,
            },
        },
        "status": "draft",
    }
    return park_non_long_record(record)


def park_non_long_record(record: dict[str, Any]) -> dict[str, Any]:
    """A short or ambiguous candidate is parked at creation, never queued
    for the long-only validation and never rejected for its side."""
    direction_info = (record.get("evidence") or {}).get("direction") or {}
    direction = direction_info.get("direction") or (
        (record.get("genome") or {}).get("rule_spec") or {}
    ).get("direction")
    if not is_parked_direction(direction):
        record["status"] = "draft"
        record.pop("validation_summary", None)
        return record
    record["status"] = "needs_feature"
    record["validation_summary"] = short_side_park_summary(
        candidate=record,
        direction=direction,
        ambiguous=direction_info.get("direction_ambiguous"),
        base={
            "lineage": record.get("lineage"),
            "strategy_type": record.get("strategy_type"),
        },
    )
    return record


def concepts_by_segment(
    concepts: list[dict[str, Any]],
) -> dict[int, list[dict[str, Any]]]:
    output: dict[
        int,
        list[dict[str, Any]],
    ] = {}
    for concept in concepts:
        compact = {
            "name": concept["name"],
            "description": (
                concept["description"]
            ),
            "confidence": (
                concept["confidence"]
            ),
        }
        for index in (
            concept.get("segment_indexes")
            or []
        ):
            output.setdefault(
                int(index),
                [],
            ).append(compact)
    return output


async def extract_rules_with_deepseek(
    *,
    providers: AIProviderClient,
    evidence_bundle: str,
    valid_segment_indexes: set[int],
    max_candidates: int,
    reextraction_focus: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], ProviderResult]:
    result = await providers.call(
        role="research_rules",
        system=EXTRACTION_SYSTEM,
        prompt=extraction_prompt(
            evidence_bundle=evidence_bundle,
            max_candidates=max_candidates,
            reextraction_focus=reextraction_focus,
        ),
        reasoning_effort_override="low",
        max_output_tokens_override=16000,
    )
    if result.finish_reason == "length":
        raise ResearchRuleError(
            "DeepSeek rule JSON was truncated at the output-token limit"
        )
    payload = parse_json_payload(
        result.text
    )
    return (
        normalize_extraction(
            payload,
            valid_segment_indexes=(
                valid_segment_indexes
            ),
            max_candidates=max_candidates,
        ),
        result,
    )


async def review_rules_with_critic(
    *,
    providers: AIProviderClient,
    extracted: dict[str, Any],
    evidence_bundle: str,
) -> tuple[dict[str, Any], ProviderResult]:
    result = await providers.call(
        role="research_rules_critic",
        system=REVIEW_SYSTEM,
        prompt=review_prompt(
            extracted=extracted,
            evidence_bundle=evidence_bundle,
        ),
    )
    payload = parse_json_payload(
        result.text
    )
    candidate_count = len(
        extracted.get("candidates") or []
    )
    normalized = normalize_review(
        payload,
        candidate_count=candidate_count,
    )
    normalized["feature_schema_version"] = (
        RULE_FEATURE_SCHEMA_VERSION
    )
    if not review_is_complete(
        normalized,
        candidate_count=candidate_count,
    ):
        raise ResearchRuleError(
            "Research rule critic did not cover every candidate"
        )
    return normalized, result


# Backward-compatible import alias for older callers. The active role is
# provider-neutral and currently resolves to OpenAI via the model catalog.
review_rules_with_kimi = review_rules_with_critic
