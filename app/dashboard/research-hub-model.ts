// Research Hub: pure data mapping for the queue job cards, the start form
// and the approve call. No React and no runtime imports, so `node --test` runs it
// without a bundler (app/dashboard/research-hub-model.test.ts).
//
// The backend owns the test rules (app/services/research_test_profiles.py):
// a profile fixes strategy, timeframe, cadence and the test steps. The hub
// only chooses a profile and a symbol, and every button only appends to the
// Test-Robot queue; the nightly robot runs the tests. "Kör nu" asks for an
// immediate run: the API marks the job and systemd starts the robot.

// Type-only import: erased at runtime, so `node --test` still needs no bundler.
import type {
  AiAnalysisBasis,
  AiProposalBasis,
  AiRisk,
  AnalysisComparison,
  ResearchAnalysis,
} from "./research-analysis-model.ts";

/** One research profile as GET /v1/research/profiles returns it. */
export type HubProfile = {
  key: string;
  label: string;
  /** "strategy_lab": a strategy built from an approved Strategy Lab proposal. */
  source?: "profile" | "strategy_lab";
  strategy_family: string;
  spec_version: string;
  timeframe: string;
  timeframe_minutes: number;
  symbols: string[];
  steps: { step: number; kind: StepKind; start: string; end: string; holdout?: boolean }[];
  /** Research Validation v2: the blocks a new test runs (the last is the holdout). */
  blocks?: { block: number; kind: BlockKind; start: string; end: string }[];
  /** When a Strategy Lab strategy was built, or a fixed profile added to the code (its first commit). */
  built_at?: string | null;
  /** "short" / "both": futures-engine profiles; absent or "long" otherwise. */
  direction?: string;
};

export type StepKind = "in_sample" | "out_of_sample" | "out_of_sample_2";

/** The robot's AI proposal for a rejected or no-trade job. */
export type JobProposal = {
  id: string | null;
  status: string;
  explanation: string | null;
  parameter: string | null;
  current_value: string | null;
  proposed_value: string | null;
  invalid_reason: string | null;
  rerun_entry_id: string | null;
  has_next_step: boolean;
  can_approve: boolean;
};

/** One symbol's figures in a job result (the robot's report). */
export type SymbolResult = {
  window_count?: number | null;
  trade_count?: number | null;
  net_pnl_usd?: number | string | null;
  compound_return_pct?: number | string | null;
  win_rate_pct?: number | string | null;
  max_window_drawdown_pct?: number | string | null;
  fees_and_slippage_usd?: number | string | null;
};

/** One queue entry as GET /v1/research/queue returns it. */
export type HubJob = {
  id: string;
  /** Operator delete decision (docs/deletion.md); absent on older APIs. */
  deletion?: { allowed: boolean; reason: string | null };
  profile: string | null;
  profile_label: string;
  strategy_family: string;
  spec_version: string;
  step: number | null;
  step_kind: StepKind | BlockKind | null;
  test_period: { start: string; end: string };
  symbols: string[];
  status: string;
  added_at?: string | null;
  finished_at?: string | null;
  current_step?: string | null;
  error?: { step?: string | null; reason?: string | null; returncode?: number | null } | null;
  /** "candidate_validation": a full candidate validation (absent otherwise). */
  kind?: string | null;
  /** Archived test card (archive_chain / archive_lineage). */
  archived?: boolean;
  candidate_id?: string | null;
  missing_data?: string[] | null;
  parameter_overrides?: Record<string, string> | null;
  /** The job whose approved AI proposal queued this one (next test step). */
  parent_id?: string | null;
  strategy_full_name?: string | null;
  /** The candidate's status (strategy_candidates.status): validated,
   *  challenger, … ; absent on older APIs. */
  strategy_status?: string | null;
  strategy_number?: number | null;
  result?: {
    trade_count: number | null;
    net_pnl_usd: string | null;
    /** Compounded over the windows; one-symbol jobs only. */
    return_pct?: string | null;
    win_rate_pct?: string | null;
    max_drawdown_pct?: string | null;
    fees_and_slippage_usd?: string | null;
    window_count?: number | null;
    /** Fresh capital every walk-forward window starts with. */
    window_capital_usd?: string | null;
    window_test_days?: number | null;
    candidate_status?: string | null;
    rejection_reason?: string | null;
    evidence_level?: string | null;
    per_symbol?: Record<string, SymbolResult> | null;
    /** The stored experiments (one per symbol): robustness reports. */
    experiment_ids?: (string | null)[] | null;
  } | null;
  ai_proposal?: JobProposal | null;
  /** "Ta bort": pending, failed or skipped jobs (never running or finished). */
  can_remove?: boolean;
  /** "Kör igen": failed or skipped jobs back to the queue. */
  can_reset?: boolean;
  /** "Kör nu": a pending job may be started before the nightly run. */
  can_run_now?: boolean;
  /** Set once "Kör nu" was clicked, until the robot starts the job. */
  run_now_requested_at?: string | null;
  source?: "profile" | "strategy_lab" | "operator";
  strategy_lab_proposal_id?: string | null;
  /** The last step of a Strategy Lab strategy (the holdout period). */
  holdout?: boolean;
  /** Development, validation or holdout, and whether a holdout result is
   *  provably unseen by the strategy chain (backend research_evidence_status). */
  evidence_status?: { version: string; status: string; reasons: string[]; chain?: string } | null;
  /** "Testa nästa period": a finished Strategy Lab test's next step. */
  can_run_next_step?: boolean;
  /** Research Validation v2: the block of a validation batch. */
  batch_id?: string | null;
  block?: number | null;
  generation?: number | null;
};

