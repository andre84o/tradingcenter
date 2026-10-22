// Research robustness reports (Volatility Intelligence v1, Monte Carlo
// Stress Testing v1): pure data mapping for the Research Hub popup. No React
// and no imports, so `node --test` runs it without a bundler
// (app/dashboard/research-robustness-model.test.ts).
//
// The backend computes and stores the reports offline
// (backend/app/services/research_robustness.py); the dashboard only reads
// GET /v1/research/experiments/{id}/robustness. Research only: a simulated
// path is never a trade, independent evidence or an extra out-of-sample
// window, and nothing here changes a trading decision.

export type ReportStatus = "READY" | "INSUFFICIENT_DATA" | "LIMIT_EXCEEDED";
export type ReportKind = "volatility_profile" | "monte_carlo_stress" | "joint_stress";

export type GroupMetrics = {
  status: ReportStatus;
  trades: number;
  wins: number;
  losses: number;
  net_pnl_usd: number;
  fees_and_slippage_usd: number;
  windows_with_trades: number;
  positive_windows: number;
  win_rate_pct?: number;
  profit_factor?: number | null;
  mean_trade_return_pct?: number;
  realized_drawdown_usd?: number;
  positive_window_share?: number | null;
};

export type Observation = {
  close_time: string;
  volatility_20_pct: number | null;
  volatility_daily_pct: number | null;
  volatility_annualized_pct: number | null;
  volatility_percentile: number | null;
  state: string;
  trend: string;
};

export type Distribution = {
  mean: number;
  percentiles: Record<string, number>;
  expected_shortfall_5pct: number;
};

export type StressScenario = {
  observed: Record<string, number>;
  probability_negative_net_pnl: number;
  distributions: Record<string, Distribution>;
};

export type RobustnessReport = {
  id: string;
  report_kind: ReportKind;
  report_version: string;
  input_fingerprint: string;
  experiment_id: string | null;
  experiment_ids: string[];
  symbol: string | null;
  timeframe_minutes: number | null;
  status: ReportStatus;
  seed: number | null;
  simulations: number | null;
  sample_size: number | null;
  created_at: string | null;
  report: {
    reasons?: string[];
    by_state?: Record<string, GroupMetrics>;
    states_worked?: string[];
    states_failed?: string[];
    period_end_observation?: Observation | null;
    market_state_share?: { candles: number; share: Record<string, number> | null };
    evidence_partition?: { holdout: boolean };
    scenarios?: Record<string, StressScenario>;
    observed_mark_to_market?: { worst_window_drawdown_pct: number | null };
    intra_trade_estimate_available?: boolean;
    block_length?: number;
    probability_negative_combined_net_pnl?: number;
    probability_both_symbols_negative?: number;
    concurrent_exposure?: { overlapping_trade_pairs: number; concurrent_exposure_minutes: number };
    correlated_exposure?: {
      status: string;
      pairwise_correlations?: { correlation: string | null }[];
    } | null;
    distributions?: Record<string, Distribution | null>;
  };
};

export type RobustnessResponse = { experiment_id: string; reports: RobustnessReport[] };

export const STATE_ORDER = ["compressed", "normal", "expanded", "unknown"] as const;
export const SCENARIO_ORDER = ["baseline", "cost_x2", "cost_plus_10bps", "degraded_market", "combined"] as const;

export function robustnessPath(experimentId: string): string {
  return `/v1/research/experiments/${encodeURIComponent(experimentId)}/robustness`;
}

/** The newest report of one kind (the API returns one per kind and
 *  experiment set, newest first per kind). */
export function reportOfKind(reports: RobustnessReport[], kind: ReportKind): RobustnessReport | null {
  return reports.find((r) => r.report_kind === kind) ?? null;
}

export type StateRow = {
  state: string;
  trades: number;
  netPnlUsd: number;
  winRatePct: number | null;
  profitFactor: number | null;
  meanTradeReturnPct: number | null;
  drawdownUsd: number | null;
  positiveWindows: string;
  sufficient: boolean;
  marketShare: number | null;
};

/** One row per volatility state with trades, in a fixed order. Ratios are
 *  null for a group below the backend's trade floor. */
