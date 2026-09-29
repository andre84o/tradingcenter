import { redirect } from "next/navigation";

import { logout } from "@/app/actions";
import { createClient } from "@/lib/supabase/server";
import { DashboardViewShell } from "./dashboard-view-shell";
import { ResearchLearningSection } from "./research-learning-section";
import { AgentsSection } from "./agents-section";
import {
  PaperMonitoringSection,
  type PaperMonitoring,
} from "./paper-monitoring-section";

const modules = [
  {
    name: "Market Data",
    description: "Kraken prices, order book and multi-timeframe candles",
    status: "Ready",
    code: "MD",
  },
  {
    name: "AI Intelligence",
    description: "DeepSeek Quant with separate Claude Macro and Critic agents",
    status: "Ready",
    code: "AI",
  },
  {
    name: "Quant Engine",
    description: "1m, 5m, 15m and 60m deterministic indicators",
    status: "Ready",
    code: "QE",
  },
  {
    name: "Paper Trading",
    description: "Autonomous colony with simulated capital",
    status: "Ready",
    code: "PT",
  },
  {
    name: "Risk Guard",
    description: "Sizing, stops, drawdown and lifecycle protection",
    status: "Ready",
    code: "RG",
  },
  {
    name: "Research Learning",
    description: "Video-to-hypothesis learning with deterministic validation",
    status: "Building",
    code: "RL",
  },
  {
    name: "Live Execution",
    description: "Real-capital order execution",
    status: "Locked",
    code: "LE",
  },
] as const;

type ModuleStatus = (typeof modules)[number]["status"];

const statusStyles: Record<ModuleStatus, string> = {
  Ready: "border-emerald-300/20 bg-emerald-400/10 text-emerald-200",
  Building: "border-cyan-300/20 bg-cyan-400/10 text-cyan-100",
  Locked: "border-violet-300/20 bg-violet-400/10 text-violet-200",
};

