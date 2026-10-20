// Run: npm test (node --test, no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  HUB_CARDS_PATH,
  HUB_EXPERIMENTS_PATH,
  addCardRequest,
  approvePath,
  approveRequest,
  canApprove,
  cardState,
  cardTone,
  detailMetrics,
  exitReasons,
  explainRequest,
  pickableExperiments,
  removeCardPath,
  removeCardRequest,
  tradeCount,
  windowSharpe,
  type HubExperiment,
} from "./research-hub-model.ts";

const base: HubExperiment = {
  id: "e1",
  name: "breakout-trend-v2 A BTC/USD",
  status: "completed",
  symbol: "BTC/USD",
  lineage: "breakout-trend-v2-1h",
  strategy_type: "research_rule_spec_v1",
  summary: {
    strategy: {
      trade_count: 12,
      net_pnl_usd: "4.25",
      compound_return_pct: "3.1",
      win_rate_pct: "41.7",
      worst_max_drawdown_pct: "2.4",
    },
    evidence_level: "EXPLORATORY_SIGNAL",
  },
};

test("cards are green when completed, red when rejected or failed, yellow when running", () => {
  assert.equal(cardState(base), "completed");
  assert.equal(cardTone(cardState(base)), "pos");
  const rejected = { ...base, summary: { ...base.summary, evidence_level: "REJECTED" } };
  assert.equal(cardState(rejected), "rejected");
  assert.equal(cardTone(cardState(rejected)), "neg");
  assert.equal(cardState({ ...base, status: "failed" }), "failed");
  assert.equal(cardTone("failed"), "neg");
  assert.equal(cardState({ ...base, status: "running" }), "running");
  assert.equal(cardTone("running"), "warn");
});

test("card and modal read the persisted summary", () => {
  assert.equal(tradeCount(base), 12);
  assert.equal(tradeCount({ ...base, summary: { trade_count: 3 } }), 3);
  assert.deepEqual(detailMetrics(base), {
    trades: 12,
    netPnlUsd: 4.25,
    compoundReturnPct: 3.1,
    winRatePct: 41.7,
    maxDrawdownPct: 2.4,
    evidenceLevel: "EXPLORATORY_SIGNAL",
  });
});

test("exit reasons prefer the persisted diagnosis", () => {
  const withDiagnosis = {
    ...base,
    summary: {
      ...base.summary,
      exit_reason_counts: { signal_exit: 1 },
      diagnosis: { trade_diagnosis: [{ exit_reasons: { research_atr_trailing_stop_exit: 7 } }] },
    },
  };
  assert.deepEqual(exitReasons(withDiagnosis), { research_atr_trailing_stop_exit: 7 });
  assert.deepEqual(
    exitReasons({ ...base, summary: { exit_reason_counts: { signal_exit: 1 } } }),
    { signal_exit: 1 },
  );
});

test("window Sharpe matches the report formula", () => {
  const windows = [1, 3, -1, 5].map((r, i) => ({
    test_start: `2022-0${i + 1}-01T00:00:00Z`,
    test_end: new Date(Date.parse(`2022-0${i + 1}-01T00:00:00Z`) + 90 * 86_400_000).toISOString(),
    strategy_return_pct: String(r),
  }));
  // mean 2, sample sd sqrt(20/3), annualised by sqrt(365/90).
  const expected = (2 / Math.sqrt(20 / 3)) * Math.sqrt(365 / 90);
  assert.ok(Math.abs((windowSharpe(windows) ?? 0) - expected) < 1e-9);
  assert.equal(windowSharpe(windows.slice(0, 1)), null);
});

test("the add list matches the form and skips tests that already are cards", () => {
  const eth = { ...base, id: "e2", symbol: "ETH/USD" };
  const trend = { ...base, id: "e3", lineage: "trend-following-1d" };
  const rows = [base, eth, trend];
  assert.deepEqual(pickableExperiments(rows, "", "").map((e) => e.id), ["e1", "e2", "e3"]);
  assert.deepEqual(pickableExperiments(rows, "breakout-trend-v2", "").map((e) => e.id), ["e1", "e2"]);
  assert.deepEqual(pickableExperiments(rows, "", "ETH/USD").map((e) => e.id), ["e2"]);
  assert.deepEqual(pickableExperiments(rows, "", "", ["e1", "e3"]).map((e) => e.id), ["e2"]);
});

test("adding and removing a card call the hub endpoints", () => {
  const add = addCardRequest("e1", "tok");
  assert.equal(add.method, "POST");
  assert.deepEqual(JSON.parse(String(add.body)), { experiment_id: "e1" });
  assert.equal(HUB_CARDS_PATH, "/v1/research/hub/cards");
  assert.equal(removeCardPath("e1"), "/v1/research/hub/cards/e1");
  const remove = removeCardRequest("tok");
  assert.equal(remove.method, "DELETE");
  assert.equal(remove.body, undefined);
});

test("the AI call posts the experiment id to the explain endpoint", () => {
  const init = explainRequest("e1", "tok");
  assert.equal(init.method, "POST");
  assert.deepEqual(JSON.parse(String(init.body)), { experiment_id: "e1" });
  assert.equal((init.headers as Record<string, string>).Authorization, "Bearer tok");
  assert.equal(HUB_EXPERIMENTS_PATH, "/v1/research/experiments?experiment_type=walk_forward&limit=200");
});

test("only a proposed AI proposal can be approved, through the approve endpoint", () => {
  const proposal = {
    id: "p1",
    status: "proposed" as const,
    explanation: "Stoppet ligger för nära.",
    parameter: "stop_min_distance_atr",
    current_value: "1",
    proposed_value: "0.6",
    created_at: "2026-10-21T00:00:00Z",
    rerun_entry_id: null,
  };
  assert.equal(canApprove(proposal), true);
  assert.equal(canApprove({ ...proposal, status: "invalid", parameter: null, proposed_value: null }), false);
  assert.equal(canApprove({ ...proposal, status: "approved" }), false);
  assert.equal(canApprove({ ...proposal, status: "queued", rerun_entry_id: "x-ai1" }), false);
  assert.equal(canApprove(null), false);
  assert.equal(approvePath("p1"), "/v1/research/proposals/p1/approve");
  assert.equal(approveRequest("tok").method, "POST");
});
