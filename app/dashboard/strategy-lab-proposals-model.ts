// Strategy Lab AI proposals: pure data mapping for GET /v1/strategy-lab/proposals
// and the decision calls. No React and no runtime imports, so `node --test` runs it
// without a bundler (app/dashboard/strategy-lab-proposals-model.test.ts).
//
// The backend owns every status and permission
// (backend/app/services/strategy_lab_proposals.py): the dashboard only
// groups proposals into the workflow sections and shows a button when the
// backend says it may be used (can_approve, can_reject, ...). A proposal is
// a hypothesis until the Research Hub has tested it; nothing here turns a
// result into a claim that a strategy is good.

// Type-only import: erased at runtime, so `node --test` still needs no bundler.
import type {
  AiAnalysisBasis,
  AiProposalBasis,
  AiRisk,
  AnalysisComparison,
  ResearchAnalysis,
} from "./research-analysis-model.ts";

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
  /** Why a symbol is not testable ("step 0 2023-09-01..2023-10-31: no_candles (0/87840 candles)"). */
  missing_data_reasons?: Record<string, string | null>;
  data_checked: boolean;
};

/** Evidence status of a test (backend research_evidence_status). Never
 *  "independent": a chain-unseen holdout is the strongest historical label. */
export type EvidenceStatusCode =
  | "DEVELOPMENT"
  | "VALIDATION"
  | "HOLDOUT_CHAIN_UNSEEN"
  | "HOLDOUT_EXPOSED"
  | "HOLDOUT_INDEPENDENCE_UNVERIFIED";

export type EvidenceStatus = { version: string; status: EvidenceStatusCode; reasons: string[]; chain?: string };

export type ComparisonMetric = {
  metric: string;
  new: string | null;
  old: string | null;
  delta: string | null;
  better: "new" | "old" | null;
};

export type Comparison = {
  version: string;
  new_job_id: string;
  old_job_id: string;
  new_strategy: string | null;
  old_strategy: string | null;
  valid: boolean;
  blockers: string[];
  metrics?: ComparisonMetric[];
  benchmark_buy_hold_mean_return_pct?: string | null;
  evidence?: {
    new_trades: number | null;
    old_trades: number | null;
    new_grade: "insufficient" | "limited" | "adequate";
    old_grade: "insufficient" | "limited" | "adequate";
    new_evidence_status: EvidenceStatusCode | null;
    old_evidence_status: EvidenceStatusCode | null;
  };
  verdict?: string;
  needs_verification?: boolean;
};

export type ComparisonBlock = {
  version: string;
  comparisons: Comparison[];
  not_comparable: { old_job_id: string; old_strategy: string | null; blockers: string[] }[];
  suggestions: { profile: string; strategy: string | null; symbol: string; period: [string, string]; step: number | null; reason: string }[];
};

export type LabTestResult = {
  trade_count?: number | null;
  net_pnl_usd?: string | null;
  return_pct?: string | null;
  win_rate_pct?: string | null;
  max_drawdown_pct?: string | null;
  evidence_level?: string | null;
  rejection_reason?: string | null;
  /** Per symbol, each walk-forward window as the challenger gate read it
   *  (a Research Validation v2 block; absent on older tests). */
  windows?: Record<string, LabWindowRow[]>;
};

export type LabWindowRow = {
  window?: { index?: number | null } | null;
  strategy?: { return_pct?: number | string | null } | null;
};

/**
 * The equity curve of one test, as the Strategy Lab library draws a run:
 * 100 compounded by each walk-forward window's return in window order.
 * null when the test stored no windows (older tests).
 */
export function testCurve(test: Pick<LabTest, "result" | "symbols">): number[] | null {
  const windows = test.result?.windows;
  if (!windows) return null;
  const rows = test.symbols.flatMap((symbol) => windows[symbol] ?? []);
  if (rows.length === 0) return null;
  const sorted = [...rows].sort((a, b) => (a.window?.index ?? 0) - (b.window?.index ?? 0));
  const points = [100];
  for (const row of sorted) points.push(points[points.length - 1] * (1 + (toNumber(row.strategy?.return_pct) ?? 0) / 100));
  return points;
}