type Overview = {
  summary: {
    active_agents: number;
    dead_agents: number;
    generations: number;
    total_net_equity_usd: string;
    total_ai_cost_usd: string;
    open_positions: number;
    reproductions: number;
  };
  agents: Array<{
    id: string;
    parent_id: string | null;
    generation: number;
    lineage: string;
    net_equity_usd: string;
    birth_capital_usd: string;
    status: string;
    trading_style: string;
    reproduction_count: number;
    cumulative_ai_cost_usd: string;
  }>;
  recent_decisions: Array<{
    id: string;
    agent_name: string;
    symbol: string;
    action: string;
    confidence: string | null;
    strategy_score: string | null;
    created_at: string;
  }>;
  latest_intelligence: {
    id: string;
    status: string;
    total_ai_cost_usd: string;
    completed_at: string | null;
  } | null;
  latest_quant: Array<{
    symbol: string;
    interval_minutes: number;
    close_price: string;
    rsi_14: string;
    score: string;
    bias: string;
    calculated_at: string;
  }>;
  recent_backtests: Array<{
    id: string;
    lineage: string;
    symbol: string;
    interval_minutes: number;
    return_pct: string;
    max_drawdown_pct: string;
    trade_count: number;
    created_at: string;
  }>;
  monitoring?: PaperMonitoring;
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

function pct(value: string | number | null | undefined, digits = 2) {
  const parsed = Number(value ?? 0);
  return `${Number.isFinite(parsed) ? parsed.toFixed(digits) : "0.00"}%`;
}

function timeframeLabel(intervalMinutes: number) {
  if (intervalMinutes === 1440) return "1d";
  if (intervalMinutes === 240) return "4h";
  if (intervalMinutes === 60) return "1h";
  return `${intervalMinutes}m`;
}

const VALID_VIEWS = ["overview", "research", "agents"] as const;
type DashboardView = (typeof VALID_VIEWS)[number];

export default async function DashboardPage({
  searchParams,
}: {
  searchParams: Promise<{ view?: string }>;
}) {
  const { view } = await searchParams;
  const initialView: DashboardView = VALID_VIEWS.includes(view as DashboardView)
    ? (view as DashboardView)
    : "overview";
  const supabase = await createClient();
  const { data: claimsData } = await supabase.auth.getClaims();

  if (!claimsData?.claims?.sub) {
    redirect("/");
  }

  const {
    data: { session },
  } = await supabase.auth.getSession();

  let overview: Overview | null = null;
  const apiUrl = process.env.TRADING_API_URL?.replace(/\/$/, "");

  if (apiUrl && session?.access_token) {
    try {
      const response = await fetch(`${apiUrl}/v1/dashboard/overview`, {
        headers: {
          Authorization: `Bearer ${session.access_token}`,
        },
        cache: "no-store",
      });
      if (response.ok) {
        overview = (await response.json()) as Overview;
      }
    } catch {
      overview = null;
    }
  }

  const summary = overview?.summary ?? {
    active_agents: 0,
    dead_agents: 0,
    generations: 0,
    total_net_equity_usd: "0",
    total_ai_cost_usd: "0",
    open_positions: 0,
    reproductions: 0,
  };

  return (
    <main className="relative min-h-screen overflow-hidden">
      <div className="market-backdrop" aria-hidden="true" />
      <div className="ambient-orb ambient-orb-cyan ambient-orb-dashboard-cyan" />
      <div className="ambient-orb ambient-orb-violet ambient-orb-dashboard-violet" />

      <div className="relative z-10 mx-auto max-w-7xl px-5 py-6 sm:px-2 sm:py-8">
        <DashboardViewShell
          initialView={initialView}
          research={<ResearchLearningSection apiUrl={apiUrl ?? ""} />}
          agents={<AgentsSection />}
          headerLeft={
            <>
              <div className="brand-mark brand-mark-small shrink-0" aria-hidden="true">
                <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none">
                  <path d="M3 14.5 7.2 10l3.1 3 5.2-7 5.5 4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                  <path d="M18 6h3v3" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              </div>
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold tracking-tight text-white">TradingCenter</p>
                <p className="hidden text-[11px] text-slate-300 sm:block">Autonomous Trading Colony</p>
              </div>
            </>
          }
          headerRight={
            <>
              <span className="status-pill status-pill-paper">
                <span className="status-dot status-dot-amber" />
                Paper mode
              </span>
              <form action={logout}>
                <button type="submit" className="secondary-button">Sign out</button>
              </form>
            </>
          }
        >
        <section className="glass-panel glass-panel-strong hero-glass relative overflow-hidden p-6 sm:p-8 lg:p-10">
          <div className="glass-highlight" />
          <div className="hero-market-glow" aria-hidden="true" />
          <div className="hero-light-streak" aria-hidden="true" />
          <div className="grid items-end gap-8 lg:grid-cols-[1fr_340px]">
            <div>
              <div className="mb-5 flex flex-wrap items-center gap-2">
                <span className="status-pill border-cyan-300/20 bg-cyan-400/10 text-cyan-100">
                  Autonomous paper colony
                </span>
                <span className="status-pill border-white/10 bg-white/[0.04] text-slate-300">
                  {summary.generations} generations
                </span>
              </div>
              <h1 className="max-w-3xl text-4xl font-semibold tracking-[-0.035em] text-white sm:text-5xl lg:text-6xl">
                Command the colony.
                <span className="block bg-gradient-to-r from-cyan-200 via-sky-300 to-violet-300 bg-clip-text text-transparent">
                  Measure what survives.
                </span>
              </h1>
              <p className="mt-5 max-w-2xl text-sm leading-7 text-slate-400 sm:text-base">
                Live market intelligence, multi-timeframe quant, autonomous agents,
                deterministic risk controls and cost-aware evolution.
              </p>
            </div>

            <div className="glass-card safety-glass p-5">
              <div className="mini-glass-glow" aria-hidden="true" />
              <div className="mb-5 flex items-center justify-between">
                <p className="text-xs font-semibold uppercase tracking-[0.18em] text-slate-300">
                  Runtime
                </p>
                <span className="status-pill border-emerald-300/20 bg-emerald-400/10 text-emerald-200">
                  Active
                </span>
              </div>
              <div className="space-y-3">
                <div className="detail-row">
                  <span>Risk guard</span>
                  <strong>Active</strong>
                </div>
                <div className="detail-row">
                  <span>Intelligence</span>
                  <strong>{overview?.latest_intelligence?.status ?? "Unknown"}</strong>
                </div>
                <div className="detail-row">
                  <span>Live execution</span>
                  <strong className="text-violet-200">Locked</strong>
                </div>
              </div>
            </div>
          </div>
        </section>

        <section className="mt-6 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <div className="metric-card">
            <p className="metric-label">Active agents</p>
            <div className="mt-3 flex items-end justify-between gap-3">
              <p className="metric-value">{summary.active_agents}</p>
              <span className="metric-tag">{summary.reproductions} births</span>
            </div>
          </div>
          <div className="metric-card">
            <p className="metric-label">Colony net equity</p>
            <div className="mt-3 flex items-end justify-between gap-3">
              <p className="metric-value">{money(summary.total_net_equity_usd)}</p>
              <span className="metric-tag">Paper</span>
            </div>
          </div>
          <div className="metric-card">
            <p className="metric-label">AI cost allocated</p>
            <div className="mt-3 flex items-end justify-between gap-3">
              <p className="metric-value">{money(summary.total_ai_cost_usd)}</p>
              <span className="metric-tag">Lifetime</span>
            </div>
          </div>
          <div className="metric-card">
            <p className="metric-label">Open positions</p>
            <div className="mt-3 flex items-end justify-between gap-3">
              <p className="metric-value">{summary.open_positions}</p>
              <span className="metric-tag">{summary.dead_agents} dead</span>
            </div>
          </div>
        </section>

        <PaperMonitoringSection monitoring={overview?.monitoring} />

        <section className="mt-6">
          <div className="mb-4 flex items-end justify-between gap-4 px-1">
            <div>
              <p className="eyebrow">Colony state</p>
              <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
                Agents
              </h2>
            </div>
            <p className="hidden text-xs text-slate-300 sm:block">
              Live PAPER state
            </p>
          </div>

          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {(overview?.agents ?? []).map((agent) => {
              const returnPct =
                ((Number(agent.net_equity_usd) / Number(agent.birth_capital_usd)) - 1) * 100;
              return (
                <article key={agent.id} className="glass-card p-5">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <p className="text-base font-semibold text-white">{agent.lineage}</p>
                      <p className="mt-1 text-xs text-slate-300">
                        Generation {agent.generation} · {agent.trading_style}
                      </p>
                    </div>
                    <span className="status-pill border-cyan-300/15 bg-cyan-400/[0.08] text-cyan-100">
                      {agent.status}
                    </span>
                  </div>
                  <div className="mt-5 grid grid-cols-2 gap-3 text-sm">
                    <div>
                      <p className="text-xs text-slate-300">Net equity</p>
                      <p className="mt-1 font-medium text-white">{money(agent.net_equity_usd)}</p>
                    </div>
                    <div>
                      <p className="text-xs text-slate-300">Return</p>
                      <p className="mt-1 font-medium text-white">{pct(returnPct)}</p>
                    </div>
                    <div>
                      <p className="text-xs text-slate-300">AI cost</p>
                      <p className="mt-1 font-medium text-white">{money(agent.cumulative_ai_cost_usd)}</p>
                    </div>
                    <div>
                      <p className="text-xs text-slate-300">Children</p>
                      <p className="mt-1 font-medium text-white">{agent.reproduction_count}</p>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>

          {!overview && (
            <div className="glass-card mt-4 p-5 text-sm text-slate-400">
              Backend data is temporarily unavailable.
            </div>
          )}
        </section>

        <section className="mt-6 grid gap-6 xl:grid-cols-[0.9fr_1.1fr]">
          <div className="glass-panel p-6">
            <div className="mb-5">
              <p className="eyebrow">Multi-timeframe quant</p>
              <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
                Latest market state
              </h2>
            </div>
            <div className="space-y-2">
              {(overview?.latest_quant ?? []).slice(0, 12).map((row) => (
                <div key={`${row.symbol}-${row.interval_minutes}`} className="environment-row">
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-white">
                      {row.symbol} · {timeframeLabel(row.interval_minutes)}
                    </p>
                    <p className="mt-0.5 text-xs text-slate-300">
                      RSI {Number(row.rsi_14).toFixed(1)} · score {Number(row.score).toFixed(3)}
                    </p>
                  </div>
                  <span className="text-xs font-medium text-cyan-200">
                    {row.bias}
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="glass-panel overflow-hidden p-6">
            <div className="mb-5">
              <p className="eyebrow">Agent decisions</p>
              <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
                Latest signals
              </h2>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[620px] text-left text-sm">
                <thead className="text-[11px] uppercase tracking-[0.12em] text-slate-300">
                  <tr>
                    <th className="pb-3 pr-4 font-medium">Agent</th>
                    <th className="pb-3 pr-4 font-medium">Market</th>
                    <th className="pb-3 pr-4 font-medium">Action</th>
                    <th className="pb-3 pr-4 font-medium">Score</th>
                    <th className="pb-3 font-medium">Confidence</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06]">
                  {(overview?.recent_decisions ?? []).slice(0, 10).map((decision) => (
                    <tr key={decision.id}>
                      <td className="py-3 pr-4 text-slate-300">{decision.agent_name}</td>
                      <td className="py-3 pr-4 text-white">{decision.symbol}</td>
                      <td className="py-3 pr-4 uppercase text-cyan-200">{decision.action}</td>
                      <td className="py-3 pr-4 text-slate-400">
                        {Number(decision.strategy_score ?? 0).toFixed(3)}
                      </td>
                      <td className="py-3 text-slate-400">
                        {pct(Number(decision.confidence ?? 0) * 100, 0)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>

        {(overview?.recent_backtests?.length ?? 0) > 0 && (
          <section className="mt-6 glass-panel p-6">
            <div className="mb-5">
              <p className="eyebrow">Historical simulation</p>
              <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
                Recent backtests
              </h2>
            </div>
            <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
              {overview!.recent_backtests.map((run) => (
                <article key={run.id} className="glass-card p-4">
                  <p className="text-sm font-medium text-white">{run.lineage}</p>
                  <p className="mt-1 text-xs text-slate-300">
                    {run.symbol} · {run.interval_minutes}m · {run.trade_count} trades
                  </p>
                  <div className="mt-4 flex items-end justify-between gap-4">
                    <div>
                      <p className="text-xs text-slate-300">Return</p>
                      <p className="mt-1 text-lg font-semibold text-white">{pct(run.return_pct)}</p>
                    </div>
                    <div className="text-right">
                      <p className="text-xs text-slate-300">Max DD</p>
                      <p className="mt-1 text-sm font-medium text-slate-300">{pct(run.max_drawdown_pct)}</p>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          </section>
        )}

        <section className="mt-6">
          <div className="mb-4 flex items-end justify-between gap-4 px-1">
            <div>
              <p className="eyebrow">System architecture</p>
              <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
                Core modules
              </h2>
            </div>
            <p className="hidden text-xs text-slate-300 sm:block">{modules.length} modules</p>
          </div>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {modules.map((module, index) => (
              <article key={module.name} className="glass-card group p-5">
                <div className="mb-8 flex items-start justify-between gap-4">
                  <span className="module-code">{module.code}</span>
                  <span className={"status-pill " + statusStyles[module.status]}>
                    {module.status}
                  </span>
                </div>
                <p className="text-lg font-semibold tracking-tight text-white">{module.name}</p>
                <p className="mt-2 min-h-10 text-sm leading-5 text-slate-300">{module.description}</p>
                <div className="mt-5 h-px bg-gradient-to-r from-white/10 via-white/[0.04] to-transparent" />
                <div className="mt-4 flex items-center justify-between text-[11px] uppercase tracking-[0.14em] text-slate-400">
                  <span>Module 0{index + 1}</span>
                  <span className="transition group-hover:text-cyan-300">System</span>
                </div>
              </article>
            ))}
          </div>
        </section>

        <section className="mt-6 grid gap-6 lg:grid-cols-[1.2fr_0.8fr]">
          <div className="glass-panel p-6">
            <div className="mb-6">
              <p className="eyebrow">Lifecycle controls</p>
              <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
                Evolution policy
              </h2>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="metric-card">
                <p className="metric-label">Death threshold</p>
                <div className="mt-3 flex items-end justify-between gap-3">
                  <p className="metric-value">50%</p>
                  <span className="metric-tag">Net equity</span>
                </div>
              </div>
              <div className="metric-card">
                <p className="metric-label">Clone threshold</p>
                <div className="mt-3 flex items-end justify-between gap-3">
                  <p className="metric-value">300%</p>
                  <span className="metric-tag">5% mutation</span>
                </div>
              </div>
              <div className="metric-card">
                <p className="metric-label">Day max hold</p>
                <div className="mt-3 flex items-end justify-between gap-3">
                  <p className="metric-value">18h</p>
                  <span className="metric-tag">Position</span>
                </div>
              </div>
              <div className="metric-card">
                <p className="metric-label">Swing max hold</p>
                <div className="mt-3 flex items-end justify-between gap-3">
                  <p className="metric-value">72h</p>
                  <span className="metric-tag">Position</span>
                </div>
              </div>
            </div>
          </div>

          <div className="glass-panel p-6">
            <div className="mb-6">
              <p className="eyebrow">Execution gates</p>
              <h2 className="mt-1 text-xl font-semibold tracking-tight text-white">
                Environments
              </h2>
            </div>
            <div className="space-y-3">
              <article className="environment-row border-cyan-300/10 bg-cyan-300/[0.04]">
                <span className="environment-icon border-cyan-300/15 bg-cyan-300/10 text-cyan-200">B</span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-white">Backtest</p>
                  <p className="mt-0.5 text-xs text-slate-300">Historical quant replay</p>
                </div>
                <span className="text-[11px] font-medium text-cyan-200">Ready</span>
              </article>
              <article className="environment-row border-amber-300/15 bg-amber-300/[0.05]">
                <span className="environment-icon border-amber-300/20 bg-amber-300/10 text-amber-200">P</span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-white">Paper</p>
                  <p className="mt-0.5 text-xs text-slate-300">Live signals, simulated money</p>
                </div>
                <span className="flex items-center gap-1.5 text-[11px] font-medium text-amber-200">
                  <span className="status-dot status-dot-amber" />
                  Active
                </span>
              </article>
              <article className="environment-row border-violet-300/10 bg-violet-300/[0.04]">
                <span className="environment-icon border-violet-300/15 bg-violet-300/10 text-violet-200">L</span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-white">Live</p>
                  <p className="mt-0.5 text-xs text-slate-300">Real-capital execution</p>
                </div>
                <span className="text-[11px] font-medium text-violet-300">Locked</span>
              </article>
            </div>
          </div>
        </section>
        </DashboardViewShell>
      </div>
    </main>
  );
}
