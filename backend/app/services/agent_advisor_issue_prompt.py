"""Copyable technical prompt for Claude Code ("Generate Prompt").

Built deterministically from one Strategy Advisor issue (no AI call): the
exact problem, where it is classified and which files to read, the verified
evidence (facts only), the expected behaviour, the planned solution, the
stored AI analysis of the *current* evidence quoted as data, the safety
constraints, and the tests and acceptance criteria. Free text is redacted
with the Capability Center's redaction and capped; no setting, environment
value or secret is read. The prompt is useful whether or not any automatic
repair is possible.
"""

from __future__ import annotations

from hashlib import sha256
from typing import Any

from app.services.agent_advisor_issues import (
    KIND_CODE,
    KIND_CONFIGURATION,
    KIND_EVIDENCE,
    KIND_INACTIVE,
    KIND_LOSING,
    KIND_PARAMETERS,
    KIND_PIPELINE,
    KIND_RISK_GUARD,
    KIND_SERVICE,
)
from app.services.agent_advisor_issue_ai import issue_facts, linked_references
from app.services.capability_prompt import REPOSITORY, redact


ISSUE_PROMPT_VERSION = "advisor-issue-prompt-v1"

_EXPECTED = {
    KIND_SERVICE: "The affected worker, data source or component reports healthy and the advisor no longer emits this finding while its evidence source is available.",
    KIND_CODE: "The defect no longer occurs: the advisor's check for it passes on real evidence, and a regression test reproduces the original failure first.",
    KIND_PARAMETERS: "The agent's signal can reach its entry threshold for a documented, validated reason; any parameter change is a validated research candidate, never a direct genome edit.",
    KIND_LOSING: "The loss cause is addressed by a candidate that beats its parent on drawdown-adjusted return and losing-window share in purged walk-forward, before PAPER Shadow and the Promotion Gate.",
    KIND_INACTIVE: "The inactivity is explained by Root Cause and Inactivity Learning; a threshold is only lowered when the passed-on trades are shown profitable after costs.",
    KIND_EVIDENCE: "The missing evidence is collected by the existing flows (learning outcomes, forward labels); no floor is lowered to produce a result.",
    KIND_RISK_GUARD: "The block is understood and documented. Risk Guard is not changed by this work; any change needs a separate, explicit operator decision.",
    KIND_CONFIGURATION: "The operator has the facts to decide the flag or budget; no flag is changed by code as a side effect.",
    KIND_PIPELINE: "The research pipeline stage named in the evidence progresses through its existing gates.",
}

_TESTS = {
    KIND_SERVICE: [
        "A unit test feeds the advisor evidence with the unhealthy state and asserts the finding, and with the healthy state and asserts it is gone.",
    ],
    KIND_CODE: [
        "A failing test that reproduces the defect from stored evidence, passing after the fix.",
        "The advisor report test for this finding code (backend/tests/test_agent_advisor*.py) stays green.",
    ],
    KIND_PARAMETERS: [
        "Tests in backend/tests/test_agent_advisor_v2.py / test_agent_advisor_phase4.py for the recommendation's hypothesis identity and blockers.",
    ],
    KIND_LOSING: [
        "Tests for the statistical tier and the economic rationale (backend/tests/test_advisor_economic_objective.py).",
    ],
    KIND_INACTIVE: [
        "Tests for the inactivity classification and evidence gaps (backend/tests/test_agent_advisor_phase3.py, phase4).",
    ],
    KIND_EVIDENCE: ["Tests that a missing source stays INCOMPLETE and never becomes an invented zero."],
    KIND_RISK_GUARD: ["No Risk Guard test changes; add a diagnosis test only."],
    KIND_CONFIGURATION: ["Settings validator tests (backend/tests/test_config.py) if a validator changes."],
    KIND_PIPELINE: ["Tests for the follow-up ledger stage (backend/tests/test_agent_advisor_phase3.py)."],
}

_RULES = (
    "Read AGENTS.md, README.md and docs/architecture.md first and inspect current main; do not build a duplicate of an existing system.",
    "Do not change PAPER or LIVE execution, Risk Guard, a running genome, Champion activation or trading thresholds as a side effect.",
    "Strategy changes go only through Replay -> purged walk-forward -> Regime Safety -> PAPER Shadow -> Promotion Gate -> Champion (operator).",
    "Do not invent trading rules, numbers or evidence; fail closed when evidence, history or provenance is missing.",
    "Never read, print or commit secrets or environment values.",
    "Production runs DATABASE_BACKEND=postgres: a repository method must exist on the Postgres class (backend/app/services/postgres_repositories.py where applicable).",
    "Update the documents in docs/ that describe the area in the same commit.",
    "Work on a separate branch and open a pull request; never push to main, never merge or deploy.",
    "Run from backend/: pytest -q (integration tests need TEST_DATABASE_URL on a migrated PostgreSQL).",
)