/** Research Learning of one finished test (backend strategy_lab_learning):
 *  the verdict against the proposal's falsification criterion. */
export type LearningVerdict = "promising" | "falsified" | "insufficient_evidence" | "no_thesis";

export type TestLearning = {
  id: string;
  queue_entry_id: string;
  verdict: LearningVerdict;
  metrics: Record<string, unknown>;
  reasons: string[];
  problems: string[];
  regimes_worked: string[];
  regimes_failed: string[];
  /** Point-in-time realized-volatility states (Volatility Intelligence);
   *  absent on older APIs and learnings without a stored profile. */
  volatility_states_worked?: string[];
  volatility_states_failed?: string[];
  overfitting: string[];
  /** Research risk analysis the learning recorded (absent on older learnings). */
  research_analyses?: {
    status: string;
    risk?: { status: string; var_95_pct: number | null; cvar_95_pct: number | null };
    liquidity_stress?: { status: string; worst_scenario: string | null; edge_survives_all: boolean | null };
    regimes?: { positive: string[]; negative: string[]; insufficient: string[] };
  } | null;
  evidence_status: string | null;
  created_at: string | null;
};

/** One validation batch of a Strategy Lab strategy with its combined
 *  analysis; the analysis is null until every planned test window finished. */
export type LabValidationAnalysis = {
  batch_id: string;
  generation: number;
  parent_batch_id: string | null;
  symbol: string | null;
  timeframe_minutes: number | null;
  parameter_overrides: Record<string, string>;
  state: string;
  progress: { done: number; total: number };
  analysis_ready: boolean;
  analysis: ResearchAnalysis | null;
  parent_comparison: AnalysisComparison | null;
  ai: {
    status?: string | null;
    analysis_basis?: AiAnalysisBasis | null;
    risks: AiRisk[];
    proposals: AiProposalBasis[];
  } | null;
};

export type Citation = { where: string; section?: number | null; quote: string; evidence_type: string };

/** One knowledge item the AI cited, resolved by the backend against what
 *  discovery actually retrieved (an invented reference never gets here). */
export type KnowledgeRef = {
  ref: string;
  role: "supports" | "contradicts";
  kind: string;
  title: string | null;
  source_type?: string | null;
  claim?: string | null;
  verification?: string | null;
  evidence_source?: string | null;
  citations: Citation[];
  verdict?: string | null;
  period?: (string | null)[] | null;
  return_pct?: number | null;
  trades?: number | null;
  regime?: string | null;
  /** Evidence quality of the cited item as stored (e.g. "weak"). */
  quality?: string | null;
  /** A Volatility Intelligence profile behind the reference: derived
   *  analysis of the same trades (never independent evidence). */
  volatility?: {
    evidence_role: string | null;
    status: string | null;
    worked: string[];
    failed: string[];
    insufficient_states: string[];
    trades: number | null;
    experiment_id: string | null;
    report_version: string | null;
    input_fingerprint: string | null;
  } | null;
  provenance: Record<string, unknown>;
};

export type Thesis = {
  version: string;
  market_problem: string;
  edge_hypothesis: string;
  edge_basis: "documented_source_claim" | "observed_test_result" | "market_statistic" | "mechanism_hypothesis";
  causality: "observed_correlation" | "plausible_mechanism";
  causality_note: string;
  prior_research: { supports: string[]; contradicts: string[]; missing: string };
  rule_rationale: string;
  do_not_use_when: string[];
  falsification: {
    min_trades: number;
    min_net_return_pct: number;
    max_drawdown_pct: number;
    min_positive_window_share: number;
    must_beat_buy_and_hold: boolean;
    notes: string;
  };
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
  evidence_status?: EvidenceStatus | null;
  comparison?: ComparisonBlock | null;
  learning?: TestLearning | null;
};

