"""Strategy Lab proposals: lifecycle, approval and the automatic builder.

A proposal (``strategy_lab_proposals``, migration 095) is a hypothesis the
discovery (``strategy_lab_discovery``) stored after strict validation. Its
lifecycle:

    proposed --approve--> approved --build--> building --> ready_for_test
       |                                         |--> build_failed (retry)
       |                                         |--> awaiting_code_approval
       |                                         |        |--approve code--> code_work_approved
       |                                         |        |                    (retry build after the code ships)
       |                                         |--> needs_capability (analysis unavailable; retry)
       +--reject--> rejected      (also from build_failed and the capability states)
    duplicate: stored only for traceability, never buildable.

Every transition is one conditional UPDATE (``where status = any(...)``)
plus an append-only event in the same transaction, so a double click, two
API workers or a restarted robot can never build a proposal twice or skip a
state. The builder is idempotent on top of that: candidate ids are
deterministic (``strategy_lab_spec.compile_candidates``) and the candidate
repository returns the existing row for a known design fingerprint.

Approval only builds: it creates frozen research candidates and registers
them for the Research Hub. It never starts a test, a backtest, a deploy or
a code change, and grants no PAPER, Risk Guard, promotion or LIVE
authority. A missing capability stops the build at the Capability Center
(``research_feature_gaps`` / ``research_capability_gap_events`` through the
existing feature builder and gap classifier) with a copyable prompt for the
operator; approving that code work only records the decision.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, AsyncIterator, Awaitable, Callable
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.strategy_lab_paper_capabilities import tempos_of
from app.services.strategy_lab_spec import (
    SPEC_VERSION,
    StrategySpecError,
    check_genome,
    compile_candidates,
    timeframe_label,
)

BUILDER_VERSION = "strategy-lab-builder-v1"

STATUSES = (
    "proposed", "approved", "building", "ready_for_test", "rejected",
    "duplicate", "build_failed", "needs_capability",
    "awaiting_code_approval", "code_work_approved",
)
APPROVABLE = ("proposed",)
REJECTABLE = ("proposed", "build_failed", "needs_capability", "awaiting_code_approval")
BUILD_FROM = ("approved", "build_failed", "needs_capability", "code_work_approved")
CODE_APPROVABLE = ("awaiting_code_approval",)
# A build that has been "building" this long was interrupted (API or robot
# restart); the robot resumes it.
STALE_BUILD = timedelta(minutes=15)

# Rough Claude Code effort per missing capability, in tokens, by the
# Capability Center gap code; priced with the advisor role's Anthropic
# rates (app.ai.catalog). An estimate for the operator's decision, not a
# quote.
_CODE_EFFORT_TOKENS: dict[str, tuple[int, int]] = {
    "SOURCE_PARAMETER_MISSING": (300_000, 40_000),
    "RESOLVER_MAPPING_FAILURE": (300_000, 40_000),
    "REGISTRY_DISCOVERY_FAILURE": (300_000, 40_000),
    "CAPABILITY_METADATA_STALE": (300_000, 40_000),
    "RESOLVED": (300_000, 40_000),
    "CAPABILITY_MISSING": (1_000_000, 120_000),
    "PATTERN_DEFINITION_MISSING": (2_500_000, 300_000),
}


class StrategyLabError(RuntimeError):
    pass


class StrategyLabConflict(StrategyLabError):
    """The proposal is not in a state that allows the request."""


def approver_allowed(user: dict[str, Any], approver_emails: list[str]) -> bool:
    """Only the configured operators may decide (``STRATEGY_LAB_APPROVER_EMAILS``).
    Fail closed: an empty list allows no one."""
    email = str(user.get("email") or "").strip().lower()
    return bool(email) and email in {e.strip().lower() for e in approver_emails if e.strip()}


def estimate_code_cost_usd(gap_codes: list[str]) -> Decimal:
    from app.ai.catalog import estimate_cost_usd, get_model_spec

    spec = get_model_spec("advisor")
    total = Decimal("0")
    for code in gap_codes or ["CAPABILITY_MISSING"]:
        tokens_in, tokens_out = _CODE_EFFORT_TOKENS.get(code, _CODE_EFFORT_TOKENS["CAPABILITY_MISSING"])
        total += estimate_cost_usd(spec=spec, input_tokens=tokens_in, output_tokens=tokens_out)
    return total.quantize(Decimal("0.01"))


def code_prompt(proposal: dict[str, Any], analysis: list[dict[str, Any]]) -> str:
    """A complete, copyable prompt for Claude Code (or ChatGPT) to build the
    missing capabilities. Nothing runs it; the operator decides."""
    capabilities = {c["name"]: c for c in (proposal.get("spec") or {}).get("new_capabilities") or []}
    lines = [
        "Uppdrag: lägg till en saknad forskningsfunktion i TradingCenter "
        "(repo andre84o/tradingcenter) så att en godkänd Strategy Lab-strategi kan byggas.",
        "",
        f"Strategi: {proposal['name']} (Strategy Lab-förslag {proposal['id']})",
        f"Symboler: {', '.join(proposal.get('symbols') or [])}; tidsramar: "
        + ", ".join(timeframe_label(int(t)) for t in proposal.get("timeframes") or []),
        "",
        "Saknade funktioner (Capability Center-analys):",
    ]
    for item in analysis:
        cap = capabilities.get(item["feature"], {})
        lines.append(
            f"- {item['feature']}: {cap.get('description') or 'ingen beskrivning'}"
            f" (gap_code {item.get('gap_code') or 'okänd'}, status {item.get('status') or 'okänd'})"
        )
        if cap.get("why"):
            lines.append(f"  Varför: {cap['why']}")
    lines += [
        "",
        "Krav:",
        "- Läs AGENTS.md, README.md och docs/architecture.md först; bygg vidare på befintlig kod.",
        "- Beräkna funktionen deterministiskt i Quant-snapshoten (app/services/quant.py, "
        "price_action.py eller market_structure.py) på stängda ljus, utan framtida data.",
        "- Lägg till den i research_rules.SUPPORTED_FEATURES och i Strategy Labs katalog "
        "(app/services/strategy_lab_spec.py) med typ, gränser och uppvärmning.",
        "- Tester: små deterministiska dataset, inklusive ett test att värdet inte ändras "
        "när senare ljus läggs till (ingen look-ahead).",
        "- Endast research: ändra inte PAPER, LIVE, Risk Guard eller tradingtrösklar.",
        "- Uppdatera dokumentationen i samma commit (AGENTS.md, 'Documentation is part of the change').",
        "- Öppna en PR mot main; merga eller deploya inte utan operatörens godkännande.",
        "",
        "När ändringen är mergad och deployad: tryck \"Bygg igen\" på förslaget i Strategy Lab.",
    ]
    return "\n".join(lines)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class PostgresStrategyLabRepository:
    """Proposals, discovery runs and the audit trail (migration 095)."""

    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for Strategy Lab proposals")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(self.database_url, row_factory=dict_row)
        try:
            yield conn
        finally:
            await conn.close()

    # ---- discovery runs -------------------------------------------------

    async def start_run(self, *, trigger: str, stale_after: timedelta = timedelta(hours=2)) -> dict[str, Any] | None:
        """A new running run, or None while another one runs (one at a time)."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("select pg_advisory_xact_lock(hashtextextended('strategy_lab_discovery', 0))")
                await cur.execute(
                    """
                    update public.strategy_lab_discovery_runs
                       set status = 'failed', finished_at = now(),
                           error = 'interrupted (stale running run)',
                           -- a call that may have run keeps counting as spent
                           unsettled_cost_usd = unsettled_cost_usd + reserved_cost_usd,
                           reserved_cost_usd = 0
                     where status = 'running' and started_at < now() - %s
                    """,
                    (stale_after,),
                )
                await cur.execute(
                    "select id from public.strategy_lab_discovery_runs where status = 'running' limit 1"
                )
                if await cur.fetchone():
                    await conn.commit()
                    return None
                await cur.execute(
                    """
                    insert into public.strategy_lab_discovery_runs (trigger, status)
                    values (%s, 'running') returning *
                    """,
                    (trigger,),
                )
                row = await cur.fetchone()
            await conn.commit()
            return dict(row)

    async def finish_run(self, *, run_id: UUID, status: str, **fields: Any) -> dict[str, Any]:
        allowed = {
            "skip_reason", "evidence_fingerprint", "evidence_summary", "universe",
            "ai_calls", "provider", "model", "input_tokens", "output_tokens",
            "estimated_cost_usd", "proposals_created", "duplicates", "invalid",
            "rejected_items", "lessons", "error", "abstain_reason", "panel",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"unknown run fields: {sorted(unknown)}")
        json_fields = {"evidence_summary", "universe", "rejected_items", "lessons", "panel"}
        # A reservation still open when the run ends belongs to a call whose
        # outcome is unknown: it keeps counting as spent today.
        sets = [
            "status = %s",
            "finished_at = now()",
            "unsettled_cost_usd = unsettled_cost_usd + reserved_cost_usd",
            "reserved_cost_usd = 0",
        ]
        values: list[Any] = [status]
        for key, value in fields.items():
            sets.append(f"{key} = %s")
            values.append(Jsonb(value) if key in json_fields else value)
        values.append(run_id)
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    f"update public.strategy_lab_discovery_runs set {', '.join(sets)} where id = %s returning *",
                    values,
                )
                row = await cur.fetchone()
            await conn.commit()
            return dict(row)

    async def last_runs(self, *, limit: int = 5) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select * from public.strategy_lab_discovery_runs order by started_at desc limit %s",
                    (limit,),
                )
                return [dict(r) for r in await cur.fetchall()]

    async def runs_by_ids(self, *, run_ids: list[Any]) -> dict[str, dict[str, Any]]:
        ids = [r for r in {str(x) for x in run_ids if x}]
        if not ids:
            return {}
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select id, evidence_summary, started_at from public.strategy_lab_discovery_runs "
                    "where id = any(%s::uuid[])",
                    (ids,),
                )
                return {str(r["id"]): dict(r) for r in await cur.fetchall()}

    async def last_completed_run(self) -> dict[str, Any] | None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.strategy_lab_discovery_runs
                     where status = 'completed'
                     order by started_at desc limit 1
                    """
                )
                row = await cur.fetchone()
                return dict(row) if row else None

    async def reserve_ai_budget(
        self, *, run_id: UUID, amount: Decimal, limit: Decimal, purpose_prefix: str
    ) -> dict[str, Any]:
        """Atomically reserve ``amount`` for one AI call of this run.

        Under one advisory lock and in one transaction: today's recorded
        Strategy Lab spend (ai_usage) plus every open and unsettled
        reservation of today's runs, plus ``amount``, must fit in ``limit``.
        Two concurrent callers can never reserve the same money."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("select pg_advisory_xact_lock(hashtextextended('strategy_lab_ai_budget', 0))")
                used = await self._budget_used(cur, purpose_prefix=purpose_prefix)
                remaining = Decimal(str(limit)) - used
                if used + Decimal(str(amount)) > Decimal(str(limit)):
                    await conn.commit()
                    return {"reserved": False, "used": used, "remaining": remaining}
                await cur.execute(
                    """
                    update public.strategy_lab_discovery_runs
                       set reserved_cost_usd = reserved_cost_usd + %s
                     where id = %s and status = 'running'
                    returning id
                    """,
                    (Decimal(str(amount)), run_id),
                )
                ok = await cur.fetchone() is not None
            await conn.commit()
            return {"reserved": ok, "used": used, "remaining": remaining}

    async def settle_ai_reservation(self, *, run_id: UUID, amount: Decimal, unsettled: bool) -> None:
        """Release one call's reservation. With ``unsettled`` the call may
        have been charged without a recorded cost, so the amount keeps
        counting as spent today."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    update public.strategy_lab_discovery_runs
                       set reserved_cost_usd = greatest(reserved_cost_usd - %s, 0),
                           unsettled_cost_usd = unsettled_cost_usd
                             + case when %s then least(%s, reserved_cost_usd) else 0 end
                     where id = %s
                    """,
                    (Decimal(str(amount)), unsettled, Decimal(str(amount)), run_id),
                )
            await conn.commit()

    async def ai_budget_used_today(self, *, purpose_prefix: str) -> Decimal:
        """Recorded spend plus open and unsettled reservations today."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                return await self._budget_used(cur, purpose_prefix=purpose_prefix)

    @staticmethod
    async def _budget_used(cur: Any, *, purpose_prefix: str) -> Decimal:
        await cur.execute(
            """
            select
              (select coalesce(sum(cost_usd), 0)
                 from public.ai_usage
                where purpose like %s
                  and created_at >= date_trunc('day', now() at time zone 'UTC') at time zone 'UTC')
              +
              (select coalesce(sum(reserved_cost_usd + unsettled_cost_usd), 0)
                 from public.strategy_lab_discovery_runs
                where started_at >= date_trunc('day', now() at time zone 'UTC') at time zone 'UTC')
              as total
            """,
            (purpose_prefix + "%",),
        )
        row = await cur.fetchone()
        return Decimal(str(row["total"] or 0))

    async def ai_cost_today(self, *, purpose_prefix: str) -> Decimal:
        """Strategy Lab AI spend since UTC midnight (ai_usage)."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select coalesce(sum(cost_usd), 0) as total
                      from public.ai_usage
                     where purpose like %s
                       and created_at >= date_trunc('day', now() at time zone 'UTC') at time zone 'UTC'
                    """,
                    (purpose_prefix + "%",),
                )
                row = await cur.fetchone()
                return Decimal(str(row["total"] or 0))

    # ---- proposals ------------------------------------------------------

    async def insert_proposal(self, *, proposal: dict[str, Any]) -> dict[str, Any] | None:
        """Insert once per exact spec; None when the spec already exists."""
        columns = (
            "discovery_run_id", "status", "spec_fingerprint", "logic_fingerprint",
            "spec_version", "spec", "name", "summary", "why", "risk_management",
            "symbols", "timeframes", "indicators", "market_conditions",
            "supporting_evidence", "contradicting_evidence", "similar_to", "revisit",
            "duplicate_of", "complexity", "required_capabilities",
            "evidence_fingerprint", "provider", "model", "priority",
            "thesis", "focus", "knowledge_refs", "autopilot_eligible",
        )
        json_columns = {
            "spec", "market_conditions", "supporting_evidence",
            "contradicting_evidence", "similar_to", "revisit", "required_capabilities",
            "thesis", "focus", "knowledge_refs",
        }
        defaults = {"knowledge_refs": [], "autopilot_eligible": False}
        values = []
        for c in columns:
            value = proposal.get(c, defaults.get(c))
            if value is None:
                value = defaults.get(c)
            values.append((Jsonb(value) if value is not None else None) if c in json_columns else value)
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    f"""
                    insert into public.strategy_lab_proposals ({', '.join(columns)})
                    values ({', '.join(['%s'] * len(columns))})
                    on conflict (spec_fingerprint) do nothing
                    returning *
                    """,
                    values,
                )
                row = await cur.fetchone()
                if row is not None:
                    await self._event(
                        cur, proposal_id=row["id"], event_type="proposed",
                        from_status=None, to_status=row["status"], actor="strategy-lab-discovery",
                        detail={"discovery_run_id": str(proposal.get("discovery_run_id") or ""),
                                "duplicate_of": str(proposal.get("duplicate_of") or "") or None},
                    )
            await conn.commit()
            return dict(row) if row else None

    async def get(self, *, proposal_id: UUID) -> dict[str, Any] | None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("select * from public.strategy_lab_proposals where id = %s", (proposal_id,))
                row = await cur.fetchone()
                return dict(row) if row else None

    async def list(self, *, statuses: list[str] | None = None, limit: int = 200) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                if statuses:
                    await cur.execute(
                        """
                        select * from public.strategy_lab_proposals
                         where status = any(%s)
                         order by priority desc, created_at desc limit %s
                        """,
                        (list(statuses), limit),
                    )
                else:
                    await cur.execute(
                        "select * from public.strategy_lab_proposals order by created_at desc limit %s",
                        (limit,),
                    )
                return [dict(r) for r in await cur.fetchall()]

    async def count_open(self) -> int:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select count(*)::int as n from public.strategy_lab_proposals where status = 'proposed'"
                )
                return int((await cur.fetchone())["n"])

    async def events(self, *, proposal_id: UUID) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select * from public.strategy_lab_proposal_events where proposal_id = %s order by id",
                    (proposal_id,),
                )
                return [dict(r) for r in await cur.fetchall()]

    async def builds_to_resume(self) -> list[dict[str, Any]]:
        """Approved proposals whose build never started, and builds left
        ``building`` by a process that stopped."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.strategy_lab_proposals
                     where status = 'approved'
                        or (status = 'building' and build_started_at < now() - %s)
                     order by decided_at, id
                    """,
                    (STALE_BUILD,),
                )
                return [dict(r) for r in await cur.fetchall()]

    async def existing_rule_sets(self, *, limit: int = 500) -> list[dict[str, Any]]:
        """Research rule candidates already in the system, for the
        duplicate and similarity check (any origin)."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select id, title, lineage, status,
                           genome->'rule_spec'->'entry_rules' as entry_rules,
                           genome->'rule_spec'->'exit_rules' as exit_rules
                      from public.strategy_candidates
                     where strategy_type = 'research_rule_spec_v1'
                       and status <> 'archived'
                     order by created_at desc
                     limit %s
                    """,
                    (limit,),
                )
                return [dict(r) for r in await cur.fetchall()]

    # ---- test learnings (migration 100) ---------------------------------

    async def learning_keys(self) -> set[tuple[str, str]]:
        """(queue entry, result fingerprint) of every stored learning of the
        current learning version."""
        from app.services.strategy_lab_learning import LEARNING_VERSION

        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select queue_entry_id, result_fingerprint from public.strategy_lab_test_learnings "
                    "where learning_version = %s",
                    (LEARNING_VERSION,),
                )
                return {(r["queue_entry_id"], r["result_fingerprint"]) for r in await cur.fetchall()}

    async def insert_learning(self, *, learning: dict[str, Any]) -> dict[str, Any] | None:
        """Store one learning; None when this result was already learned
        (concurrent runs insert it once)."""
        columns = (
            "queue_entry_id", "proposal_id", "learning_version", "result_fingerprint", "verdict",
            "step", "symbols", "timeframe_minutes", "test_period_start", "test_period_end",
            "holdout", "evidence_status", "experiment_ids", "metrics", "analysis",
        )
        values = [Jsonb(learning.get(c) or {}) if c in ("metrics", "analysis") else learning.get(c) for c in columns]
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    f"""
                    insert into public.strategy_lab_test_learnings ({', '.join(columns)})
                    values ({', '.join(['%s'] * len(columns))})
                    on conflict (queue_entry_id, result_fingerprint, learning_version) do nothing
                    returning *
                    """,
                    values,
                )
                row = await cur.fetchone()
            await conn.commit()
            return dict(row) if row else None

    async def learnings(self, *, proposal_ids: list[Any] | None = None, limit: int = 500) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                if proposal_ids is not None:
                    await cur.execute(
                        "select * from public.strategy_lab_test_learnings where proposal_id = any(%s::uuid[]) "
                        "order by created_at desc limit %s",
                        ([str(p) for p in proposal_ids], limit),
                    )
                else:
                    await cur.execute(
                        "select * from public.strategy_lab_test_learnings order by created_at desc limit %s",
                        (limit,),
                    )
                return [dict(r) for r in await cur.fetchall()]

    async def regime_results(self, *, experiment_ids: list[str]) -> list[dict[str, Any]]:
        """Knowledge Bank per-regime results of these experiments (the
        historical-validation projection persist wrote)."""
        ids = [i for i in experiment_ids if i]
        if not ids:
            return []
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select id, claim, metrics, regime_scope, symbol_scope
                      from public.knowledge_items
                     where knowledge_type = 'STRATEGY_REGIME_HISTORICAL_VALIDATION'
                       and source_kind = 'research_experiment'
                       and source_id = any(%s)
                    """,
                    (ids,),
                )
                return [dict(r) for r in await cur.fetchall()]

    async def autopilot_candidates(self, *, limit: int) -> list[dict[str, Any]]:
        """Proposals the autopilot may approve: proposed, every
        deterministic check passed (thesis included), oldest first."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select * from public.strategy_lab_proposals
                     where status = 'proposed' and autopilot_eligible and thesis is not null
                     order by priority desc, created_at, id
                     limit %s
                    """,
                    (limit,),
                )
                return [dict(r) for r in await cur.fetchall()]

    async def record_event(self, *, proposal_id: UUID, event_type: str, actor: str, detail: dict[str, Any]) -> None:
        """An audit event without a status change (the autopilot queuing a
        test of a built proposal)."""
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("select status from public.strategy_lab_proposals where id = %s", (proposal_id,))
                row = await cur.fetchone()
                if row is None:
                    return
                await self._event(
                    cur, proposal_id=proposal_id, event_type=event_type, from_status=row["status"],
                    to_status=row["status"], actor=actor, detail=detail,
                )
            await conn.commit()

    async def events_of_type(self, *, event_type: str) -> list[dict[str, Any]]:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select proposal_id, detail, created_at from public.strategy_lab_proposal_events "
                    "where event_type = %s order by id",
                    (event_type,),
                )
                return [dict(r) for r in await cur.fetchall()]

    @staticmethod
    async def _event(cur, *, proposal_id, event_type, from_status, to_status, actor, detail, actor_user_id=None) -> None:
        await cur.execute(
            """
            insert into public.strategy_lab_proposal_events (
              proposal_id, event_type, from_status, to_status, actor, actor_user_id, detail
            ) values (%s, %s, %s, %s, %s, %s, %s)
            """,
            (proposal_id, event_type, from_status, to_status, actor, actor_user_id, Jsonb(detail or {})),
        )

    async def transition(
        self,
        *,
        proposal_id: UUID,
        from_statuses: tuple[str, ...],
        to_status: str,
        event_type: str,
        actor: str,
        actor_user_id: str | None = None,
        detail: dict[str, Any] | None = None,
        fields: dict[str, Any] | None = None,
        increment_attempts: bool = False,
        stale_building_after: timedelta | None = None,
    ) -> dict[str, Any] | None:
        """Move the proposal only if it is in ``from_statuses`` (None
        otherwise) and record the event in the same transaction. With
        ``stale_building_after`` a ``building`` proposal only qualifies when
        its build started longer ago than that."""
        if to_status not in STATUSES:
            raise ValueError(f"unknown status {to_status}")
        json_fields = {"build", "capability_analysis"}
        sets = ["status = %s", "updated_at = now()"]
        values: list[Any] = [to_status]
        for key, value in (fields or {}).items():
            if not key.replace("_", "").isalnum():
                raise ValueError(f"bad field {key}")
            sets.append(f"{key} = %s")
            values.append(Jsonb(value) if key in json_fields and value is not None else value)
        if increment_attempts:
            sets.append("build_attempts = build_attempts + 1")
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    f"""
                    update public.strategy_lab_proposals
                       set {', '.join(sets)}
                     where id = %s and status = any(%s)
                       and (%s::interval is null or status <> 'building'
                            or build_started_at < now() - %s::interval)
                    returning *, (select status from public.strategy_lab_proposals where id = %s) as previous_status
                    """,
                    [*values, proposal_id, list(from_statuses), stale_building_after,
                     stale_building_after, proposal_id],
                )
                row = await cur.fetchone()
                if row is not None:
                    await self._event(
                        cur, proposal_id=proposal_id, event_type=event_type,
                        from_status=row.pop("previous_status"), to_status=to_status,
                        actor=actor, actor_user_id=actor_user_id, detail=detail,
                    )
            await conn.commit()
            return dict(row) if row else None


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return None if value is None else str(value)


