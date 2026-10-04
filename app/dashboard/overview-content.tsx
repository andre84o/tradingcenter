"use client";

import { logout } from "@/app/actions";
import { useT } from "@/app/i18n/useT";
import { providerDotClass } from "./provider-colors";
import type { PaperMonitoring } from "./paper-monitoring-section";

type OverviewSummary = {
  active_agents: number;
  dead_agents: number;
  generations: number;
  total_net_equity_usd: string;
  total_ai_cost_usd: string;
  open_positions: number;
  reproductions: number;
};

type Agent = {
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
};

type EvolutionPolicy = {
  death_threshold_pct: number;
  clone_threshold_pct: number;
  mutation_rate_pct: number;
  day_max_hold_minutes: number;
  swing_max_hold_minutes: number;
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
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return value % 60 === 0 ? `${value / 60}h` : `${value}m`;
}

export function HeaderRight() {
  const t = useT();
  return (
    <>
      <span className="status-pill border-emerald-400/50 text-white" style={{ background: "rgba(34,197,94,0.35)" }}>
        <span className="h-2 w-2 rounded-full bg-emerald-400 shadow-[0_0_6px_3px_rgba(52,211,153,0.5)]" />
        {t.overview.paperMode}
      </span>
      <form action={logout}>
        <button type="submit" className="status-pill cursor-pointer transition-all hover:border-rose-400/40 hover:bg-rose-400/10 hover:text-rose-300 active:scale-95 active:bg-rose-400/20 active:text-rose-200 active:border-rose-400/60">{t.overview.signOut}</button>
      </form>
    </>
  );
}

export function HeaderLeft() {
  const t = useT();
  return (
    <>
      <div className="brand-mark brand-mark-small shrink-0" aria-hidden="true">
        <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none">
          <path d="M3 14.5 7.2 10l3.1 3 5.2-7 5.5 4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
          <path d="M18 6h3v3" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </div>
      <div className="min-w-0">
        <p className="truncate text-sm font-semibold tracking-tight text-white">TradingCenter</p>
        <p className="hidden text-[11px] text-slate-300 sm:block">{t.overview.subtitle}</p>
      </div>
    </>
  );
}

