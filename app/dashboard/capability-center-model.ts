// Capability Center: pure data mapping for the issue cards, the detail popup
// and the action calls. No React and no imports, so `node --test` runs it
// without a bundler (app/dashboard/capability-center-model.test.ts).
//
// The backend owns the diagnosis (backend/app/services/capability_diagnosis.py):
// every status is proven by stored evidence. The dashboard only renders the
// returned codes through app/i18n and calls four endpoints: the read-only
// list and detail, "Generera prompt" (deterministic, no AI), "Analysera med
// AI" (one cached, budget-guarded call) and "Godkänn AI-fix" (one bound
// repair job; never a merge or a deployment).

export const CAPABILITY_PATH = "/v1/research/capability-notices?limit=100";

export const BUCKETS = ["new", "needs_you", "working", "pr", "blocked", "resolved", "closed"] as const;
export type Bucket = (typeof BUCKETS)[number];

export type Certainty = "verified" | "probable" | "unknown";

export type Fact = { code: string; value: unknown };

export type Workflow = {
  status: string;
  bucket: Bucket;
  owner: string;
  waiting_on: string;
  /** Stored reason code behind the wait, e.g. why remediation was blocked. */
  reason?: string | null;
  script?: string | null;
  automatic: boolean;
  retries_enabled?: boolean;
  attempts?: number | null;
  max_attempts?: number | null;
  approval_current?: boolean | null;
  active_job?: {
    kind: string;
    id: string | null;
    status: string;
    stage?: string | null;
    leased: boolean;
    worker_id?: string | null;
    lease_until?: string | null;
    since?: string | null;
  } | null;
};

export type Problem = {
  class: string;
  cause_code: string;
  certainty: Certainty;
  severity: "none" | "low" | "medium" | "high";
  impact_code: string;
  hypotheses: { code: string; certainty: Certainty }[];
};

export type CapabilityCase = {
  id: string;
  candidate_id: string | null;
  candidate_title: string | null;
  candidate_status: string | null;
  source_id: string | null;
  source_label: string | null;
  source_url: string | null;
  feature_key: string;
  problem: Problem;
  facts: Fact[];
  workflow: Workflow;
  stale: boolean;
  first_seen_at: string | null;
  last_seen_at: string | null;
  updated_at: string | null;
  evidence_fingerprint: string;
  technical: Record<string, unknown>;
};

export type Analysis = {
  id: string;
  status: string;
  evidence_fingerprint: string;
  summary: string | null;
  root_cause: string | null;
  root_cause_certainty: Certainty | null;
  plan: { steps?: string[]; files?: string[]; tests?: string[]; reuse?: string[] };
  plan_fingerprint: string | null;
  plan_decision: string | null;
  supported_facts: string[];
  side_effects: string[];
  needs_more_info: boolean;
  missing_info: string[];
  risk: string | null;
  scope: string | null;
  validation: { dropped_facts?: string[]; dropped_files?: string[]; certainty_capped?: boolean };
  provider: string | null;
  model: string | null;
  estimated_cost_usd: string;
  trigger: string | null;
  created_at: string | null;
};

export type Assessment = {
  recommendation: "auto_repair" | "prompt";
  auto_repair_eligible: boolean;
  agent_configured: boolean;
  reasons: string[];
  budget_usd: number;
  cost_estimate_reliable: boolean;
  allowed_paths: string[];
  forbidden_paths: string[];
  allowed_tools: string[];
  max_changed_files: number;
};

export type Repair = {
  id: string;
  status: string;
  workflow_status: string | null;
  status_reason: string | null;
  agent: string;
  branch: string | null;
  workflow_run_url: string | null;
  pr_number: number | null;
  pr_url: string | null;
  pr_state: string | null;
  changed_files: string[];
  tests: { passed?: boolean; summary?: string; exit_code?: number; command?: string };
  attempt_count: number | null;
  max_attempts: number | null;
  budget_usd: string | null;
  agent_cost_usd: string | null;
  base_commit: string | null;
  merge_commit_sha: string | null;
  deployed_release_sha: string | null;
  approved_at: string | null;
  merged_at: string | null;
  deployed_at: string | null;
  verified_at: string | null;
  error: string | null;
};

export type CapabilityIssue = {
  id: string;
  feature_key: string;
  feature_name: string;
  feature_name_sv?: string;
  problem: Problem;
  action: { code: string; auto_repair_allowed_by_class: boolean; prompt_recommended: boolean };
  workflow: Workflow;
  verification_code: string;
  evidence_fingerprint: string;
  facts: Fact[];
  status_counts: Record<string, number>;
  case_count: number;
  source_labels: string[];
  stale: boolean;
  updated_at: string | null;
  cases: CapabilityCase[];
  analysis?: Analysis | null;
  assessment?: Assessment | null;
  repair?: Repair | null;
};

