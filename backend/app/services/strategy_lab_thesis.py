"""The mandatory trading thesis of a Strategy Lab proposal.

DeepSeek may not start from a combination of indicators. Every proposal
first states a testable thesis in six steps, and Python checks it
deterministically before anything is stored:

A. ``market_problem``: what was observed (false breakouts, weak trends ...).
B. ``edge_hypothesis`` and ``edge_basis``: why an edge could exist and what
   kind of evidence carries it (a documented source claim, an observed test
   result, a market statistic or only a plausible mechanism), plus
   ``causality``: an observed correlation or a plausible mechanism, never
   proven cause.
C. ``prior_research``: the evidence ids that support and contradict the
   idea, and what is missing.
D. ``rule_rationale``: why these entry, exit and risk rules (position sizing
   is fixed for research and not the AI's choice).
E. ``do_not_use_when``: market conditions where the assumed edge may vanish.
F. ``falsification``: numeric criteria that would show the hypothesis does
   not work (trades, net return after fees and slippage, drawdown, share of
   positive windows, buy-and-hold).

Checks (all fail closed, nothing is repaired):

- Every cited id must be an item discovery actually retrieved; one unknown
  id rejects the proposal (``unknown_evidence_ref``). A quote must occur in
  the cited source item's stored, verified citation (``fabricated_quote``).
- At least one supporting item must be research (not only a market
  statistic), and the stated ``edge_basis`` must match what is cited (a
  "documented source claim" needs a book or figure citation, an "observed
  test result" a test that went the right way).
- A proposal for a research focus must cite at least one of the focus's
  contradicting items when there are any (``hidden_contradicting_evidence``).
- No claim of proven, guaranteed or risk-free profit, and (as before) no
  percent figure that is not in the evidence.

``evaluate_falsification`` applies criterion F to a finished test; it is the
Research Learning verdict (``strategy_lab_learning``).
"""

from __future__ import annotations

import re
from typing import Any

from app.services.strategy_lab_spec import StrategySpecError, unsupported_percent_claims

THESIS_VERSION = "strategy-lab-thesis-v1"
EDGE_BASES = ("documented_source_claim", "observed_test_result", "market_statistic", "mechanism_hypothesis")
CAUSALITY = ("observed_correlation", "plausible_mechanism")
TEST_KINDS = frozenset({"R", "B", "T", "L", "K"})
RESEARCH_KINDS = frozenset({"R", "K", "H", "P", "L", "S", "B", "T"})
# Claims an AI may never make about a hypothesis.
_PROFIT_CLAIMS = re.compile(
    r"garanter|riskfri|säker vinst|bevisa[dt]? lönsam|alltid lönsam|"
    r"guarantee|risk[- ]free|proven profitab|always profitable|sure profit",
    re.IGNORECASE,
)
FALSIFICATION_BOUNDS = {
    "min_trades": (10, 5000),
    "min_net_return_pct": (0, 500),
    "max_drawdown_pct": (1, 60),
    "min_positive_window_share": (0.3, 1.0),
}

SCHEMA = {
    "market_problem": "Steg A: vad har observerats (t.ex. falska breakouts i svag trend), med evidens-id",
    "edge_hypothesis": "Steg B: varför en handelsfördel kan finnas (mekanism eller statistisk observation)",
    "edge_basis": "|".join(EDGE_BASES),
    "causality": "|".join(CAUSALITY),
    "causality_note": "skillnaden mellan observerad korrelation och orsak i just detta fall",
    "prior_research": {"supports": ["S1"], "contradicts": ["T2"], "missing": "Steg C: vad som saknas"},
    "rule_rationale": "Steg D: varför just dessa entry-, exit- och riskregler",
    "do_not_use_when": ["Steg E: marknadsläge där fördelen kan försvinna"],
    "falsification": {
        "min_trades": 30,
        "min_net_return_pct": 0,
        "max_drawdown_pct": 20,
        "min_positive_window_share": 0.5,
        "must_beat_buy_and_hold": True,
        "notes": "Steg F: vad som visar att hypotesen inte fungerar",
    },
}


