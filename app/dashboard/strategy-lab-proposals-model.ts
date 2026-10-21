// Strategy Lab AI proposals: pure data mapping for GET /v1/strategy-lab/proposals
// and the decision calls. No React and no imports, so `node --test` runs it
// without a bundler (app/dashboard/strategy-lab-proposals-model.test.ts).
//
// The backend owns every status and permission
// (backend/app/services/strategy_lab_proposals.py): the dashboard only
// groups proposals into the workflow sections and shows a button when the
// backend says it may be used (can_approve, can_reject, ...). A proposal is
// a hypothesis until the Research Hub has tested it; nothing here turns a
// result into a claim that a strategy is good.

export const STRATEGY_LAB_PROPOSALS_PATH = "/v1/strategy-lab/proposals";

export type ProposalStatus =
  | "proposed"
  | "approved"
  | "building"
  | "ready_for_test"
  | "rejected"
  | "duplicate"
  | "build_failed"
  | "needs_capability"
  | "awaiting_code_approval"
  | "code_work_approved";

export type SpecRule = {
  feature: string;
  operator: string;
  value?: unknown;
  compare_to?: string;
  timeframe: "signal" | number;
  unresolved?: boolean;
};

export type SpecRisk = {
  stop: { type: "atr"; atr_multiple: number } | { type: "percent"; percent: number };
  take_profit_rr: number | null;
  max_hold_hours: number;
  trailing_stop: { atr_multiple: number; activation_r: number | null } | null;
  breakeven: { trigger_r: number; offset_r: number } | null;
  partial_exit: { trigger_r: number; fraction: number } | null;
};

export type EvidenceRef = { ref: string; note: string; item?: Record<string, unknown> | null };

export type BuiltTimeframe = {
  timeframe_minutes: number;
  timeframe: string;
  spec_version: string;
  profile_key: string;
  candidate_id: string;
  strategy_full_name?: string | null;
  strategy_number?: number | null;
  testable_symbols: string[];
  missing_data: string[];
  data_checked: boolean;
};

export type LabTestResult = {
  trade_count?: number | null;
  net_pnl_usd?: string | null;
  return_pct?: string | null;
  win_rate_pct?: string | null;
  max_drawdown_pct?: string | null;
  evidence_level?: string | null;
  rejection_reason?: string | null;
};

export type LabTest = {
  job_id: string;
  profile: string;
  timeframe: number;
  symbols: string[];
  step: number | null;
  holdout?: boolean;
  test_period: { start: string; end: string } | null;
  status: string;
  result: LabTestResult | null;
  comparable: boolean;
  tested_on_same_data: number | null;
  can_run_next_step?: boolean;
};

export type LabProposal = {
  id: string;
  status: ProposalStatus;
  name: string;
  summary: string;
  why: string;
  risk_management: string | null;
  symbols: string[];
  timeframes: number[];
  timeframe_labels: string[];
  indicators: string[];
  spec: { entry_rules: SpecRule[]; exit_rules: SpecRule[]; risk: SpecRisk } | null;
  market_conditions: { intended?: string[]; risky?: string[] };
  supporting_evidence: EvidenceRef[];
  contradicting_evidence: EvidenceRef[];
  similar_to: { kind: string; id: string; name: string | null; status: string | null; similarity: number }[];
  revisit: { ref: string; what_changed: string } | null;
  duplicate_of: string | null;
  complexity: string | null;
  capability_analysis: {
    missing?: string[];
    analysis?: { feature: string; gap_code?: string | null; status?: string | null }[] | null;
    complexity?: string;
    estimated_code_cost_usd?: string;
    prompt?: string;
    approval_note?: string;
  } | null;
  estimated_code_cost_usd: string | null;
  provider: string | null;
  model: string | null;
  created_at: string | null;
  decided_at: string | null;
  decided_by_email: string | null;
  decision_reason: string | null;
  build_attempts: number;
  build_error: string | null;
  build: { lineage: string; version: number; candidates: BuiltTimeframe[] } | null;
  hypothesis_only: boolean;
  can_approve: boolean;
  can_reject: boolean;
  can_retry_build: boolean;
  can_approve_code_work: boolean;
  tests?: { tests: LabTest[]; finished: number; positive: number };
};

export type DiscoveryRun = {
  id: string;
  status: "running" | "completed" | "skipped" | "failed";
  trigger: string;
  skip_reason: string | null;
  error: string | null;
  ai_calls: number | null;
  model: string | null;
  estimated_cost_usd: string;
  proposals_created: number | null;
  duplicates: number | null;
  invalid: number | null;
  started_at: string | null;
  finished_at: string | null;
};

export type Lesson = { ref: string; worked: string; failed: string; next: string; item?: Record<string, unknown> | null };

export type ProposalsResponse = {
  proposals: LabProposal[];
  research_hub_available: boolean;
  can_decide: boolean;
  approvers_configured: boolean;
  discovery: {
    enabled: boolean;
    interval_hours: number;
    max_proposals_per_run: number;
    max_open_proposals: number;
    daily_cost_limit_usd: string;
    cost_today_usd: string;
    runs: DiscoveryRun[];
    lessons: Lesson[];
  };
};

export type WorkflowSection = "proposals" | "inProgress" | "ready" | "results" | "closed";

const IN_PROGRESS: ProposalStatus[] = [
  "approved",
  "building",
  "build_failed",
  "needs_capability",
  "awaiting_code_approval",
  "code_work_approved",
];

/** Which workflow section a proposal belongs to. A built strategy moves to
 *  "results" once one of its Research Hub tests has finished. */
