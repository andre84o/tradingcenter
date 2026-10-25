// Run: npm test (node --test, no extra dependencies).
import { test } from "node:test";
import assert from "node:assert/strict";

import {
  STRATEGY_LAB_PAGE_SIZE,
  hubLink,
  labStrategyName,
  latestRun,
  periodLabel,
  reusabilityTone,
  splitReason,
  strategiesPath,
  timeframeLabel,
  type LabStrategy,
  hubOutcomes,
  hubOutcomeTone,
  challengerStep,
  fullValidationPath,
  type LabPromotion,
  ideaReason,
  ideasBySource,
  strategyIdeasPath,
  type StrategyIdea,
  archiveSuggested,
  strategyCopyText,
  paperOnlyBlockers,
  challengerReasonText,
  missingTests,
} from "./strategy-lab-model.ts";
import { hubHash, parseHubHash } from "./research-hub-model.ts";

function strategy(overrides: Partial<LabStrategy> = {}): LabStrategy {
  return {
    id: "c1",
    candidate_id: "c1",
    title: "Trend following v3",
    lineage: "trend-following-1d",
    strategy_type: "research_rule_spec_v1",
    candidate_status: "rejected",
    strategy_full_name: "Isak Jonsson",
    strategy_number: 12,
    created_at: null,
    last_tested_at: null,
    origin: {
      creator: "unknown",
      creator_detail: null,
      source_kind: "unknown",
      source: null,
      hypothesis: null,
      hypothesis_source: null,
      parent_candidate_id: null,
      approved_by: null,
      runner: null,
      rule_definition: null,
      created_at: null,
      basis: [],
    },
    validation: { final_status: null, rejection_reason: null, failed_challenger_checks: [] },
    reusability: {
      status: "research_only",
      reasons: [],
      paper_runtime_compatible: null,
      operator_approval_required: false,
    },
    challenger: null,
    history: { run_count: 0, single_run: false, symbols: [], runs: [] },
    research_hub: { available: true, profile: null, jobs: [] },
    ...overrides,
  };
}

test("strategies path pages on the server and only asks for untested on request", () => {
  assert.equal(strategiesPath(0, false), `/v1/research/strategies?limit=${STRATEGY_LAB_PAGE_SIZE}&offset=0`);
  assert.equal(strategiesPath(40, true, 5), "/v1/research/strategies?limit=5&offset=40&include_untested=true");
  assert.equal(strategiesPath(-3, false, 5), "/v1/research/strategies?limit=5&offset=0");
});

test("name falls back from human name to title to lineage", () => {
  assert.equal(labStrategyName(strategy()), "Isak Jonsson");
  assert.equal(labStrategyName(strategy({ strategy_full_name: null })), "Trend following v3");
  assert.equal(labStrategyName(strategy({ strategy_full_name: " ", title: null })), "trend-following-1d");
  assert.equal(labStrategyName(strategy({ strategy_full_name: null, title: null, lineage: null })), "c1");
});

test("status tone never comes from returns", () => {
  assert.equal(reusabilityTone("paper_eligible"), "pos");
  assert.equal(reusabilityTone("eligible_for_challenger"), "accent");
  assert.equal(reusabilityTone("requires_validation"), "warn");
  assert.equal(reusabilityTone("reusable_for_testing"), "warn");
  assert.equal(reusabilityTone("not_eligible"), "neg");
  assert.equal(reusabilityTone("research_only"), "neutral");
});

test("timeframe, period and reason helpers handle missing data", () => {
  assert.equal(timeframeLabel(1440), "1d");
  assert.equal(timeframeLabel(240), "4h");
  assert.equal(timeframeLabel(15), "15m");
  assert.equal(timeframeLabel(null), null);
  assert.equal(periodLabel({ evaluation_start: "2020-01-01T00:00:00Z", evaluation_end: "2021-12-31T00:00:00Z" }), "2020-01-01 – 2021-12-31");
  assert.equal(periodLabel({ evaluation_start: null, evaluation_end: "2021-12-31" }), null);
  assert.deepEqual(splitReason("rejection_reason:no_edge"), { key: "rejection_reason", value: "no_edge" });
  assert.deepEqual(splitReason("paper_incompatible:a:b"), { key: "paper_incompatible", value: "a:b" });
  assert.deepEqual(splitReason("needs_feature"), { key: "needs_feature", value: null });
  assert.equal(latestRun(strategy()), null);
});