def _text(value: Any, field: str, *, min_len: int = 15, max_len: int = 900) -> str:
    if not isinstance(value, str) or len(" ".join(value.split())) < min_len:
        raise StrategySpecError("thesis_incomplete", f"thesis.{field} is missing or too short")
    text = " ".join(value.split())
    if len(text) > max_len:
        raise StrategySpecError("field_too_long", f"thesis.{field} is longer than {max_len}")
    return text


def _refs(value: Any, field: str, known: dict[str, Any]) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise StrategySpecError("invalid_field", f"{field} must be a list of evidence ids")
    out = []
    for raw in value[:10]:
        ref = str(raw.get("ref") if isinstance(raw, dict) else raw or "").strip().upper()
        if ref not in known:
            raise StrategySpecError("unknown_evidence_ref", f"{field}: {ref or 'empty'} was not retrieved")
        if ref not in out:
            out.append(ref)
    return out


def _number(value: Any, field: str) -> float:
    lo, hi = FALSIFICATION_BOUNDS[field]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StrategySpecError("thesis_incomplete", f"thesis.falsification.{field} must be a number")
    if not lo <= float(value) <= hi:
        raise StrategySpecError("out_of_range", f"thesis.falsification.{field} must be between {lo} and {hi}")
    return round(float(value), 4)


def _norm(text: Any) -> str:
    return " ".join(str(text or "").split())


def check_cited_refs(raw: dict[str, Any], known: dict[str, Any]) -> None:
    """Strict mode: every reference in the evidence lists must exist."""
    for field in ("supporting_evidence", "contradicting_evidence"):
        for entry in raw.get(field) or []:
            ref = str((entry or {}).get("ref") if isinstance(entry, dict) else entry or "").strip().upper()
            if ref not in known:
                raise StrategySpecError("unknown_evidence_ref", f"{field}: {ref or 'empty'} was not retrieved")
            quote = (entry or {}).get("quote") if isinstance(entry, dict) else None
            if quote:
                citations = (known[ref].get("item") or {}).get("citations") or []
                if not any(_norm(quote) and _norm(quote) in _norm(c.get("quote")) for c in citations):
                    raise StrategySpecError("fabricated_quote", f"{field}: the quote is not in {ref}'s stored citation")


