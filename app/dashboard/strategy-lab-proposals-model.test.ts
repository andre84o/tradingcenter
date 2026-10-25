import { test } from "node:test";
import assert from "node:assert/strict";

import {
  actionPath,
  startableSymbols,
  step0Blocker,
  type LabTest,
  actionRequest,
  blockerKey,
  budgetNotice,
  comparisonRows,
  evidenceTone,
  falsificationValues,
  groupProposals,
  knowledgeGroups,
  volatilityFacts,
  learningTone,
  latestRun,
  multipleTestingWarning,
  newProposalCount,
  newlyReadyIds,
  paperMissingText,
  proposalHeadline,
  proposalNeedsDecision,
  testCurve,
  riskFacts,
  ruleText,
  sectionOf,
  statusTone,
  tabLabel,
  WORKFLOW_TABS,
  testFigures,
  type KnowledgeRef,
  type LabProposal,
} from "./strategy-lab-proposals-model.ts";

const WORDS = { between: "mellan", and: "och", signal: "signal" };

function proposal(status: LabProposal["status"], finished = 0): Pick<LabProposal, "status" | "tests"> {
  return { status, tests: { tests: [], finished, positive: 0 } };
}

test("proposals land in the workflow section their status and tests say", () => {
  assert.equal(sectionOf(proposal("proposed")), "proposals");
  for (const s of ["approved", "building", "build_failed", "needs_capability", "awaiting_code_approval", "code_work_approved"] as const)
    assert.equal(sectionOf(proposal(s)), "inProgress");
  assert.equal(sectionOf(proposal("ready_for_test")), "ready");
  assert.equal(sectionOf(proposal("ready_for_test", 1)), "results");
  assert.equal(sectionOf(proposal("rejected")), "closed");
  assert.equal(sectionOf(proposal("duplicate")), "closed");
  const grouped = groupProposals([proposal("proposed"), proposal("ready_for_test", 2)] as LabProposal[]);
  assert.equal(grouped.proposals.length, 1);
  assert.equal(grouped.results.length, 1);
});

test("status tones", () => {
  assert.equal(statusTone("ready_for_test"), "pos");
  assert.equal(statusTone("build_failed"), "neg");
  assert.equal(statusTone("awaiting_code_approval"), "warn");
  assert.equal(statusTone("duplicate"), "neutral");
});

test("rules read as plain conditions with their timeframe", () => {
  assert.equal(ruleText({ feature: "rsi_14", operator: "between", value: [55, 70], timeframe: "signal" }, WORDS), "rsi_14 mellan 55 och 70 (signal)");
  assert.equal(ruleText({ feature: "close_price", operator: "gt", compare_to: "ema_200", timeframe: 240 }, WORDS), "close_price > ema_200 (4h)");
  assert.equal(ruleText({ feature: "higher_low", operator: "eq", value: true, timeframe: 1440 }, WORDS), "higher_low = true (1d)");
});

test("risk facts", () => {
  const facts = riskFacts({
    stop: { type: "atr", atr_multiple: 2 },
    take_profit_rr: null,
    max_hold_hours: 48,
    trailing_stop: { atr_multiple: 3, activation_r: 1 },
    breakeven: null,
    partial_exit: { trigger_r: 1, fraction: 0.5 },
  });
  assert.deepEqual(facts.map((f) => f.key), ["stop", "target", "maxHold", "trailing", "partial"]);
  assert.equal(facts[1].value, "—");
  assert.deepEqual(riskFacts(null), []);
});

test("test figures and the multiple-testing warning", () => {
  const f = testFigures({ status: "rejected", result: { trade_count: 12, net_pnl_usd: "-3.5", return_pct: null } });
  assert.equal(f.finished, true);
  assert.equal(f.netPnlUsd, -3.5);
  assert.equal(f.returnPct, null);
  assert.equal(testFigures({ status: "pending", result: null }).trades, null);
  assert.equal(multipleTestingWarning({ tested_on_same_data: 3 }), "many");
  assert.equal(multipleTestingWarning({ tested_on_same_data: 1 }), null);
});

