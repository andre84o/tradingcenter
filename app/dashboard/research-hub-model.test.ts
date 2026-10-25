// Run: npm test (node --test, no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  isShortBatch,
  isTwoSidedBatch,
  HUB_PROFILES_PATH,
  HUB_QUEUE_PATH,
  STRATEGY_LAB_BUILT_EVENT,
  newLabStrategies,
  notifyStrategyLabBuilt,
  approvePath,
  approveRequest,
  canApprove,
  resetPath,
  resetRequest,
  runNowPath,
  runNowRequest,
  runNowState,
  jobRunNow,
  batchRunNow,
  requestedRunNowIds,
  jobChains,
  jobMetrics,
  jobName,
  jobState,
  jobTone,
  selectedProfile,
  testSymbols,
  symbolRows,
  startRequest,
  type HubJob,
  type HubProfile,
  type JobProposal,
  nextStepPath,
  nextStepRequest,
  profileOptionLabel,
  profileStrategyNames,
  bothTested,
  profileTests,
  testTone,
  fullValidationOffer,
  failedCard,
  visibleCards,
  archiveLineagePath,
  activeJobIds,
  someJobFinished,
  startStatus,
  testActive,
  hubCopyText,
  failedChain,
  archiveChainPath,
} from "./research-hub-model.ts";

test("profileStrategyNames: the queue's human names per profile key, once each", () => {
  const names = profileStrategyNames(
    [
      { profile: "multi-factor-trend-a-4h-adx", strategy_full_name: "Lisa Jönsson" },
      { profile: "multi-factor-trend-a-4h-adx", strategy_full_name: " Lisa Jönsson " },
      { profile: null, strategy_full_name: "Nobody" },
      { profile: "trend-following", strategy_full_name: null },
    ],
    [{ profile: "multi-factor-trend-a-4h", strategy_full_name: "Kerstin Nyström" }],
  );
  assert.deepEqual(names.get("multi-factor-trend-a-4h-adx"), ["Lisa Jönsson"]);
  assert.deepEqual(names.get("multi-factor-trend-a-4h"), ["Kerstin Nyström"]);
  assert.equal(names.has("trend-following"), false);
});

const profiles: HubProfile[] = [
  {
    key: "breakout-trend-v2",
    label: "Breakout trend v2 (1h)",
    strategy_family: "breakout-trend-v2-1h",
    spec_version: "v2",
    timeframe: "1h",
    timeframe_minutes: 60,
    symbols: ["BTC/USD", "ETH/USD"],
    steps: [{ step: 0, kind: "in_sample", start: "2020-01-01", end: "2021-12-31" }],
  },
  {
    key: "trend-following",
    label: "Trend following v3 (1d)",
    strategy_family: "trend-following-1d",
    spec_version: "v3",
    timeframe: "1d",
    timeframe_minutes: 1440,
    symbols: ["ETH/USD"],
    steps: [{ step: 0, kind: "in_sample", start: "2020-01-01", end: "2021-12-31" }],
  },
];

const proposal: JobProposal = {
  id: "p1",
  status: "proposed",
  explanation: "Stoppet ligger för nära.",
  parameter: "stop_min_distance_atr",
  current_value: "1",
  proposed_value: "0.6",
  invalid_reason: null,
  rerun_entry_id: null,
  has_next_step: true,
  can_approve: true,
};

const job: HubJob = {
  id: "breakout-trend-v2-btc-usd-s0",
  profile: "breakout-trend-v2",
  profile_label: "Breakout trend v2 (1h)",
  strategy_family: "breakout-trend-v2-1h",
  spec_version: "v2",
  step: 0,
  step_kind: "in_sample",
  test_period: { start: "2020-01-01", end: "2021-12-31" },
  symbols: ["BTC/USD"],
  status: "rejected",
  result: { trade_count: 0, net_pnl_usd: "0", evidence_level: "REJECTED", rejection_reason: "insufficient_trades" },
  ai_proposal: proposal,
};

test("queue statuses map to the five card states", () => {
  assert.equal(jobState({ status: "pending" }), "pending");
  assert.equal(jobState({ status: "running" }), "running");
  assert.equal(jobState({ status: "completed" }), "completed");
  assert.equal(jobState({ status: "rejected" }), "failed");
  assert.equal(jobState({ status: "failed" }), "failed");
  assert.equal(jobState({ status: "skipped_insufficient_data" }), "missing_data");
  assert.equal(jobTone("pending"), "warn");
  assert.equal(jobTone("completed"), "pos");
  assert.equal(jobTone("failed"), "neg");
  assert.equal(jobTone("missing_data"), "neutral");
});

