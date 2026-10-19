import json
from hashlib import sha256
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable
from uuid import UUID

from app.ai.budget import (
    AIBudgetBlockedError,
    AIProviderBudgetExceededError,
)
from app.ai.catalog import get_model_spec
from app.ai.providers import AIProviderClient, ProviderResult
from app.config import Settings
from app.services.fred_macro import FredMacroClient
from app.services.repository_factory import create_intelligence_repository
from app.services.market_events import MarketEventFeedClient
from app.services.market_intelligence_snapshot import (
    snapshot_content_fingerprint,
)
from app.services.market_intelligence_snapshot_repository import (
    MarketIntelligenceSnapshotRepositoryError,
    PostgresMarketIntelligenceSnapshotRepository,
)
from app.services.market_regime import classify_point_in_time_regime


class IntelligenceError(RuntimeError):
    pass


MACRO_CACHE_INPUT_VERSION = "macro-cache-input-v2"
MACRO_PROMPT_VERSION = "macro-prompt-v3"
MACRO_REGIME_LABELS = ("risk_on", "neutral", "risk_off")
MACRO_OUTPUT_VALIDATION_VERSION = "macro-output-validation-v1"
_MACRO_NEWS_PROMPT_FIELDS = (
    "schema_version",
    "research_enabled",
    "market_regime",
    "event_risk",
    "event_risk_level",
    "event_risk_method",
    "events",
)


def _macro_news_prompt_context(news: dict[str, Any]) -> dict[str, Any]:
    """Return only stable News evidence that the Macro prompt consumes."""
    return {
        key: news.get(key)
        for key in _MACRO_NEWS_PROMPT_FIELDS
        if key in news
    }


def build_macro_prompt(
    *,
    news: dict[str, Any],
    fred_context: dict[str, Any],
    quant_analysis: dict[str, Any],
) -> str:
    """The exact Macro user prompt; shared with the model comparison script."""

    return (
        "News context (Gemini research may be disabled):\n"
        f"{json.dumps(_macro_news_prompt_context(news), separators=(',', ':'))}\n"
        "Deterministic point-in-time FRED macro context:\n"
        f"{json.dumps(fred_context, separators=(',', ':'))}\n"
        "Deterministic quant interpretation:\n"
        f"{json.dumps(quant_analysis, separators=(',', ':'))}\n\n"
        "You are the dedicated Macro Agent. Your job is macro regime and "
        "cross-asset interpretation only. Do not act as the Critic Agent, "
        "do not veto trades, and do not output block_entry or risk-review "
        "decisions. Use only this shared research and do not invent unseen "
        "news or economic releases. Return JSON with "
        '"macro_regime" (exactly one of "risk_on", "neutral", "risk_off"), '
        '"drivers" array of short strings, "btc_sensitivity" string, '
        '"eth_sensitivity" string, and "uncertainties" array of short strings. '
        "Return only valid JSON. Do not include markdown fences or "
        "explanatory prose."
    )


def validate_macro_output(payload: dict[str, Any]) -> dict[str, Any]:
    """Post-parse schema validation for the Macro JSON (fail toward neutral).

    JSON mode only guarantees syntax, so the fields are checked here. An
    unknown ``macro_regime`` becomes ``neutral`` and the raw value is kept;
    list/string fields are coerced to their expected shape. The validation
    record is persisted with the output so provenance shows what happened.
    """

    issues: list[str] = []
    raw_regime = payload.get("macro_regime")
    regime = str(raw_regime or "").strip().lower()
    if regime not in MACRO_REGIME_LABELS:
        issues.append(f"macro_regime_invalid:{str(raw_regime)[:40]!r}")
        regime = "neutral"

    def _str_list(key: str) -> list[str]:
        value = payload.get(key)
        if isinstance(value, list):
            items = [str(item).strip() for item in value if str(item).strip()]
            if len(items) != len(value):
                issues.append(f"{key}_items_coerced")
            return items[:12]
        if value in (None, ""):
            issues.append(f"{key}_missing")
            return []
        issues.append(f"{key}_not_list")
        return [str(value).strip()][:12]

    def _text(key: str) -> str:
        value = payload.get(key)
        if value is None:
            issues.append(f"{key}_missing")
            return "unknown"
        if not isinstance(value, str):
            issues.append(f"{key}_not_string")
        return str(value).strip()[:200] or "unknown"

    validated = {
        **payload,
        "macro_regime": regime,
        "drivers": _str_list("drivers"),
        "btc_sensitivity": _text("btc_sensitivity"),
        "eth_sensitivity": _text("eth_sensitivity"),
        "uncertainties": _str_list("uncertainties"),
        "macro_output_validation": {
            "version": MACRO_OUTPUT_VALIDATION_VERSION,
            "status": "coerced" if issues else "valid",
            "issues": issues,
            "raw_macro_regime": (
                str(raw_regime)[:40] if regime != str(raw_regime or "").strip().lower() else None
            ),
        },
    }
    return validated


def _macro_analysis_input_fingerprint(
    *,
    news: dict[str, Any],
    quant_analysis: dict[str, Any],
    market_intel_snapshot: dict[str, Any] | None,
) -> str:
    """Hash every variable input that can change the cached Macro answer.

    Snapshot timestamps and transport/status metadata are intentionally
    excluded from the prompt and fingerprint. Quant interpretation is included,
    so a content-identical Market Intelligence snapshot cannot reuse a Macro
    answer after Quant changes.
    """
    payload = {
        "version": MACRO_CACHE_INPUT_VERSION,
        "prompt_version": MACRO_PROMPT_VERSION,
        "market_intel_snapshot_content_fingerprint": (
            snapshot_content_fingerprint(market_intel_snapshot)
        ),
        "news": _macro_news_prompt_context(news),
        "quant_analysis": quant_analysis,
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    )
    return sha256(canonical.encode("utf-8")).hexdigest()


SYSTEM_INSTRUCTION = (
    "You are one component inside TradingCenter, an autonomous crypto research "
    "pipeline. You provide analysis only. You never execute orders, never "
    "invent market data, and never claim certainty. Use only the supplied "
    "deterministic market context plus any explicitly enabled research tools. "
    "Return JSON only, with no markdown fences or prose outside the JSON object."
)


def parse_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    fence = chr(96) * 3

    if cleaned.startswith(fence):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith(fence):
            lines = lines[1:]
        if lines and lines[-1].strip() == fence:
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start < 0 or end <= start:
            raise IntelligenceError("AI provider did not return a JSON object")
        try:
            payload = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise IntelligenceError(
                "AI provider returned malformed JSON"
            ) from exc

    if not isinstance(payload, dict):
        raise IntelligenceError("AI provider JSON must be an object")

    return payload


NEWS_SCHEMA_VERSION = "news-taxonomy-v4"

NEWS_CATEGORY_WEIGHTS = {
    "macro": 1.00,
    "geopolitics": 0.95,
    "regulation": 0.90,
    "infrastructure": 0.85,
    "market_industry": 0.55,
    "low_signal": 0.10,
}
NEWS_SEVERITY_WEIGHTS = {
    "low": 0.25,
    "medium": 0.50,
    "high": 0.75,
    "critical": 1.00,
}
NEWS_SOURCE_QUALITY_WEIGHTS = {
    "low": 0.35,
    "medium": 0.65,
    "high": 0.90,
    "primary": 1.00,
}


def _unit_float(value: Any, *, default: float = 0.0) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        parsed = default
    return max(0.0, min(1.0, parsed))


