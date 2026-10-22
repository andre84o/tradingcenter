// Run: npm test (node --test, no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  jointSummary,
  probabilityText,
  reportOfKind,
  robustnessPath,
  scenarioRows,
  stateRows,
  type RobustnessReport,
} from "./research-robustness-model.ts";

function report(kind: RobustnessReport["report_kind"], status: RobustnessReport["status"], body: RobustnessReport["report"]): RobustnessReport {
  return {
    id: `${kind}-1`,
    report_kind: kind,
    report_version: "v1",
    input_fingerprint: "a".repeat(64),
    experiment_id: kind === "joint_stress" ? null : "e1",
    experiment_ids: ["e1"],
    symbol: "BTC/USD",
    timeframe_minutes: 60,
    status,
    seed: 20261022,
    simulations: 2000,
    sample_size: 40,
    created_at: null,
    report: body,
  };
}

const group = (trades: number, status: "READY" | "INSUFFICIENT_DATA", extra = {}) => ({
  status,
  trades,
  wins: 1,
  losses: trades - 1,
  net_pnl_usd: -1,
  fees_and_slippage_usd: 0.5,
  windows_with_trades: 3,
  positive_windows: 1,
  ...extra,
});

test("the robustness path encodes the experiment id", () => {
  assert.equal(robustnessPath("a b"), "/v1/research/experiments/a%20b/robustness");
});

test("state rows keep the fixed order and hide ratios of a thin group", () => {
  const profile = report("volatility_profile", "READY", {
    by_state: {
      unknown: group(2, "INSUFFICIENT_DATA"),
      expanded: group(12, "READY", { win_rate_pct: 25, profit_factor: 0.8, mean_trade_return_pct: -0.1 }),
      compressed: group(3, "INSUFFICIENT_DATA"),
    },
    market_state_share: { candles: 100, share: { compressed: 0.2, normal: 0.6, expanded: 0.2, unknown: 0 } },
  });
  const rows = stateRows(profile);
  assert.deepEqual(rows.map((r) => r.state), ["compressed", "expanded", "unknown"]);
  assert.equal(rows[0].winRatePct, null);
  assert.equal(rows[0].sufficient, false);
  assert.equal(rows[1].winRatePct, 25);
  assert.equal(rows[1].positiveWindows, "1/3");
  assert.equal(rows[1].marketShare, 0.2);
  assert.deepEqual(stateRows(null), []);
});

test("an insufficient stress report never shows a risk figure", () => {
  const stress = report("monte_carlo_stress", "INSUFFICIENT_DATA", { reasons: ["too_few_trades"], scenarios: {} });
  assert.deepEqual(scenarioRows(stress), []);
});

test("scenario rows read the percentiles of each scenario in order", () => {
  const dist = (p5: number, p50: number, p95: number) => ({
    mean: p50,
    percentiles: { p5, p50, p95 },
    expected_shortfall_5pct: p5,
  });
  const stress = report("monte_carlo_stress", "READY", {
    scenarios: {
      combined: {
        observed: { net_pnl_usd: -3 },
        probability_negative_net_pnl: 0.9,
        distributions: { net_pnl_usd: dist(-9, -3, 1), max_window_drawdown_pct: dist(2, 4, 8), max_losing_streak: dist(3, 5, 9) },
      },
      baseline: {
        observed: { net_pnl_usd: 2 },
        probability_negative_net_pnl: 0.25,
        distributions: { net_pnl_usd: dist(-4, 2, 6), max_window_drawdown_pct: dist(1, 3, 6), max_losing_streak: dist(2, 4, 7) },
      },
    },
  });
  const rows = scenarioRows(stress);
  assert.deepEqual(rows.map((r) => r.scenario), ["baseline", "combined"]);
  assert.equal(rows[0].pnlP5, -4);
  assert.equal(rows[0].drawdownP95, 6);
  assert.equal(rows[0].intraDrawdownP95, null);
  assert.equal(rows[1].probabilityNegative, 0.9);
  assert.equal(probabilityText(rows[1].probabilityNegative), "90.0%");
  assert.equal(probabilityText(null), "—");
});

test("joint summary reports concurrency and withholds probabilities when not ready", () => {
  const ready = report("joint_stress", "READY", {
    probability_negative_combined_net_pnl: 0.4,
    probability_both_symbols_negative: 0.2,
    concurrent_exposure: { overlapping_trade_pairs: 5, concurrent_exposure_minutes: 90 },
    correlated_exposure: { status: "READY", pairwise_correlations: [{ correlation: "0.81000000" }] },
  });
  const summary = jointSummary(ready)!;
  assert.equal(summary.probabilityNegative, 0.4);
  assert.equal(summary.concurrentHours, 1.5);
  assert.equal(summary.correlation, 0.81);
  const thin = jointSummary(report("joint_stress", "INSUFFICIENT_DATA", {
    reasons: ["windows_not_synchronized"],
    probability_negative_combined_net_pnl: 0.4,
  }))!;
  assert.equal(thin.probabilityNegative, null);
  assert.deepEqual(thin.reasons, ["windows_not_synchronized"]);
  assert.equal(jointSummary(null), null);
});

test("reportOfKind picks the report of a kind", () => {
  const a = report("volatility_profile", "READY", {});
  const b = report("monte_carlo_stress", "READY", {});
  assert.equal(reportOfKind([a, b], "monte_carlo_stress"), b);
  assert.equal(reportOfKind([a], "joint_stress"), null);
});
