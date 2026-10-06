"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { logout } from "@/app/actions";
import { useT } from "@/app/i18n/useT";
import type { GenomeCapabilityStatus, PaperMonitoring } from "./paper-monitoring-section";

type OverviewSummary = {
  active_agents: number;
  dead_agents: number;
  total_agents_created: number;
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
  agent_number: number;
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
  born_at: string;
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
  last_trade_at?: string | null;
  last_trade_side?: string | null;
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

function relativeTime(
  value: string | null | undefined,
  nowMs: number,
): string {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "—";
  const diffMs = Math.max(0, nowMs - parsed.getTime());
  const diffSec = Math.floor(diffMs / 1000);
  if (diffSec < 60) return `${diffSec}s ago`;
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDay = Math.floor(diffHr / 24);
  return `${diffDay}d ago`;
}

function RelativeTime({ value }: { value: string }) {
  const [nowMs, setNowMs] = useState<number | null>(null);

  useEffect(() => {
    const update = () => setNowMs(Date.now());
    update();
    const intervalId = window.setInterval(update, 30_000);
    return () => window.clearInterval(intervalId);
  }, []);

  if (nowMs === null) return null;
  return <>{relativeTime(value, nowMs)}</>;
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

function birthDate(value: string | null | undefined) {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "—";
  return parsed.toISOString().slice(0, 10);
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
        <form action={logout} className="hidden sm:block">
          <button type="submit" className="status-pill cursor-pointer transition-all hover:border-rose-400/40 hover:bg-rose-400/10 hover:text-rose-300 active:scale-95 active:bg-rose-400/20 active:text-rose-200 active:border-rose-400/60">{t.overview.signOut}</button>
        </form>
      )}
    </div>
  );
}

export function HeaderLeft() {
  const t = useT();
  return (
    <Link href="/dashboard" className="flex items-center gap-2.5 transition-opacity hover:opacity-80">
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
    </Link>
  );
}

function capabilityStatusLabel(
  status: GenomeCapabilityStatus["status"],
) {
  if (status === "READY") return "READY";
  if (status === "CURRENTLY_UNREACHABLE") {
    return "CURRENTLY UNREACHABLE";
  }
  return "INCOMPATIBLE WITH RUNTIME";
}

function capabilityDotClass(
  status: GenomeCapabilityStatus["status"],
) {
  if (status === "READY") {
    return "bg-emerald-400 shadow-[0_0_6px_3px_rgba(52,211,153,0.5)]";
  }
  if (status === "CURRENTLY_UNREACHABLE") {
    return "bg-amber-400 shadow-[0_0_6px_3px_rgba(251,191,36,0.45)]";
  }
  return "bg-rose-500 shadow-[0_0_6px_3px_rgba(244,63,94,0.5)]";
}

function scoreText(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toFixed(3)
    : "—";
}

