import json
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.ai.providers import AIProviderClient, ProviderResult
from app.config import Settings
from app.services.intelligence_repository import SupabaseIntelligenceRepository


class IntelligenceError(RuntimeError):
    pass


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
    repository: SupabaseIntelligenceRepository,
) -> tuple[ProviderResult, dict[str, Any]]:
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

        result = await providers.call(
            role=role,
            system=SYSTEM_INSTRUCTION,
            prompt=current_prompt,
            **provider_overrides,
        )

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

        await repository.save_output(
            run_id=run_id,
            result=result,
            parsed_output=parsed,
        )
        return result, parsed

    raise IntelligenceError(
        f"{role} returned invalid JSON after 2 attempts: {last_error}"
    )


async def run_intelligence_cycle(
    *,
    settings: Settings,
    repository: SupabaseIntelligenceRepository | None = None,
    providers: AIProviderClient | None = None,
) -> dict[str, Any]:
    repo = repository or SupabaseIntelligenceRepository(
        supabase_url=settings.supabase_url,
        secret_key=settings.supabase_secret_key,
    )
    ai = providers or AIProviderClient(settings)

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
        cached_news = await repo.get_fresh_news_cache()
        if cached_news is not None:
            news = cached_news["output"]
            await repo.save_cached_news_output(
                run_id=run_id,
                cache=cached_news,
            )
            print(
                "[intelligence] reused news cache "
                f"cache_id={cached_news['id']}",
                flush=True,
            )
        else:
            news_result, news = await _call_and_store(
                role="news",
                run_id=run_id,
                providers=ai,
                repository=repo,
                prompt=(
                    f"Current UTC time: {now}\n"
                    f"Symbols: {json.dumps(symbols)}\n\n"
                    "Use Google Search to find only fresh, market-moving information "
                    "relevant to BTC and ETH. Prefer primary or high-quality financial "
                    "sources. Ignore generic price commentary and low-signal social "
                    "chatter. Return JSON with market_regime "
                    "(risk_on|neutral|risk_off), event_risk from 0 to 1, summary, and "
                    "events. Each event requires headline, impact "
                    "(bullish|bearish|neutral), symbols array, and confidence 0 to 1."
                ),
            )
            await repo.save_news_cache(
                result=news_result,
                parsed_output=news,
                ttl_seconds=settings.news_cache_ttl_seconds,
            )

        quant_result, quant_analysis = await _call_and_store(
            role="quant",
            run_id=run_id,
            providers=ai,
            repository=repo,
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
                "BTC/USD and ETH/USD. Each symbol must contain composite bias "
                "(bullish|neutral|bearish), strength from 0 to 1, a timeframes "
                "object describing 1m/5m/15m/60m agreement or conflict and, when "
                "available, 240m/1440m structural context. Each timeframe entry "
                "must contain bias plus one short note no longer than 120 "
                "characters. key_signals and risk_flags must each contain at most "
                "5 short items. Also include cross_market_note no longer than 240 "
                "characters."
            ),
        )
        print(
            "[intelligence] quant completed "
            f"input_tokens={quant_result.input_tokens} "
            f"output_tokens={quant_result.output_tokens} "
            f"finish_reason={quant_result.finish_reason or 'unknown'}",
            flush=True,
        )

        _, macro = await _call_and_store(
            role="macro",
            run_id=run_id,
            providers=ai,
            repository=repo,
            prompt=(
                f"Current UTC time: {now}\n"
                "Fresh research from Gemini:\n"
                f"{json.dumps(news, separators=(',', ':'))}\n"
                "Deterministic quant interpretation:\n"
                f"{json.dumps(quant_analysis, separators=(',', ':'))}\n\n"
                "Assess macro and cross-asset implications using only this shared "
                "research. Do not invent unseen news or economic releases. Return "
                'JSON with "macro_regime" (risk_on|neutral|risk_off), "drivers" '
                'array, "btc_sensitivity", "eth_sensitivity", and "uncertainties" '
                "array."
            ),
        )

        _, critic = await _call_and_store(
            role="critic",
            run_id=run_id,
            providers=ai,
            repository=repo,
            prompt=(
                "Quant context:\n"
                f"{json.dumps(quant_context, separators=(',', ':'))}\n"
                "News:\n"
                f"{json.dumps(news, separators=(',', ':'))}\n"
                "Quant interpretation:\n"
                f"{json.dumps(quant_analysis, separators=(',', ':'))}\n"
                "Macro:\n"
                f"{json.dumps(macro, separators=(',', ':'))}\n\n"
                "Act as an independent critic. Look for contradictions, "
                "overconfidence, stale assumptions, event risk, weak evidence and "
                "reasons not to trade. Return JSON with risk_level "
                "(low|medium|high), contradictions array, invalidations array, "
                "per_symbol object for BTC/USD and ETH/USD containing risk and "
                "warning, plus positioning_note."
            ),
        )

        _, chief = await _call_and_store(
            role="chief_trader",
            run_id=run_id,
            providers=ai,
            repository=repo,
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
                "Synthesize the evidence. HOLD is fully valid and preferable when "
                "evidence is weak or conflicting. These are advisory intents only; "
                "a deterministic Risk Guard will later decide whether an order is "
                "allowed. Return JSON with a decisions array containing exactly one "
                "object for each supplied symbol. Each object requires symbol, "
                "action (buy|sell|hold), confidence 0 to 1, thesis, and risk_note. "
                "Also include portfolio_note."
            ),
        )

        final_decisions = validate_final_decisions(chief, symbols=symbols)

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
    except Exception as exc:
        try:
            await repo.fail_run(
                run_id=run_id,
                error=f"{type(exc).__name__}: {exc}",
            )
        except Exception:
            pass
        raise
