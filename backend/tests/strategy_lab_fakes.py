"""In-memory doubles for the Strategy Lab repository (same transition
semantics as PostgresStrategyLabRepository)."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from app.services.strategy_lab_spec import normalize_proposal

UNIVERSE = {"BTC/USD": [1, 5, 15, 60, 240], "ETH/USD": [5, 60]}


def raw_thesis(**changes):
    thesis = {
        "market_problem": "Trendföljande köp över EMA200 gav förluster i svag trend (R1).",
        "edge_hypothesis": "Momentum bekräftat av RSI kan filtrera bort svaga trender.",
        "edge_basis": "mechanism_hypothesis",
        "causality": "plausible_mechanism",
        "causality_note": "Ett samband i historiken, ingen bevisad orsak.",
        "prior_research": {"supports": ["R1"], "contradicts": ["R1"], "missing": "Test på fler perioder."},
        "rule_rationale": "EMA200 ger trenden, RSI-bandet kräver momentum, ATR-stopp begränsar förlusten.",
        "do_not_use_when": ["sidledes marknad utan trend"],
        "falsification": {"min_trades": 30, "min_net_return_pct": 0, "max_drawdown_pct": 20,
                          "min_positive_window_share": 0.5, "must_beat_buy_and_hold": True,
                          "notes": "Förlust efter avgifter eller för få trades motbevisar idén."},
    }
    thesis.update(changes)
    return thesis


def raw_proposal(**changes):
    raw = {
        "name": "EMA200 + RSI + ATR Momentum",
        "summary": "Köper bara över EMA200 när RSI bekräftar momentum. Otestad hypotes.",
        "why": "R1 visar att breakouts förlorar i svag trend.",
        "symbols": ["BTC/USD", "ETH/USD"],
        "timeframes": [5],
        "entry_rules": [
            {"feature": "close_price", "operator": "gt", "compare_to": "ema_200"},
            {"feature": "rsi_14", "operator": "between", "value": [55, 70]},
        ],
        "exit_rules": [{"feature": "rsi_14", "operator": "lt", "value": 45}],
        "risk": {"stop": {"type": "atr", "atr_multiple": 2}, "take_profit_rr": 2, "max_hold_hours": 48},
        "market_conditions": {"intended": ["stark trend"], "risky": ["sidledes"]},
        "supporting_evidence": [{"ref": "R1", "note": "breakouts förlorade"}],
        "contradicting_evidence": [{"ref": "R1", "note": "trendtestet förlorade"}],
        "complexity": "low",
        "focus": "F1",
        "thesis": raw_thesis(),
    }
    raw.update(changes)
    return raw


def stored_proposal(**changes):
    normalized = normalize_proposal(raw_proposal(**changes), universe=UNIVERSE, evidence_refs={"R1"})
    now = datetime.now(timezone.utc)
    return {
        "id": uuid4(),
        "discovery_run_id": None,
        "status": "proposed",
        "spec_fingerprint": normalized["spec_fingerprint"],
        "logic_fingerprint": normalized["logic_fingerprint"],
        "spec_version": normalized["spec"]["version"],
        "spec": normalized["spec"],
        "name": normalized["name"],
        "summary": normalized["summary"],
        "why": normalized["why"],
        "risk_management": None,
        "symbols": normalized["spec"]["symbols"],
        "timeframes": normalized["spec"]["timeframes"],
        "indicators": normalized["indicators"],
        "market_conditions": normalized["market_conditions"],
        "supporting_evidence": normalized["supporting_evidence"],
        "contradicting_evidence": [],
        "similar_to": [],
        "revisit": None,
        "duplicate_of": None,
        "complexity": "low",
        "required_capabilities": normalized["spec"]["new_capabilities"],
        "capability_analysis": None,
        "estimated_code_cost_usd": None,
        "evidence_fingerprint": "e" * 64,
        "provider": "deepseek",
        "model": "deepseek-flash",
        "version": 1,
        "priority": 0,
        "decided_at": None,
        "decided_by": None,
        "decided_by_email": None,
        "decision_reason": None,
        "build_attempts": 0,
        "build_started_at": None,
        "build_finished_at": None,
        "build_error": None,
        "build": None,
        "code_decided_at": None,
        "code_decided_by": None,
        "created_at": now,
        "updated_at": now,
    }


class FakeLabRepository:
    def __init__(self, proposals=None):
        self.rows = {p["id"]: p for p in proposals or []}
        self.events_log = []
        self.runs = []
        self.cost_today = Decimal("0")

    async def get(self, *, proposal_id):
        row = self.rows.get(proposal_id)
        return deepcopy(row) if row else None

    async def list(self, *, statuses=None, limit=200):
        rows = [deepcopy(r) for r in self.rows.values() if not statuses or r["status"] in statuses]
        return rows[:limit]

    async def count_open(self):
        return sum(1 for r in self.rows.values() if r["status"] == "proposed")

    async def events(self, *, proposal_id):
        return [e for e in self.events_log if e["proposal_id"] == proposal_id]

    async def transition(self, *, proposal_id, from_statuses, to_status, event_type, actor,
                         actor_user_id=None, detail=None, fields=None, increment_attempts=False,
                         stale_building_after=None):
        row = self.rows.get(proposal_id)
        if row is None or row["status"] not in from_statuses:
            return None
        if (stale_building_after is not None and row["status"] == "building"
                and row["build_started_at"] > datetime.now(timezone.utc) - stale_building_after):
            return None
        previous = row["status"]
        row["status"] = to_status
        row.update(fields or {})
        if increment_attempts:
            row["build_attempts"] += 1
        self.events_log.append({"proposal_id": proposal_id, "event_type": event_type,
                                "from_status": previous, "to_status": to_status, "actor": actor,
                                "detail": detail or {}, "created_at": datetime.now(timezone.utc)})
        return deepcopy(row)

    async def insert_proposal(self, *, proposal):
        if any(r["spec_fingerprint"] == proposal["spec_fingerprint"] for r in self.rows.values()):
            return None
        row = {**stored_proposal(), **proposal, "id": uuid4()}
        self.rows[row["id"]] = row
        return deepcopy(row)

    async def builds_to_resume(self):
        stale = datetime.now(timezone.utc) - timedelta(minutes=15)
        return [deepcopy(r) for r in self.rows.values()
                if r["status"] == "approved" or (r["status"] == "building" and r["build_started_at"] < stale)]

    async def existing_rule_sets(self, *, limit=500):
        return []

    # discovery runs
    async def start_run(self, *, trigger):
        if any(r["status"] == "running" for r in self.runs):
            return None
        run = {"id": uuid4(), "trigger": trigger, "status": "running",
               "started_at": datetime.now(timezone.utc), "evidence_fingerprint": None}
        self.runs.append(run)
        return dict(run)

    async def finish_run(self, *, run_id, status, **fields):
        run = next(r for r in self.runs if r["id"] == run_id)
        run.update(status=status, **fields)
        held = Decimal(str(run.get("reserved_cost_usd", 0)))
        run["unsettled_cost_usd"] = Decimal(str(run.get("unsettled_cost_usd", 0))) + held
        run["reserved_cost_usd"] = Decimal("0")
        return dict(run)

    async def last_completed_run(self):
        done = [r for r in self.runs if r["status"] == "completed"]
        return dict(done[-1]) if done else None

    async def last_runs(self, *, limit=5):
        return list(reversed(self.runs))[:limit]

    async def ai_cost_today(self, *, purpose_prefix):
        return self.cost_today

    def _held(self):
        return sum(
            (Decimal(str(r.get("reserved_cost_usd", 0))) + Decimal(str(r.get("unsettled_cost_usd", 0)))
             for r in self.runs),
            Decimal("0"),
        )

    async def ai_budget_used_today(self, *, purpose_prefix):
        return self.cost_today + self._held()

    async def reserve_ai_budget(self, *, run_id, amount, limit, purpose_prefix):
        used = self.cost_today + self._held()
        if used + Decimal(str(amount)) > Decimal(str(limit)):
            return {"reserved": False, "used": used, "remaining": Decimal(str(limit)) - used}
        run = next(r for r in self.runs if r["id"] == run_id)
        run["reserved_cost_usd"] = Decimal(str(run.get("reserved_cost_usd", 0))) + Decimal(str(amount))
        self.reservations = getattr(self, "reservations", 0) + 1
        return {"reserved": True, "used": used, "remaining": Decimal(str(limit)) - used}

    async def settle_ai_reservation(self, *, run_id, amount, unsettled):
        run = next(r for r in self.runs if r["id"] == run_id)
        held = Decimal(str(run.get("reserved_cost_usd", 0)))
        released = min(held, Decimal(str(amount)))
        run["reserved_cost_usd"] = held - released
        if unsettled:
            run["unsettled_cost_usd"] = Decimal(str(run.get("unsettled_cost_usd", 0))) + released


class FakeCandidateRepository:
    def __init__(self):
        self.rows = {}
        self.calls = 0

    async def create_manual_research_candidate(self, *, candidate_id, design_fingerprint, title,
                                               strategy_type, lineage, hypothesis, evidence, genome):
        self.calls += 1
        for row in self.rows.values():
            if row["evidence"]["manual_design_fingerprint"] == design_fingerprint:
                return dict(row), False
        row = {"id": candidate_id, "title": title, "lineage": lineage, "genome": genome,
               "evidence": evidence, "status": "draft", "full_name": "Ada Lind", "strategy_number": 41,
               "origin_type": "manual", "strategy_type": strategy_type}
        self.rows[candidate_id] = row
        return dict(row), True

    async def get_candidate(self, *, candidate_id):
        row = self.rows.get(candidate_id) or self.rows.get(str(candidate_id))
        return dict(row) if row else None


# ---- knowledge-driven chain (migration 100) ------------------------------

R1_ROW = {"key": "R:e1", "kind": "R",
          "item": {"strategy": "EMA trend v2", "symbol": "BTC/USD", "return_pct": -4.21},
          "meta": {"symbols": ["BTC/USD"], "timeframes": [5], "families": ["trend"],
                   "outcome": "not_supported", "source": "tested"},
          "provenance": {"type": "research_experiment", "research_experiment_id": "e1"}}


def thesis_context(refs=None, focuses=None, contradictions=None, numbers=None):
    return {"refs": refs or {"R1": R1_ROW}, "focuses": focuses or [],
            "contradictions": contradictions or {}, "numbers": numbers or [4.21]}


def thesis_proposal(**changes):
    """A stored proposal that carries a validated thesis (autopilot-eligible)."""
    normalized = normalize_proposal(raw_proposal(**changes), universe=UNIVERSE, evidence_refs={"R1"},
                                    thesis_context=thesis_context())
    row = stored_proposal(**changes)
    row.update(thesis=normalized["thesis"], focus=normalized["focus"],
               knowledge_refs=normalized["knowledge_refs"], autopilot_eligible=True,
               approval_mode="operator")
    return row


class ChainLabRepository(FakeLabRepository):
    """FakeLabRepository plus learnings, audit events and autopilot queries."""

    def __init__(self, proposals=None):
        super().__init__(proposals)
        self.learning_rows = []
        self.regimes = {}

    async def learning_keys(self):
        from app.services.strategy_lab_learning import LEARNING_VERSION

        return {(r["queue_entry_id"], r["result_fingerprint"]) for r in self.learning_rows
                if r["learning_version"] == LEARNING_VERSION}

    async def insert_learning(self, *, learning):
        key = (learning["queue_entry_id"], learning["result_fingerprint"], learning["learning_version"])
        if any((r["queue_entry_id"], r["result_fingerprint"], r["learning_version"]) == key
               for r in self.learning_rows):
            return None
        row = {**deepcopy(learning), "id": uuid4(), "created_at": datetime.now(timezone.utc)}
        self.learning_rows.append(row)
        return deepcopy(row)

    async def learnings(self, *, proposal_ids=None, limit=500):
        rows = [r for r in self.learning_rows
                if proposal_ids is None or str(r["proposal_id"]) in {str(p) for p in proposal_ids}]
        return deepcopy(sorted(rows, key=lambda r: r["created_at"], reverse=True)[:limit])

    async def regime_results(self, *, experiment_ids):
        return [r for i in experiment_ids for r in self.regimes.get(i, [])]

    async def autopilot_candidates(self, *, limit):
        rows = [r for r in self.rows.values()
                if r["status"] == "proposed" and r.get("autopilot_eligible") and r.get("thesis")]
        return deepcopy(sorted(rows, key=lambda r: (-r["priority"], r["created_at"]))[:limit])

    async def record_event(self, *, proposal_id, event_type, actor, detail):
        key = proposal_id if proposal_id in self.rows else next(
            (k for k in self.rows if str(k) == str(proposal_id)), None)
        if key is None:
            return
        status = self.rows[key]["status"]
        self.events_log.append({"proposal_id": key, "event_type": event_type, "from_status": status,
                                "to_status": status, "actor": actor, "detail": detail,
                                "created_at": datetime.now(timezone.utc)})

    async def events_of_type(self, *, event_type):
        return [dict(e) for e in self.events_log if e["event_type"] == event_type]

    async def runs_by_ids(self, *, run_ids):
        return {str(r["id"]): dict(r) for r in self.runs if str(r["id"]) in {str(x) for x in run_ids}}
