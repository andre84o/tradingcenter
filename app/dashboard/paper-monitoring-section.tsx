import { AccuracyCard } from "./accuracy-card";

export type PaperMonitoring = {
  generated_at: string;
  risk: {
    available: boolean;
    starting_net_equity_usd?: string;
    current_net_equity_usd?: string;
    daily_pnl_usd?: string;
    daily_loss_usd?: string;
    daily_loss_pct?: string;
    daily_loss_limit_pct?: string;
    daily_loss_limit_usd?: string;
    daily_loss_utilization_pct?: string;
    total_exposure_usd?: string;
    exposure_pct?: string;
    exposure_limit_pct?: string;
    exposure_limit_usd?: string;
    exposure_utilization_pct?: string;
    error?: string;
  };
  ai_budget: {
    available: boolean;
    enabled: boolean;
    hourly_spend_usd?: string;
    daily_spend_usd?: string;
    hourly_limit_usd?: string;
    daily_limit_usd?: string;
    blocked_reason?: string | null;
    error?: string;
  };
  ai_kill_switches?: {
    deepseek_quant_enabled: boolean;
    claude_macro_enabled: boolean;
    claude_critic_enabled: boolean;
    openai_synthesis_enabled: boolean;
  };
  ai_agents: Array<{
    role: string;
    provider: string;
    model: string;
    reused_cache: boolean;
    estimated_cost_usd: string;
    created_at: string;
  }>;
  shadow_summary: Array<{
    role: string;
    provider: string;
    model: string;
    horizon_minutes: number;
    samples: number;
    scored_samples: number;
    accuracy: string | null;
    scoring_coverage: string | null;
    best_naive_strategy: string | null;
    best_naive_accuracy: string | null;
    edge_vs_best_naive_pp: string | null;
    latest_labeled_at: string | null;
    fresh_samples: number;
    reused_samples: number;
  }>;
  freshness: Record<
    string,
    {
      status: string;
      last_at: string | null;
      age_seconds: number | null;
    }
  >;
  worker_health?: Array<{
    unit: string;
    status: string;
    active_state?: string;
    sub_state?: string;
    main_pid?: number;
    restart_count?: number;
    started_at?: string | null;
    result?: string | null;
    exit_status?: number;
    error?: string;
  }>;
  freshness_semantics: string;
};

function money(value: string | number | null | undefined) {
  const parsed = Number(value ?? 0);
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Number.isFinite(parsed) ? parsed : 0);
}

function pct(value: string | number | null | undefined, digits = 1) {
  const parsed = Number(value ?? 0);
  return `${Number.isFinite(parsed) ? parsed.toFixed(digits) : "0.0"}%`;
}

function ratioPct(
  value: string | number | null | undefined,
  digits = 1,
) {
  if (value === null || value === undefined) return "—";
  return pct(Number(value) * 100, digits);
}

function horizonLabel(minutes: number) {
  if (minutes === 1440) return "24h";
  if (minutes === 240) return "4h";
  if (minutes === 60) return "1h";
  return `${minutes}m`;
}

function roleLabel(role: string) {
  if (role === "quant") return "DeepSeek Quant";
  if (role === "macro") return "Macro Agent";
  if (role === "critic") return "Critic Agent";
  if (role === "synthesis") return "OpenAI Synthesis";
  if (role === "chief_trader") return "OpenAI Chief (legacy)";
  return role;
}

function utilizationWidth(value: string | undefined) {
  const parsed = Number(value ?? 0);
  if (!Number.isFinite(parsed)) return "0%";
  return `${Math.max(0, Math.min(100, parsed))}%`;
}