test("card name and metrics", () => {
  assert.equal(jobName(job), "Breakout trend v2 (1h)");
  assert.equal(jobName({ ...job, strategy_full_name: "Björn Bengtsson" }), "Björn Bengtsson");
  assert.deepEqual(jobMetrics(job), {
    trades: 0,
    netPnlUsd: 0,
    returnPct: null,
    winRatePct: null,
    maxDrawdownPct: null,
    feesUsd: null,
    windows: null,
    windowCapitalUsd: null,
    windowDays: null,
    evidenceLevel: "REJECTED",
    rejectionReason: "insufficient_trades",
  });
  assert.deepEqual(jobMetrics({ result: null }), {
    trades: null,
    netPnlUsd: null,
    returnPct: null,
    winRatePct: null,
    maxDrawdownPct: null,
    feesUsd: null,
    windows: null,
    windowCapitalUsd: null,
    windowDays: null,
    evidenceLevel: null,
    rejectionReason: null,
  });
});

test("the form picks a profile; BTC/USD and ETH/USD are tested together", () => {
  assert.equal(selectedProfile(profiles, "")?.key, "breakout-trend-v2");
  assert.equal(selectedProfile(profiles, "trend-following")?.key, "trend-following");
  assert.equal(selectedProfile([], "x"), null);
  assert.deepEqual(testSymbols({ symbols: ["DOGE/USD", "ETH/USD", "BTC/USD", "XRP/USD"] }), ["BTC/USD", "ETH/USD"]);
  // A profile without one of them tests the other only.
  assert.deepEqual(testSymbols({ symbols: ["ETH/USD"] }), ["ETH/USD"]);
  assert.deepEqual(testSymbols(null), []);
});

test("start sends a profile, nothing else (the backend picks the symbols)", () => {
  const init = startRequest("breakout-trend-v2", "tok");
  assert.equal(init.method, "POST");
  assert.deepEqual(JSON.parse(String(init.body)), { profile: "breakout-trend-v2" });
  assert.equal((init.headers as Record<string, string>).Authorization, "Bearer tok");
  assert.equal(HUB_QUEUE_PATH, "/v1/research/queue");
  assert.equal(HUB_PROFILES_PATH, "/v1/research/profiles");
});

test("only an approvable proposal shows the button", () => {
  assert.equal(canApprove(proposal), true);
  assert.equal(canApprove({ ...proposal, can_approve: false, has_next_step: false }), false);
  assert.equal(canApprove({ ...proposal, id: null }), false);
  assert.equal(canApprove(null), false);
  assert.equal(approvePath("a b"), "/v1/research/proposals/a%20b/approve");
  assert.equal(approveRequest("tok").method, "POST");
});

test("run again and remove only touch the queue job", () => {
  assert.equal(resetPath("breakout-trend-v2-1h-v2-2020-2021-btc"), "/v1/research/queue/breakout-trend-v2-1h-v2-2020-2021-btc/reset");
  assert.equal(resetRequest("tok").method, "POST");
});

test("an approved rerun joins its parent's card", () => {
  const step0: HubJob = { ...job, id: "a-s0" };
  const step1: HubJob = { ...job, id: "a-s1", step: 1, status: "pending", parent_id: "a-s0", result: null };
  const step2: HubJob = { ...job, id: "a-s2", step: 2, status: "pending", parent_id: "a-s1", result: null };
  const other: HubJob = { ...job, id: "b-s0", symbols: ["ETH/USD"] };
  // The API lists newest first.
  const chains = jobChains([step2, other, step1, step0]);
  assert.deepEqual(chains.map((c) => c.id), ["a-s0", "b-s0"]);
  assert.deepEqual(chains[0].jobs.map((j) => j.id), ["a-s0", "a-s1", "a-s2"]);
  assert.equal(chains[0].latest.id, "a-s2");
  assert.deepEqual(chains[1].jobs.map((j) => j.id), ["b-s0"]);
  // A parent no longer in the queue leaves the job on its own card.
  assert.deepEqual(jobChains([{ ...step1, parent_id: "gone" }]).map((c) => c.id), ["a-s1"]);
  // A parent cycle never loops and keeps every job.
  const loop = jobChains([{ ...step0, parent_id: "a-s1" }, step1]);
  assert.equal(loop.flatMap((c) => c.jobs).length, 2);
});