export function stateRows(report: RobustnessReport | null): StateRow[] {
  const groups = report?.report.by_state ?? {};
  const share = report?.report.market_state_share?.share ?? null;
  const names = [
    ...STATE_ORDER.filter((s) => s in groups),
    ...Object.keys(groups).filter((s) => !(STATE_ORDER as readonly string[]).includes(s)).sort(),
  ];
  return names.map((state) => {
    const g = groups[state];
    return {
      state,
      trades: g.trades,
      netPnlUsd: g.net_pnl_usd,
      winRatePct: g.win_rate_pct ?? null,
      profitFactor: g.profit_factor ?? null,
      meanTradeReturnPct: g.mean_trade_return_pct ?? null,
      drawdownUsd: g.realized_drawdown_usd ?? null,
      positiveWindows: `${g.positive_windows}/${g.windows_with_trades}`,
      sufficient: g.status === "READY",
      marketShare: share ? share[state] ?? null : null,
    };
  });
}

export type ScenarioRow = {
  scenario: string;
  probabilityNegative: number;
  pnlP5: number | null;
  pnlMedian: number | null;
  drawdownP95: number | null;
  intraDrawdownP95: number | null;
  streakP95: number | null;
  observedPnl: number | null;
};

function percentile(d: Distribution | null | undefined, key: string): number | null {
  const value = d?.percentiles?.[key];
  return typeof value === "number" ? value : null;
}

/** One row per stress scenario; empty unless the report is READY (an
 *  insufficient sample never shows a risk figure). */
export function scenarioRows(report: RobustnessReport | null): ScenarioRow[] {
  if (!report || report.status !== "READY") return [];
  const scenarios = report.report.scenarios ?? {};
  const names = [
    ...SCENARIO_ORDER.filter((s) => s in scenarios),
    ...Object.keys(scenarios).filter((s) => !(SCENARIO_ORDER as readonly string[]).includes(s)).sort(),
  ];
  return names.map((scenario) => {
    const s = scenarios[scenario];
    const d = s.distributions ?? {};
    return {
      scenario,
      probabilityNegative: s.probability_negative_net_pnl,
      pnlP5: percentile(d.net_pnl_usd, "p5"),
      pnlMedian: percentile(d.net_pnl_usd, "p50"),
      drawdownP95: percentile(d.max_window_drawdown_pct, "p95"),
      intraDrawdownP95: percentile(d.max_window_intra_trade_drawdown_estimate_pct, "p95"),
      streakP95: percentile(d.max_losing_streak, "p95"),
      observedPnl: typeof s.observed?.net_pnl_usd === "number" ? s.observed.net_pnl_usd : null,
    };
  });
}

export type JointSummary = {
  ready: boolean;
  probabilityNegative: number | null;
  probabilityBothNegative: number | null;
  overlappingTrades: number | null;
  concurrentHours: number | null;
  correlation: number | null;
  correlationStatus: string | null;
  reasons: string[];
};

export function jointSummary(report: RobustnessReport | null): JointSummary | null {
  if (!report) return null;
  const r = report.report;
  const raw = r.correlated_exposure?.pairwise_correlations?.[0]?.correlation ?? null;
  const correlation = raw === null ? null : Number(raw);
  const minutes = r.concurrent_exposure?.concurrent_exposure_minutes;
  return {
    ready: report.status === "READY",
    probabilityNegative: report.status === "READY" ? r.probability_negative_combined_net_pnl ?? null : null,
    probabilityBothNegative: report.status === "READY" ? r.probability_both_symbols_negative ?? null : null,
    overlappingTrades: r.concurrent_exposure?.overlapping_trade_pairs ?? null,
    concurrentHours: typeof minutes === "number" ? Math.round((minutes / 60) * 10) / 10 : null,
    correlation: correlation !== null && Number.isFinite(correlation) ? correlation : null,
    correlationStatus: r.correlated_exposure?.status ?? null,
    reasons: r.reasons ?? [],
  };
}

/** A probability (0-1) as a percent with one decimal. */
export function probabilityText(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(1)}%`;
}

export function shortFingerprint(value: string): string {
  return value.slice(0, 12);
}