export function PaperMonitoringSection({
  monitoring,
}: {
  monitoring: PaperMonitoring | null | undefined;
}) {
  if (!monitoring) {
    return (
      <section className="mt-6 glass-panel p-6">
        <p className="eyebrow">Paper monitoring</p>
        <h2 className="mt-1 text-xl font-semibold text-white">
          Operational state unavailable
        </h2>
        <p className="mt-3 text-sm text-slate-400">
          The dashboard API did not return monitoring data.
        </p>
      </section>
    );
  }

  const risk = monitoring.risk;
  const budget = monitoring.ai_budget;
  const dailyPnl = Number(risk.daily_pnl_usd ?? 0);
  const shadowRows = monitoring.shadow_summary.filter(
    (row) =>
      [15, 60, 1440].includes(row.horizon_minutes)
      && (
        row.provider !== "kimi"
        || row.role === "macro"
      ),
  );

  return (
    <section className="mt-4 space-y-4">

      <div>
        <article className="glass-panel p-4">
          <div className="mb-3 flex items-center justify-between gap-4">
            <div>
              <p className="eyebrow">Risk guard</p>
              <h3 className="mt-0.5 text-base font-semibold text-white">Colony limits</h3>
            </div>
            <span className="status-pill border-emerald-300/20 bg-emerald-400/10 text-emerald-200">
              Enforced
            </span>
          </div>

          {risk.available ? (
            <div className="grid grid-cols-2 gap-4">
              <div>
                <div className="mb-2 flex items-center justify-between gap-4 text-sm">
                  <span className="text-slate-300">Daily loss</span>
                  <strong className="text-white">
                    {money(risk.daily_loss_usd)} / {money(risk.daily_loss_limit_usd)}
                  </strong>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-white/[0.06]">
                  <div
                    className="h-full rounded-full bg-amber-300/70"
                    style={{
                      width: utilizationWidth(
                        risk.daily_loss_utilization_pct,
                      ),
                    }}
                  />
                </div>
                <div className="mt-2 flex items-center justify-between text-xs text-slate-400">
                  <span>
                    {pct(risk.daily_loss_pct)} current loss
                  </span>
                  <span>
                    {pct(risk.daily_loss_limit_pct)} max · {pct(risk.daily_loss_utilization_pct)} used
                  </span>
                </div>
              </div>

              <div>
                <div className="mb-2 flex items-center justify-between gap-4 text-sm">
                  <span className="text-slate-300">Total exposure</span>
                  <strong className="text-white">
                    {money(risk.total_exposure_usd)} / {money(risk.exposure_limit_usd)}
                  </strong>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-white/[0.06]">
                  <div
                    className="h-full rounded-full bg-cyan-300/70"
                    style={{
                      width: utilizationWidth(
                        risk.exposure_utilization_pct,
                      ),
                    }}
                  />
                </div>
                <div className="mt-2 flex items-center justify-between text-xs text-slate-400">
                  <span>
                    {pct(risk.exposure_pct)} of net equity
                  </span>
                  <span>
                    {pct(risk.exposure_limit_pct)} max · {pct(risk.exposure_utilization_pct)} used
                  </span>
                </div>
              </div>
            </div>
          ) : (
            <p className="text-sm text-rose-200">
              Risk telemetry unavailable: {risk.error ?? "unknown error"}
            </p>
          )}
        </article>

      </div>

      <article className="glass-panel p-4">
        <div className="mb-3">
          <p className="eyebrow">AI runtime</p>
          <h3 className="mt-0.5 text-base font-semibold text-white">Latest agent outputs</h3>
        </div>
        <div className="grid gap-4 md:grid-cols-3 2xl:grid-cols-4 3xl:grid-cols-6">
          {monitoring.ai_agents.map((agent) => (
            <div key={agent.role} className="glass-card p-4">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-sm font-semibold text-white">
                    {roleLabel(agent.role)}
                  </p>
                  <p className="mt-1 text-xs text-slate-400">
                    {agent.provider} · {agent.model}
                  </p>
                </div>
                <span
                  className={
                    agent.model === "kill-switch-v1"
                      ? "status-pill border-rose-300/20 bg-rose-400/10 text-rose-200"
                      : "metric-tag"
                  }
                >
                  {agent.model === "kill-switch-v1"
                    ? "Disabled"
                    : agent.reused_cache
                      ? "Cached"
                      : "Fresh"}
                </span>
              </div>
              <div className="mt-5 flex items-end justify-between">
                <div>
                  <p className="text-xs text-slate-400">Call cost</p>
                  <p className="mt-1 text-sm font-medium text-white">
                    {money(agent.estimated_cost_usd)}
                  </p>
                </div>
                <p className="text-xs text-slate-400">
                  {agent.role}
                </p>
              </div>
            </div>
          ))}
        </div>
        {budget.blocked_reason && (
          <p className="mt-4 rounded-xl border border-rose-300/15 bg-rose-400/[0.06] p-3 text-sm text-rose-200">
            AI budget guard: {budget.blocked_reason}
          </p>
        )}
      </article>

      <AccuracyCard shadowRows={shadowRows} />
    </section>
  );
}