test("run now is offered for a waiting job and shows when it was asked", () => {
  assert.equal(runNowPath("a/b"), "/v1/research/queue/a%2Fb/run-now");
  assert.equal(runNowRequest("tok").method, "POST");
  assert.equal(runNowState({ can_run_now: true, run_now_requested_at: null }), "available");
  assert.equal(runNowState({ can_run_now: true, run_now_requested_at: "2026-10-21T12:00:00Z" }), "requested");
  assert.equal(runNowState({ can_run_now: false, run_now_requested_at: null }), null);
  assert.equal(runNowState({}), null);
});

test("the run-now area shows waiting, asked and running so the operator does not click again", () => {
  const job = { id: "j1", status: "pending", can_run_now: true, run_now_requested_at: null, current_step: null };
  assert.equal(jobRunNow(job).phase, "available");
  assert.equal(jobRunNow(job).entryId, "j1");
  // Asked on this page: requested before the queue read confirms it.
  assert.equal(jobRunNow(job, new Set(["j1"])).phase, "requested");
  assert.equal(jobRunNow({ ...job, run_now_requested_at: "2026-10-22T08:00:00Z" }).phase, "requested");
  const running = jobRunNow({ ...job, status: "running", can_run_now: false, current_step: "walk_forward" });
  assert.equal(running.phase, "running");
  assert.equal(running.step, "walk_forward");
  assert.equal(jobRunNow({ ...job, status: "completed", can_run_now: false }).phase, null);

  const block = (n: number, status: string, entry: string | null, step: string | null = null) => ({
    block: n, kind: "development", period: { start: "", end: "" }, entry_id: entry, status,
    current_step: step, holdout: false, metrics: null,
  });
  const waiting = { blocks: [block(1, "completed", "b1"), block(2, "pending", "b2"), block(3, "pending", "b3")] };
  assert.deepEqual(
    [batchRunNow(waiting as never, new Set()).phase, batchRunNow(waiting as never, new Set()).entryId],
    ["available", "b2"],
  );
  assert.equal(batchRunNow(waiting as never, new Set(["b2"])).phase, "requested");
  const busy = { blocks: [block(1, "completed", "b1"), block(2, "running", "b2", "preflight"), block(3, "pending", "b3")] };
  const view = batchRunNow(busy as never, new Set());
  assert.deepEqual([view.phase, view.block, view.total, view.step], ["running", 2, 3, "preflight"]);
  assert.equal(batchRunNow({ blocks: [block(1, "completed", "b1")] } as never, new Set()).phase, null);

  assert.deepEqual(
    [...requestedRunNowIds([{ id: "a", run_now_requested_at: "x" }, { id: "b", run_now_requested_at: null }])],
    ["a"],
  );
});

test("job metrics explain money: return, capital per window, win rate, drawdown, fees", () => {
  const job = {
    result: {
      trade_count: 15,
      net_pnl_usd: "0.41707689",
      return_pct: "0.40204225679030037",
      win_rate_pct: "53.333333333333336",
      max_drawdown_pct: "1.71429241",
      fees_and_slippage_usd: "4.5",
      window_count: 6,
      window_capital_usd: "100",
      window_test_days: 90,
    },
  };
  const m = jobMetrics(job);
  assert.equal(m.trades, 15);
  assert.ok(Math.abs((m.returnPct ?? 0) - 0.402) < 0.001);
  assert.equal(m.windowCapitalUsd, 100);
  assert.equal(m.windows, 6);
  assert.equal(m.windowDays, 90);
  assert.ok(Math.abs((m.winRatePct ?? 0) - 53.33) < 0.01);
  assert.equal(m.maxDrawdownPct, 1.71429241);
  assert.equal(m.feesUsd, 4.5);
  assert.deepEqual(symbolRows(job), []);
});

