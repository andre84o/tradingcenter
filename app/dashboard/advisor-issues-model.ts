// Strategy Advisor issues: pure data mapping for the issue cards and the
// action calls, plus the rule that keeps an AI synthesis tied to the
// diagnosis it explains. No React and no imports, so `node --test` runs it
// without a bundler (app/dashboard/advisor-issues-model.test.ts).
//
// The backend owns every status (backend/app/services/agent_advisor_issues.py):
// an issue is RESOLVED_VERIFIED only on new positive evidence, approvals are
// authorized server-side (ADVISOR_ISSUE_APPROVER_EMAILS) and bound to the
// exact action and evidence fingerprints. The dashboard only shows buttons
// the backend reports as available.

export const ISSUES_PATH = "/v1/advisor/issues?bucket=all&limit=300";

export const ISSUE_FILTERS = ["active", "resolved", "superseded", "all"] as const;
export type IssueFilter = (typeof ISSUE_FILTERS)[number];

export type IssueStatus =
  | "OPEN"
  | "ANALYZING"
  | "AWAITING_APPROVAL"
  | "FIX_PENDING"
  | "FIX_IN_PROGRESS"
  | "VERIFYING"
  | "RESOLVED_VERIFIED"
  | "REOPENED"
  | "BLOCKED";

export type EvidenceLabel = "VERIFIED" | "OBSERVED" | "HYPOTHESIS" | "INSUFFICIENT_EVIDENCE" | "STALE";

export type LocalText = { sv: string; en: string };

export type IssueAnalysis = {
  id: string;
  status: string;
  evidence_fingerprint: string;
  model: string | null;
  estimated_cost_usd: number | string | null;
  created_at: string | null;
  analysis: {
    summary?: string;
    cause?: { statement: string | null; certainty: "verified" | "probable" | "unknown"; facts: string[] };
    already_handled?: { handled: boolean; references: string[]; explanation: string | null };
    proposal?: { steps: string[]; files: string[]; agrees_with_route: boolean; route_comment: string | null };
    risks?: string[];
    uncertainties?: string[];
    tests?: string[];
    acceptance_criteria?: string[];
  };
  validation: {
    dropped_facts?: string[];
    dropped_references?: string[];
    dropped_files?: string[];
    certainty_capped?: boolean;
    unsupported_certainty_wording?: boolean;
    handled_claim_without_reference?: boolean;
  };
};

export type IssueAction = {
  id: string;
  route: string;
  status: string;
  status_reason: string | null;
  action_fingerprint: string;
  decided_by_email: string | null;
  decided_at: string | null;
  evolution_run_id: string | null;
  candidate_id: string | null;
  pr_number: number | null;
  pr_url: string | null;
  pr_state: string | null;
  pr_merged_at: string | null;
  deployed_release_sha: string | null;
  merge_allowed: false;
};

export type AdvisorIssue = {
  id: string;
  issue_key: string;
  problem_type: string;
  problem_kind: string;
  category: string;
  scope: {
    type: "agent" | "system";
    agent_id: string | null;
    agent_number: number | null;
    lineage: string | null;
    component: string | null;
    symbol: string | null;
    strategy_version_id: string | null;
  };
  status: IssueStatus;
  status_reason: string | null;
  presence: string;
  bucket: "active" | "resolved" | "superseded";
  severity: "critical" | "warning" | "info";
  evidence_label: EvidenceLabel;
  data_completeness: { level: string; missing_sections: string[]; notes: string[] };
  route: string;
  duplicate_of_key: string | null;
  title: LocalText;
  finding: { code: string; detail: LocalText; action: LocalText; evidence: Record<string, unknown>; evidence_tier: string | null };
  linked: {
    recommendation?: {
      id: string;
      validation_status: string | null;
      evolution_run_id: string | null;
      proposed_change?: { parameter?: string | null; direction?: string | null } | null;
    } | null;
    inactivity_hand_off?: { status: string | null; reason: string | null } | null;
    duplicate_of_key?: string | null;
  };
  first_observed_at: string | null;
  last_observed_at: string | null;
  observation_count: number;
  verification: {
    basis?: string;
    clean_observations?: number;
    required_clean_observations?: number;
    verified_at?: string;
  };
  resolved_at: string | null;
  reopen_count: number;
  evidence_fingerprint: string;
  proposed_action: {
    route: string;
    requires_approval: boolean;
    approvable: boolean;
    blockers: string[];
    executes: string | null;
    steps: string[];
    files: string[];
    classified_in: string;
    code_repair: { auto_repair_allowed: boolean; reason: string | null } | null;
    /** What "Approve Fix" does (backend): queue research validation, record a
     *  manual code fix (prompt + reviewed PR) or a manual decision. */
    approval_effect?: string;
    /** Always false today: no advisor issue is inside the AI repair policy. */
    starts_ai_repair?: boolean;
    action_fingerprint: string;
    rejected_by_operator: boolean;
  };
  open_action: IssueAction | null;
  analysis: { current: IssueAnalysis | null; previous: IssueAnalysis | null };
  buttons: {
    analyze: boolean;
    generate_prompt: boolean;
    approve: boolean;
    reject: boolean;
    link_pull_request: boolean;
    reopen: boolean;
  };
};