test("decision calls", () => {
  assert.equal(actionPath("a b", "approve"), "/v1/strategy-lab/proposals/a%20b/approve");
  const reject = actionRequest("reject", "tok", "  för likt  ");
  assert.equal(reject.method, "POST");
  assert.equal(reject.body, JSON.stringify({ reason: "för likt" }));
  assert.equal(actionRequest("approve", "tok").body, undefined);
  assert.equal((actionRequest("approve", "tok").headers as Record<string, string>).Authorization, "Bearer tok");
});

test("latest discovery run skips a running one", () => {
  const run = (status: "running" | "completed") => ({
    id: status, status, trigger: "scheduled", skip_reason: null, error: null, ai_calls: 0, model: null,
    estimated_cost_usd: "0", proposals_created: 0, duplicates: 0, invalid: 0, started_at: null, finished_at: null,
  });
  assert.equal(latestRun([run("running"), run("completed")])?.id, "completed");
  assert.equal(latestRun([]), null);
});

test("evidence status tones never present an unverified holdout as clean", () => {
  assert.equal(evidenceTone("HOLDOUT_CHAIN_UNSEEN"), "pos");
  assert.equal(evidenceTone("HOLDOUT_EXPOSED"), "neg");
  assert.equal(evidenceTone("HOLDOUT_INDEPENDENCE_UNVERIFIED"), "warn");
  assert.equal(evidenceTone("DEVELOPMENT"), "neutral");
  assert.equal(evidenceTone(null), "neutral");
});

test("comparison rows keep a fixed order and blockers map to their keys", () => {
  const rows = comparisonRows({
    metrics: [
      { metric: "trade_count", new: "40", old: "30", delta: "10", better: null },
      { metric: "return_pct", new: "5.5", old: "3", delta: "2.5", better: "new" },
      { metric: "max_drawdown_pct", new: "9", old: "4", delta: "5", better: "old" },
      { metric: "average_r", new: null, old: "0.2", delta: null, better: null },
    ],
  });
  assert.deepEqual(rows.map((r) => r.metric), ["return_pct", "max_drawdown_pct", "trade_count"]);
  assert.equal(rows[0].deltaNumber, 2.5);
  assert.equal(comparisonRows({ metrics: undefined }).length, 0);
  assert.equal(blockerKey("missing_symbol:a"), "missing_symbol");
  assert.equal(blockerKey("different_period"), "different_period");
});

test("the budget notice says when the AI budget stopped or nearly stopped a run", () => {
  const discovery = { daily_cost_limit_usd: "1.00", cost_today_usd: "0.10", budget_used_today_usd: "0.10" };
  assert.equal(budgetNotice(discovery, { budget_stopped: true }), "stopped");
  assert.equal(budgetNotice(discovery, { budget_stopped: false }), null);
  // Reservations and unsettled calls count, not only booked cost.
  assert.equal(budgetNotice({ ...discovery, budget_used_today_usd: "0.95" }, null), "near");
  assert.equal(budgetNotice({ daily_cost_limit_usd: "0", cost_today_usd: "0" }, null), null);
});

function ref(ref: string, kind: string, role: KnowledgeRef["role"] = "supports"): KnowledgeRef {
  return { ref, kind, role, title: ref, citations: [], provenance: {} };
}

test("cited knowledge is grouped into sources, tests, learnings and counter-evidence", () => {
  const g = knowledgeGroups([ref("S1", "S"), ref("R1", "R"), ref("T1", "T"), ref("M1", "M"), ref("T2", "T", "contradicts"), ref("S1", "S")]);
  assert.deepEqual(g.sources.map((r) => r.ref), ["S1"]);
  assert.deepEqual(g.tests.map((r) => r.ref), ["R1"]);
  assert.deepEqual(g.learnings.map((r) => r.ref), ["T1"]);
  assert.deepEqual(g.against.map((r) => r.ref), ["T2"]);
  assert.deepEqual(knowledgeGroups(undefined).sources, []);
});

test("learning verdicts get their tone and the falsification criterion its values", () => {
  assert.equal(learningTone("promising"), "pos");
  assert.equal(learningTone("falsified"), "neg");
  assert.equal(learningTone("insufficient_evidence"), "warn");
  assert.equal(learningTone("no_thesis"), "neutral");
  assert.equal(falsificationValues(null), null);
  const v = falsificationValues({ falsification: { min_trades: 30, min_net_return_pct: 0, max_drawdown_pct: 20,
    min_positive_window_share: 0.55, must_beat_buy_and_hold: true, notes: "" } });
  assert.deepEqual(v, { trades: 30, ret: 0, dd: 20, share: 55, buyHold: true });
});

