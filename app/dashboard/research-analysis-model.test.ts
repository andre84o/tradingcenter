// Run: npm test (node --test, no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  analysisState,
  bestWorst,
  dataGaps,
  distributionBars,
  evidenceTone,
  fmtPct,
  fmtSignedUsd,
  informativeRankings,
  proposalBasis,
  reasonText,
  regimeRows,
  riskFigures,
  stressBars,
  stressRows,
  type AdvisorResearchAnalyses,
  type ResearchAnalysis,
  type RiskAnalysis,
  type StressScenarioRow,
} from "./research-analysis-model.ts";
import { validationAnalyses, type LabProposal } from "./strategy-lab-proposals-model.ts";
import { researchAnalysis } from "../i18n/dashboard/research-analysis.ts";

const risk = (over: Partial<RiskAnalysis> = {}): RiskAnalysis => ({
  status: "ok",
  reasons: [],
  observations: 1440,
  var_95_pct: 4.1,
  cvar_95_pct: 4.9,
  cvar_95_ci_90_pct: [4.7, 5.1],
  worst_day_pct: -6.1,
  distribution: [
    { from_pct: -6, to_pct: -4.5, count: 10 },
    { from_pct: -4.5, to_pct: -1, count: 40 },
    { from_pct: -1, to_pct: 3, count: 80 },
  ],
  ...over,
});

const scenario = (net: number, over: Partial<StressScenarioRow> = {}): StressScenarioRow => ({
  trades: { requested: 10, full: 10, partial: 0, skipped: 0, capacity_unknown: 0 },
  executable_share: 1,
  net_pnl_usd: net,
  net_pnl_delta_usd: 0,
  net_pnl_change_pct_of_baseline: 0,
  execution_cost_usd: 1,
  execution_cost_delta_usd: 0,
  mean_window_return_pct: 0,
  max_drawdown_pct: 3,
  max_drawdown_delta_pct: 0,
  edge_survives: null,
  ...over,
});

const analysis = (over: Partial<ResearchAnalysis> = {}): ResearchAnalysis => ({
  status: "ok",
  reasons: [],
  blocks: [1, 2, 3, 4],
  missing_blocks: [],
  risk: risk(),
  liquidity_stress: {
    status: "ok",
    reasons: [],
    worst_scenario: "combined_severe",
    edge_survives_all: false,
    scenarios: {
      combined_severe: scenario(-5),
      custom_x: scenario(1),
      baseline: scenario(10),
      wider_spread: scenario(8),
    },
  },
  regimes: {
    best: ["trend_up"],
    worst: ["volatile"],
    insufficient: ["unknown"],
    by_regime: {
      volatile: { evidence: "negative_evidence", reasons: [], trades: 40, net_pnl_usd: -9, mean_trade_return_pct: -0.4, t_stat: -2.2, windows_with_trades: 8, positive_window_share: 0.1, max_drawdown_pct: 9, consistent_across_blocks: true },
      unknown: { evidence: "insufficient_evidence", reasons: ["no_point_in_time_regime_label"], trades: 3, net_pnl_usd: 1, mean_trade_return_pct: 0.1, t_stat: null, windows_with_trades: 1, positive_window_share: 1, max_drawdown_pct: 0, consistent_across_blocks: null },
      trend_up: { evidence: "positive_evidence", reasons: [], trades: 60, net_pnl_usd: 20, mean_trade_return_pct: 0.5, t_stat: 3.1, windows_with_trades: 12, positive_window_share: 0.8, max_drawdown_pct: 5, consistent_across_blocks: true },
    },
  },
  ...over,
});

test("insufficient risk evidence shows no VaR/CVaR figure", () => {
  assert.deepEqual(riskFigures(risk()), { status: "ok", var95: 4.1, cvar95: 4.9, interval: [4.7, 5.1] });
  const thin = riskFigures(risk({ status: "insufficient_evidence", var_95_pct: 3, cvar_95_pct: 4 }));
  assert.equal(thin.status, "insufficient_evidence");
  assert.equal(thin.var95, null);
  assert.equal(thin.cvar95, null);
  assert.equal(thin.interval, null);
  assert.equal(riskFigures(undefined).status, "unavailable");
});

test("the distribution chart marks the 5% tail only with sufficient evidence", () => {
  const bars = distributionBars(risk());
  assert.deepEqual(bars.map((b) => b.height), [13, 50, 100]);
  assert.deepEqual(bars.map((b) => b.tail), [true, false, false]);
  assert.ok(distributionBars(risk({ status: "insufficient_evidence" })).every((b) => !b.tail));
});

test("stress rows start with the normal backtest, then the defaults, then custom", () => {
  const rows = stressRows(analysis().liquidity_stress);
  assert.deepEqual(rows.map((r) => r.name), ["baseline", "wider_spread", "combined_severe", "custom_x"]);
  assert.equal(rows[0].baseline, true);
  const bars = stressBars(rows);
  assert.equal(bars[0].width, 100);
  assert.equal(bars[2].negative, true);
  assert.deepEqual(stressRows(undefined), []);
});

test("regime rows follow the classifier's order; fits only with positive evidence", () => {
  assert.deepEqual(regimeRows(analysis()).map((r) => r.name), ["trend_up", "volatile", "unknown"]);
  assert.deepEqual(bestWorst(analysis()), { best: ["trend_up"], worst: ["volatile"], insufficient: ["unknown"] });
  assert.equal(evidenceTone("positive_evidence"), "pos");
  assert.equal(evidenceTone("negative_evidence"), "neg");
  // Insufficient evidence and unavailable are never green.
  assert.equal(evidenceTone("insufficient_evidence"), "warn");
  assert.equal(evidenceTone("unavailable"), "warn");
});