test("Research Hub link: jobs first, then profile, then none or unavailable", () => {
  const job = { id: "trend-following-btc-usd-s0", status: "rejected", step: 0, symbols: ["BTC/USD"] };
  const profile = { key: "trend-following", label: "Trend following v3 (1d)", spec_version: "v3", exact: true };
  assert.deepEqual(hubLink(strategy({ research_hub: { available: true, profile, jobs: [job] } })), { kind: "jobs", jobs: [job] });
  assert.deepEqual(hubLink(strategy({ research_hub: { available: true, profile, jobs: [] } })), {
    kind: "profile",
    profileKey: "trend-following",
    exact: true,
  });
  assert.deepEqual(hubLink(strategy()), { kind: "none" });
  assert.deepEqual(hubLink(strategy({ research_hub: { available: false, profile, jobs: [] } })), { kind: "unavailable" });
});

test("hub hash round-trips a job id or profile key", () => {
  assert.equal(hubHash({ job: "trend-following-btc-usd-s0" }), "#research-hub/job/trend-following-btc-usd-s0");
  assert.deepEqual(parseHubHash(hubHash({ job: "a b/c" })), { job: "a b/c" });
  assert.deepEqual(parseHubHash("#research-hub/profile/mean-reversion"), { profile: "mean-reversion" });
  assert.equal(parseHubHash("#sg-research-hub"), null);
  assert.equal(parseHubHash(""), null);
  assert.equal(parseHubHash("#research-hub/job/%E0%A4%A"), null);
});


test("hubOutcomes: newest generation per symbol, never more than one per symbol", () => {
  const batch = (symbol: string, generation: number, classification: string) => ({
    batch_id: `${symbol}-g${generation}`, candidate_id: "c", generation, symbol,
    state: "completed", progress: { done: 4, total: 4 }, development_blocks: [1, 2, 3, 4],
    classification, reasons: [],
  });
  const s = strategy();
  s.research_hub = {
    ...s.research_hub,
    // The API sends the newest generation first.
    batches: [batch("ETH/USD", 1, "failed"), batch("BTC/USD", 0, "passed"), batch("ETH/USD", 0, "passed")],
  };
  assert.deepEqual(
    hubOutcomes(s).map((b) => [b.symbol, b.generation, b.classification]),
    [["BTC/USD", 0, "passed"], ["ETH/USD", 1, "failed"]],
  );
  assert.deepEqual(hubOutcomes({ research_hub: { ...s.research_hub, batches: undefined } }), []);
  assert.equal(hubOutcomeTone("passed"), "pos");
  assert.equal(hubOutcomeTone("insufficient_trades"), "warn");
  assert.equal(hubOutcomeTone("failed"), "neg");
  assert.equal(hubOutcomeTone(null), "neutral");
});

test("challengerStep: where a strategy stands on the way to Challenger", () => {
  const base = strategy();
  const promo = (p: Partial<LabPromotion>): LabPromotion => ({
    full_validation_offered: false, full_validation_refusals: [], full_validation_entry: null, ...p,
  });
  assert.equal(challengerStep({ ...base, promotion: undefined, candidate_status: "draft", challenger: null }), "none");
  assert.equal(challengerStep({ ...base, challenger: null, candidate_status: "draft",
    promotion: promo({ full_validation_offered: true }) }), "offered");
  assert.equal(challengerStep({ ...base, challenger: null, candidate_status: "draft",
    promotion: promo({ full_validation_refusals: ["eth_usd_failed"] }) }), "refused");
  assert.equal(challengerStep({ ...base, challenger: null, candidate_status: "draft",
    promotion: promo({ full_validation_entry: { id: "fv", status: "pending" } }) }), "queued");
  assert.equal(challengerStep({ ...base, challenger: null, candidate_status: "validated", promotion: promo({}) }), "promote");
  assert.equal(challengerStep({ ...base, candidate_status: "validated", challenger: {
    id: "c", source_kind: "manual", strategy_version: "v", latest_event: null, promotion_decision: null, paper_activated: false,
  } }), "challenger");
  assert.equal(fullValidationPath("a/b"), "/v1/research/strategies/a%2Fb/full-validation");
});