def neutral_news_context() -> dict[str, Any]:
    return {
        "schema_version": NEWS_SCHEMA_VERSION,
        "research_enabled": False,
        "market_regime": "neutral",
        "event_risk": 0.0,
        "event_risk_level": "none",
        "event_risk_method": "max_weighted_event_v1",
        "summary": "News research disabled by configuration.",
        "generated_at": None,
        "source_status": {},
        "events": [],
    }


def _event_risk_level(score: float) -> str:
    if score <= 0:
        return "none"
    if score < 0.20:
        return "low"
    if score < 0.30:
        return "medium"
    if score < 0.40:
        return "high"
    return "critical"


def normalize_news_output(
    payload: dict[str, Any],
    *,
    symbols: list[str],
) -> dict[str, Any]:
    normalized_symbols = {symbol.upper() for symbol in symbols}
    regime = str(payload.get("market_regime") or "neutral").strip().lower()
    if regime not in {"risk_on", "neutral", "risk_off"}:
        regime = "neutral"

    category_aliases = {
        "market": "market_industry",
        "industry": "market_industry",
        "market/industry": "market_industry",
        "low signal": "low_signal",
        "low-signal": "low_signal",
    }

    events: list[dict[str, Any]] = []
    scores: list[float] = []
    raw_events = payload.get("events")
    if isinstance(raw_events, list):
        for raw in raw_events[:20]:
            if not isinstance(raw, dict):
                continue

            category = str(
                raw.get("category") or "low_signal"
            ).strip().lower()
            category = category_aliases.get(category, category)
            if category not in NEWS_CATEGORY_WEIGHTS:
                category = "low_signal"

            severity = str(
                raw.get("severity") or "low"
            ).strip().lower()
            if severity not in NEWS_SEVERITY_WEIGHTS:
                severity = "low"

            source_quality = str(
                raw.get("source_quality") or "low"
            ).strip().lower()
            if source_quality not in NEWS_SOURCE_QUALITY_WEIGHTS:
                source_quality = "low"

            impact = str(
                raw.get("impact") or "neutral"
            ).strip().lower()
            if impact not in {"bullish", "bearish", "neutral"}:
                impact = "neutral"

            confidence = _unit_float(raw.get("confidence"))
            surprise = _unit_float(raw.get("surprise"))

            event_symbols = []
            if isinstance(raw.get("symbols"), list):
                event_symbols = [
                    str(symbol).strip().upper()
                    for symbol in raw["symbols"]
                    if str(symbol).strip().upper() in normalized_symbols
                ]

            is_observation = bool(raw.get("is_observation"))
            event_score = (
                NEWS_CATEGORY_WEIGHTS[category]
                * NEWS_SEVERITY_WEIGHTS[severity]
                * NEWS_SOURCE_QUALITY_WEIGHTS[source_quality]
                * confidence
                * (0.50 + 0.50 * surprise)
            )
            if is_observation:
                event_score = 0.0
            event_score = round(max(0.0, min(1.0, event_score)), 4)
            scores.append(event_score)

            events.append(
                {
                    "headline": str(raw.get("headline") or "").strip()[:400],
                    "summary": str(raw.get("summary") or "").strip()[:1200],
                    "source": str(raw.get("source") or "").strip()[:80],
                    "url": (
                        str(raw.get("url")).strip()[:1200]
                        if raw.get("url")
                        else None
                    ),
                    "category": category,
                    "severity": severity,
                    "impact": impact,
                    "confidence": confidence,
                    "source_quality": source_quality,
                    "event_time": (
                        str(raw.get("event_time")).strip()[:80]
                        if raw.get("event_time")
                        else None
                    ),
                    "symbols": list(dict.fromkeys(event_symbols)),
                    "surprise": surprise,
                    "is_observation": is_observation,
                    "event_risk": event_score,
                }
            )

    event_risk = round(max(scores, default=0.0), 4)

    return {
        "schema_version": NEWS_SCHEMA_VERSION,
        "research_enabled": True,
        "market_regime": regime,
        "event_risk": event_risk,
        "event_risk_level": _event_risk_level(event_risk),
        "event_risk_method": "max_weighted_event_v1",
        "summary": str(payload.get("summary") or "").strip()[:1600],
        "generated_at": (
            str(payload.get("generated_at")).strip()[:80]
            if payload.get("generated_at")
            else None
        ),
        "source_status": (
            payload.get("source_status")
            if isinstance(payload.get("source_status"), dict)
            else {}
        ),
        "events": events,
    }


def _budget_pause_decisions(
    *,
    settings: Settings,
    symbols: list[str],
    error: Exception,
) -> dict[str, Any]:
    decision_engine = (
        "python_agent_strategy_v2"
        if settings.python_chief_trader_enabled
        else "legacy_ai_chief_v1"
    )
    return {
        "decision_engine": decision_engine,
        "decisions": [
            {
                "symbol": symbol,
                "action": "hold",
                "confidence": 1.0,
                "thesis": "AI spend budget is paused; no new exposure.",
                "risk_note": "Existing positions remain managed by deterministic Python exits.",
            }
            for symbol in symbols
        ],
        "portfolio_note": (
            "AI provider calls are paused by the configured spend budget. "
            "New exposure is blocked while deterministic exits remain active."
        ),
        "ai_budget_paused": True,
        "ai_budget_reason": str(error)[:400],
    }


def validate_final_decisions(
    payload: dict[str, Any],
    *,
    symbols: list[str],
) -> dict[str, Any]:
    decisions = payload.get("decisions")
    if not isinstance(decisions, list):
        raise IntelligenceError("Chief trader output requires decisions array")

    normalized_symbols = {symbol.upper() for symbol in symbols}
    seen: set[str] = set()
    validated: list[dict[str, Any]] = []

    for item in decisions:
        if not isinstance(item, dict):
            raise IntelligenceError("Each decision must be an object")

        symbol = str(item.get("symbol") or "").strip().upper()
        action = str(item.get("action") or "").strip().lower()
        thesis = str(item.get("thesis") or "").strip()
        risk_note = str(item.get("risk_note") or "").strip()

        try:
            confidence = float(item.get("confidence"))
        except (TypeError, ValueError) as exc:
            raise IntelligenceError("Decision confidence must be numeric") from exc

        if symbol not in normalized_symbols or symbol in seen:
            raise IntelligenceError(f"Invalid or duplicate decision symbol: {symbol}")
        if action not in {"buy", "sell", "hold"}:
            raise IntelligenceError(f"Invalid action for {symbol}: {action}")
        if not 0 <= confidence <= 1:
            raise IntelligenceError(
                f"Confidence for {symbol} must be between 0 and 1"
            )
        if not thesis or not risk_note:
            raise IntelligenceError(
                f"Decision for {symbol} requires thesis and risk_note"
            )

        seen.add(symbol)
        validated.append(
            {
                "symbol": symbol,
                "action": action,
                "confidence": confidence,
                "thesis": thesis[:1200],
                "risk_note": risk_note[:1200],
            }
        )

    if seen != normalized_symbols:
        missing = sorted(normalized_symbols - seen)
        raise IntelligenceError(
            f"Chief trader omitted symbols: {', '.join(missing)}"
        )

    return {
        "decisions": validated,
        "portfolio_note": str(payload.get("portfolio_note") or "").strip()[:1600],
        "advisory_only": True,
    }


MARKET_STRUCTURE_AI_LEVEL_LIMIT = 3
MARKET_STRUCTURE_AI_LEVEL_FIELDS = (
    "price",
    "strength",
    "strength_label",
    "touches",
    "role_reversal",
    "avg_reaction_atr",
    "distance_pct",
)


def _compact_market_structure_levels(
    value: Any,
) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []

    compacted: list[dict[str, Any]] = []
    for item in value[:MARKET_STRUCTURE_AI_LEVEL_LIMIT]:
        if not isinstance(item, dict):
            continue
        compacted.append(
            {
                field: item.get(field)
                for field in MARKET_STRUCTURE_AI_LEVEL_FIELDS
            }
        )
    return compacted


