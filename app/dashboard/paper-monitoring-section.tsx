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
  return role;
}

function switchLabel(name: string) {
  const labels: Record<string, string> = {
    deepseek_quant_enabled: "DeepSeek Quant",
    claude_macro_enabled: "Claude Macro",
    claude_critic_enabled: "Claude Critic",
    openai_synthesis_enabled: "OpenAI Synthesis",
  };
  return labels[name] ?? name;
}

function freshnessLabel(
  ageSeconds: number | null,
) {
  if (ageSeconds === null) return "No activity";
  if (ageSeconds < 60) return `${ageSeconds}s ago`;
  if (ageSeconds < 3600) {
    return `${Math.floor(ageSeconds / 60)}m ago`;
  }
  return `${Math.floor(ageSeconds / 3600)}h ago`;
}

function freshnessStyle(status: string) {
  if (status === "healthy") {
    return "border-emerald-300/20 bg-emerald-400/10 text-emerald-200";
  }
  if (status === "delayed") {
    return "border-amber-300/20 bg-amber-400/10 text-amber-200";
  }
  if (status === "stale") {
    return "border-rose-300/20 bg-rose-400/10 text-rose-200";
  }
  return "border-white/10 bg-white/[0.04] text-slate-300";
}

function utilizationWidth(value: string | undefined) {
  const parsed = Number(value ?? 0);
  if (!Number.isFinite(parsed)) return "0%";
  return `${Math.max(0, Math.min(100, parsed))}%`;
}

function workerLabel(unit: string) {
  return unit
    .replace("tradingcenter-", "")
    .replace(".service", "")
    .replaceAll("-", " ");
}