export type LabProposal = {
  id: string;
  /** Operator delete decision (docs/deletion.md); absent on older APIs. */
  deletion?: { allowed: boolean; reason: string | null };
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
  tests?: {
    tests: LabTest[];
    finished: number;
    positive: number;
    /** CVaR, liquidity stress and regime analysis per validation batch
     *  (generation), absent on older APIs. */
    validation_analyses?: LabValidationAnalysis[];
  };
  /** Null for proposals stored before the mandatory trading thesis. */
  thesis?: Thesis | null;
  focus?: { id: string; family: string; symbol: string; timeframe_minutes: number } | null;
  knowledge_refs?: KnowledgeRef[];
  approval_mode?: "operator" | "autopilot";
  autopilot_eligible?: boolean;
  /** From PAPER's own check on every read (strategy_lab_paper_capabilities); absent on older APIs, null for an unreadable spec. */
  paper_readiness?: PaperReadiness | null;
  /** "fast" (1m-15m), "medium" (30m-4h), "slow" (1d); absent on older APIs. */
  tempos?: Tempo[];
};

export type Tempo = "fast" | "medium" | "slow";

export type PaperReadiness = {
  paper_ready: boolean;
  ready_timeframes: string[];
  /** Spec elements ("breakeven"), "timeframe:<label>", or raw PAPER codes. */
  missing: string[];
  blockers: string[];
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
  /** The run was stopped by the Strategy Lab AI budget (skip_reason strategy_lab_budget: ...). */
  budget_stopped?: boolean;
  proposals_created: number | null;
  duplicates: number | null;
  invalid: number | null;
  /** Why the run created no strategy (the AI abstained, or too little evidence). */
  abstain_reason?: string | null;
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
    /** Booked cost plus open reservations and unsettled calls today (the budget the next call must fit). */
    budget_used_today_usd?: string;
    runs: DiscoveryRun[];
    lessons: Lesson[];
    knowledge_sources_allowed?: boolean;
  };
  autopilot?: { enabled: boolean; max_builds_per_run: number; max_pending_tests: number; max_retries: number };
};

/** The cited knowledge in the groups the detail view shows: research
 *  sources (books, videos ...), earlier tests, Research Learning results,
 *  and everything that speaks against the idea. Market statistics only
 *  appear among the technical references. */
/** The facts of a reference's volatility analysis, in display order; empty
 *  without one. Only states the backend marked worked or failed are named
 *  as results; thin states are listed as too few trades. */
/**
 * What PAPER lacks for a proposal, readable: a known element's text,
 * "tidsramen 5m" for "timeframe:5m", else the raw code.
 */
export function paperMissingText(
  missing: readonly string[],
  words: Record<string, string> & { timeframe: string },
): string[] {
  return missing.map((code) => {
    if (code.startsWith("timeframe:")) return words.timeframe.replace("{v}", code.slice("timeframe:".length));
    return words[code] ?? code.replace(/_/g, " ");
  });
}

export function volatilityFacts(
  v: KnowledgeRef["volatility"],
  t: { worked: string; failed: string; insufficient: string; notReady: string; experiment: string; quality: string },
  quality?: string | null,
): string[] {
  if (!v) return [];
  const fill = (template: string, values: Record<string, string>) =>
    template.replace(/\{(\w+)\}/g, (m, k: string) => (k in values ? values[k] : m));
  const out: string[] = [];
  if (v.status !== "READY") out.push(t.notReady);
  if (v.failed.length) out.push(fill(t.failed, { states: v.failed.join(", ") }));
  if (v.worked.length) out.push(fill(t.worked, { states: v.worked.join(", ") }));
  if (v.insufficient_states.length) out.push(fill(t.insufficient, { states: v.insufficient_states.join(", ") }));
  if (v.experiment_id) out.push(fill(t.experiment, { id: v.experiment_id.slice(0, 8) }));
  if (quality) out.push(fill(t.quality, { quality }));
  return out;
}

