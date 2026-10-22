"""Strategy Lab knowledge: what research TradingCenter already has, made
findable for the next strategy decision.

Discovery (``strategy_lab_discovery``) used to see completed research
results, operator verdicts, regime hypotheses, PAPER findings, market
statistics and Strategy Lab tests. This module adds the knowledge that was
stored but never reached it, and ranks everything for a research focus:

- **S** (research sources): rules, hypotheses and concepts that Research
  Learning extracted from books (PDF/EPUB), videos, images and text, as
  stored on ``strategy_candidates`` (``origin_type = 'research_source'``).
  Each item keeps its source, section/page locator, the verified quote and
  the evidence type (book quote, figure analysis, user note or AI
  interpretation) and a verification label: a book recommending a method
  is ``untested_source_claim`` until a test on discovery-period data exists.
  Only sources of the owners in ``STRATEGY_LAB_KNOWLEDGE_OWNER_IDS`` are
  read; sources of other users are never mixed in. Short and two-sided
  candidates (parked by ``research_direction``) are left out: Strategy Lab
  is long-only and must not read a short rule as long knowledge.
- **B** (Knowledge Bank results): the ``historical-validation`` projection
  every ``persist`` already writes (``STRATEGY_HISTORICAL_VALIDATION`` and
  the per-regime ``STRATEGY_REGIME_HISTORICAL_VALIDATION``), so discovery
  sees in which trend/volatility regimes a tested strategy worked or failed.
- **T** (test learnings): the deterministic Research Learning record of
  every finished Strategy Lab test (``strategy_lab_learning``): falsified,
  promising or insufficient evidence, with the problems found.

Every item gets scope metadata (symbols, timeframes, strategy families,
indicators, outcome, evidence state/quality, source kind) and is ranked
with ``knowledge_retrieval.rank_for_research_focus``. Nothing here is
causal proof; the labels say what kind of evidence an item is.

Holdout: no item may come from the holdout period. Test results and
Knowledge Bank results must end on or before the discovery cut-off (the end
of validation block 4, Research Validation v2) and carry a period; a book's verification only counts tests on that
period. Research only: no PAPER, Risk Guard, promotion or LIVE authority.
"""

from __future__ import annotations

import json
import math
from typing import Any

from app.services.research_evidence_status import entry_is_holdout
from app.services.research_test_profiles import development_blocks

KNOWLEDGE_VERSION = "strategy-lab-knowledge-v1"
DATA_END = development_blocks()[-1]["end"]

# Strategy families and the catalog features that express them. A feature
# may belong to more than one family (RSI: momentum and mean reversion).
FAMILY_FEATURES: dict[str, frozenset[str]] = {
    "breakout": frozenset({
        "bollinger_breakout_up", "breakout_retest_confirmation", "resistance_20",
        "nearest_resistance_distance_pct", "nearest_resistance_strength",
        "bollinger_upper_20", "atr_expansion", "volume_ratio_20",
    }),
    "trend": frozenset({
        "ema_200", "ema_50", "ema_200_distance_pct", "ema_50_distance_pct",
        "adx_14", "trend_direction", "higher_high", "higher_low", "macd", "macd_signal",
    }),
    "mean_reversion": frozenset({
        "bollinger_lower_20", "bollinger_breakout_down", "support_20",
        "nearest_support_distance_pct", "nearest_support_strength", "rsi_divergence",
        "bollinger_middle_20", "vwap_20", "rsi_14",
    }),
    "momentum": frozenset({
        "momentum_10_pct", "macd_histogram", "consecutive_direction_count", "rsi_14",
    }),
    "volatility": frozenset({
        "volatility_20_pct", "atr_contraction_ratio", "atr_contraction",
        "bollinger_bandwidth_pct",
    }),
    "price_action": frozenset({
        "liquidity_sweep_reclaim", "market_structure_shift_bullish",
        "market_structure_shift_bearish", "fair_value_gap", "lower_low", "lower_high",
        "candle_direction", "candle_body_pct", "candle_range_pct", "body_to_range_ratio",
    }),
}
FAMILIES = tuple(FAMILY_FEATURES)
FAMILY_WORDS: dict[str, tuple[str, ...]] = {
    "breakout": ("breakout", "utbrott", "donchian", "range break"),
    "trend": ("trend", "ema200", "moving average", "glidande"),
    "mean_reversion": ("mean reversion", "mean-reversion", "reversion", "oversold", "översåld"),
    "momentum": ("momentum",),
    "volatility": ("volatil", "squeeze", "contraction"),
    "price_action": ("liquidity sweep", "market structure", "fair value gap", "price action", "sweep"),
}