export function sectionOf(p: Pick<LabProposal, "status" | "tests">): WorkflowSection {
  if (p.status === "proposed") return "proposals";
  if (IN_PROGRESS.includes(p.status)) return "inProgress";
  if (p.status === "ready_for_test") return (p.tests?.finished ?? 0) > 0 ? "results" : "ready";
  return "closed";
}

export function groupProposals(list: LabProposal[]): Record<WorkflowSection, LabProposal[]> {
  const out: Record<WorkflowSection, LabProposal[]> = { proposals: [], inProgress: [], ready: [], results: [], closed: [] };
  for (const p of list) out[sectionOf(p)].push(p);
  return out;
}

export type Tone = "pos" | "neg" | "warn" | "accent" | "neutral";

export function statusTone(status: ProposalStatus | string): Tone {
  switch (status) {
    case "ready_for_test":
      return "pos";
    case "proposed":
    case "approved":
    case "building":
    case "code_work_approved":
      return "accent";
    case "needs_capability":
    case "awaiting_code_approval":
      return "warn";
    case "build_failed":
    case "rejected":
      return "neg";
    default:
      return "neutral";
  }
}

function timeframeLabel(minutes: number): string {
  if (minutes % 1440 === 0) return `${minutes / 1440}d`;
  if (minutes % 60 === 0) return `${minutes / 60}h`;
  return `${minutes}m`;
}

const OPERATORS: Record<string, string> = { gt: ">", gte: "≥", lt: "<", lte: "≤", eq: "=" };

/** "rsi_14 between 55 and 70 (signal)", "close_price > ema_200 (4h)". The
 *  words come from the caller so both languages read naturally. */
export function ruleText(rule: SpecRule, words: { between: string; and: string; signal: string }): string {
  const tf = rule.timeframe === "signal" ? words.signal : timeframeLabel(Number(rule.timeframe));
  let body: string;
  if (rule.compare_to) body = `${rule.feature} ${OPERATORS[rule.operator] ?? rule.operator} ${rule.compare_to}`;
  else if (rule.operator === "between" && Array.isArray(rule.value))
    body = `${rule.feature} ${words.between} ${rule.value[0]} ${words.and} ${rule.value[1]}`;
  else body = `${rule.feature} ${OPERATORS[rule.operator] ?? rule.operator} ${String(rule.value)}`;
  return `${body} (${tf})`;
}

/** The risk block as short facts; the caller translates the labels. */
export function riskFacts(risk: SpecRisk | null | undefined): { key: string; value: string }[] {
  if (!risk) return [];
  const facts = [
    {
      key: "stop",
      value: risk.stop.type === "atr" ? `${risk.stop.atr_multiple} × ATR(14)` : `${risk.stop.percent} %`,
    },
    { key: "target", value: risk.take_profit_rr === null ? "—" : `${risk.take_profit_rr} R` },
    { key: "maxHold", value: `${risk.max_hold_hours} h` },
  ];
  if (risk.trailing_stop)
    facts.push({
      key: "trailing",
      value:
        `${risk.trailing_stop.atr_multiple} × ATR` +
        (risk.trailing_stop.activation_r ? ` (≥ ${risk.trailing_stop.activation_r} R)` : ""),
    });
  if (risk.breakeven) facts.push({ key: "breakeven", value: `${risk.breakeven.trigger_r} R → +${risk.breakeven.offset_r} R` });
  if (risk.partial_exit)
    facts.push({ key: "partial", value: `${Math.round(risk.partial_exit.fraction * 100)} % @ ${risk.partial_exit.trigger_r} R` });
  return facts;
}

function toNumber(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? n : null;
}

/** A finished test's headline figures (null when the test has none). */
export function testFigures(test: Pick<LabTest, "result" | "status">) {
  const r = test.result ?? null;
  return {
    finished: test.status === "completed" || test.status === "rejected",
    trades: r ? toNumber(r.trade_count) : null,
    netPnlUsd: r ? toNumber(r.net_pnl_usd) : null,
    returnPct: r ? toNumber(r.return_pct) : null,
    maxDrawdownPct: r ? toNumber(r.max_drawdown_pct) : null,
    evidenceLevel: r?.evidence_level ?? null,
    rejectionReason: r?.rejection_reason ?? null,
  };
}

/** One built strategy is tested on many data sets; a single good result
 *  among several tries is not evidence. "many" when more than one
 *  Strategy Lab strategy was tested on the same symbol, timeframe, period
 *  and costs. */
export function multipleTestingWarning(test: Pick<LabTest, "tested_on_same_data">): "many" | null {
  return (test.tested_on_same_data ?? 0) > 1 ? "many" : null;
}

function jsonInit(method: string, token: string, body?: unknown): RequestInit {
  return {
    method,
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    cache: "no-store",
  };
}

export type ProposalAction = "approve" | "reject" | "retry-build" | "approve-code-work";

export function actionPath(proposalId: string, action: ProposalAction): string {
  return `${STRATEGY_LAB_PROPOSALS_PATH}/${encodeURIComponent(proposalId)}/${action}`;
}

export function actionRequest(action: ProposalAction, token: string, reason?: string | null): RequestInit {
  return action === "reject" ? jsonInit("POST", token, { reason: reason?.trim() || null }) : jsonInit("POST", token);
}

/** The latest discovery run that says something (completed, skipped or failed). */
export function latestRun(runs: DiscoveryRun[]): DiscoveryRun | null {
  return runs.find((r) => r.status !== "running") ?? runs[0] ?? null;
}
