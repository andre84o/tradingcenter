// Research Hub: pure data mapping for the queue job cards, the start form
// and the approve call. No React and no imports, so `node --test` runs it
// without a bundler (app/dashboard/research-hub-model.test.ts).
//
// The backend owns the test rules (app/services/research_test_profiles.py):
// a profile fixes strategy, timeframe, cadence and the test steps. The hub
// only chooses a profile and a symbol, and every button only appends to the
// Test-Robot queue; the nightly robot runs the tests. "Kör nu" asks for an
// immediate run: the API marks the job and systemd starts the robot.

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
  step_kind: StepKind | null;
  test_period: { start: string; end: string };
  symbols: string[];
  status: string;
  added_at?: string | null;
  finished_at?: string | null;
  current_step?: string | null;
  error?: { step?: string | null; reason?: string | null; returncode?: number | null } | null;
  missing_data?: string[] | null;
  parameter_overrides?: Record<string, string> | null;
  /** The job whose approved AI proposal queued this one (next test step). */
  parent_id?: string | null;
  strategy_full_name?: string | null;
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
export function selectedSymbol(profile: HubProfile | null, symbol: string): string {
  if (!profile) return "";
  return profile.symbols.includes(symbol) ? symbol : profile.symbols[0] ?? "";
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

/** "Ta bort": DELETE /v1/research/queue/{id}. */
export function removePath(entryId: string): string {
  return `${HUB_QUEUE_PATH}/${encodeURIComponent(entryId)}`;
}

export function resetRequest(token: string): RequestInit {
  return jsonInit("POST", token);
}

export function runNowRequest(token: string): RequestInit {
  return jsonInit("POST", token);
}

export function removeRequest(token: string): RequestInit {
  return jsonInit("DELETE", token);
}

export function approveRequest(token: string): RequestInit {
  return jsonInit("POST", token);
}

/** "Starta test": POST /v1/research/queue with a profile and a symbol only. */
export function startRequest(profile: string, symbol: string, token: string): RequestInit {
  return jsonInit("POST", token, { profile, symbol });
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
