"use client";

import { useState, useEffect } from "react";

import { logout } from "@/app/actions";
import { useT } from "@/app/i18n/useT";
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

type LifecycleDecision = {
  id: string;
  created_at: string;
  from_state: string | null;
  to_state: string;
  reason: string;
  metrics_snapshot?: Record<string, unknown> | null;
};

type Agent = {
  id: string;
  parent_id: string | null;
  generation: number;
  lineage: string;
  provider?: string | null;
  model?: string | null;
  net_equity_usd: string;
  peak_net_equity_usd?: string;
  birth_capital_usd: string;
  status: string;
  trading_style: string;
  reproduction_count: number;
  cumulative_ai_cost_usd: string;
  lifecycle_state?: string | null;
  lifecycle_policy_version?: string | null;
  risk_policy_version?: string | null;
  current_drawdown_pct?: string | null;
  risk_multiplier?: string | null;
  completed_episodes?: number;
  reliable_lifecycle_episodes?: number;
  expectancy_r?: string | null;
  expectancy_r_10?: string | null;
  expectancy_r_20?: string | null;
  expectancy_r_40?: string | null;
  probation_started_at?: string | null;
  probation_evidence_status?: string | null;
  retired_at?: string | null;
  death_reason?: string | null;
  reactivated_at?: string | null;
  reactivation_completed_episodes?: number | null;
  execution_halted?: boolean;
  execution_halt_reason?: string | null;
  stalled?: boolean;
  latest_lifecycle_reason?: string | null;
  lifecycle_history?: LifecycleDecision[];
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

function optionalPct(value: string | number | null | undefined, digits = 2) {
  if (value === null || value === undefined) return "—";
  const parsed = Number(value);
  return Number.isFinite(parsed) ? `${parsed.toFixed(digits)}%` : "—";
}

function durationFromMinutes(value: number | null | undefined) {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return value % 60 === 0 ? `${value / 60}h` : `${value}m`;
}

function rValue(value: string | number | null | undefined) {
  if (value === null || value === undefined) return "—";
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return "—";
  const prefix = parsed > 0 ? "+" : "";
  return `${prefix}${parsed.toFixed(2)}R`;
}

function multiplier(value: string | number | null | undefined) {
  if (value === null || value === undefined) return "—";
  const parsed = Number(value);
  return Number.isFinite(parsed) ? `${parsed.toFixed(2)}×` : "—";
}

function dateTime(value: string | null | undefined) {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "—";
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "short",
    timeStyle: "short",
  }).format(parsed);
}