def normalize_thesis(
    raw: dict[str, Any],
    *,
    normalized: dict[str, Any],
    context: dict[str, Any],
) -> dict[str, Any]:
    """The validated thesis, the proposal's focus and the resolved
    knowledge references, or StrategySpecError."""
    refs: dict[str, Any] = context["refs"]
    check_cited_refs(raw, refs)
    thesis = raw.get("thesis")
    if not isinstance(thesis, dict):
        raise StrategySpecError("thesis_missing", "a proposal needs a trading thesis (steps A-F)")
    basis = str(thesis.get("edge_basis") or "").strip().lower()
    if basis not in EDGE_BASES:
        raise StrategySpecError("thesis_incomplete", f"thesis.edge_basis must be one of {', '.join(EDGE_BASES)}")
    causality = str(thesis.get("causality") or "").strip().lower()
    if causality not in CAUSALITY:
        raise StrategySpecError("thesis_incomplete", "thesis.causality must be observed_correlation or plausible_mechanism")
    prior = thesis.get("prior_research") if isinstance(thesis.get("prior_research"), dict) else {}
    supports = _refs(prior.get("supports"), "thesis.prior_research.supports", refs)
    contradicts = _refs(prior.get("contradicts"), "thesis.prior_research.contradicts", refs)
    risky = thesis.get("do_not_use_when")
    if not isinstance(risky, list) or not [r for r in risky if isinstance(r, str) and r.strip()]:
        raise StrategySpecError("thesis_incomplete", "thesis.do_not_use_when needs at least one condition (step E)")
    falsification = thesis.get("falsification")
    if not isinstance(falsification, dict):
        raise StrategySpecError("thesis_incomplete", "thesis.falsification is missing (step F)")
    out = {
        "version": THESIS_VERSION,
        "market_problem": _text(thesis.get("market_problem"), "market_problem"),
        "edge_hypothesis": _text(thesis.get("edge_hypothesis"), "edge_hypothesis"),
        "edge_basis": basis,
        "causality": causality,
        "causality_note": _text(thesis.get("causality_note"), "causality_note", min_len=10, max_len=500),
        "prior_research": {
            "supports": supports,
            "contradicts": contradicts,
            "missing": _text(prior.get("missing"), "prior_research.missing", min_len=5, max_len=500),
        },
        "rule_rationale": _text(thesis.get("rule_rationale"), "rule_rationale"),
        "do_not_use_when": [" ".join(r.split())[:200] for r in risky if isinstance(r, str) and r.strip()][:6],
        "falsification": {
            "min_trades": int(_number(falsification.get("min_trades"), "min_trades")),
            "min_net_return_pct": _number(falsification.get("min_net_return_pct"), "min_net_return_pct"),
            "max_drawdown_pct": _number(falsification.get("max_drawdown_pct"), "max_drawdown_pct"),
            "min_positive_window_share": _number(
                falsification.get("min_positive_window_share"), "min_positive_window_share"
            ),
            "must_beat_buy_and_hold": bool(falsification.get("must_beat_buy_and_hold")),
            "notes": " ".join(str(falsification.get("notes") or "").split())[:500],
        },
    }
    prose = [out["market_problem"], out["edge_hypothesis"], out["causality_note"],
             out["prior_research"]["missing"], out["rule_rationale"], *out["do_not_use_when"],
             normalized.get("summary") or "", normalized.get("why") or ""]
    if any(_PROFIT_CLAIMS.search(text) for text in prose):
        raise StrategySpecError("profit_claim", "a hypothesis may not claim proven, guaranteed or risk-free profit")
    claims = unsupported_percent_claims(prose, context.get("numbers") or [])
    if claims:
        raise StrategySpecError("unsupported_numeric_claim", "figures not in the evidence: " + ", ".join(claims[:4]))

    support_refs = list(dict.fromkeys([e["ref"] for e in normalized["supporting_evidence"]] + supports))
    contra_refs = list(dict.fromkeys([e["ref"] for e in normalized["contradicting_evidence"]] + contradicts))
    kinds = {ref.rstrip("0123456789") for ref in support_refs}
    if not kinds & RESEARCH_KINDS:
        raise StrategySpecError(
            "insufficient_research_basis",
            "a strategy needs research support (a test, a source or a learning), not only market statistics",
        )

    def meta(ref: str) -> dict[str, Any]:
        return refs[ref].get("meta") or {}

    if basis == "documented_source_claim" and not any(
        ref.startswith("S") and meta(ref).get("source") in ("book_quote", "figure_analysis", "tested")
        and (refs[ref].get("item") or {}).get("kind") == "source_rule"
        for ref in support_refs
    ):
        raise StrategySpecError("edge_basis_unsupported", "a documented source claim needs a cited, sourced book or figure rule")
    if basis == "observed_test_result" and not any(
        ref.rstrip("0123456789") in TEST_KINDS and meta(ref).get("outcome") == "supported"
        for ref in support_refs
    ):
        raise StrategySpecError("edge_basis_unsupported", "an observed test result needs a cited test that supported the idea")
    if basis == "market_statistic" and not any(ref.startswith("M") for ref in support_refs):
        raise StrategySpecError("edge_basis_unsupported", "a market statistic needs a cited M item")

    focuses = {f["id"]: f for f in context.get("focuses") or []}
    focus = None
    if focuses:
        focus_id = str(raw.get("focus") or "").strip().upper()
        if focus_id not in focuses:
            raise StrategySpecError("focus_missing", f"the proposal must answer one of {', '.join(sorted(focuses))}")
        focus = focuses[focus_id]
        spec = normalized["spec"]
        if focus["symbol"] not in spec["symbols"] or focus["timeframe_minutes"] not in spec["timeframes"]:
            raise StrategySpecError("focus_mismatch", f"{focus_id} is {focus['family']} on {focus['symbol']} {focus['timeframe_minutes']}m")
        from app.services.strategy_lab_knowledge import families_of

        if focus["family"] not in families_of(set(normalized["indicators"])):
            raise StrategySpecError("focus_mismatch", f"the rules do not express the focus family {focus['family']}")
        against = (context.get("contradictions") or {}).get(focus_id) or []
        if against and not set(against) & set(contra_refs):
            raise StrategySpecError(
                "hidden_contradicting_evidence",
                f"{focus_id} has contradicting evidence ({', '.join(against[:4])}) the proposal does not name",
            )

    resolved = []
    for role, group in (("supports", support_refs), ("contradicts", contra_refs)):
        for ref in group:
            row = refs[ref]
            item = row.get("item") or {}
            resolved.append({
                "ref": ref,
                "role": role,
                "kind": row.get("kind"),
                "provenance": row.get("provenance") or {"type": row.get("kind")},
                "verification": item.get("verification") or meta(ref).get("outcome"),
                "evidence_source": meta(ref).get("source"),
                "item": item,
            })
    return {"thesis": out, "focus": focus, "knowledge_refs": resolved}