/** One card: a test and the approved reruns that followed it, oldest first. */
export type HubChain = { id: string; jobs: HubJob[]; latest: HubJob };

export type JobState = "pending" | "running" | "completed" | "failed" | "missing_data";
export type JobTone = "warn" | "pos" | "neg" | "neutral";

export const HUB_PROFILES_PATH = "/v1/research/profiles";
export const HUB_QUEUE_PATH = "/v1/research/queue";

/** Väntar, Körs, Klar, Misslyckad (rejected or error), Saknar data. */
export function jobState(job: Pick<HubJob, "status">): JobState {
  switch ((job.status || "").toLowerCase()) {
    case "pending":
      return "pending";
    case "running":
      return "running";
    case "completed":
      return "completed";
    case "skipped_insufficient_data":
      return "missing_data";
    default:
      return "failed";
  }
}

export function jobTone(state: JobState): JobTone {
  if (state === "pending" || state === "running") return "warn";
  if (state === "completed") return "pos";
  if (state === "missing_data") return "neutral";
  return "neg";
}

/**
 * Cards per test chain, not per queue job: an approved proposal's rerun
 * (`parent_id`) joins its parent's card instead of opening a new one. The
 * chain id is the first job's id; jobs run oldest first and `latest` is
 * what the card shows. Chains keep the API order (newest activity first).
 */
export function jobChains(jobs: HubJob[]): HubChain[] {
  const byId = new Map(jobs.map((j) => [j.id, j]));
  const rootOf = (job: HubJob): string => {
    let current = job;
    const seen = new Set<string>([current.id]);
    while (current.parent_id && byId.has(current.parent_id) && !seen.has(current.parent_id)) {
      current = byId.get(current.parent_id)!;
      seen.add(current.id);
    }
    return current.id;
  };
  const chains = new Map<string, HubJob[]>();
  // The API lists newest first; reverse so each chain runs oldest first.
  for (const job of [...jobs].reverse()) {
    const root = rootOf(job);
    chains.set(root, [...(chains.get(root) ?? []), job]);
  }
  const order = new Map<string, number>();
  jobs.forEach((job, i) => {
    const root = rootOf(job);
    if (!order.has(root)) order.set(root, i);
  });
  return [...chains.entries()]
    .sort(([a], [b]) => order.get(a)! - order.get(b)!)
    .map(([id, members]) => ({ id, jobs: members, latest: members[members.length - 1] }));
}

/** Headline: the strategy's human name once the robot created it. */
/**
 * The human strategy names (strategy_full_name) the queue already carries,
 * per profile key: a fixed profile has no name of its own in
 * GET /v1/research/profiles, so the picker shows and searches these.
 */
export function profileStrategyNames(
  jobs: readonly Pick<HubJob, "profile" | "strategy_full_name">[],
  batches: readonly Pick<HubBatch, "profile" | "strategy_full_name">[],
): Map<string, string[]> {
  const names = new Map<string, string[]>();
  for (const row of [...batches, ...jobs]) {
    const name = row.strategy_full_name?.trim();
    if (!row.profile || !name) continue;
    const list = names.get(row.profile) ?? [];
    if (!list.includes(name)) list.push(name);
    names.set(row.profile, list);
  }
  return names;
}

export function jobName(job: Pick<HubJob, "strategy_full_name" | "profile_label">): string {
  return job.strategy_full_name?.trim() || job.profile_label;
}

function toNumber(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? n : null;
}

export function jobMetrics(job: Pick<HubJob, "result">) {
  const r = job.result ?? null;
  return {
    trades: r ? toNumber(r.trade_count) : null,
    netPnlUsd: r ? toNumber(r.net_pnl_usd) : null,
    returnPct: r ? toNumber(r.return_pct) : null,
    winRatePct: r ? toNumber(r.win_rate_pct) : null,
    maxDrawdownPct: r ? toNumber(r.max_drawdown_pct) : null,
    feesUsd: r ? toNumber(r.fees_and_slippage_usd) : null,
    windows: r ? toNumber(r.window_count) : null,
    windowCapitalUsd: r ? toNumber(r.window_capital_usd) : null,
    windowDays: r ? toNumber(r.window_test_days) : null,
    evidenceLevel: r?.evidence_level ?? null,
    rejectionReason: r?.rejection_reason ?? null,
  };
}

/** Per-symbol rows for a job tested on more than one symbol. */
export function symbolRows(job: Pick<HubJob, "result">) {
  const rows = Object.entries(job.result?.per_symbol ?? {});
  if (rows.length < 2) return [];
  return rows.map(([symbol, m]) => ({
    symbol,
    trades: toNumber(m.trade_count),
    netPnlUsd: toNumber(m.net_pnl_usd),
    returnPct: toNumber(m.compound_return_pct),
  }));
}

