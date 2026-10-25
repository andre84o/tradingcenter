// Strategy Lab: pure data mapping for GET /v1/research/strategies. No React
// and no imports, so `node --test` runs it without a bundler
// (app/dashboard/strategy-lab-model.test.ts).
//
// The backend owns origin, grouping and status (app/services/strategy_lab.py):
// one entry per strategy (candidate) with every saved run of it. This file
// only shapes what the dashboard shows; it never derives a status from
// returns, so a profitable run cannot make a strategy look PAPER-ready.

export const STRATEGY_LAB_PAGE_SIZE = 20;

export type Reusability =
  | "paper_eligible"
  | "eligible_for_challenger"
  | "requires_validation"
  | "reusable_for_testing"
  | "research_only"
  | "not_eligible";

export type LabMetrics = {
  trade_count: number | null;
  net_pnl_usd: string | number | null;
  execution_cost_usd: string | number | null;
  return_pct: string | number | null;
  win_rate_pct: string | number | null;
  profit_factor: string | number | null;
  max_drawdown_pct: string | number | null;
};

export type LabWindow = {
  window_index: number;
  test_start: string;
  test_end: string;
  strategy_return_pct?: string | number | null;
  trade_count: number;
  wins: number;
  losses: number;
};

export type LabRun = {
  id: string;
  candidate_id: string | null;
  name: string;
  experiment_number: number | null;
  experiment_type: string;
  status: string;
  symbol: string;
  lineage: string;
  strategy_type: string;
  spec_version: string | null;
  parameter_overrides: Record<string, string> | null;
  timeframe_minutes: number | null;
  evaluation_start: string | null;
  evaluation_end: string | null;
  created_at: string | null;
  window_count: number;
  metrics: LabMetrics;
  evidence_level: string | null;
  rejection_reason: string | null;
  error_reason: string | null;
  summary: Record<string, unknown>;
  windows: LabWindow[];
};

export type LabOrigin = {
  creator: "system" | "ai" | "research_learning" | "operator" | "unknown";
  creator_detail: string | null;
  source_kind: string;
  source: Record<string, unknown> | null;
  hypothesis: string | null;
  hypothesis_source: string | null;
  parent_candidate_id: string | null;
  approved_by: string | null;
  runner: { script: string; spec_version: string; spec: string } | null;
  rule_definition: { strategy_type: string | null; spec_version: string | null } | null;
  created_at: string | null;
  basis: string[];
};

export type LabHubJob = {
  id: string;
  status: string;
  step: number | null;
  symbols: string[];
  test_period?: { start: string; end: string } | null;
};

export type LabStrategy = {
  id: string;
  /** Only in the "Klarar kraven (BTC + ETH)" view (passed_ranking). */
  passed?: { min_window_sharpe: number | null; trade_count: number; generation: number } | null;
  /** Operator delete decision (docs/deletion.md); absent on older APIs. */
  deletion?: { allowed: boolean; reason: string | null };
  candidate_id: string | null;
  title: string | null;
  lineage: string | null;
  strategy_type: string | null;
  candidate_status: string | null;
  strategy_full_name: string | null;
  strategy_last_name?: string | null;
  strategy_number: number | null;
  created_at: string | null;
  last_tested_at: string | null;
  origin: LabOrigin;
  validation: {
    final_status: string | null;
    /** Set by a full candidate validation, e.g. that the holdout years were already seen. */
    validation_context?: { holdout_independent?: boolean; holdout_note?: string; entry_id?: string } | null;
    rejection_reason: string | null;
    failed_challenger_checks: string[];
  };
  /** Research Hub → full candidate validation → Challenger (absent on older APIs). */
  promotion?: LabPromotion | null;
  /** "Arkivera" / "Återställ" (strategy_archive; absent on older APIs). */
  archive?: { archived: boolean; allowed: boolean; reason: string | null } | null;
  reusability: {
    status: Reusability;
    reasons: string[];
    paper_runtime_compatible: boolean | null;
    operator_approval_required: boolean;
  };
  challenger: {
    id: string;
    source_kind: string | null;
    strategy_version: string | null;
    latest_event: string | null;
    promotion_decision: string | null;
    paper_activated: boolean;
  } | null;
  history: { run_count: number; single_run: boolean; symbols: string[]; runs: LabRun[] };
  research_hub: {
    available: boolean;
    profile: { key: string; label: string; spec_version: string; exact: boolean } | null;
    jobs: LabHubJob[];
    /** This candidate's validation batches, newest generation first (absent on older APIs). */
    batches?: LabHubBatch[];
  };
};