def compact_quant_context(
    snapshots: dict[str, dict[str, dict[str, Any]]],
) -> dict[str, dict[str, dict[str, Any]]]:
    fields = (
        "id",
        "interval_minutes",
        "calculated_at",
        "source_candle_open_time",
        "close_price",
        "rsi_14",
        "ema_200",
        "ema_200_distance_pct",
        "ema_200_warmup_complete",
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
        "market_structure_version",
        "nearest_support",
        "nearest_support_strength",
        "nearest_support_distance_pct",
        "nearest_resistance",
        "nearest_resistance_strength",
        "nearest_resistance_distance_pct",
        "order_book_imbalance",
        "score",
        "bias",
    )

    return {
        symbol: {
            interval: {
                **{
                    field: snapshot.get(field)
                    for field in fields
                },
                "support_levels": _compact_market_structure_levels(
                    snapshot.get("support_levels")
                ),
                "resistance_levels": _compact_market_structure_levels(
                    snapshot.get("resistance_levels")
                ),
            }
            for interval, snapshot in interval_map.items()
        }
        for symbol, interval_map in snapshots.items()
    }


QUANT_ANALYSIS_LEVEL_LIMIT = 2
QUANT_ANALYSIS_LEVEL_FIELDS = (
    "price",
    "strength",
    "strength_label",
    "touches",
    "role_reversal",
    "avg_reaction_atr",
    "distance_pct",
)
QUANT_ANALYSIS_FIELDS = (
    "close_price",
    "rsi_14",
    "macd_histogram",
    "atr_14",
    "vwap_20",
    "momentum_10_pct",
    "volatility_20_pct",
    "nearest_support",
    "nearest_support_strength",
    "nearest_support_distance_pct",
    "nearest_resistance",
    "nearest_resistance_strength",
    "nearest_resistance_distance_pct",
    "score",
    "bias",
)
QUANT_ANALYSIS_STRUCTURE_INTERVALS = {"15", "60", "240", "1440"}


def _compact_quant_analysis_levels(
    value: Any,
) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []

    compacted: list[dict[str, Any]] = []
    for item in value[:QUANT_ANALYSIS_LEVEL_LIMIT]:
        if not isinstance(item, dict):
            continue
        compacted.append(
            {
                field: item.get(field)
                for field in QUANT_ANALYSIS_LEVEL_FIELDS
                if item.get(field) is not None
            }
        )
    return compacted


def compact_quant_analysis_context(
    snapshots: dict[str, dict[str, dict[str, Any]]],
) -> dict[str, dict[str, Any]]:
    """Build the smaller context used only by the DeepSeek Quant analyst."""

    compacted: dict[str, dict[str, Any]] = {}

    for symbol, interval_map in snapshots.items():
        live_order_book_imbalance = None
        for interval in ("1", "5", "15", "60", "240", "1440"):
            snapshot = interval_map.get(interval)
            if (
                snapshot is not None
                and snapshot.get("order_book_imbalance") is not None
            ):
                live_order_book_imbalance = snapshot["order_book_imbalance"]
                break

        timeframes: dict[str, dict[str, Any]] = {}
        for interval, snapshot in interval_map.items():
            timeframe = {
                field: snapshot.get(field)
                for field in QUANT_ANALYSIS_FIELDS
                if snapshot.get(field) is not None
            }

            if interval in QUANT_ANALYSIS_STRUCTURE_INTERVALS:
                support_levels = _compact_quant_analysis_levels(
                    snapshot.get("support_levels")
                )
                resistance_levels = _compact_quant_analysis_levels(
                    snapshot.get("resistance_levels")
                )
                if support_levels:
                    timeframe["support_levels"] = support_levels
                if resistance_levels:
                    timeframe["resistance_levels"] = resistance_levels

            timeframes[interval] = timeframe

        compacted[symbol] = {
            "live_order_book_imbalance": live_order_book_imbalance,
            "deterministic_market_regime": (
                classify_point_in_time_regime(interval_map)
            ),
            "timeframes": timeframes,
        }

    return compacted


QUANT_JSON_RETRY_REASONING_EFFORT = "none"
QUANT_JSON_RETRY_MAX_OUTPUT_TOKENS = 2048


def _retry_prompt(prompt: str, role: str) -> str:
    return (
        prompt
        + "\n\nRETRY REQUIREMENT: Your previous response for role "
        + role
        + " was invalid or truncated JSON. Re-run the same analysis using the "
        "same supplied evidence. Return one compact valid JSON object only. "
        "Do not add markdown, commentary, or facts not supported by the input. "
        "Keep the JSON concise and comfortably below the output limit."
    )


async def _call_and_store(
    *,
    role: str,
    prompt: str,
    run_id: UUID,
    providers: AIProviderClient,
    repository: Any,
    provider_budget_fallback: (
        Callable[[str], dict[str, Any]] | None
    ) = None,
    invalid_output_fallback: (
        Callable[[str], dict[str, Any]] | None
    ) = None,
    parsed_output_transform: (
        Callable[[dict[str, Any]], dict[str, Any]] | None
    ) = None,
) -> tuple[ProviderResult | None, dict[str, Any]]:
    last_error: IntelligenceError | None = None
    current_prompt = prompt

    for attempt in (1, 2):
        provider_overrides: dict[str, Any] = {}
        if attempt == 2 and role == "quant":
            provider_overrides = {
                "reasoning_effort_override": QUANT_JSON_RETRY_REASONING_EFFORT,
                "max_output_tokens_override": QUANT_JSON_RETRY_MAX_OUTPUT_TOKENS,
            }
            print(
                "[intelligence] quant JSON retry "
                f"reasoning_effort={QUANT_JSON_RETRY_REASONING_EFFORT} "
                f"max_output_tokens={QUANT_JSON_RETRY_MAX_OUTPUT_TOKENS}",
                flush=True,
            )

        try:
            result = await providers.call(
                role=role,
                system=SYSTEM_INSTRUCTION,
                prompt=current_prompt,
                **provider_overrides,
            )
        except AIProviderBudgetExceededError as exc:
            if provider_budget_fallback is None:
                raise
            parsed = provider_budget_fallback(str(exc))
            if parsed_output_transform is not None:
                parsed = parsed_output_transform(parsed)
            parsed = await _save_budget_blocked_role_output(
                run_id=run_id,
                role=role,
                parsed_output=parsed,
                repository=repository,
                reason=str(exc),
            )
            return None, parsed

        await repository.record_usage(
            run_id=run_id,
            result=result,
            purpose=(
                f"shared_intelligence:{role}"
                if attempt == 1
                else f"shared_intelligence:{role}:json_retry"
            ),
        )

        try:
            if result.finish_reason == "length":
                raise IntelligenceError(
                    f"{role} output hit the provider token limit"
                )
            parsed = parse_json_object(result.text)
        except IntelligenceError as exc:
            last_error = exc
            if attempt == 1:
                print(
                    "[intelligence] retrying malformed output "
                    f"role={role} provider={result.provider} "
                    f"finish_reason={result.finish_reason or 'unknown'}",
                    flush=True,
                )
                current_prompt = _retry_prompt(prompt, role)
                continue
            break

        if parsed_output_transform is not None:
            parsed = parsed_output_transform(parsed)

        await repository.save_output(
            run_id=run_id,
            result=result,
            parsed_output=parsed,
        )
        return result, parsed

    reason = (
        f"{role} returned invalid JSON after 2 attempts: {last_error}"
    )
    if invalid_output_fallback is not None:
        parsed = invalid_output_fallback(reason)
        if parsed_output_transform is not None:
            parsed = parsed_output_transform(parsed)
        parsed = await _save_invalid_provider_output_fallback(
            run_id=run_id,
            role=role,
            parsed_output=parsed,
            repository=repository,
            reason=reason,
        )
        return None, parsed

    raise IntelligenceError(reason)