/** The selected profile, falling back to the first one. */
export function selectedProfile(profiles: HubProfile[], key: string): HubProfile | null {
  return profiles.find((p) => p.key === key) ?? profiles[0] ?? null;
}

/** A symbol the profile allows, falling back to its first one. */
/**
 * "Starta test" tests these symbols together (operator decision
 * 2026-10-24; backend research_hub_queue.STANDARD_TEST_SYMBOLS), as far as
 * the profile has them. There is no symbol choice.
 */
export const STANDARD_TEST_SYMBOLS = ["BTC/USD", "ETH/USD"] as const;

/**
 * "Kör full validering" on a Research Hub test (same API and rules as
 * Strategy Lab's "Vägen till Challenger"; the backend re-checks, e.g. that
 * PAPER can run the strategy): offered when the candidate's newest
 * generation finished and passed on BTC/USD and ETH/USD, "queued" while a
 * full validation of it waits or runs.
 */
export type FullValidationOffer =
  | { state: "none" }
  /** The full validation passed (validated) or the strategy went further. */
  | { state: "validated"; status: string }
  /** A finished full validation rejected it. */
  | { state: "failed" }
  | { state: "queued"; entry: { id: string; status: string } }
  | { state: "offered"; candidateId: string }
  | { state: "not_passed"; results: { symbol: string; classification: string | null; state: string }[] };

export function fullValidationOffer(
  batches: readonly Pick<HubBatch, "candidate_id" | "generation" | "symbol" | "state" | "development">[],
  jobs: readonly { kind?: string | null; candidate_id?: string | null; status: string; id: string }[],
  candidateId: string | null | undefined,
  /** The candidate's status (HubBatch.strategy_status), when known. */
  candidateStatus?: string | null,
): FullValidationOffer {
  if (!candidateId) return { state: "none" };
  const active = jobs.find(
    (j) => j.kind === "candidate_validation" && j.candidate_id === candidateId && (j.status === "pending" || j.status === "running"),
  );
  if (active) return { state: "queued", entry: { id: active.id, status: active.status } };
  // Already through: the button would only get "already_validated" back.
  if (candidateStatus && VALIDATED_STRATEGY_STATUSES.includes(candidateStatus)) {
    return { state: "validated", status: candidateStatus };
  }
  // Only a full validation writes the candidate's status (Test-Robot tests
  // stay off it), so "rejected" after a finished one is its verdict.
  const finished = jobs.some(
    (j) => j.kind === "candidate_validation" && j.candidate_id === candidateId && (j.status === "completed" || j.status === "rejected"),
  );
  if (finished && candidateStatus === "rejected") return { state: "failed" };
  const mine = batches.filter((b) => b.candidate_id === candidateId);
  if (mine.length === 0) return { state: "none" };
  const newest = Math.max(...mine.map((b) => b.generation));
  const results = STANDARD_TEST_SYMBOLS.map((symbol) => {
    const batch = mine.filter((b) => b.generation === newest && b.symbol === symbol).at(-1);
    return {
      symbol,
      state: batch?.state ?? "missing",
      classification: batch?.development?.evidence?.classification ?? null,
    };
  });
  return results.every((r) => r.state === "completed" && r.classification === "passed")
    ? { state: "offered", candidateId }
    : { state: "not_passed", results };
}

/** One symbol's original (generation 0) Research Hub test of a profile. */
export type SymbolTest = { symbol: string; state: string; classification: string | null };

/**
 * The original test of a profile per standard symbol (the newest
 * generation-0 batch wins when one was queued again), for the Strategi
 * picker: so the operator sees at a glance which strategies have been
 * tested on BTC/USD and ETH/USD, and how it went.
 */
export function profileTests(
  batches: readonly Pick<HubBatch, "profile" | "generation" | "symbol" | "state" | "development">[],
  profileKey: string,
): SymbolTest[] {
  const latest = new Map<string, SymbolTest>();
  for (const batch of batches) {
    if (batch.profile !== profileKey || batch.generation !== 0 || !batch.symbol) continue;
    latest.set(batch.symbol, {
      symbol: batch.symbol,
      state: batch.state,
      classification: batch.development?.evidence?.classification ?? null,
    });
  }
  return STANDARD_TEST_SYMBOLS.flatMap((s) => (latest.has(s) ? [latest.get(s)!] : []));
}

/** Both BTC/USD and ETH/USD have a finished original test. */
export function bothTested(tests: readonly SymbolTest[]): boolean {
  return STANDARD_TEST_SYMBOLS.every((s) => tests.some((t) => t.symbol === s && t.state === "completed"));
}

/** Waiting, running or between blocks: not finished, not failed. */
export function testActive(test: Pick<SymbolTest, "state">): boolean {
  return test.state !== "completed" && test.state !== "failed";
}

/**
 * What "Starta test" would do for a profile (2026-10-24): every standard
 * symbol already has an original test that is not failed ("started": the
 * button is disabled so it is not pressed again by mistake), some do
 * ("partial": only the others are queued), or none ("ready"). A failed test
 * may be queued again; the backend decides.
 */