/** What one Research Hub validation batch concluded (development blocks only, never the holdout). */
export type LabHubBatch = {
  batch_id: string;
  candidate_id: string | null;
  generation: number;
  symbol: string | null;
  state: string | null;
  progress: { done: number; total: number } | null;
  development_blocks: number[];
  classification: string | null;
  reasons: string[];
  /** The batch's profile key (absent on older APIs). */
  profile?: string | null;
  /** "Testa på <symbol>": the Research Hub's offer for an approved variant (refusal null = it can be queued; absent on older APIs). */
  variant_symbols?: SymbolOffer[];
  /** An original batch's other standard symbols and whether its test there is missing (refusal null; absent on older APIs). */
  original_symbols?: SymbolOffer[];
};

type SymbolOffer = { symbol: string; refusal: string | null };

/** A missing Research Hub test Strategy Lab offers as a button. */
export type MissingTest =
  | { kind: "variant"; batchId: string; symbol: string }
  | { kind: "original"; profile: string; symbol: string };

/**
 * The tests a strategy still lacks on BTC/USD or ETH/USD, one button per
 * symbol, newest generation first: an approved variant's "Testa på
 * <symbol>", else the original's test on that symbol ("Starta test" for
 * one symbol) when the variant needs the original there first, or when the
 * strategy is the original. The same offers as in the Research Hub; the
 * API re-checks them.
 */
export function missingTests(s: Pick<LabStrategy, "research_hub">): MissingTest[] {
  const seen = new Set<string>();
  const out: MissingTest[] = [];
  const add = (test: MissingTest) => {
    if (seen.has(test.symbol)) return;
    seen.add(test.symbol);
    out.push(test);
  };
  for (const batch of s.research_hub.batches ?? []) {
    for (const offer of batch.variant_symbols ?? []) {
      if (offer.refusal === null) add({ kind: "variant", batchId: batch.batch_id, symbol: offer.symbol });
      else if (offer.refusal === "original_not_tested" && batch.profile)
        add({ kind: "original", profile: batch.profile, symbol: offer.symbol });
    }
    for (const offer of batch.original_symbols ?? []) {
      if (offer.refusal === null && batch.profile) add({ kind: "original", profile: batch.profile, symbol: offer.symbol });
    }
  }
  return out;
}

/**
 * The Research Hub outcome Strategy Lab labels a strategy with: the newest
 * generation's batch per symbol. A strategy tested only in the Hub has no
 * full candidate validation, so this, not the candidate status, says how
 * its tests went.
 */
export function hubOutcomes(s: Pick<LabStrategy, "research_hub">): LabHubBatch[] {
  const seen = new Set<string>();
  const out: LabHubBatch[] = [];
  for (const batch of s.research_hub.batches ?? []) {
    const key = batch.symbol ?? "";
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(batch);
  }
  return out.sort((a, b) => (a.symbol ?? "").localeCompare(b.symbol ?? ""));
}

export function hubOutcomeTone(classification: string | null): StatusTone {
  switch (classification) {
    case "passed":
      return "pos";
    case "failed":
    case "blocked":
      return "neg";
    case "insufficient_trades":
    case "insufficient_data":
    case "gate_unavailable":
      return "warn";
    default:
      return "neutral";
  }
}

export type LabPage = {
  version: string;
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
  research_hub_available: boolean;
  strategies: LabStrategy[];
};

export function strategiesPath(
  offset: number,
  includeUntested: boolean,
  limit = STRATEGY_LAB_PAGE_SIZE,
  archived = false,
  withoutStrategy = false,
  passed = false,
): string {
  const params = new URLSearchParams({ limit: String(limit), offset: String(Math.max(0, offset)) });
  if (includeUntested) params.set("include_untested", "true");
  if (archived) params.set("archived", "true");
  // "Klarar kraven (BTC + ETH)": passed on both, sorted by the weaker symbol.
  if (passed) params.set("passed", "true");
  // Runs without a strategy (baselines, agent genomes): their own list.
  if (withoutStrategy) params.set("without_strategy", "true");
  return `/v1/research/strategies?${params.toString()}`;
}

/** Headline: the strategy's human name, else its title, else the lineage. */
export function labStrategyName(s: Pick<LabStrategy, "strategy_full_name" | "title" | "lineage" | "id">): string {
  return s.strategy_full_name?.trim() || s.title?.trim() || s.lineage?.trim() || s.id;
}

/** What clicking a strategy's name copies: "Kerstin Nyström #280 · multi-factor-trend-a-4h". */
export function strategyCopyText(
  s: Pick<LabStrategy, "strategy_full_name" | "title" | "lineage" | "id" | "strategy_number">,
): string {
  const name = labStrategyName(s);
  const number = s.strategy_number ? ` #${s.strategy_number}` : "";
  const lineage = s.lineage?.trim();
  return lineage && lineage !== name ? `${name}${number} · ${lineage}` : `${name}${number}`;
}

