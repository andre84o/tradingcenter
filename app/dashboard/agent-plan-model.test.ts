import { test } from "node:test";
import assert from "node:assert/strict";

import { agentPlanPath, decisionOutcome, decisionWhy, holdLabel, planItemText, strategyHeadline, timeframeLabel } from "./agent-plan-model.ts";

const words = {
  item: {
    score_threshold: "Poängen minst {threshold}, säkerheten minst {min_confidence}",
    higher_timeframe_bias: "Trenden på {timeframe} är {biases}",
    rule: "{text} ({timeframe})",
    max_hold: "Säljer senast efter {hold}",
  },
  bias: { bullish: "upp", neutral: "neutral" },
  or: " eller ",
};

test("timeframe and hold labels", () => {
  assert.deepEqual([15, 240, 1440, 30].map(timeframeLabel), ["15m", "4h", "1d", "30m"]);
  assert.equal(timeframeLabel(null), "—");
  assert.deepEqual([1080, 7200, 45].map(holdLabel), ["18 h", "5 d", "45 min"]);
});

test("planItemText fills the template from the item's values", () => {
  assert.equal(
    planItemText({ code: "score_threshold", values: { threshold: 0.34, min_confidence: 0.34 } }, words),
    "Poängen minst 0.34, säkerheten minst 0.34",
  );
  assert.equal(
    planItemText({ code: "higher_timeframe_bias", values: { timeframe: 240, biases: ["bullish", "neutral"] } }, words),
    "Trenden på 4h är upp eller neutral",
  );
  assert.equal(planItemText({ code: "rule", values: { text: "adx_14 > 15", timeframe: 240 } }, words), "adx_14 > 15 (4h)");
  assert.equal(planItemText({ code: "max_hold", values: { minutes: 1080 } }, words), "Säljer senast efter 18 h");
});

test("a missing value is a dash and an unknown code is still shown", () => {
  assert.equal(planItemText({ code: "score_threshold", values: { threshold: 0.5 } }, words), "Poängen minst 0.5, säkerheten minst —");
  assert.equal(planItemText({ code: "new_thing", values: { x: 2 } }, words), "new thing · x 2");
});

test("agentPlanPath encodes the id", () => {
  assert.equal(agentPlanPath("a b"), "/v1/agents/a%20b/plan");
});

test("a trail without an activation level runs from the buy", () => {
  const trailWords = { ...words, item: { ...words.item, atr_trail: "Trailing {multiple}, från +{activation_r} R", atr_trail_now: "Trailing {multiple} från köpet" } };
  assert.equal(planItemText({ code: "atr_trail", values: { multiple: 3 } }, trailWords), "Trailing 3 från köpet");
  assert.equal(planItemText({ code: "atr_trail", values: { multiple: 3, activation_r: 1 } }, trailWords), "Trailing 3, från +1 R");
});

test("decisionOutcome: a refused signal is not a trade", () => {
  const ow = { done: "Genomförd", doneAmount: "Genomförd ({usd} USD)", refused: "Nekad: {reason}", reason: { trade_cooldown: "väntetid" } };
  assert.deepEqual(decisionOutcome({ risk: { approved: true, reason: "approved_entry", notional_usd: 12.19 } }, ow),
    { tone: "pos", text: "Genomförd (12.19 USD)" });
  assert.deepEqual(decisionOutcome({ risk: { approved: false, reason: "trade_cooldown", notional_usd: 0 } }, ow),
    { tone: "warn", text: "Nekad: väntetid" });
  assert.deepEqual(decisionOutcome({ risk: { approved: false, reason: "some_new_code", notional_usd: 0 } }, ow),
    { tone: "warn", text: "Nekad: some new code" });
  assert.equal(decisionOutcome({ risk: null }, ow), null);
  assert.equal(decisionOutcome({ risk: { approved: false, reason: "strategy_hold", notional_usd: 0 } }, ow), null);
  assert.equal(decisionOutcome({}, ow), null);
});

const whyWords = {
  failed: "Uppfylls inte: {text} ({tf}) – är {actual}",
  exitFired: "Säljregel: {text} ({tf})",
  belowThreshold: "Poängen {score} är under tröskeln {threshold}",
  components: "Quant {quant} · News {news} · Macro {macro}",
  blocked: { higher_timeframe_entry_filter: "Trendfiltret blockerar ({reason})" },
};

test("decisionWhy names the rule that did not hold", () => {
  const lines = decisionWhy({
    action: "hold", score: 0,
    why: { kind: "rules", exit_triggered: [], entry: [
      { text: "rsi_14 > 20", timeframe: 240, actual: 55.123, passed: true },
      { text: "mft_ema_bullish_240 = True", timeframe: 240, actual: false, passed: false },
    ] },
  }, whyWords);
  assert.deepEqual(lines, ["Uppfylls inte: mft_ema_bullish_240 = True (4h) – är false"]);
});

test("decisionWhy explains a weighted HOLD and a blocking filter", () => {
  const lines = decisionWhy({
    action: "hold", score: 0.21,
    why: { kind: "score", threshold: 0.34, exit_threshold: 0.3, components: { quant: 0.21, news: 0, macro: -1 },
      blocked_by: [{ code: "higher_timeframe_entry_filter", values: { reason: "bearish" } }] },
  }, whyWords);
  assert.deepEqual(lines, [
    "Poängen 0.21 är under tröskeln 0.34",
    "Quant 0.21 · News 0 · Macro -1",
    "Trendfiltret blockerar (bearish)",
  ]);
  assert.deepEqual(decisionWhy({ action: "buy", score: 1, why: null }, whyWords), []);
});

test("strategyHeadline names the strategy or its family", () => {
  assert.equal(strategyHeadline({ number: 368, full_name: "Daniel Pettersson", title: null,
    lineage: "multi-factor-trend-a-4h-stop", version: "v3", assigned_by: "andre", assigned_at: null }),
    "#368 Daniel Pettersson · multi-factor-trend-a-4h-stop");
  assert.equal(strategyHeadline({ number: null, full_name: null, title: null, lineage: "balanced-day",
    version: null, assigned_by: null, assigned_at: null }), "balanced-day");
  assert.equal(strategyHeadline(undefined), null);
});