export function startStatus(
  tests: readonly SymbolTest[],
  symbols: readonly string[],
): { state: "ready" | "partial" | "started"; started: string[]; remaining: string[] } {
  const started = symbols.filter((s) => tests.some((t) => t.symbol === s && t.state !== "failed"));
  const remaining = symbols.filter((s) => !started.includes(s));
  const state = symbols.length > 0 && remaining.length === 0 ? "started" : started.length > 0 ? "partial" : "ready";
  return { state, started, remaining };
}

export function testTone(test: SymbolTest): "pos" | "neg" | "warn" | "neutral" {
  if (test.state === "failed") return "neg";
  if (testActive(test)) return "warn";
  if (test.classification === "passed") return "pos";
  if (test.classification === "failed" || test.classification === "blocked") return "neg";
  if (test.classification === "incomplete" || !test.classification) return "neutral";
  return "warn";
}

/** The Strategi picker's filters (2026-10-26): direction, timeframe and test status. */
export type PickerDirection = "long" | "short" | "both";
export type PickerStatus = "todo" | "running" | "done";
export type PickerFilter = {
  query: string;
  direction: PickerDirection | null;
  timeframeMinutes: number | null;
  status: PickerStatus | null;
  showFinished: boolean;
};
export type PickerItem = {
  value: string;
  label: string;
  meta?: string;
  names?: string[];
  direction?: string;
  timeframeMinutes?: number;
  tests?: readonly SymbolTest[];
};

/** "running": an original test waits or runs; "done": both symbols finished; else "todo". */
export function pickerStatus(tests: readonly SymbolTest[] = []): PickerStatus {
  if (tests.some(testActive)) return "running";
  return bothTested(tests) ? "done" : "todo";
}

/**
 * Finished and not passed on both symbols: nothing left to start, so the
 * picker hides it unless asked. A strategy that passed on both stays (its
 * next step is full validation).
 */
export function finishedOption(tests: readonly SymbolTest[] = []): boolean {
  return bothTested(tests) && !tests.every((t) => t.classification === "passed");
}

/**
 * The picker rows for a filter and the number of finished rows it hid. A
 * search, the "done" status and the selected strategy show finished rows
 * too: a search must find everything.
 */
export function filterPickerOptions<T extends PickerItem>(
  options: readonly T[],
  filter: PickerFilter,
  selected = "",
): { shown: T[]; hiddenFinished: number } {
  const q = filter.query.trim().toLowerCase();
  const revealFinished = filter.showFinished || q !== "" || filter.status === "done";
  let hiddenFinished = 0;
  const shown = options.filter((o) => {
    if (q && ![o.value, o.label, o.meta ?? "", ...(o.names ?? [])].some((text) => text.toLowerCase().includes(q)))
      return false;
    if (filter.direction && (o.direction ?? "long") !== filter.direction) return false;
    if (filter.timeframeMinutes !== null && o.timeframeMinutes !== filter.timeframeMinutes) return false;
    if (filter.status && pickerStatus(o.tests) !== filter.status) return false;
    if (!revealFinished && o.value !== selected && finishedOption(o.tests)) {
      hiddenFinished += 1;
      return false;
    }
    return true;
  });
  return { shown, hiddenFinished };
}

/** The timeframes and directions present among the options, for the filter chips. */
export function pickerChoices(options: readonly PickerItem[]): {
  timeframes: number[];
  directions: PickerDirection[];
} {
  const timeframes = [...new Set(options.flatMap((o) => (o.timeframeMinutes ? [o.timeframeMinutes] : [])))].sort(
    (a, b) => a - b,
  );
  const present = new Set(options.map((o) => o.direction ?? "long"));
  const directions = (["long", "short", "both"] as const).filter((d) => present.has(d));
  return { timeframes, directions };
}

export function testSymbols(profile: Pick<HubProfile, "symbols"> | null): string[] {
  if (!profile) return [];
  return STANDARD_TEST_SYMBOLS.filter((s) => profile.symbols.includes(s));
}

/** Only a proposal the backend marks approvable (a next step exists). */
export function canApprove(p: JobProposal | null | undefined): boolean {
  return !!p && p.can_approve === true && !!p.id;
}

/** "Godkänn förslag och kör igen": POST /v1/research/proposals/{id}/approve. */
export function approvePath(proposalId: string): string {
  return `/v1/research/proposals/${encodeURIComponent(proposalId)}/approve`;
}

function jsonInit(method: string, token: string, body?: unknown): RequestInit {
  return {
    method,
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    cache: "no-store",
  };
}

/** "Kör igen": POST /v1/research/queue/{id}/reset. */
export function resetPath(entryId: string): string {
  return `${HUB_QUEUE_PATH}/${encodeURIComponent(entryId)}/reset`;
}

/** "Kör nu": POST /v1/research/queue/{id}/run-now. */
export function runNowPath(entryId: string): string {
  return `${HUB_QUEUE_PATH}/${encodeURIComponent(entryId)}/run-now`;
}

/** "Kör nu" on a card: offered for a waiting job, "Startar strax" once asked. */
export function runNowState(
  job: Pick<HubJob, "can_run_now" | "run_now_requested_at">,
): "available" | "requested" | null {
  if (!job.can_run_now) return null;
  return job.run_now_requested_at ? "requested" : "available";
}