test("older results without the new fields stay unknown, several symbols get rows", () => {
  const m = jobMetrics({ result: { trade_count: 3, net_pnl_usd: "-1" } });
  assert.equal(m.returnPct, null);
  assert.equal(m.windows, null);
  assert.equal(m.windowDays, null);
  assert.equal(jobMetrics({ result: null }).returnPct, null);
  const rows = symbolRows({
    result: {
      trade_count: 3,
      net_pnl_usd: "1",
      per_symbol: {
        "BTC/USD": { trade_count: 2, net_pnl_usd: 2, compound_return_pct: 1.5 },
        "ETH/USD": { trade_count: 1, net_pnl_usd: -1, compound_return_pct: null },
      },
    },
  });
  assert.deepEqual(rows, [
    { symbol: "BTC/USD", trades: 2, netPnlUsd: 2, returnPct: 1.5 },
    { symbol: "ETH/USD", trades: 1, netPnlUsd: -1, returnPct: null },
  ]);
});

test("Strategy Lab profiles and the next-step call", () => {
  assert.equal(nextStepPath("strategy-lab-a-s0"), "/v1/research/queue/strategy-lab-a-s0/next-step");
  assert.equal(nextStepRequest("tok").method, "POST");
  assert.equal(profileOptionLabel({ label: "EMA (5m)", source: "strategy_lab" }, "Strategy Lab · {label}"), "Strategy Lab · EMA (5m)");
  assert.equal(profileOptionLabel({ label: "Mean reversion v6 (1h)", source: "profile" }, "Strategy Lab · {label}"), "Mean reversion v6 (1h)");
});

test("a Strategy Lab build tells the Research Hub to re-read its strategy list", () => {
  const target = new EventTarget();
  const previous = (globalThis as { window?: unknown }).window;
  (globalThis as { window?: unknown }).window = target;
  let reloads = 0;
  target.addEventListener(STRATEGY_LAB_BUILT_EVENT, () => {
    reloads += 1;
  });
  try {
    notifyStrategyLabBuilt();
    notifyStrategyLabBuilt();
    assert.equal(reloads, 2);
  } finally {
    (globalThis as { window?: unknown }).window = previous;
  }
});

test("the header counts built Strategy Lab strategies until a test starts", () => {
  const profiles = [
    { key: "strategy-lab-a-v1-4h", source: "strategy_lab" as const },
    { key: "strategy-lab-b-v1-1h", source: "strategy_lab" as const },
    { key: "strategy-lab-c-v1-15m", source: "strategy_lab" as const },
    { key: "breakout-trend-60m", source: "profile" as const },
  ];
  // a: never tested; b: an autopilot test waits for tonight (pending);
  // c: its test ran; the fixed profile never counts.
  const jobs = [
    { profile: "strategy-lab-b-v1-1h", status: "pending" },
    { profile: "strategy-lab-c-v1-15m", status: "completed" },
    { profile: "breakout-trend-60m", status: "pending" },
  ];
  assert.deepEqual(newLabStrategies(profiles, jobs), ["strategy-lab-a-v1-4h", "strategy-lab-b-v1-1h"]);
  // As soon as b's test runs, or fails, it leaves the count.
  assert.deepEqual(newLabStrategies(profiles, [...jobs, { profile: "strategy-lab-b-v1-1h", status: "running" }]), ["strategy-lab-a-v1-4h"]);
  assert.deepEqual(newLabStrategies(profiles, [...jobs, { profile: "strategy-lab-a-v1-4h", status: "failed" }, { profile: "strategy-lab-b-v1-1h", status: "completed" }]), []);
  assert.deepEqual(newLabStrategies([], []), []);
});

/* Research Validation v2 batches. */
import {
  batchTone,
  blockFigures,
  blockTone,
  canRemoveBatch,
  changesText,
  classificationTone,
  declinePath,
  declineRequest,
  legacyJobs,
  lineageCards,
  resettableBlocks,
  runnableEntry,
  type HubBatch,
} from "./research-hub-model.ts";