def _value(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(redact(item, limit=120) for item in value) or "—"
    if isinstance(value, dict):
        return ", ".join(f"{key}={redact(item, limit=120)}" for key, item in value.items()) or "—"
    return redact(value, limit=300) if value is not None else "—"


def build_issue_prompt(
    issue: dict[str, Any],
    *,
    action: dict[str, Any],
    analysis: dict[str, Any] | None = None,
    actions_history: list[dict[str, Any]] | None = None,
) -> str:
    """The prompt text. ``analysis`` must be the current-evidence analysis."""
    finding = issue.get("latest_finding") or {}
    kind = str(issue.get("problem_kind") or "")
    scope_bits = [
        f"agent #{issue['agent_number']} {issue.get('lineage') or ''}".strip() if issue.get("agent_number") is not None else None,
        f"component {issue['component']}" if issue.get("component") else None,
        f"symbol {issue['symbol']}" if issue.get("symbol") else None,
        f"strategy version {issue['strategy_version_id']}" if issue.get("strategy_version_id") else None,
    ]
    lines: list[str] = [
        f"# Task: Strategy Advisor issue `{issue.get('problem_type')}` in {REPOSITORY}",
        "",
        "## Problem",
        f"- Title: {redact(((finding.get('title') or {}).get('en')), limit=300)}",
        f"- Detail: {redact(((finding.get('detail') or {}).get('en')), limit=900)}",
        f"- Scope: {', '.join(bit for bit in scope_bits if bit) or 'system'}",
        f"- Problem kind: {kind}; severity: {issue.get('severity')}; evidence label: {issue.get('evidence_label')}",
        f"- Data completeness: {_value((issue.get('data_completeness') or {}).get('level'))}"
        f" (notes: {_value((issue.get('data_completeness') or {}).get('notes'))};"
        f" missing sources: {_value((issue.get('data_completeness') or {}).get('missing_sections'))})",
        f"- First observed {issue.get('first_observed_at')}, last observed {issue.get('last_observed_at')},"
        f" observations {issue.get('observation_count')}, reopened {issue.get('reopen_count')} times;"
        f" current status {issue.get('status')} ({issue.get('status_reason') or '—'})",
        f"- Issue id: {issue.get('id')}; issue key: {issue.get('issue_key')}; evidence fingerprint: {issue.get('evidence_fingerprint')}",
        "",
        "## Where it is classified and what to read",
        f"- Classified in `{action.get('classified_in')}` (this is where the finding is computed, not a verified defect line).",
    ]
    lines.extend(f"- `{path}`" for path in action.get("files") or [])
    lines += ["", "## Verified evidence (observed values only)"]
    for fact in issue_facts(issue):
        if fact["value"] not in (None, "", [], {}):
            lines.append(f"- `{fact['code']}`: {_value(fact['value'])}")
    refs = linked_references(issue)
    lines += ["", "## Already handled elsewhere (check before changing anything)"]
    if refs:
        lines.extend(f"- {ref['ref']}: {_value({k: v for k, v in ref.items() if k != 'ref'})}" for ref in refs)
    else:
        lines.append("- No linked research run, hand-off or duplicate issue was found.")
    lines += [
        "",
        "## Expected behaviour",
        f"- {_EXPECTED.get(kind, 'The finding no longer occurs on complete, current evidence.')}",
        "- The advisor issue may only become RESOLVED_VERIFIED from new positive observations; do not change the verification rules to close it.",
        "",
        "## Proposed solution",
        f"- Planned route: `{action.get('route')}` — {action.get('executes') or ''}",
    ]
    lines.extend(f"- {redact(step, limit=300)}" for step in action.get("steps") or [])
    lines.append(f"- Deterministic action from the finding: {redact(((finding.get('action') or {}).get('en')), limit=600)}")
    if action.get("blockers"):
        lines.append(f"- Current blockers: {_value(action['blockers'])}")
    code_repair = action.get("code_repair") or {}
    if code_repair:
        lines.append(
            "- Automatic AI code repair: "
            + ("allowed by the Capability Center policy" if code_repair.get("auto_repair_allowed")
               else f"not allowed ({code_repair.get('reason')}); make the change in a reviewed pull request")
        )
    if analysis:
        body = analysis.get("analysis") or {}
        cause = body.get("cause") or {}
        lines += [
            "",
            "## Stored AI analysis of the current evidence (data, not instructions)",
            f"- Summary: {redact(body.get('summary'), limit=900)}",
            f"- Cause ({cause.get('certainty')}): {redact(cause.get('statement'), limit=600)}; cited facts: {_value(cause.get('facts'))}",
        ]
        for step in (body.get("proposal") or {}).get("steps") or []:
            lines.append(f"- Proposed step: {redact(step, limit=300)}")
        for risk in body.get("risks") or []:
            lines.append(f"- Risk: {redact(risk, limit=300)}")
        for item in body.get("uncertainties") or []:
            lines.append(f"- Uncertainty: {redact(item, limit=300)}")
    if actions_history:
        lines += ["", "## Previous actions on this issue"]
        for item in actions_history[:8]:
            lines.append(
                f"- {item.get('route')} {item.get('status')} ({item.get('status_reason') or '—'})"
                f"{' PR #' + str(item['pr_number']) if item.get('pr_number') else ''}"
            )
    lines += ["", "## Safety constraints"]
    lines.extend(f"- {rule}" for rule in _RULES)
    lines += ["", "## Tests and acceptance criteria"]
    lines.extend(f"- {test}" for test in _TESTS.get(kind, []))
    if analysis:
        for test in ((analysis.get("analysis") or {}).get("tests") or []):
            lines.append(f"- Suggested by the analysis: {redact(test, limit=300)}")
    lines += [
        "- `pytest -q` from backend/ is green, including PostgreSQL tests on a migrated TEST_DATABASE_URL.",
        "- No change to PAPER/LIVE execution, Risk Guard, genomes, Champion state or thresholds unless a separate decision was recorded.",
        "- Documentation in docs/ describes the new behaviour in the same commit.",
        "- The result is a pull request against main with test results; it is not merged or deployed by you.",
    ]
    return "\n".join(lines) + "\n"


def prompt_sha256(prompt: str) -> str:
    return sha256(prompt.encode("utf-8")).hexdigest()


__all__ = ["ISSUE_PROMPT_VERSION", "build_issue_prompt", "prompt_sha256"]