# ---- Capability Center bridge ------------------------------------------

class CapabilityCenterBridge:
    """Runs a missing capability through the existing Capability Center:
    the feature builder's resolution (``build_candidate_feature_resolution``)
    may map it to a feature that exists; otherwise the gap is recorded on a
    ``needs_feature`` candidate (``research_feature_gaps``) and classified
    with the gap classifier (``research_capability_gap_events``), where the
    capability scripts (decisions, approval requests, operator review) pick
    it up."""

    def __init__(self, *, research_repository: Any, candidate_repository: Any, settings: Any) -> None:
        self.research = research_repository
        self.candidates = candidate_repository
        self.settings = settings

    async def analyze(self, candidate: dict[str, Any]) -> dict[str, Any]:
        from app.services.capability_registry import build_capability_registry
        from app.services.capability_requirements import build_capability_gap_observations
        from app.services.research_feature_builder import (
            FEATURE_BUILDER_VERSION,
            FEATURE_REGISTRY_VERSION,
            build_candidate_feature_resolution,
        )

        registry_entries = await self.research.list_verified_feature_registry()
        result = build_candidate_feature_resolution(candidate, registry_entries=registry_entries)
        updated = result["candidate"]
        remaining = ((updated.get("genome") or {}).get("rule_spec") or {}).get("required_features") or []
        if result.get("ready_for_revalidation") and not remaining:
            return {"resolved": True, "genome": updated["genome"], "analysis": result["resolutions"]}
        row, _ = await self.candidates.create_manual_research_candidate(
            candidate_id=candidate["id"],
            design_fingerprint=candidate["fingerprint"],
            title=candidate["title"],
            strategy_type=candidate["strategy_type"],
            lineage=candidate["lineage"],
            hypothesis=candidate["hypothesis"],
            evidence=candidate["evidence"],
            genome=candidate["genome"],
        )
        candidate_id = UUID(str(row["id"]))
        await self.research.update_strategy_candidate_validation(
            candidate_id=candidate_id,
            status="needs_feature",
            validation_summary={
                "final_status": "needs_feature",
                "stage": "strategy_lab_capability_check",
                "required_features": remaining,
                "paper_promotion_allowed": False,
            },
        )
        await self.research.sync_feature_gaps(
            candidate_id=candidate_id,
            source_id=None,
            resolver_version=FEATURE_BUILDER_VERSION,
            registry_version=FEATURE_REGISTRY_VERSION,
            resolutions=result["resolutions"],
        )
        snapshot = build_capability_registry(
            settings=self.settings,
            feature_registry_entries=await self.research.list_feature_registry(),
            historical_coverage=await self.research.list_historical_capability_coverage(),
        )
        await self.research.sync_capability_registry(snapshot=snapshot)
        observations = build_capability_gap_observations(
            candidate_id=str(candidate_id),
            source_id=None,
            resolutions=result["resolutions"],
            registry_snapshot=snapshot,
        )
        await self.research.sync_capability_gap_observations(observations=observations)
        by_key = {o.get("feature_key"): o for o in observations}
        analysis = [
            {
                "feature": r.get("original_feature") or r.get("feature_key"),
                "status": r.get("status"),
                "reason": r.get("reason"),
                "gap_code": (by_key.get(r.get("feature_key")) or {}).get("gap_code"),
                "gap_domain": (by_key.get(r.get("feature_key")) or {}).get("gap_domain"),
            }
            for r in result["resolutions"]
        ]
        return {"resolved": False, "candidate_id": str(candidate_id), "analysis": analysis}