export function HeaderRight() {
  const t = useT();
  const [isDesktop, setIsDesktop] = useState(false);
  useEffect(() => {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) setIsDesktop(true);
  }, []);
  return (
    <div className="flex items-center gap-2">
      <span className="status-pill border-emerald-400/50 text-white" style={{ background: "rgba(34,197,94,0.35)" }}>
        <span className="h-2 w-2 rounded-full bg-emerald-400 shadow-[0_0_6px_3px_rgba(52,211,153,0.5)]" />
        {t.overview.paperMode}
      </span>
      {!isDesktop && (
        <form action={logout}>
          <button type="submit" className="status-pill cursor-pointer transition-all hover:border-rose-400/40 hover:bg-rose-400/10 hover:text-rose-300 active:scale-95 active:bg-rose-400/20 active:text-rose-200 active:border-rose-400/60">{t.overview.signOut}</button>
        </form>
      )}
    </div>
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
  const [selectedAgent, setSelectedAgent] = useState<Agent | null>(null);

  useEffect(() => {
    document.body.style.overflow = selectedAgent ? "hidden" : "";
    return () => { document.body.style.overflow = ""; };
  }, [selectedAgent]);

  const lifecycleLabels: Record<string, string> = {
    ACTIVE: t.overview.lifecycleActive,
    PROBATION: t.overview.lifecycleProbation,
    RETIRED: t.overview.lifecycleRetired,
    DEAD: t.overview.lifecycleDead,
  };

  const lifecycleStyles: Record<string, string> = {
    ACTIVE: "border-emerald-300/30 bg-emerald-400/15 text-emerald-100",
    PROBATION: "border-amber-300/30 bg-amber-400/15 text-amber-100",
    RETIRED: "border-slate-300/20 bg-slate-400/10 text-slate-200",
    DEAD: "border-rose-300/30 bg-rose-400/15 text-rose-100",
  };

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
          <div className="flex items-center gap-3 mb-3">
            <p className="eyebrow">{t.overview.evolutionPolicy}</p>
            <span className="h-2 w-2 rounded-full bg-emerald-400 shadow-[0_0_6px_3px_rgba(52,211,153,0.5)]" />
          </div>
          <div>
              <div className="grid grid-cols-2 gap-6 sm:grid-cols-4">
                {stats.map((stat) => (
                  <div key={stat.label} className="relative flex items-center gap-3 overflow-hidden rounded-[1.4rem] border border-white/[0.09] px-3 py-2 2xl:px-5 2xl:py-3 3xl:px-6 3xl:py-4" style={{background:"linear-gradient(180deg,rgba(255,255,255,0.11) 0%,rgba(255,255,255,0.04) 45%,rgba(255,255,255,0.015) 100%)"}}>
                    <span className="pointer-events-none absolute inset-x-0 top-0 h-[45%] rounded-t-[1.4rem]" style={{background:"linear-gradient(180deg,rgba(255,255,255,0.18) 0%,transparent 100%)"}} />
                    <div className="min-w-0">
                      <p className="text-[10px] 2xl:text-xs 3xl:text-sm text-slate-300 truncate">{stat.label}</p>
                      <div className="flex items-baseline gap-1.5">
                        <p className="text-sm 2xl:text-base 3xl:text-lg font-semibold text-white">{stat.value}</p>
                        <p className="text-[10px] 2xl:text-xs 3xl:text-sm text-slate-300">{stat.tag}</p>
                      </div>
                    </div>
                  </div>
                ))}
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
            <p className="text-xs text-slate-300">{t.overview.livePaperState}</p>
          </div>

          <div className="flex gap-3 overflow-x-auto pb-1 [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
            {agents.map((agent) => {
              const birth = Number(agent.birth_capital_usd);
              const net = Number(agent.net_equity_usd);
              const ret = birth > 0 ? ((net / birth) - 1) * 100 : 0;
              const state = (agent.lifecycle_state || agent.status || "ACTIVE").toUpperCase();
              const stateLabel = lifecycleLabels[state] ?? state;
              const stateStyle = lifecycleStyles[state] ?? lifecycleStyles.RETIRED;

              return (
                <button
                  type="button"
                  key={agent.id}
                  onClick={() => setSelectedAgent(agent)}
                  className="relative flex w-44 shrink-0 flex-col gap-3 overflow-hidden rounded-[1.35rem] border border-white/[0.09] p-3 text-left transition hover:border-white/[0.18] hover:bg-white/[0.04] focus:outline-none focus:ring-2 focus:ring-cyan-300/40"
                  style={{background:"linear-gradient(180deg,rgba(255,255,255,0.11) 0%,rgba(255,255,255,0.04) 45%,rgba(255,255,255,0.015) 100%)"}}
                >
                  <span className="pointer-events-none absolute inset-x-0 top-0 h-[45%] rounded-t-[1.35rem]" style={{background:"linear-gradient(180deg,rgba(255,255,255,0.18) 0%,transparent 100%)"}} />

                  <div className="relative flex items-center justify-between gap-2">
                    {state === "ACTIVE" ? (
                      <span className="flex items-center gap-1.5">
                        <span className="h-2 w-2 rounded-full bg-emerald-400 shadow-[0_0_6px_3px_rgba(52,211,153,0.5)]" />
                        <span className="text-[9px] font-semibold text-emerald-300">{stateLabel}</span>
                      </span>
                    ) : (
                      <span className={`status-pill px-2 py-0.5 text-[9px] ${stateStyle}`}>
                        {stateLabel}
                      </span>
                    )}
                    <span className="text-[9px] font-mono text-slate-300">G{agent.generation}</span>
                  </div>

                  <div className="relative">
                    <div className="flex items-center gap-2">
                      <p className="truncate text-[11px] font-semibold text-white">{agent.lineage}</p>
                      {agent.execution_halted && (
                        <span className="rounded-full border border-rose-300/30 bg-rose-400/15 px-1.5 py-0.5 text-[8px] font-semibold text-rose-100">
                          HALT
                        </span>
                      )}
                      {agent.stalled && (
                        <span className="rounded-full border border-amber-300/30 bg-amber-400/15 px-1.5 py-0.5 text-[8px] font-semibold text-amber-100">
                          STALLED
                        </span>
                      )}
                    </div>
                    <p className={`mt-0.5 text-sm font-semibold tabular-nums ${ret >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                      {pct(ret)}
                    </p>
                  </div>

                  <div className="relative grid grid-cols-2 gap-x-3 gap-y-2">
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-300">{t.overview.equity}</p>
                      <p className="truncate text-[10px] font-medium text-slate-200">{money(agent.net_equity_usd)}</p>
                    </div>
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-300">{t.overview.drawdown}</p>
                      <p className="text-[10px] font-medium text-slate-200">{optionalPct(agent.current_drawdown_pct)}</p>
                    </div>
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-300">{t.overview.riskCap}</p>
                      <p className="text-[10px] font-medium text-slate-200">{multiplier(agent.risk_multiplier)}</p>
                    </div>
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-300">{t.overview.expectancy}</p>
                      <p className="text-[10px] font-medium text-slate-200">{rValue(agent.expectancy_r)}</p>
                    </div>
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-300">{t.overview.episodes}</p>
                      <p className="text-[10px] font-medium text-slate-200">{agent.completed_episodes ?? 0}</p>
                    </div>
                    <div>
                      <p className="text-[8px] uppercase tracking-wide text-slate-300">{t.overview.children}</p>
                      <p className="text-[10px] font-medium text-slate-200">{agent.reproduction_count}</p>
                    </div>
                  </div>

                </button>
              );
            })}
          </div>

          {!hasOverview && (
            <div className="mt-3 text-sm text-slate-300">
              {t.overview.backendUnavailable}
            </div>
          )}
        </article>
      </section>

      {selectedAgent && (
        <div
          className="fixed inset-0 z-[80] flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
          role="presentation"
          onMouseDown={() => setSelectedAgent(null)}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-label={`${selectedAgent.lineage} ${t.overview.agentDetails}`}
            onMouseDown={(event) => event.stopPropagation()}
            className="glass-panel max-h-[88vh] w-full max-w-3xl overflow-y-auto border border-white/[0.12] p-5 shadow-2xl"
          >
            {(() => {
              const state = (selectedAgent.lifecycle_state || selectedAgent.status || "ACTIVE").toUpperCase();
              const stateLabel = lifecycleLabels[state] ?? state;
              const stateStyle = lifecycleStyles[state] ?? lifecycleStyles.RETIRED;
              const birth = Number(selectedAgent.birth_capital_usd);
              const net = Number(selectedAgent.net_equity_usd);
              const ret = birth > 0 ? ((net / birth) - 1) * 100 : 0;

              return (
                <>
                  <div className="flex items-start justify-between gap-4 border-b border-white/[0.08] pb-4">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="text-lg font-semibold text-white">{selectedAgent.lineage}</h3>
                        {state === "ACTIVE" ? (
                          <span className="flex items-center gap-1.5">
                            <span className="h-2 w-2 rounded-full bg-emerald-400 shadow-[0_0_6px_3px_rgba(52,211,153,0.5)]" />
                            <span className="text-[10px] font-semibold text-emerald-300">{stateLabel}</span>
                          </span>
                        ) : (
                          <span className={`status-pill ${stateStyle}`}>{stateLabel}</span>
                        )}
                        <span className="status-pill border-white/10 bg-white/[0.04] text-slate-200">G{selectedAgent.generation}</span>
                        {selectedAgent.execution_halted && (
                          <span className="status-pill border-rose-300/30 bg-rose-400/15 text-rose-100">HALT</span>
                        )}
                        {selectedAgent.stalled && (
                          <span className="status-pill border-amber-300/30 bg-amber-400/15 text-amber-100">STALLED</span>
                        )}
                      </div>
                      <p className="mt-1 text-xs text-slate-300">{t.overview.agentDetails}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => setSelectedAgent(null)}
                      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-white/[0.2] text-slate-300 shadow-[0_0_12px_rgba(255,255,255,0.22),0_0_4px_rgba(255,255,255,0.14)] transition hover:border-white/[0.35] hover:bg-white/[0.07] hover:text-white hover:shadow-[0_0_18px_rgba(255,255,255,0.32),0_0_6px_rgba(255,255,255,0.18)]"
                      aria-label="Stäng"
                    >
                      <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
                        <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round"/>
                      </svg>
                    </button>
                  </div>

                  <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">
                    {[
                      [t.overview.equity, money(selectedAgent.net_equity_usd)],
                      [t.overview.birthCapital, money(selectedAgent.birth_capital_usd)],
                      [t.overview.peakEquity, money(selectedAgent.peak_net_equity_usd)],
                      [t.overview.returnLabel, pct(ret)],
                      [t.overview.drawdown, pct(selectedAgent.current_drawdown_pct)],
                      [t.overview.riskCap, multiplier(selectedAgent.risk_multiplier)],
                      [t.overview.expectancy, rValue(selectedAgent.expectancy_r)],
                      [t.overview.episodes, String(selectedAgent.completed_episodes ?? 0)],
                    ].map(([label, value]) => (
                      <div key={label} className="rounded-2xl border border-white/[0.08] bg-white/[0.035] p-3">
                        <p className="text-[9px] uppercase tracking-[0.12em] text-slate-300">{label}</p>
                        <p className="mt-1 text-sm font-semibold text-white">{value}</p>
                      </div>
                    ))}
                  </div>

                  <div className="mt-4 grid gap-4 lg:grid-cols-2">
                    <div className="rounded-2xl border border-white/[0.08] bg-white/[0.025] p-4">
                      <p className="eyebrow">{t.overview.performanceEvidence}</p>
                      <div className="mt-3 grid grid-cols-2 gap-3">
                        <div>
                          <p className="text-[10px] text-slate-300">10</p>
                          <p className="text-sm font-semibold text-white">{rValue(selectedAgent.expectancy_r_10)}</p>
                        </div>
                        <div>
                          <p className="text-[10px] text-slate-300">20</p>
                          <p className="text-sm font-semibold text-white">{rValue(selectedAgent.expectancy_r_20)}</p>
                        </div>
                        <div>
                          <p className="text-[10px] text-slate-300">40</p>
                          <p className="text-sm font-semibold text-white">{rValue(selectedAgent.expectancy_r_40)}</p>
                        </div>
                        <div>
                          <p className="text-[10px] text-slate-300">{t.overview.reliableEpisodes}</p>
                          <p className="text-sm font-semibold text-white">
                            {selectedAgent.reliable_lifecycle_episodes ?? 0} / {selectedAgent.completed_episodes ?? 0}
                          </p>
                        </div>
                      </div>
                    </div>

                    <div className="rounded-2xl border border-white/[0.08] bg-white/[0.025] p-4">
                      <p className="eyebrow">{t.overview.lifecycleStatus}</p>
                      <dl className="mt-3 space-y-2 text-xs">
                        <div className="flex justify-between gap-4"><dt className="text-slate-300">{t.overview.lifecyclePolicy}</dt><dd className="text-right text-slate-200">{selectedAgent.lifecycle_policy_version ?? "—"}</dd></div>
                        <div className="flex justify-between gap-4"><dt className="text-slate-300">{t.overview.riskPolicy}</dt><dd className="text-right text-slate-200">{selectedAgent.risk_policy_version ?? "—"}</dd></div>
                        <div className="flex justify-between gap-4"><dt className="text-slate-300">{t.overview.probationStarted}</dt><dd className="text-right text-slate-200">{dateTime(selectedAgent.probation_started_at)}</dd></div>
                        <div className="flex justify-between gap-4"><dt className="text-slate-300">{t.overview.probationEvidence}</dt><dd className="text-right text-slate-200">{selectedAgent.probation_evidence_status ?? "—"}</dd></div>
                        <div className="flex justify-between gap-4"><dt className="text-slate-300">{t.overview.reactivated}</dt><dd className="text-right text-slate-200">{dateTime(selectedAgent.reactivated_at)}</dd></div>
                        <div className="flex justify-between gap-4"><dt className="text-slate-300">{t.overview.recoveryEpisodes}</dt><dd className="text-right text-slate-200">{selectedAgent.reactivation_completed_episodes ?? "—"}</dd></div>
                        <div className="flex justify-between gap-4"><dt className="text-slate-300">{t.overview.haltReason}</dt><dd className="text-right text-slate-200">{selectedAgent.execution_halt_reason ?? "—"}</dd></div>
                        <div className="flex justify-between gap-4"><dt className="text-slate-300">{t.overview.deathReason}</dt><dd className="text-right text-slate-200">{selectedAgent.death_reason ?? "—"}</dd></div>
                      </dl>
                    </div>
                  </div>

                  <div className="mt-4 rounded-2xl border border-white/[0.08] bg-white/[0.025] p-4">
                    <div className="flex items-center justify-between gap-3">
                      <p className="eyebrow">{t.overview.lifecycleHistory}</p>
                      {selectedAgent.latest_lifecycle_reason && (
                        <span className="text-[10px] text-slate-300">{selectedAgent.latest_lifecycle_reason}</span>
                      )}
                    </div>
                    <div className="mt-3 space-y-2">
                      {(selectedAgent.lifecycle_history ?? []).length === 0 ? (
                        <p className="text-xs text-slate-300">{t.overview.noLifecycleTransitions}</p>
                      ) : (
                        (selectedAgent.lifecycle_history ?? []).map((item) => (
                          <div key={item.id} className="flex flex-col gap-1 rounded-xl border border-white/[0.06] bg-white/[0.02] px-3 py-2 sm:flex-row sm:items-center sm:justify-between">
                            <div className="flex items-center gap-2 text-xs">
                              <span className="text-slate-300">{item.from_state ?? "—"}</span>
                              <span className="text-slate-300">→</span>
                              <span className="font-semibold text-white">{item.to_state}</span>
                              <span className="text-slate-300">{item.reason}</span>
                            </div>
                            <span className="text-[10px] text-slate-300">{dateTime(item.created_at)}</span>
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                </>
              );
            })()}
          </section>
        </div>
      )}
    </>
  );
}