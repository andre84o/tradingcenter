"""PostgreSQL persistence for the Strategy Advisor issue ledger (migration 101).

The advisor runs on PostgreSQL only (``_require_agent_advisor_repository``),
so there is no Supabase counterpart. Every write is transactional:

* ``sync`` reconciles one report into the ledger under a transaction-scoped
  advisory lock, so the API and the learning worker can both observe without
  creating duplicates or losing an update.
* Approvals, rejections, analysis markers, pull-request links and reopens
  lock the issue row (``select … for update``); a partial unique index keeps
  one open action per issue, so concurrent approvals end with one action.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.agent_advisor_issues import (
    ANALYZING,
    AWAITING_APPROVAL,
    FIX_PENDING,
    OPEN,
    PRESENCE_SUPERSEDED,
    REOPENED,
    RESOLVED_VERIFIED,
    AdvisorIssueError,
    observe_report,
    reconcile_issue,
)
from app.services.clock import utc_now
from app.services.knowledge_bank import to_json_compatible


SYNC_LOCK_KEY = "agent_advisor_issue_sync"
MAX_ISSUES = 2000
OPEN_ACTION_STATUSES = ("approved", "executing")
_JSON_COLUMNS = frozenset(
    {"identity", "data_completeness", "title", "latest_finding", "linked", "verification"}
)
_ISSUE_COLUMNS = (
    "issue_key",
    "identity_version",
    "identity",
    "problem_type",
    "problem_kind",
    "category",
    "scope_type",
    "agent_id",
    "agent_number",
    "lineage",
    "symbol",
    "component",
    "strategy_version_id",
    "genome_fingerprint",
    "status",
    "status_reason",
    "status_before_analysis",
    "analyzing_since",
    "presence",
    "severity",
    "evidence_label",
    "data_completeness",
    "route",
    "duplicate_of_key",
    "title",
    "latest_finding",
    "linked",
    "evidence_fingerprint",
    "report_fingerprint",
    "first_observed_at",
    "last_observed_at",
    "last_evaluated_at",
    "observation_count",
    "clean_observation_count",
    "first_clean_at",
    "verification",
    "resolved_at",
    "reopen_count",
)


class AdvisorIssueRepositoryError(RuntimeError):
    pass


def _param(column: str, value: Any) -> Any:
    if column in _JSON_COLUMNS:
        return Jsonb(to_json_compatible(value if value is not None else {}))
    return value


class PostgresAgentAdvisorIssueRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for the advisor issue ledger")
        self.database_url = database_url

    async def _connect(self, *, autocommit: bool = False) -> AsyncConnection:
        try:
            return await AsyncConnection.connect(
                self.database_url, row_factory=dict_row, autocommit=autocommit
            )
        except Exception as exc:
            raise AdvisorIssueRepositoryError(
                f"Advisor issue database unavailable: {type(exc).__name__}"
            ) from exc

    @staticmethod
    async def _all(conn: AsyncConnection, query: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        async with conn.cursor() as cur:
            await cur.execute(query, params)
            if cur.description is None:
                return []
            return [dict(row) for row in await cur.fetchall()]

    async def _insert_events(
        self,
        conn: AsyncConnection,
        issue_id: Any,
        events: list[dict[str, Any]],
        *,
        action_id: Any = None,
    ) -> None:
        for event in events:
            await self._all(
                conn,
                """
                insert into public.agent_advisor_issue_events
                  (issue_id, action_id, event_type, actor, from_status, to_status, payload)
                values (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    issue_id,
                    event.get("payload", {}).get("action_id")
                    or (action_id if event["event_type"].startswith("action_") or event["event_type"] == "pr_linked" else None),
                    event["event_type"],
                    event["actor"],
                    event.get("from_status"),
                    event.get("to_status"),
                    Jsonb(to_json_compatible(event.get("payload") or {})),
                ),
            )

    # -- sync ---------------------------------------------------------------

    async def sync(
        self,
        *,
        report: dict[str, Any],
        evidence: dict[str, Any],
        actor: str = "advisor-sync",
        now: datetime | None = None,
    ) -> dict[str, int]:
        """Reconcile one report into the ledger. Idempotent per observation."""
        now = now or utc_now()
        observed = observe_report(report)
        counts = {"observed": len(observed), "created": 0, "updated": 0, "resolved": 0, "reopened": 0}
        conn = await self._connect()
        try:
            async with conn.transaction():
                await self._all(conn, "select pg_advisory_xact_lock(hashtext(%s))", (SYNC_LOCK_KEY,))
                existing_rows = await self._all(
                    conn,
                    "select * from public.agent_advisor_issues order by last_observed_at desc limit %s",
                    (MAX_ISSUES,),
                )
                existing = {row["issue_key"]: row for row in existing_rows}
                actions = await self._all(
                    conn,
                    "select * from public.agent_advisor_issue_actions where status = any(%s)",
                    (list(OPEN_ACTION_STATUSES),),
                )
                open_actions = {str(row["issue_id"]): row for row in actions}
                keys = set(observed) | {
                    key
                    for key, row in existing.items()
                    if row.get("status") != RESOLVED_VERIFIED
                }
                for key in sorted(keys):
                    row = existing.get(key)
                    action = open_actions.get(str(row["id"])) if row else None
                    result = reconcile_issue(
                        existing=row,
                        candidate=observed.get(key),
                        open_action=action,
                        report=report,
                        evidence=evidence,
                        now=now,
                        actor=actor,
                    )
                    new_row = result["row"]
                    if result["created"]:
                        columns = [c for c in _ISSUE_COLUMNS if c in new_row]
                        inserted = await self._all(
                            conn,
                            f"""
                            insert into public.agent_advisor_issues ({", ".join(columns)})
                            values ({", ".join(["%s"] * len(columns))})
                            on conflict (issue_key) do nothing
                            returning id
                            """,
                            tuple(_param(c, new_row.get(c)) for c in columns),
                        )
                        if not inserted:
                            continue
                        issue_id = inserted[0]["id"]
                        counts["created"] += 1
                    else:
                        issue_id = row["id"]
                        columns = [c for c in _ISSUE_COLUMNS if c != "issue_key"]
                        await self._all(
                            conn,
                            f"""
                            update public.agent_advisor_issues
                            set {", ".join(f"{c} = %s" for c in columns)}, updated_at = now()
                            where id = %s
                            """,
                            tuple(_param(c, new_row.get(c)) for c in columns) + (issue_id,),
                        )
                        counts["updated"] += 1
                        if new_row.get("status") == RESOLVED_VERIFIED and row.get("status") != RESOLVED_VERIFIED:
                            counts["resolved"] += 1
                        if new_row.get("reopen_count", 0) > (row.get("reopen_count") or 0):
                            counts["reopened"] += 1
                    update = result.get("action_update")
                    if update and action is not None:
                        await self._all(
                            conn,
                            """
                            update public.agent_advisor_issue_actions
                            set status = %s, status_reason = %s,
                                result = result || %s, updated_at = now()
                            where id = %s and status = any(%s)
                            """,
                            (
                                update["status"],
                                update.get("status_reason"),
                                Jsonb(to_json_compatible(update.get("result") or {})),
                                action["id"],
                                list(OPEN_ACTION_STATUSES),
                            ),
                        )
                    await self._insert_events(
                        conn, issue_id, result["events"], action_id=action["id"] if action else None
                    )
        finally:
            await conn.close()
        return counts

    # -- reads --------------------------------------------------------------

    async def list_issues(self, *, limit: int = 300) -> list[dict[str, Any]]:
        conn = await self._connect(autocommit=True)
        try:
            return await self._all(
                conn,
                """
                select * from public.agent_advisor_issues
                order by (status = 'RESOLVED_VERIFIED'), last_observed_at desc
                limit %s
                """,
                (limit,),
            )
        finally:
            await conn.close()

    async def get_issue(self, *, issue_id: str) -> dict[str, Any] | None:
        conn = await self._connect(autocommit=True)
        try:
            rows = await self._all(
                conn, "select * from public.agent_advisor_issues where id = %s::uuid", (issue_id,)
            )
        finally:
            await conn.close()
        return rows[0] if rows else None

    async def issue_details(self, *, issue_id: str) -> dict[str, list[dict[str, Any]]]:
        conn = await self._connect(autocommit=True)
        try:
            events = await self._all(
                conn,
                """
                select * from public.agent_advisor_issue_events
                where issue_id = %s::uuid order by created_at desc, id desc limit 200
                """,
                (issue_id,),
            )
            analyses = await self._all(
                conn,
                """
                select * from public.agent_advisor_issue_analyses
                where issue_id = %s::uuid order by created_at desc, id desc limit 20
                """,
                (issue_id,),
            )
            actions = await self._all(
                conn,
                """
                select * from public.agent_advisor_issue_actions
                where issue_id = %s::uuid order by created_at desc, id desc limit 50
                """,
                (issue_id,),
            )
        finally:
            await conn.close()
        return {"events": events, "analyses": analyses, "actions": actions}

    async def latest_analyses(self, *, issue_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        if not issue_ids:
            return {}
        conn = await self._connect(autocommit=True)
        try:
            rows = await self._all(
                conn,
                """
                select * from (
                  select a.*, row_number() over (partition by issue_id order by created_at desc, id desc) as rn
                  from public.agent_advisor_issue_analyses a
                  where issue_id = any(%s::uuid[]) and status = 'valid'
                ) ranked where rn <= 2
                """,
                (issue_ids,),
            )
        finally:
            await conn.close()
        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            grouped.setdefault(str(row["issue_id"]), []).append(row)
        return grouped

    async def open_actions(self, *, issue_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not issue_ids:
            return {}
        conn = await self._connect(autocommit=True)
        try:
            rows = await self._all(
                conn,
                """
                select * from public.agent_advisor_issue_actions
                where issue_id = any(%s::uuid[]) and status = any(%s)
                """,
                (issue_ids, list(OPEN_ACTION_STATUSES)),
            )
        finally:
            await conn.close()
        return {str(row["issue_id"]): row for row in rows}

    async def count_recent_analyses(self, *, issue_id: str, hours: int = 24) -> int:
        conn = await self._connect(autocommit=True)
        try:
            rows = await self._all(
                conn,
                """
                select count(*)::int as n from public.agent_advisor_issue_analyses
                where issue_id = %s::uuid and created_at >= now() - make_interval(hours => %s)
                """,
                (issue_id, hours),
            )
        finally:
            await conn.close()
        return int(rows[0]["n"]) if rows else 0

    # -- analysis marker ----------------------------------------------------

    async def begin_analysis(self, *, issue_id: str, actor: str) -> dict[str, Any]:
        """Mark ANALYZING; refuses a second concurrent analysis."""
        conn = await self._connect()
        try:
            async with conn.transaction():
                rows = await self._all(
                    conn, "select * from public.agent_advisor_issues where id = %s::uuid for update", (issue_id,)
                )
                if not rows:
                    raise AdvisorIssueError("issue_not_found")
                row = rows[0]
                if row["status"] == ANALYZING:
                    raise AdvisorIssueError("analysis_already_running")
                if row["status"] == RESOLVED_VERIFIED:
                    raise AdvisorIssueError("issue_resolved")
                await self._all(
                    conn,
                    """
                    update public.agent_advisor_issues
                    set status = 'ANALYZING', status_before_analysis = %s,
                        analyzing_since = now(), updated_at = now()
                    where id = %s
                    """,
                    (row["status"], row["id"]),
                )
                await self._insert_events(
                    conn,
                    row["id"],
                    [{"event_type": "analysis_started", "actor": actor, "from_status": row["status"],
                      "to_status": ANALYZING, "payload": {}}],
                )
        finally:
            await conn.close()
        return row

    async def finish_analysis(
        self,
        *,
        issue_id: str,
        actor: str,
        analysis: dict[str, Any] | None,
        error: str | None = None,
    ) -> dict[str, Any] | None:
        """Store the analysis (valid or invalid) and restore the status."""
        conn = await self._connect()
        saved = None
        try:
            async with conn.transaction():
                rows = await self._all(
                    conn, "select * from public.agent_advisor_issues where id = %s::uuid for update", (issue_id,)
                )
                if not rows:
                    return None
                row = rows[0]
                if analysis is not None:
                    inserted = await self._all(
                        conn,
                        """
                        insert into public.agent_advisor_issue_analyses (
                          issue_id, evidence_fingerprint, prompt_version, status, analysis,
                          validation, requested_by, provider, model, input_tokens,
                          output_tokens, estimated_cost_usd
                        ) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        returning *
                        """,
                        (
                            row["id"],
                            analysis["evidence_fingerprint"],
                            analysis["prompt_version"],
                            analysis["status"],
                            Jsonb(to_json_compatible(analysis.get("analysis") or {})),
                            Jsonb(to_json_compatible(analysis.get("validation") or {})),
                            analysis.get("requested_by"),
                            analysis["provider"],
                            analysis["model"],
                            int(analysis.get("input_tokens") or 0),
                            int(analysis.get("output_tokens") or 0),
                            analysis.get("estimated_cost_usd") or 0,
                        ),
                    )
                    saved = inserted[0]
                restored = (row["status_before_analysis"] or OPEN) if row["status"] == ANALYZING else row["status"]
                await self._all(
                    conn,
                    """
                    update public.agent_advisor_issues
                    set status = %s, status_before_analysis = null, analyzing_since = null, updated_at = now()
                    where id = %s
                    """,
                    (restored, row["id"]),
                )
                ok = analysis is not None and analysis.get("status") == "valid"
                await self._insert_events(
                    conn,
                    row["id"],
                    [{
                        "event_type": "analysis_completed" if ok else "analysis_failed",
                        "actor": actor,
                        "from_status": ANALYZING,
                        "to_status": restored,
                        "payload": {"analysis_id": str(saved["id"]) if saved else None, "error": error,
                                    "status": (analysis or {}).get("status")},
                    }],
                )
        finally:
            await conn.close()
        return saved

    # -- decisions ----------------------------------------------------------

    async def approve_action(
        self,
        *,
        issue_id: str,
        evidence_fingerprint: str,
        action: dict[str, Any],
        prompt_sha256: str | None,
        operator_id: str,
        operator_email: str | None,
    ) -> tuple[dict[str, Any], bool]:
        """Record one approval of one exact action; idempotent and locked."""
        conn = await self._connect()
        try:
            async with conn.transaction():
                rows = await self._all(
                    conn, "select * from public.agent_advisor_issues where id = %s::uuid for update", (issue_id,)
                )
                if not rows:
                    raise AdvisorIssueError("issue_not_found")
                issue = rows[0]
                existing = await self._all(
                    conn,
                    """
                    select * from public.agent_advisor_issue_actions
                    where issue_id = %s and (status = any(%s) or action_fingerprint = %s)
                    order by created_at desc
                    """,
                    (issue["id"], list(OPEN_ACTION_STATUSES), action["action_fingerprint"]),
                )
                for item in existing:
                    if item["status"] in OPEN_ACTION_STATUSES:
                        if item["action_fingerprint"] == action["action_fingerprint"]:
                            return item, False
                        raise AdvisorIssueError("another_action_is_open")
                    if item["action_fingerprint"] == action["action_fingerprint"] and item["status"] == "rejected":
                        raise AdvisorIssueError("action_rejected_by_operator")
                    if item["action_fingerprint"] == action["action_fingerprint"]:
                        raise AdvisorIssueError(f"action_already_{item['status']}")
                if issue["evidence_fingerprint"] != evidence_fingerprint:
                    raise AdvisorIssueError("stale_evidence")
                if issue["status"] in {RESOLVED_VERIFIED, ANALYZING}:
                    raise AdvisorIssueError(f"issue_{issue['status'].lower()}")
                inserted = await self._all(
                    conn,
                    """
                    insert into public.agent_advisor_issue_actions (
                      issue_id, route, action_fingerprint, evidence_fingerprint, plan,
                      prompt_sha256, status, decided_by, decided_by_email
                    ) values (%s, %s, %s, %s, %s, %s, 'approved', %s::uuid, %s)
                    returning *
                    """,
                    (
                        issue["id"],
                        action["route"],
                        action["action_fingerprint"],
                        evidence_fingerprint,
                        Jsonb(to_json_compatible(action["plan"])),
                        prompt_sha256,
                        operator_id,
                        operator_email,
                    ),
                )
                row = inserted[0]
                await self._all(
                    conn,
                    """
                    update public.agent_advisor_issues
                    set status = %s, status_reason = 'action_approved', updated_at = now()
                    where id = %s
                    """,
                    (FIX_PENDING, issue["id"]),
                )
                await self._insert_events(
                    conn,
                    issue["id"],
                    [{
                        "event_type": "action_approved",
                        "actor": f"operator:{operator_id}",
                        "from_status": issue["status"],
                        "to_status": FIX_PENDING,
                        "payload": {"route": action["route"], "action_fingerprint": action["action_fingerprint"],
                                    "executes": action.get("executes"), "prompt_sha256": prompt_sha256},
                    }],
                    action_id=row["id"],
                )
        finally:
            await conn.close()
        return row, True

    async def update_action(
        self,
        *,
        action_id: Any,
        actor: str,
        fields: dict[str, Any],
        event_type: str,
        issue_status: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        allowed = {
            "status", "status_reason", "result", "evolution_run_id", "candidate_id", "pr_number", "pr_url",
            "pr_state", "pr_merged_at", "merge_commit_sha", "deployed_release_sha", "deployed_at", "next_check_at",
        }
        columns = [c for c in fields if c in allowed]
        conn = await self._connect()
        try:
            async with conn.transaction():
                rows = await self._all(
                    conn,
                    f"""
                    update public.agent_advisor_issue_actions
                    set {", ".join(f"{c} = %s" for c in columns)}, updated_at = now()
                    where id = %s
                    returning *
                    """,
                    tuple(
                        Jsonb(to_json_compatible(fields[c])) if c == "result" else fields[c] for c in columns
                    ) + (action_id,),
                )
                if not rows:
                    return None
                row = rows[0]
                previous = await self._all(
                    conn,
                    "select status from public.agent_advisor_issues where id = %s for update",
                    (row["issue_id"],),
                )
                if issue_status and previous and previous[0]["status"] not in {RESOLVED_VERIFIED, ANALYZING}:
                    await self._all(
                        conn,
                        "update public.agent_advisor_issues set status = %s, status_reason = %s, updated_at = now() where id = %s",
                        (issue_status, fields.get("status_reason"), row["issue_id"]),
                    )
                await self._insert_events(
                    conn,
                    row["issue_id"],
                    [{
                        "event_type": event_type,
                        "actor": actor,
                        "from_status": previous[0]["status"] if previous else None,
                        "to_status": issue_status,
                        "payload": payload or {k: fields[k] for k in columns if k != "result"},
                    }],
                    action_id=row["id"],
                )
        finally:
            await conn.close()
        return row

    async def reject_action(
        self,
        *,
        issue_id: str,
        evidence_fingerprint: str,
        action: dict[str, Any],
        operator_id: str,
        operator_email: str | None,
        reason: str,
    ) -> dict[str, Any]:
        conn = await self._connect()
        try:
            async with conn.transaction():
                rows = await self._all(
                    conn, "select * from public.agent_advisor_issues where id = %s::uuid for update", (issue_id,)
                )
                if not rows:
                    raise AdvisorIssueError("issue_not_found")
                issue = rows[0]
                if issue["evidence_fingerprint"] != evidence_fingerprint:
                    raise AdvisorIssueError("stale_evidence")
                existing = await self._all(
                    conn,
                    "select * from public.agent_advisor_issue_actions where issue_id = %s and action_fingerprint = %s",
                    (issue["id"], action["action_fingerprint"]),
                )
                if existing:
                    if existing[0]["status"] == "rejected":
                        return existing[0]
                    raise AdvisorIssueError(f"action_already_{existing[0]['status']}")
                inserted = await self._all(
                    conn,
                    """
                    insert into public.agent_advisor_issue_actions (
                      issue_id, route, action_fingerprint, evidence_fingerprint, plan,
                      status, status_reason, decided_by, decided_by_email
                    ) values (%s, %s, %s, %s, %s, 'rejected', %s, %s::uuid, %s)
                    returning *
                    """,
                    (
                        issue["id"], action["route"], action["action_fingerprint"], evidence_fingerprint,
                        Jsonb(to_json_compatible(action["plan"])), reason, operator_id, operator_email,
                    ),
                )
                new_status = OPEN if issue["status"] == AWAITING_APPROVAL else issue["status"]
                await self._all(
                    conn,
                    "update public.agent_advisor_issues set status = %s, status_reason = 'action_rejected', updated_at = now() where id = %s",
                    (new_status, issue["id"]),
                )
                await self._insert_events(
                    conn,
                    issue["id"],
                    [{
                        "event_type": "action_rejected",
                        "actor": f"operator:{operator_id}",
                        "from_status": issue["status"],
                        "to_status": new_status,
                        "payload": {"route": action["route"], "action_fingerprint": action["action_fingerprint"],
                                    "reason": reason},
                    }],
                    action_id=inserted[0]["id"],
                )
        finally:
            await conn.close()
        return inserted[0]

    async def rejected_fingerprints(self, *, issue_ids: list[str]) -> dict[str, set[str]]:
        if not issue_ids:
            return {}
        conn = await self._connect(autocommit=True)
        try:
            rows = await self._all(
                conn,
                """
                select issue_id, action_fingerprint from public.agent_advisor_issue_actions
                where issue_id = any(%s::uuid[]) and status = 'rejected'
                """,
                (issue_ids,),
            )
        finally:
            await conn.close()
        grouped: dict[str, set[str]] = {}
        for row in rows:
            grouped.setdefault(str(row["issue_id"]), set()).add(row["action_fingerprint"])
        return grouped

    async def reopen(self, *, issue_id: str, operator_id: str, reason: str) -> dict[str, Any]:
        conn = await self._connect()
        try:
            async with conn.transaction():
                rows = await self._all(
                    conn, "select * from public.agent_advisor_issues where id = %s::uuid for update", (issue_id,)
                )
                if not rows:
                    raise AdvisorIssueError("issue_not_found")
                issue = rows[0]
                if issue["status"] != RESOLVED_VERIFIED and issue["presence"] != PRESENCE_SUPERSEDED:
                    raise AdvisorIssueError("issue_not_closed")
                updated = await self._all(
                    conn,
                    """
                    update public.agent_advisor_issues
                    set status = %s, status_reason = 'reopened_by_operator', resolved_at = null,
                        reopen_count = reopen_count + 1, clean_observation_count = 0,
                        first_clean_at = null, verification = '{}'::jsonb, updated_at = now()
                    where id = %s
                    returning *
                    """,
                    (REOPENED, issue["id"]),
                )
                await self._insert_events(
                    conn,
                    issue["id"],
                    [{
                        "event_type": "reopened",
                        "actor": f"operator:{operator_id}",
                        "from_status": issue["status"],
                        "to_status": REOPENED,
                        "payload": {"reason": reason, "manual": True},
                    }],
                )
        finally:
            await conn.close()
        return updated[0]

    async def due_pull_request_actions(self, *, limit: int = 5) -> list[dict[str, Any]]:
        conn = await self._connect(autocommit=True)
        try:
            return await self._all(
                conn,
                """
                select * from public.agent_advisor_issue_actions
                where route = 'code_change' and status = any(%s) and pr_number is not null
                  and deployed_release_sha is null and next_check_at <= now()
                order by next_check_at limit %s
                """,
                (list(OPEN_ACTION_STATUSES), limit),
            )
        finally:
            await conn.close()

    async def postpone_check(self, *, action_id: Any, seconds: int) -> None:
        conn = await self._connect(autocommit=True)
        try:
            await self._all(
                conn,
                "update public.agent_advisor_issue_actions set next_check_at = now() + %s where id = %s",
                (timedelta(seconds=seconds), action_id),
            )
        finally:
            await conn.close()


__all__ = [
    "AdvisorIssueRepositoryError",
    "PostgresAgentAdvisorIssueRepository",
]