export function knowledgeGroups(refs: KnowledgeRef[] | undefined) {
  const out = { sources: [] as KnowledgeRef[], tests: [] as KnowledgeRef[], learnings: [] as KnowledgeRef[], against: [] as KnowledgeRef[] };
  const seen = new Set<string>();
  for (const r of refs ?? []) {
    const key = `${r.role}:${r.ref}`;
    if (seen.has(key)) continue;
    seen.add(key);
    if (r.role === "contradicts") out.against.push(r);
    else if (r.kind === "S") out.sources.push(r);
    else if (r.kind === "T") out.learnings.push(r);
    else if (r.kind !== "M") out.tests.push(r);
  }
  return out;
}

export function learningTone(verdict: LearningVerdict | string | null | undefined): Tone {
  switch (verdict) {
    case "promising":
      return "pos";
    case "falsified":
      return "neg";
    case "insufficient_evidence":
      return "warn";
    default:
      return "neutral";
  }
}

/** The falsification criterion as values for the "promising when" line. */
export function falsificationValues(thesis: Pick<Thesis, "falsification"> | null | undefined) {
  if (!thesis?.falsification) return null;
  const f = thesis.falsification;
  return {
    trades: f.min_trades,
    ret: f.min_net_return_pct,
    dd: f.max_drawdown_pct,
    share: Math.round(f.min_positive_window_share * 100),
    buyHold: f.must_beat_buy_and_hold,
  };
}

export type WorkflowSection = "proposals" | "inProgress" | "ready" | "results" | "closed";

const IN_PROGRESS: ProposalStatus[] = [
  "approved",
  "building",
  "build_failed",
  "needs_capability",
  "awaiting_code_approval",
  "code_work_approved",
];

/**
 * The compact card header, as in the Strategy Lab library: per symbol and
 * timeframe the newest finished test (its Research Learning verdict, else
 * its evidence status), and the figures of the newest finished test. Tests
 * come in queue order, so "newest" is the last finished one.
 */
export function proposalHeadline(tests: readonly LabTest[]): {
  outcomes: { key: string; symbol: string; timeframe: number; verdict: LearningVerdict | null; evidence: string | null }[];
  latest: ReturnType<typeof testFigures> | null;
  /** The newest finished test's equity curve (testCurve), or null. */
  curve: number[] | null;
} {
  const finished = tests.filter((test) => testFigures(test).finished);
  const byKey = new Map<string, LabTest>();
  for (const test of finished) byKey.set(`${test.symbols.join(",")}|${test.timeframe}`, test);
  const outcomes = [...byKey.entries()].map(([key, test]) => ({
    key,
    symbol: test.symbols.join(", "),
    timeframe: test.timeframe,
    verdict: test.learning?.verdict ?? null,
    evidence: test.evidence_status?.status ?? null,
  }));
  const last = finished[finished.length - 1];
  return { outcomes, latest: last ? testFigures(last) : null, curve: last ? testCurve(last) : null };
}

/** A proposal card opens by itself while it waits for the operator. */
export function proposalNeedsDecision(
  p: Pick<LabProposal, "can_approve" | "can_approve_code_work" | "can_retry_build">,
): boolean {
  return p.can_approve || p.can_approve_code_work || p.can_retry_build;
}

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

/** The workflow tabs, always all of them: an empty tab stays visible and
 *  clickable and shows its empty message. */
export const WORKFLOW_TABS = ["all", "proposals", "inProgress", "ready", "results", "closed"] as const;
export type WorkflowTab = (typeof WORKFLOW_TABS)[number];

/** The notification count: only new proposals waiting for a decision
 *  (status "proposed"). Built, building, failed, rejected and tested
 *  strategies are history or work in progress, never "new". */
export function newProposalCount(list: Pick<LabProposal, "status">[]): number {
  return list.filter((p) => p.status === "proposed").length;
}

/** A tab's label: only "proposals" carries a count, and only when it is
 *  above zero ("Nya förslag (3)", "Nya förslag"); no tab is ever hidden. */
export function tabLabel(tab: WorkflowTab, label: string, newCount: number): string {
  return tab === "proposals" && newCount > 0 ? `${label} (${newCount})` : label;
}