def evaluate_falsification(
    thesis: dict[str, Any] | None,
    metrics: dict[str, Any],
    *,
    system_min_trades: int,
) -> dict[str, Any]:
    """Criterion F against a finished test. ``insufficient_evidence`` when
    there are too few trades to decide (never "falsified" for that alone),
    ``falsified`` when a criterion fails on enough trades, ``promising``
    when all hold. A promising result is still a historical result, never
    proof."""
    if not thesis or not isinstance(thesis.get("falsification"), dict):
        return {"verdict": "no_thesis", "reasons": ["proposal_has_no_thesis"], "failed": [], "passed": []}
    criteria = thesis["falsification"]
    trades = metrics.get("trades")
    floor = max(int(criteria.get("min_trades") or 0), int(system_min_trades))
    if trades is None or int(trades) < floor:
        return {"verdict": "insufficient_evidence", "reasons": [f"trades {trades} < {floor}"],
                "failed": [], "passed": [], "min_trades_used": floor}
    checks = []
    ret = metrics.get("return_pct")
    checks.append(("min_net_return_pct", ret is not None and ret >= criteria["min_net_return_pct"],
                   f"net return {ret} vs >= {criteria['min_net_return_pct']}"))
    dd = metrics.get("max_drawdown_pct")
    checks.append(("max_drawdown_pct", dd is not None and abs(dd) <= criteria["max_drawdown_pct"],
                   f"max drawdown {dd} vs <= {criteria['max_drawdown_pct']}"))
    share = metrics.get("positive_window_share")
    if share is not None:
        checks.append(("min_positive_window_share", share >= criteria["min_positive_window_share"],
                       f"positive windows {share} vs >= {criteria['min_positive_window_share']}"))
    # Buy and hold on the same walk-forward windows (mean window return).
    if criteria.get("must_beat_buy_and_hold") and metrics.get("beats_buy_and_hold") is not None:
        checks.append(("must_beat_buy_and_hold", bool(metrics["beats_buy_and_hold"]),
                       f"mean window return {metrics.get('mean_window_return_pct')} vs buy-and-hold "
                       f"{metrics.get('buy_hold_mean_window_return_pct')}"))
    failed = [name for name, ok, _ in checks if not ok]
    return {
        "verdict": "falsified" if failed else "promising",
        "reasons": [text for _, ok, text in checks if not ok] or ["all criteria held"],
        "failed": failed,
        "passed": [name for name, ok, _ in checks if ok],
        "min_trades_used": floor,
    }


__all__ = [
    "SCHEMA",
    "THESIS_VERSION",
    "check_cited_refs",
    "evaluate_falsification",
    "normalize_thesis",
]