/** What the "Kör nu" area of a card shows (research-hub-run-now.tsx). */
export type RunNowView = {
  phase: "available" | "requested" | "running" | null;
  /** The pending job "Kör nu" starts. */
  entryId: string | null;
  /** Running block, 1-based, and the number of blocks (batches only). */
  block: number | null;
  total: number | null;
  /** The robot's current step while running. */
  step: string | null;
};

const NO_RUN_NOW: RunNowView = { phase: null, entryId: null, block: null, total: null, step: null };

/** A legacy step card. `requested` holds the ids this page has just asked
 * to run, so the card changes before the next queue read. */
export function jobRunNow(
  job: Pick<HubJob, "id" | "status" | "can_run_now" | "run_now_requested_at" | "current_step">,
  requested: ReadonlySet<string> = new Set(),
): RunNowView {
  if (jobState(job) === "running") {
    return { ...NO_RUN_NOW, phase: "running", step: job.current_step ?? null };
  }
  const state = runNowState(job);
  if (state === null) return NO_RUN_NOW;
  return {
    ...NO_RUN_NOW,
    phase: state === "requested" || requested.has(job.id) ? "requested" : "available",
    entryId: job.id,
  };
}

/** A batch card: a running block first, then its pending block, which is
 * "requested" once the queue (or this page) has asked for it. */
export function batchRunNow(
  batch: Pick<HubBatch, "blocks">,
  requestedIds: ReadonlySet<string>,
): RunNowView {
  const total = batch.blocks.length;
  const index = batch.blocks.findIndex((b) => b.status === "running");
  if (index >= 0) {
    return { phase: "running", entryId: null, block: index + 1, total, step: batch.blocks[index].current_step ?? null };
  }
  const pending = runnableEntry(batch as HubBatch);
  if (!pending) return NO_RUN_NOW;
  return { ...NO_RUN_NOW, phase: requestedIds.has(pending) ? "requested" : "available", entryId: pending };
}

/** Ids of jobs the queue reports as asked to run now. */
export function requestedRunNowIds(jobs: readonly Pick<HubJob, "id" | "run_now_requested_at">[]): Set<string> {
  return new Set(jobs.filter((j) => j.run_now_requested_at).map((j) => j.id));
}

/** Read the queue more often while something waits for or is in a run. */
export const HUB_POLL_MS = 30_000;
export const HUB_POLL_ACTIVE_MS = 8_000;

/** "Testa nästa period": POST /v1/research/queue/{id}/next-step. */
export function nextStepPath(entryId: string): string {
  return `${HUB_QUEUE_PATH}/${encodeURIComponent(entryId)}/next-step`;
}

export function nextStepRequest(token: string): RequestInit {
  return jsonInit("POST", token);
}

/** The start form's label: Strategy Lab strategies are marked as such. */
/** Built Strategy Lab strategies no test has started for yet: the Research
 *  Hub header's notification. A strategy counts while it has no job, or
 *  only pending jobs (an autopilot test waiting for tonight's run); it
 *  leaves the count as soon as a test runs or has finished, failed or been
 *  skipped. Fixed research profiles are never counted. */
export function newLabStrategies(
  profiles: Pick<HubProfile, "key" | "source">[],
  jobs: Pick<HubJob, "profile" | "status">[],
): string[] {
  const started = new Set(jobs.filter((j) => j.status !== "pending" && j.profile).map((j) => j.profile as string));
  return profiles.filter((p) => p.source === "strategy_lab" && !started.has(p.key)).map((p) => p.key);
}

export function profileOptionLabel(profile: Pick<HubProfile, "label" | "source">, labTemplate: string): string {
  return profile.source === "strategy_lab" ? labTemplate.replace("{label}", profile.label) : profile.label;
}

export function resetRequest(token: string): RequestInit {
  return jsonInit("POST", token);
}

export function runNowRequest(token: string): RequestInit {
  return jsonInit("POST", token);
}

/** POST …/strategies/{id}/full-validation (it only queues; the Test-Robot runs it). */
export function fullValidationRequest(token: string): RequestInit {
  return jsonInit("POST", token);
}

export function approveRequest(token: string): RequestInit {
  return jsonInit("POST", token);
}

/** "Starta test": POST /v1/research/queue with a profile and a symbol only. */
export function startRequest(profile: string, token: string): RequestInit {
  return jsonInit("POST", token, { profile });
}

/* Links from Strategy Lab into the Research Hub. The link only opens a job's
   detail or preselects a profile in the start form; it never queues or
   approves anything (that stays a button in the Hub). */

export const HUB_TILE_ID = "sg-research-hub";

export type HubTarget = { job: string } | { profile: string };

/** "#research-hub/job/<id>" or "#research-hub/profile/<key>". */
export function hubHash(target: HubTarget): string {
  return "job" in target
    ? `#research-hub/job/${encodeURIComponent(target.job)}`
    : `#research-hub/profile/${encodeURIComponent(target.profile)}`;
}

/** Opens a Research Hub job or profile; the Hub listens to the hash. Works
 *  again when the same link is already in the address bar. */
/** Fired by Strategy Lab when a strategy became ready for test (manual
 *  "Approve & Build" or an autopilot build). The Research Hub re-reads its
 *  strategy list, so the new strategy is in the dropdown without a reload. */
export const STRATEGY_LAB_BUILT_EVENT = "strategy-lab:built";