/** Ids of built strategies (ready_for_test) that were not ready in the
 *  previous load: a manual or an autopilot build just finished, so the
 *  Research Hub must re-read its strategy list. Null on the first load. */
export function newlyReadyIds(previous: Set<string> | null, list: Pick<LabProposal, "id" | "status">[]): string[] {
  if (previous === null) return [];
  return list.filter((p) => p.status === "ready_for_test" && !previous.has(p.id)).map((p) => p.id);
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

export function evidenceTone(status: EvidenceStatusCode | string | null | undefined): Tone {
  switch (status) {
    case "HOLDOUT_CHAIN_UNSEEN":
      return "pos";
    case "HOLDOUT_EXPOSED":
      return "neg";
    case "HOLDOUT_INDEPENDENCE_UNVERIFIED":
      return "warn";
    default:
      return "neutral";
  }
}

/** "missing_symbol:a" and "different_period" -> the translation key
 *  ("missing_symbol", "different_period"). */
export function blockerKey(blocker: string): string {
  return blocker.split(":")[0];
}

const COMPARISON_METRICS_SHOWN = ["return_pct", "max_drawdown_pct", "win_rate_pct", "trade_count", "window_sharpe", "net_pnl_usd"];

/** The comparison rows the card shows, in a fixed order, with the delta as
 *  a number (null when either side has no value). */
export function comparisonRows(c: Pick<Comparison, "metrics">): (ComparisonMetric & { deltaNumber: number | null })[] {
  const by = new Map((c.metrics ?? []).map((m) => [m.metric, m]));
  return COMPARISON_METRICS_SHOWN.flatMap((name) => {
    const m = by.get(name);
    return m ? [{ ...m, deltaNumber: toNumber(m.delta) }] : [];
  });
}

/** The budget notice of the latest run: "stopped" when the budget refused
 *  the call, "near" when what is used today leaves less than 10 % of the
 *  limit, otherwise null. */
export function budgetNotice(
  discovery: Pick<ProposalsResponse["discovery"], "daily_cost_limit_usd" | "cost_today_usd" | "budget_used_today_usd">,
  run: Pick<DiscoveryRun, "budget_stopped"> | null,
): "stopped" | "near" | null {
  if (run?.budget_stopped) return "stopped";
  const limit = toNumber(discovery.daily_cost_limit_usd);
  const used = toNumber(discovery.budget_used_today_usd ?? discovery.cost_today_usd);
  if (limit === null || used === null || limit <= 0) return null;
  return used >= limit * 0.9 ? "near" : null;
}

/* Which symbols a built strategy can still start step 0 for. Mirrors the
   Test-Robot queue rule (backend/app/services/research_hub_queue.py,
   add_profile_test): a step 0 of the same profile and symbol that is
   pending, running, completed or rejected blocks a new one, because a
   finished test is never rerun as is. */
const STEP0_BLOCKING_STATUSES = new Set(["pending", "running", "completed", "rejected"]);

/** The validation analyses of a proposal, original version first, then
 *  its improved generations (each compared with its parent). */
export function validationAnalyses(p: Pick<LabProposal, "tests">): LabValidationAnalysis[] {
  return [...(p.tests?.validation_analyses ?? [])].sort(
    (a, b) => (a.symbol ?? "").localeCompare(b.symbol ?? "") || a.generation - b.generation || a.batch_id.localeCompare(b.batch_id),
  );
}

export function step0Blocker(tests: LabTest[], profileKey: string, symbol: string): LabTest | null {
  return (
    tests.find(
      (t) =>
        t.profile === profileKey &&
        t.step === 0 &&
        t.symbols.length === 1 &&
        t.symbols[0] === symbol &&
        STEP0_BLOCKING_STATUSES.has(t.status),
    ) ?? null
  );
}

export function startableSymbols(tests: LabTest[], profileKey: string, symbols: string[]): string[] {
  return symbols.filter((symbol) => step0Blocker(tests, profileKey, symbol) === null);
}
