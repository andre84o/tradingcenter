"""Strategy Lab discovery: DeepSeek proposes new research strategies.

Run by the Research Test-Robot (``run_research_orchestrator.py``: before the
nightly queue, or ``discover`` by hand) when ``STRATEGY_LAB_DISCOVERY_ENABLED``
is true. One run:

1. Gates, cheapest first and without any AI call: the flag, one run at a
   time, the interval since the last completed run, the number of proposals
   still waiting for the operator, and the Strategy Lab AI spend today.
2. The testable universe: every candidate symbol (``MARKET_DATA_SYMBOLS``,
   the research profile symbols and ``STRATEGY_LAB_EXTRA_SYMBOLS``) and
   Strategy Lab timeframe whose ``historical_candles`` cover the in-sample
   and out-of-sample test periods (``research_data_check``, the robot's own
   rule). Nothing is assumed about BTC, ETH or 5m.
3. The evidence pack (deterministic Python): completed research results,
   Knowledge Bank verdicts, historical regime hypotheses, Strategy Lab test
   results, PAPER learning findings, per-symbol market regime statistics,
   and (``strategy_lab_knowledge``) the rules and hypotheses Research
   Learning extracted from books, videos, images and text (S), the
   Knowledge Bank historical-validation and regime results (B) and the
   Research Learning record of every finished Strategy Lab test (T), with
   the stored Volatility Intelligence profile of each experiment attached
   to the item that already stands for it as ``derived_analysis`` (only a
   ``V`` item when none does; never a Monte Carlo result). The
   items are ranked for at most ``STRATEGY_LAB_FOCUS_COUNT`` research
   focuses (a strategy family on a symbol and timeframe) and capped at
   ``STRATEGY_LAB_KNOWLEDGE_MAX_ITEMS``. Every item gets a reference (R1,
   S2, M3 ...) the AI must cite; items that contradict a focus are listed.
4. When the pack's fingerprint equals the last completed run's, the run is
   skipped: no identical analysis is paid for twice. Without any research
   item (only market statistics) the run is skipped before the AI call.
5. One ``strategy_discovery`` call (DeepSeek Flash, JSON mode), at most one
   retry for an unreadable answer, cost recorded in ``ai_usage`` as
   ``strategy_lab:discovery`` (research cost, never trading PnL). The AI
   must state a trading thesis (``strategy_lab_thesis``) per proposal, or
   abstain with a reason.
6. Every proposal goes through ``strategy_lab_spec.normalize_proposal``
   (with the thesis and strict reference checks) and the duplicate check
   (exact spec, same rules as a stored proposal or research candidate,
   similar ideas). Valid ones are stored as ``proposed`` and, carrying a
   validated thesis, as ``autopilot_eligible``: the research-only autopilot
   (``strategy_lab_autopilot``) may build and test them when it is on.

Holdout. The holdout validation block (Research Validation v2: block 5,
2025-01-01 .. 2026-06-30) is kept out of discovery: no research result,
regime statistic or Strategy Lab result from that period is in the pack
(data ends with block 4, 2024-12-31), so a Strategy Lab strategy's holdout
block stays data the proposing AI never saw. A test is left out when it is
a holdout look for its own timeframe (``entry_is_holdout``: also the legacy
step 2 and the 1m holdout). PAPER learning findings are only used when they
start after that period.
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from typing import Any

from app.services.research_evidence_status import HOLDOUT_FILTER_VERSION, entry_is_holdout
from app.services.research_test_profiles import (
    PROFILES,
    VALIDATION_BLOCKS,
    blocks_for,
    development_blocks,
    holdout_block,
)
from app.services.strategy_lab_knowledge import (
    KNOWLEDGE_VERSION,
    PostgresStrategyLabKnowledgeReader,
    attach_volatility_profiles,
    bank_item,
    learning_item,
    select_knowledge,
    select_volatility_profiles,
    source_item,
    tag_existing,
)
from app.services.strategy_lab_spec import (
    LAB_TIMEFRAMES,
    StrategySpecError,
    canonical_json,
    catalog,
    normalize_proposal,
    rule_signature,
    similarity,
    timeframe_label,
)

DISCOVERY_VERSION = "strategy-lab-discovery-v1"
DISCOVERY_ROLE = "strategy_discovery"
AI_USAGE_PURPOSE = "strategy_lab:discovery"
AI_USAGE_PREFIX = "strategy_lab:"
# A skip for budget reasons starts with this, so the dashboard can say so.
BUDGET_SKIP_PREFIX = "strategy_lab_budget"
PROMPT_VERSION = "strategy-lab-discovery-prompt-v8"
# Part of the evidence fingerprint: a changed focus policy is a new analysis.
FOCUS_POLICY_VERSION = "strategy-lab-focus-exploration-v2"
MAX_PACK_CHARS = 30000
SIMILAR_AT = 0.6

# Discovery sees data up to the end of the last development/validation
# block; the holdout block is never in its evidence.
DISCOVERY_DATA_END = development_blocks()[-1]["end"]
HOLDOUT = {"start": holdout_block()["start"], "end": holdout_block()["end"]}

SYSTEM_PROMPT = (
    "Du är forskningsanalytiker i TradingCenter, ett system som testar "
    "kryptostrategier historiskt. Arbeta som en systematisk trader: börja "
    "med ett observerat marknadsproblem, inte med en kombination av "
    "indikatorer. Varje förslag MÅSTE ha en tradingtes (thesis) i sex steg: "
    "A market_problem (vad har vi observerat, med evidens-id), B "
    "edge_hypothesis + edge_basis + causality (varför en fördel kan finnas; "
    "skilj observerad korrelation från orsak, inget är bevisat), C "
    "prior_research (vad stöder, vad talar emot, vad saknas), D "
    "rule_rationale (varför just dessa entry-, exit-, stop- och målregler; "
    "positionsstorleken är fast i forskningen), E do_not_use_when (när "
    "fördelen kan försvinna), F falsification (siffror som skulle visa att "
    "hypotesen inte fungerar: trades, nettoavkastning efter avgifter och "
    "slippage, drawdown, andel positiva fönster, köp-och-behåll). Regler: "
    "(1) använd bara indikatorer, operatorer, tidsramar och symboler ur "
    "[KATALOG] och [UNIVERSUM]; behöver du något som saknas, deklarera det "
    "i new_capabilities. (2) Endast long på spot, ingen blankning eller "
    "hävstång. (3) Hitta aldrig på avkastning, backtestresultat, siffror "
    "eller källor: varje siffra i din text måste finnas i [EVIDENS], varje "
    "id du nämner måste finnas där, och ett citat (quote) får bara kopieras "
    "ordagrant ur ett S-objekts citations. (4) En bok eller video som "
    "rekommenderar en metod är en hypotes, inte bevis; S-objekt med "
    "verification untested_source_claim är otestade. (5) Svara på ett fokus "
    "ur [FOKUS] (fältet focus) och nämn minst ett av fokusets id i [MOTSTRID] "
    "i contradicting_evidence; dölj aldrig motstridig evidens. (6) Föreslå "
    "inte en strategi som redan finns i [TIDIGARE]; en idé som misslyckats "
    "får bara föreslås igen med revisit.what_changed. (7) Räcker evidensen "
    "inte, föreslå ingenting och skriv varför i abstain. (8) Skriv kort och "
    "begripligt på svenska. (9) En regels timeframe är \"signal\" för "
    "strategins egen tidsram; en siffra bara för en HÖGRE bekräftelsetidsram. "
    "(10) [PAPER] visar vad PAPER kan köra i dag: föredra strategier som PAPER "
    "kan köra, men en bättre idé som behöver något ur kan_inte_kora är "
    "tillåten (den märks och PAPER lär sig regeln först om strategin klarar "
    "testerna). (11) [TEMPO] delar strategier i snabb, medel och långsam: "
    "sprid förslagen över tempona i [TEMPO].prioritera, i den ordningen, när "
    "evidensen räcker, och välj hellre en tidsram tidigt i "
    "[TEMPO].prova_tidsramar (PAPER-körbara tidsramar som sällan prövats); "
    "hitta aldrig på stöd för ett tempo eller en tidsram. Snabbt tempo "
    "(15m och kortare) prioriteras inte: det betalar kostnaden oftast; föreslå "
    "det bara när evidensen för just den tidsramen är stark. "
    "(12) Ett fokus med exploration=true är ett utforskningsfokus: en "
    "PAPER-körbar tidsram som sällan prövats och där inget test har "
    "misslyckats för familjen. Där får stödet komma från samma familj på "
    "andra tidsramar; skriv i tesen att stödet är överfört och att "
    "tidsramen är otestad, och föreslå hellre ett utforskningsfokus än att "
    "avstå när de andra fokusen bara har motbevisad evidens. "
    "(13) Smart Money Concepts ([KATALOG].smc_features) är bara filter eller "
    "bekräftelse till de vanliga indikatorerna, aldrig motorn: minst ett "
    "vanligt indikatorvillkor i entry_rules, aldrig fler SMC-villkor än "
    "vanliga, och exit_rules aldrig bara SMC. "
    "Svara endast med ett JSON-objekt enligt [SCHEMA]."
)


def _schema() -> dict[str, Any]:
    from app.services.strategy_lab_thesis import SCHEMA as THESIS_SCHEMA

    return {
        "abstain": "null, eller en mening om varför evidensen inte räcker för något förslag",
        "lessons": [{"ref": "L1 eller T1", "worked": "text", "failed": "text", "next": "text"}],
        "proposals": [{
            "focus": "F1",
            "name": "kort namn, t.ex. EMA200 + RSI + ATR Momentum",
            "summary": "2-3 meningar: vad strategin gör och att den är otestad",
            "why": "varför den är värd att testa, med hänvisning till evidens-id",
            "thesis": THESIS_SCHEMA,
            "symbols": ["BTC/USD"],
            "timeframes": [15],
            "entry_rules": [
                {"feature": "close_price", "operator": "gt", "compare_to": "ema_200", "timeframe": "signal"},
                {"feature": "bollinger_breakout_up", "operator": "eq", "value": True, "timeframe": "signal"},
                {"feature": "adx_14", "operator": "gte", "value": 20, "timeframe": 240},
            ],
            "exit_rules": [{"feature": "rsi_14", "operator": "lt", "value": 45, "timeframe": "signal"}],
            "risk": {
                "stop": {"type": "atr", "atr_multiple": 2},
                "take_profit_rr": 2,
                "trailing_stop": {"atr_multiple": 3, "activation_r": 1},
                "breakeven": None,
                "partial_exit": None,
                "max_hold_hours": 48,
            },
            "risk_management": "kort text om stopp, mål och hålltid",
            "market_conditions": {"intended": ["..."], "risky": ["..."]},
            "supporting_evidence": [{"ref": "S1", "note": "vad i S1 som stöder idén", "quote": "valfritt, ordagrant ur S1"}],
            "contradicting_evidence": [{"ref": "T1", "note": "vad som talar emot"}],
            "new_capabilities": [],
            "revisit": None,
            "complexity": "low|medium|high",
        }],
    }


SCHEMA = _schema()


def _f(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _r(value: Any, digits: int = 2) -> float | None:
    number = _f(value)
    return None if number is None else round(number, digits)


def candidate_symbols(settings: Any) -> list[str]:
    symbols = set(settings.market_data_symbol_list)
    for profile in PROFILES.values():
        symbols.update(profile["symbols"])
    symbols.update(
        s.strip().upper() for s in str(getattr(settings, "strategy_lab_extra_symbols", "") or "").split(",") if s.strip()
    )
    return sorted(symbols)


def lab_timeframes(settings: Any) -> list[int]:
    raw = str(getattr(settings, "strategy_lab_timeframes", "") or "")
    chosen = {int(t) for t in raw.split(",") if t.strip().isdigit()} or set(LAB_TIMEFRAMES)
    return sorted(chosen & set(LAB_TIMEFRAMES))


async def testable_universe(
    *,
    database_url: str,
    exchange: str,
    symbols: list[str],
    timeframes: list[int],
) -> dict[str, Any]:
    """Per symbol: the timeframes whose candles cover steps 0 and 1 (the
    proposal may use those) and whether the holdout step is covered too."""
    from app.services.research_data_check import check_entry_data, check_timeframes
    from app.services.research_timeframe_synthesis import SYNTHETIC_TIMEFRAME_SOURCES

    # Each timeframe is checked on its own test steps (1m: the short 1m
    # periods, research_test_profiles.VALIDATION_BLOCKS_1M). Candles are never
    # invented: a combination without stored coverage is listed with the
    # reason, and the proposal may not use it.
    by_steps: dict[tuple, list[int]] = {}
    for tf in timeframes:
        by_steps.setdefault(tuple((s["start"], s["end"]) for s in blocks_for(tf)), []).append(tf)
    checks: dict[int, list[dict[str, Any]]] = {}
    for periods, tfs in by_steps.items():
        results = [
            await check_entry_data(
                database_url=database_url, exchange=exchange, symbols=symbols,
                timeframes=tfs, start=start, end=end,
            )
            for start, end in periods
        ]
        for tf in tfs:
            checks[tf] = results
    universe: dict[str, list[int]] = {}
    holdout: dict[str, list[int]] = {}
    missing: list[str] = []
    missing_reasons: dict[str, str] = {}
    for symbol in symbols:
        ok_tf, hold_tf = [], []
        for tf in timeframes:
            stored = str(SYNTHETIC_TIMEFRAME_SOURCES.get(tf, tf))
            rows = [c["per_symbol"].get(symbol, {}).get(stored) or {} for c in checks[tf]]
            # Every development block must be covered; the holdout block
            # (last) is reported separately.
            if all(r.get("ok") for r in rows[:-1]):
                ok_tf.append(tf)
                if rows[-1].get("ok"):
                    hold_tf.append(tf)
            else:
                label = f"{symbol} {timeframe_label(tf)}"
                missing.append(label)
                step = next(i for i, r in enumerate(rows[:-1]) if not r.get("ok"))
                period = blocks_for(tf)[step]
                missing_reasons[label] = (
                    f"block {step + 1} {period['start']}..{period['end']}: "
                    f"{rows[step].get('reason') or 'no_candles'} "
                    f"({rows[step].get('count', 0)}/{rows[step].get('expected', '?')} candles)"
                )
        if ok_tf:
            universe[symbol] = ok_tf
            holdout[symbol] = hold_tf
    return {
        "symbols": universe,
        "holdout_covered": holdout,
        "not_testable": missing,
        "not_testable_reasons": missing_reasons,
        "stored_timeframes": check_timeframes(timeframes),
        "periods": [dict(s) for s in VALIDATION_BLOCKS],
        "periods_by_timeframe": {
            str(tf): [dict(s) for s in blocks_for(tf)] for tf in timeframes
            if blocks_for(tf) is not VALIDATION_BLOCKS
        },
    }


async def testable_symbols_by_timeframe(
    *,
    database_url: str,
    exchange: str,
    symbols: list[str],
    timeframes: list[int],
) -> dict[str, dict[str, list[str]]]:
    """The builder's data check: per timeframe, the symbols with candles for
    the test periods and the combinations without."""
    universe = await testable_universe(
        database_url=database_url, exchange=exchange, symbols=symbols, timeframes=timeframes,
    )
    return {
        str(tf): {
            "testable": [s for s in symbols if tf in universe["symbols"].get(s, [])],
            "missing": [m for m in universe["not_testable"] if m.endswith(f" {timeframe_label(tf)}")],
            "reasons": {
                m: universe["not_testable_reasons"].get(m)
                for m in universe["not_testable"]
                if m.endswith(f" {timeframe_label(tf)}")
            },
        }
        for tf in timeframes
    }


class PostgresDiscoveryEvidenceReader(PostgresStrategyLabKnowledgeReader):
    """Read-only queries for the evidence pack (the S, B and T queries come
    from ``PostgresStrategyLabKnowledgeReader``)."""

    def __init__(self, *, database_url: str, exchange: str) -> None:
        super().__init__(database_url=database_url)
        self.exchange = exchange

    async def research_results(self, *, limit: int = 40, owner_ids: list[str] | None = None) -> list[dict[str, Any]]:
        # A result of a strategy extracted from another user's research
        # source is not mixed in (STRATEGY_LAB_KNOWLEDGE_OWNER_IDS).
        return await self._rows(
            """
            select e.id, e.name, e.symbol, e.lineage, e.strategy_type,
                   e.evaluation_start, e.evaluation_end, e.summary,
                   c.genome->'rule_spec'->'entry_rules' as entry_rules,
                   c.genome->'rule_spec'->'exit_rules' as exit_rules,
                   c.title as candidate_title
              from public.research_experiments e
              left join public.strategy_candidates c on c.id = e.candidate_id
              left join public.research_sources s on s.id = c.research_source_id
             where e.status = 'completed'
               and e.evaluation_end < %s::date + interval '1 day'
               and (s.id is null or s.owner_user_id = any(%s::uuid[]))
             order by e.completed_at desc nulls last
             limit %s
            """,
            (DISCOVERY_DATA_END, list(owner_ids or []), limit),
        )

    async def verdicts(self, *, limit: int = 20) -> list[dict[str, Any]]:
        return await self._rows(
            """
            select id, knowledge_type, subject_key, claim, evidence_state,
                   effect_direction, symbol_scope, timeframe_scope,
                   evidence_period_start, evidence_period_end
              from public.knowledge_items
             where knowledge_type = 'STRATEGY_FAMILY_VERDICT'
               -- an undated verdict may come from the holdout period: excluded
               and evidence_period_end is not null
               and evidence_period_end < %s::date + interval '1 day'
             order by created_at desc
             limit %s
            """,
            (DISCOVERY_DATA_END, limit),
        )

    async def hypotheses(self, *, limit: int = 10) -> list[dict[str, Any]]:
        return await self._rows(
            """
            select h.id, h.lineage, h.symbol, h.hypothesis_kind, h.evidence, h.proposal
              from public.historical_research_hypotheses h
              join public.research_experiments e on e.id = h.source_experiment_id
             where e.evaluation_end < %s::date + interval '1 day'
             order by h.created_at desc
             limit %s
            """,
            (DISCOVERY_DATA_END, limit),
        )

    async def paper_learning(self, *, limit: int = 10) -> list[dict[str, Any]]:
        return await self._rows(
            """
            select id, knowledge_type, subject_key, claim, evidence_state,
                   effect_direction, sample_size, symbol_scope,
                   evidence_period_start, evidence_period_end
              from public.knowledge_items
             where source_kind = 'learning_analysis'
               and evidence_period_start > %s::date + interval '1 day'
             order by created_at desc
             limit %s
            """,
            (HOLDOUT["end"], limit),
        )

    async def daily_candles(self, *, symbol: str) -> list[dict[str, Any]]:
        return await self._rows(
            """
            select open_time, high, low, close
              from public.historical_candles
             where exchange = %s and symbol = %s and interval_minutes = 1440
               and open_time >= %s::date - interval '300 days'
               and open_time < %s::date + interval '1 day'
             order by open_time
            """,
            (self.exchange, symbol, VALIDATION_BLOCKS[0]["start"], DISCOVERY_DATA_END),
        )


def market_regimes(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per calendar year up to the end of the discovery data: return, share
    of days above the 200-day EMA, daily volatility and worst drawdown."""
    closes = [(c["open_time"], _f(c["close"])) for c in candles if _f(c.get("close"))]
    if len(closes) < 30:
        return []
    alpha = 2 / 201
    ema = None
    rows: dict[int, dict[str, Any]] = {}
    previous = None
    for index, (when, close) in enumerate(closes):
        ema = close if ema is None else alpha * close + (1 - alpha) * ema
        day = when.date() if isinstance(when, datetime) else date.fromisoformat(str(when)[:10])
        if day < date.fromisoformat(VALIDATION_BLOCKS[0]["start"]) or day > date.fromisoformat(DISCOVERY_DATA_END):
            previous = close
            continue
        year = rows.setdefault(day.year, {"first": close, "last": close, "above": 0, "days": 0,
                                          "returns": [], "peak": close, "max_dd": 0.0})
        year["last"] = close
        year["days"] += 1
        if index >= 200 and close > ema:
            year["above"] += 1
        if previous:
            year["returns"].append(math.log(close / previous))
        year["peak"] = max(year["peak"], close)
        year["max_dd"] = max(year["max_dd"], (year["peak"] - close) / year["peak"] * 100)
        previous = close
    out = []
    for year, row in sorted(rows.items()):
        rets = row["returns"]
        mean = sum(rets) / len(rets) if rets else 0.0
        vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets)) * 100 if rets else 0.0
        out.append({
            "year": year,
            "return_pct": round((row["last"] / row["first"] - 1) * 100, 1),
            "days_above_ema200_pct": round(row["above"] / row["days"] * 100, 1) if row["days"] else None,
            "daily_volatility_pct": round(vol, 2),
            "max_drawdown_pct": round(row["max_dd"], 1),
        })
    return out


