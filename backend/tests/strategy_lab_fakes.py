"""In-memory doubles for the Strategy Lab repository (same transition
semantics as PostgresStrategyLabRepository)."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from app.services.strategy_lab_spec import normalize_proposal

UNIVERSE = {"BTC/USD": [1, 5, 15, 60, 240], "ETH/USD": [5, 60]}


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
        "complexity": "low",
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
               "evidence": evidence, "status": "draft", "full_name": "Ada Lind", "strategy_number": 41}
        self.rows[candidate_id] = row
        return dict(row), True
