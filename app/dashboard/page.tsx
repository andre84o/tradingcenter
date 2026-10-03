import { redirect } from "next/navigation";

import { logout } from "@/app/actions";
import { createClient } from "@/lib/supabase/server";
import { DashboardViewShell } from "./dashboard-view-shell";
import { ResearchSection } from "./research-section";
import { AgentsSection } from "./agents-section";
import { providerDotClass } from "./provider-colors";
import {
  PaperMonitoringSection,
  type PaperMonitoring,
} from "./paper-monitoring-section";
import { SystemSidebar } from "./system-sidebar";
import { QuantCard } from "./quant-card";
import { DecisionsCard } from "./decisions-card";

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
    provider?: string | null;
    model?: string | null;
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
    provider?: string | null;
    model?: string | null;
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
  evolution_policy?: {
    death_threshold_pct: number;
    clone_threshold_pct: number;
    mutation_rate_pct: number;
    day_max_hold_minutes: number;
    swing_max_hold_minutes: number;
  };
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

function durationFromMinutes(value: number | null | undefined) {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return value % 60 === 0 ? `${value / 60}h` : `${value}m`;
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

      <div className="relative z-10 mx-auto max-w-7xl px-4 py-5 sm:px-6 sm:py-6 md:px-8 md:py-8 2xl:max-w-[1600px] 3xl:max-w-[2000px]">
        <DashboardViewShell
          initialView={initialView}
          research={<ResearchSection apiUrl={apiUrl ?? ""} />}
          agents={<AgentsSection />}
          sidebar={
            <SystemSidebar
              monitoring={overview?.monitoring}
              intelligenceStatus={overview?.latest_intelligence?.status}
              generations={summary.generations}
              modules={modules}
            />
          }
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
<section className="mt-4">
          <div className="glass-panel px-4 py-3">
            <div className="flex items-center gap-4">
              <div className="flex shrink-0 items-center gap-3">
                <p className="eyebrow">Evolution policy</p>
                <span className="h-2 w-2 rounded-full bg-emerald-400 shadow-[0_0_6px_3px_rgba(52,211,153,0.5)]" />
              </div>
              <div className="flex flex-1 justify-center">
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  {[
                    {
                      label: "Death threshold",
                      value: overview?.evolution_policy
                        ? pct(overview.evolution_policy.death_threshold_pct, 0)
                        : "—",
                      tag: "Net equity",
                    },
                    {
                      label: "Clone threshold",
                      value: overview?.evolution_policy
                        ? pct(overview.evolution_policy.clone_threshold_pct, 0)
                        : "—",
                      tag: overview?.evolution_policy
                        ? `${pct(overview.evolution_policy.mutation_rate_pct, 0)} mutation`
                        : "Mutation",
                    },
                    {
                      label: "Day max hold",
                      value: durationFromMinutes(
                        overview?.evolution_policy?.day_max_hold_minutes,
                      ),
                      tag: "Position",
                    },
                    {
                      label: "Swing max hold",
                      value: durationFromMinutes(
                        overview?.evolution_policy?.swing_max_hold_minutes,
                      ),
                      tag: "Position",
                    },
                  ].map((stat) => (
                    <div key={stat.label} className="group flex items-center gap-3 rounded-2xl border border-white/[0.07] bg-white/[0.025] px-3 py-2 transition-colors hover:border-white/[0.13] hover:bg-white/[0.045]">
                      <div className="min-w-0">
                        <p className="text-[10px] text-slate-400 truncate">{stat.label}</p>
                        <div className="flex items-baseline gap-1.5">
                          <p className="text-sm font-semibold text-white">{stat.value}</p>
                          <p className="text-[10px] text-slate-300">{stat.tag}</p>
                        </div>
                      </div>
                      <span className="ml-auto flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded-md border border-transparent text-slate-600 opacity-0 transition-all group-hover:border-white/[0.09] group-hover:text-slate-400 group-hover:opacity-100">
                        <svg viewBox="0 0 12 12" className="h-2.5 w-2.5" fill="none">
                          <path d="M7.5 2.5 9.5 4.5l-6 6H1.5v-2l6-6Zm1-1 1 1a.7.7 0 0 1 0 1l-1-1a.7.7 0 0 1 0-1Z" fill="currentColor"/>
                        </svg>
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </section>

        <section className="mt-4">
          <div className="glass-panel overflow-hidden">
            <div className="grid grid-cols-2 divide-x divide-white/[0.06] sm:grid-cols-4">
              <div className="px-5 py-3">
                <p className="text-[11px] text-slate-300">Active agents</p>
                <div className="mt-1 flex items-baseline gap-2">
                  <p className="text-2xl font-semibold text-white">{summary.active_agents}</p>
                  <span className="text-[11px] text-slate-300">{summary.reproductions} births</span>
                </div>
              </div>
              <div className="px-5 py-3">
                <p className="text-[11px] text-slate-300">Colony net equity</p>
                <div className="mt-1 flex items-baseline gap-2">
                  <p className="text-2xl font-semibold text-white">{money(summary.total_net_equity_usd)}</p>
                  <span className="text-[11px] text-slate-300">Paper</span>
                </div>
              </div>
              <div className="px-5 py-3">
                <p className="text-[11px] text-slate-300">AI cost allocated</p>
                <div className="mt-1 flex items-baseline gap-2">
                  <p className="text-2xl font-semibold text-white">{money(summary.total_ai_cost_usd)}</p>
                  <span className="text-[11px] text-slate-300">Lifetime</span>
                </div>
              </div>
              <div className="px-5 py-3">
                <p className="text-[11px] text-slate-300">Open positions</p>
                <div className="mt-1 flex items-baseline gap-2">
                  <p className="text-2xl font-semibold text-white">{summary.open_positions}</p>
                  <span className="text-[11px] text-slate-300">{summary.dead_agents} dead</span>
                </div>
              </div>
            </div>
            <div className="grid grid-cols-2 divide-x divide-white/[0.06] border-t border-white/[0.06] sm:grid-cols-4">
              <div className="px-5 py-3">
                <p className="text-[11px] text-slate-300">Today&apos;s PnL</p>
                <div className="mt-1 flex items-baseline gap-2">
                  <p className="text-2xl font-semibold text-white">{overview?.monitoring?.risk.available ? money(overview.monitoring.risk.daily_pnl_usd) : "—"}</p>
                  <span className="text-[11px] text-slate-300">{(Number(overview?.monitoring?.risk.daily_pnl_usd ?? 0)) >= 0 ? "above" : "below"}</span>
                </div>
              </div>
              <div className="px-5 py-3">
                <p className="text-[11px] text-slate-300">Colony exposure</p>
                <div className="mt-1 flex items-baseline gap-2">
                  <p className="text-2xl font-semibold text-white">{overview?.monitoring?.risk.available ? money(overview.monitoring.risk.total_exposure_usd) : "—"}</p>
                  <span className="text-[11px] text-slate-300">{overview?.monitoring?.risk.available ? pct(overview.monitoring.risk.exposure_pct) : ""}</span>
                </div>
              </div>
              <div className="px-5 py-3">
                <p className="text-[11px] text-slate-300">AI spend · 1h</p>
                <div className="mt-1 flex items-baseline gap-2">
                  <p className="text-2xl font-semibold text-white">{overview?.monitoring?.ai_budget.available ? money(overview.monitoring.ai_budget.hourly_spend_usd) : "—"}</p>
                  <span className="text-[11px] text-slate-300">/ {money(overview?.monitoring?.ai_budget.hourly_limit_usd)}</span>
                </div>
              </div>
              <div className="px-5 py-3">
                <p className="text-[11px] text-slate-300">AI spend · today</p>
                <div className="mt-1 flex items-baseline gap-2">
                  <p className="text-2xl font-semibold text-white">{overview?.monitoring?.ai_budget.available ? money(overview.monitoring.ai_budget.daily_spend_usd) : "—"}</p>
                  <span className="text-[11px] text-slate-300">/ {money(overview?.monitoring?.ai_budget.daily_limit_usd)}</span>
                </div>
              </div>
            </div>
          </div>
        </section>

        <PaperMonitoringSection monitoring={overview?.monitoring} />

        <section className="mt-4">
          <article className="glass-panel p-4">
            <div className="mb-3 flex items-center justify-between">
              <div>
                <p className="eyebrow">Colony state</p>
                <h3 className="mt-0.5 text-base font-semibold text-white">Agents</h3>
              </div>
              <p className="text-xs text-slate-400">Live PAPER state</p>
            </div>

          <div className="flex gap-3 overflow-x-auto pb-1 [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
            {(overview?.agents ?? []).map((agent) => {
              const ret = ((Number(agent.net_equity_usd) / Number(agent.birth_capital_usd)) - 1) * 100;
              const statusDot = agent.provider
                ? providerDotClass(agent.provider, agent.lineage)
                : agent.status === "active"  ? "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]"
                : agent.status === "dead"    ? "bg-rose-500 shadow-[0_0_5px_2px_rgba(244,63,94,0.4)]"
                :                              "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.4)]";
              return (
                <div
                  key={agent.id}
                  className="flex w-28 shrink-0 flex-col gap-2 rounded-[1.35rem] border border-white/[0.09] bg-white/[0.05] p-3 shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]"
                >
                  <div className="flex items-center justify-between">
                    <span className={`h-1.5 w-1.5 rounded-full ${statusDot}`} />
                    <span className="text-[9px] font-mono text-slate-400">G{agent.generation}</span>
                  </div>
                  <div>
                    <p className="text-[10px] font-semibold text-white truncate">{agent.lineage}</p>
                    <p className={`text-xs font-semibold tabular-nums ${ret >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{pct(ret)}</p>
                  </div>
                  <div className="grid grid-cols-2 gap-x-2 gap-y-2">
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-400">Equity</p>
                      <p className="text-[9px] font-medium text-slate-300 truncate">{money(agent.net_equity_usd)}</p>
                    </div>
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-400">AI cost</p>
                      <p className="text-[9px] font-medium text-slate-300 truncate">{money(agent.cumulative_ai_cost_usd)}</p>
                    </div>
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-400">Children</p>
                      <p className="text-[9px] font-medium text-slate-300">{agent.reproduction_count}</p>
                    </div>
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-400">Style</p>
                      <p className="text-[9px] font-medium text-slate-300 truncate capitalize">{agent.trading_style}</p>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {!overview && (
            <div className="mt-3 text-sm text-slate-400">
              Backend data is temporarily unavailable.
            </div>
          )}
          </article>
        </section>

        <QuantCard quantRows={overview?.latest_quant ?? []} />
        <DecisionsCard decisions={overview?.recent_decisions ?? []} />

        {(overview?.recent_backtests?.length ?? 0) > 0 && (
          <section className="mt-4 glass-panel p-4">
            <div className="mb-3">
              <p className="eyebrow">Historical simulation</p>
              <h2 className="mt-0.5 text-base font-semibold text-white">Recent backtests</h2>
            </div>
            <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
              {overview!.recent_backtests.map((run) => (
                <article key={run.id} className="glass-card p-3">
                  <div className="flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <p className="truncate text-sm font-medium text-white">{run.lineage}</p>
                      <p className="mt-0.5 text-xs text-slate-400">{run.symbol} · {run.interval_minutes}m · {run.trade_count} trades</p>
                    </div>
                    <div className="shrink-0 text-right">
                      <p className="text-sm font-semibold text-white">{pct(run.return_pct)}</p>
                      <p className="mt-0.5 text-xs text-slate-400">DD {pct(run.max_drawdown_pct)}</p>
                    </div>
                  </div>
                </article>
              ))}
            </div>
          </section>
        )}


        </DashboardViewShell>
      </div>
    </main>
  );
}