/** Latest run (runs come newest first from the API), or null. */
export function latestRun(s: Pick<LabStrategy, "history">): LabRun | null {
  return s.history.runs[0] ?? null;
}

export type StatusTone = "pos" | "accent" | "warn" | "neutral" | "neg";

export function reusabilityTone(status: Reusability | string): StatusTone {
  switch (status) {
    case "paper_eligible":
      return "pos";
    case "eligible_for_challenger":
      return "accent";
    case "requires_validation":
    case "reusable_for_testing":
      return "warn";
    case "not_eligible":
      return "neg";
    default:
      return "neutral";
  }
}

/** "1d", "4h", "15m", or null when the timeframe is unknown. */
export function timeframeLabel(minutes: number | null | undefined): string | null {
  if (!minutes || minutes <= 0) return null;
  if (minutes % 1440 === 0) return `${minutes / 1440}d`;
  if (minutes % 60 === 0) return `${minutes / 60}h`;
  return `${minutes}m`;
}

/** "2020-01-01 – 2021-12-31" from the run's evaluation period. */
export function periodLabel(run: Pick<LabRun, "evaluation_start" | "evaluation_end">): string | null {
  const a = run.evaluation_start?.slice(0, 10);
  const b = run.evaluation_end?.slice(0, 10);
  return a && b ? `${a} – ${b}` : null;
}

/** Splits a backend reason code such as "rejection_reason:x" into its kind and value. */
export function splitReason(code: string): { key: string; value: string | null } {
  const i = code.indexOf(":");
  return i < 0 ? { key: code, value: null } : { key: code.slice(0, i), value: code.slice(i + 1) };
}

/** Where the strategy can be tested in the Research Hub, if anywhere. */
export type HubLink =
  | { kind: "jobs"; jobs: LabHubJob[] }
  | { kind: "profile"; profileKey: string; exact: boolean }
  | { kind: "none" }
  | { kind: "unavailable" };

export function hubLink(s: Pick<LabStrategy, "research_hub">): HubLink {
  const hub = s.research_hub;
  if (hub.jobs.length > 0) return { kind: "jobs", jobs: hub.jobs };
  if (!hub.available) return { kind: "unavailable" };
  if (hub.profile) return { kind: "profile", profileKey: hub.profile.key, exact: hub.profile.exact };
  return { kind: "none" };
}


export type LabPromotion = {
  full_validation_offered: boolean;
  full_validation_refusals: string[];
  full_validation_entry: { id: string; status: string; run_now_requested_at?: string | null } | null;
};

export type ChallengerPreview = {
  allowed: boolean;
  refusals: string[];
  /** {symbol: window Sharpe} (operator_manual_challenger.qualifying_symbols);
   *  a list on older APIs. Read it through qualifyingSymbolsText. */
  qualifying_symbols: Record<string, string> | string[] | null;
  validation_context: { holdout_independent?: boolean; holdout_note?: string } | null;
  evidence_fingerprint: string;
  can_promote: boolean;
};

const strategyPath = (candidateId: string) => `/v1/research/strategies/${encodeURIComponent(candidateId)}`;
export const fullValidationPath = (candidateId: string) => `${strategyPath(candidateId)}/full-validation`;
export const challengerPreviewPath = (candidateId: string) => `${strategyPath(candidateId)}/challenger-preview`;
export const promoteChallengerPath = (candidateId: string) => `${strategyPath(candidateId)}/promote-challenger`;

/**
 * Where a strategy stands on the way to Challenger (operator decisions
 * 2026-10-24): already a Challenger, ready to promote (a full validation
 * passed), a full validation queued or running, offered, or not offered.
 */
export type ChallengerStep = "challenger" | "promote" | "queued" | "offered" | "refused" | "none";

/**
 * "BTC/USD (0.66), ETH/USD (0.59)" from the preview's qualifying symbols.
 * The API sends {symbol: sharpe}; calling .join on that object crashed the
 * whole dashboard ("This page couldn't load") when the preview arrived.
 */
export function qualifyingSymbolsText(q: ChallengerPreview["qualifying_symbols"]): string {
  if (!q) return "";
  if (Array.isArray(q)) return q.join(", ");
  return Object.entries(q)
    .map(([symbol, sharpe]) => {
      const n = Number(sharpe);
      return Number.isFinite(n) ? `${symbol} (${n.toFixed(2)})` : symbol;
    })
    .join(", ");
}