test("strategy ideas: grouped by source, each with why it is not tested", () => {
  const idea = (id: string, source: string | null, status: string, extra: Partial<StrategyIdea> = {}): StrategyIdea => ({
    id, candidate_id: id, full_name: id, strategy_number: null, lineage: "research-video-x", title: null,
    status, final_status: status, rejection_reason: null, required_features: [], created_at: null,
    source_id: source, source_type: "video", source_title: source ? `Video ${source}` : null, source_filename: null,
    ...extra,
  });
  const ideas = [idea("a", "s1", "needs_feature"), idea("b", "s2", "draft"), idea("c", "s1", "rejected"), idea("d", null, "queued_backtest")];
  assert.deepEqual(ideasBySource(ideas).map((g) => [g.key, g.title, g.ideas.map((i) => i.id)]), [
    ["s1", "Video s1", ["a", "c"]],
    ["s2", "Video s2", ["b"]],
    ["no-source", null, ["d"]],
  ]);
  assert.deepEqual(ideas.map(ideaReason), ["needs_feature", "draft", "rejected", "other"]);
  assert.equal(strategyIdeasPath(0), "/v1/research/strategy-ideas?limit=100&offset=0");
});


test("archiveSuggested: red strategies (not eligible or a red Hub result) that may be archived", () => {
  const base = strategy();
  const verdict = (symbol: string, classification: string) => ({
    batch_id: symbol, candidate_id: "c", generation: 0, symbol, state: "completed",
    progress: { done: 4, total: 4 }, development_blocks: [1, 2, 3, 4], classification, reasons: [],
  });
  const allowed: { archived: boolean; allowed: boolean; reason: string | null } = { archived: false, allowed: true, reason: null };
  const s = (reusability: string, batches: ReturnType<typeof verdict>[], archive = allowed) => ({
    ...base, archive,
    reusability: { ...base.reusability, status: reusability as typeof base.reusability.status },
    research_hub: { ...base.research_hub, batches },
  });
  assert.equal(archiveSuggested(s("not_eligible", [])), true);
  assert.equal(archiveSuggested(s("reusable_for_testing", [verdict("BTC/USD", "passed"), verdict("ETH/USD", "failed")])), true);
  assert.equal(archiveSuggested(s("reusable_for_testing", [verdict("BTC/USD", "passed"), verdict("ETH/USD", "passed")])), false);
  assert.equal(archiveSuggested(s("reusable_for_testing", [verdict("BTC/USD", "insufficient_trades")])), false);
  assert.equal(archiveSuggested(s("not_eligible", [], { archived: false, allowed: false, reason: "is_challenger" })), false);
  assert.equal(archiveSuggested(s("not_eligible", [], { archived: true, allowed: false, reason: "already_archived" })), false);
  assert.equal(strategiesPath(0, false, 20, true), "/v1/research/strategies?limit=20&offset=0&archived=true");
  assert.equal(strategiesPath(0, false, 100, false, true), "/v1/research/strategies?limit=100&offset=0&without_strategy=true");
});



test("strategyCopyText: what clicking a strategy's name copies", () => {
  const base = strategy();
  assert.equal(
    strategyCopyText({ ...base, strategy_full_name: "Kerstin Nyström", strategy_number: 280, lineage: "multi-factor-trend-a-4h" }),
    "Kerstin Nyström #280 · multi-factor-trend-a-4h",
  );
  assert.equal(strategyCopyText({ ...base, strategy_full_name: null, title: null, strategy_number: null, lineage: "x" }), "x");
});


