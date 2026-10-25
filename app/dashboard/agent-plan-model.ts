// The agent plan (GET /v1/agents/{id}/plan, backend app.services.agent_plan):
// how an agent trades, explained from the genome it runs. Pure mapping from
// the backend's codes and values to the dashboard's words (app/i18n); no
// rule is written here, so a changed genome is a changed plan.

export type PlanItem = { code: string; values: Record<string, unknown> };

export type AgentPlan = {
  version: string;
  kind: "weighted_signal" | "rule_spec" | "two_sided" | "other" | "unknown";
  strategy_type?: string | null;
  lineage?: string | null;
  trading_style?: string | null;
  direction?: "long" | "short" | "both";
  market?: "spot" | "futures";
  uses_ai?: boolean | null;
  timeframes?: { primary: number | null; confirmation: number[] };
  entry_logic?: string;
  entry: PlanItem[];
  exit: PlanItem[];
  risk: PlanItem[];
  parameters: Record<string, string | number | boolean>;
  sides?: { long?: AgentPlan; short?: AgentPlan };
};

export type PlanDecision = {
  created_at: string | null;
  symbol: string | null;
  action: string | null;
  confidence: number | null;
  score: number | null;
  rationale: string | null;
  /** Risk Guard's outcome; null when the decision never reached it (a HOLD). */
  risk?: { approved: boolean; reason: string | null; notional_usd: number | null } | null;
  /** Why the strategy decided so, from the decision's own snapshot; absent on older APIs. */
  why?: DecisionWhy | null;
};

type RuleCheck = { text: string | null; timeframe: number | null; actual: unknown; passed: boolean };

export type DecisionWhy =
  | { kind: "rules"; entry: RuleCheck[]; exit_triggered: RuleCheck[] }
  | {
      kind: "score";
      threshold: number | null;
      exit_threshold: number | null;
      components: Record<string, number>;
      blocked_by: PlanItem[];
    };

export type PlanStrategy = {
  number: number | null;
  full_name: string | null;
  title: string | null;
  lineage: string | null;
  version: string | null;
  assigned_by: string | null;
  assigned_at: string | null;
};

type WhyWords = {
  failed: string;
  exitFired: string;
  belowThreshold: string;
  components: string;
  blocked: Record<string, string>;
};

function fmtValue(v: unknown): string {
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(2);
  if (v === null || v === undefined) return "—";
  return String(v);
}

/**
 * Why a decision came out as it did, as short lines: for research rules
 * every entry condition that did not hold ("Uppfylls inte: ema_20 < ema_50
 * (4h) – är False") and any exit rule that fired; for AI-weighted genomes
 * the score against the threshold, the components and every filter that
 * blocked. A BUY whose conditions all held has nothing to explain.
 */
export function decisionWhy(
  d: Pick<PlanDecision, "why" | "action" | "score">,
  words: WhyWords,
): string[] {
  const why = d.why;
  if (!why) return [];
  const tf = (minutes: number | null) => timeframeLabel(minutes);
  if (why.kind === "rules") {
    const lines = why.exit_triggered.map((r) =>
      words.exitFired.replace("{text}", r.text ?? "—").replace("{tf}", tf(r.timeframe)),
    );
    for (const r of why.entry) {
      if (r.passed) continue;
      lines.push(
        words.failed
          .replace("{text}", r.text ?? "—")
          .replace("{tf}", tf(r.timeframe))
          .replace("{actual}", fmtValue(r.actual)),
      );
    }
    return lines;
  }
  const lines: string[] = [];
  if (d.action === "hold" && d.score !== null && why.threshold !== null && d.score < why.threshold) {
    lines.push(
      words.belowThreshold.replace("{score}", d.score.toFixed(2)).replace("{threshold}", why.threshold.toFixed(2)),
    );
  }
  const c = why.components;
  if (Object.keys(c).length > 0) {
    lines.push(
      words.components
        .replace("{quant}", fmtValue(c.quant))
        .replace("{news}", fmtValue(c.news))
        .replace("{macro}", fmtValue(c.macro)),
    );
  }
  for (const item of why.blocked_by) {
    const template = words.blocked[item.code] ?? item.code.replace(/_/g, " ");
    lines.push(template.replace(/\{(\w+)\}/g, (_, k: string) => fmtValue(item.values[k])));
  }
  return lines;
}

