// Research risk analysis (CVaR, liquidity stress, decision-time regimes):
// pure data mapping for the Research Hub, the Strategy Advisor and Strategy
// Lab. No React and no imports, so `node --test` runs it without a bundler
// (app/dashboard/research-analysis-model.test.ts).
//
// Every figure is computed by the Python backend
// (backend/app/services/research_risk_analysis.py) from the stored test
// results; the dashboard only reads and presents it. Insufficient evidence
// is never shown as a figure, a favourable CVaR is never a safety rating,
// and a regime is only "fits" with positive evidence.

export type EvidenceStatus = "ok" | "insufficient_evidence" | "unavailable";
export type RegimeEvidence = "positive_evidence" | "negative_evidence" | "no_clear_edge" | "insufficient_evidence";

export type RiskAnalysis = {
  status: EvidenceStatus | string;
  reasons: string[];
  method?: string;
  observation?: string;
  confidence?: number;
  observations: number;
  tail_observations?: number;
  active_days?: number;
  lag1_autocorrelation?: number | null;
  effective_observations?: number | null;
  var_95_pct: number | null;
  cvar_95_pct: number | null;
  cvar_95_ci_90_pct?: [number | null, number | null] | null;
  worst_day_pct?: number | null;
  mean_daily_return_pct?: number | null;
  distribution?: { from_pct: number | null; to_pct: number | null; count: number }[] | null;
  is_safety_rating?: false;
};

export type StressCounts = { requested: number; full: number; partial: number; skipped: number; capacity_unknown: number };

export type StressScenarioRow = {
  /** "insufficient_evidence" when a fill candle had no volume (v2). */
  status?: EvidenceStatus | string;
  reasons?: string[];
  assumptions?: Record<string, number>;
  trades: StressCounts;
  executable_share: number | null;
  net_pnl_usd: number | null;
  net_pnl_delta_usd: number | null;
  net_pnl_change_pct_of_baseline: number | null;
  execution_cost_usd: number | null;
  execution_cost_delta_usd: number | null;
  mean_window_return_pct: number | null;
  max_drawdown_pct: number | null;
  max_drawdown_delta_pct: number | null;
  edge_survives: boolean | null;
};

export type StressAnalysis = {
  status: EvidenceStatus | string;
  reasons: string[];
  model?: string;
  baseline_source?: string;
  scenario_source?: string;
  worst_scenario: string | null;
  edge_survives_all: boolean | null;
  scenarios: Record<string, StressScenarioRow>;
};

export type RegimeRow = {
  evidence: RegimeEvidence | string;
  reasons: string[];
  trades: number;
  wins?: number;
  losses?: number;
  net_pnl_usd: number | null;
  costs_usd?: number | null;
  mean_trade_return_pct: number | null;
  t_stat: number | null;
  win_rate_pct?: number | null;
  windows_with_trades: number;
  positive_window_share: number | null;
  max_drawdown_pct: number | null;
  earlier_blocks_net_pnl_usd?: number | null;
  later_blocks_net_pnl_usd?: number | null;
  consistent_across_blocks: boolean | null;
};

/** One batch's analyses together (development blocks; never the holdout). */
export type ResearchAnalysis = {
  version?: string;
  status: EvidenceStatus | string;
  reasons: string[];
  blocks: number[];
  missing_blocks: number[];
  trades?: number;
  /** Candle gaps the analysis met (v2); reported, never filled. */
  data_quality?: {
    missing_candles: number;
    unmarked_open_days: number;
    stale_mark_days: number;
    fill_candles_missing: number;
    unknown_blocks: number[];
  } | null;
  risk?: RiskAnalysis;
  liquidity_stress?: StressAnalysis;
  regimes?: {
    source?: string;
    best: string[];
    worst: string[];
    insufficient: string[];
    by_regime: Record<string, RegimeRow>;
  };
  independent_validation?: false;
  holdout_included?: false;
};

export type AnalysisComparison = {
  comparable: boolean;
  reasons?: string[];
  cvar_95_pct?: { child: number | null; parent: number | null; delta: number | null } | null;
  cvar_reason?: string | null;
  stress_net_pnl_usd?: Record<string, { child: number | null; parent: number | null; delta: number | null }>;
  regimes?: Record<string, { child: string | null; parent: string | null; net_pnl_delta_usd: number | null }>;
  needs_verification?: boolean;
};