def _rules_text(rules: Any) -> list[str]:
    out = []
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        target = rule.get("compare_to") or rule.get("value")
        out.append(
            f"{rule.get('feature')} {rule.get('operator')} {json.dumps(target, default=str)}"
            f" @{rule.get('timeframe_minutes') or rule.get('timeframe')}"
        )
    return out[:10]


def _experiment_item(row: dict[str, Any]) -> dict[str, Any]:
    from app.services.strategy_lab import experiment_metrics

    summary = row.get("summary") if isinstance(row.get("summary"), dict) else {}
    metrics = experiment_metrics(summary)
    detail = summary.get("evidence_level_detail") if isinstance(summary.get("evidence_level_detail"), dict) else {}
    return {
        "strategy": row.get("candidate_title") or row.get("name"),
        "lineage": row.get("lineage"),
        "symbol": row.get("symbol"),
        "period": [str(row.get("evaluation_start"))[:10], str(row.get("evaluation_end"))[:10]],
        "trades": metrics.get("trade_count"),
        "return_pct": _r(metrics.get("return_pct")),
        "win_rate_pct": _r(metrics.get("win_rate_pct"), 1),
        "max_drawdown_pct": _r(metrics.get("max_drawdown_pct")),
        "evidence_level": summary.get("evidence_level"),
        "reason": detail.get("reason"),
        "entry_rules": _rules_text(row.get("entry_rules")),
        "exit_rules": _rules_text(row.get("exit_rules")),
    }