function batchOf(changes: Partial<HubBatch>): HubBatch {
  return {
    batch_id: "b-g0",
    generation: 0,
    lineage_root: "b-g0",
    parent_batch_id: null,
    profile: "breakout-trend-v2",
    symbol: "BTC/USD",
    timeframe_minutes: 60,
    parameter_overrides: {},
    state: "pending",
    progress: { done: 0, total: 5 },
    blocks: [1, 2, 3, 4, 5].map((n) => ({
      block: n,
      kind: n === 5 ? "holdout" : n <= 2 ? "development" : "validation",
      period: { start: "2020-01-01", end: "2021-03-31" },
      entry_id: `b-g0-b${n}`,
      status: "pending",
      holdout: n === 5,
      metrics: null,
    })),
    development: { blocks: [1, 2, 3, 4], aggregate: {}, gate: null, evidence: { classification: "incomplete", reasons: [] } },
    holdout: null,
    analysis_ready: false,
    analysis: null,
    proposals: [],
    parent_comparison: null,
    lineage: { root: "b-g0", generations: [], variants_tested: 0, holdout: { holdout_runs: 0 } },
    ...changes,
  } as HubBatch;
}

test("lineage cards group generations under the original strategy, latest last", () => {
  const g0 = batchOf({});
  const g1 = batchOf({ batch_id: "b-g1", generation: 1, parent_batch_id: "b-g0" });
  const other = batchOf({ batch_id: "c-g0", lineage_root: "c-g0" });
  const cards = lineageCards([g1, other, g0]);
  assert.deepEqual(cards.map((c) => c.root), ["b-g0", "c-g0"]);
  assert.deepEqual(cards[0].batches.map((b) => b.generation), [0, 1]);
  assert.equal(cards[0].latest.batch_id, "b-g1");
});

test("block jobs leave the legacy job cards", () => {
  assert.deepEqual(legacyJobs([{ id: "a" }, { id: "b", batch_id: "x" }]).map((j) => j.id), ["a"]);
});

test("insufficient evidence is never shown as a loss", () => {
  assert.equal(classificationTone("insufficient_trades"), "neutral");
  assert.equal(classificationTone("insufficient_data"), "neutral");
  assert.equal(classificationTone("failed"), "neg");
  assert.equal(classificationTone("passed"), "pos");
  assert.equal(batchTone("development_completed"), "pos");
  assert.equal(blockTone("skipped_insufficient_data"), "neutral");
});

test("batch actions: run now on the first pending block, reset failed blocks, remove only without results", () => {
  const b = batchOf({});
  assert.equal(runnableEntry(b), "b-g0-b1");
  assert.equal(canRemoveBatch(b), true);
  const done = batchOf({
    blocks: b.blocks.map((x) => (x.block === 1 ? { ...x, status: "completed" } : x.block === 2 ? { ...x, status: "failed" } : x)),
  });
  assert.equal(canRemoveBatch(done), false);
  assert.deepEqual(resettableBlocks(done).map((x) => x.block), [2]);
});

test("figures, changes and the decline call", () => {
  const f = blockFigures({ trade_count: 12, net_pnl_usd: "-1.5", tested_share: 0.79 });
  assert.equal(f.trades, 12);
  assert.equal(f.netPnlUsd, -1.5);
  assert.equal(f.testedShare, 0.79);
  assert.equal(blockFigures(null).trades, null);
  assert.equal(changesText({ trail_atr_multiple: "4" }), "trail_atr_multiple = 4");
  assert.equal(changesText({}), "");
  assert.equal(declinePath("a b"), "/v1/research/proposals/a%20b/decline");
  assert.equal(declineRequest("tok").method, "POST");
});


test("profileTests: the original BTC/ETH test per profile for the Strategi picker", () => {
  const batch = (symbol: string, generation: number, state: string, classification: string, profile = "p") => ({
    profile, generation, symbol, state,
    development: { evidence: { classification, reasons: [] } },
  }) as unknown as HubBatch;
  const batches = [
    batch("ETH/USD", 0, "failed", "incomplete"),
    batch("BTC/USD", 0, "completed", "passed"),
    batch("ETH/USD", 0, "completed", "insufficient_trades"), // queued again: the newer wins
    batch("BTC/USD", 1, "completed", "failed"), // a later generation is not the original test
    batch("BTC/USD", 0, "completed", "failed", "other"),
  ];
  const tests = profileTests(batches, "p");
  assert.deepEqual(tests.map((t) => [t.symbol, t.state, t.classification]), [
    ["BTC/USD", "completed", "passed"],
    ["ETH/USD", "completed", "insufficient_trades"],
  ]);
  assert.equal(bothTested(tests), true);
  assert.equal(bothTested(tests.slice(0, 1)), false);
  assert.equal(bothTested([{ symbol: "BTC/USD", state: "completed", classification: "passed" },
    { symbol: "ETH/USD", state: "running", classification: "incomplete" }]), false);
  assert.deepEqual(tests.map(testTone), ["pos", "warn"]);
  // A waiting or running test is yellow, so it is not started again by mistake.
  assert.equal(testTone({ symbol: "BTC/USD", state: "running", classification: null }), "warn");
  assert.equal(testTone({ symbol: "BTC/USD", state: "failed", classification: null }), "neg");
});