/** What the batch AI read and cited (stored with its answer). */
export type AiAnalysisBasis = Partial<Record<"risk" | "liquidity_stress" | "regime", string>>;
export type AiRisk = { risk: string; analysis: string | null; grounded?: boolean };
export type AiProposalBasis = {
  index: number;
  parameter?: string | null;
  proposed_value?: string | null;
  status?: string | null;
  analyses_used?: string[] | null;
  unsupported_analyses?: string[] | null;
};

export type Tone = "warn" | "pos" | "neg" | "neutral" | "accent";

// The six labels of market_regime.classify_point_in_time_regime, in a fixed
// reading order; anything else (unknown, unverified) follows.
export const REGIME_ORDER = ["trend_up", "trend_down", "transition", "range", "volatile", "low_volatility"];
// Stress scenarios: the baseline first, the defaults in their order, then
// any configured scenario.
export const SCENARIO_ORDER = [
  "baseline",
  "wider_spread",
  "higher_slippage",
  "higher_fees",
  "thin_order_book",
  "partial_fills",
  "combined_severe",
];

export function evidenceTone(evidence: string | null | undefined): Tone {
  if (evidence === "positive_evidence") return "pos";
  if (evidence === "negative_evidence") return "neg";
  if (evidence === "ok") return "accent";
  if (evidence === "no_clear_edge") return "neutral";
  return "warn"; // insufficient evidence, unavailable: never green
}

/** The risk figures to show: none when the evidence is insufficient. */
export function riskFigures(risk: RiskAnalysis | null | undefined) {
  if (!risk) return { status: "unavailable" as const, var95: null, cvar95: null, interval: null };
  const ok = risk.status === "ok";
  const ci = risk.cvar_95_ci_90_pct;
  return {
    status: (ok ? "ok" : risk.status === "insufficient_evidence" ? "insufficient_evidence" : "unavailable") as EvidenceStatus,
    var95: ok ? risk.var_95_pct : null,
    cvar95: ok ? risk.cvar_95_pct : null,
    interval: ok && ci && ci[0] !== null && ci[1] !== null ? ([ci[0], ci[1]] as [number, number]) : null,
  };
}

/** Histogram bars scaled to the largest bin (0-100) for a small chart,
 *  with the bins inside the 5 % tail marked. */
export function distributionBars(risk: RiskAnalysis | null | undefined) {
  const bins = risk?.distribution ?? [];
  const max = Math.max(1, ...bins.map((b) => b.count));
  const var95 = riskFigures(risk).var95;
  return bins.map((b) => ({
    from: b.from_pct,
    to: b.to_pct,
    count: b.count,
    height: Math.round((b.count / max) * 100),
    tail: var95 !== null && b.to_pct !== null && b.to_pct <= -var95,
  }));
}

export type StressTableRow = StressScenarioRow & { name: string; baseline: boolean };

export function stressRows(stress: StressAnalysis | null | undefined): StressTableRow[] {
  const scenarios = stress?.scenarios ?? {};
  const rank = (name: string) => {
    const i = SCENARIO_ORDER.indexOf(name);
    return i === -1 ? SCENARIO_ORDER.length : i;
  };
  return Object.keys(scenarios)
    .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b))
    .map((name) => ({ ...scenarios[name], name, baseline: name === "baseline" }));
}

/** Bar widths (0-100) of the scenarios' net results around zero. */
export function stressBars(rows: StressTableRow[]) {
  const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r.net_pnl_usd ?? 0)));
  return rows.map((r) => ({
    name: r.name,
    value: r.net_pnl_usd,
    width: r.net_pnl_usd === null ? 0 : Math.round((Math.abs(r.net_pnl_usd) / max) * 100),
    negative: (r.net_pnl_usd ?? 0) < 0,
  }));
}

export type RegimeTableRow = RegimeRow & { name: string; stability: number | null };

export function regimeRows(analysis: ResearchAnalysis | null | undefined): RegimeTableRow[] {
  const rows = analysis?.regimes?.by_regime ?? {};
  const rank = (name: string) => {
    const i = REGIME_ORDER.indexOf(name);
    return i === -1 ? REGIME_ORDER.length : i;
  };
  return Object.keys(rows)
    .sort((a, b) => rank(a) - rank(b) || a.localeCompare(b))
    .map((name) => ({ ...rows[name], name, stability: rows[name].positive_window_share }));
}

/** Where the regime results come from: the analysis or nothing (never the
 *  retrospective window label). Fits only with positive evidence. */
export function bestWorst(analysis: ResearchAnalysis | null | undefined) {
  return {
    best: analysis?.regimes?.best ?? [],
    worst: analysis?.regimes?.worst ?? [],
    insufficient: analysis?.regimes?.insufficient ?? [],
  };
}