# Evidence types of book/document citations as the AI and the dashboard see
# them. Only a verified quote of the book text is a "book_quote".
CITATION_KINDS = {
    "source_text": "book_quote",
    "visual": "figure_analysis",
    "user_note": "user_note",
    "ai_inference": "ai_interpretation",
}
SOURCE_LABEL = {"document": "book", "youtube": "video", "upload": "video", "image": "image", "text": "text"}
QUOTE_CHARS = 220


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


def _dict(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return dict(value) if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return list(value) if isinstance(value, list) else []


def _day(value: Any) -> str | None:
    return None if value is None else str(value)[:10]


def rule_features(rules: Any) -> set[str]:
    """Catalog features of research rules; a compiled Strategy Lab
    comparison ``lab_<a>_<op>_<b>`` counts as both of its features."""
    from app.services.strategy_lab_spec import indicator_names

    known = indicator_names()
    out: set[str] = set()
    for rule in _list(rules):
        if not isinstance(rule, dict):
            continue
        feature = str(rule.get("feature") or "").strip().lower()
        if feature.startswith("lab_"):
            for name in known:
                if name in feature:
                    out.add(name)
            continue
        if feature:
            out.add(feature)
        other = str(rule.get("compare_to") or "").strip().lower()
        if other:
            out.add(other)
    return out


def families_of(features: set[str] | list[str], *texts: Any) -> list[str]:
    """Strategy families of a rule set (features) and of its words (title,
    lineage, hypothesis); deterministic and catalog-based, never AI."""
    names = set(features or [])
    found = {family for family, members in FAMILY_FEATURES.items() if names & members}
    blob = " ".join(str(t or "") for t in texts).lower()
    for family, words in FAMILY_WORDS.items():
        if any(w in blob for w in words):
            found.add(family)
    return sorted(found)


def rule_timeframes(rules: Any) -> list[int]:
    out = set()
    for rule in _list(rules):
        if isinstance(rule, dict):
            try:
                minutes = int(rule.get("timeframe_minutes") or rule.get("timeframe"))
            except (TypeError, ValueError):
                continue
            if minutes > 0:
                out.add(minutes)
    return sorted(out)


def _timeframe_minutes(labels: Any) -> list[int]:
    out = set()
    for label in _list(labels):
        text = str(label).strip().lower()
        try:
            if text.endswith("m"):
                out.add(int(text[:-1]))
            elif text.endswith("h"):
                out.add(int(text[:-1]) * 60)
            elif text.endswith("d"):
                out.add(int(text[:-1]) * 1440)
            elif text.isdigit():
                out.add(int(text))
        except ValueError:
            continue
    return sorted(out)


def _rules_text(rules: Any) -> list[str]:
    out = []
    for rule in _list(rules):
        if not isinstance(rule, dict):
            continue
        target = rule.get("compare_to") if rule.get("compare_to") is not None else rule.get("value")
        out.append(
            f"{rule.get('feature')} {rule.get('operator')} {json.dumps(target, default=str)}"
            + (f" @{rule.get('timeframe_minutes') or rule.get('timeframe')}"
               if rule.get("timeframe_minutes") or rule.get("timeframe") else "")
        )
    return out[:8]


# ---- research sources (S) ----------------------------------------------


def _test_outcome(tests: list[dict[str, Any]]) -> tuple[str, str]:
    """(verification label, outcome) of a source rule from its tests on
    discovery-period data only."""
    if not tests:
        return "untested_source_claim", "untested"
    levels = {str(t.get("evidence_level") or "").upper() for t in tests}
    returns = [_f(t.get("return_pct")) for t in tests]
    positive = [r for r in returns if r is not None and r > 0]
    negative = [r for r in returns if r is not None and r <= 0]
    if "REJECTED" in levels or (negative and not positive):
        return "tested_not_supported", "not_supported"
    if positive and not negative and not levels & {"INSUFFICIENT", "REJECTED", ""}:
        return "tested_supported", "supported"
    return "tested_inconclusive", "insufficient"


def source_item(row: dict[str, Any]) -> dict[str, Any]:
    """One extracted rule/hypothesis of a research source as an evidence
    item (``item`` goes to the AI, ``meta`` only into ranking)."""
    evidence = _dict(row.get("evidence"))
    hypothesis = _dict(row.get("hypothesis"))
    genome = _dict(row.get("genome"))
    rule_spec = _dict(genome.get("rule_spec"))
    source_type = str(row.get("source_type") or "")
    document = _dict(_dict(row.get("source_metadata")).get("document"))
    citations = []
    for citation in _list(evidence.get("citations"))[:3]:
        if not isinstance(citation, dict) or not citation.get("quote"):
            continue
        from app.services.research_document_analysis import format_locator

        citations.append({
            "where": format_locator(_dict(citation.get("locator"))) or f"section {citation.get('segment_index')}",
            "section": citation.get("segment_index"),
            "quote": " ".join(str(citation["quote"]).split())[:QUOTE_CHARS],
            "evidence_type": CITATION_KINDS.get(str(citation.get("evidence_type")), "ai_interpretation"),
        })
    kinds = {c["evidence_type"] for c in citations}
    # A document rule without a verified book or figure citation is a
    # research idea, never a sourced rule; a video rule is the AI's reading
    # of a transcript.
    if source_type == "document":
        kind = "source_rule" if evidence.get("kind") == "source_rule" and kinds & {"book_quote", "figure_analysis"} else "hypothesis"
        source = "book_quote" if "book_quote" in kinds else ("figure_analysis" if "figure_analysis" in kinds else "ai_interpretation")
    else:
        kind = "ai_extracted_rule"
        source = "ai_interpretation"
    tests = [t for t in _list(row.get("tests")) if isinstance(t, dict)]
    verification, outcome = _test_outcome(tests)
    if kind == "hypothesis" and verification == "untested_source_claim":
        verification = "unsourced_hypothesis"
    review = _dict(evidence.get("review"))
    entry, exits = rule_spec.get("entry_rules"), rule_spec.get("exit_rules")
    features = rule_features(entry) | rule_features(exits)
    concepts = [str(c.get("name")) for c in _list(evidence.get("concepts")) if isinstance(c, dict) and c.get("name")][:5]
    item = {
        "source": row.get("source_title") or document.get("title") or row.get("original_filename") or "unnamed source",
        "source_type": SOURCE_LABEL.get(source_type, source_type or "unknown"),
        "author": document.get("author"),
        "kind": kind,
        "claim": " ".join(str(hypothesis.get("statement") or row.get("title") or "").split())[:300],
        "entry_rules": _rules_text(entry),
        "exit_rules": _rules_text(exits),
        "citations": citations,
        "parameters_missing": [str(p) for p in _list(evidence.get("parameters_missing"))][:4],
        "concepts": concepts,
        "critic": {
            "verdict": review.get("verdict"),
            "overclaim_risks": [str(x)[:160] for x in _list(review.get("overclaim_risks"))][:2],
        } if review.get("verdict") or review.get("overclaim_risks") else None,
        "verification": verification,
        "tests": [
            {"symbol": t.get("symbol"), "period": [_day(t.get("start")), _day(t.get("end"))],
             "trades": t.get("trades"), "return_pct": _r(t.get("return_pct")),
             "evidence_level": t.get("evidence_level")}
            for t in tests[:2]
        ],
    }
    return {
        "key": f"S:{row.get('candidate_id')}:{str(row.get('updated_at') or '')[:19]}",
        "kind": "S",
        "item": item,
        "provenance": {
            "type": "research_source",
            "source_id": str(row.get("source_id") or "") or None,
            "candidate_id": str(row.get("candidate_id") or "") or None,
            "source_title": item["source"],
            "source_type": item["source_type"],
            "content_sha256": row.get("content_sha256"),
        },
        "meta": {
            "symbols": [],
            "timeframes": rule_timeframes(entry),
            "families": families_of(features, row.get("title"), hypothesis.get("statement"), row.get("lineage")),
            "indicators": sorted(features),
            "outcome": outcome,
            "state": {"supported": "TESTED_SUPPORTED", "not_supported": "TESTED_NOT_SUPPORTED"}.get(outcome, "OBSERVED"),
            "quality": "unknown",
            "source": "tested" if tests else source,
        },
    }


# ---- Knowledge Bank results (B) ----------------------------------------


def bank_item(row: dict[str, Any]) -> dict[str, Any]:
    metrics = _dict(row.get("metrics"))
    claim = _dict(row.get("claim"))
    subject = _dict(row.get("subject"))
    trades = metrics.get("trade_count")
    ret = _r(metrics.get("compound_return_pct"))
    direction = str(row.get("effect_direction") or "unknown")
    if row.get("knowledge_type") == "CANDIDATE_FAILURE_DIAGNOSIS":
        outcome = "not_supported"
    elif direction == "negative" or (ret is not None and ret <= 0):
        outcome = "not_supported"
    elif direction == "positive" and str(row.get("evidence_quality")) in ("medium", "strong"):
        outcome = "supported"
    else:
        outcome = "insufficient"
    regime = None
    if claim.get("scope_kind") == "regime":
        regime = f"{claim.get('trend_regime')}/{claim.get('volatility_regime')}"
    item = {
        "kind": {
            "STRATEGY_HISTORICAL_VALIDATION": "historical_test",
            "STRATEGY_REGIME_HISTORICAL_VALIDATION": "regime_result",
            "CANDIDATE_FAILURE_DIAGNOSIS": "failure_diagnosis",
        }.get(str(row.get("knowledge_type")), str(row.get("knowledge_type")).lower()),
        "strategy": subject.get("lineage") or row.get("lineage"),
        "symbols": list(row.get("symbol_scope") or []),
        "timeframes": list(row.get("timeframe_scope") or []),
        "regime": regime,
        "period": [_day(row.get("evidence_period_start")), _day(row.get("evidence_period_end"))],
        "trades": trades,
        "return_pct": ret,
        "positive_windows": metrics.get("positive_windows"),
        "negative_windows": metrics.get("negative_windows"),
        "direction": direction,
        "quality": row.get("evidence_quality"),
        "diagnosis": claim.get("overall_diagnosis"),
    }
    return {
        "key": f"B:{row.get('id')}",
        "kind": "B",
        "item": {k: v for k, v in item.items() if v not in (None, [], "")},
        "provenance": {"type": "knowledge_item", "knowledge_item_id": str(row.get("id")),
                       "knowledge_type": row.get("knowledge_type"),
                       "research_experiment_id": _dict(row.get("provenance")).get("research_experiment_id")},
        "meta": {
            "symbols": list(row.get("symbol_scope") or []),
            "timeframes": _timeframe_minutes(row.get("timeframe_scope")),
            "families": families_of(set(), row.get("lineage"), subject.get("lineage"), subject.get("strategy_type")),
            "regimes": list(row.get("regime_scope") or []),
            "outcome": outcome,
            "state": str(row.get("evidence_state") or ""),
            "quality": str(row.get("evidence_quality") or "unknown"),
            "source": "tested",
        },
    }


# ---- test learnings (T) ------------------------------------------------


def _research_analysis_item(analyses: Any) -> dict[str, Any]:
    """The research risk analysis a learning carries, compact for discovery:
    decision-time regime evidence, CVaR only with sufficient evidence, and
    whether the edge survived the liquidity stress."""
    if not isinstance(analyses, dict) or analyses.get("status") == "unavailable":
        return {}
    risk = analyses.get("risk") or {}
    stress = analyses.get("liquidity_stress") or {}
    regimes = analyses.get("regimes") or {}
    return {
        "regimes_positive_evidence": list(regimes.get("positive") or [])[:3],
        "regimes_negative_evidence": list(regimes.get("negative") or [])[:3],
        "cvar_95_pct": risk.get("cvar_95_pct") if risk.get("status") == "ok" else None,
        "edge_survives_liquidity_stress": (
            stress.get("edge_survives_all") if stress.get("status") == "ok" else None
        ),
    }


def learning_item(row: dict[str, Any]) -> dict[str, Any]:
    analysis = _dict(row.get("analysis"))
    metrics = _dict(row.get("metrics"))
    item = {
        "strategy": analysis.get("strategy"),
        "proposal_id": str(row.get("proposal_id") or "") or None,
        "symbols": list(row.get("symbols") or []),
        "timeframe_minutes": row.get("timeframe_minutes"),
        "step": row.get("step"),
        "period": [_day(row.get("test_period_start")), _day(row.get("test_period_end"))],
        "verdict": row.get("verdict"),
        "reasons": list(analysis.get("reasons") or [])[:5],
        "problems": list(analysis.get("problems") or [])[:5],
        "regimes_worked": list(analysis.get("regimes_worked") or [])[:3],
        "regimes_failed": list(analysis.get("regimes_failed") or [])[:3],
        # Point-in-time realized-volatility states of the real trades
        # (Volatility Intelligence), when a profile existed at learning time.
        "volatility_states_worked": list(analysis.get("volatility_states_worked") or [])[:3],
        "volatility_states_failed": list(analysis.get("volatility_states_failed") or [])[:3],
        "overfitting": analysis.get("overfitting"),
        **_research_analysis_item(analysis.get("research_analyses")),
        "trades": metrics.get("trades"),
        "return_pct": _r(metrics.get("return_pct")),
        "max_drawdown_pct": _r(metrics.get("max_drawdown_pct")),
        "win_rate_pct": _r(metrics.get("win_rate_pct"), 1),
        "evidence_grade": metrics.get("evidence_grade"),
    }
    outcome = {"falsified": "falsified", "promising": "supported"}.get(str(row.get("verdict")), "insufficient")
    return {
        "key": f"T:{row.get('id')}",
        "kind": "T",
        "item": {k: v for k, v in item.items() if v not in (None, [], "")},
        "provenance": {"type": "strategy_lab_test_learning", "learning_id": str(row.get("id")),
                       "queue_entry_id": row.get("queue_entry_id"),
                       "proposal_id": item.get("proposal_id")},
        "meta": {
            "symbols": list(row.get("symbols") or []),
            "timeframes": [int(row["timeframe_minutes"])] if row.get("timeframe_minutes") else [],
            "families": list(analysis.get("families") or []),
            "indicators": list(analysis.get("indicators") or []),
            "outcome": outcome,
            "state": {"falsified": "TESTED_NOT_SUPPORTED", "supported": "TESTED_SUPPORTED"}.get(outcome, "INSUFFICIENT"),
            "quality": str(metrics.get("evidence_grade") or "unknown").replace("adequate", "medium").replace("limited", "weak"),
            "source": "tested",
        },
    }


# ---- tagging of the existing evidence kinds ----------------------------


def tag_existing(prefix: str, item: dict[str, Any], *, raw: dict[str, Any] | None = None) -> dict[str, Any]:
    """Scope metadata for the evidence kinds discovery already had (R K H P L)."""
    raw = raw or {}
    if prefix == "R":
        features = rule_features(raw.get("entry_rules")) | rule_features(raw.get("exit_rules"))
        level = str(item.get("evidence_level") or "").upper()
        ret = _f(item.get("return_pct"))
        outcome = ("not_supported" if level == "REJECTED" or (ret is not None and ret <= 0)
                   else "supported" if ret is not None and ret > 0 and level not in ("INSUFFICIENT", "")
                   else "insufficient")
        return {"symbols": [item.get("symbol")] if item.get("symbol") else [],
                "timeframes": rule_timeframes(raw.get("entry_rules")),
                "families": families_of(features, item.get("strategy"), item.get("lineage")),
                "indicators": sorted(features), "outcome": outcome,
                "state": {"supported": "TESTED_SUPPORTED", "not_supported": "TESTED_NOT_SUPPORTED"}.get(outcome, "INSUFFICIENT"),
                "source": "tested",
                "key": f"R:{raw.get('id')}"}
    if prefix == "K":
        state = str(item.get("state") or "")
        return {"symbols": list(raw.get("symbol_scope") or []),
                "timeframes": _timeframe_minutes(raw.get("timeframe_scope")),
                "families": families_of(set(), item.get("subject")),
                "outcome": "not_supported" if state == "TESTED_NOT_SUPPORTED" else ("supported" if state == "TESTED_SUPPORTED" else "insufficient"),
                "state": state, "source": "tested", "key": f"K:{raw.get('id')}"}
    if prefix == "H":
        return {"symbols": [item.get("symbol")] if item.get("symbol") else [],
                "families": families_of(set(), item.get("lineage"), item.get("question")),
                "outcome": "insufficient", "state": "OBSERVED", "source": "tested",
                "key": f"H:{raw.get('id')}"}
    if prefix == "P":
        state = str(item.get("state") or "")
        return {"symbols": list(raw.get("symbol_scope") or []),
                "families": families_of(set(), item.get("subject"), item.get("claim")),
                "outcome": "not_supported" if item.get("direction") == "negative" else "insufficient",
                "state": state, "source": "tested", "key": f"P:{raw.get('id')}"}
    if prefix == "L":
        returns = [_f(m.get("return_pct")) for m in (item.get("per_symbol") or {}).values()]
        returns = [r for r in returns if r is not None]
        outcome = ("not_supported" if item.get("status") == "rejected" or (returns and max(returns) <= 0)
                   else "supported" if returns and min(returns) > 0 else "insufficient")
        return {"symbols": list((item.get("per_symbol") or {}).keys()),
                "timeframes": [int(raw["timeframe_minutes"])] if raw.get("timeframe_minutes") else [],
                "families": list(raw.get("families") or []),
                "outcome": outcome, "state": "TESTED_NOT_SUPPORTED" if outcome == "not_supported" else "OBSERVED",
                "source": "tested", "key": f"L:{raw.get('id')}"}
    return {"key": f"{prefix}:{json.dumps(item, sort_keys=True, default=str)[:80]}"}


# ---- research focus -----------------------------------------------------


_FOCUS_WEIGHT = {"S": 3, "T": 2, "L": 2, "R": 2, "B": 2, "K": 1, "H": 1, "P": 1}


def research_focuses(
    rows: list[dict[str, Any]],
    *,
    universe: dict[str, list[int]],
    count: int,
) -> list[dict[str, Any]]:
    """The research questions of this run: strategy family x symbol x
    timeframe combinations from the testable universe, scored by how much
    family-tagged knowledge applies (new knowledge and book knowledge
    weigh more; a scoped match more than an unscoped one). Distinct
    families first, deterministic order. [] when no item names a family:
    then there is nothing focused to research."""
    scores: dict[tuple[str, str, int], float] = {}
    support: dict[tuple[str, str, int], set[str]] = {}
    for row in rows:
        meta = row.get("meta") or {}
        weight = _FOCUS_WEIGHT.get(row.get("kind"), 1) + (2 if meta.get("new") else 0)
        for family in meta.get("families") or []:
            for symbol, timeframes in universe.items():
                if meta.get("symbols") and symbol not in meta["symbols"]:
                    continue
                for tf in timeframes:
                    if meta.get("timeframes") and tf not in meta["timeframes"]:
                        continue
                    specific = (1 if meta.get("symbols") else 0) + (1 if meta.get("timeframes") else 0)
                    key = (family, symbol, tf)
                    scores[key] = scores.get(key, 0) + weight * (1 + specific)
                    support.setdefault(key, set()).add(row["kind"])
    ordered = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0][0], kv[0][1], kv[0][2]))
    chosen: list[dict[str, Any]] = []
    used: set[str] = set()
    for (family, symbol, tf), score in ordered:
        if family in used:
            continue
        used.add(family)
        chosen.append({"id": f"F{len(chosen) + 1}", "family": family, "symbol": symbol,
                       "timeframe_minutes": tf, "score": round(score, 1),
                       "evidence_kinds": sorted(support[(family, symbol, tf)])})
        if len(chosen) >= count:
            break
    return chosen