export function notifyStrategyLabBuilt(): void {
  window.dispatchEvent(new Event(STRATEGY_LAB_BUILT_EVENT));
}

/** A queue job finished (the Research Hub saw it leave pending/running):
 *  Strategy Lab re-reads its library then, instead of polling. */
export const TEST_FINISHED_EVENT = "research-hub:test-finished";

export function notifyTestFinished(): void {
  window.dispatchEvent(new Event(TEST_FINISHED_EVENT));
}

const ACTIVE_JOB = new Set(["pending", "running"]);

/** Ids of the jobs that are waiting or running now. */
export function activeJobIds(jobs: readonly Pick<HubJob, "id" | "status">[]): Set<string> {
  return new Set(jobs.filter((j) => ACTIVE_JOB.has(j.status)).map((j) => j.id));
}

/** Whether a job that was waiting or running before has finished (or gone). */
export function someJobFinished(before: ReadonlySet<string>, now: ReadonlySet<string>): boolean {
  for (const id of before) if (!now.has(id)) return true;
  return false;
}

export function openInResearchHub(target: HubTarget): void {
  const hash = hubHash(target);
  if (window.location.hash === hash) window.dispatchEvent(new HashChangeEvent("hashchange"));
  else window.location.hash = hash;
}

/** The Research Hub target in a location hash, or null. */
export function parseHubHash(hash: string): HubTarget | null {
  const m = /^#?research-hub\/(job|profile)\/(.+)$/.exec(hash || "");
  if (!m) return null;
  let value: string;
  try {
    value = decodeURIComponent(m[2]);
  } catch {
    return null;
  }
  if (!value) return null;
  return m[1] === "job" ? { job: value } : { profile: value };
}

/* Research Validation v2: validation batches (GET /v1/research/queue
   "batches"). A batch is one frozen strategy version run block by block;
   generation 0 runs every block (the last one is the locked holdout),
   generation 1+ the development blocks only. The backend computes every
   figure; these helpers only group and format. */

export type BlockKind = "development" | "validation" | "holdout";

export type BatchBlockMetrics = {
  trade_count?: number | null;
  net_pnl_usd?: number | string | null;
  fees_and_slippage_usd?: number | string | null;
  return_pct?: number | string | null;
  win_rate_pct?: number | string | null;
  max_drawdown_pct?: number | string | null;
  window_sharpe?: number | string | null;
  window_count?: number | null;
  positive_windows?: number | null;
  tested_share?: number | null;
  /** Two-sided strategies only: trades, wins and net PnL per side. */
  sides?: SideCheck | null;
};

/** The backend's per-side totals (futures_backtest.side_check). */
export type SideCheck = {
  passed: boolean;
  failing_sides: string[];
  sides: Record<string, { trades: number; wins?: number; net_pnl_usd: string }>;
};

export type SideRow = {
  side: string;
  trades: number;
  wins: number | null;
  winRatePct: number | null;
  netUsd: number;
  positive: boolean;
};

/** LONG first, then SHORT; win rate only when wins were stored. */
export function sideRows(check: SideCheck | null | undefined): SideRow[] {
  if (!check) return [];
  const order = (side: string) => (side === "LONG" ? 0 : side === "SHORT" ? 1 : 2);
  return Object.entries(check.sides)
    .sort(([a], [b]) => order(a) - order(b) || a.localeCompare(b))
    .map(([side, v]) => {
      const netUsd = Number(v.net_pnl_usd);
      const wins = typeof v.wins === "number" ? v.wins : null;
      return {
        side,
        trades: v.trades,
        wins,
        winRatePct: wins !== null && v.trades > 0 ? (wins / v.trades) * 100 : null,
        netUsd,
        positive: netUsd >= 0,
      };
    });
}

export type BatchBlock = {
  block: number;
  kind: BlockKind;
  period: { start: string; end: string };
  entry_id: string | null;
  status: string;
  current_step?: string | null;
  holdout: boolean;
  metrics: BatchBlockMetrics | null;
};

export type BatchAggregate = BatchBlockMetrics & {
  blocks_finished?: number;
  mean_window_return_pct?: string | null;
  buy_hold_mean_return_pct?: string | null;
};

export type BatchProposal = {
  id: string;
  index: number;
  status: "proposed" | "approved" | "queued" | "declined" | "invalid" | string;
  explanation: string | null;
  parameter: string | null;
  current_value: string | null;
  proposed_value: string | null;
  invalid_reason: string | null;
  rerun_entry_id: string | null;
  can_approve: boolean;
  can_decline: boolean;
  blocked_reason: string | null;
};

export type BatchComparison = {
  valid: boolean;
  blockers: string[];
  verdict: "improved" | "worse" | "mixed" | "insufficient_evidence" | "not_comparable" | string;
  development: Record<string, { child: string | number | null; parent: string | number | null; delta: string | null }>;
  needs_verification: boolean;
  /** CVaR, stress and regime evidence of child and parent (absent on older APIs). */
  analyses?: AnalysisComparison | null;
};

export type BatchGeneration = {
  batch_id: string;
  generation: number;
  change: Record<string, { from: string | null; to: string }>;
  state: string;
  classification: string;
  net_pnl_usd: string | null;
  trade_count: number | null;
};