test("fullValidationOffer: offered only when the newest generation passed on BTC and ETH", () => {
  const batch = (symbol: string, generation: number, classification: string, state = "completed") => ({
    candidate_id: "c", generation, symbol, state,
    development: { evidence: { classification, reasons: [] } },
  }) as unknown as HubBatch;
  const passed = [batch("BTC/USD", 0, "passed"), batch("ETH/USD", 0, "passed")];
  assert.deepEqual(fullValidationOffer(passed, [], "c"), { state: "offered", candidateId: "c" });
  assert.deepEqual(fullValidationOffer(passed, [], null), { state: "none" });
  const one = fullValidationOffer([batch("BTC/USD", 0, "passed"), batch("ETH/USD", 0, "insufficient_trades")], [], "c");
  assert.equal(one.state, "not_passed");
  // A newer generation decides.
  assert.equal(fullValidationOffer([...passed, batch("BTC/USD", 1, "failed")], [], "c").state, "not_passed");
  const queued = fullValidationOffer(passed, [{ id: "fv", kind: "candidate_validation", candidate_id: "c", status: "pending" }], "c");
  assert.deepEqual(queued, { state: "queued", entry: { id: "fv", status: "pending" } });
});


test("archived Research Hub cards: hidden by default, failed ones offered for archiving", () => {
  const card = (state: string, classification: string, archived = false) => ({
    root: `${state}-${classification}-${archived}`,
    latest: { archived, state, development: { evidence: { classification, reasons: [] } } } as unknown as HubBatch,
  });
  const cards = [card("completed", "failed"), card("completed", "passed"), card("completed", "failed", true), card("running", "incomplete")];
  assert.deepEqual(visibleCards(cards, false).map((c) => c.root), ["completed-failed-false", "completed-passed-false", "running-incomplete-false"]);
  assert.deepEqual(visibleCards(cards, true).map((c) => c.root), ["completed-failed-true"]);
  assert.deepEqual(cards.filter(failedCard).map((c) => c.root), ["completed-failed-false"]);
  assert.equal(failedCard(card("completed", "blocked")), true);
  assert.equal(failedCard(card("completed", "insufficient_trades")), false);
  assert.equal(archiveLineagePath("mf a/b"), "/v1/research/queue/lineages/mf%20a%2Fb/archive");
});


test("someJobFinished: Strategy Lab reloads when a waiting or running job finished", () => {
  const before = activeJobIds([
    { id: "a", status: "running" }, { id: "b", status: "pending" }, { id: "c", status: "completed" },
  ]);
  assert.deepEqual([...before].sort(), ["a", "b"]);
  assert.equal(someJobFinished(before, activeJobIds([{ id: "a", status: "running" }, { id: "b", status: "running" }])), false);
  assert.equal(someJobFinished(before, activeJobIds([{ id: "a", status: "completed" }, { id: "b", status: "running" }])), true);
  // A job removed from the queue counts as gone, too.
  assert.equal(someJobFinished(before, activeJobIds([{ id: "b", status: "pending" }])), true);
  assert.equal(someJobFinished(new Set(), activeJobIds([{ id: "x", status: "running" }])), false);
});


test("startStatus: Starta test is disabled once BTC and ETH are already started", () => {
  const t = (symbol: string, state: string) => ({ symbol, state, classification: null });
  const symbols = ["BTC/USD", "ETH/USD"];
  assert.equal(startStatus([], symbols).state, "ready");
  assert.deepEqual(startStatus([t("BTC/USD", "pending")], symbols), {
    state: "partial", started: ["BTC/USD"], remaining: ["ETH/USD"],
  });
  assert.equal(startStatus([t("BTC/USD", "running"), t("ETH/USD", "completed")], symbols).state, "started");
  // A failed test may be queued again.
  assert.equal(startStatus([t("BTC/USD", "failed"), t("ETH/USD", "completed")], symbols).state, "partial");
  assert.equal(testActive(t("BTC/USD", "in_progress")), true);
  assert.equal(testActive(t("BTC/USD", "completed")), false);
  assert.equal(testActive(t("BTC/USD", "failed")), false);
});