export function OverviewContent({
  summary,
  agents,
  evolutionPolicy,
  monitoring,
  hasOverview,
}: {
  summary: OverviewSummary;
  agents: Agent[];
  evolutionPolicy: EvolutionPolicy | undefined;
  monitoring: PaperMonitoring | null | undefined;
  hasOverview: boolean;
}) {
  const t = useT();

  const stats = [
    {
      label: t.overview.deathThreshold,
      value: evolutionPolicy ? pct(evolutionPolicy.death_threshold_pct, 0) : "—",
      tag: t.overview.netEquity,
    },
    {
      label: t.overview.cloneThreshold,
      value: evolutionPolicy ? pct(evolutionPolicy.clone_threshold_pct, 0) : "—",
      tag: evolutionPolicy ? `${pct(evolutionPolicy.mutation_rate_pct, 0)} ${t.overview.mutation}` : t.overview.mutation,
    },
    {
      label: t.overview.dayMaxHold,
      value: durationFromMinutes(evolutionPolicy?.day_max_hold_minutes),
      tag: t.overview.position,
    },
    {
      label: t.overview.swingMaxHold,
      value: durationFromMinutes(evolutionPolicy?.swing_max_hold_minutes),
      tag: t.overview.position,
    },
  ];

  return (
    <>
      {/* Evolution policy */}
      <section className="mt-4">
        <div className="glass-panel px-4 py-3">
          <div className="flex items-center gap-4">
            <div className="flex shrink-0 items-center gap-3">
              <p className="eyebrow">{t.overview.evolutionPolicy}</p>
              <span className="h-2 w-2 rounded-full bg-emerald-400 shadow-[0_0_6px_3px_rgba(52,211,153,0.5)]" />
            </div>
            <div className="flex flex-1 justify-center">
              <div className="grid grid-cols-2 gap-6 sm:grid-cols-4">
                {stats.map((stat) => (
                  <div key={stat.label} className="group flex items-center gap-3 rounded-2xl border border-white/[0.07] bg-white/[0.025] px-3 py-2 2xl:px-5 2xl:py-3 3xl:px-6 3xl:py-4 transition-colors hover:border-white/[0.13] hover:bg-white/[0.045]">
                    <div className="min-w-0">
                      <p className="text-[10px] 2xl:text-xs 3xl:text-sm text-slate-400 truncate">{stat.label}</p>
                      <div className="flex items-baseline gap-1.5">
                        <p className="text-sm 2xl:text-base 3xl:text-lg font-semibold text-white">{stat.value}</p>
                        <p className="text-[10px] 2xl:text-xs 3xl:text-sm text-slate-300">{stat.tag}</p>
                      </div>
                    </div>
                    <span className="ml-auto flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded-md border border-transparent text-slate-600 opacity-0 transition-all group-hover:border-white/[0.09] group-hover:text-slate-400 group-hover:opacity-100">
                      <svg viewBox="0 0 12 12" className="h-2.5 w-2.5" fill="none">
                        <path d="M7.5 2.5 9.5 4.5l-6 6H1.5v-2l6-6Zm1-1 1 1a.7.7 0 0 1 0 1l-1-1a.7.7 0 0 1 0-1Z" fill="currentColor" />
                      </svg>
                    </span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Colony stats */}
      <section className="mt-4">
        <div className="glass-panel overflow-hidden">
          <div className="grid grid-cols-2 divide-x divide-white/[0.06] sm:grid-cols-4">
            <div className="px-5 py-3">
              <p className="text-[11px] text-slate-300">{t.overview.activeAgents}</p>
              <div className="mt-1 flex items-baseline gap-2">
                <p className="text-2xl font-semibold text-white">{summary.active_agents}</p>
                <span className="text-[11px] text-slate-300">{summary.reproductions} {t.overview.births}</span>
              </div>
            </div>
            <div className="px-5 py-3">
              <p className="text-[11px] text-slate-300">{t.overview.colonyNetEquity}</p>
              <div className="mt-1 flex items-baseline gap-2">
                <p className="text-2xl font-semibold text-white">{money(summary.total_net_equity_usd)}</p>
                <span className="text-[11px] text-slate-300">{t.overview.paper}</span>
              </div>
            </div>
            <div className="px-5 py-3">
              <p className="text-[11px] text-slate-300">{t.overview.aiCostAllocated}</p>
              <div className="mt-1 flex items-baseline gap-2">
                <p className="text-2xl font-semibold text-white">{money(summary.total_ai_cost_usd)}</p>
                <span className="text-[11px] text-slate-300">{t.overview.lifetime}</span>
              </div>
            </div>
            <div className="px-5 py-3">
              <p className="text-[11px] text-slate-300">{t.overview.openPositions}</p>
              <div className="mt-1 flex items-baseline gap-2">
                <p className="text-2xl font-semibold text-white">{summary.open_positions}</p>
                <span className="text-[11px] text-slate-300">{summary.dead_agents} {t.overview.dead}</span>
              </div>
            </div>
          </div>
          <div className="grid grid-cols-2 divide-x divide-white/[0.06] border-t border-white/[0.06] sm:grid-cols-4">
            <div className="px-5 py-3">
              <p className="text-[11px] text-slate-300">{t.overview.todayPnl}</p>
              <div className="mt-1 flex items-baseline gap-2">
                <p className="text-2xl font-semibold text-white">{monitoring?.risk.available ? money(monitoring.risk.daily_pnl_usd) : "—"}</p>
                <span className="text-[11px] text-slate-300">{(Number(monitoring?.risk.daily_pnl_usd ?? 0)) >= 0 ? t.overview.above : t.overview.below}</span>
              </div>
            </div>
            <div className="px-5 py-3">
              <p className="text-[11px] text-slate-300">{t.overview.colonyExposure}</p>
              <div className="mt-1 flex items-baseline gap-2">
                <p className="text-2xl font-semibold text-white">{monitoring?.risk.available ? money(monitoring.risk.total_exposure_usd) : "—"}</p>
                <span className="text-[11px] text-slate-300">{monitoring?.risk.available ? pct(monitoring.risk.exposure_pct) : ""}</span>
              </div>
            </div>
            <div className="px-5 py-3">
              <p className="text-[11px] text-slate-300">{t.overview.aiSpend1h}</p>
              <div className="mt-1 flex items-baseline gap-2">
                <p className="text-2xl font-semibold text-white">{monitoring?.ai_budget.available ? money(monitoring.ai_budget.hourly_spend_usd) : "—"}</p>
                <span className="text-[11px] text-slate-300">/ {money(monitoring?.ai_budget.hourly_limit_usd)}</span>
              </div>
            </div>
            <div className="px-5 py-3">
              <p className="text-[11px] text-slate-300">{t.overview.aiSpendToday}</p>
              <div className="mt-1 flex items-baseline gap-2">
                <p className="text-2xl font-semibold text-white">{monitoring?.ai_budget.available ? money(monitoring.ai_budget.daily_spend_usd) : "—"}</p>
                <span className="text-[11px] text-slate-300">/ {money(monitoring?.ai_budget.daily_limit_usd)}</span>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Colony state — agent cards */}
      <section className="mt-4">
        <article className="glass-panel p-4">
          <div className="mb-3 flex items-center justify-between">
            <div>
              <p className="eyebrow">{t.overview.colonyState}</p>
              <h3 className="mt-0.5 text-base font-semibold text-white">{t.overview.agents}</h3>
            </div>
            <p className="text-xs text-slate-400">{t.overview.livePaperState}</p>
          </div>

          <div className="flex gap-3 overflow-x-auto pb-1 [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
            {agents.map((agent) => {
              const ret = ((Number(agent.net_equity_usd) / Number(agent.birth_capital_usd)) - 1) * 100;
              const statusDot = agent.provider
                ? providerDotClass(agent.provider, agent.lineage)
                : agent.status === "active" ? "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]"
                : agent.status === "dead"   ? "bg-rose-500 shadow-[0_0_5px_2px_rgba(244,63,94,0.4)]"
                :                             "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.4)]";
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
                      <p className="text-[8px] uppercase tracking-wide text-slate-400">{t.overview.equity}</p>
                      <p className="text-[9px] font-medium text-slate-300 truncate">{money(agent.net_equity_usd)}</p>
                    </div>
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-400">{t.overview.aiCost}</p>
                      <p className="text-[9px] font-medium text-slate-300 truncate">{money(agent.cumulative_ai_cost_usd)}</p>
                    </div>
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-400">{t.overview.children}</p>
                      <p className="text-[9px] font-medium text-slate-300">{agent.reproduction_count}</p>
                    </div>
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-400">{t.overview.style}</p>
                      <p className="text-[9px] font-medium text-slate-300 truncate capitalize">{agent.trading_style}</p>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>

          {!hasOverview && (
            <div className="mt-3 text-sm text-slate-400">
              {t.overview.backendUnavailable}
            </div>
          )}
        </article>
      </section>
    </>
  );
}