export type IssuesResponse = {
  available: boolean;
  reason?: string;
  issues: AdvisorIssue[];
  summary: { buckets: Record<string, number>; statuses: Record<string, number>; total: number };
  permissions?: {
    can_decide: boolean;
    approvers_configured: boolean;
    ai_enabled: boolean;
    validation_queue_enabled: boolean;
    issue_sync_enabled: boolean;
    pull_request_tracking: boolean;
  };
};

export type IssueEvent = {
  id: number;
  event_type: string;
  actor: string;
  from_status: string | null;
  to_status: string | null;
  payload: Record<string, unknown>;
  created_at: string | null;
};

const SEVERITY_ORDER: Record<string, number> = { critical: 0, warning: 1, info: 2 };
const STATUS_ORDER: Record<string, number> = {
  AWAITING_APPROVAL: 0,
  REOPENED: 1,
  OPEN: 2,
  BLOCKED: 3,
  ANALYZING: 4,
  FIX_PENDING: 5,
  FIX_IN_PROGRESS: 6,
  VERIFYING: 7,
  RESOLVED_VERIFIED: 8,
};

/** Issues of one filter, most actionable first. */
export function filterIssues(issues: AdvisorIssue[], filter: IssueFilter): AdvisorIssue[] {
  return issues
    .filter((issue) => filter === "all" || issue.bucket === filter)
    .slice()
    .sort(
      (a, b) =>
        (SEVERITY_ORDER[a.severity] ?? 9) - (SEVERITY_ORDER[b.severity] ?? 9) ||
        (STATUS_ORDER[a.status] ?? 9) - (STATUS_ORDER[b.status] ?? 9) ||
        String(b.last_observed_at ?? "").localeCompare(String(a.last_observed_at ?? "")),
    );
}

export function filterCounts(issues: AdvisorIssue[]): Record<IssueFilter, number> {
  const counts: Record<IssueFilter, number> = { active: 0, resolved: 0, superseded: 0, all: issues.length };
  for (const issue of issues) counts[issue.bucket] += 1;
  return counts;
}

export type ChipTone = "neg" | "warn" | "pos" | "accent" | "neutral";

export const STATUS_TONE: Record<IssueStatus, ChipTone> = {
  OPEN: "warn",
  ANALYZING: "accent",
  AWAITING_APPROVAL: "warn",
  FIX_PENDING: "accent",
  FIX_IN_PROGRESS: "accent",
  VERIFYING: "accent",
  RESOLVED_VERIFIED: "pos",
  REOPENED: "neg",
  BLOCKED: "neg",
};

export const LABEL_TONE: Record<EvidenceLabel, ChipTone> = {
  VERIFIED: "pos",
  OBSERVED: "accent",
  HYPOTHESIS: "neutral",
  INSUFFICIENT_EVIDENCE: "warn",
  STALE: "warn",
};

export const issuePath = (id: string, action?: string) =>
  `/v1/advisor/issues/${encodeURIComponent(id)}${action ? `/${action}` : ""}`;