/** Whether the combined analysis may be shown: only once the whole planned
 *  run finished (generation 0: all five blocks; later generations: their
 *  development blocks), and only when the backend computed it. */
export function analysisState(batch: {
  analysis_ready: boolean;
  progress?: { done: number; total: number } | null;
  analysis?: ResearchAnalysis | null;
}): { state: "waiting" | "unavailable" | "ready"; done: number; total: number } {
  const done = batch.progress?.done ?? 0;
  const total = batch.progress?.total ?? 0;
  if (!batch.analysis_ready) return { state: "waiting", done, total };
  if (!batch.analysis || batch.analysis.status === "unavailable") return { state: "unavailable", done, total };
  return { state: "ready", done, total };
}

/** The analyses the AI cited for a proposal, matched by its index. */
export function proposalBasis(
  index: number | null | undefined,
  stored: { proposals?: AiProposalBasis[] | null } | null | undefined,
): { used: string[]; unsupported: string[] } {
  const row = (stored?.proposals ?? []).find((p) => p.index === index);
  return { used: row?.analyses_used ?? [], unsupported: row?.unsupported_analyses ?? [] };
}

/** The data gaps worth a line, or null when there were none. */
export function dataGaps(analysis: ResearchAnalysis | null | undefined) {
  const q = analysis?.data_quality;
  if (!q) return null;
  const marks = (q.stale_mark_days ?? 0) + (q.unmarked_open_days ?? 0);
  if (!q.missing_candles && !marks && !q.fill_candles_missing && !(q.unknown_blocks ?? []).length) return null;
  return {
    missingCandles: q.missing_candles ?? 0,
    gapMarks: marks,
    fillCandlesMissing: q.fill_candles_missing ?? 0,
    unknownBlocks: q.unknown_blocks ?? [],
  };
}

/** "trades_below_20" -> "trades below 20". */
export function reasonText(reason: string, labels: Record<string, string>): string {
  if (labels[reason]) return labels[reason];
  return reason.replace(/_/g, " ");
}

export function fmtPct(value: number | null | undefined, digits = 2): string {
  return value === null || value === undefined ? "—" : `${value.toFixed(digits)}%`;
}

export function fmtSignedPct(value: number | null | undefined, digits = 2): string {
  return value === null || value === undefined ? "—" : `${value >= 0 ? "+" : ""}${value.toFixed(digits)}%`;
}

export function fmtUsd(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined) return "—";
  return `${value < 0 ? "-" : ""}$${Math.abs(value).toFixed(digits)}`;
}

export function fmtSignedUsd(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined) return "—";
  return `${value >= 0 ? "+" : "-"}$${Math.abs(value).toFixed(digits)}`;
}

/** One research strategy in the Strategy Advisor report. */
export type AdvisorResearchProfile = {
  batch_id: string;
  generation: number;
  lineage_root: string | null;
  profile_label?: string | null;
  strategy_family?: string | null;
  symbol: string | null;
  timeframe_minutes: number | null;
  parameter_overrides?: Record<string, string>;
  development_period?: { start: string; end: string } | null;
  analysis: ResearchAnalysis | null;
  parent_comparison?: AnalysisComparison | null;
  ai: {
    status?: string | null;
    analysis_basis?: AiAnalysisBasis | null;
    risks: AiRisk[];
    proposals: AiProposalBasis[];
  } | null;
};

export type RegimeRankingItem = {
  batch_id: string;
  strategy: string | null;
  generation: number;
  t_stat: number | null;
  trades: number | null;
  net_pnl_usd: number | null;
};

export type AdvisorResearchAnalyses = {
  available: boolean;
  reason?: string;
  profiles: AdvisorResearchProfile[];
  rankings: {
    comparison_key: string;
    symbol: string | null;
    timeframe_minutes: number | null;
    development_period?: { start: string; end: string } | null;
    strategies: number;
    regimes: Record<string, { fits: RegimeRankingItem[]; does_not_fit: RegimeRankingItem[]; insufficient: RegimeRankingItem[] }>;
  }[];
};

export function profileName(p: Pick<AdvisorResearchProfile, "profile_label" | "strategy_family" | "batch_id">): string {
  return p.profile_label?.trim() || p.strategy_family || p.batch_id;
}

/** The comparable rankings with at least one regime that has a strategy
 *  with positive or negative evidence (insufficient-only groups say nothing). */
export function informativeRankings(analyses: AdvisorResearchAnalyses | null | undefined) {
  return (analyses?.rankings ?? []).filter((group) =>
    Object.values(group.regimes).some((r) => r.fits.length > 0 || r.does_not_fit.length > 0),
  );
}
