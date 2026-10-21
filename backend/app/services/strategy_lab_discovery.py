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
   results, PAPER learning findings and per-symbol market regime statistics.
   Every item gets a reference (R1, K2, M3 ...) the AI must cite.
4. When the pack's fingerprint equals the last completed run's, the run is
   skipped: no identical analysis is paid for twice.
5. One ``strategy_discovery`` call (DeepSeek Flash, JSON mode), at most one
   retry for an unreadable answer, cost recorded in ``ai_usage`` as
   ``strategy_lab:discovery`` (research cost, never trading PnL).
6. Every proposal goes through ``strategy_lab_spec.normalize_proposal`` and
   the duplicate check (exact spec, same rules as a stored proposal or
   research candidate, similar ideas). Valid ones are stored as
   ``proposed``; nothing is built or tested without the operator.

Holdout. The last test step (``TEST_STEPS[2]``, 2024-01-01 .. 2026-06-30) is
kept out of discovery: no research result, regime statistic or Strategy Lab
result from that period is in the pack, so a Strategy Lab strategy's step-2
test stays data the proposing AI never saw. PAPER learning findings are only
used when they start after that period.
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from typing import Any

from app.services.research_evidence_status import HOLDOUT_FILTER_VERSION, touches_holdout
from app.services.research_test_profiles import PROFILES, TEST_STEPS, steps_for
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
PROMPT_VERSION = "strategy-lab-discovery-prompt-v2"
MAX_PACK_CHARS = 24000
SIMILAR_AT = 0.6

# Discovery sees data up to the end of the out-of-sample step; the last step
# is the holdout.
DISCOVERY_DATA_END = TEST_STEPS[1]["end"]
HOLDOUT = {"start": TEST_STEPS[2]["start"], "end": TEST_STEPS[2]["end"]}

SYSTEM_PROMPT = (
    "Du är forskningsanalytiker i TradingCenter, ett system som testar "
    "kryptostrategier historiskt. Du föreslår NYA forskningshypoteser, inte "
    "färdiga eller bevisat lönsamma strategier. Regler: (1) använd bara "
    "indikatorer, operatorer, tidsramar och symboler ur [KATALOG] och "
    "[UNIVERSUM]; behöver du något som saknas, deklarera det i "
    "new_capabilities. (2) Endast long på spot, ingen blankning eller "
    "hävstång. (3) Hitta aldrig på avkastning, backtestresultat eller "
    "siffror: varje siffra i din text måste finnas i [EVIDENS], och varje "
    "förslag måste hänvisa till minst ett evidens-id (t.ex. R3) som stöder "
    "det. (4) Föreslå inte en strategi som redan finns i [TIDIGARE]; en "
    "idé som misslyckats får bara föreslås igen med revisit.what_changed "
    "som förklarar vilken ny evidens som motiverar det. (5) Skriv kort och "
    "begripligt på svenska för någon utan djupa tradingkunskaper. (6) "
    "En regels timeframe är \"signal\" för strategins egen tidsram; en "
    "siffra bara för en HÖGRE bekräftelsetidsram än alla strategins "
    "tidsramar. Svara endast med ett JSON-objekt enligt [SCHEMA]."
)