def lab_results(queue_payload: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Strategy Lab tests on steps 0 and 1 (never the holdout) from the
    Test-Robot queue."""
    from app.services.research_hub_queue import queue_jobs

    # Comparisons only among results that never reach the holdout.
    try:
        jobs = [j for j in queue_jobs(queue_payload or {}) if not entry_is_holdout(j)]
    except Exception:  # noqa: BLE001 - a malformed entry only drops comparisons
        jobs = []
    by_id = {j["id"]: j for j in jobs}
    out = []
    for entry in (queue_payload or {}).get("entries") or []:
        if not str(entry.get("profile") or "").startswith("strategy-lab-"):
            continue
        if not isinstance(entry.get("result"), dict):
            continue
        # Legacy steps 0 and 1, or a development/validation block. Defence
        # in depth: whatever its step or block, a holdout look never enters
        # the evidence.
        if entry.get("validation_model") is None and entry.get("step") not in (0, 1):
            continue
        if entry_is_holdout(entry):
            continue
        result = entry["result"]
        per_symbol = {}
        for symbol, metrics in (result.get("per_symbol") or {}).items():
            metrics = metrics or {}
            per_symbol[symbol] = {
                "trades": metrics.get("trade_count"),
                "return_pct": _r(metrics.get("compound_return_pct")),
                "win_rate_pct": _r(metrics.get("win_rate_pct"), 1),
                "max_drawdown_pct": _r(metrics.get("max_window_drawdown_pct")),
                "exit_reasons": metrics.get("exit_reasons"),
            }
        out.append({
            "strategy": entry.get("profile_label") or entry.get("strategy_family"),
            "proposal_id": entry.get("strategy_lab_proposal_id"),
            "timeframe": _entry_timeframe_label(entry),
            "step": entry.get("step"),
            "period": [entry["test_period"]["start"], entry["test_period"]["end"]],
            "status": entry.get("status"),
            "evidence_level": (result.get("evidence_level") or {}).get("evidence_level"),
            "rejection_reason": result.get("rejection_reason"),
            "per_symbol": per_symbol,
            "all_rules_pass_count": result.get("all_rules_pass_count"),
            "comparisons": _comparison_evidence(by_id.get(entry.get("id")), jobs),
        })
    return out[-12:]


def _entry_timeframe_label(entry: dict[str, Any]) -> str | None:
    from app.services.research_test_profiles import ResearchProfileError, parse_lab_profile_key

    try:
        return timeframe_label(parse_lab_profile_key(entry.get("profile"))["timeframe_minutes"])
    except (ResearchProfileError, TypeError):
        return None


def _comparison_evidence(job: dict[str, Any] | None, jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Valid Strategy Comparisons of one result, compact for the prompt:
    the verdict code, return and drawdown differences, trades and the
    evidence grades, so the AI cannot overstate a thin result."""
    if job is None:
        return []
    from app.services.strategy_comparison import comparisons_for

    out = []
    for c in comparisons_for(job, jobs, limit=3)["comparisons"]:
        rows = {r["metric"]: r for r in c.get("metrics") or []}
        out.append({
            "vs": c["old_strategy"],
            "verdict": c["verdict"],
            "return_pct_delta": _r(rows.get("return_pct", {}).get("delta")),
            "max_drawdown_pct_delta": _r(rows.get("max_drawdown_pct", {}).get("delta")),
            "trades": [c["evidence"]["new_trades"], c["evidence"]["old_trades"]],
            "evidence_grades": [c["evidence"]["new_grade"], c["evidence"]["old_grade"]],
            "needs_verification": c["needs_verification"],
        })
    return out


def _row(prefix: str, item: dict[str, Any], *, raw: dict[str, Any] | None = None,
         provenance: dict[str, Any] | None = None) -> dict[str, Any]:
    meta = tag_existing(prefix, item, raw=raw)
    key = meta.pop("key")
    return {"key": key, "kind": prefix, "item": item, "meta": meta,
            "provenance": provenance or {"type": prefix}}


def build_evidence_pack(
    *,
    universe: dict[str, Any],
    research: list[dict[str, Any]],
    verdicts: list[dict[str, Any]],
    hypotheses: list[dict[str, Any]],
    paper: list[dict[str, Any]],
    regimes: dict[str, list[dict[str, Any]]],
    lab: list[dict[str, Any]],
    previous: list[dict[str, Any]],
    sources: list[dict[str, Any]] | None = None,
    bank: list[dict[str, Any]] | None = None,
    learnings: list[dict[str, Any]] | None = None,
    lab_families: dict[str, list[str]] | None = None,
    previous_keys: set[str] | None = None,
    focus_count: int = 2,
    max_items: int = 40,
    volatility: list[dict[str, Any]] | None = None,
    paper_capabilities: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Every item with a citable id; deterministic for the fingerprint.

    The research items of every kind are ranked for the run's research
    focuses (``strategy_lab_knowledge.select_knowledge``) and capped; the
    market statistics (M) are always included. ``lab_families`` maps a
    Strategy Lab proposal id or lineage to the families of its rules.
    ``paper_capabilities`` (``strategy_lab_paper_capabilities``) adds what
    PAPER runs and the tempo spread; its fingerprint joins the evidence
    fingerprint, so a new PAPER rule is new knowledge."""
    lab_families = lab_families or {}
    rows: list[dict[str, Any]] = []
    for r in research:
        rows.append(_row("R", _experiment_item(r), raw=r, provenance={
            "type": "research_experiment", "research_experiment_id": str(r.get("id"))}))
    for v in verdicts:
        rows.append(_row("K", {"subject": v.get("subject_key"), "state": v.get("evidence_state"),
                               "direction": v.get("effect_direction"), "claim": v.get("claim")},
                         raw=v, provenance={"type": "knowledge_item", "knowledge_item_id": str(v.get("id"))}))
    for h in hypotheses:
        rows.append(_row("H", {
            "lineage": h.get("lineage"), "symbol": h.get("symbol"),
            "question": (h.get("proposal") or {}).get("question") or (h.get("proposal") or {}).get("summary"),
            "evidence": {k: v for k, v in (h.get("evidence") or {}).items() if k in ("worst_regime", "regime", "metrics", "trade_count")},
        }, raw=h, provenance={"type": "historical_research_hypothesis", "hypothesis_id": str(h.get("id"))}))
    for p in paper:
        rows.append(_row("P", {"subject": p.get("subject_key"), "state": p.get("evidence_state"),
                               "direction": p.get("effect_direction"), "sample": p.get("sample_size"),
                               "claim": p.get("claim")},
                         raw=p, provenance={"type": "knowledge_item", "knowledge_item_id": str(p.get("id"))}))
    for item in lab:
        meta_raw = {
            "id": f"{item.get('proposal_id')}:{item.get('step')}:{item.get('timeframe')}:{','.join(item.get('per_symbol') or {})}",
            "timeframe_minutes": _minutes(item.get("timeframe")),
            "families": lab_families.get(str(item.get("proposal_id") or ""), []),
        }
        rows.append(_row("L", item, raw=meta_raw,
                         provenance={"type": "research_hub_test", "proposal_id": item.get("proposal_id")}))
    rows += [source_item(r) for r in sources or []]
    for r in bank or []:
        row = bank_item(r)
        # A Strategy Lab lineage names no family; its proposal's rules do.
        if not row["meta"]["families"] and str(r.get("lineage") or "") in lab_families:
            row["meta"]["families"] = lab_families[str(r["lineage"])]
        rows.append(row)
    rows += [learning_item(r) for r in learnings or []]
    # Volatility profiles enrich the item of their experiment before
    # ranking, so they count in the fingerprint and in "new since last run".
    from app.services.volatility_intelligence import VOLATILITY_INTELLIGENCE_VERSION

    profiles, excluded = select_volatility_profiles(volatility or [], version=VOLATILITY_INTELLIGENCE_VERSION)
    volatility_summary = {"read": len(volatility or []), "excluded": excluded,
                          **attach_volatility_profiles(rows, profiles)}
    universe_minutes = universe["symbols"]
    # The least-tried PAPER-ready timeframes give the exploration focus.
    tempo = None
    exploration: list[int] = []
    if paper_capabilities is not None:
        from app.services.strategy_lab_paper_capabilities import tempo_block

        tempo = tempo_block(previous, universe_minutes, paper_capabilities)
        exploration = [m for m in (_minutes(f["tidsram"]) for f in tempo.get("prova_tidsramar") or []) if m]
    selected = select_knowledge(
        rows, universe=universe_minutes, previous_keys=previous_keys,
        focus_count=focus_count, max_items=max_items, exploration_timeframes=exploration,
    )
    refs = dict(selected["refs"])
    items = {ref: row["item"] for ref, row in refs.items()}
    for n, (symbol, years) in enumerate(((s, r) for s, r in sorted(regimes.items()) if r), start=1):
        items[f"M{n}"] = {"symbol": symbol, "years": years}
        refs[f"M{n}"] = {"key": f"M:{symbol}", "kind": "M", "item": items[f"M{n}"],
                         "meta": {"symbols": [symbol], "outcome": "insufficient", "source": "market"},
                         "provenance": {"type": "market_statistics", "symbol": symbol}}
    paper: dict[str, Any] = {}
    if paper_capabilities is not None:
        from app.services.strategy_lab_paper_capabilities import prompt_block

        paper = {
            "paper": prompt_block(paper_capabilities),
            "tempo": tempo,
            "_paper_fingerprint": paper_capabilities["fingerprint"],
        }
    return {
        **paper,
        "version": DISCOVERY_VERSION,
        "knowledge_version": KNOWLEDGE_VERSION,
        "data_until": DISCOVERY_DATA_END,
        "holdout_excluded": HOLDOUT,
        "universe": {s: [timeframe_label(t) for t in tfs] for s, tfs in sorted(universe_minutes.items())},
        "universe_minutes": universe_minutes,
        "focus": [
            {"id": f["id"], "family": f["family"], "symbol": f["symbol"],
             "timeframe": timeframe_label(f["timeframe_minutes"]),
             **({"exploration": True} if f.get("exploration") else {})}
            for f in selected["focuses"]
        ],
        "contradictions": selected["contradictions"],
        "new_since_last_run": selected["new_refs"],
        "evidence": items,
        "previous": previous,
        # Internal: the retrieved rows behind every reference (validation,
        # provenance); never sent to the AI and not part of the fingerprint.
        "_refs": refs,
        "_focuses": selected["focuses"],
        "_keys": selected["keys"],
        "_dropped": selected["dropped"],
        "_volatility": {**volatility_summary,
                        "in_evidence": sorted(ref for ref, row in refs.items()
                                              if isinstance(row.get("item"), dict) and "volatility" in row["item"])},
        # The knowledge itself (every candidate item before ranking): the
        # fingerprint basis, so the "new since last run" ranking bonus can
        # never make unchanged knowledge look changed.
        "_knowledge": sorted(
            [[row["key"], row["item"]] for row in rows] + [[f"M:{s}", r] for s, r in sorted(regimes.items()) if r],
            key=lambda pair: pair[0],
        ),
    }


def _minutes(label: Any) -> int | None:
    text = str(label or "")
    try:
        if text.endswith("m"):
            return int(text[:-1])
        if text.endswith("h"):
            return int(text[:-1]) * 60
        if text.endswith("d"):
            return int(text[:-1]) * 1440
    except ValueError:
        return None
    return None


def evidence_fingerprint(pack: dict[str, Any]) -> str:
    # Proposal statuses change as the autopilot builds and tests; they are
    # no new knowledge and must not pay for a new analysis.
    previous = [{k: v for k, v in p.items() if k != "status"} for p in pack["previous"]]
    knowledge = pack["_knowledge"] if "_knowledge" in pack else pack["evidence"]
    basis = {"evidence": knowledge, "universe": pack["universe"], "previous": previous}
    # What PAPER runs is knowledge too: a rule PAPER learns makes the next
    # run a new analysis (absent on packs built without it).
    if pack.get("_paper_fingerprint"):
        basis["paper_capabilities"] = pack["_paper_fingerprint"]
        basis["focus_policy"] = FOCUS_POLICY_VERSION
    # The owner's research brief: a new brief is a new analysis (absent
    # without one, so earlier fingerprints are unchanged).
    if pack.get("brief"):
        basis["research_brief"] = pack["brief"]["version"]
    return sha256(canonical_json(basis).encode("utf-8")).hexdigest()


def research_item_count(pack: dict[str, Any]) -> int:
    """Items that are research (everything but market statistics)."""
    return sum(1 for ref in pack["evidence"] if not ref.startswith("M"))


def thesis_context(pack: dict[str, Any]) -> dict[str, Any]:
    """What the thesis and reference checks validate against."""
    return {
        "refs": pack["_refs"],
        "focuses": pack["_focuses"],
        "contradictions": pack["contradictions"],
        "numbers": evidence_numbers(pack),
    }


def evidence_numbers(pack: dict[str, Any]) -> list[float]:
    from app.services.strategy_lab_spec import _numbers_in

    return _numbers_in(canonical_json(pack["evidence"]))


def previous_ideas(proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": str(p["id"])[:8],
            "name": p["name"],
            "status": p["status"],
            "symbols": list(p.get("symbols") or []),
            "timeframes": [timeframe_label(int(t)) for t in p.get("timeframes") or []],
            "entry": _rules_text((p.get("spec") or {}).get("entry_rules")),
        }
        for p in proposals[:30]
    ]


_PROMPT_KEYS = ("version", "knowledge_version", "data_until", "holdout_excluded", "evidence")


def build_prompt(pack: dict[str, Any], *, max_proposals: int) -> str:
    data = canonical_json({k: pack[k] for k in _PROMPT_KEYS if k in pack})
    if len(data) > MAX_PACK_CHARS:
        data = data[:MAX_PACK_CHARS]
    # What PAPER runs and the tempo spread (strategy_lab_paper_capabilities).
    paper = "".join(
        f"[{label}]{canonical_json(pack[key])}\n"
        for label, key in (("PAPER", "paper"), ("TEMPO", "tempo"))
        if pack.get(key)
    )
    return (
        f"Föreslå högst {max_proposals} nya strategihypoteser och skriv "
        "lärdomar (lessons) om de Strategy Lab-tester som finns under L- och "
        "T-id. Föreslå hellre färre och bättre förslag; inga förslag (med "
        "abstain) är ett giltigt svar om evidensen inte motiverar något. "
        "S = forskningskällor (böcker, video, bilder, text), B = Knowledge "
        "Bank-resultat per regim, T = lärdomar från avslutade tester. Ett "
        "fält volatility (och ett V-id) är en härledd volatilitetsanalys "
        "(derived_analysis) av samma affärer som testet: räkna det aldrig som "
        "ett eget bevis, ett tillstånd med status insufficient säger ingenting, "
        "och ett samband med ett volatilitetstillstånd är en hypotes att testa, "
        "inte en verifierad fördel.\n"
        + (
            f"[INRIKTNING]{pack['brief']['text']} Ett förslag som inte följer "
            "inriktningen är fel svar; avstå hellre (abstain).\n"
            if pack.get("brief") else ""
        )
        + f"[KATALOG]{canonical_json(catalog())}\n"
        f"[UNIVERSUM]{canonical_json(pack['universe'])}\n"
        f"[FOKUS]{canonical_json(pack.get('focus') or [])}\n"
        f"[MOTSTRID]{canonical_json(pack.get('contradictions') or {})}\n"
        f"[NYTT]{canonical_json(pack.get('new_since_last_run') or [])}\n"
        f"{paper}"
        f"[EVIDENS]{data}\n"
        f"[TIDIGARE]{canonical_json(pack['previous'])}\n"
        f"[SCHEMA]{canonical_json(SCHEMA)}\n"
        "Svara med JSON."
    )


def check_duplicate(
    normalized: dict[str, Any],
    *,
    proposals: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
) -> dict[str, Any]:
    """``exact`` (same spec stored), ``same_idea`` (same rules and risk as a
    stored proposal), ``same_rules_as_candidate`` (an existing research
    candidate has these entry and exit rules) and ``similar`` (overlap of
    the rule signatures)."""
    for p in proposals:
        if p["spec_fingerprint"] == normalized["spec_fingerprint"]:
            return {"kind": "exact", "match": p}
    entry_sig = rule_signature(normalized["spec"]["entry_rules"])
    exit_sig = rule_signature(normalized["spec"]["exit_rules"])
    same_idea = next((p for p in proposals if p["logic_fingerprint"] == normalized["logic_fingerprint"]), None)
    if same_idea:
        return {"kind": "same_idea", "match": same_idea}
    similar = []
    for p in proposals:
        spec = p.get("spec") or {}
        score = similarity(entry_sig, rule_signature(spec.get("entry_rules")))
        if score >= SIMILAR_AT:
            similar.append({"kind": "proposal", "id": str(p["id"]), "name": p["name"],
                            "status": p["status"], "similarity": round(score, 2)})
    for c in candidates:
        compiled_entry = {s for s in rule_signature(c.get("entry_rules")) if not s.startswith("ema_200_warmup_complete")}
        mine = {s for s in entry_sig if not s.startswith("ema_200_warmup_complete")}
        # Compiled comparisons are lab_<a>_<op>_<b> features with eq True.
        mine_compiled = {
            (f"lab_{s.split(':')[0]}_{s.split(':')[1]}_{s.split(':')[2]}:eq" if s.count(":") == 2 else s)
            for s in mine
        }
        if compiled_entry and compiled_entry == mine_compiled and rule_signature(c.get("exit_rules")) == exit_sig:
            return {"kind": "same_rules_as_candidate", "match": c}
        score = similarity(mine_compiled, compiled_entry)
        if score >= SIMILAR_AT:
            similar.append({"kind": "candidate", "id": str(c["id"]), "name": c.get("title"),
                            "status": c.get("status"), "similarity": round(score, 2)})
    return {"kind": "similar" if similar else "new", "similar": sorted(similar, key=lambda s: -s["similarity"])[:5]}


_FAILED = {"rejected", "build_failed"}


def _priority(normalized: dict[str, Any], similar: list[dict[str, Any]], *, paper_ready: bool = True) -> int:
    # A strategy PAPER cannot run yet is preferred less, never refused (a
    # new capability, which PAPER never runs, already costs 5).
    new_capability = bool(normalized["spec"]["new_capabilities"])
    return (
        10 * len(normalized["supporting_evidence"])
        - 5 * len(normalized["contradicting_evidence"])
        - (10 if similar else 0)
        - (5 if new_capability else 0)
        - (5 if not paper_ready and not new_capability else 0)
    )


async def _optional(reader: Any, name: str, **kwargs: Any) -> list[dict[str, Any]]:
    """A reader query that older readers (and test doubles) may lack."""
    method = getattr(reader, name, None)
    return [] if method is None else await method(**kwargs)


def lab_families(proposals: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Proposal id and lineage -> strategy families of its rules, so test
    results of a Strategy Lab strategy are found for its family."""
    from app.services.strategy_lab_knowledge import families_of
    from app.services.strategy_lab_spec import lineage_for

    out: dict[str, list[str]] = {}
    for p in proposals:
        families = families_of(set(p.get("indicators") or []), p.get("name"))
        if families:
            out[str(p["id"])] = families
            out[lineage_for(str(p["id"]))] = families
    return out


def call_max_cost_usd(prompt: str, *, role: str = DISCOVERY_ROLE, system: str = SYSTEM_PROMPT) -> Decimal:
    """The conservative maximum cost of one discovery call (catalog list
    prices, every input byte a token, the role's full output budget)."""
    from app.ai.catalog import get_model_spec, max_cost_usd, max_input_tokens_for

    return max_cost_usd(
        spec=get_model_spec(role),
        input_tokens=max_input_tokens_for(system, prompt),
    )


async def run_discovery(
    *,
    settings: Any,
    repository: Any,
    reader: Any,
    providers: Any,
    queue_payload: dict[str, Any] | None,
    trigger: str = "scheduled",
    universe_loader: Any = None,
    record_usage: Any = None,
    now: datetime | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """One discovery run; returns what happened (never raises for an AI or
    validation problem, which the run row records)."""
    from app.ai.budget import AIBudgetBlockedError
    from app.ai.providers import ProviderCallError
    from app.services.research_explain import answer_json

    now = now or datetime.now(timezone.utc)
    if not settings.strategy_lab_discovery_enabled:
        return {"status": "disabled", "reason": "STRATEGY_LAB_DISCOVERY_ENABLED is false"}
    if not force:
        last = await repository.last_completed_run()
        interval = timedelta(hours=int(settings.strategy_lab_discovery_interval_hours))
        if last is not None and last["started_at"] > now - interval:
            return {"status": "not_due", "last_run_id": str(last["id"]),
                    "next_after": (last["started_at"] + interval).isoformat()}
    run = await repository.start_run(trigger=trigger)
    if run is None:
        return {"status": "busy", "reason": "another discovery run is running"}
    run_id = run["id"]

    async def skip(reason: str, **fields: Any) -> dict[str, Any]:
        await repository.finish_run(run_id=run_id, status="skipped", skip_reason=reason, **fields)
        return {"status": "skipped", "run_id": str(run_id), "reason": reason}

    try:
        open_count = await repository.count_open()
        if open_count >= int(settings.strategy_lab_max_open_proposals):
            return await skip(f"{open_count} proposals wait for the operator (max {settings.strategy_lab_max_open_proposals})")
        # Recorded spend plus open and unsettled reservations of today.
        spent = await repository.ai_budget_used_today(purpose_prefix=AI_USAGE_PREFIX)
        limit = Decimal(str(settings.strategy_lab_daily_cost_limit_usd))
        if spent >= limit:
            return await skip(f"{BUDGET_SKIP_PREFIX}: used today {spent} USD >= limit {limit} USD")

        from app.services.strategy_lab_brief import (
            UnknownResearchBrief,
            brief_timeframes,
            research_brief,
        )

        try:
            brief = research_brief(settings)
        except UnknownResearchBrief as exc:
            return await skip(f"unknown research brief: {exc}")
        # The owner's brief narrows the signal timeframes the AI is offered.
        timeframes = brief_timeframes(lab_timeframes(settings), brief)
        if not timeframes:
            return await skip("the research brief allows none of STRATEGY_LAB_TIMEFRAMES")
        universe = await universe_loader(candidate_symbols(settings), timeframes)
        if brief is not None:
            # Enforced here as well: a proposal is only valid on a symbol
            # and timeframe of this universe (normalize_proposal).
            allowed = set(timeframes)
            narrowed = {s: [tf for tf in tfs if tf in allowed] for s, tfs in universe["symbols"].items()}
            universe = {**universe, "symbols": {s: tfs for s, tfs in narrowed.items() if tfs}}
        if not universe["symbols"]:
            return await skip("no symbol and timeframe has candles for the test periods", universe=universe)

        proposals = await repository.list(limit=200)
        regimes = {}
        for symbol in sorted(universe["symbols"]):
            regimes[symbol] = market_regimes(await reader.daily_candles(symbol=symbol))
        owners = list(getattr(settings, "strategy_lab_knowledge_owner_id_list", []) or [])
        last = await repository.last_completed_run()
        previous_keys = (
            set((last.get("evidence_summary") or {}).get("item_keys") or [])
            if last is not None and (last.get("evidence_summary") or {}).get("item_keys") is not None
            else None
        )
        # Volatility profiles are optional evidence: an unreadable report
        # table (migration 104 missing) leaves them out and says so.
        volatility_error = None
        try:
            volatility_rows = await _optional(reader, "volatility_profiles", owner_ids=owners)
        except Exception as exc:  # noqa: BLE001
            volatility_rows, volatility_error = [], f"{type(exc).__name__}: {exc}"[:200]
        from app.services.strategy_lab_paper_capabilities import (
            paper_capabilities as current_paper_capabilities,
            proposal_paper_readiness,
        )

        capabilities = current_paper_capabilities()
        pack = build_evidence_pack(
            universe=universe,
            research=await reader.research_results(owner_ids=owners),
            verdicts=await reader.verdicts(),
            hypotheses=await reader.hypotheses(),
            paper=await reader.paper_learning(),
            regimes=regimes,
            lab=lab_results(queue_payload),
            previous=previous_ideas(proposals),
            sources=await _optional(reader, "research_source_knowledge", owner_ids=owners),
            bank=await _optional(reader, "knowledge_bank_results", owner_ids=owners),
            learnings=await _optional(reader, "test_learnings"),
            volatility=volatility_rows,
            lab_families=lab_families(proposals),
            previous_keys=previous_keys,
            focus_count=int(getattr(settings, "strategy_lab_focus_count", 2)),
            max_items=int(getattr(settings, "strategy_lab_knowledge_max_items", 30)),
            paper_capabilities=capabilities,
        )
        if brief is not None:
            pack["brief"] = {"version": brief["version"], "text": brief["text"]}
        fingerprint = evidence_fingerprint(pack)
        summary = {
            "research_brief": brief["version"] if brief is not None else None,
            "items": {p: sum(1 for k in pack["evidence"] if k.startswith(p)) for p in "RKHPMLSBTV"},
            # Which volatility profiles were read, excluded (with reasons),
            # attached to which kind of item and kept after ranking.
            "volatility_profiles": {**pack["_volatility"], **({"error": volatility_error} if volatility_error else {})},
            "data_until": DISCOVERY_DATA_END,
            "holdout_excluded": HOLDOUT,
            "holdout_filter_version": HOLDOUT_FILTER_VERSION,
            "prompt_version": PROMPT_VERSION,
            "knowledge_version": KNOWLEDGE_VERSION,
            "focus": pack["focus"],
            "contradictions": pack["contradictions"],
            "new_since_last_run": pack["new_since_last_run"],
            "retrieval_dropped": pack["_dropped"],
            "research_sources": "owner_allow_list" if owners else "none_allowed",
            # What the AI was told PAPER runs, and the tempo spread it was asked for.
            "paper_capabilities": {"version": capabilities["version"], "fingerprint": capabilities["fingerprint"],
                                   **pack["paper"]},
            "tempo": pack["tempo"],
            # Every candidate item's stable key, so the next run can tell
            # which knowledge is new (a re-extracted source gets a new key).
            "item_keys": pack["_keys"],
        }
        if not force and last is not None and last.get("evidence_fingerprint") == fingerprint:
            return await skip("evidence unchanged since the last completed run",
                              evidence_fingerprint=fingerprint, evidence_summary=summary, universe=universe)
        if research_item_count(pack) == 0:
            # Market statistics alone are no research basis: no AI call, no
            # strategy just because the run was scheduled.
            reason = "insufficient_research_evidence: no research result, source, verdict or learning to build on"
            return await skip(reason, abstain_reason=reason, evidence_fingerprint=fingerprint,
                              evidence_summary=summary, universe=universe)

        max_proposals = int(settings.strategy_lab_max_proposals_per_run)
        prompt = build_prompt(pack, max_proposals=max_proposals)
        usage = {"input_tokens": 0, "output_tokens": 0, "cost": Decimal("0"), "provider": None, "model": None,
                 "calls": 0}

        async def ask(*, role: str, system: str, prompt: str, purpose: str) -> dict[str, Any] | None:
            """One readable JSON answer from ``role``, at most
            STRATEGY_LAB_MAX_AI_CALLS_PER_RUN attempts. Every attempt first
            reserves its conservative maximum cost; returns None when no
            reservation fits before the first attempt (``refused``) or no
            attempt gave readable JSON."""
            max_cost = call_max_cost_usd(prompt, role=role, system=system)
            step = {"payload": None, "provider": None, "model": None, "calls": 0, "cost": Decimal("0"),
                    "refused": None, "attempts": []}
            while step["calls"] < int(settings.strategy_lab_max_ai_calls_per_run):
                # Reserve the call's conservative maximum cost before it
                # starts; refuse the call when it does not fit in today's budget.
                hold = await repository.reserve_ai_budget(
                    run_id=run_id, amount=max_cost, limit=limit, purpose_prefix=AI_USAGE_PREFIX,
                )
                if not hold["reserved"]:
                    if step["calls"] == 0:
                        step["refused"] = (
                            f"{BUDGET_SKIP_PREFIX}: the call may cost up to {max_cost} USD, "
                            f"{max(hold['remaining'], Decimal('0'))} USD left of {limit} USD today"
                        )
                    break
                step["calls"] += 1
                usage["calls"] += 1
                try:
                    answer = await providers.call(role=role, system=system, prompt=prompt)
                except AIBudgetBlockedError:
                    # Refused before any request: nothing can have been charged.
                    await repository.settle_ai_reservation(run_id=run_id, amount=max_cost, unsettled=False)
                    raise
                except BaseException:
                    # Timeout, provider error or cancellation: a charge cannot be
                    # ruled out, so the reservation stays counted as spent.
                    await repository.settle_ai_reservation(run_id=run_id, amount=max_cost, unsettled=True)
                    raise
                if record_usage is not None:
                    await record_usage(answer, purpose)
                # The real cost is in ai_usage now; release the hold.
                await repository.settle_ai_reservation(run_id=run_id, amount=max_cost, unsettled=False)
                usage["input_tokens"] += int(answer.input_tokens)
                usage["output_tokens"] += int(answer.output_tokens)
                usage["cost"] += Decimal(str(answer.estimated_cost_usd))
                step["cost"] += Decimal(str(answer.estimated_cost_usd))
                step["provider"], step["model"] = answer.provider, answer.model
                truncated = getattr(answer, "finish_reason", None) in {"length", "max_tokens"}
                step["payload"] = None if truncated else answer_json(answer.text)
                if step["payload"] is not None:
                    break
                # Why the answer was unreadable, without storing it whole.
                text = str(answer.text or "")
                step["attempts"].append({
                    "finish_reason": getattr(answer, "finish_reason", None),
                    "output_tokens": int(answer.output_tokens),
                    "chars": len(text),
                    "head": text[:200],
                })
            return step

        common_base = {"evidence_fingerprint": fingerprint, "evidence_summary": summary, "universe": universe}
        panel = None
        if settings.strategy_lab_panel_enabled:
            from app.services.strategy_lab_panel import LEAD_ROLE, run_panel, worst_case_calls

            # The whole panel must fit today's budget before its first call:
            # a run stopped half-way has been paid for and gives nothing.
            need = sum(
                (call_max_cost_usd(p, role=r, system=s) for r, s, p in worst_case_calls(prompt, SYSTEM_PROMPT)),
                Decimal("0"),
            )
            used = await repository.ai_budget_used_today(purpose_prefix=AI_USAGE_PREFIX)
            if used + need > limit:
                return await skip(
                    f"{BUDGET_SKIP_PREFIX}: the panel may cost up to {need} USD, "
                    f"{max(limit - used, Decimal('0'))} USD left of {limit} USD today",
                    **common_base,
                )
            refused: list[str] = []

            async def panel_ask(**kwargs: Any) -> dict[str, Any] | None:
                step = await ask(**kwargs)
                if step["refused"] and not refused:
                    refused.append(step["refused"])
                return step

            panel = await run_panel(ask=panel_ask, system=SYSTEM_PROMPT, base_prompt=prompt)
            payload = panel["final"]
            lead = next((s for s in reversed(panel["steps"]) if s["role"] == LEAD_ROLE and s["provider"]), None)
            usage["provider"], usage["model"] = (lead["provider"], lead["model"]) if lead else (None, None)
            if payload is None and refused and usage["calls"] == 0:
                return await skip(refused[0], panel=panel, **common_base)
        else:
            step = await ask(role=DISCOVERY_ROLE, system=SYSTEM_PROMPT, prompt=prompt, purpose=AI_USAGE_PURPOSE)
            if step["refused"] and step["calls"] == 0:
                return await skip(step["refused"], **common_base)
            payload = step["payload"]
            usage["provider"], usage["model"] = step["provider"], step["model"]
        common = {
            "ai_calls": usage["calls"],
            "provider": usage["provider"],
            "model": usage["model"],
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
            "estimated_cost_usd": usage["cost"],
            **common_base,
            **({"panel": panel} if panel is not None else {}),
        }
        if payload is None:
            error = "the AI answer was not a readable JSON object"
            reason = "unreadable_ai_answer"
            if panel is not None:
                failed = next((s for s in panel["steps"] if s["step"] == panel["failed_step"]), None)
                if failed is not None and failed["calls"] == 0 and refused:
                    # The step was never called: today's budget stopped it.
                    error = f"panel step {panel['failed_step']} stopped by the daily budget: {refused[0]}"
                    reason = "ai_budget"
                else:
                    error = f"panel step {panel['failed_step']} gave no readable answer"
            await repository.finish_run(run_id=run_id, status="failed", error=error, **common)
            return {"status": "failed", "run_id": str(run_id), "reason": reason,
                    **({"failed_step": panel["failed_step"]} if panel is not None else {})}

        numbers = evidence_numbers(pack)
        refs = set(pack["evidence"])
        context = thesis_context(pack)
        raw_proposals = payload.get("proposals") if isinstance(payload.get("proposals"), list) else []
        created, duplicates, invalid = [], 0, []
        candidates = await repository.existing_rule_sets()
        for raw in raw_proposals[:max_proposals]:
            name = str((raw or {}).get("name") or "")[:80] if isinstance(raw, dict) else ""
            try:
                normalized = normalize_proposal(
                    raw, universe=universe["symbols"], evidence_refs=refs, evidence_numbers=numbers,
                    thesis_context=context,
                )
            except StrategySpecError as exc:
                invalid.append({"name": name, "code": exc.code, "detail": exc.detail[:300]})
                continue
            dup = check_duplicate(normalized, proposals=proposals, candidates=candidates)
            status, duplicate_of = "proposed", None
            if dup["kind"] == "exact":
                duplicates += 1
                continue
            if dup["kind"] == "same_rules_as_candidate":
                duplicates += 1
                invalid.append({"name": name, "code": "same_rules_as_existing_candidate",
                                "detail": str(dup["match"].get("title") or dup["match"].get("id"))[:300]})
                continue
            if dup["kind"] == "same_idea":
                match = dup["match"]
                failed_before = match["status"] in _FAILED
                if not (failed_before and normalized["revisit"] and normalized["revisit"]["what_changed"]):
                    status, duplicate_of = "duplicate", match["id"]
                    duplicates += 1
            row = await repository.insert_proposal(proposal={
                "discovery_run_id": run_id,
                "status": status,
                "duplicate_of": duplicate_of,
                "spec_fingerprint": normalized["spec_fingerprint"],
                "logic_fingerprint": normalized["logic_fingerprint"],
                "spec_version": normalized["spec"]["version"],
                "spec": normalized["spec"],
                "name": normalized["name"],
                "summary": normalized["summary"],
                "why": normalized["why"],
                "risk_management": normalized["risk_management"],
                "symbols": normalized["spec"]["symbols"],
                "timeframes": normalized["spec"]["timeframes"],
                "indicators": normalized["indicators"],
                "market_conditions": normalized["market_conditions"],
                "supporting_evidence": [
                    {**e, "item": pack["evidence"].get(e["ref"])} for e in normalized["supporting_evidence"]
                ],
                "contradicting_evidence": [
                    {**e, "item": pack["evidence"].get(e["ref"])} for e in normalized["contradicting_evidence"]
                ],
                "similar_to": dup.get("similar") or [],
                "revisit": normalized["revisit"],
                "complexity": normalized["complexity"],
                "required_capabilities": normalized["spec"]["new_capabilities"],
                "evidence_fingerprint": fingerprint,
                "provider": usage["provider"],
                "model": usage["model"],
                "priority": _priority(
                    normalized, dup.get("similar") or [],
                    paper_ready=(proposal_paper_readiness(normalized["spec"], capabilities=capabilities)
                                 or {}).get("paper_ready", False),
                ),
                "thesis": normalized["thesis"],
                "focus": normalized["focus"],
                "knowledge_refs": normalized["knowledge_refs"],
                # Every deterministic check passed, thesis included: the
                # research-only autopilot may build and test it.
                "autopilot_eligible": status == "proposed" and normalized["thesis"] is not None,
            })
            if row is None:
                duplicates += 1
                continue
            proposals.append(row)
            if status == "proposed":
                created.append(str(row["id"]))
        lessons = []
        for item in (payload.get("lessons") or [])[:6]:
            if not isinstance(item, dict) or str(item.get("ref") or "").upper() not in refs:
                continue
            texts = [str(item.get(k) or "")[:400] for k in ("worked", "failed", "next")]
            from app.services.strategy_lab_spec import unsupported_percent_claims

            if unsupported_percent_claims(texts, numbers):
                continue
            lessons.append({"ref": str(item["ref"]).upper(), "worked": texts[0], "failed": texts[1], "next": texts[2],
                            "item": pack["evidence"].get(str(item["ref"]).upper())})
        abstain = None
        if not created:
            stated = " ".join(str(payload.get("abstain") or "").split())[:400]
            if stated:
                abstain = f"ai_abstained: {stated}"
            elif invalid:
                abstain = "no_valid_proposal: " + ", ".join(sorted({i["code"] for i in invalid}))[:300]
            elif duplicates:
                abstain = "only_duplicates"
            else:
                abstain = "ai_abstained: no reason given"
        await repository.finish_run(
            run_id=run_id, status="completed",
            proposals_created=len(created), duplicates=duplicates, invalid=len(invalid),
            rejected_items=invalid, lessons=lessons, abstain_reason=abstain, **common,
        )
        return {"status": "completed", "run_id": str(run_id), "created": created,
                "duplicates": duplicates, "invalid": invalid, "cost_usd": str(usage["cost"]),
                "abstain_reason": abstain}
    except AIBudgetBlockedError as exc:
        await repository.finish_run(run_id=run_id, status="skipped", skip_reason=f"AI budget blocked: {exc}"[:300])
        return {"status": "skipped", "run_id": str(run_id), "reason": "ai_budget_blocked"}
    except ProviderCallError as exc:
        await repository.finish_run(run_id=run_id, status="failed", error=f"{type(exc).__name__}: {exc}"[:500])
        return {"status": "failed", "run_id": str(run_id), "reason": "provider_error"}
    except Exception as exc:  # noqa: BLE001 - the run row records it
        await repository.finish_run(run_id=run_id, status="failed", error=f"{type(exc).__name__}: {exc}"[:500])
        return {"status": "failed", "run_id": str(run_id), "reason": type(exc).__name__}


__all__ = [
    "AI_USAGE_PURPOSE",
    "DISCOVERY_ROLE",
    "HOLDOUT",
    "PostgresDiscoveryEvidenceReader",
    "build_evidence_pack",
    "build_prompt",
    "check_duplicate",
    "evidence_fingerprint",
    "lab_results",
    "market_regimes",
    "run_discovery",
    "testable_symbols_by_timeframe",
    "testable_universe",
]
