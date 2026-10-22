// Run: npm test (node --test, no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  currentSynthesis,
  decisionBody,
  droppedClaims,
  filterCounts,
  filterIssues,
  issuePath,
  issueScopeLabel,
  localizedExecutes,
  localizedSteps,
  parsePullRequestNumber,
  previousSynthesis,
  type AdvisorIssue,
} from "./advisor-issues-model.ts";

function issue(overrides: Partial<AdvisorIssue> = {}): AdvisorIssue {
  return {
    id: "6f0c4a3e-0000-4000-8000-000000000001",
    issue_key: "advisor-issue:abc",
    problem_type: "worker_unhealthy",
    problem_kind: "broken_service",
    category: "flow",
    scope: { type: "system", agent_id: null, agent_number: null, lineage: null, component: "tradingcenter-colony.service", symbol: null, strategy_version_id: null },
    status: "AWAITING_APPROVAL",
    status_reason: "action_ready_for_approval",
    presence: "observed",
    bucket: "active",
    severity: "critical",
    evidence_label: "VERIFIED",
    data_completeness: { level: "complete", missing_sections: [], notes: [] },
    route: "service_repair_plan",
    duplicate_of_key: null,
    title: { sv: "t", en: "Worker failed" },
    finding: { code: "worker_unhealthy", detail: { sv: "d", en: "d" }, action: { sv: "a", en: "a" }, evidence: {}, evidence_tier: null },
    linked: {},
    first_observed_at: "2026-10-22T10:00:00+00:00",
    last_observed_at: "2026-10-22T11:00:00+00:00",
    observation_count: 3,
    verification: {},
    resolved_at: null,
    reopen_count: 0,
    evidence_fingerprint: "e".repeat(64),
    proposed_action: {
      route: "service_repair_plan",
      requires_approval: true,
      approvable: true,
      blockers: [],
      executes: "Record your approval",
      steps: [],
      files: [],
      classified_in: "agent_advisor.py: _worker_findings",
      code_repair: null,
      action_fingerprint: "a".repeat(64),
      rejected_by_operator: false,
    },
    open_action: null,
    analysis: { current: null, previous: null },
    buttons: { analyze: true, generate_prompt: true, approve: true, reject: true, link_pull_request: false, reopen: false },
    ...overrides,
  };
}

test("filters separate active, resolved and superseded issues", () => {
  const issues = [
    issue({ id: "a", severity: "warning" }),
    issue({ id: "b", bucket: "resolved", status: "RESOLVED_VERIFIED" }),
    issue({ id: "c", bucket: "superseded" }),
    issue({ id: "d", severity: "critical" }),
  ];
  assert.deepEqual(filterIssues(issues, "active").map((i) => i.id), ["d", "a"]);
  assert.deepEqual(filterIssues(issues, "resolved").map((i) => i.id), ["b"]);
  assert.deepEqual(filterIssues(issues, "superseded").map((i) => i.id), ["c"]);
  assert.equal(filterIssues(issues, "all").length, 4);
  assert.deepEqual(filterCounts(issues), { active: 2, resolved: 1, superseded: 1, all: 4 });
});

test("a decision is bound to the shown action and evidence", () => {
  const body = JSON.parse(decisionBody(issue(), "why"));
  assert.equal(body.action_fingerprint, "a".repeat(64));
  assert.equal(body.evidence_fingerprint, "e".repeat(64));
  assert.equal(body.reason, "why");
  assert.equal(issuePath("x/y", "approve"), "/v1/advisor/issues/x%2Fy/approve");
});

test("pull request input accepts a number or a GitHub URL only", () => {
  assert.equal(parsePullRequestNumber("42"), 42);
  assert.equal(parsePullRequestNumber("#42"), 42);
  assert.equal(parsePullRequestNumber("https://github.com/andre84o/tradingcenter/pull/417"), 417);
  assert.equal(parsePullRequestNumber("abc"), null);
  assert.equal(parsePullRequestNumber("0"), null);
});

test("scope label names the agent or the component", () => {
  assert.equal(issueScopeLabel(issue()), "tradingcenter-colony.service");
  const agent = issue({ scope: { type: "agent", agent_id: "x", agent_number: 3, lineage: "momentum-day", component: null, symbol: "BTC/USD", strategy_version_id: "v" } });
  assert.equal(issueScopeLabel(agent), "#3 momentum-day · BTC/USD");
});

test("dropped AI claims are counted for the warning", () => {
  assert.equal(droppedClaims(null), 0);
  const analysis = {
    id: "a", status: "valid", evidence_fingerprint: "e", model: "m", estimated_cost_usd: 0, created_at: null,
    analysis: {}, validation: { dropped_facts: ["x"], dropped_files: ["y", "z"] },
  };
  assert.equal(droppedClaims(analysis), 3);
});

test("an AI synthesis is current only for the diagnosis it explains", () => {
  const old = { semantic_fingerprint: "old", created_at: "2026-10-21T00:00:00Z" };
  const now = { semantic_fingerprint: "new", created_at: "2026-10-22T00:00:00Z" };
  // Local state from an earlier click is not current after the report changed.
  assert.equal(currentSynthesis("new", null, old), null);
  assert.equal(currentSynthesis("new", now, old), now);
  assert.equal(currentSynthesis("new", null, now), now);
  // Without a report fingerprint nothing can be shown as current.
  assert.equal(currentSynthesis(undefined, now, now), null);
  // The earlier one is offered separately.
  assert.equal(previousSynthesis("new", old, null, null), old);
  assert.equal(previousSynthesis("new", null, now, old), old);
  assert.equal(previousSynthesis("new", null, now, null), null);
});

test("steps and approval text follow the dashboard language", () => {
  const research = issue({
    proposed_action: { ...issue().proposed_action, route: "research_validation", steps: ["Queue recommendation r1 (take_profit_rr decrease)"] },
    linked: { recommendation: { id: "r1", validation_status: "not_queued", evolution_run_id: null, proposed_change: { parameter: "take_profit_rr", direction: "decrease" } } },
  });
  const templates = { research_validation: ["Köa rekommendation {id} ({parameter} {direction})"], service_repair_plan: ["{action}", "Vänta"] };
  assert.deepEqual(localizedSteps(research, templates, "x"), ["Köa rekommendation r1 (take_profit_rr decrease)"]);
  const service = issue({ proposed_action: { ...issue().proposed_action, steps: ["Restart the unit"] } });
  assert.deepEqual(localizedSteps(service, templates, "Starta om tjänsten"), ["Starta om tjänsten", "Vänta"]);
  // A route without templates keeps the backend steps; no steps stay none.
  const other = issue({ proposed_action: { ...issue().proposed_action, route: "unknown_route", steps: ["s"] } });
  assert.deepEqual(localizedSteps(other, templates, ""), ["s"]);
  assert.deepEqual(localizedSteps(issue({ proposed_action: { ...issue().proposed_action, steps: [] } }), templates, ""), []);
  assert.equal(localizedExecutes(service, { service_repair_plan: "Registrerar planen" }), "Registrerar planen");
  assert.equal(localizedExecutes(other, {}), "Record your approval");
});
