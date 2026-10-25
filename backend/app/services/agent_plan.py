"""How a PAPER agent trades, explained from its genome (read-only).

Owner request 2026-10-25: "Just nu vet jag inte ens hur dom agenterna handlar
och hur dom tänker vad dom har för plan." ``explain_genome`` turns the genome
an agent actually runs into a structured plan: what makes it buy, what makes
it sell, how much it risks, which timeframes and whether it pays for AI. Every
item is a code with its values, so the dashboard words it in Swedish and
English (``app/i18n``) and nothing is hand-written per agent: a changed genome
is a changed plan.

It reads the same fields the strategy registry and the PAPER decision path
read (``agent_strategy`` seed genomes, ``research_rule_spec_v1`` rules,
``research_entry_risk``, ``research_exit_policy``, ``futures_risk``,
``two_sided``). Unknown fields are listed as plain parameters rather than
guessed at. Read-only: nothing here changes an agent, a genome or PAPER.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row

AGENT_PLAN_VERSION = "agent-plan-v1"
DECISION_LIMIT = 10

_OPERATOR_SYMBOLS = {"gt": ">", "gte": "≥", "lt": "<", "lte": "≤", "eq": "=", "between": "between"}
# Fields the plan explains; any other scalar is listed under "parameters".
_EXPLAINED = {
    "lineage", "strategy_type", "trading_style", "weights", "timeframe_weights",
    "primary_timeframe", "confirmation_timeframes", "news_entry_filter",
    "higher_timeframe_entry_filter", "entry_threshold", "exit_threshold", "min_confidence",
    "risk_per_trade_pct", "entry_cash_pct", "max_position_pct", "stop_loss_pct",
    "take_profit_rr", "max_drawdown_pct", "cooldown_minutes", "rule_spec",
    "research_entry_risk", "research_exit_policy", "futures_risk", "research_max_hold_minutes",
    "research_history_candles", "research_only", "two_sided", "max_holding_minutes",
    "research_evaluation_interval_minutes",
}


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _pct(value: Any) -> float | None:
    """A genome fraction (0.015) as a percent (1.5)."""
    number = _num(value)
    return None if number is None else round(number * 100, 4)


def _item(code: str, **values: Any) -> dict[str, Any]:
    return {"code": code, "values": {k: v for k, v in values.items() if v is not None}}


def _expression_text(expression: Any) -> str | None:
    """A derived_expression as text: ``ema_20 < ema_50``,
    ``(close_price - nearest_support) / atr_14``."""
    if not isinstance(expression, dict):
        return None
    if "field" in expression:
        return str(expression["field"])
    if "value" in expression and len(expression) == 1:
        return str(expression["value"])
    op = str(expression.get("op") or "")
    args = [_expression_text(a) for a in expression.get("args") or []]
    if len(args) != 2 or None in args:
        return None
    symbol = {"sub": "-", "add": "+", "mul": "×", "div": "/"}.get(op) or _OPERATOR_SYMBOLS.get(op)
    if symbol is None:
        return None
    left, right = args
    if op in ("sub", "add"):
        return f"({left} {symbol} {right})"
    return f"{left} {symbol} {right}"


def _rule_item(rule: dict[str, Any], adapters: dict[str, Any]) -> dict[str, Any]:
    feature = str(rule.get("feature") or "")
    adapter = adapters.get(feature) if isinstance(adapters.get(feature), dict) else None
    expression = _expression_text(adapter.get("expression")) if adapter else None
    operator = str(rule.get("operator") or "")
    value = rule.get("value")
    # A boolean comparison adapter "eq true" reads as the comparison itself.
    if expression and operator == "eq" and value is True:
        return _item("rule", timeframe=rule.get("timeframe_minutes"), text=expression)
    if expression and operator == "eq" and value is False:
        return _item("rule", timeframe=rule.get("timeframe_minutes"), text=f"not ({expression})")
    subject = expression or feature
    if operator == "between" and isinstance(value, list) and len(value) == 2:
        text = f"{subject} {value[0]}–{value[1]}"
    else:
        text = f"{subject} {_OPERATOR_SYMBOLS.get(operator, operator)} {value}"
    return _item("rule", timeframe=rule.get("timeframe_minutes"), text=text)


def _weighted_plan(genome: dict[str, Any]) -> dict[str, Any]:
    weights = genome.get("weights") if isinstance(genome.get("weights"), dict) else {}
    entry = [
        _item(
            "score_threshold",
            threshold=_num(genome.get("entry_threshold")),
            min_confidence=_num(genome.get("min_confidence")),
        ),
        _item("weights", **{k: _num(v) for k, v in sorted(weights.items())}),
    ]
    htf = genome.get("higher_timeframe_entry_filter")
    for rule in (htf.get("rules") if isinstance(htf, dict) else None) or []:
        if isinstance(rule, dict):
            entry.append(_item(
                "higher_timeframe_bias",
                timeframe=rule.get("timeframe_minutes"),
                biases=list(rule.get("allowed_biases") or []),
            ))
    news = genome.get("news_entry_filter")
    if isinstance(news, dict) and news.get("veto_below") is not None:
        entry.append(_item("news_veto", below=_num(news.get("veto_below"))))
    exits = [
        _item("exit_score", threshold=_num(genome.get("exit_threshold"))),
        _item("stop_pct", pct=_pct(genome.get("stop_loss_pct"))),
        _item("take_profit_rr", rr=_num(genome.get("take_profit_rr"))),
    ]
    uses_ai = any((_num(weights.get(k)) or 0) > 0 for k in ("news", "macro", "chief"))
    return {
        "kind": "weighted_signal",
        "direction": "long",
        "market": "spot",
        "uses_ai": uses_ai,
        "timeframes": {
            "primary": genome.get("primary_timeframe"),
            "confirmation": list(genome.get("confirmation_timeframes") or []),
        },
        "entry_logic": "all",
        "entry": entry,
        "exit": exits,
    }


def _rule_spec_plan(genome: dict[str, Any]) -> dict[str, Any]:
    spec = genome.get("rule_spec") if isinstance(genome.get("rule_spec"), dict) else {}
    adapters = spec.get("feature_adapters") if isinstance(spec.get("feature_adapters"), dict) else {}
    entry = [_rule_item(r, adapters) for r in spec.get("entry_rules") or [] if isinstance(r, dict)]
    exits: list[dict[str, Any]] = []
    exit_rules = [_rule_item(r, adapters) for r in spec.get("exit_rules") or [] if isinstance(r, dict)]
    if exit_rules:
        exits.append(_item("exit_rules", logic=spec.get("exit_logic") or "any"))
        exits += exit_rules
    entry_risk = genome.get("research_entry_risk")
    if isinstance(entry_risk, dict):
        exits.append(_item(
            "atr_stop",
            multiple=_num(entry_risk.get("atr_multiple")),
            timeframe=entry_risk.get("atr_timeframe_minutes"),
        ))
        if entry_risk.get("take_profit_rr") is not None:
            exits.append(_item("take_profit_rr", rr=_num(entry_risk.get("take_profit_rr"))))
    elif genome.get("stop_loss_pct") is not None and not isinstance(genome.get("futures_risk"), dict):
        exits.append(_item("stop_pct", pct=_pct(genome.get("stop_loss_pct"))))
    exit_policy = genome.get("research_exit_policy")
    if isinstance(exit_policy, dict):
        trail = exit_policy.get("atr_trail")
        if isinstance(trail, dict):
            exits.append(_item("atr_trail", multiple=_num(trail.get("atr_multiple")),
                               activation_r=_num(trail.get("activation_r"))))
        if isinstance(exit_policy.get("breakeven"), dict):
            exits.append(_item("breakeven", trigger_r=_num(exit_policy["breakeven"].get("trigger_r")),
                               offset_r=_num(exit_policy["breakeven"].get("offset_r"))))
        if isinstance(exit_policy.get("partial_exit"), dict):
            exits.append(_item("partial_exit", at_r=_num(exit_policy["partial_exit"].get("trigger_r")),
                               fraction_pct=_pct(exit_policy["partial_exit"].get("fraction"))))
    futures = genome.get("futures_risk")
    if isinstance(futures, dict):
        stop = futures.get("stop") if isinstance(futures.get("stop"), dict) else {}
        if stop.get("type") == "swing":
            exits.append(_item(
                "swing_stop",
                lookback=stop.get("lookback_bars"), buffer_atr=_num(stop.get("buffer_atr")),
                min_atr=_num(stop.get("min_atr")), max_atr=_num(stop.get("max_atr")),
                capped=stop.get("over_max") == "cap",
            ))
        elif stop:
            exits.append(_item("atr_stop", multiple=_num(stop.get("atr_multiple"))))
        partial = futures.get("partial_exit")
        if isinstance(partial, dict):
            exits.append(_item("partial_exit", at_r=_num(partial.get("at_r")),
                               fraction_pct=_pct(partial.get("fraction"))))
        if futures.get("lock_r") is not None:
            exits.append(_item("lock_profit", r=_num(futures.get("lock_r"))))
        trail = futures.get("trail")
        if isinstance(trail, dict):
            exits.append(_item("atr_trail", multiple=_num(trail.get("atr_multiple")),
                               activation_r=_num(trail.get("activation_r"))))
        if futures.get("exit_confirm_bars"):
            exits.append(_item("exit_confirm", bars=futures.get("exit_confirm_bars")))
    timeframes = sorted({
        int(r["timeframe_minutes"]) for r in (spec.get("entry_rules") or []) + (spec.get("exit_rules") or [])
        if isinstance(r, dict) and isinstance(r.get("timeframe_minutes"), int)
    })
    direction = str(spec.get("direction") or "long")
    return {
        "kind": "rule_spec",
        "direction": direction,
        "market": "futures" if isinstance(futures, dict) or direction == "short" else "spot",
        "uses_ai": False,
        "timeframes": {"primary": timeframes[0] if timeframes else None, "confirmation": timeframes[1:]},
        "entry_logic": spec.get("entry_logic") or "all",
        "entry": entry,
        "exit": exits,
    }


def _risk(genome: dict[str, Any]) -> list[dict[str, Any]]:
    futures = genome.get("futures_risk") if isinstance(genome.get("futures_risk"), dict) else {}
    risk_pct = genome.get("risk_per_trade_pct")
    items = [
        # The futures policy states its risk in percent, the genome in a fraction.
        _item("risk_per_trade", pct=_num(futures.get("risk_per_trade_pct")) if futures.get("risk_per_trade_pct")
              is not None else _pct(risk_pct)),
        _item("max_position", pct=_pct(genome.get("max_position_pct"))),
        _item("entry_cash", pct=_pct(genome.get("entry_cash_pct"))),
        _item("max_drawdown", pct=_pct(genome.get("max_drawdown_pct"))),
        _item("cooldown", minutes=genome.get("cooldown_minutes")),
        _item("max_hold", minutes=genome.get("research_max_hold_minutes") or genome.get("max_holding_minutes")),
    ]
    return [i for i in items if i["values"]]


def explain_genome(genome: Any) -> dict[str, Any]:
    """The plan of one genome; ``kind`` unknown when nothing is recognised."""
    if not isinstance(genome, dict):
        return {"version": AGENT_PLAN_VERSION, "kind": "unknown", "entry": [], "exit": [], "risk": [],
                "parameters": {}}
    strategy_type = str(genome.get("strategy_type") or "weighted_signal_v1")
    if isinstance(genome.get("two_sided"), dict):
        sides = genome["two_sided"]
        plan: dict[str, Any] = {
            "kind": "two_sided",
            "direction": "both",
            "market": "futures",
            "uses_ai": False,
            "sides": {side: explain_genome(sides.get(side)) for side in ("long", "short") if isinstance(sides.get(side), dict)},
            "entry": [], "exit": [],
        }
    elif strategy_type == "research_rule_spec_v1":
        plan = _rule_spec_plan(genome)
    elif strategy_type == "weighted_signal_v1":
        plan = _weighted_plan(genome)
    else:
        plan = {"kind": "other", "entry": [], "exit": [], "uses_ai": None}
    # Anything the plan does not explain is shown as it is, never guessed at.
    parameters = {
        k: v for k, v in sorted(genome.items())
        if k not in _EXPLAINED and isinstance(v, (str, int, float, bool))
    }
    return {
        "version": AGENT_PLAN_VERSION,
        "strategy_type": strategy_type,
        "lineage": genome.get("lineage"),
        "trading_style": genome.get("trading_style"),
        **plan,
        "risk": _risk(genome),
        "parameters": parameters,
    }


def explain_decision(snapshot: Any, *, adapters: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Why one stored decision came out as it did, from its own snapshot.

    Research rules (``strategy_registry`` stores every rule's result): each
    entry rule with the value it saw and whether it held, and the exit rules
    that fired. AI-weighted genomes: the score against the entry threshold,
    the component values and every filter or veto that blocked. None when the
    snapshot says neither (older or other decisions)."""
    if not isinstance(snapshot, dict):
        return None
    adapters = adapters or {}

    def rule(item: dict[str, Any]) -> dict[str, Any]:
        rendered = _rule_item(
            {"feature": item.get("feature"), "operator": item.get("operator"),
             "value": item.get("expected"), "timeframe_minutes": item.get("timeframe_minutes")},
            adapters,
        )["values"]
        actual = item.get("actual")
        return {"text": rendered.get("text"), "timeframe": rendered.get("timeframe"),
                "actual": actual if isinstance(actual, (bool, int, float, str)) or actual is None else str(actual),
                "passed": bool(item.get("passed"))}

    entry = snapshot.get("entry_rules")
    if isinstance(entry, list) and entry and all(isinstance(i, dict) and "passed" in i for i in entry):
        exits = [i for i in snapshot.get("exit_rules") or [] if isinstance(i, dict) and i.get("passed")]
        return {"kind": "rules", "entry": [rule(i) for i in entry], "exit_triggered": [rule(i) for i in exits]}

    if "entry_threshold" in snapshot and "decision_engine" in snapshot:
        checks: list[dict[str, Any]] = []
        for key in ("higher_timeframe_entry_filter", "primary_timeframe_entry_filter"):
            gate = snapshot.get(key)
            if isinstance(gate, dict) and gate.get("enabled") and not gate.get("passed"):
                checks.append(_item(key, reason=gate.get("reason")))
        if snapshot.get("news_veto_applied"):
            checks.append(_item("news_veto_applied"))
        if snapshot.get("required_component_veto_applied"):
            gate = snapshot.get("required_component_gate") or {}
            checks.append(_item("required_component_veto",
                                missing=", ".join(gate.get("missing_required_components") or []) or gate.get("reason")))
        if snapshot.get("critic_veto_applied") or snapshot.get("critic_block_entry"):
            checks.append(_item("critic_block"))
        return {
            "kind": "score",
            "threshold": _num(snapshot.get("entry_threshold")),
            "exit_threshold": _num(snapshot.get("exit_threshold")),
            "components": {k: _num(snapshot.get(k)) for k in ("quant", "news", "macro") if _num(snapshot.get(k)) is not None},
            "blocked_by": checks,
        }
    return None