test("paperOnlyBlockers: only PAPER stops full validation", () => {
  assert.deepEqual(paperOnlyBlockers(["paper_incompatible:research_exit_policy_x", "paper_incompatible:y"]), [
    "research_exit_policy_x",
    "y",
  ]);
  assert.equal(paperOnlyBlockers(["paper_incompatible:x", "eth_usd_failed"]), null);
  assert.equal(paperOnlyBlockers([]), null);
  assert.equal(
    challengerReasonText("paper_incompatible:x", { paper_incompatible: "Ej körbar i PAPER: {v}" }, {}),
    "Ej körbar i PAPER: x",
  );
});


test("strategiesPath: the passed view asks the API for it", () => {
  assert.ok(strategiesPath(0, false, 20, false, false, true).includes("passed=true"));
  assert.ok(!strategiesPath(0, false, 20).includes("passed"));
});


test("qualifyingSymbolsText: the preview's {symbol: sharpe} object, not .join on it", async () => {
  const { qualifyingSymbolsText } = await import("./strategy-lab-model.ts");
  // What GET …/challenger-preview sends (operator_manual_challenger.qualifying_symbols).
  assert.equal(qualifyingSymbolsText({ "BTC/USD": "0.663", "ETH/USD": "0.586" }), "BTC/USD (0.66), ETH/USD (0.59)");
  assert.equal(qualifyingSymbolsText(["BTC/USD"]), "BTC/USD");
  assert.equal(qualifyingSymbolsText({}), "");
  assert.equal(qualifyingSymbolsText(null), "");
  assert.equal(qualifyingSymbolsText({ "ETH/USD": "n/a" }), "ETH/USD");
});

test("missingTests: one button per missing symbol, BTC/USD or ETH/USD, variant or original", () => {
  type Offer = { symbol: string; refusal: string | null };
  const batch = (id: string, symbol: string, variant?: Offer[], original?: Offer[]) => ({
    batch_id: id, candidate_id: "c", generation: variant ? 1 : 0, symbol,
    state: "completed", progress: null, development_blocks: [1, 2, 3, 4],
    classification: "passed", reasons: [], profile: "trail",
    variant_symbols: variant, original_symbols: original,
  });
  const s = strategy();
  const set = (...batches: ReturnType<typeof batch>[]) => {
    s.research_hub = { ...s.research_hub, batches };
  };
  // A variant tested on BTC/USD: "Testa på ETH/USD", newest generation once.
  set(batch("btc-g1-2", "BTC/USD", [{ symbol: "ETH/USD", refusal: null }]),
      batch("btc-g1", "BTC/USD", [{ symbol: "ETH/USD", refusal: null }]));
  assert.deepEqual(missingTests(s), [{ kind: "variant", batchId: "btc-g1-2", symbol: "ETH/USD" }]);
  // A variant tested on ETH/USD only: the button is for BTC/USD.
  set(batch("eth-g1", "ETH/USD", [{ symbol: "BTC/USD", refusal: null }]));
  assert.deepEqual(missingTests(s), [{ kind: "variant", batchId: "eth-g1", symbol: "BTC/USD" }]);
  // The original is missing there: test the original first.
  set(batch("eth-g1", "ETH/USD", [{ symbol: "BTC/USD", refusal: "original_not_tested" }]));
  assert.deepEqual(missingTests(s), [{ kind: "original", profile: "trail", symbol: "BTC/USD" }]);
  // An original tested on one symbol only.
  set(batch("btc-g0", "BTC/USD", undefined, [{ symbol: "ETH/USD", refusal: null }]));
  assert.deepEqual(missingTests(s), [{ kind: "original", profile: "trail", symbol: "ETH/USD" }]);
  // Already tested, waiting, or an older API: no button.
  set(batch("btc-g1", "BTC/USD", [{ symbol: "ETH/USD", refusal: "already_tested" }]),
      batch("btc-g0", "BTC/USD", undefined, [{ symbol: "ETH/USD", refusal: "already_tested" }]));
  assert.deepEqual(missingTests(s), []);
  set(batch("btc-g1", "BTC/USD", [{ symbol: "ETH/USD", refusal: "busy" }]));
  assert.deepEqual(missingTests(s), []);
  set(batch("btc-g0", "BTC/USD"));
  assert.deepEqual(missingTests(s), []);
});
