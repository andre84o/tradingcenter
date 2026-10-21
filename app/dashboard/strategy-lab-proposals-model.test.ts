import { test } from "node:test";
import assert from "node:assert/strict";

import {
  actionPath,
  actionRequest,
  groupProposals,
  latestRun,
  multipleTestingWarning,
  riskFacts,
  ruleText,
  sectionOf,
  statusTone,
  testFigures,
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