export type HubBatch = {
  batch_id: string;
  /** The candidate the batch tested (its generation's version); absent on older APIs. */
  candidate_id?: string | null;
  /** The card is archived (archive_lineage): hidden unless "Visa arkiverade". */
  archived?: boolean;
  generation: number;
  lineage_root: string;
  parent_batch_id: string | null;
  profile: string;
  profile_label?: string | null;
  /** "short": the owner's SHORT strategies on Kraken prices with OKX futures
   *  costs (funding not modelled); absent on older APIs (= long). */
  direction?: "long" | "short" | string;
  strategy_full_name?: string | null;
  /** The candidate's status (strategy_candidates.status): validated,
   *  challenger, … ; absent on older APIs. */
  strategy_status?: string | null;
  strategy_number?: number | null;
  symbol: string | null;
  timeframe_minutes: number | null;
  parameter_overrides: Record<string, string>;
  /** An approved variant's other standard symbols and why each cannot be
   *  queued there (null = "Testa på <symbol>" is offered); absent on older APIs. */
  variant_symbols?: { symbol: string; refusal: string | null }[];
  /** The variant batch this one repeats on another symbol, if any. */
  variant_of_batch_id?: string | null;
  state: string;
  progress: { done: number; total: number };
  blocks: BatchBlock[];
  development: {
    blocks: number[];
    aggregate: BatchAggregate;
    gate: { available: boolean; eligible?: boolean; reason?: string; window_count?: number; side_check?: SideCheck | null } | null;
    /** Per side over the finished development blocks so far (two-sided only). */
    sides?: SideCheck | null;
    evidence: { classification: string; reasons: string[] };
    /** CVaR, liquidity stress and regime performance of the development
     *  blocks; null until the whole planned run finished (absent on older APIs). */
    analysis?: ResearchAnalysis | null;
  };
  holdout: { entry_id: string; status: string; metrics: BatchBlockMetrics | null; used_for_ai: false } | null;
  holdout_skipped?: string | null;
  analysis_ready: boolean;
  analysis: {
    status: string;
    explanation?: string;
    reason?: string;
    /** What the AI read and cited (research-batch-proposal-v2). */
    analysis_basis?: AiAnalysisBasis | null;
    risks?: AiRisk[] | null;
    proposals?: AiProposalBasis[] | null;
  } | null;
  proposals: BatchProposal[];
  parent_comparison: BatchComparison | null;
  lineage: {
    root: string;
    generations: BatchGeneration[];
    variants_tested: number;
    holdout: { holdout_runs: number };
  };
};

/** One card per original strategy (lineage): its batches by generation. */
export type LineageCard = { root: string; batches: HubBatch[]; latest: HubBatch };

/** Cards for the batches, newest activity first (the API order). */
export function lineageCards(batches: HubBatch[]): LineageCard[] {
  const groups = new Map<string, HubBatch[]>();
  for (const b of batches) groups.set(b.lineage_root, [...(groups.get(b.lineage_root) ?? []), b]);
  return [...groups.entries()].map(([root, members]) => {
    const sorted = [...members].sort((a, b) => a.generation - b.generation || a.batch_id.localeCompare(b.batch_id));
    return { root, batches: sorted, latest: sorted[sorted.length - 1] };
  });
}

/** Block jobs belong to a batch card; only legacy jobs keep job cards. */
export function legacyJobs<T extends { batch_id?: string | null }>(jobs: T[]): T[] {
  return jobs.filter((j) => !j.batch_id);
}

export function batchTone(state: string): JobTone {
  if (state === "completed" || state === "development_completed") return "pos";
  if (state === "failed") return "neg";
  if (state === "pending" || state === "running" || state === "in_progress") return "warn";
  return "neutral";
}

export function blockTone(status: string): JobTone {
  if (status === "completed" || status === "rejected") return "pos";
  if (status === "failed") return "neg";
  if (status === "skipped_insufficient_data" || status === "missing") return "neutral";
  return "warn";
}

/** Insufficient evidence is never shown as a loss. */
export function classificationTone(classification: string): JobTone {
  if (classification === "passed") return "pos";
  if (classification === "failed" || classification === "blocked") return "neg";
  if (classification === "incomplete") return "warn";
  return "neutral";
}

export function blockFigures(m: BatchBlockMetrics | null | undefined) {
  return {
    trades: m ? toNumber(m.trade_count ?? null) : null,
    netPnlUsd: m ? toNumber(m.net_pnl_usd ?? null) : null,
    returnPct: m ? toNumber(m.return_pct ?? null) : null,
    maxDrawdownPct: m ? toNumber(m.max_drawdown_pct ?? null) : null,
    feesUsd: m ? toNumber(m.fees_and_slippage_usd ?? null) : null,
    sharpe: m ? toNumber(m.window_sharpe ?? null) : null,
    windows: m ? toNumber(m.window_count ?? null) : null,
    testedShare: m ? toNumber(m.tested_share ?? null) : null,
  };
}

/** "a = 1, b = 2" for an override set (empty: the original strategy). */
export function changesText(overrides: Record<string, string> | null | undefined): string {
  return Object.entries(overrides ?? {})
    .map(([k, v]) => `${k} = ${v}`)
    .join(", ");
}