/** Body of an approval or rejection: bound to exactly what the card shows. */
export function decisionBody(issue: AdvisorIssue, reason = ""): string {
  return JSON.stringify({
    action_fingerprint: issue.proposed_action.action_fingerprint,
    evidence_fingerprint: issue.evidence_fingerprint,
    reason,
  });
}

export function parsePullRequestNumber(input: string): number | null {
  const text = input.trim();
  const match = text.match(/(?:\/pull\/|#)?(\d+)\/?$/);
  if (!match) return null;
  const value = Number(match[1]);
  return Number.isInteger(value) && value > 0 ? value : null;
}

export function issueScopeLabel(issue: AdvisorIssue): string {
  const scope = issue.scope;
  if (scope.type === "agent") {
    return `${scope.agent_number !== null ? `#${scope.agent_number} ` : ""}${scope.lineage ?? "agent"}${scope.symbol ? ` · ${scope.symbol}` : ""}`;
  }
  return scope.component ?? "system";
}

/**
 * The steps of the proposed action in the dashboard language. The backend's
 * steps are English; the route's templates are filled with the same values
 * ({id}, {parameter}, {direction} from the linked recommendation, {action}
 * from the finding's own, already translated, action text). A route without
 * templates keeps the backend steps.
 */
export function localizedSteps(
  issue: AdvisorIssue,
  templates: Record<string, readonly string[]>,
  findingAction: string,
): string[] {
  const route = issue.proposed_action.route;
  const own = templates[route];
  if (issue.proposed_action.steps.length === 0) return [];
  if (!own) return issue.proposed_action.steps;
  const rec = issue.linked?.recommendation;
  const values: Record<string, string> = {
    id: rec?.id ?? "",
    parameter: rec?.proposed_change?.parameter ?? "",
    direction: (rec?.proposed_change?.direction ?? "").replace(/_/g, " "),
    action: findingAction,
  };
  return own.map((template) => template.replace(/\{(\w+)\}/g, (_match, key: string) => values[key] ?? ""));
}

/** The route's own "what approval does" text, or the backend's as fallback. */
export function localizedExecutes(issue: AdvisorIssue, texts: Record<string, string>): string | null {
  return texts[issue.proposed_action.route] ?? issue.proposed_action.executes;
}

/** A dropped-claim count for the AI analysis warning. */
export function droppedClaims(analysis: IssueAnalysis | null): number {
  if (!analysis) return 0;
  const v = analysis.validation ?? {};
  return (v.dropped_facts?.length ?? 0) + (v.dropped_references?.length ?? 0) + (v.dropped_files?.length ?? 0);
}

// ---------------------------------------------------------------------------
// AI synthesis of the report: current vs previous
// ---------------------------------------------------------------------------

export type SynthesisLike = { semantic_fingerprint?: string | null; created_at?: string | null };

/**
 * The synthesis that describes this exact diagnosis, or null. A result kept
 * in local state (from the "Explain with AI" click) counts only while its
 * fingerprint equals the report's; a synthesis of an earlier diagnosis is
 * never returned as current.
 */
export function currentSynthesis<T extends SynthesisLike>(
  reportFingerprint: string | null | undefined,
  attached: T | null | undefined,
  local: T | null | undefined,
): T | null {
  if (!reportFingerprint) return null;
  for (const candidate of [local, attached]) {
    if (candidate && candidate.semantic_fingerprint === reportFingerprint) return candidate;
  }
  return null;
}

/** The newest synthesis of an earlier diagnosis, kept apart from current. */
export function previousSynthesis<T extends SynthesisLike>(
  reportFingerprint: string | null | undefined,
  attachedPrevious: T | null | undefined,
  attached: T | null | undefined,
  local: T | null | undefined,
): T | null {
  const candidates = [local, attached, attachedPrevious].filter(
    (item): item is T => Boolean(item && item.semantic_fingerprint !== reportFingerprint),
  );
  candidates.sort((a, b) => String(b.created_at ?? "").localeCompare(String(a.created_at ?? "")));
  return candidates[0] ?? null;
}