export type CapabilitySummary = {
  total: number;
  case_total: number;
  overview: Record<Bucket, number>;
  case_overview: Record<Bucket, number>;
  stale: number;
};

export type RepairSettings = {
  analysis_enabled: boolean;
  agent_enabled: boolean;
  budget_usd: number;
  max_analyses_per_issue_per_day: number;
  available: boolean;
};

export type CapabilityPayload = {
  enabled?: boolean;
  notices: CapabilityIssue[];
  summary: CapabilitySummary;
  repair?: RepairSettings;
};

export type IssueDetail = {
  issue: CapabilityIssue;
  repair: RepairSettings;
  repair_jobs: Repair[];
  events: { id: number; event_type: string; actor: string; job_id: string | null; payload: Record<string, unknown>; created_at: string }[];
};

const enc = (id: string) => encodeURIComponent(id);

export const issuePath = (id: string) => `/v1/research/capability-notices/${enc(id)}`;
export const promptPath = (id: string) => `${issuePath(id)}/prompt`;
export const analyzePath = (id: string) => `${issuePath(id)}/analyze`;
export const repairPath = (id: string) => `${issuePath(id)}/repair`;
export const rejectPlanPath = (id: string) => `${issuePath(id)}/reject-plan`;

export function postRequest(token: string, body?: unknown): RequestInit {
  return {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
  };
}

/** The body of "Godkänn AI-fix": exactly the plan and evidence shown. */
export function approvalBody(issue: CapabilityIssue): { analysis_id: string; plan_fingerprint: string; evidence_fingerprint: string } | null {
  const a = issue.analysis;
  if (!a?.id || !a.plan_fingerprint) return null;
  return { analysis_id: a.id, plan_fingerprint: a.plan_fingerprint, evidence_fingerprint: issue.evidence_fingerprint };
}

/** "Godkänn AI-fix" is shown only for an offered, current, eligible plan. */
export function canApproveRepair(issue: CapabilityIssue): boolean {
  return (
    issue.workflow.status === "repair_offered" &&
    !!issue.assessment?.auto_repair_eligible &&
    !!issue.assessment?.agent_configured &&
    issue.analysis?.plan_decision !== "rejected" &&
    approvalBody(issue) !== null
  );
}

/** "Analysera med AI" is offered when no current analysis exists. */
export function canAnalyze(issue: CapabilityIssue, repair: RepairSettings | undefined): boolean {
  return !!repair?.analysis_enabled && !!repair?.available && !issue.analysis && issue.problem.class !== "resolved";
}

/** Issues in one overview bucket (null: all). */
export function filterIssues(issues: CapabilityIssue[], bucket: Bucket | null): CapabilityIssue[] {
  return bucket ? issues.filter((i) => i.workflow.bucket === bucket) : issues;
}

export type Tone = "neg" | "warn" | "pos" | "info" | "neutral";

export function bucketTone(bucket: Bucket): Tone {
  switch (bucket) {
    case "blocked":
      return "neg";
    case "needs_you":
      return "warn";
    case "working":
    case "pr":
      return "info";
    case "resolved":
      return "pos";
    default:
      return "neutral";
  }
}

/** The AI cost shown on a card: analysis plus agent cost, when known. */
export function spentUsd(issue: CapabilityIssue): number | null {
  const parts = [issue.analysis?.estimated_cost_usd, issue.repair?.agent_cost_usd]
    .map((v) => (v === null || v === undefined ? null : Number(v)))
    .filter((v): v is number => v !== null && Number.isFinite(v));
  return parts.length ? parts.reduce((a, b) => a + b, 0) : null;
}

/** A fact value as short readable text (objects as key=value pairs). */
export function factText(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (Array.isArray(value)) return value.map(factText).join(", ");
  if (typeof value === "object") {
    return Object.entries(value as Record<string, unknown>)
      .filter(([, v]) => v !== null && v !== undefined && v !== "")
      .map(([k, v]) => `${k}=${factText(v)}`)
      .join(", ");
  }
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

/** Counts per status of an issue's cases, most actionable first. */
export function caseStatusList(issue: CapabilityIssue): { status: string; n: number }[] {
  const order = issue.cases.map((c) => c.workflow.status);
  return Object.entries(issue.status_counts)
    .map(([status, n]) => ({ status, n }))
    .sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status));
}
