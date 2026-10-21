// Research Hub: pure data mapping for the experiment cards and the AI call.
// No React and no imports, so `node --test` runs it without a bundler
// (app/dashboard/research-hub-model.test.ts).

export type HubMetric = Record<string, string | number | null | undefined>;

export type HubExperiment = {
  id: string;
  name: string;
  status: string;
  symbol: string;
  lineage: string;
  strategy_type: string;
  strategy_full_name?: string | null;
  strategy_number?: number | null;
  experiment_number?: number | null;
  summary: {
    strategy?: HubMetric;
    trade_count?: number;
    return_pct?: string | null;
    win_rate_pct?: string | null;
    max_drawdown_pct?: string | null;
    evidence_level?: string | null;
    exit_reason_counts?: Record<string, number>;
    diagnosis?: {
      trade_diagnosis?: { exit_reasons?: Record<string, number> }[];
    };
  };
};

/** A Test-Robot AI proposal for a rejected or no-trade test (migration 093). */
export type AiProposal = {
  id: string;
  status: "proposed" | "invalid" | "approved" | "queued";
  explanation: string;
  parameter: string | null;
  current_value: string | null;
  proposed_value: string | null;
  created_at: string;
  rerun_entry_id: string | null;
};

export type HubCard = HubExperiment & {
  evaluation_start: string;
  evaluation_end: string;
  added_at: string;
  explanation: StoredExplanation | null;
  ai_proposal?: AiProposal | null;
};

/** Only a proposed (not invalid, approved or queued) proposal can be approved. */
export function canApprove(p: AiProposal | null | undefined): boolean {
  return !!p && p.status === "proposed" && !!p.parameter && p.proposed_value !== null;
}

/** "Godkänn förslag och kör igen": POST /v1/research/proposals/{id}/approve. */
export function approvePath(proposalId: string): string {
  return `/v1/research/proposals/${encodeURIComponent(proposalId)}/approve`;
}

export type HubWindow = {
  test_start: string;
  test_end: string;
  strategy_return_pct?: string | number | null;
};

export type CardState = "running" | "completed" | "rejected" | "failed";
export type CardTone = "warn" | "pos" | "neg";

/** Strategy families offered by the (disabled) start form. */
export const HUB_STRATEGIES = [
  "breakout-trend-v2",
  "trend-following",
  "mean-reversion",
] as const;
export const HUB_TIMEFRAMES = ["1h", "4h", "1d"] as const;
export const HUB_PERIODS = ["windows-10-14", "all-24-windows"] as const;
export const HUB_SYMBOLS = ["BTC/USD", "ETH/USD"] as const;

/** The operator's chosen cards (migration 092), with their stored answer. */
export const HUB_CARDS_PATH = "/v1/research/hub/cards";
/** Existing research tests offered by "Lägg till kort". */
export const HUB_EXPERIMENTS_PATH =
  "/v1/research/experiments?experiment_type=walk_forward&limit=200";
export const HUB_EXPLAIN_PATH = "/v1/research/explain";

export type StoredExplanation = {
  explanation: string;
  provider: string;
  model: string;
  estimated_cost_usd: string;
  created_at: string;
  /** False when written for an older experiment or prompt version. */
  current?: boolean;
  cached?: boolean;
};

const REJECTED_LEVELS = new Set(["REJECTED", "TESTED_NOT_SUPPORTED"]);

function toNumber(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = typeof value === "number" ? value : Number(value);
  return Number.isFinite(n) ? n : null;
}

/** running (yellow), rejected/failed (red), otherwise completed (green). */
export function cardState(e: HubExperiment): CardState {
  const status = (e.status || "").toLowerCase();
  if (status === "running") return "running";
  if (status === "failed") return "failed";
  const level = (e.summary?.evidence_level || "").toUpperCase();
  return REJECTED_LEVELS.has(level) ? "rejected" : "completed";
}

export function cardTone(state: CardState): CardTone {
  if (state === "running") return "warn";
  return state === "completed" ? "pos" : "neg";
}

export function tradeCount(e: HubExperiment): number | null {
  return toNumber(e.summary?.strategy?.trade_count ?? e.summary?.trade_count ?? null);
}

/** Exit reasons from the diagnosis when persisted, else the summary counts. */
export function exitReasons(e: HubExperiment): Record<string, number> {
  const diagnosed = e.summary?.diagnosis?.trade_diagnosis?.[0]?.exit_reasons;
  if (diagnosed && Object.keys(diagnosed).length) return diagnosed;
  return e.summary?.exit_reason_counts ?? {};
}

export function detailMetrics(e: HubExperiment) {
  const m = e.summary?.strategy ?? {};
  return {
    trades: tradeCount(e),
    netPnlUsd: toNumber(m.net_pnl_usd ?? null),
    compoundReturnPct: toNumber(m.compound_return_pct ?? e.summary?.return_pct ?? null),
    winRatePct: toNumber(m.win_rate_pct ?? e.summary?.win_rate_pct ?? null),
    maxDrawdownPct: toNumber(m.worst_max_drawdown_pct ?? e.summary?.max_drawdown_pct ?? null),
    evidenceLevel: e.summary?.evidence_level ?? null,
  };
}

/**
 * Annualised window Sharpe, as the research report computes it: mean over
 * sample standard deviation of the window returns, times sqrt(365 / test
 * days). Null with fewer than two windows or no dispersion.
 */
export function windowSharpe(windows: HubWindow[]): number | null {
  const returns = windows
    .map((w) => toNumber(w.strategy_return_pct ?? null))
    .filter((v): v is number => v !== null);
  if (returns.length < 2 || !windows.length) return null;
  const days =
    (Date.parse(windows[0].test_end) - Date.parse(windows[0].test_start)) / 86_400_000;
  if (!(days > 0)) return null;
  const mean = returns.reduce((a, b) => a + b, 0) / returns.length;
  const variance =
    returns.reduce((a, b) => a + (b - mean) ** 2, 0) / (returns.length - 1);
  if (!(variance > 0)) return null;
  return (mean / Math.sqrt(variance)) * Math.sqrt(365 / Math.round(days));
}

/**
 * Tests the "Lägg till kort" list offers: matching the form's strategy and
 * symbol ("" = all) and not already a card.
 */
export function pickableExperiments<T extends HubExperiment>(
  rows: T[],
  strategy: string,
  symbol: string,
  cardIds: Iterable<string> = [],
): T[] {
  const taken = new Set(cardIds);
  return rows.filter(
    (e) =>
      !taken.has(e.id) &&
      (!strategy || (e.lineage || "").startsWith(strategy)) &&
      (!symbol || e.symbol === symbol),
  );
}

function jsonInit(method: string, token: string, body?: unknown): RequestInit {
  return {
    method,
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    cache: "no-store",
  };
}

export function approveRequest(token: string): RequestInit {
  return jsonInit("POST", token);
}

/** "Lägg till": POST /v1/research/hub/cards. */
export function addCardRequest(experimentId: string, token: string): RequestInit {
  return jsonInit("POST", token, { experiment_id: experimentId });
}

/** Card "×": DELETE /v1/research/hub/cards/{id}. */
export function removeCardPath(experimentId: string): string {
  return `${HUB_CARDS_PATH}/${encodeURIComponent(experimentId)}`;
}

export function removeCardRequest(token: string): RequestInit {
  return jsonInit("DELETE", token);
}

/** The fetch init for "Explain with AI". */
export function explainRequest(experimentId: string, token: string): RequestInit {
  return jsonInit("POST", token, { experiment_id: experimentId });
}