test("hubCopyText: what clicking a Research Hub test's name copies", () => {
  assert.equal(hubCopyText("Lisa Jönsson", 328, "multi-factor-trend-a-4h-adx"), "Lisa Jönsson #328 · multi-factor-trend-a-4h-adx");
  assert.equal(hubCopyText("trend-following", null, "trend-following"), "trend-following");
});


test("failedChain: an older card whose latest step was rejected or failed", () => {
  const chain = (status: string, archived = false) => ({ latest: { status, archived } as HubJob });
  assert.equal(failedChain(chain("rejected")), true);
  assert.equal(failedChain(chain("failed")), true);
  assert.equal(failedChain(chain("completed")), false);
  assert.equal(failedChain(chain("rejected", true)), false);
  assert.equal(archiveChainPath("trend-following-btc-usd-s0"), "/v1/research/queue/trend-following-btc-usd-s0/archive");
});


test("variantSymbol: 'Testa på <symbol>' posts only the symbol to the batch", async () => {
  const { variantSymbolPath, variantSymbolRequest } = await import("./research-hub-model.ts");
  assert.equal(
    variantSymbolPath("multi-factor-trend-a-4h-trail-btc-usd-g1-2"),
    "/v1/research/queue/batches/multi-factor-trend-a-4h-trail-btc-usd-g1-2/test-on-symbol",
  );
  const init = variantSymbolRequest("ETH/USD", "tok");
  assert.equal(init.method, "POST");
  assert.deepEqual(JSON.parse(String(init.body)), { symbol: "ETH/USD" });
});


test("validated strategies: no full-validation button, their cards in their own view", async () => {
  const { fullValidationOffer, validatedCard, visibleCards } = await import("./research-hub-model.ts");
  const batch = (symbol: string, status: string | null = null) =>
    ({
      candidate_id: "c", generation: 0, symbol, state: "completed", strategy_status: status,
      development: { evidence: { classification: "passed", reasons: [] } },
    }) as unknown as HubBatch;
  const passed = [batch("BTC/USD"), batch("ETH/USD")];
  // Passed on both symbols but already validated or a Challenger: no button.
  assert.deepEqual(fullValidationOffer(passed, [], "c", "validated"), { state: "validated", status: "validated" });
  assert.deepEqual(fullValidationOffer(passed, [], "c", "challenger"), { state: "validated", status: "challenger" });
  // A finished full validation that rejected it.
  const done = [{ id: "fv", kind: "candidate_validation", candidate_id: "c", status: "completed" }];
  assert.deepEqual(fullValidationOffer(passed, done, "c", "rejected"), { state: "failed" });
  // "rejected" without a full validation (an older status) still offers it.
  assert.deepEqual(fullValidationOffer(passed, [], "c", "rejected"), { state: "offered", candidateId: "c" });
  assert.deepEqual(fullValidationOffer(passed, [], "c", "draft"), { state: "offered", candidateId: "c" });

  const card = (root: string, statuses: (string | null)[], archived = false) => ({
    root,
    batches: statuses.map((s) => batch("BTC/USD", s)),
    latest: { ...batch("BTC/USD", statuses.at(-1) ?? null), archived } as HubBatch,
  });
  // A variant (newer generation) that became a Challenger moves the whole card.
  const cards = [card("plain", [null]), card("variant", [null, "challenger"]), card("valid", ["validated"]), card("old", ["validated"], true)];
  assert.equal(validatedCard(cards[1]), true);
  assert.deepEqual(visibleCards(cards, "active").map((c) => c.root), ["plain"]);
  assert.deepEqual(visibleCards(cards, "validated").map((c) => c.root), ["variant", "valid"]);
  assert.deepEqual(visibleCards(cards, "archived").map((c) => c.root), ["old"]);
});

test("a SHORT card is marked only when the API says so (older APIs are long)", () => {
  assert.equal(isShortBatch({ direction: "short" }), true);
  assert.equal(isShortBatch({ direction: "long" }), false);
  assert.equal(isShortBatch({}), false);
});