test("step 0 can only be started for symbols without a pending, running, completed or rejected step 0", () => {
  const job = (symbol: string, step: number, status: string) =>
    ({ job_id: `${symbol}-${step}-${status}`, profile: "lab-p", timeframe: 240, symbols: [symbol], step, test_period: null,
       status, result: null, comparable: false, tested_on_same_data: null }) as LabTest;
  const tests = [job("BTC/USD", 0, "rejected"), job("ETH/USD", 0, "failed"), job("SOL/USD", 1, "completed")];
  assert.deepEqual(startableSymbols(tests, "lab-p", ["BTC/USD", "ETH/USD", "SOL/USD"]), ["ETH/USD", "SOL/USD"]);
  assert.equal(step0Blocker(tests, "lab-p", "BTC/USD")?.status, "rejected");
  assert.deepEqual(startableSymbols(tests, "other-profile", ["BTC/USD"]), ["BTC/USD"]);
});

type Item = Pick<LabProposal, "id" | "status" | "tests">;
const item = (id: string, status: LabProposal["status"], finished = 0): Item => ({
  id,
  status,
  tests: { tests: [], finished, positive: 0 },
});

test("the notification counts only new proposals waiting for a decision", () => {
  // DeepSeek proposes one strategy, then two more.
  assert.equal(newProposalCount([item("a", "proposed")]), 1);
  const three = [item("a", "proposed"), item("b", "proposed"), item("c", "proposed")];
  assert.equal(newProposalCount(three), 3);
  // Approve & Build (manual or autopilot): building, then ready_for_test.
  assert.equal(newProposalCount([item("a", "building"), item("b", "proposed"), item("c", "proposed")]), 2);
  assert.equal(newProposalCount([item("a", "ready_for_test"), item("b", "proposed"), item("c", "proposed")]), 2);
  // History is never new: rejected, duplicate, built, tested, failed builds.
  const history = [
    item("r", "rejected"),
    item("d", "duplicate"),
    item("t", "ready_for_test", 3),
    item("f", "build_failed"),
    item("n", "needs_capability"),
    item("w", "awaiting_code_approval"),
    item("x", "code_work_approved"),
    item("p", "approved"),
  ];
  assert.equal(newProposalCount(history), 0);
  // A failed build stays visible in "Under arbete", not as a new proposal.
  assert.equal(sectionOf(item("f", "build_failed")), "inProgress");
});

test("tabs never disappear and only Nya förslag shows a count above zero", () => {
  assert.deepEqual([...WORKFLOW_TABS], ["all", "proposals", "inProgress", "ready", "results", "closed"]);
  assert.equal(tabLabel("proposals", "Nya förslag", 3), "Nya förslag (3)");
  assert.equal(tabLabel("proposals", "Nya förslag", 1), "Nya förslag (1)");
  assert.equal(tabLabel("proposals", "Nya förslag", 0), "Nya förslag");
  for (const tab of WORKFLOW_TABS.filter((t) => t !== "proposals")) assert.equal(tabLabel(tab, "X", 5), "X");
  // Every tab has its own (possibly empty) list; an empty library groups to empty lists.
  const empty = groupProposals([]);
  for (const tab of WORKFLOW_TABS.filter((t) => t !== "all")) assert.deepEqual(empty[tab], []);
});

test("a strategy that becomes ready for test is announced once, manual or autopilot", () => {
  // First load: nothing is announced, whatever is already built.
  assert.deepEqual(newlyReadyIds(null, [item("old", "ready_for_test", 2)]), []);
  const before = new Set(["old"]);
  // Manual Approve & Build or an autopilot build: same transition.
  assert.deepEqual(newlyReadyIds(before, [item("old", "ready_for_test", 2), item("a", "ready_for_test")]), ["a"]);
  // Still building, rejected or failed: nothing for the Research Hub.
  assert.deepEqual(newlyReadyIds(before, [item("old", "ready_for_test"), item("b", "building"), item("c", "build_failed")]), []);
  // Already known: no repeat.
  assert.deepEqual(newlyReadyIds(new Set(["old", "a"]), [item("old", "ready_for_test"), item("a", "ready_for_test")]), []);
});