/** "#368 Daniel Pettersson · multi-factor-trend-a-4h-stop", or the seed family. */
export function strategyHeadline(strategy: PlanStrategy | null | undefined): string | null {
  if (!strategy) return null;
  const name = [strategy.number ? `#${strategy.number}` : null, strategy.full_name].filter(Boolean).join(" ");
  return [name || null, strategy.lineage].filter(Boolean).join(" · ") || null;
}

type OutcomeWords = {
  done: string;
  doneAmount: string;
  refused: string;
  reason: Record<string, string>;
};

/**
 * What became of a decision: "Genomförd (12.19 USD)" or "Nekad: väntetid
 * mellan affärer". A signal is not a trade, so a BUY Risk Guard refused is
 * shown as refused. null for a HOLD (no Risk Guard row, or its
 * "strategy_hold" row).
 */
export function decisionOutcome(
  d: Pick<PlanDecision, "risk">,
  words: OutcomeWords,
): { tone: "pos" | "warn"; text: string } | null {
  const risk = d.risk;
  // Risk Guard stores "strategy_hold" for a HOLD: nothing was refused, the
  // strategy did not want to trade, so no outcome is shown.
  if (!risk || risk.reason === "strategy_hold") return null;
  if (risk.approved) {
    const usd = risk.notional_usd;
    return {
      tone: "pos",
      text: usd !== null && usd > 0 ? words.doneAmount.replace("{usd}", usd.toFixed(2)) : words.done,
    };
  }
  const code = risk.reason ?? "";
  const reason = words.reason[code] ?? (code.replace(/_/g, " ") || "—");
  return { tone: "warn", text: words.refused.replace("{reason}", reason) };
}

export type AgentPlanResponse = {
  agent: {
    id: string;
    agent_number: number | null;
    full_name: string | null;
    lineage: string | null;
    status: string | null;
    execution_mode: string | null;
    execution_role: string;
    strategy_version_id: string | null;
  };
  /** Which strategy the agent runs; absent on older APIs. */
  strategy?: PlanStrategy;
  plan: AgentPlan;
  decisions: PlanDecision[];
};

export function agentPlanPath(agentId: string): string {
  return `/v1/agents/${encodeURIComponent(agentId)}/plan`;
}

/** Minutes as the dashboard writes a timeframe: 15m, 4h, 1d. */
export function timeframeLabel(minutes: unknown): string {
  const m = Number(minutes);
  if (!Number.isFinite(m) || m <= 0) return "—";
  if (m % 1440 === 0) return `${m / 1440}d`;
  if (m % 60 === 0) return `${m / 60}h`;
  return `${m}m`;
}

/** A hold limit in minutes as hours or days: 1080 → "18 h", 7200 → "5 d". */
export function holdLabel(minutes: unknown): string {
  const m = Number(minutes);
  if (!Number.isFinite(m) || m <= 0) return "—";
  if (m % 1440 === 0) return `${m / 1440} d`;
  if (m % 60 === 0) return `${m / 60} h`;
  return `${m} min`;
}

type ItemWords = {
  item: Record<string, string>;
  bias: Record<string, string>;
  or: string;
};

/**
 * One plan item in words: the item's template with its values filled in.
 * Timeframes and hold limits are written as 4h / 18 h; a missing value is
 * "—"; an unknown code shows the code and its values rather than nothing.
 */
export function planItemText(item: PlanItem, words: ItemWords): string {
  const v = item.values ?? {};
  // A trail without an activation level runs from the entry on.
  const code = item.code === "atr_trail" && (v.activation_r === undefined || v.activation_r === null)
    ? "atr_trail_now"
    : item.code;
  const template = words.item[code];
  const value = (key: string): string => {
    const raw = v[key];
    if (raw === undefined || raw === null) return "—";
    if (key === "timeframe") return timeframeLabel(raw);
    if (key === "biases" && Array.isArray(raw)) return raw.map((b) => words.bias[String(b)] ?? String(b)).join(words.or);
    return String(raw);
  };
  if (!template) {
    const parts = Object.keys(v).map((k) => `${k} ${value(k)}`);
    return [item.code.replace(/_/g, " "), ...parts].join(" · ");
  }
  return template.replace(/\{(\w+)\}/g, (_, key: string) => (key === "hold" ? holdLabel(v.minutes) : value(key)));
}