test("a two-sided card is marked LONG + SHORT, not SHORT", () => {
  assert.equal(isTwoSidedBatch({ direction: "both" }), true);
  assert.equal(isShortBatch({ direction: "both" }), false);
  assert.equal(isTwoSidedBatch({ direction: "short" }), false);
});

import {
  filterPickerOptions,
  finishedOption,
  pickerChoices,
  pickerStatus,
  type PickerFilter,
  type SymbolTest,
} from "./research-hub-model.ts";

const done = (cls: string): SymbolTest[] => [
  { symbol: "BTC/USD", state: "completed", classification: cls },
  { symbol: "ETH/USD", state: "completed", classification: cls },
];
const pickerOptions = [
  { value: "a", label: "Trend 4h", meta: "4h", direction: "long", timeframeMinutes: 240, tests: [] },
  { value: "b", label: "Fade SHORT", meta: "1h", direction: "short", timeframeMinutes: 60, tests: done("failed") },
  { value: "c", label: "Trend L+S", meta: "4h", direction: "both", timeframeMinutes: 240,
    tests: [{ symbol: "BTC/USD", state: "running", classification: null }] },
  { value: "d", label: "Winner", meta: "4h", direction: "long", timeframeMinutes: 240, tests: done("passed") },
];
const noFilter: PickerFilter = { query: "", direction: null, timeframeMinutes: null, status: null, showFinished: false };
const values = (f: Partial<PickerFilter>, selected = "") =>
  filterPickerOptions(pickerOptions, { ...noFilter, ...f }, selected).shown.map((o) => o.value);

test("picker status: to test, running, done; finished = done and not passed on both", () => {
  assert.equal(pickerStatus([]), "todo");
  assert.equal(pickerStatus(pickerOptions[2].tests), "running");
  assert.equal(pickerStatus(done("failed")), "done");
  assert.equal(finishedOption(done("failed")), true);
  assert.equal(finishedOption(done("passed")), false);
  assert.equal(finishedOption([]), false);
});

test("the picker hides finished strategies until asked, a search or the selection shows them", () => {
  const plain = filterPickerOptions(pickerOptions, noFilter);
  assert.deepEqual(plain.shown.map((o) => o.value), ["a", "c", "d"]);
  assert.equal(plain.hiddenFinished, 1);
  assert.deepEqual(values({ showFinished: true }), ["a", "b", "c", "d"]);
  assert.deepEqual(values({ query: "fade" }), ["b"]);
  assert.deepEqual(values({ status: "done" }), ["b", "d"]);
  assert.deepEqual(values({}, "b"), ["a", "b", "c", "d"]);
});

test("the picker filters on direction, timeframe and status, and lists only present choices", () => {
  assert.deepEqual(values({ direction: "long" }), ["a", "d"]);
  assert.deepEqual(values({ direction: "both" }), ["c"]);
  assert.deepEqual(values({ timeframeMinutes: 60, showFinished: true }), ["b"]);
  assert.deepEqual(values({ status: "running" }), ["c"]);
  assert.deepEqual(values({ status: "todo", direction: "long" }), ["a"]);
  assert.deepEqual(pickerChoices(pickerOptions), { timeframes: [60, 240], directions: ["long", "short", "both"] });
  assert.deepEqual(pickerChoices([{ value: "x", label: "x" }]), { timeframes: [], directions: ["long"] });
});

import { sideRows } from "./research-hub-model.ts";

test("a two-sided result lists LONG then SHORT with win rate and which side lost", () => {
  const rows = sideRows({
    passed: false,
    failing_sides: ["SHORT"],
    sides: {
      SHORT: { trades: 9, wins: 3, net_pnl_usd: "-8.10" },
      LONG: { trades: 14, wins: 8, net_pnl_usd: "23.40" },
    },
  });
  assert.deepEqual(rows.map((r) => [r.side, r.trades, Math.round(r.winRatePct ?? -1), r.netUsd, r.positive]), [
    ["LONG", 14, 57, 23.4, true],
    ["SHORT", 9, 33, -8.1, false],
  ]);
  // Results stored before wins were counted: no win rate, never a guess.
  assert.equal(sideRows({ passed: true, failing_sides: [], sides: { LONG: { trades: 2, net_pnl_usd: "1" } } })[0].winRatePct, null);
  assert.deepEqual(sideRows(null), []);
});