def contradictions_for(focuses: list[dict[str, Any]], refs: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """Per focus: the kept items that speak against an idea of that family
    on that symbol and timeframe (failed tests, falsified learnings,
    negative verdicts). A proposal for the focus must name at least one."""
    from app.services.knowledge_retrieval import CONTRADICTING_OUTCOMES

    out: dict[str, list[str]] = {}
    for focus in focuses:
        hits = []
        for ref, row in refs.items():
            meta = row.get("meta") or {}
            if meta.get("outcome") not in CONTRADICTING_OUTCOMES:
                continue
            if focus["family"] not in (meta.get("families") or []):
                continue
            if meta.get("symbols") and focus["symbol"] not in meta["symbols"]:
                continue
            if meta.get("timeframes") and focus["timeframe_minutes"] not in meta["timeframes"]:
                continue
            hits.append(ref)
        out[focus["id"]] = sorted(hits)
    return out


def select_knowledge(
    rows: list[dict[str, Any]],
    *,
    universe: dict[str, list[int]],
    previous_keys: set[str] | None,
    focus_count: int,
    max_items: int,
) -> dict[str, Any]:
    """Mark new items, choose the focuses, rank and cap the items and give
    each kept item its citable reference (R1, S2 ...)."""
    from app.services.knowledge_retrieval import rank_for_research_focus

    for row in rows:
        row.setdefault("meta", {})["new"] = previous_keys is not None and row["key"] not in previous_keys
    focuses = research_focuses(rows, universe=universe, count=focus_count)
    ranked = rank_for_research_focus(
        focuses=focuses, items=rows, limit=max_items, per_kind_limit=max(4, max_items // 3),
        min_per_kind=2,
    )
    refs: dict[str, dict[str, Any]] = {}
    counters: dict[str, int] = {}
    # Number per kind in rank order, so R1 is the most relevant result.
    for row in ranked["items"]:
        counters[row["kind"]] = counters.get(row["kind"], 0) + 1
        refs[f"{row['kind']}{counters[row['kind']]}"] = row
    return {
        "focuses": focuses,
        "refs": refs,
        "contradictions": contradictions_for(focuses, refs),
        "dropped": len(ranked["dropped"]),
        "matched": ranked["matched_count"],
        "keys": sorted(row["key"] for row in rows),
        "new_refs": sorted(ref for ref, row in refs.items() if row["meta"].get("new")),
    }


# ---- database -----------------------------------------------------------


class PostgresStrategyLabKnowledgeReader:
    """Read-only queries for S, B and T items."""

    def __init__(self, *, database_url: str) -> None:
        self.database_url = database_url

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

    async def research_source_knowledge(self, *, owner_ids: list[str], limit: int = 60) -> list[dict[str, Any]]:
        """Extracted rules and hypotheses of the allowed owners' sources,
        with their tests on discovery-period data only."""
        if not owner_ids:
            return []
        return await self._rows(
            """
            select c.id as candidate_id, c.title, c.lineage, c.hypothesis, c.genome,
                   c.evidence, c.updated_at, s.id as source_id, s.source_type,
                   s.title as source_title, s.original_filename, s.content_sha256,
                   s.metadata as source_metadata,
                   coalesce((
                     select jsonb_agg(jsonb_build_object(
                              'symbol', e.symbol, 'start', e.evaluation_start, 'end', e.evaluation_end,
                              'trades', coalesce(e.summary->'strategy'->'trade_count', e.summary->'trade_count'),
                              'return_pct', coalesce(e.summary->'strategy'->'compound_return_pct', e.summary->'return_pct'),
                              'evidence_level', e.summary->>'evidence_level')
                            order by e.completed_at desc nulls last)
                       from public.research_experiments e
                      where e.candidate_id = c.id and e.status = 'completed'
                        and e.evaluation_end < %s::date + interval '1 day'
                   ), '[]'::jsonb) as tests
              from public.strategy_candidates c
              join public.research_sources s on s.id = c.research_source_id
             where c.origin_type = 'research_source'
               and c.status <> 'archived'
               and s.status <> 'failed'
               and s.owner_user_id = any(%s::uuid[])
               -- Strategy Lab is long-only: short and two-sided rules are
               -- parked candidates (research_direction), never long knowledge.
               and coalesce(c.hypothesis->>'direction', c.genome->'rule_spec'->>'direction', 'long') = 'long'

             order by c.updated_at desc, c.id
             limit %s
            """,
            (DATA_END, list(owner_ids), limit),
        )

    async def knowledge_bank_results(self, *, owner_ids: list[str], limit: int = 80) -> list[dict[str, Any]]:
        """The historical-validation projection and failure diagnoses, dated
        and ending on or before the discovery cut-off, not superseded, and
        not from a research source of another owner."""
        return await self._rows(
            """
            select ki.id, ki.knowledge_type, ki.subject, ki.claim, ki.symbol_scope,
                   ki.timeframe_scope, ki.regime_scope, ki.lineage, ki.evidence_state,
                   ki.effect_direction, ki.evidence_quality, ki.sample_size, ki.metrics,
                   ki.evidence_period_start, ki.evidence_period_end, ki.provenance
              from public.knowledge_items ki
              left join public.strategy_candidates c
                on c.id::text = ki.provenance->>'candidate_id'
              left join public.research_sources s on s.id = c.research_source_id
             where ki.knowledge_type in (
                     'STRATEGY_HISTORICAL_VALIDATION',
                     'STRATEGY_REGIME_HISTORICAL_VALIDATION',
                     'CANDIDATE_FAILURE_DIAGNOSIS')
               and ki.evidence_period_end is not null
               and ki.evidence_period_end < %s::date + interval '1 day'
               and (s.id is null or s.owner_user_id = any(%s::uuid[]))
               and not exists (
                   select 1 from public.knowledge_relations r
                    where r.target_knowledge_id = ki.id and r.relation_type = 'SUPERSEDES')
             order by ki.created_at desc, ki.id
             limit %s
            """,
            (DATA_END, list(owner_ids), limit),
        )

    async def test_learnings(self, *, limit: int = 40) -> list[dict[str, Any]]:
        """Latest learning per test entry, never from the holdout."""
        rows = await self._rows(
            """
            select distinct on (queue_entry_id) *
              from public.strategy_lab_test_learnings
             where not holdout
               and test_period_end is not null
               and test_period_end <= %s::date
             order by queue_entry_id, created_at desc
            """,
            (DATA_END,),
        )
        rows = [r for r in rows if not entry_is_holdout({
            "timeframe_minutes": r.get("timeframe_minutes"),
            "test_period": {"start": _day(r.get("test_period_start")), "end": _day(r.get("test_period_end"))},
        })]
        rows.sort(key=lambda r: (str(r.get("created_at")), str(r.get("id"))), reverse=True)
        return rows[:limit]


__all__ = [
    "DATA_END",
    "FAMILIES",
    "KNOWLEDGE_VERSION",
    "PostgresStrategyLabKnowledgeReader",
    "bank_item",
    "contradictions_for",
    "families_of",
    "learning_item",
    "research_focuses",
    "rule_features",
    "select_knowledge",
    "source_item",
    "tag_existing",
]
