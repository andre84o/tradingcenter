import json
from datetime import datetime, timezone
from decimal import Decimal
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


def compact_quant_context(
    snapshots: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    fields = (
        "id",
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
        "order_book_imbalance",
        "score",
        "bias",
    )

    return {
        symbol: {field: snapshot.get(field) for field in fields}
        for symbol, snapshot in snapshots.items()
    }


async def _call_and_store(
    *,
    role: str,
    prompt: str,
    run_id: UUID,
    providers: AIProviderClient,
    repository: SupabaseIntelligenceRepository,
) -> tuple[ProviderResult, dict[str, Any]]:
    result = await providers.call(
        role=role,
        system=SYSTEM_INSTRUCTION,
        prompt=prompt,
    )
    parsed = parse_json_object(result.text)
    await repository.save_output(
        run_id=run_id,
        result=result,
        parsed_output=parsed,
    )
    return result, parsed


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
    snapshots = await repo.get_latest_quant_snapshots(
        exchange=exchange,
        symbols=symbols,
        interval_minutes=settings.market_data_candle_interval_minutes,
    )

    if set(snapshots) != set(symbols):
        missing = sorted(set(symbols) - set(snapshots))
        raise IntelligenceError(
            f"Missing quant snapshots for: {', '.join(missing)}"
        )

    quant_context = compact_quant_context(snapshots)
    run_id = await repo.create_run(
        exchange=exchange,
        symbols=symbols,
        quant_snapshot_ids=[int(snapshots[symbol]["id"]) for symbol in symbols],
    )
    total_cost = Decimal("0")
    now = datetime.now(timezone.utc).isoformat()

    try:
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
        total_cost += news_result.estimated_cost_usd

        quant_result, quant_analysis = await _call_and_store(
            role="quant",
            run_id=run_id,
            providers=ai,
            repository=repo,
            prompt=(
                "Deterministic quant snapshots:\n"
                f"{json.dumps(quant_context, separators=(',', ':'))}\n\n"
                "Interpret the supplied measurements. Do not recalculate indicators "
                "and do not use outside market facts. Return a JSON object with "
                'a "symbols" object keyed by BTC/USD and ETH/USD. Each symbol must '
                'contain "bias" (bullish|neutral|bearish), "strength" from 0 to 1, '
                '"key_signals" array and "risk_flags" array. Also include '
                '"cross_market_note".'
            ),
        )
        total_cost += quant_result.estimated_cost_usd

        macro_result, macro = await _call_and_store(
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
        total_cost += macro_result.estimated_cost_usd

        critic_result, critic = await _call_and_store(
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
        total_cost += critic_result.estimated_cost_usd

        chief_result, chief = await _call_and_store(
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
        total_cost += chief_result.estimated_cost_usd

        final_decisions = validate_final_decisions(chief, symbols=symbols)

        await repo.complete_run(
            run_id=run_id,
            final_decisions=final_decisions,
            total_ai_cost_usd=total_cost,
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