# ---- builder ------------------------------------------------------------

DataCheck = Callable[[list[str], list[int]], Awaitable[dict[str, dict[str, Any]]]]


async def build_proposal(
    *,
    repository: Any,
    candidate_repository: Any,
    proposal_id: UUID,
    actor: str,
    capability_center: CapabilityCenterBridge | None = None,
    data_check: DataCheck | None = None,
    names: Callable[[list[str]], Awaitable[dict[str, dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """Build an approved proposal into frozen research candidates.

    Returns the proposal row after the build. Safe to call again at any
    point: the claim (``-> building``) fails for a proposal that is already
    built or being built by someone else, and candidate creation is
    idempotent.
    """
    # "building" is only taken over when it is stale (its process stopped);
    # a build in progress is never started a second time.
    claimed = await repository.transition(
        proposal_id=proposal_id,
        from_statuses=BUILD_FROM + ("building",),
        to_status="building",
        event_type="build_started",
        actor=actor,
        fields={"build_started_at": _now(), "build_error": None},
        increment_attempts=True,
        stale_building_after=STALE_BUILD,
    )
    if claimed is None:
        current = await repository.get(proposal_id=proposal_id)
        if current is None:
            raise StrategyLabError("proposal not found")
        return current
    try:
        return await _build(
            repository=repository,
            candidate_repository=candidate_repository,
            proposal=claimed,
            actor=actor,
            capability_center=capability_center,
            data_check=data_check,
            names=names,
        )
    except Exception as exc:  # noqa: BLE001 - recorded as build_failed
        failed = await repository.transition(
            proposal_id=proposal_id,
            from_statuses=("building",),
            to_status="build_failed",
            event_type="build_failed",
            actor=actor,
            detail={"error": f"{type(exc).__name__}: {exc}"[:500]},
            fields={"build_error": f"{type(exc).__name__}: {exc}"[:500], "build_finished_at": _now()},
        )
        return failed or await repository.get(proposal_id=proposal_id)


async def _build(
    *,
    repository: Any,
    candidate_repository: Any,
    proposal: dict[str, Any],
    actor: str,
    capability_center: CapabilityCenterBridge | None,
    data_check: DataCheck | None,
    names: Callable[[list[str]], Awaitable[dict[str, dict[str, Any]]]] | None,
) -> dict[str, Any]:
    proposal_id = proposal["id"]
    if (proposal.get("spec") or {}).get("version") != SPEC_VERSION:
        raise StrategySpecError("unsupported_spec_version", str((proposal.get("spec") or {}).get("version")))
    candidates = compile_candidates(proposal, version=int(proposal.get("version") or 1))

    missing = sorted({
        f for c in candidates for f in (c["genome"]["rule_spec"].get("required_features") or [])
    })
    if missing:
        if capability_center is None:
            return await repository.transition(
                proposal_id=proposal_id, from_statuses=("building",), to_status="needs_capability",
                event_type="capability_missing", actor=actor,
                detail={"missing": missing, "analysis": "unavailable"},
                fields={"build_finished_at": _now(), "capability_analysis": {"missing": missing, "analysis": None}},
            )
        resolved_genomes: list[dict[str, Any]] = []
        analysis: list[dict[str, Any]] = []
        for candidate in candidates:
            outcome = await capability_center.analyze(candidate)
            if outcome["resolved"]:
                resolved_genomes.append(outcome["genome"])
            else:
                analysis = outcome["analysis"]
                break
        if analysis or len(resolved_genomes) != len(candidates):
            gap_codes = [a.get("gap_code") or "CAPABILITY_MISSING" for a in analysis]
            cost = estimate_code_cost_usd(gap_codes)
            capability = {
                "missing": missing,
                "analysis": analysis,
                "complexity": "high" if "PATTERN_DEFINITION_MISSING" in gap_codes else (
                    "medium" if "CAPABILITY_MISSING" in gap_codes else "low"
                ),
                "estimated_code_cost_usd": str(cost),
                "cost_basis": "Claude Code tokens per gap code x advisor-role Anthropic rates (estimate)",
                "prompt": code_prompt(proposal, analysis),
                "approval_note": (
                    "Approving code work only records the decision. It does not "
                    "change source code, merge, deploy or trade."
                ),
            }
            return await repository.transition(
                proposal_id=proposal_id, from_statuses=("building",), to_status="awaiting_code_approval",
                event_type="capability_missing", actor=actor,
                detail={"missing": missing, "gap_codes": gap_codes},
                fields={
                    "build_finished_at": _now(),
                    "capability_analysis": capability,
                    "estimated_code_cost_usd": cost,
                },
            )
        # The Capability Center mapped every missing feature to one that
        # exists: build with the resolved genomes.
        for candidate, genome in zip(candidates, resolved_genomes, strict=True):
            candidate["genome"] = genome

    problems = sorted({p for c in candidates for p in check_genome(c["genome"])})
    if problems:
        raise StrategySpecError("not_runnable", "; ".join(problems)[:400])

    # The standard symbols are checked too: the Research Hub tests every
    # Strategy Lab strategy on BTC/USD and ETH/USD (lab_profile).
    from app.services.research_test_profiles import STANDARD_TEST_SYMBOLS

    checked = list(dict.fromkeys([*proposal["symbols"], *STANDARD_TEST_SYMBOLS]))
    coverage = await data_check(checked, [c["timeframe_minutes"] for c in candidates]) if data_check else None
    built = []
    for candidate in candidates:
        row, created = await candidate_repository.create_manual_research_candidate(
            candidate_id=candidate["id"],
            design_fingerprint=candidate["fingerprint"],
            title=candidate["title"],
            strategy_type=candidate["strategy_type"],
            lineage=candidate["lineage"],
            hypothesis=candidate["hypothesis"],
            evidence=candidate["evidence"],
            genome=candidate["genome"],
        )
        tf = candidate["timeframe_minutes"]
        cov = (coverage or {}).get(str(tf)) if coverage is not None else None
        built.append({
            "timeframe_minutes": tf,
            "timeframe": timeframe_label(tf),
            "spec_version": candidate["spec_version"],
            "design_version": candidate["design_version"],
            "profile_key": lab_profile_key(candidate["lineage"], candidate["spec_version"]),
            "candidate_id": str(row["id"]),
            "candidate_created_now": bool(created),
            "fingerprint": candidate["fingerprint"],
            "strategy_full_name": row.get("full_name"),
            "strategy_number": row.get("strategy_number"),
            "testable_symbols": (
                [s for s in (cov or {}).get("testable", checked) if s in proposal["symbols"]]
                if cov is not None else list(proposal["symbols"])
            ),
            "missing_data": (cov or {}).get("missing", []) if cov is not None else [],
            "missing_data_reasons": (cov or {}).get("reasons", {}) if cov is not None else {},
            "data_checked": cov is not None,
        })
    build = {
        "builder_version": BUILDER_VERSION,
        "lineage": candidates[0]["lineage"],
        "version": int(proposal.get("version") or 1),
        "built_at": _now().isoformat(),
        "candidates": built,
        "research_only": True,
        "paper_authority": False,
        "live_authority": False,
    }
    done = await repository.transition(
        proposal_id=proposal_id, from_statuses=("building",), to_status="ready_for_test",
        event_type="built", actor=actor,
        detail={"candidate_ids": [b["candidate_id"] for b in built]},
        fields={"build": build, "build_finished_at": _now(), "build_error": None},
    )
    if done is None:
        raise StrategyLabError("build finished but the proposal is no longer building")
    return done


def lab_profile_key(lineage: str, spec_version: str) -> str:
    """The Research Hub profile key of one built timeframe, e.g.
    ``strategy-lab-3f2a9c1e0000-v1-5m``."""
    return f"{lineage}-{spec_version}"


async def approve_and_build(
    *,
    repository: Any,
    candidate_repository: Any,
    proposal_id: UUID,
    user: dict[str, Any],
    capability_center: CapabilityCenterBridge | None = None,
    data_check: DataCheck | None = None,
) -> dict[str, Any]:
    """Record the approval (once) and build. A second click returns the
    proposal as it is; it never builds twice."""
    approved = await repository.transition(
        proposal_id=proposal_id,
        from_statuses=APPROVABLE,
        to_status="approved",
        event_type="approved",
        actor="operator",
        actor_user_id=str(user.get("id")) if user.get("id") else None,
        detail={"email": user.get("email")},
        fields={
            "decided_at": _now(),
            "decided_by": str(user.get("id")) if user.get("id") else None,
            "decided_by_email": user.get("email"),
        },
    )
    if approved is None:
        current = await repository.get(proposal_id=proposal_id)
        if current is None:
            raise StrategyLabError("proposal not found")
        if current["status"] in ("approved", "building", "ready_for_test"):
            return current
        raise StrategyLabConflict(f"proposal is {current['status']}, not proposed")
    return await build_proposal(
        repository=repository,
        candidate_repository=candidate_repository,
        proposal_id=proposal_id,
        actor="operator",
        capability_center=capability_center,
        data_check=data_check,
    )


async def reject(*, repository: Any, proposal_id: UUID, user: dict[str, Any], reason: str | None) -> dict[str, Any]:
    rejected = await repository.transition(
        proposal_id=proposal_id,
        from_statuses=REJECTABLE,
        to_status="rejected",
        event_type="rejected",
        actor="operator",
        actor_user_id=str(user.get("id")) if user.get("id") else None,
        detail={"email": user.get("email"), "reason": reason},
        fields={
            "decided_at": _now(),
            "decided_by": str(user.get("id")) if user.get("id") else None,
            "decided_by_email": user.get("email"),
            "decision_reason": (reason or "")[:500] or None,
        },
    )
    if rejected is None:
        current = await repository.get(proposal_id=proposal_id)
        if current is None:
            raise StrategyLabError("proposal not found")
        if current["status"] == "rejected":
            return current
        raise StrategyLabConflict(f"proposal is {current['status']}; it cannot be rejected")
    return rejected


async def approve_code_work(*, repository: Any, proposal_id: UUID, user: dict[str, Any]) -> dict[str, Any]:
    """Record that the operator wants the missing capability built. Nothing
    runs: the copyable prompt goes to Claude Code by hand, and a PR, merge
    and deploy stay separate decisions."""
    row = await repository.transition(
        proposal_id=proposal_id,
        from_statuses=CODE_APPROVABLE,
        to_status="code_work_approved",
        event_type="code_work_approved",
        actor="operator",
        actor_user_id=str(user.get("id")) if user.get("id") else None,
        detail={"email": user.get("email"), "executes_code": False},
        fields={"code_decided_at": _now(), "code_decided_by": str(user.get("id")) if user.get("id") else None},
    )
    if row is None:
        current = await repository.get(proposal_id=proposal_id)
        if current is None:
            raise StrategyLabError("proposal not found")
        if current["status"] == "code_work_approved":
            return current
        raise StrategyLabConflict(f"proposal is {current['status']}, not awaiting code approval")
    return row


def _knowledge_view(ref: dict[str, Any]) -> dict[str, Any]:
    item = ref.get("item") or {}
    provenance = ref.get("provenance") or {}
    kind = ref.get("kind")
    title = (
        item.get("source") if kind == "S"
        else item.get("strategy") or item.get("subject") or item.get("symbol") or provenance.get("type")
    )
    return {
        "ref": ref.get("ref"),
        "role": ref.get("role"),
        "kind": kind,
        "title": str(title) if title is not None else None,
        "source_type": item.get("source_type"),
        "claim": item.get("claim"),
        "verification": ref.get("verification"),
        "evidence_source": ref.get("evidence_source"),
        "citations": item.get("citations") or [],
        "verdict": item.get("verdict"),
        "period": item.get("period"),
        "return_pct": item.get("return_pct"),
        "trades": item.get("trades"),
        "regime": item.get("regime"),
        # The evidence quality of the cited item as stored (weak stays weak).
        "quality": item.get("quality"),
        # A Volatility Intelligence profile behind the reference: derived
        # analysis of the same trades, with its experiment and report.
        "volatility": _volatility_view(item.get("volatility"), provenance.get("volatility_profile")),
        "provenance": provenance,
    }


def _volatility_view(evidence: Any, provenance: Any) -> dict[str, Any] | None:
    if not isinstance(evidence, dict):
        return None
    provenance = provenance if isinstance(provenance, dict) else {}
    return {
        "evidence_role": evidence.get("evidence_role"),
        "status": evidence.get("status"),
        "worked": list(evidence.get("worked") or []),
        "failed": list(evidence.get("failed") or []),
        "insufficient_states": list(evidence.get("insufficient_states") or []),
        "trades": evidence.get("trades"),
        "experiment_id": provenance.get("research_experiment_id"),
        "report_version": provenance.get("report_version"),
        "input_fingerprint": provenance.get("input_fingerprint"),
    }


def learning_view(row: dict[str, Any]) -> dict[str, Any]:
    analysis = row.get("analysis") or {}
    return {
        "id": str(row["id"]),
        "queue_entry_id": row["queue_entry_id"],
        "verdict": row["verdict"],
        "metrics": row.get("metrics") or {},
        "reasons": analysis.get("reasons") or [],
        "problems": analysis.get("problems") or [],
        "regimes_worked": analysis.get("regimes_worked") or [],
        "regimes_failed": analysis.get("regimes_failed") or [],
        "volatility_states_worked": analysis.get("volatility_states_worked") or [],
        "volatility_states_failed": analysis.get("volatility_states_failed") or [],
        "overfitting": analysis.get("overfitting") or [],
        "research_analyses": analysis.get("research_analyses"),
        "evidence_status": row.get("evidence_status"),
        "created_at": _iso(row.get("created_at")),
    }


def _paper_readiness(spec: Any) -> dict[str, Any] | None:
    from app.services.strategy_lab_paper_capabilities import proposal_paper_readiness

    try:
        return proposal_paper_readiness(spec)
    except Exception:  # noqa: BLE001 - an old or odd spec gets no label, the list still loads
        return None


def proposal_view(row: dict[str, Any], *, can_decide: bool) -> dict[str, Any]:
    """The dashboard shape of one proposal (no secrets, no raw AI text)."""
    status = row["status"]
    build = row.get("build") or None
    capability = row.get("capability_analysis") or None
    return {
        "id": str(row["id"]),
        "status": status,
        "name": row["name"],
        "summary": row["summary"],
        "why": row["why"],
        "risk_management": row.get("risk_management"),
        "symbols": list(row.get("symbols") or []),
        "timeframes": [int(t) for t in row.get("timeframes") or []],
        "timeframe_labels": [timeframe_label(int(t)) for t in row.get("timeframes") or []],
        "indicators": list(row.get("indicators") or []),
        "spec": row.get("spec"),
        "market_conditions": row.get("market_conditions") or {},
        "supporting_evidence": row.get("supporting_evidence") or [],
        "contradicting_evidence": row.get("contradicting_evidence") or [],
        "similar_to": row.get("similar_to") or [],
        "revisit": row.get("revisit"),
        "duplicate_of": str(row["duplicate_of"]) if row.get("duplicate_of") else None,
        "complexity": row.get("complexity"),
        # Computed on every read from PAPER's own check, so a rule PAPER
        # learns relabels every proposal (strategy_lab_paper_capabilities).
        "paper_readiness": _paper_readiness(row.get("spec")),
        "tempos": tempos_of([int(t) for t in row.get("timeframes") or []]),
        "required_capabilities": row.get("required_capabilities") or [],
        "capability_analysis": capability,
        "estimated_code_cost_usd": (
            str(row["estimated_code_cost_usd"]) if row.get("estimated_code_cost_usd") is not None else None
        ),
        "provider": row.get("provider"),
        "model": row.get("model"),
        "created_at": _iso(row.get("created_at")),
        "decided_at": _iso(row.get("decided_at")),
        "decided_by_email": row.get("decided_by_email"),
        "decision_reason": row.get("decision_reason"),
        "build_attempts": int(row.get("build_attempts") or 0),
        "build_error": row.get("build_error"),
        "build": build,
        "hypothesis_only": True,
        # The trading thesis and what the AI cited, resolved against what
        # discovery retrieved (source, section, quote, evidence type and
        # verification); None/[] for proposals stored before the thesis.
        "thesis": row.get("thesis"),
        "focus": row.get("focus"),
        "knowledge_refs": [_knowledge_view(k) for k in row.get("knowledge_refs") or []],
        "approval_mode": row.get("approval_mode") or "operator",
        "autopilot_eligible": bool(row.get("autopilot_eligible")),
        "can_approve": can_decide and status in APPROVABLE,
        "can_reject": can_decide and status in REJECTABLE,
        "can_retry_build": can_decide and status in ("build_failed", "needs_capability", "code_work_approved"),
        "can_approve_code_work": can_decide and status in CODE_APPROVABLE,
    }


__all__ = [
    "APPROVABLE",
    "BUILDER_VERSION",
    "CapabilityCenterBridge",
    "PostgresStrategyLabRepository",
    "StrategyLabConflict",
    "StrategyLabError",
    "approve_and_build",
    "approve_code_work",
    "approver_allowed",
    "build_proposal",
    "code_prompt",
    "estimate_code_cost_usd",
    "lab_profile_key",
    "lab_profiles_from",
    "lab_test_results",
    "learning_view",
    "proposal_view",
    "reject",
]


def lab_profiles_from(
    rows: list[dict[str, Any]], *, archived: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Research Hub profiles of every built (ready_for_test) proposal,
    without the strategies in ``archived`` (candidate ids archived or
    deleted: put away, so the picker leaves them out; 2026-10-26)."""
    from app.services.research_test_profiles import ResearchProfileError, lab_profile

    profiles: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("status") != "ready_for_test":
            continue
        for built in (row.get("build") or {}).get("candidates") or []:
            try:
                profile = lab_profile(row, built)
            except (ResearchProfileError, KeyError):
                continue
            if profile["symbols"] and str(profile.get("candidate_id")) not in (archived or set()):
                profiles[profile["key"]] = profile
    return profiles


def lab_test_results(
    jobs: list[dict[str, Any]],
    *,
    min_trades: int = 10,
    solid_trades: int = 50,
    learnings: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Research Hub tests per Strategy Lab proposal, with what makes two
    results comparable and (``learnings``: queue entry id -> latest
    learning view) what Research Learning concluded.

    Two results are only compared when symbol, timeframe, test period and
    cost assumptions (fee and slippage per side) are the same: the
    ``comparison_key``. ``tested_on_same_data`` counts the Strategy Lab
    strategies with a result in the same group, so a single good result
    among many tries is visibly one of many (multiple testing).
    """
    from app.services.research_test_profiles import is_lab_profile, parse_lab_profile_key
    from app.services.strategy_comparison import comparisons_for

    def key(job: dict[str, Any]) -> str | None:
        result = job.get("result") or {}
        costs = result.get("costs")
        if not costs or not job.get("symbols"):
            return None
        tf = parse_lab_profile_key(job["profile"])["timeframe_minutes"]
        period = job.get("test_period") or {}
        return "|".join([
            ",".join(job["symbols"]), str(tf), str(period.get("start")), str(period.get("end")),
            f"fee={costs.get('fee_bps_per_side')}", f"slip={costs.get('slippage_bps_per_side')}",
        ])

    groups: dict[str, set[str]] = {}
    lab_jobs = [j for j in jobs if is_lab_profile(j.get("profile")) and j.get("strategy_lab_proposal_id")]
    for job in lab_jobs:
        k = key(job)
        if k and job.get("status") in ("completed", "rejected"):
            groups.setdefault(k, set()).add(job["strategy_lab_proposal_id"])
    out: dict[str, dict[str, Any]] = {}
    for job in lab_jobs:
        pid = job["strategy_lab_proposal_id"]
        k = key(job)
        entry = out.setdefault(pid, {"tests": [], "finished": 0, "positive": 0})
        result = job.get("result") or {}
        net = result.get("net_pnl_usd")
        finished = job.get("status") in ("completed", "rejected")
        entry["tests"].append({
            "job_id": job["id"],
            "profile": job["profile"],
            "timeframe": parse_lab_profile_key(job["profile"])["timeframe_minutes"],
            "symbols": job.get("symbols"),
            "step": job.get("step"),
            "holdout": job.get("holdout"),
            "evidence_status": job.get("evidence_status"),
            "test_period": job.get("test_period"),
            "status": job.get("status"),
            "result": result or None,
            "comparison_key": k,
            "comparable": k is not None,
            "tested_on_same_data": len(groups.get(k, ())) if k else None,
            "can_run_next_step": job.get("can_run_next_step"),
            # A validation batch is learned from as a whole (its
            # development blocks); every block shows that learning.
            "learning": (learnings or {}).get(job["id"]) or (
                (learnings or {}).get(f"{job['batch_id']}:development")
                if job.get("batch_id") else None
            ),
            "batch_id": job.get("batch_id"),
            "block": job.get("block"),
            "generation": job.get("generation"),
            # Strategy Comparison with every earlier strategy on the same
            # data (strategy_comparison); read-only, never queues a test.
            "comparison": comparisons_for(
                job, jobs, min_trades=min_trades, solid_trades=solid_trades
            ),
        })
        if finished:
            entry["finished"] += 1
            try:
                if net is not None and Decimal(str(net)) > 0:
                    entry["positive"] += 1
            except Exception:  # noqa: BLE001
                pass
    return out