test("a reference's volatility analysis names only backed results, its experiment and quality", () => {
  const t = {
    worked: "worked in {states}",
    failed: "failed in {states}",
    insufficient: "too few trades in {states}",
    notReady: "insufficient data",
    experiment: "experiment {id}",
    quality: "evidence quality {quality}",
  };
  const v = {
    evidence_role: "derived_analysis",
    status: "READY",
    worked: [],
    failed: ["normal"],
    insufficient_states: ["compressed", "expanded"],
    trades: 29,
    experiment_id: "837f8914-2604-4fb3-888b-6ef03c5fdb9b",
    report_version: "volatility-intelligence-v1",
    input_fingerprint: "a".repeat(64),
  };
  assert.deepEqual(volatilityFacts(v, t, "weak"), [
    "failed in normal",
    "too few trades in compressed, expanded",
    "experiment 837f8914",
    "evidence quality weak",
  ]);
  assert.deepEqual(volatilityFacts({ ...v, status: "INSUFFICIENT_DATA", failed: [], insufficient_states: [] }, t, null), [
    "insufficient data",
    "experiment 837f8914",
  ]);
  assert.deepEqual(volatilityFacts(null, t, "weak"), []);
});

test("paperMissingText names what PAPER lacks, timeframes included, and keeps unknown codes", () => {
  const words = { breakeven: "flytt till breakeven", timeframe: "tidsramen {v}" };
  assert.deepEqual(
    paperMissingText(["breakeven", "timeframe:5m", "unresolved_required_features"], words),
    ["flytt till breakeven", "tidsramen 5m", "unresolved required features"],
  );
  assert.deepEqual(paperMissingText([], words), []);
});

test("proposalHeadline: newest finished test per symbol and timeframe, and the newest figures", () => {
  const test = (job: string, symbol: string, timeframe: number, status: string, ret: number | null, verdict?: string) =>
    ({
      job_id: job, profile: "p", timeframe, symbols: [symbol], step: 0, test_period: null, status,
      result: ret === null ? null : { trade_count: 12, return_pct: ret, max_drawdown_pct: 3 },
      comparable: true, tested_on_same_data: null,
      learning: verdict ? { verdict } : null,
    }) as unknown as LabTest;
  const tests = [
    test("a", "BTC/USD", 240, "completed", -2, "falsified"),
    test("b", "BTC/USD", 240, "completed", 1.5, "promising"),
    test("c", "ETH/USD", 240, "rejected", -4),
    test("d", "ETH/USD", 60, "pending", null),
  ];
  const h = proposalHeadline(tests);
  assert.deepEqual(
    h.outcomes.map((o) => [o.symbol, o.timeframe, o.verdict]),
    [["BTC/USD", 240, "promising"], ["ETH/USD", 240, null]],
  );
  assert.equal(h.latest?.returnPct, -4);
  assert.deepEqual(proposalHeadline([test("d", "ETH/USD", 60, "pending", null)]), { outcomes: [], latest: null, curve: null });
});

test("proposalNeedsDecision opens a card only while it waits for the operator", () => {
  const p = { can_approve: false, can_approve_code_work: false, can_retry_build: false };
  assert.equal(proposalNeedsDecision(p), false);
  assert.equal(proposalNeedsDecision({ ...p, can_approve: true }), true);
  assert.equal(proposalNeedsDecision({ ...p, can_retry_build: true }), true);
});

test("testCurve compounds the windows in window order from 100, null without windows", () => {
  const base = { symbols: ["BTC/USD"] };
  const curve = testCurve({
    ...base,
    result: {
      windows: {
        "BTC/USD": [
          { window: { index: 1 }, strategy: { return_pct: "-50" } },
          { window: { index: 0 }, strategy: { return_pct: 10 } },
        ],
        "ETH/USD": [{ window: { index: 0 }, strategy: { return_pct: 99 } }],
      },
    },
  });
  assert.deepEqual(curve?.map((v) => Math.round(v * 1e6) / 1e6), [100, 110, 55]);
  assert.equal(testCurve({ ...base, result: { trade_count: 3 } }), null);
  assert.equal(testCurve({ ...base, result: null }), null);
});