function workerStatusStyle(status: string) {
  if (status === "healthy") {
    return "border-emerald-300/20 bg-emerald-400/10 text-emerald-200";
  }
  if (status === "recovering") {
    return "border-cyan-300/20 bg-cyan-400/10 text-cyan-200";
  }
  if (status === "degraded") {
    return "border-amber-300/20 bg-amber-400/10 text-amber-200";
  }
  if (status === "failed") {
    return "border-rose-300/20 bg-rose-400/10 text-rose-200";
  }
  return "border-white/10 bg-white/[0.04] text-slate-300";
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
    <section className="mt-6 space-y-6">
      <div className="px-1">
        <p className="eyebrow">Paper monitoring</p>
        <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
          Risk, AI and pipeline state
        </h2>
        <p className="mt-2 max-w-3xl text-sm text-slate-400">
          Current PAPER guardrails, model telemetry, systemd worker state and
          persisted pipeline activity.
        </p>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <article className="metric-card">
          <p className="metric-label">Today&apos;s PnL</p>
          <div className="mt-3 flex items-end justify-between gap-3">
            <p className="metric-value">
              {risk.available ? money(risk.daily_pnl_usd) : "Unavailable"}
            </p>
            <span className="metric-tag">
              {dailyPnl >= 0 ? "Above baseline" : "Below baseline"}
            </span>
          </div>
        </article>

        <article className="metric-card">
          <p className="metric-label">Colony exposure</p>
          <div className="mt-3 flex items-end justify-between gap-3">
            <p className="metric-value">
              {risk.available ? money(risk.total_exposure_usd) : "Unavailable"}
            </p>
            <span className="metric-tag">
              {risk.available ? pct(risk.exposure_pct) : "Risk"}
            </span>
          </div>
        </article>

        <article className="metric-card">
          <p className="metric-label">AI spend · 1h</p>
          <div className="mt-3 flex items-end justify-between gap-3">
            <p className="metric-value">
              {budget.available ? money(budget.hourly_spend_usd) : "Unavailable"}
            </p>
            <span className="metric-tag">
              / {money(budget.hourly_limit_usd)}
            </span>
          </div>
        </article>

        <article className="metric-card">
          <p className="metric-label">AI spend · today</p>
          <div className="mt-3 flex items-end justify-between gap-3">
            <p className="metric-value">
              {budget.available ? money(budget.daily_spend_usd) : "Unavailable"}
            </p>
            <span className="metric-tag">
              / {money(budget.daily_limit_usd)}
            </span>
          </div>
        </article>
      </div>

      <article className="glass-panel p-6">
        <div className="mb-5 flex items-start justify-between gap-4">
          <div>
            <p className="eyebrow">Worker health</p>
            <h3 className="mt-1 text-lg font-semibold text-white">
              Core PAPER processes
            </h3>
          </div>
          <span className="text-xs text-slate-400">
            systemd
          </span>
        </div>
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          {(monitoring.worker_health ?? []).map((worker) => (
            <div key={worker.unit} className="environment-row">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium capitalize text-white">
                  {workerLabel(worker.unit)}
                </p>
                <p className="mt-0.5 text-xs text-slate-400">
                  PID {worker.main_pid ?? 0} · restarts {worker.restart_count ?? 0}
                </p>
              </div>
              <span className={`status-pill ${workerStatusStyle(worker.status)}`}>
                {worker.status}
              </span>
            </div>
          ))}
        </div>
      </article>

      <div className="grid gap-6 xl:grid-cols-2">
        <article className="glass-panel p-6">
          <div className="mb-5 flex items-start justify-between gap-4">
            <div>
              <p className="eyebrow">Risk guard</p>
              <h3 className="mt-1 text-lg font-semibold text-white">
                Colony limits
              </h3>
            </div>
            <span className="status-pill border-emerald-300/20 bg-emerald-400/10 text-emerald-200">
              Enforced
            </span>
          </div>

          {risk.available ? (
            <div className="space-y-6">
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

        <article className="glass-panel p-6">
          <div className="mb-5">
            <p className="eyebrow">Pipeline freshness</p>
            <h3 className="mt-1 text-lg font-semibold text-white">
              Persisted activity
            </h3>
          </div>
          <div className="space-y-3">
            {Object.entries(monitoring.freshness).map(
              ([name, item]) => (
                <div key={name} className="environment-row">
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium capitalize text-white">
                      {name.replaceAll("_", " ")}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-400">
                      {freshnessLabel(item.age_seconds)}
                    </p>
                  </div>
                  <span className={`status-pill ${freshnessStyle(item.status)}`}>
                    {item.status}
                  </span>
                </div>
              ),
            )}
          </div>
        </article>
      </div>

      <article className="glass-panel p-6">
        <div className="mb-5">
          <p className="eyebrow">AI kill switches</p>
          <h3 className="mt-1 text-lg font-semibold text-white">
            Provider-role controls
          </h3>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {Object.entries(monitoring.ai_kill_switches ?? {}).map(
            ([name, enabled]) => (
              <div key={name} className="environment-row">
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-white">
                    {switchLabel(name)}
                  </p>
                  <p className="mt-0.5 text-xs text-slate-400">
                    Environment kill switch
                  </p>
                </div>
                <span
                  className={
                    "status-pill "
                    + (
                      enabled
                        ? "border-emerald-300/20 bg-emerald-400/10 text-emerald-200"
                        : "border-rose-300/20 bg-rose-400/10 text-rose-200"
                    )
                  }
                >
                  {enabled ? "Enabled" : "Disabled"}
                </span>
              </div>
            ),
          )}
        </div>
      </article>

      <article className="glass-panel p-6">
        <div className="mb-5">
          <p className="eyebrow">AI runtime</p>
          <h3 className="mt-1 text-lg font-semibold text-white">
            Latest agent outputs
          </h3>
        </div>
        <div className="grid gap-4 md:grid-cols-3">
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

      <article className="glass-panel overflow-hidden p-6">
        <div className="mb-5">
          <p className="eyebrow">AI shadow evaluation</p>
          <h3 className="mt-1 text-lg font-semibold text-white">
            Accuracy versus naive baseline
          </h3>
          <p className="mt-2 text-sm text-slate-400">
            Positive edge means the model beat the best constant baseline on the
            same evaluated sample. Kimi rows are retained as historical Macro
            comparison.
          </p>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full min-w-[850px] text-left text-sm">
            <thead className="text-[11px] uppercase tracking-[0.12em] text-slate-400">
              <tr>
                <th className="pb-3 pr-4 font-medium">Agent</th>
                <th className="pb-3 pr-4 font-medium">Horizon</th>
                <th className="pb-3 pr-4 font-medium">Samples</th>
                <th className="pb-3 pr-4 font-medium">Coverage</th>
                <th className="pb-3 pr-4 font-medium">Accuracy</th>
                <th className="pb-3 pr-4 font-medium">Baseline</th>
                <th className="pb-3 font-medium">Edge</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.06]">
              {shadowRows.map((row) => {
                const hasEdge =
                  row.edge_vs_best_naive_pp !== null
                  && row.edge_vs_best_naive_pp !== undefined;
                const edge = hasEdge
                  ? Number(row.edge_vs_best_naive_pp)
                  : 0;
                return (
                  <tr
                    key={`${row.role}-${row.provider}-${row.model}-${row.horizon_minutes}`}
                  >
                    <td className="py-3 pr-4">
                      <p className="font-medium text-white">
                        {roleLabel(row.role)}
                      </p>
                      <p className="text-xs text-slate-400">
                        {row.provider} · {row.model}
                        {row.provider === "kimi" ? " · historical" : ""}
                      </p>
                    </td>
                    <td className="py-3 pr-4 text-slate-300">
                      {horizonLabel(row.horizon_minutes)}
                    </td>
                    <td className="py-3 pr-4 text-slate-300">
                      {row.samples}
                    </td>
                    <td className="py-3 pr-4 text-slate-300">
                      {ratioPct(row.scoring_coverage)}
                    </td>
                    <td className="py-3 pr-4 text-white">
                      {ratioPct(row.accuracy)}
                    </td>
                    <td className="py-3 pr-4 text-slate-300">
                      {ratioPct(row.best_naive_accuracy)}
                      <span className="ml-1 text-xs text-slate-500">
                        {row.best_naive_strategy?.replaceAll("_", " ")}
                      </span>
                    </td>
                    <td
                      className={
                        "py-3 font-semibold "
                        + (
                          hasEdge && edge > 0
                            ? "text-emerald-200"
                            : hasEdge && edge < 0
                              ? "text-rose-200"
                              : "text-slate-300"
                        )
                      }
                    >
                      {hasEdge ? (
                        <>
                          {edge > 0 ? "+" : ""}
                          {pct(edge)}
                        </>
                      ) : "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {shadowRows.length === 0 && (
          <p className="mt-4 text-sm text-slate-400">
            No shadow labels are available yet.
          </p>
        )}
      </article>
    </section>
  );
}