/** The first pending block of a batch ("Kör nu" marks the whole batch). */
export function runnableEntry(batch: HubBatch): string | null {
  return batch.blocks.find((b) => b.status === "pending" && b.entry_id)?.entry_id ?? null;
}

/** A failed or skipped block "Kör igen" can put back in the queue. */
export function resettableBlocks(batch: HubBatch): BatchBlock[] {
  return batch.blocks.filter((b) => b.entry_id && (b.status === "failed" || b.status === "skipped_insufficient_data"));
}

/** "Ta bort": only a batch without any result. */
export function canRemoveBatch(batch: HubBatch): boolean {
  return batch.blocks.every((b) => ["pending", "failed", "skipped_insufficient_data", "missing"].includes(b.status));
}

/** "Avböj": POST /v1/research/proposals/{id}/decline. */
export function declinePath(proposalId: string): string {
  return `/v1/research/proposals/${encodeURIComponent(proposalId)}/decline`;
}

export function declineRequest(token: string): RequestInit {
  return jsonInit("POST", token);
}


/** "Testa på <symbol>": an approved variant (generation 1+) on another standard symbol. */
export const variantSymbolPath = (batchId: string) =>
  `/v1/research/queue/batches/${encodeURIComponent(batchId)}/test-on-symbol`;

/** POST …/batches/{id}/test-on-symbol with the symbol only (it only queues). */
export function variantSymbolRequest(symbol: string, token: string): RequestInit {
  return jsonInit("POST", token, { symbol });
}

export const archiveLineagePath = (root: string) => `/v1/research/queue/lineages/${encodeURIComponent(root)}/archive`;
export const unarchiveLineagePath = (root: string) => `/v1/research/queue/lineages/${encodeURIComponent(root)}/unarchive`;

export function archiveLineageRequest(token: string): RequestInit {
  return jsonInit("POST", token);
}

/** A card the hub shows: archived ones only with "Visa arkiverade". */
/** A strategy status that has passed full validation (or gone further). */
export const VALIDATED_STRATEGY_STATUSES: readonly string[] = ["validated", "challenger", "promoted"];

/** The Research Hub's card views: active tests, archived, validated. */
export type HubView = "active" | "archived" | "validated";

/** A test card whose strategy passed full validation or became a Challenger
 *  (any generation of the card), and that is not archived. */
export function validatedCard(card: {
  latest: Pick<HubBatch, "archived"> & Partial<Pick<HubBatch, "strategy_status">>;
  batches?: readonly Pick<HubBatch, "strategy_status">[];
}): boolean {
  const batches = card.batches ?? [card.latest];
  return !card.latest.archived && batches.some((b) => VALIDATED_STRATEGY_STATUSES.includes(b.strategy_status ?? ""));
}

/** The same for an older-style job chain (e.g. a full validation's card). */
export function validatedChain(chain: { latest: Pick<HubJob, "archived" | "strategy_status"> }): boolean {
  return !chain.latest.archived && VALIDATED_STRATEGY_STATUSES.includes(chain.latest.strategy_status ?? "");
}

/** The cards of one view: archived ones only under "archived", validated
 *  ones only under "validated", the rest under "active". */
export function visibleCards<T extends Parameters<typeof validatedCard>[0]>(
  cards: T[],
  view: HubView | boolean,
): T[] {
  const v: HubView = view === true ? "archived" : view === false ? "active" : view;
  return cards.filter((c) =>
    v === "archived" ? Boolean(c.latest.archived) : v === "validated" ? validatedCard(c) : !c.latest.archived && !validatedCard(c),
  );
}

/**
 * A failed test card ("underkänd") "Arkivera alla underkända" offers: its
 * newest generation finished and its development evidence is failed or
 * stopped (red), and it is not archived.
 */
export function failedCard(card: { latest: Pick<HubBatch, "archived" | "state" | "development"> }): boolean {
  const latest = card.latest;
  const classification = latest.development?.evidence?.classification;
  return !latest.archived && latest.state === "completed" && (classification === "failed" || classification === "blocked");
}


/** What clicking a test's name copies: "Lisa Jönsson #328 · multi-factor-trend-a-4h-adx". */
export function hubCopyText(name: string, number: number | null | undefined, key: string | null | undefined): string {
  const head = `${name}${number ? ` #${number}` : ""}`;
  return key && key !== name ? `${head} · ${key}` : head;
}


export const archiveChainPath = (entryId: string) => `/v1/research/queue/${encodeURIComponent(entryId)}/archive`;
export const unarchiveChainPath = (entryId: string) => `/v1/research/queue/${encodeURIComponent(entryId)}/unarchive`;

/** An older card (a chain of step jobs) whose latest step was rejected or failed. */
export function failedChain(chain: { latest: Pick<HubJob, "archived" | "status"> }): boolean {
  return !chain.latest.archived && (chain.latest.status === "rejected" || chain.latest.status === "failed");
}

/** A SHORT simulation card (Kraken prices, OKX futures costs). */
export function isShortBatch(batch: Pick<HubBatch, "direction">): boolean {
  return batch.direction === "short";
}

/** A two-sided (LONG + SHORT) card: same simulation, both sides. */
export function isTwoSidedBatch(batch: Pick<HubBatch, "direction">): boolean {
  return batch.direction === "both";
}