function CapabilityStatusLight({
  capability,
}: {
  capability: GenomeCapabilityStatus | undefined;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);

  if (!capability) {
    return (
      <span
        className="h-2 w-2 rounded-full bg-slate-500"
        title="Runtime capability status unavailable"
      />
    );
  }

  const label = capabilityStatusLabel(capability.status);

  function handleEnter() {
    if (!ref.current) return;
    const rect = ref.current.getBoundingClientRect();
    setPos({
      x: rect.left + rect.width / 2,
      y: rect.bottom + 8,
    });
  }

  return (
    <span
      ref={ref}
      className="relative inline-flex cursor-default"
      onMouseEnter={handleEnter}
      onMouseLeave={() => setPos(null)}
      title={label}
      aria-label={label + ". " + capability.reason}
    >
      <span
        className={
          "h-2 w-2 rounded-full " +
          capabilityDotClass(capability.status)
        }
        aria-hidden="true"
      />
      {pos && (
        <span
          className="pointer-events-none fixed z-[9999] w-64 -translate-x-1/2 rounded-xl border border-white/10 bg-slate-950/95 px-3 py-2.5 text-left shadow-2xl backdrop-blur-xl"
          style={{ left: pos.x, top: pos.y }}
        >
          <span className="block text-[10px] font-semibold uppercase tracking-[0.12em] text-white">
            {label}
          </span>
          <span className="mt-1 block text-[11px] leading-relaxed text-slate-300">
            {capability.reason}
          </span>
          <span className="mt-2 block border-t border-white/[0.08] pt-2 text-[10px] text-slate-400">
            Current max {scoreText(capability.current_state_max_score)} · Threshold{" "}
            {scoreText(capability.entry_threshold)}
          </span>
        </span>
      )}
    </span>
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
  const router = useRouter();
  const [refreshing, setRefreshing] = useState(false);
  const [selectedAgent, setSelectedAgent] = useState<Agent | null>(null);

  const handleRefresh = useCallback(() => {
    setRefreshing(true);
    router.refresh();
    setTimeout(() => setRefreshing(false), 600);
  }, [router]);
  const agentNumberById = new Map(
    agents.map((agent) => [agent.id, agent.agent_number]),
  );
  const capabilityByLineage = new Map(
    (monitoring?.genome_capability_statuses ?? []).map(
      (item) => [item.lineage, item],
    ),
  );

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
            <button
              onClick={handleRefresh}
              title="Refresh"
              className="ml-auto flex h-6 w-6 items-center justify-center rounded-lg text-slate-500 transition-all hover:text-slate-300"
            >
              <svg
                viewBox="0 0 16 16"
                className={`h-3.5 w-3.5 transition-transform duration-500 ${refreshing ? "animate-spin" : ""}`}
                fill="none"
              >
                <path d="M13.5 8A5.5 5.5 0 1 1 10 3.07" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                <path d="M10 1v2.5H12.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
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
          <div className="grid grid-cols-2 divide-x divide-emerald-400/[0.10] sm:grid-cols-4">
            <div className="px-3 py-2.5 sm:px-5 sm:py-3">
              <p className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{t.overview.activeAgents}</p>
              <div className="mt-0.5 flex items-baseline gap-1.5">
                <p className="text-lg font-semibold text-white sm:text-2xl">{summary.active_agents}</p>
                <span className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">
                  {summary.total_agents_created} {t.overview.totalCreated} · {summary.reproductions} {t.overview.births}
                </span>
              </div>
            </div>
            <div className="px-3 py-2.5 sm:px-5 sm:py-3">
              <p className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{t.overview.colonyNetEquity}</p>
              <div className="mt-0.5 flex items-baseline gap-1.5">
                <p className="text-lg font-semibold text-white sm:text-2xl">{money(summary.total_net_equity_usd)}</p>
                <span className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{t.overview.paper}</span>
              </div>
            </div>
            <div className="px-3 py-2.5 sm:px-5 sm:py-3">
              <p className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{t.overview.aiCostAllocated}</p>
              <div className="mt-0.5 flex items-baseline gap-1.5">
                <p className="text-lg font-semibold text-white sm:text-2xl">{money(summary.total_ai_cost_usd)}</p>
                <span className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{t.overview.lifetime}</span>
              </div>
            </div>
            <div className="px-3 py-2.5 sm:px-5 sm:py-3">
              <p className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{t.overview.openPositions}</p>
              <div className="mt-0.5 flex items-baseline gap-1.5">
                <p className="text-lg font-semibold text-white sm:text-2xl">{summary.open_positions}</p>
                <span className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{summary.dead_agents} {t.overview.dead}</span>
              </div>
            </div>
          </div>
          <div className="grid grid-cols-2 divide-x divide-emerald-400/[0.10] border-t border-emerald-400/[0.10] sm:grid-cols-4">
            <div className="px-3 py-2.5 sm:px-5 sm:py-3">
              <p className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{t.overview.todayPnl}</p>
              <div className="mt-0.5 flex items-baseline gap-1.5">
                <p className="text-lg font-semibold text-white sm:text-2xl">{monitoring?.risk.available ? money(monitoring.risk.daily_pnl_usd) : "—"}</p>
                <span className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{(Number(monitoring?.risk.daily_pnl_usd ?? 0)) >= 0 ? t.overview.above : t.overview.below}</span>
              </div>
            </div>
            <div className="px-3 py-2.5 sm:px-5 sm:py-3">
              <p className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{t.overview.colonyExposure}</p>
              <div className="mt-0.5 flex items-baseline gap-1.5">
                <p className="text-lg font-semibold text-white sm:text-2xl">{monitoring?.risk.available ? money(monitoring.risk.total_exposure_usd) : "—"}</p>
                <span className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{monitoring?.risk.available ? pct(monitoring.risk.exposure_pct) : ""}</span>
              </div>
            </div>
            <div className="px-3 py-2.5 sm:px-5 sm:py-3">
              <p className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{t.overview.aiSpend1h}</p>
              <div className="mt-0.5 flex items-baseline gap-1.5">
                <p className="text-lg font-semibold text-white sm:text-2xl">{monitoring?.ai_budget.available ? money(monitoring.ai_budget.hourly_spend_usd) : "—"}</p>
                <span className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">/ {money(monitoring?.ai_budget.hourly_limit_usd)}</span>
              </div>
            </div>
            <div className="px-3 py-2.5 sm:px-5 sm:py-3">
              <p className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">{t.overview.aiSpendToday}</p>
              <div className="mt-0.5 flex items-baseline gap-1.5">
                <p className="text-lg font-semibold text-white sm:text-2xl">{monitoring?.ai_budget.available ? money(monitoring.ai_budget.daily_spend_usd) : "—"}</p>
                <span className="text-[10px] text-slate-400 sm:text-[11px] sm:text-slate-300">/ {money(monitoring?.ai_budget.daily_limit_usd)}</span>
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

          <div className="grid grid-cols-2 gap-2 pt-1 sm:flex sm:gap-3 sm:overflow-x-auto sm:px-0.5 sm:pb-1.5 sm:pt-1 sm:[scrollbar-width:thin] sm:[scrollbar-color:rgba(255,255,255,0.1)_transparent]">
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
                  className="relative flex w-full flex-col gap-2 overflow-hidden rounded-[1.35rem] border border-white/[0.09] p-3 text-left transition hover:border-white/[0.18] hover:bg-white/[0.04] focus:outline-none focus:ring-2 focus:ring-cyan-300/40 sm:w-44 sm:shrink-0 sm:gap-3"
                  style={{background:"linear-gradient(180deg,rgba(255,255,255,0.11) 0%,rgba(255,255,255,0.04) 45%,rgba(255,255,255,0.015) 100%)"}}
                >
                  <span className="pointer-events-none absolute inset-x-0 top-0 h-[45%] rounded-t-[1.35rem]" style={{background:"linear-gradient(180deg,rgba(255,255,255,0.18) 0%,transparent 100%)"}} />

                  <div className="relative flex items-center justify-between gap-2">
                    {state === "ACTIVE" ? (
                      <span className="flex items-center gap-1.5">
                        <CapabilityStatusLight
                          capability={capabilityByLineage.get(agent.lineage)}
                        />
                        <span className="text-[9px] font-semibold text-emerald-300">{stateLabel}</span>
                      </span>
                    ) : (
                      <span className={`status-pill px-2 py-0.5 text-[9px] ${stateStyle}`}>
                        {stateLabel}
                      </span>
                    )}
                    <span className="text-[9px] font-mono text-slate-300">#{agent.agent_number} · G{agent.generation}</span>
                  </div>

                  <div className="relative">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-2">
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
                      <span className="shrink-0 whitespace-nowrap text-[9px] text-slate-400">
                        {agent.last_trade_at ? (
                          <>
                            <span className={agent.last_trade_side === "BUY" ? "text-emerald-300" : "text-rose-300"}>
                              {agent.last_trade_side ?? "TRADE"}
                            </span>
                            {" · "}
                            <RelativeTime value={agent.last_trade_at} />
                          </>
                        ) : (
                          "NO TRADES"
                        )}
                      </span>
                    </div>
                    {agent.parent_id && (
                      <p className="mt-0.5 text-[9px] text-slate-400">
                        {t.overview.childOf} #{agentNumberById.get(agent.parent_id) ?? "?"}
                      </p>
                    )}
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
          className="fixed inset-0 z-[80] flex items-center justify-center bg-black/70 p-4 backdrop-blur-md"
          role="presentation"
          onMouseDown={() => setSelectedAgent(null)}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-label={`${selectedAgent.lineage} ${t.overview.agentDetails}`}
            onMouseDown={(e) => e.stopPropagation()}
            className="w-full max-w-3xl overflow-hidden rounded-3xl shadow-[0_0_60px_rgba(52,211,153,0.10),0_32px_80px_rgba(0,0,0,0.6)]"
            style={{ border: "1px solid rgba(52,211,153,0.18)", background: "linear-gradient(160deg,rgba(5,20,40,0.97),rgba(2,12,28,0.99))" }}
          >
            {(() => {
              const state = (selectedAgent.lifecycle_state || selectedAgent.status || "ACTIVE").toUpperCase();
              const stateLabel = lifecycleLabels[state] ?? state;
              const stateStyle = lifecycleStyles[state] ?? lifecycleStyles.RETIRED;
              const birth = Number(selectedAgent.birth_capital_usd);
              const net = Number(selectedAgent.net_equity_usd);
              const ret = birth > 0 ? ((net / birth) - 1) * 100 : 0;
              const directChildNumbers = agents
                .filter((agent) => agent.parent_id === selectedAgent.id)
                .map((agent) => agent.agent_number)
                .sort((a, b) => a - b);

              const stripeColor = state === "ACTIVE"
                ? "linear-gradient(90deg,transparent,rgba(52,211,153,0.8),rgba(34,211,238,0.6),transparent)"
                : state === "DEAD"
                ? "linear-gradient(90deg,transparent,rgba(244,63,94,0.7),rgba(251,113,133,0.5),transparent)"
                : state === "PROBATION"
                ? "linear-gradient(90deg,transparent,rgba(251,191,36,0.7),rgba(252,211,77,0.5),transparent)"
                : "linear-gradient(90deg,transparent,rgba(148,163,184,0.5),transparent)";

              return (
                <>
                  {/* Colored top stripe */}
                  <div className="h-[3px] w-full" style={{ background: stripeColor }} />

                  <div className="max-h-[86vh] overflow-y-auto p-6">
                    {/* Header */}
                    <div className="flex items-start justify-between gap-4">
                      <div>
                        <div className="flex flex-wrap items-center gap-2.5">
                          {state === "ACTIVE" && (
                            <span className="h-2.5 w-2.5 rounded-full bg-emerald-400 shadow-[0_0_10px_4px_rgba(52,211,153,0.6)]" />
                          )}
                          <h3 className="text-xl font-bold tracking-tight text-white">{selectedAgent.lineage}</h3>
                          <span className="rounded-full border border-cyan-300/20 bg-cyan-400/[0.08] px-2.5 py-0.5 text-[10px] font-semibold text-cyan-100">#{selectedAgent.agent_number}</span>
                          <span className="rounded-full border border-white/10 bg-white/[0.05] px-2.5 py-0.5 text-[10px] font-semibold text-slate-300">G{selectedAgent.generation}</span>
                          {state === "ACTIVE" ? (
                            <span className="rounded-full border border-emerald-400/30 bg-emerald-400/10 px-2.5 py-0.5 text-[10px] font-semibold text-emerald-300">{stateLabel}</span>
                          ) : (
                            <span className={`status-pill ${stateStyle}`}>{stateLabel}</span>
                          )}
                          {selectedAgent.execution_halted && (
                            <span className="status-pill border-rose-300/30 bg-rose-400/15 text-rose-100">HALT</span>
                          )}
                          {selectedAgent.stalled && (
                            <span className="status-pill border-amber-300/30 bg-amber-400/15 text-amber-100">STALLED</span>
                          )}
                        </div>
                        {selectedAgent.latest_lifecycle_reason && (
                          <p className="mt-1.5 text-[11px] text-slate-400">{selectedAgent.latest_lifecycle_reason}</p>
                        )}
                        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-400">
                          <span>{t.overview.agentNumber} #{selectedAgent.agent_number}</span>
                          <span>{t.overview.birthDate} {birthDate(selectedAgent.born_at)}</span>
                          <span>
                            {selectedAgent.parent_id
                              ? `${t.overview.childOf} #${agentNumberById.get(selectedAgent.parent_id) ?? "?"}`
                              : t.overview.seedAgent}
                          </span>
                          <span>
                            {t.overview.children}: {directChildNumbers.length
                              ? directChildNumbers.map((number) => `#${number}`).join(", ")
                              : "0"}
                          </span>
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => setSelectedAgent(null)}
                        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-white/[0.15] text-slate-400 transition hover:border-white/30 hover:text-white"
                        aria-label="Stäng"
                      >
                        <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
                          <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round"/>
                        </svg>
                      </button>
                    </div>

                    {/* Big 3 */}
                    <div className="mt-5 grid grid-cols-3 gap-3 rounded-2xl border border-white/[0.06] p-4" style={{ background: "rgba(255,255,255,0.025)" }}>
                      <div className="text-center">
                        <p className="text-[10px] uppercase tracking-widest text-slate-400">{t.overview.equity}</p>
                        <p className="mt-1 text-xl font-bold text-white">{money(selectedAgent.net_equity_usd)}</p>
                      </div>
                      <div className="text-center border-x border-white/[0.06]">
                        <p className="text-[10px] uppercase tracking-widest text-slate-400">{t.overview.returnLabel}</p>
                        <p className={`mt-1 text-xl font-bold ${ret >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{pct(ret)}</p>
                        <div className="mx-auto mt-1.5 h-1 w-20 overflow-hidden rounded-full bg-white/[0.08]">
                          <div className={`h-full rounded-full ${ret >= 0 ? "bg-emerald-400" : "bg-rose-400"}`} style={{ width: `${Math.min(Math.abs(ret) * 10, 100)}%` }} />
                        </div>
                      </div>
                      <div className="text-center">
                        <p className="text-[10px] uppercase tracking-widest text-slate-400">{t.overview.drawdown}</p>
                        <p className="mt-1 text-xl font-bold text-rose-300">{pct(selectedAgent.current_drawdown_pct)}</p>
                      </div>
                    </div>

                    {/* Metric cards with glass gradient */}
                    <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
                      {[
                        [t.overview.birthCapital, money(selectedAgent.birth_capital_usd)],
                        [t.overview.peakEquity, money(selectedAgent.peak_net_equity_usd)],
                        [t.overview.riskCap, multiplier(selectedAgent.risk_multiplier)],
                        [t.overview.expectancy, rValue(selectedAgent.expectancy_r)],
                        [t.overview.episodes, String(selectedAgent.completed_episodes ?? 0)],
                        [t.overview.reliableEpisodes, `${selectedAgent.reliable_lifecycle_episodes ?? 0}/${selectedAgent.completed_episodes ?? 0}`],
                        ["10 ep", rValue(selectedAgent.expectancy_r_10)],
                        ["20 ep / 40 ep", `${rValue(selectedAgent.expectancy_r_20)} / ${rValue(selectedAgent.expectancy_r_40)}`],
                      ].map(([label, value]) => (
                        <div key={label} className="relative overflow-hidden rounded-2xl border border-white/[0.09] px-3 py-2.5" style={{ background: "linear-gradient(180deg,rgba(255,255,255,0.10) 0%,rgba(255,255,255,0.03) 100%)" }}>
                          <span className="pointer-events-none absolute inset-x-0 top-0 h-[40%] rounded-t-2xl" style={{ background: "linear-gradient(180deg,rgba(255,255,255,0.14),transparent)" }} />
                          <p className="text-[9px] uppercase tracking-[0.14em] text-slate-400">{label}</p>
                          <p className="mt-0.5 text-sm font-semibold text-white">{value}</p>
                        </div>
                      ))}
                    </div>

                    {/* Lifecycle status */}
                    <div className="mt-4 rounded-2xl border border-white/[0.08] bg-white/[0.025] p-4">
                      <p className="eyebrow mb-3">{t.overview.lifecycleStatus}</p>
                      <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-xs">
                        {[
                          [t.overview.lifecyclePolicy, selectedAgent.lifecycle_policy_version ?? "—"],
                          [t.overview.riskPolicy, selectedAgent.risk_policy_version ?? "—"],
                          [t.overview.probationStarted, dateTime(selectedAgent.probation_started_at)],
                          [t.overview.probationEvidence, selectedAgent.probation_evidence_status ?? "—"],
                          [t.overview.reactivated, dateTime(selectedAgent.reactivated_at)],
                          [t.overview.recoveryEpisodes, selectedAgent.reactivation_completed_episodes ?? "—"],
                          [t.overview.haltReason, selectedAgent.execution_halt_reason ?? "—"],
                          [t.overview.deathReason, selectedAgent.death_reason ?? "—"],
                        ].map(([k, v]) => (
                          <div key={k} className="flex justify-between gap-2">
                            <dt className="text-slate-400">{k}</dt>
                            <dd className="text-right text-slate-200">{v}</dd>
                          </div>
                        ))}
                      </dl>
                    </div>

                    {/* Lifecycle history — timeline */}
                    <div className="mt-4">
                      <p className="eyebrow mb-3">{t.overview.lifecycleHistory}</p>
                      {(selectedAgent.lifecycle_history ?? []).length === 0 ? (
                        <p className="text-xs text-slate-300">{t.overview.noLifecycleTransitions}</p>
                      ) : (
                        <div className="relative pl-5">
                          <div className="absolute left-[7px] top-2 bottom-2 w-px bg-white/[0.08]" />
                          {(selectedAgent.lifecycle_history ?? []).map((item, i) => (
                            <div key={item.id} className={`relative mb-3 last:mb-0 ${i > 0 ? "opacity-60" : ""}`}>
                              <div className={`absolute -left-5 top-1.5 h-2.5 w-2.5 rounded-full ${i === 0 ? "border border-emerald-400/60 bg-emerald-400/25 shadow-[0_0_6px_rgba(52,211,153,0.5)]" : "border border-white/15 bg-white/[0.04]"}`} />
                              <div className="rounded-xl border border-white/[0.06] bg-white/[0.025] px-3 py-2">
                                <div className="flex items-center justify-between gap-2">
                                  <div className="flex items-center gap-1.5 text-xs">
                                    <span className="text-slate-400">{item.from_state ?? "—"}</span>
                                    <span className="text-slate-600">→</span>
                                    <span className="font-semibold text-white">{item.to_state}</span>
                                  </div>
                                  <span className="text-[10px] text-slate-500">{dateTime(item.created_at)}</span>
                                </div>
                                <p className="mt-0.5 text-[11px] text-slate-400">{item.reason}</p>
                              </div>
                            </div>
                          ))}
                        </div>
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