test("the combined analysis is shown only once every planned test window finished", () => {
  assert.deepEqual(analysisState({ analysis_ready: false, progress: { done: 4, total: 5 }, analysis: analysis() }), {
    state: "waiting",
    done: 4,
    total: 5,
  });
  assert.equal(analysisState({ analysis_ready: true, progress: { done: 5, total: 5 }, analysis: null }).state, "unavailable");
  assert.equal(
    analysisState({ analysis_ready: true, progress: { done: 5, total: 5 }, analysis: analysis({ status: "unavailable" }) }).state,
    "unavailable",
  );
  assert.equal(analysisState({ analysis_ready: true, progress: { done: 5, total: 5 }, analysis: analysis() }).state, "ready");
});

test("an AI proposal's basis is matched by index", () => {
  const stored = { proposals: [{ index: 0, analyses_used: ["regime"], unsupported_analyses: ["risk"] }, { index: 1 }] };
  assert.deepEqual(proposalBasis(0, stored), { used: ["regime"], unsupported: ["risk"] });
  assert.deepEqual(proposalBasis(1, stored), { used: [], unsupported: [] });
  assert.deepEqual(proposalBasis(7, null), { used: [], unsupported: [] });
});

test("reason codes read through the labels, unknown ones readable", () => {
  const labels = researchAnalysis.en.reasons;
  assert.equal(reasonText("observations_below_250", labels), "fewer than 250 daily observations");
  assert.equal(reasonText("some_new_code", labels), "some new code");
  assert.equal(fmtPct(null), "—");
  assert.equal(fmtSignedUsd(-1.5), "-$1.50");
});

test("advisor rankings without positive or negative evidence say nothing", () => {
  const analyses: AdvisorResearchAnalyses = {
    available: true,
    profiles: [],
    rankings: [
      { comparison_key: "a", symbol: "BTC/USD", timeframe_minutes: 60, strategies: 1, regimes: { range: { fits: [], does_not_fit: [], insufficient: [{ batch_id: "b", strategy: "s", generation: 0, t_stat: null, trades: 3, net_pnl_usd: 1 }] } } },
      { comparison_key: "b", symbol: "BTC/USD", timeframe_minutes: 60, strategies: 2, regimes: { trend_up: { fits: [{ batch_id: "c", strategy: "s", generation: 0, t_stat: 3, trades: 50, net_pnl_usd: 5 }], does_not_fit: [], insufficient: [] } } },
    ],
  };
  assert.deepEqual(informativeRankings(analyses).map((g) => g.comparison_key), ["b"]);
  assert.deepEqual(informativeRankings(null), []);
});

test("Strategy Lab lists the original before its improved versions", () => {
  const item = (batch_id: string, generation: number, symbol = "BTC/USD") => ({
    batch_id,
    generation,
    parent_batch_id: null,
    symbol,
    timeframe_minutes: 60,
    parameter_overrides: {},
    state: "completed",
    progress: { done: 5, total: 5 },
    analysis_ready: true,
    analysis: null,
    parent_comparison: null,
    ai: null,
  });
  const p = { tests: { tests: [], finished: 0, positive: 0, validation_analyses: [item("z", 1), item("a", 0), item("e", 0, "ETH/USD")] } } as Pick<
    LabProposal,
    "tests"
  >;
  assert.deepEqual(validationAnalyses(p).map((i) => i.batch_id), ["a", "z", "e"]);
  assert.deepEqual(validationAnalyses({ tests: undefined }), []);
});

test("the analysis texts are Swedish and English with the same keys", () => {
  const keys = (o: unknown, prefix = ""): string[] =>
    o && typeof o === "object" ? Object.entries(o).flatMap(([k, v]) => keys(v, `${prefix}${k}.`)) : [prefix];
  assert.deepEqual(keys(researchAnalysis.sv).sort(), keys(researchAnalysis.en).sort());
  assert.notEqual(researchAnalysis.sv.title, researchAnalysis.en.title);
  // Trading terms stay English in both.
  assert.equal(researchAnalysis.en.insufficientEvidence, "Insufficient Evidence");
  assert.equal(researchAnalysis.sv.insufficientEvidence, "Insufficient Evidence");
  // No text calls a strategy safe.
  assert.ok(!/\bis safe\b|\bsafe strategy\b/i.test(JSON.stringify(researchAnalysis.en)));
});

test("data gaps are shown only when there were any, and scenario statuses carry through", () => {
  assert.equal(dataGaps(analysis()), null);
  assert.equal(
    dataGaps(analysis({ data_quality: { missing_candles: 0, unmarked_open_days: 0, stale_mark_days: 0, fill_candles_missing: 0, unknown_blocks: [] } })),
    null,
  );
  assert.deepEqual(
    dataGaps(analysis({ data_quality: { missing_candles: 22, unmarked_open_days: 0, stale_mark_days: 2, fill_candles_missing: 1, unknown_blocks: [3] } })),
    { missingCandles: 22, gapMarks: 2, fillCandlesMissing: 1, unknownBlocks: [3] },
  );
  const rows = stressRows({
    status: "ok",
    reasons: [],
    worst_scenario: null,
    edge_survives_all: null,
    scenarios: { thin_order_book: scenario(1, { status: "insufficient_evidence", reasons: ["fill_volume_missing_for_1_trades"], edge_survives: null }) },
  });
  assert.equal(rows[0].status, "insufficient_evidence");
  assert.equal(reasonText("mark_to_market_data_gaps", researchAnalysis.en.reasons), "too many position days without their own candle (data gaps)");
});