async def _get_news_context(
    *,
    settings: Settings,
    symbols: list[str],
    now: str,
    run_id: UUID,
    providers: AIProviderClient,
    repository: Any,
    event_feeds: MarketEventFeedClient | None = None,
    market_intel_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if settings.market_intel_snapshot_enabled:
        if market_intel_snapshot is None:
            news = {
                **neutral_news_context(),
                "summary": (
                    "Market intelligence snapshot unavailable; "
                    "news/event context is neutral."
                ),
                "market_intel_snapshot": {
                    "available": False,
                    "required": True,
                },
            }
            local_result = ProviderResult(
                role="news",
                provider="python",
                model="market-intel-snapshot-missing-v1",
                text=json.dumps(news, separators=(",", ":")),
                input_tokens=0,
                output_tokens=0,
                cached_tokens=0,
                search_queries=0,
                source_urls=[],
                estimated_cost_usd=Decimal("0"),
                finish_reason="snapshot_missing",
            )
            await repository.save_output(
                run_id=run_id,
                result=local_result,
                parsed_output=news,
            )
            print(
                "[intelligence] market-intel snapshot missing; "
                "news context neutral",
                flush=True,
            )
            return news

        raw_news = dict(
            market_intel_snapshot.get("news_context") or {}
        )
        news = normalize_news_output(
            raw_news,
            symbols=symbols,
        )
        news["market_intel_snapshot"] = {
            "available": True,
            "required": True,
            "id": str(market_intel_snapshot.get("id") or ""),
            "schema_version": market_intel_snapshot.get(
                "schema_version"
            ),
            "snapshot_fingerprint": market_intel_snapshot.get(
                "snapshot_fingerprint"
            ),
            "observed_at": (
                market_intel_snapshot["observed_at"].isoformat()
                if isinstance(
                    market_intel_snapshot.get("observed_at"),
                    datetime,
                )
                else market_intel_snapshot.get("observed_at")
            ),
            "available_at": (
                market_intel_snapshot["available_at"].isoformat()
                if isinstance(
                    market_intel_snapshot.get("available_at"),
                    datetime,
                )
                else market_intel_snapshot.get("available_at")
            ),
            "freshness_seconds": market_intel_snapshot.get(
                "freshness_seconds"
            ),
        }
        source_urls = []
        for item in (
            market_intel_snapshot.get("source_manifest") or []
        ):
            if not isinstance(item, dict):
                continue
            candidate = str(
                item.get("source_url")
                or item.get("source_id")
                or ""
            ).strip()
            if candidate.startswith(("http://", "https://")):
                source_urls.append(candidate)
        local_result = ProviderResult(
            role="news",
            provider="market_intel_snapshot",
            model=str(
                market_intel_snapshot.get("schema_version")
                or "market-intel-snapshot-v1"
            ),
            text=json.dumps(raw_news, separators=(",", ":")),
            input_tokens=0,
            output_tokens=0,
            cached_tokens=0,
            search_queries=0,
            source_urls=list(dict.fromkeys(source_urls)),
            estimated_cost_usd=Decimal("0"),
            finish_reason="snapshot",
        )
        await repository.save_output(
            run_id=run_id,
            result=local_result,
            parsed_output=news,
        )
        print(
            "[intelligence] market-intel snapshot reused "
            f"id={market_intel_snapshot.get('id')} "
            f"freshness_seconds="
            f"{market_intel_snapshot.get('freshness_seconds')}",
            flush=True,
        )
        return news

    local_feeds_enabled = settings.market_event_feeds_enabled
    ai_research_enabled = settings.news_research_enabled

    if not local_feeds_enabled and not ai_research_enabled:
        print(
            "[intelligence] news/event research disabled "
            "MARKET_EVENT_FEEDS_ENABLED=false NEWS_RESEARCH_ENABLED=false",
            flush=True,
        )
        return neutral_news_context()

    cached_news = await repository.get_fresh_news_cache()
    if cached_news is not None:
        cached_output = cached_news.get("output")
        cache_provider = str(cached_news.get("provider") or "")
        cache_matches_mode = (
            (local_feeds_enabled and cache_provider == "local_feeds")
            or (
                not local_feeds_enabled
                and ai_research_enabled
                and cache_provider != "local_feeds"
            )
        )
        if (
            cache_matches_mode
            and isinstance(cached_output, dict)
            and cached_output.get("schema_version") == NEWS_SCHEMA_VERSION
        ):
            news = normalize_news_output(
                cached_output,
                symbols=symbols,
            )
            await repository.save_cached_news_output(
                run_id=run_id,
                cache=cached_news,
            )
            print(
                "[intelligence] reused news cache "
                f"cache_id={cached_news['id']} provider={cache_provider}",
                flush=True,
            )
            return news

    if local_feeds_enabled:
        feeds = event_feeds or MarketEventFeedClient(settings)
        raw_news = await feeds.fetch_news_payload(symbols=symbols)
        news = normalize_news_output(
            raw_news,
            symbols=symbols,
        )
        local_result = ProviderResult(
            role="news",
            provider="local_feeds",
            model="market-event-feeds-v1",
            text=json.dumps(raw_news, separators=(",", ":")),
            input_tokens=0,
            output_tokens=0,
            cached_tokens=0,
            search_queries=0,
            source_urls=[
                str(url)
                for url in raw_news.get("source_urls") or []
                if url
            ],
            estimated_cost_usd=Decimal("0"),
            finish_reason="stop",
        )
        await repository.save_output(
            run_id=run_id,
            result=local_result,
            parsed_output=news,
        )
        await repository.save_news_cache(
            result=local_result,
            parsed_output=news,
            ttl_seconds=settings.news_cache_ttl_seconds,
        )
        print(
            "[intelligence] local market-event feeds completed "
            f"events={len(news['events'])} "
            f"regime={news['market_regime']} "
            f"event_risk={news['event_risk']}",
            flush=True,
        )
        return news

    news_result, raw_news = await _call_and_store(
        role="news",
        run_id=run_id,
        providers=providers,
        repository=repository,
        provider_budget_fallback=lambda reason: {
            **neutral_news_context(),
            "summary": (
                "Gemini provider budget hard limit reached; "
                "news AI fallback is neutral."
            ),
            "provider_budget_reason": reason,
        },
        prompt=(
            f"Current UTC time: {now}\n"
            f"Symbols: {json.dumps(symbols)}\n\n"
            "Use Google Search to find only fresh, market-moving information "
            "relevant to BTC and ETH. Prefer primary or high-quality financial "
            "sources and ignore generic price commentary or low-signal social "
            "chatter. Return JSON with market_regime "
            "(risk_on|neutral|risk_off), summary, and events. Do not calculate "
            "the final event_risk; Python does that deterministically. Each event "
            "must include headline, category "
            "(macro|geopolitics|regulation|infrastructure|market_industry|low_signal), "
            "severity (low|medium|high|critical), impact "
            "(bullish|bearish|neutral), confidence 0..1, source_quality "
            "(low|medium|high|primary), event_time, symbols array, and surprise "
            "0..1. Surprise means how unexpected the event or released value is "
            "relative to prior expectations."
        ),
    )
    if news_result is None:
        return raw_news

    news = normalize_news_output(
        raw_news,
        symbols=symbols,
    )
    await repository.save_news_cache(
        result=news_result,
        parsed_output=news,
        ttl_seconds=settings.news_cache_ttl_seconds,
    )
    return news


def _direction_label(value: str) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {"bullish", "risk_on"}:
        return "bullish"
    if normalized in {"bearish", "risk_off"}:
        return "bearish"
    return "neutral"


def quant_macro_disagreements(
    *,
    quant_analysis: dict[str, Any],
    macro: dict[str, Any],
    symbols: list[str],
) -> list[str]:
    macro_direction = _direction_label(
        str(macro.get("macro_regime") or "neutral")
    )
    quant_symbols = quant_analysis.get("symbols") or {}
    disagreements: list[str] = []
    for symbol in symbols:
        item = (
            quant_symbols.get(symbol)
            if isinstance(quant_symbols, dict)
            else None
        )
        quant_direction = _direction_label(
            str((item or {}).get("bias") or "neutral")
        )
        if quant_direction != macro_direction:
            disagreements.append(symbol)
    return disagreements


def neutral_quant_analysis(
    symbols: list[str],
    *,
    reason: str,
) -> dict[str, Any]:
    return {
        "symbols": {
            symbol: {
                "bias": "neutral",
                "strength": 0.0,
                "timeframes": {},
                "key_signals": [],
                "risk_flags": [reason],
            }
            for symbol in symbols
        },
        "cross_market_note": reason,
        "agent_disabled": True,
        "disabled_reason": reason,
    }


def neutral_macro_context(
    *,
    reason: str,
) -> dict[str, Any]:
    return {
        "macro_regime": "neutral",
        "drivers": [],
        "btc_sensitivity": "neutral",
        "eth_sensitivity": "neutral",
        "uncertainties": [reason],
        "agent_disabled": True,
        "disabled_reason": reason,
    }


def neutral_critic_context(
    symbols: list[str],
    *,
    reason: str | None = None,
) -> dict[str, Any]:
    positioning_note = (
        reason
        or "Claude Critic skipped because DeepSeek Quant and Macro agree."
    )
    return {
        "risk_level": "low",
        "contradictions": [],
        "invalidations": [],
        "per_symbol": {
            symbol: {
                "risk_level": "low",
                "block_entry": False,
                "warning": "",
            }
            for symbol in symbols
        },
        "positioning_note": positioning_note,
        "critic_skipped": True,
        "agent_disabled": reason is not None,
        "disabled_reason": reason,
    }


async def _save_disabled_role_output(
    *,
    run_id: UUID,
    role: str,
    parsed_output: dict[str, Any],
    repository: Any,
    reason: str,
) -> dict[str, Any]:
    result = ProviderResult(
        role=role,
        provider="python",
        model="kill-switch-v1",
        text=json.dumps(parsed_output, separators=(",", ":")),
        input_tokens=0,
        output_tokens=0,
        cached_tokens=0,
        search_queries=0,
        source_urls=[],
        estimated_cost_usd=Decimal("0"),
        finish_reason="disabled",
    )
    await repository.save_output(
        run_id=run_id,
        result=result,
        parsed_output=parsed_output,
    )
    print(
        "[intelligence] AI role disabled "
        f"role={role} reason={reason}",
        flush=True,
    )
    return parsed_output


async def _save_invalid_provider_output_fallback(
    *,
    run_id: UUID,
    role: str,
    parsed_output: dict[str, Any],
    repository: Any,
    reason: str,
) -> dict[str, Any]:
    persisted_role = get_model_spec(role).role
    payload = {
        **parsed_output,
        "provider_output_invalid": True,
        "provider_output_reason": reason[:400],
    }
    result = ProviderResult(
        role=persisted_role,
        provider="python",
        model="provider-output-fallback-v1",
        text=json.dumps(payload, separators=(",", ":")),
        input_tokens=0,
        output_tokens=0,
        cached_tokens=0,
        search_queries=0,
        source_urls=[],
        estimated_cost_usd=Decimal("0"),
        finish_reason="provider_output_invalid",
    )
    await repository.save_output(
        run_id=run_id,
        result=result,
        parsed_output=payload,
    )
    print(
        "[intelligence] provider output fallback "
        f"role={role} reason={reason}",
        flush=True,
    )
    return payload


async def _save_budget_blocked_role_output(
    *,
    run_id: UUID,
    role: str,
    parsed_output: dict[str, Any],
    repository: Any,
    reason: str,
) -> dict[str, Any]:
    persisted_role = get_model_spec(role).role
    payload = {
        **parsed_output,
        "provider_budget_blocked": True,
        "provider_budget_reason": reason[:400],
    }
    result = ProviderResult(
        role=persisted_role,
        provider="python",
        model="budget-guard-v1",
        text=json.dumps(payload, separators=(",", ":")),
        input_tokens=0,
        output_tokens=0,
        cached_tokens=0,
        search_queries=0,
        source_urls=[],
        estimated_cost_usd=Decimal("0"),
        finish_reason="budget_guard",
    )
    await repository.save_output(
        run_id=run_id,
        result=result,
        parsed_output=payload,
    )
    print(
        "[intelligence] provider budget hard limit fallback "
        f"role={role} reason={reason}",
        flush=True,
    )
    return payload


def critic_has_flags(
    critic: dict[str, Any],
    *,
    symbols: list[str],
) -> bool:
    if str(critic.get("risk_level") or "").strip().lower() == "high":
        return True
    if critic.get("contradictions") or critic.get("invalidations"):
        return True
    per_symbol = critic.get("per_symbol") or {}
    if not isinstance(per_symbol, dict):
        return False
    for symbol in symbols:
        item = per_symbol.get(symbol) or {}
        if not isinstance(item, dict):
            continue
        if item.get("block_entry") is True:
            return True
        if str(item.get("risk_level") or "").strip().lower() == "high":
            return True
    return False


async def _get_fred_macro_context(
    *,
    settings: Settings,
    as_of_date: str,
    fred_client: Any | None = None,
) -> dict[str, Any]:
    disabled = {
        "schema_version": "fred-macro-pit-v1",
        "provider": "fred",
        "enabled": settings.fred_macro_enabled,
        "point_in_time": True,
        "requested_as_of_date": as_of_date,
        "available": False,
        "partial": False,
        "series_count": 0,
        "series": {},
        "errors": {},
    }
    if not settings.fred_macro_enabled:
        return disabled
    if not settings.fred_api_key.strip():
        return {
            **disabled,
            "error": "FRED_API_KEY is not configured",
        }

    client = fred_client or FredMacroClient(settings)
    try:
        context = await client.fetch_context(
            as_of_date=as_of_date,
            series_ids=settings.fred_macro_series_list,
        )
    except Exception as exc:
        return {
            **disabled,
            "error": type(exc).__name__,
        }

    return {
        **context,
        "enabled": True,
    }


async def _get_macro_context(
    *,
    settings: Settings,
    run_id: UUID,
    news: dict[str, Any],
    quant_analysis: dict[str, Any],
    providers: AIProviderClient,
    repository: Any,
    as_of_date: str | None = None,
    fred_client: Any | None = None,
    market_intel_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not settings.claude_macro_enabled:
        reason = "Macro disabled by CLAUDE_MACRO_ENABLED=false."
        return await _save_disabled_role_output(
            run_id=run_id,
            role="macro",
            parsed_output=neutral_macro_context(reason=reason),
            repository=repository,
            reason=reason,
        )

    if (
        settings.market_intel_snapshot_enabled
        and market_intel_snapshot is None
    ):
        reason = (
            "Required market intelligence snapshot is unavailable; "
            "Macro context is neutral and no provider fallback is allowed."
        )
        parsed_output = {
            **neutral_macro_context(reason=reason),
            "deterministic_macro_context": {
                "fred": {
                    "schema_version": "fred-macro-pit-v1",
                    "provider": "fred",
                    "enabled": settings.fred_macro_enabled,
                    "point_in_time": True,
                    "available": False,
                    "partial": False,
                    "series_count": 0,
                    "series": {},
                    "errors": {},
                    "snapshot_missing": True,
                },
                "market_intel_snapshot_id": None,
                "market_intel_snapshot_fingerprint": None,
            },
        }
        return await _save_disabled_role_output(
            run_id=run_id,
            role="macro",
            parsed_output=parsed_output,
            repository=repository,
            reason=reason,
        )

    macro_spec = get_model_spec("macro")
    macro_as_of_date = (
        as_of_date
        or datetime.now(timezone.utc).date().isoformat()
    )
    cached = await repository.get_fresh_role_output(
        role="macro",
        ttl_seconds=settings.macro_analysis_cache_seconds,
    )
    cached_output = (
        cached.get("output")
        if cached is not None and isinstance(cached.get("output"), dict)
        else None
    )
    deterministic_context = (
        (cached_output or {}).get("deterministic_macro_context", {})
        if isinstance(
            (cached_output or {}).get("deterministic_macro_context"),
            dict,
        )
        else {}
    )
    cached_fred = deterministic_context.get("fred")
    current_snapshot_fingerprint = (
        str(
            market_intel_snapshot.get("snapshot_fingerprint")
            or ""
        )
        if market_intel_snapshot is not None
        else ""
    )
    cached_snapshot_fingerprint = str(
        deterministic_context.get(
            "market_intel_snapshot_fingerprint"
        )
        or ""
    )
    # The immutable snapshot fingerprint binds per-cycle timestamps, so it
    # changes on every Market Intelligence poll. Matching on it alone would
    # re-run Macro on every Intelligence cycle and bypass the intended
    # MACRO_ANALYSIS_CACHE_SECONDS window. Identical evidence content (same
    # news events and same point-in-time FRED vintage) may reuse the cache.
    current_snapshot_content_fingerprint = (
        snapshot_content_fingerprint(market_intel_snapshot) or ""
    )
    cached_snapshot_content_fingerprint = str(
        deterministic_context.get(
            "market_intel_snapshot_content_fingerprint"
        )
        or ""
    )
    current_macro_input_fingerprint = _macro_analysis_input_fingerprint(
        news=news,
        quant_analysis=quant_analysis,
        market_intel_snapshot=market_intel_snapshot,
    )
    cached_macro_input_fingerprint = str(
        deterministic_context.get(
            "macro_analysis_input_fingerprint"
        )
        or ""
    )
    # A snapshot fingerprint alone is not a safe cache key because the same
    # Market Intelligence snapshot may be interpreted against newer Quant
    # output. Reuse requires an exact hash of every variable prompt input.
    snapshot_cache_match = bool(current_macro_input_fingerprint) and (
        cached_macro_input_fingerprint
        == current_macro_input_fingerprint
    )
    cache_matches_macro_agent = (
        cached is not None
        and str(cached.get("provider") or "") == macro_spec.provider
        and str(cached.get("model") or "") == macro_spec.model
        and isinstance(cached_output, dict)
        and not bool(cached_output.get("agent_disabled"))
        and (
            (
                settings.market_intel_snapshot_enabled
                and snapshot_cache_match
            )
            or (
                not settings.market_intel_snapshot_enabled
                and (
                    not settings.fred_macro_enabled
                    or (
                        isinstance(cached_fred, dict)
                        and cached_fred.get("requested_as_of_date")
                        == macro_as_of_date
                    )
                )
            )
        )
    )
    if cache_matches_macro_agent:
        await repository.save_cached_role_output(
            run_id=run_id,
            role="macro",
            cache=cached,
        )
        print(
            "[intelligence] reused macro cache "
            f"provider={macro_spec.provider} model={macro_spec.model} "
            f"age_window_seconds={settings.macro_analysis_cache_seconds} "
            "cached_snapshot_fingerprint="
            f"{cached_snapshot_fingerprint or 'none'} "
            "current_snapshot_fingerprint="
            f"{current_snapshot_fingerprint or 'none'} "
            "macro_input_fingerprint="
            f"{current_macro_input_fingerprint}",
            flush=True,
        )
        return cached["output"]

    if cached is not None:
        print(
            "[intelligence] ignored stale macro cache "
            f"cached_provider={cached.get('provider')} "
            f"cached_model={cached.get('model')} "
            f"active_provider={macro_spec.provider} "
            f"active_model={macro_spec.model}",
            flush=True,
        )

    if settings.market_intel_snapshot_enabled:
        if market_intel_snapshot is None:
            fred_context = {
                "schema_version": "fred-macro-pit-v1",
                "provider": "fred",
                "enabled": settings.fred_macro_enabled,
                "point_in_time": True,
                "requested_as_of_date": macro_as_of_date,
                "available": False,
                "partial": False,
                "series_count": 0,
                "series": {},
                "errors": {},
                "snapshot_missing": True,
            }
        else:
            fred_context = dict(
                market_intel_snapshot.get("macro_context")
                or {}
            )
    else:
        fred_context = await _get_fred_macro_context(
            settings=settings,
            as_of_date=macro_as_of_date,
            fred_client=fred_client,
        )

    _, macro = await _call_and_store(
        role="macro",
        run_id=run_id,
        providers=providers,
        repository=repository,
        provider_budget_fallback=lambda reason: neutral_macro_context(
            reason=(
                "Macro provider budget hard limit reached; "
                + reason
            )
        ),
        parsed_output_transform=lambda payload: {
            **(
                validate_macro_output(payload)
                if not payload.get("agent_disabled")
                and "macro_output_validation" not in payload
                else payload
            ),
            "deterministic_macro_context": {
                "fred": fred_context,
                "market_intel_snapshot_id": (
                    str(market_intel_snapshot.get("id") or "")
                    if market_intel_snapshot is not None
                    else None
                ),
                "market_intel_snapshot_fingerprint": (
                    market_intel_snapshot.get(
                        "snapshot_fingerprint"
                    )
                    if market_intel_snapshot is not None
                    else None
                ),
                "market_intel_snapshot_content_fingerprint": (
                    current_snapshot_content_fingerprint or None
                ),
                "macro_analysis_input_fingerprint": (
                    current_macro_input_fingerprint
                ),
                "macro_prompt_version": MACRO_PROMPT_VERSION,
            },
        },
        prompt=build_macro_prompt(
            news=news,
            fred_context=fred_context,
            quant_analysis=quant_analysis,
        ),
    )
    return macro


async def run_intelligence_cycle(
    *,
    settings: Settings,
    repository: Any | None = None,
    providers: AIProviderClient | None = None,
    market_intelligence_repository: Any | None = None,
) -> dict[str, Any]:
    repo = repository or create_intelligence_repository(settings)
    ai = providers or AIProviderClient(settings)

    market_intel_snapshot: dict[str, Any] | None = None
    snapshot_repository: Any | None = None
    if settings.market_intel_snapshot_enabled:
        snapshot_repository = (
            market_intelligence_repository
            or PostgresMarketIntelligenceSnapshotRepository(
                database_url=settings.database_url
            )
        )
        try:
            market_intel_snapshot = (
                await snapshot_repository.get_latest_fresh(
                    max_age_seconds=(
                        settings.market_intel_snapshot_max_age_seconds
                    )
                )
            )
        except MarketIntelligenceSnapshotRepositoryError as exc:
            print(
                "[intelligence] market-intel snapshot read failed "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )
            market_intel_snapshot = None

    exchange = settings.market_data_provider.lower()
    symbols = settings.market_data_symbol_list
    analysis_intervals = settings.analysis_timeframe_list
    snapshots = await repo.get_latest_quant_snapshots(
        exchange=exchange,
        symbols=symbols,
        interval_minutes=analysis_intervals,
    )

    missing = [
        f"{symbol}:{interval}m"
        for symbol in symbols
        for interval in settings.quant_timeframe_list
        if str(interval) not in snapshots.get(symbol, {})
    ]
    if missing:
        raise IntelligenceError(
            "Missing quant snapshots for: " + ", ".join(missing)
        )

    missing_macro = [
        f"{symbol}:{interval}m"
        for symbol in symbols
        for interval in settings.macro_structure_timeframe_list
        if str(interval) not in snapshots.get(symbol, {})
    ]
    if missing_macro:
        print(
            "[intelligence] macro structure warming up "
            f"missing={','.join(missing_macro)}",
            flush=True,
        )

    quant_context = compact_quant_context(snapshots)
    quant_analysis_context = compact_quant_analysis_context(snapshots)
    run_id = await repo.create_run(
        exchange=exchange,
        symbols=symbols,
        quant_snapshot_ids=[
            int(snapshots[symbol][str(interval)]["id"])
            for symbol in symbols
            for interval in analysis_intervals
            if str(interval) in snapshots.get(symbol, {})
        ],
        quant_context=quant_context,
    )
    now = datetime.now(timezone.utc).isoformat()

    try:
        if (
            market_intel_snapshot is not None
            and snapshot_repository is not None
        ):
            await snapshot_repository.link_intelligence_run(
                intelligence_run_id=run_id,
                snapshot_id=market_intel_snapshot["id"],
            )

        news = await _get_news_context(
            settings=settings,
            symbols=symbols,
            now=now,
            run_id=run_id,
            providers=ai,
            repository=repo,
            market_intel_snapshot=market_intel_snapshot,
        )

        if settings.deepseek_quant_enabled:
            quant_result, quant_analysis = await _call_and_store(
                role="quant",
                run_id=run_id,
                providers=ai,
                repository=repo,
                provider_budget_fallback=lambda reason: neutral_quant_analysis(
                    symbols,
                    reason=(
                        "DeepSeek Quant provider budget hard limit reached; "
                        + reason
                    ),
                ),
                invalid_output_fallback=lambda reason: neutral_quant_analysis(
                    symbols,
                    reason=(
                        "DeepSeek Quant returned unusable JSON after bounded retry; "
                        + reason
                    ),
                ),
                prompt=(
                    "Deterministic quant analysis context:\n"
                    f"{json.dumps(quant_analysis_context, separators=(',', ':'))}\n\n"
                    "Interpret the supplied multi-timeframe measurements. "
                    "live_order_book_imbalance is one current microstructure reading "
                    "per symbol; do not reinterpret it as a 4h/1d measurement. Pay "
                    "special attention to strong/weak support and resistance zones, "
                    "distance to the nearest level, repeated touches, role reversals "
                    "and agreement across timeframes. Treat 240m (4h) and 1440m (1d) "
                    "as higher-timeframe market-structure context for major zones, "
                    "breakout/breakdown risk and broader trend location. They are not "
                    "direct short-horizon entry weights. Treat levels as probabilistic "
                    "context, never guarantees. Do not recalculate indicators and "
                    "do not use outside market facts. "
                    "Return a compact JSON object with a symbols object keyed by "
                    f"{' and '.join(symbols)}. Each symbol must contain composite bias "
                    "(bullish|neutral|bearish), strength from 0 to 1, a timeframes "
                    "object describing 1m/5m/15m/60m agreement or conflict and, when "
                    "available, 240m/1440m structural context. Each timeframe entry "
                    "must contain bias plus one short note no longer than 120 "
                    "characters. key_signals and risk_flags must each contain at most "
                    "5 short items. Also include cross_market_note no longer than 240 "
                    "characters."
                ),
            )
            if quant_result is not None:
                print(
                    "[intelligence] quant completed "
                    f"input_tokens={quant_result.input_tokens} "
                    f"output_tokens={quant_result.output_tokens} "
                    f"finish_reason={quant_result.finish_reason or 'unknown'}",
                    flush=True,
                )
        else:
            quant_reason = (
                "DeepSeek Quant disabled by DEEPSEEK_QUANT_ENABLED=false; "
                "deterministic Python quant snapshots remain active."
            )
            quant_analysis = await _save_disabled_role_output(
                run_id=run_id,
                role="quant",
                parsed_output=neutral_quant_analysis(
                    symbols,
                    reason=quant_reason,
                ),
                repository=repo,
                reason=quant_reason,
            )

        macro = await _get_macro_context(
            settings=settings,
            run_id=run_id,
            news=news,
            quant_analysis=quant_analysis,
            providers=ai,
            repository=repo,
            as_of_date=now[:10],
            market_intel_snapshot=market_intel_snapshot,
        )

        gate_inputs_enabled = (
            settings.deepseek_quant_enabled
            and settings.claude_macro_enabled
            and not bool(quant_analysis.get("agent_disabled"))
            and not bool(macro.get("agent_disabled"))
        )
        disagreements = (
            quant_macro_disagreements(
                quant_analysis=quant_analysis,
                macro=macro,
                symbols=symbols,
            )
            if gate_inputs_enabled
            else []
        )

        critic_called = False
        critic_reason: str | None = None
        if not settings.claude_critic_enabled:
            critic_reason = (
                "Claude Critic disabled by CLAUDE_CRITIC_ENABLED=false."
            )
            critic = await _save_disabled_role_output(
                run_id=run_id,
                role="critic",
                parsed_output=neutral_critic_context(
                    symbols,
                    reason=critic_reason,
                ),
                repository=repo,
                reason=critic_reason,
            )
        elif settings.python_chief_trader_enabled and disagreements:
            critic_called = True
            critic_instruction = (
                "Act as an independent critic and adversarial counterparty. "
                "DeepSeek Quant and Claude Macro disagree for: "
                + ", ".join(disagreements)
                + ". Look for contradictions, overconfidence, stale assumptions, "
                "event risk, weak evidence and reasons not to add exposure. "
                "You may only reduce risk; you do not create BUY/SELL decisions. "
                "Return JSON with global risk_level (low|medium|high), "
                "contradictions array, invalidations array, and a per_symbol "
                f"object keyed by {' and '.join(symbols)}. Each symbol must contain "
                "risk_level (low|medium|high), block_entry boolean, and warning. "
                "Set block_entry=true only when the supplied evidence supports "
                "blocking new exposure. Also include positioning_note."
            )
            _, critic = await _call_and_store(
                role="critic",
                run_id=run_id,
                providers=ai,
                repository=repo,
                provider_budget_fallback=lambda reason: neutral_critic_context(
                    symbols,
                    reason=(
                        "Claude Critic provider budget hard limit reached; "
                        + reason
                    ),
                ),
                prompt=(
                    "Quant context:\n"
                    f"{json.dumps(quant_context, separators=(',', ':'))}\n"
                    "News:\n"
                    f"{json.dumps(news, separators=(',', ':'))}\n"
                    "Quant interpretation:\n"
                    f"{json.dumps(quant_analysis, separators=(',', ':'))}\n"
                    "Macro:\n"
                    f"{json.dumps(macro, separators=(',', ':'))}\n\n"
                    + critic_instruction
                ),
            )
        elif settings.python_chief_trader_enabled:
            critic = neutral_critic_context(symbols)
            local_critic = ProviderResult(
                role="critic",
                provider="python",
                model="agreement-gate-v1",
                text=json.dumps(critic, separators=(",", ":")),
                input_tokens=0,
                output_tokens=0,
                cached_tokens=0,
                search_queries=0,
                source_urls=[],
                estimated_cost_usd=Decimal("0"),
                finish_reason="deterministic",
            )
            await repo.save_output(
                run_id=run_id,
                result=local_critic,
                parsed_output=critic,
            )
        else:
            critic_called = True
            critic_instruction = (
                "Act as an independent critic. Look for contradictions, "
                "overconfidence, stale assumptions, event risk, weak evidence and "
                "reasons not to trade. Return JSON with risk_level "
                "(low|medium|high), contradictions array, invalidations array, "
                f"per_symbol object for {' and '.join(symbols)} containing risk and "
                "warning, plus positioning_note."
            )
            _, critic = await _call_and_store(
                role="critic",
                run_id=run_id,
                providers=ai,
                repository=repo,
                provider_budget_fallback=lambda reason: neutral_critic_context(
                    symbols,
                    reason=(
                        "Claude Critic provider budget hard limit reached; "
                        + reason
                    ),
                ),
                prompt=(
                    "Quant context:\n"
                    f"{json.dumps(quant_context, separators=(',', ':'))}\n"
                    "News:\n"
                    f"{json.dumps(news, separators=(',', ':'))}\n"
                    "Quant interpretation:\n"
                    f"{json.dumps(quant_analysis, separators=(',', ':'))}\n"
                    "Macro:\n"
                    f"{json.dumps(macro, separators=(',', ':'))}\n\n"
                    + critic_instruction
                ),
            )

        if settings.python_chief_trader_enabled:
            synthesis_available = False
            openai_synthesis_called = False
            needs_synthesis = (
                bool(disagreements)
                or critic_has_flags(
                    critic,
                    symbols=symbols,
                )
            )
            if needs_synthesis and settings.openai_synthesis_enabled:
                openai_synthesis_called = True
                try:
                    synthesis_result, synthesis = await _call_and_store(
                        role="synthesis",
                        run_id=run_id,
                        providers=ai,
                        repository=repo,
                        provider_budget_fallback=lambda reason: {
                            "provider_budget_blocked": True,
                            "provider_budget_reason": reason,
                            "market_summary": (
                                "OpenAI synthesis skipped because its "
                                "provider budget hard limit was reached."
                            ),
                        },
                        prompt=(
                            f"Current UTC time: {now}\n"
                            "Deterministic market context:\n"
                            f"{json.dumps(quant_context, separators=(',', ':'))}\n"
                            "Fresh news:\n"
                            f"{json.dumps(news, separators=(',', ':'))}\n"
                            "Quant interpretation:\n"
                            f"{json.dumps(quant_analysis, separators=(',', ':'))}\n"
                            "Macro analysis:\n"
                            f"{json.dumps(macro, separators=(',', ':'))}\n"
                            "Independent critic:\n"
                            f"{json.dumps(critic, separators=(',', ':'))}\n\n"
                            "You are a synthesis/explanation analyst only. Python, "
                            "not you, will produce every BUY/SELL/HOLD action and "
                            "position decision. Do not output, imply or recommend a "
                            "trade action, position size or order. Explain agreement, "
                            "disagreement, evidence quality and uncertainty. Return "
                            "JSON with market_summary, a per_symbol object keyed by "
                            f"{' and '.join(symbols)} where each symbol contains "
                            "evidence_for, evidence_against, risk_summary and "
                            "uncertainties, plus portfolio_observations. Do not "
                            "include an action field."
                        ),
                    )
                    synthesis_available = (
                        synthesis_result is not None
                        and bool(synthesis)
                    )
                except AIBudgetBlockedError:
                    raise
                except Exception as exc:
                    print(
                        "[intelligence] optional OpenAI synthesis failed "
                        f"error={type(exc).__name__}: {exc}",
                        flush=True,
                    )

            final_decisions = {
                "decision_engine": "python_agent_strategy_v2",
                "decisions": [],
                "portfolio_note": (
                    "Final trade actions are produced per agent by deterministic "
                    "Python strategy scoring and then gated by deterministic "
                    "Risk Guard."
                ),
                "openai_synthesis_advisory_only": True,
                "synthesis_available": synthesis_available,
                "analysis_gate": {
                    "deepseek_macro_disagreements": disagreements,
                    "critic_called": critic_called,
                    "openai_synthesis_called": openai_synthesis_called,
                    "kill_switches": {
                        "deepseek_quant_enabled": (
                            settings.deepseek_quant_enabled
                        ),
                        "claude_macro_enabled": (
                            settings.claude_macro_enabled
                        ),
                        "claude_critic_enabled": (
                            settings.claude_critic_enabled
                        ),
                        "openai_synthesis_enabled": (
                            settings.openai_synthesis_enabled
                        ),
                    },
                    "gate_inputs_enabled": gate_inputs_enabled,
                    "critic_skipped_reason": critic_reason,
                },
            }
        else:
            _, chief = await _call_and_store(
                role="chief_trader",
                run_id=run_id,
                providers=ai,
                repository=repo,
                provider_budget_fallback=lambda reason: {
                    "decisions": [
                        {
                            "symbol": symbol,
                            "action": "hold",
                            "confidence": 1.0,
                            "thesis": (
                                "OpenAI provider budget hard limit reached; "
                                "no new exposure."
                            ),
                            "risk_note": reason,
                        }
                        for symbol in symbols
                    ],
                    "portfolio_note": (
                        "Legacy AI chief is budget-blocked. "
                        "Deterministic exits remain active."
                    ),
                },
                prompt=(
                    f"Current UTC time: {now}\n"
                    "Deterministic market context:\n"
                    f"{json.dumps(quant_context, separators=(',', ':'))}\n"
                    "Fresh news:\n"
                    f"{json.dumps(news, separators=(',', ':'))}\n"
                    "Quant interpretation:\n"
                    f"{json.dumps(quant_analysis, separators=(',', ':'))}\n"
                    "Macro analysis:\n"
                    f"{json.dumps(macro, separators=(',', ':'))}\n"
                    "Independent critic:\n"
                    f"{json.dumps(critic, separators=(',', ':'))}\n\n"
                    "Synthesize the evidence. HOLD is fully valid and preferable "
                    "when evidence is weak or conflicting. These are advisory "
                    "intents only; a deterministic Risk Guard will later decide "
                    "whether an order is allowed. Return JSON with a decisions "
                    "array containing exactly one object for each supplied symbol. "
                    "Each object requires symbol, action (buy|sell|hold), "
                    "confidence 0 to 1, thesis, and risk_note. Also include "
                    "portfolio_note."
                ),
            )
            final_decisions = validate_final_decisions(
                chief,
                symbols=symbols,
            )
            final_decisions["decision_engine"] = "legacy_ai_chief_v1"

        total_cost = await repo.complete_run(
            run_id=run_id,
            final_decisions=final_decisions,
        )

        return {
            "run_id": str(run_id),
            "symbols": symbols,
            "final_decisions": final_decisions,
            "estimated_ai_cost_usd": str(total_cost),
        }
    except AIBudgetBlockedError as exc:
        final_decisions = _budget_pause_decisions(
            settings=settings,
            symbols=symbols,
            error=exc,
        )
        total_cost = await repo.complete_run(
            run_id=run_id,
            final_decisions=final_decisions,
        )
        print(
            "[intelligence] AI budget paused "
            f"run_id={run_id} reason={exc}",
            flush=True,
        )
        return {
            "run_id": str(run_id),
            "symbols": symbols,
            "final_decisions": final_decisions,
            "estimated_ai_cost_usd": str(total_cost),
        }
    except Exception as exc:
        try:
            await repo.fail_run(
                run_id=run_id,
                error=f"{type(exc).__name__}: {exc}",
            )
        except Exception:
            pass
        raise
