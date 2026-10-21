// Run: npm test (node --test, no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  BUCKETS,
  analyzePath,
  approvalBody,
  canAnalyze,
  canApproveRepair,
  caseStatusList,
  factText,
  filterIssues,
  postRequest,
  repairPath,
  spentUsd,
  type CapabilityIssue,
  type RepairSettings,
} from "./capability-center-model.ts";

const REPAIR: RepairSettings = {
  analysis_enabled: true,
  agent_enabled: true,
  budget_usd: 5,
  max_analyses_per_issue_per_day: 3,
  available: true,
};

function issue(overrides: Partial<CapabilityIssue> = {}): CapabilityIssue {
  return {
    id: "issue:0123456789abcdef",
    feature_key: "support_target_reached",
    feature_name: "support target reached",
    problem: {
      class: "registry_mapping",
      cause_code: "builder_registry_disagreement",
      certainty: "probable",
      severity: "high",
      impact_code: "blocks_candidate_research_validation",
      hypotheses: [],
    },
    action: { code: "investigate_builder_registry", auto_repair_allowed_by_class: true, prompt_recommended: true },
    workflow: { status: "needs_external_development", bucket: "needs_you", owner: "developer", waiting_on: "developer_investigation", automatic: false },
    verification_code: "gap_reobserved_resolved",
    evidence_fingerprint: "e1",
    facts: [],
    status_counts: { needs_external_development: 1 },
    case_count: 1,
    source_labels: [],
    stale: false,
    updated_at: null,
    cases: [],
    ...overrides,
  };
}

const analysis = {
  id: "a1",
  status: "valid",
  evidence_fingerprint: "e1",
  summary: "s",
  root_cause: null,
  root_cause_certainty: "probable" as const,
  plan: {},
  plan_fingerprint: "p1",
  plan_decision: null,
  supported_facts: [],
  side_effects: [],
  needs_more_info: false,
  missing_info: [],
  risk: "low",
  scope: "small",
  validation: {},
  provider: "deepseek",
  model: "deepseek-flash",
  estimated_cost_usd: "0.0004",
  trigger: "operator",
  created_at: null,
};

const assessment = {
  recommendation: "auto_repair" as const,
  auto_repair_eligible: true,
  agent_configured: true,
  reasons: [],
  budget_usd: 5,
  cost_estimate_reliable: false,
  allowed_paths: [],
  forbidden_paths: [],
  allowed_tools: [],
  max_changed_files: 6,
};

test("approval body carries exactly the shown plan and evidence", () => {
  assert.equal(approvalBody(issue()), null);
  assert.deepEqual(approvalBody(issue({ analysis })), {
    analysis_id: "a1",
    plan_fingerprint: "p1",
    evidence_fingerprint: "e1",
  });
});

test("Godkänn AI-fix only for an offered, eligible, unrejected plan", () => {
  const offered = issue({
    analysis,
    assessment,
    workflow: { ...issue().workflow, status: "repair_offered", bucket: "needs_you" },
  });
  assert.equal(canApproveRepair(offered), true);
  assert.equal(canApproveRepair({ ...offered, analysis: { ...analysis, plan_decision: "rejected" } }), false);
  assert.equal(canApproveRepair({ ...offered, assessment: { ...assessment, agent_configured: false } }), false);
  assert.equal(canApproveRepair({ ...offered, workflow: { ...offered.workflow, status: "repair_approved" } }), false);
});

test("analysis is offered once, not for resolved issues", () => {
  assert.equal(canAnalyze(issue(), REPAIR), true);
  assert.equal(canAnalyze(issue({ analysis }), REPAIR), false);
  assert.equal(canAnalyze(issue(), { ...REPAIR, available: false }), false);
  assert.equal(canAnalyze(issue({ problem: { ...issue().problem, class: "resolved" } }), REPAIR), false);
});

test("filters by bucket and lists every bucket once", () => {
  const items = [issue(), issue({ id: "b", workflow: { ...issue().workflow, bucket: "blocked" } })];
  assert.equal(filterIssues(items, null).length, 2);
  assert.equal(filterIssues(items, "blocked").length, 1);
  assert.equal(new Set(BUCKETS).size, 7);
});

test("spent cost sums analysis and agent cost, null when unknown", () => {
  assert.equal(spentUsd(issue()), null);
  assert.equal(spentUsd(issue({ analysis })), 0.0004);
});

test("fact values render as readable text", () => {
  assert.equal(factText({ status: "verified", kind: null }), "status=verified");
  assert.equal(factText(["a", "b"]), "a, b");
  assert.equal(factText(false), "false");
});

test("case status list follows case order", () => {
  const i = issue({
    status_counts: { closed_no_action: 1, awaiting_approval: 2 },
    cases: [
      { workflow: { status: "awaiting_approval" } },
      { workflow: { status: "closed_no_action" } },
    ] as unknown as CapabilityIssue["cases"],
  });
  assert.deepEqual(caseStatusList(i).map((s) => s.status), ["awaiting_approval", "closed_no_action"]);
});

test("paths encode the issue id and POSTs carry the token", () => {
  assert.equal(repairPath("issue:ab"), "/v1/research/capability-notices/issue%3Aab/repair");
  assert.equal(analyzePath("issue:ab"), "/v1/research/capability-notices/issue%3Aab/analyze");
  const init = postRequest("tok", { a: 1 });
  assert.equal(init.method, "POST");
  assert.equal((init.headers as Record<string, string>).Authorization, "Bearer tok");
  assert.equal(init.body, JSON.stringify({ a: 1 }));
});