SCHEMA = {
    "lessons": [{"ref": "L1", "worked": "text", "failed": "text", "next": "text"}],
    "proposals": [{
        "name": "kort namn, t.ex. EMA200 + RSI + ATR Momentum",
        "summary": "2-3 meningar: vad strategin gör och att den är otestad",
        "why": "varför den är värd att testa, med hänvisning till evidens-id",
        "symbols": ["BTC/USD"],
        "timeframes": [5],
        "entry_rules": [
            {"feature": "close_price", "operator": "gt", "compare_to": "ema_200", "timeframe": "signal"},
            {"feature": "rsi_14", "operator": "between", "value": [55, 70], "timeframe": "signal"},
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
        "supporting_evidence": [{"ref": "R3", "note": "vad i R3 som stöder idén"}],
        "contradicting_evidence": [{"ref": "K1", "note": "vad som talar emot"}],
        "new_capabilities": [],
        "revisit": None,
        "complexity": "low|medium|high",
    }],
}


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
    # periods, research_test_profiles.TEST_STEPS_1M). Candles are never
    # invented: a combination without stored coverage is listed with the
    # reason, and the proposal may not use it.
    by_steps: dict[tuple, list[int]] = {}
    for tf in timeframes:
        by_steps.setdefault(tuple((s["start"], s["end"]) for s in steps_for(tf)), []).append(tf)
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
            if all(r.get("ok") for r in rows[:2]):
                ok_tf.append(tf)
                if rows[2].get("ok"):
                    hold_tf.append(tf)
            else:
                label = f"{symbol} {timeframe_label(tf)}"
                missing.append(label)
                step = next(i for i, r in enumerate(rows[:2]) if not r.get("ok"))
                period = steps_for(tf)[step]
                missing_reasons[label] = (
                    f"step {step} {period['start']}..{period['end']}: "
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
        "periods": [dict(s) for s in TEST_STEPS],
        "periods_by_timeframe": {
            str(tf): [dict(s) for s in steps_for(tf)] for tf in timeframes if steps_for(tf) is not TEST_STEPS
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


class PostgresDiscoveryEvidenceReader:
    """Read-only queries for the evidence pack."""

    def __init__(self, *, database_url: str, exchange: str) -> None:
        self.database_url = database_url
        self.exchange = exchange

    async def _rows(self, sql: str, params: tuple) -> list[dict[str, Any]]:
        from psycopg import AsyncConnection
        from psycopg.rows import dict_row

        conn = await AsyncConnection.connect(self.database_url, row_factory=dict_row)
        try:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                return [dict(r) for r in await cur.fetchall()]
        finally:
            await conn.close()

    async def research_results(self, *, limit: int = 40) -> list[dict[str, Any]]:
        return await self._rows(
            """
            select e.id, e.name, e.symbol, e.lineage, e.strategy_type,
                   e.evaluation_start, e.evaluation_end, e.summary,
                   c.genome->'rule_spec'->'entry_rules' as entry_rules,
                   c.genome->'rule_spec'->'exit_rules' as exit_rules,
                   c.title as candidate_title
              from public.research_experiments e
              left join public.strategy_candidates c on c.id = e.candidate_id
             where e.status = 'completed'
               and e.evaluation_end < %s::date + interval '1 day'
             order by e.completed_at desc nulls last
             limit %s
            """,
            (DISCOVERY_DATA_END, limit),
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
            (self.exchange, symbol, TEST_STEPS[0]["start"], DISCOVERY_DATA_END),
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
        if day < date.fromisoformat(TEST_STEPS[0]["start"]) or day > date.fromisoformat(DISCOVERY_DATA_END):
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
        jobs = [j for j in queue_jobs(queue_payload or {}) if not touches_holdout(j.get("test_period"))]
    except Exception:  # noqa: BLE001 - a malformed entry only drops comparisons
        jobs = []
    by_id = {j["id"]: j for j in jobs}
    out = []
    for entry in (queue_payload or {}).get("entries") or []:
        if not str(entry.get("profile") or "").startswith("strategy-lab-"):
            continue
        if entry.get("step") not in (0, 1) or not isinstance(entry.get("result"), dict):
            continue
        # Defence in depth: whatever its step, a period that reaches the
        # holdout never enters the evidence.
        if touches_holdout(entry.get("test_period")):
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
) -> dict[str, Any]:
    """Every item with a citable id; deterministic for the fingerprint."""
    items: dict[str, dict[str, Any]] = {}

    def add(prefix: str, rows: list[dict[str, Any]]) -> None:
        for n, row in enumerate(rows, start=1):
            items[f"{prefix}{n}"] = row

    add("R", [_experiment_item(r) for r in research])
    add("K", [
        {"subject": v.get("subject_key"), "state": v.get("evidence_state"),
         "direction": v.get("effect_direction"), "claim": v.get("claim")}
        for v in verdicts
    ])
    add("H", [
        {"lineage": h.get("lineage"), "symbol": h.get("symbol"),
         "question": (h.get("proposal") or {}).get("question") or (h.get("proposal") or {}).get("summary"),
         "evidence": {k: v for k, v in (h.get("evidence") or {}).items() if k in ("worst_regime", "regime", "metrics", "trade_count")}}
        for h in hypotheses
    ])
    add("P", [
        {"subject": p.get("subject_key"), "state": p.get("evidence_state"),
         "direction": p.get("effect_direction"), "sample": p.get("sample_size"), "claim": p.get("claim")}
        for p in paper
    ])
    add("M", [{"symbol": s, "years": rows} for s, rows in sorted(regimes.items()) if rows])
    add("L", lab)
    return {
        "version": DISCOVERY_VERSION,
        "data_until": DISCOVERY_DATA_END,
        "holdout_excluded": HOLDOUT,
        "universe": {s: [timeframe_label(t) for t in tfs] for s, tfs in sorted(universe["symbols"].items())},
        "universe_minutes": universe["symbols"],
        "evidence": items,
        "previous": previous,
    }


def evidence_fingerprint(pack: dict[str, Any]) -> str:
    return sha256(canonical_json({"evidence": pack["evidence"], "universe": pack["universe"],
                                  "previous": pack["previous"]}).encode("utf-8")).hexdigest()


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


def build_prompt(pack: dict[str, Any], *, max_proposals: int) -> str:
    data = canonical_json({k: v for k, v in pack.items() if k != "universe_minutes"})
    if len(data) > MAX_PACK_CHARS:
        data = data[:MAX_PACK_CHARS]
    return (
        f"Föreslå högst {max_proposals} nya strategihypoteser och skriv "
        "lärdomar (lessons) om de Strategy Lab-tester som finns under L-id. "
        "Föreslå hellre färre och bättre förslag; inga förslag är ett giltigt "
        "svar om evidensen inte motiverar något.\n"
        f"[KATALOG]{canonical_json(catalog())}\n"
        f"[UNIVERSUM]{canonical_json(pack['universe'])}\n"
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


def _priority(normalized: dict[str, Any], similar: list[dict[str, Any]]) -> int:
    return (
        10 * len(normalized["supporting_evidence"])
        - 5 * len(normalized["contradicting_evidence"])
        - (10 if similar else 0)
        - (5 if normalized["spec"]["new_capabilities"] else 0)
    )


def call_max_cost_usd(prompt: str) -> Decimal:
    """The conservative maximum cost of one discovery call (catalog list
    prices, every input byte a token, the role's full output budget)."""
    from app.ai.catalog import get_model_spec, max_cost_usd, max_input_tokens_for

    return max_cost_usd(
        spec=get_model_spec(DISCOVERY_ROLE),
        input_tokens=max_input_tokens_for(SYSTEM_PROMPT, prompt),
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

        universe = await universe_loader(candidate_symbols(settings), lab_timeframes(settings))
        if not universe["symbols"]:
            return await skip("no symbol and timeframe has candles for the test periods", universe=universe)

        proposals = await repository.list(limit=200)
        regimes = {}
        for symbol in sorted(universe["symbols"]):
            regimes[symbol] = market_regimes(await reader.daily_candles(symbol=symbol))
        pack = build_evidence_pack(
            universe=universe,
            research=await reader.research_results(),
            verdicts=await reader.verdicts(),
            hypotheses=await reader.hypotheses(),
            paper=await reader.paper_learning(),
            regimes=regimes,
            lab=lab_results(queue_payload),
            previous=previous_ideas(proposals),
        )
        fingerprint = evidence_fingerprint(pack)
        summary = {
            "items": {p: sum(1 for k in pack["evidence"] if k.startswith(p)) for p in "RKHPML"},
            "data_until": DISCOVERY_DATA_END,
            "holdout_excluded": HOLDOUT,
            "holdout_filter_version": HOLDOUT_FILTER_VERSION,
            "prompt_version": PROMPT_VERSION,
        }
        last = await repository.last_completed_run()
        if not force and last is not None and last.get("evidence_fingerprint") == fingerprint:
            return await skip("evidence unchanged since the last completed run",
                              evidence_fingerprint=fingerprint, evidence_summary=summary, universe=universe)

        max_proposals = int(settings.strategy_lab_max_proposals_per_run)
        prompt = build_prompt(pack, max_proposals=max_proposals)
        answer = None
        payload = None
        calls = 0
        usage = {"input_tokens": 0, "output_tokens": 0, "cost": Decimal("0"), "provider": None, "model": None}
        max_cost = call_max_cost_usd(prompt)
        while calls < int(settings.strategy_lab_max_ai_calls_per_run):
            # Reserve the call's conservative maximum cost before it starts;
            # refuse the call when it does not fit in today's budget.
            hold = await repository.reserve_ai_budget(
                run_id=run_id, amount=max_cost, limit=limit, purpose_prefix=AI_USAGE_PREFIX,
            )
            if not hold["reserved"]:
                if calls == 0:
                    return await skip(
                        f"{BUDGET_SKIP_PREFIX}: the call may cost up to {max_cost} USD, "
                        f"{max(hold['remaining'], Decimal('0'))} USD left of {limit} USD today",
                        evidence_fingerprint=fingerprint, evidence_summary=summary, universe=universe,
                    )
                break
            calls += 1
            try:
                answer = await providers.call(role=DISCOVERY_ROLE, system=SYSTEM_PROMPT, prompt=prompt)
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
                await record_usage(answer, AI_USAGE_PURPOSE)
            # The real cost is in ai_usage now; release the hold.
            await repository.settle_ai_reservation(run_id=run_id, amount=max_cost, unsettled=False)
            usage["input_tokens"] += int(answer.input_tokens)
            usage["output_tokens"] += int(answer.output_tokens)
            usage["cost"] += Decimal(str(answer.estimated_cost_usd))
            usage["provider"], usage["model"] = answer.provider, answer.model
            truncated = getattr(answer, "finish_reason", None) in {"length", "max_tokens"}
            payload = None if truncated else answer_json(answer.text)
            if payload is not None:
                break
        common = {
            "ai_calls": calls,
            "provider": usage["provider"],
            "model": usage["model"],
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
            "estimated_cost_usd": usage["cost"],
            "evidence_fingerprint": fingerprint,
            "evidence_summary": summary,
            "universe": universe,
        }
        if payload is None:
            await repository.finish_run(run_id=run_id, status="failed",
                                        error="the AI answer was not a readable JSON object", **common)
            return {"status": "failed", "run_id": str(run_id), "reason": "unreadable_ai_answer"}

        numbers = evidence_numbers(pack)
        refs = set(pack["evidence"])
        raw_proposals = payload.get("proposals") if isinstance(payload.get("proposals"), list) else []
        created, duplicates, invalid = [], 0, []
        candidates = await repository.existing_rule_sets()
        for raw in raw_proposals[:max_proposals]:
            name = str((raw or {}).get("name") or "")[:80] if isinstance(raw, dict) else ""
            try:
                normalized = normalize_proposal(
                    raw, universe=universe["symbols"], evidence_refs=refs, evidence_numbers=numbers,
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
                "priority": _priority(normalized, dup.get("similar") or []),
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
        await repository.finish_run(
            run_id=run_id, status="completed",
            proposals_created=len(created), duplicates=duplicates, invalid=len(invalid),
            rejected_items=invalid, lessons=lessons, **common,
        )
        return {"status": "completed", "run_id": str(run_id), "created": created,
                "duplicates": duplicates, "invalid": invalid, "cost_usd": str(usage["cost"])}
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