export function challengerStep(
  s: Pick<LabStrategy, "challenger" | "candidate_status" | "promotion" | "validation">,
): ChallengerStep {
  if (s.challenger) return "challenger";
  if (s.candidate_status === "validated") return "promote";
  const p = s.promotion;
  if (!p) return "none";
  if (p.full_validation_entry) return "queued";
  if (p.full_validation_offered) return "offered";
  return "refused";
}


/**
 * A readable reason for a full-validation or promotion refusal code
 * (full_candidate_validation / manual_promotion_refusals): a known code's
 * text, "<SYMBOL>/USD: <outcome>" for a per-symbol code, else the code.
 */
export function challengerReasonText(
  code: string,
  reasons: Record<string, string>,
  outcome: Record<string, string>,
): string {
  if (reasons[code]) return reasons[code];
  // "paper_incompatible:<what PAPER lacks>" and similar "<kind>:<value>" codes.
  const { key, value } = splitReason(code);
  if (value !== null && reasons[key]) return reasons[key].replace("{v}", value);
  const symbol = /^(btc|eth)_usd_(.+)$/.exec(code);
  if (symbol) return `${symbol[1].toUpperCase()}/USD: ${outcome[symbol[2]] ?? symbol[2].replace(/_/g, " ")}`;
  return code.replace(/_/g, " ");
}


/**
 * What PAPER lacks when that is the only reason full validation is not
 * offered (the Research Hub tests passed): shown in place of "Kör full
 * validering". null when anything else also stops it.
 */
export function paperOnlyBlockers(refusals: readonly string[]): string[] | null {
  if (refusals.length === 0) return null;
  const missing: string[] = [];
  for (const code of refusals) {
    const { key, value } = splitReason(code);
    if (key !== "paper_incompatible") return null;
    if (value) missing.push(value);
  }
  return missing;
}

/** A never-tested candidate (mostly a rule extracted from a research source). */
export type StrategyIdea = {
  id: string;
  candidate_id: string;
  full_name: string | null;
  strategy_number: number | null;
  lineage: string | null;
  title: string | null;
  status: string | null;
  final_status: string | null;
  rejection_reason: string | null;
  required_features: string[];
  created_at: string | null;
  source_id: string | null;
  source_type: string | null;
  source_title: string | null;
  source_filename: string | null;
  deletion?: { allowed: boolean; reason: string | null };
};

export type StrategyIdeasPage = { total: number; limit: number; offset: number; has_more: boolean; ideas: StrategyIdea[] };

export const STRATEGY_IDEAS_PAGE_SIZE = 100;

export function strategyIdeasPath(offset: number, limit = STRATEGY_IDEAS_PAGE_SIZE): string {
  return `/v1/research/strategy-ideas?${new URLSearchParams({ limit: String(limit), offset: String(Math.max(0, offset)) })}`;
}

/** Why an idea is not tested: the code the UI labels. */
export type IdeaReason = "needs_feature" | "rejected" | "draft" | "other";

export function ideaReason(idea: Pick<StrategyIdea, "status" | "final_status">): IdeaReason {
  const status = idea.status ?? idea.final_status ?? "";
  if (status === "needs_feature") return "needs_feature";
  if (status === "rejected" || status === "archived" || idea.final_status === "rejected") return "rejected";
  if (status === "draft") return "draft";
  return "other";
}

/** Ideas grouped by their research source (one video, book …), in the API's order. */
export function ideasBySource(ideas: readonly StrategyIdea[]): { key: string; title: string | null; ideas: StrategyIdea[] }[] {
  const groups = new Map<string, { key: string; title: string | null; ideas: StrategyIdea[] }>();
  for (const idea of ideas) {
    const key = idea.source_id ?? "no-source";
    const group = groups.get(key) ?? { key, title: idea.source_title || idea.source_filename || null, ideas: [] };
    group.ideas.push(idea);
    groups.set(key, group);
  }
  return [...groups.values()];
}


export const archivePath = (candidateId: string) => `/v1/research/strategies/${encodeURIComponent(candidateId)}/archive`;
export const unarchivePath = (candidateId: string) => `/v1/research/strategies/${encodeURIComponent(candidateId)}/unarchive`;

/**
 * A strategy shown in red that may be archived: "Ej behörig" (not
 * eligible) or a red Research Hub outcome (failed or stopped) on a symbol.
 * "Arkivera alla röda" archives these after the operator confirms.
 */
export function archiveSuggested(s: Pick<LabStrategy, "archive" | "reusability" | "research_hub">): boolean {
  if (!s.archive?.allowed || s.archive.archived) return false;
  if (s.reusability.status === "not_eligible") return true;
  return hubOutcomes(s).some((b) => hubOutcomeTone(b.classification) === "neg");
}

