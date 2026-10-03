import { redirect } from "next/navigation";

import { logout } from "@/app/actions";
import { createClient } from "@/lib/supabase/server";
import { DashboardViewShell } from "./dashboard-view-shell";
import { ResearchSection } from "./research-section";
import { AgentsSection } from "./agents-section";
import {
  PaperMonitoringSection,
  type PaperMonitoring,
} from "./paper-monitoring-section";
import { SystemSidebar } from "./system-sidebar";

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
              const statusDot =
                agent.status === "active"  ? "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]" :
                agent.status === "dead"    ? "bg-rose-500 shadow-[0_0_5px_2px_rgba(244,63,94,0.4)]" :
                                             "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.4)]";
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

        <section className="mt-4 grid gap-4 xl:grid-cols-[0.9fr_1.1fr] 3xl:grid-cols-[1fr_1fr]">
          <div className="glass-panel p-4">
            <div className="mb-3">
              <p className="eyebrow">Multi-timeframe quant</p>
              <h2 className="mt-0.5 text-base font-semibold text-white">Latest market state</h2>
            </div>
            <div className="max-h-[228px] space-y-2 overflow-y-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
              {(overview?.latest_quant ?? []).map((row) => (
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

          <div className="glass-panel overflow-hidden p-4">
            <div className="mb-3">
              <p className="eyebrow">Agent decisions</p>
              <h2 className="mt-0.5 text-base font-semibold text-white">Latest signals</h2>
            </div>
            <div className="max-h-[268px] overflow-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
              <table className="w-full min-w-[620px] text-left text-sm">
                <thead className="sticky top-0 text-[11px] uppercase tracking-[0.12em] text-slate-300">
                  <tr>
                    <th className="pb-3 pr-4 font-medium">Agent</th>
                    <th className="pb-3 pr-4 font-medium">Market</th>
                    <th className="pb-3 pr-4 font-medium">Action</th>
                    <th className="pb-3 pr-4 font-medium">Score</th>
                    <th className="pb-3 font-medium">Confidence</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/[0.06]">
                  {(overview?.recent_decisions ?? []).map((decision) => (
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


        <section className="mt-4">
          <div className="glass-panel p-4">
            <div className="mb-3">
              <p className="eyebrow">Lifecycle controls</p>
              <h2 className="mt-0.5 text-base font-semibold text-white">Evolution policy</h2>
            </div>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[
                { label: "Death threshold", value: "50%", tag: "Net equity" },
                { label: "Clone threshold", value: "300%", tag: "5% mutation" },
                { label: "Day max hold", value: "18h", tag: "Position" },
                { label: "Swing max hold", value: "72h", tag: "Position" },
              ].map((stat) => (
                <div key={stat.label} className="rounded-xl border border-white/[0.07] bg-white/[0.025] p-3">
                  <p className="text-[11px] text-slate-300">{stat.label}</p>
                  <p className="mt-1.5 text-xl font-semibold text-white">{stat.value}</p>
                  <p className="mt-0.5 text-[11px] text-slate-300">{stat.tag}</p>
                </div>
              ))}
            </div>
          </div>
        </section>
        </DashboardViewShell>
      </div>
    </main>
  );
}