class AgentPlanRepositoryError(RuntimeError):
    pass


class PostgresAgentPlanRepository:
    """Read-only: one agent's genome and its latest decisions."""

    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for the agent plan")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(self.database_url, row_factory=dict_row)
        try:
            yield conn
        finally:
            await conn.close()

    async def agent_plan(self, *, agent_id: UUID, decision_limit: int = DECISION_LIMIT) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select a.id, a.agent_number, a.full_name, a.lineage, a.status,
                               a.execution_mode, a.execution_role, a.strategy_version_id,
                               a.trading_style, a.max_holding_minutes, a.genome,
                               sv.lineage as strategy_lineage, sv.version as strategy_version,
                               c.strategy_number, c.full_name as strategy_full_name,
                               c.title as strategy_title,
                               osa.operator as assigned_by, osa.created_at as assigned_at
                          from public.agents a
                          left join public.strategy_versions sv on sv.id = a.strategy_version_id
                          left join public.strategy_candidates c on c.id = sv.source_candidate_id
                          left join public.operator_strategy_assignments osa
                            on osa.agent_id = a.id and osa.status = 'active'
                         where a.id = %s
                        """,
                        (agent_id,),
                    )
                    agent = await cur.fetchone()
                    if agent is None:
                        return None
                    await cur.execute(
                        """
                        select d.created_at, d.symbol, d.action::text as action, d.confidence,
                               d.strategy_score, d.rationale_summary, d.strategy_snapshot,
                               r.approved as risk_approved, r.reason as risk_reason,
                               r.approved_notional_usd as risk_notional_usd
                          from public.agent_decisions d
                          -- What Risk Guard did with the decision (none for
                          -- a HOLD that never reached it).
                          left join lateral (
                            select approved, reason, approved_notional_usd
                              from public.risk_evaluations
                             where decision_id = d.id
                             order by id desc
                             limit 1
                          ) r on true
                         where d.agent_id = %s
                         order by d.created_at desc
                         limit %s
                        """,
                        (agent_id, decision_limit),
                    )
                    decisions = await cur.fetchall()
        except Exception as exc:  # noqa: BLE001 - surfaced as 503 by the API
            raise AgentPlanRepositoryError(str(exc)) from exc
        return {"agent": dict(agent), "decisions": [dict(d) for d in decisions]}


def agent_plan_view(row: dict[str, Any]) -> dict[str, Any]:
    """The API shape: the agent, its explained plan and latest decisions."""
    agent = row["agent"]
    plan = explain_genome(agent.get("genome"))
    # A seed genome has no hold limit of its own; PAPER uses the agent's.
    if agent.get("max_holding_minutes") and not any(i["code"] == "max_hold" for i in plan["risk"]):
        plan["risk"].append(_item("max_hold", minutes=agent["max_holding_minutes"]))
    genome = agent.get("genome") if isinstance(agent.get("genome"), dict) else {}
    rule_spec = genome.get("rule_spec") if isinstance(genome.get("rule_spec"), dict) else {}
    adapters = rule_spec.get("feature_adapters") if isinstance(rule_spec.get("feature_adapters"), dict) else {}
    # Which strategy the agent runs: the frozen version's source candidate
    # (operator or Champion), else its own seed family.
    strategy = {
        "number": agent.get("strategy_number"),
        "full_name": agent.get("strategy_full_name"),
        "title": agent.get("strategy_title"),
        "lineage": agent.get("strategy_lineage") or genome.get("lineage") or agent.get("lineage"),
        "version": agent.get("strategy_version"),
        "assigned_by": agent.get("assigned_by"),
        "assigned_at": agent["assigned_at"].isoformat() if hasattr(agent.get("assigned_at"), "isoformat")
        else agent.get("assigned_at"),
    }
    return {
        "agent": {
            "id": str(agent["id"]),
            "agent_number": agent.get("agent_number"),
            "full_name": agent.get("full_name"),
            "lineage": agent.get("lineage"),
            "status": agent.get("status"),
            "execution_mode": agent.get("execution_mode"),
            "execution_role": agent.get("execution_role") or "evolution",
            "strategy_version_id": str(agent["strategy_version_id"]) if agent.get("strategy_version_id") else None,
        },
        "strategy": strategy,
        "plan": plan,
        "decisions": [
            {
                "created_at": d["created_at"].isoformat() if hasattr(d.get("created_at"), "isoformat") else d.get("created_at"),
                "symbol": d.get("symbol"),
                "action": d.get("action"),
                "confidence": _num(d.get("confidence")),
                "score": _num(d.get("strategy_score")),
                "rationale": d.get("rationale_summary"),
                "why": explain_decision(d.get("strategy_snapshot"), adapters=adapters),
                # Risk Guard's outcome: a signal is not a trade.
                "risk": None if d.get("risk_approved") is None else {
                    "approved": bool(d["risk_approved"]),
                    "reason": d.get("risk_reason"),
                    "notional_usd": _num(d.get("risk_notional_usd")),
                },
            }
            for d in row.get("decisions") or []
        ],
    }


__all__ = [
    "AGENT_PLAN_VERSION",
    "AgentPlanRepositoryError",
    "PostgresAgentPlanRepository",
    "agent_plan_view",
    "explain_decision",
    "explain_genome",
]
