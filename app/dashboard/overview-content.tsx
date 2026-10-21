"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { logout } from "@/app/actions";
import { useT } from "@/app/i18n/useT";
import { useLang } from "@/app/i18n/context";
import type { GenomeCapabilityStatus, PaperMonitoring } from "./paper-monitoring-section";
import { agentDisplayName, agentFullLabel, agentLineageLabel } from "./agent-identity";
import {
  SAGE,
  Tile,
  TileTitle,
  Label,
  Chip,
  Stat,
  num,
  usd,
  signUsd,
  toneColor,
} from "./sage-ui";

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
  first_name?: string | null;
  last_name?: string | null;
  full_name?: string | null;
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

type Position = {
  agent_id: string;
  symbol: string;
  quantity: string;
  average_entry_price_usd: string;
  stop_loss_price_usd: string | null;
  take_profit_price_usd: string | null;
  opened_at: string;
  max_exit_at: string | null;
  updated_at: string;
};

type RecentTrade = {
  id: string;
  agent_id: string;
  agent_name: string;
  symbol: string;
  side: string;
  quantity: string;
  average_price: string;
  realized_pnl_usd: string;
  exchange_fee_usd: string;
  slippage_cost_usd: string;
  created_at: string;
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

/** Derived R:R from (tp - entry) / (entry - stop) when fully computable. */
function riskReward(
  entry: number | null,
  stop: number | null,
  takeProfit: number | null,
): string {
  if (entry === null || stop === null || takeProfit === null) return "—";
  const reward = takeProfit - entry;
  const risk = entry - stop;
  if (risk === 0) return "—";
  const rr = reward / risk;
  if (!Number.isFinite(rr)) return "—";
  return `${rr.toFixed(1)}`;
}

/** Formats a price that may arrive as a string, trimming trailing noise. */
function price(value: string | number | null | undefined) {
  const parsed = num(value);
  if (parsed === null) return "—";
  return parsed.toLocaleString("en-US", { maximumFractionDigits: 6 });
}

function quantityText(value: string | number | null | undefined) {
  const parsed = num(value);
  if (parsed === null) return "—";
  return parsed.toLocaleString("en-US", { maximumFractionDigits: 6 });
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

/** Time remaining until max_exit_at, as "Xm left" / "Xh left" / "expired". */
function timeLeft(value: string | null | undefined, nowMs: number): string {
  if (!value) return "—";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return "—";
  const diffMs = parsed.getTime() - nowMs;
  if (diffMs <= 0) return "expired";
  const diffMin = Math.floor(diffMs / 60000);
  if (diffMin < 60) return `${diffMin}m left`;
  const diffHr = Math.floor(diffMin / 60);
  const rem = diffMin % 60;
  return rem === 0 ? `${diffHr}h left` : `${diffHr}h ${rem}m left`;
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

function TimeLeft({ value }: { value: string }) {
  const [nowMs, setNowMs] = useState<number | null>(null);

  useEffect(() => {
    const update = () => setNowMs(Date.now());
    update();
    const intervalId = window.setInterval(update, 30_000);
    return () => window.clearInterval(intervalId);
  }, []);

  if (nowMs === null) return null;
  return <>{timeLeft(value, nowMs)}</>;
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

/** SV / EN segmented switch; persists through LanguageProvider (localStorage). */
export function LangSwitch() {
  const { lang, setLang } = useLang();
  const languageLabel = useT().system.language;
  const option = (code: "sv" | "en", label: string) => {
    const active = lang === code;
    return (
      <button
        type="button"
        onClick={() => setLang(code)}
        aria-pressed={active}
        lang={code}
        className={`rounded-full px-2 py-0.5 text-xs font-medium transition-colors ${active ? "" : "text-slate-500 hover:text-slate-800"}`}
        style={active ? { background: "#e2f1ea", color: SAGE.ACCENT } : undefined}
      >
        {label}
      </button>
    );
  };
  return (
    <div
      className="inline-flex items-center gap-0.5 rounded-full border p-0.5"
      style={{ borderColor: SAGE.BORDER, background: SAGE.SURFACE }}
      role="group"
      aria-label={languageLabel}
    >
      {option("sv", "SV")}
      {option("en", "EN")}
    </div>
  );
}

export function HeaderRight() {
  const t = useT();
  const [isDesktop, setIsDesktop] = useState(false);
  useEffect(() => {
    if (typeof window !== "undefined" && "__TAURI_INTERNALS__" in window) setIsDesktop(true);
  }, []);
  return (
    <div className="flex items-center gap-2">
      <LangSwitch />
      <span className="status-pill !border-emerald-200 !bg-emerald-50 !text-emerald-700">
        <span className="h-2 w-2 rounded-full bg-emerald-500" />
        {t.overview.paperMode}
      </span>
      {!isDesktop && (
        <form action={logout} className="hidden sm:block">
          <button type="submit" className="status-pill cursor-pointer transition-all hover:border-rose-300 hover:bg-rose-50 hover:text-rose-600 active:scale-95">{t.overview.signOut}</button>
        </form>
      )}
    </div>
  );
}

export function HeaderLeft() {
  const t = useT();
  return (
    <Link href="/dashboard" className="flex items-center gap-2.5 transition-opacity hover:opacity-80">
      <div
        className="brand-mark brand-mark-small shrink-0"
        aria-hidden="true"
        style={{
          background: SAGE.SURFACE_ALT,
          border: `1px solid ${SAGE.BORDER}`,
          color: SAGE.ACCENT,
          boxShadow: "none",
        }}
      >
        <svg viewBox="0 0 24 24" className="h-5 w-5" fill="none">
          <path d="M3 14.5 7.2 10l3.1 3 5.2-7 5.5 4.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
          <path d="M18 6h3v3" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </div>
      <div className="min-w-0">
        <p className="truncate text-sm font-semibold tracking-tight text-slate-800">TradingCenter</p>
        <p className="hidden text-xs text-slate-500 sm:block">{t.overview.subtitle}</p>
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

function capabilityDotColor(
  status: GenomeCapabilityStatus["status"],
) {
  if (status === "READY") return SAGE.POS;
  if (status === "CURRENTLY_UNREACHABLE") return SAGE.AMBER;
  return SAGE.NEG;
}

function scoreText(value: number | null | undefined) {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toFixed(3)
    : "—";
}

function CapabilityStatusLight({
  capability,
  size = "sm",
}: {
  capability: GenomeCapabilityStatus | undefined;
  size?: "sm" | "lg";
}) {
  const ref = useRef<HTMLSpanElement>(null);
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);
  const dotClass = size === "lg" ? "h-2.5 w-2.5" : "h-2 w-2";

  if (!capability) {
    return (
      <span
        className={`${dotClass} rounded-full`}
        style={{ background: "#94a3b8" }}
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
      aria-label={label + ". " + capability.reason}
    >
      <span
        className={`${dotClass} rounded-full`}
        style={{ background: capabilityDotColor(capability.status) }}
        aria-hidden="true"
      />
      {pos && (
        <span
          className="pointer-events-none fixed z-[9999] w-64 -translate-x-1/2 rounded-xl border px-3 py-2.5 text-left shadow-xl"
          style={{
            left: `max(14rem, min(${pos.x}px, calc(100vw - 8rem)))`,
            top: pos.y,
            background: SAGE.PAGE,
            borderColor: SAGE.BORDER,
          }}
        >
          <span className="block text-xs font-semibold uppercase tracking-wide text-slate-800">
            {label}
          </span>
          <span className="mt-1 block text-xs leading-relaxed text-slate-600">
            {capability.reason}
          </span>
          <span
            className="mt-2 block border-t pt-2 text-xs text-slate-500"
            style={{ borderColor: SAGE.BORDER }}
          >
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
  positions = [],
  recentTrades = [],
  hasOverview,
}: {
  summary: OverviewSummary;
  agents: Agent[];
  evolutionPolicy: EvolutionPolicy | undefined;
  monitoring: PaperMonitoring | null | undefined;
  positions?: Position[];
  recentTrades?: RecentTrade[];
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
  const agentLabelById = new Map(
    agents.map((agent) => [agent.id, `${agentDisplayName(agent)} #${agent.agent_number}`]),
  );
  const agentFullLabelById = new Map(
    agents.map((agent) => [agent.id, agentFullLabel(agent)]),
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

  const lifecycleChipTone: Record<string, "pos" | "warn" | "neutral" | "neg"> = {
    ACTIVE: "pos",
    PROBATION: "warn",
    RETIRED: "neutral",
    DEAD: "neg",
  };

  const policyStats = [
    {
      label: t.overview.deathThreshold,
      value: evolutionPolicy ? pct(evolutionPolicy.death_threshold_pct, 0) : "—",
      hint: t.overview.netEquity,
    },
    {
      label: t.overview.cloneThreshold,
      value: evolutionPolicy ? pct(evolutionPolicy.clone_threshold_pct, 0) : "—",
      hint: evolutionPolicy ? `${pct(evolutionPolicy.mutation_rate_pct, 0)} ${t.overview.mutation}` : t.overview.mutation,
    },
    {
      label: t.overview.dayMaxHold,
      value: durationFromMinutes(evolutionPolicy?.day_max_hold_minutes),
      hint: t.overview.position,
    },
    {
      label: t.overview.swingMaxHold,
      value: durationFromMinutes(evolutionPolicy?.swing_max_hold_minutes),
      hint: t.overview.position,
    },
  ];

  const dailyPnl = Number(monitoring?.risk.daily_pnl_usd ?? 0);

  return (
    <div className="mt-4 flex flex-col gap-4" style={{ color: "#1f2937" }}>
      {/* ---------- PORTFOLIO OVERVIEW ---------- */}
      <Tile>
        <div className="mb-4 flex items-center justify-between gap-3">
          <TileTitle>{t.overview.colonyState}</TileTitle>
          <div className="flex items-center gap-2">
            <Chip tone="accent">{summary.active_agents} {t.overview.activeAgents.toLowerCase()}</Chip>
            <button
              onClick={handleRefresh}
              title="Refresh"
              className="flex h-7 w-7 items-center justify-center rounded-lg text-slate-500 transition-colors hover:text-slate-800"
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
        </div>

        {/* headline summary stats */}
        <div className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3 xl:grid-cols-4">
          <Stat
            label={t.overview.activeAgents}
            value={summary.active_agents}
            hint={`${summary.total_agents_created} ${t.overview.totalCreated} · ${summary.dead_agents} ${t.overview.dead}`}
          />
          <Stat
            label={t.overview.colonyNetEquity}
            value={money(summary.total_net_equity_usd)}
            hint={t.overview.paper}
          />
          <Stat
            label={t.overview.aiCostAllocated}
            value={money(summary.total_ai_cost_usd)}
            hint={t.overview.lifetime}
          />
          <Stat
            label={t.overview.openPositions}
            value={summary.open_positions}
            hint={`${summary.generations} gen · ${summary.reproductions} ${t.overview.births}`}
          />
          <Stat
            label={t.overview.todayPnl}
            value={monitoring?.risk.available ? money(monitoring.risk.daily_pnl_usd) : "—"}
            tone={monitoring?.risk.available ? dailyPnl : undefined}
            hint={monitoring?.risk.available ? (dailyPnl >= 0 ? t.overview.above : t.overview.below) : undefined}
          />
          <Stat
            label={t.overview.colonyExposure}
            value={monitoring?.risk.available ? money(monitoring.risk.total_exposure_usd) : "—"}
            hint={monitoring?.risk.available ? pct(monitoring.risk.exposure_pct) : undefined}
          />
          <Stat
            label={t.overview.aiSpend1h}
            value={monitoring?.ai_budget.available ? money(monitoring.ai_budget.hourly_spend_usd) : "—"}
            hint={`/ ${money(monitoring?.ai_budget.hourly_limit_usd)}`}
          />
          <Stat
            label={t.overview.aiSpendToday}
            value={monitoring?.ai_budget.available ? money(monitoring.ai_budget.daily_spend_usd) : "—"}
            hint={`/ ${money(monitoring?.ai_budget.daily_limit_usd)}`}
          />
        </div>

        {/* evolution policy strip */}
        <div
          className="mt-5 grid grid-cols-2 gap-x-6 gap-y-3 rounded-xl p-4 sm:grid-cols-4"
          style={{ background: SAGE.SURFACE_ALT }}
        >
          {policyStats.map((s) => (
            <div key={s.label} className="min-w-0">
              <Label>{s.label}</Label>
              <p className="mt-0.5 text-sm font-semibold tabular-nums text-slate-800">{s.value}</p>
              <p className="mt-0.5 text-xs text-slate-500">{s.hint}</p>
            </div>
          ))}
        </div>
      </Tile>

      {/* ---------- OPEN POSITIONS ---------- */}
      <Tile>
        <div className="mb-3 flex items-center justify-between gap-3">
          <TileTitle>{t.overview.openPositions}</TileTitle>
          <Chip tone="neutral">{positions.length}</Chip>
        </div>
        {positions.length === 0 ? (
          <p className="text-sm text-slate-500">No open positions.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="text-xs uppercase tracking-wide text-slate-500">
                  <th className="py-2 pr-3 text-left font-medium">Symbol</th>
                  <th className="px-3 py-2 text-left font-medium">Agent</th>
                  <th className="px-3 py-2 text-right font-medium">Qty</th>
                  <th className="px-3 py-2 text-right font-medium">Entry</th>
                  <th className="px-3 py-2 text-right font-medium">Stop</th>
                  <th className="px-3 py-2 text-right font-medium">Take-profit</th>
                  <th className="px-3 py-2 text-right font-medium">R:R</th>
                  <th className="px-3 py-2 text-right font-medium">Opened</th>
                  <th className="pl-3 py-2 text-right font-medium">Max hold</th>
                </tr>
              </thead>
              <tbody>
                {positions.map((p, i) => {
                  const entry = num(p.average_entry_price_usd);
                  const stop = num(p.stop_loss_price_usd);
                  const tp = num(p.take_profit_price_usd);
                  return (
                    <tr key={`${p.agent_id}-${p.symbol}-${i}`} className="border-t" style={{ borderColor: SAGE.BORDER }}>
                      <td className="py-2.5 pr-3 font-semibold text-slate-800">{p.symbol}</td>
                      <td className="px-3 py-2.5 text-slate-600">
                        {agentLabelById.get(p.agent_id) ?? p.agent_id.slice(0, 8)}
                      </td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">{quantityText(p.quantity)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-800">{price(p.average_entry_price_usd)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums" style={{ color: SAGE.NEG }}>{price(p.stop_loss_price_usd)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums" style={{ color: SAGE.POS }}>{price(p.take_profit_price_usd)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums font-semibold text-slate-800">{riskReward(entry, stop, tp)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">
                        <RelativeTime value={p.opened_at} />
                      </td>
                      <td className="pl-3 py-2.5 text-right tabular-nums text-slate-500">
                        {p.max_exit_at ? <TimeLeft value={p.max_exit_at} /> : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Tile>

      {/* ---------- TRADE BLOTTER ---------- */}
      <Tile>
        <div className="mb-3 flex items-center justify-between gap-3">
          <TileTitle>Trade blotter</TileTitle>
          <Chip tone="neutral">{recentTrades.length}</Chip>
        </div>
        {recentTrades.length === 0 ? (
          <p className="text-sm text-slate-500">No recent trades.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="text-xs uppercase tracking-wide text-slate-500">
                  <th className="py-2 pr-3 text-left font-medium">Symbol</th>
                  <th className="px-3 py-2 text-left font-medium">Agent</th>
                  <th className="px-3 py-2 text-left font-medium">Side</th>
                  <th className="px-3 py-2 text-right font-medium">Qty</th>
                  <th className="px-3 py-2 text-right font-medium">Avg price</th>
                  <th className="px-3 py-2 text-right font-medium">Realized</th>
                  <th className="px-3 py-2 text-right font-medium">Fee</th>
                  <th className="px-3 py-2 text-right font-medium">Slip</th>
                  <th className="pl-3 py-2 text-right font-medium">Filled</th>
                </tr>
              </thead>
              <tbody>
                {recentTrades.map((tr) => {
                  const realized = Number(tr.realized_pnl_usd ?? 0);
                  const sideUp = tr.side?.toUpperCase() === "BUY" || tr.side?.toLowerCase() === "long";
                  return (
                    <tr key={tr.id} className="border-t" style={{ borderColor: SAGE.BORDER }}>
                      <td className="py-2.5 pr-3 font-semibold text-slate-800">{tr.symbol}</td>
                      <td className="px-3 py-2.5 text-slate-600">{tr.agent_name}</td>
                      <td className="px-3 py-2.5">
                        <Chip tone={sideUp ? "pos" : "neg"}>{tr.side}</Chip>
                      </td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-600">{quantityText(tr.quantity)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-800">{price(tr.average_price)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums font-semibold" style={{ color: toneColor(realized) }}>
                        {signUsd(realized, 2)}
                      </td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{usd(Number(tr.exchange_fee_usd ?? 0), 2)}</td>
                      <td className="px-3 py-2.5 text-right tabular-nums text-slate-500">{usd(Number(tr.slippage_cost_usd ?? 0), 2)}</td>
                      <td className="pl-3 py-2.5 text-right tabular-nums text-slate-500">
                        <RelativeTime value={tr.created_at} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Tile>

      {/* ---------- AGENTS / FLEET ---------- */}
      <Tile>
        <div className="mb-3 flex items-center justify-between gap-3">
          <TileTitle>{t.overview.agents}</TileTitle>
          <span className="text-xs text-slate-500">{t.overview.livePaperState}</span>
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-4">
          {agents.map((agent) => {
            const birth = Number(agent.birth_capital_usd);
            const net = Number(agent.net_equity_usd);
            const ret = birth > 0 ? ((net / birth) - 1) * 100 : 0;
            const state = (agent.lifecycle_state || agent.status || "ACTIVE").toUpperCase();
            const stateLabel = lifecycleLabels[state] ?? state;
            const stateTone = lifecycleChipTone[state] ?? "neutral";

            return (
              <button
                type="button"
                key={agent.id}
                onClick={() => setSelectedAgent(agent)}
                className="flex w-full flex-col gap-2 rounded-xl border p-3 text-left transition-colors hover:bg-white"
                style={{ background: SAGE.SURFACE_ALT, borderColor: SAGE.BORDER }}
              >
                <div className="flex items-center justify-between gap-2">
                  {state === "ACTIVE" ? (
                    <CapabilityStatusLight capability={capabilityByLineage.get(agent.lineage)} />
                  ) : (
                    <Chip tone={stateTone}>{stateLabel}</Chip>
                  )}
                  <span className="text-xs tabular-nums text-slate-500">#{agent.agent_number}</span>
                </div>

                <div>
                  <div className="flex items-center gap-1.5">
                    <p className="truncate text-sm font-semibold text-slate-800" title={agentFullLabel(agent)}>
                      {agentDisplayName(agent)}
                    </p>
                    {agent.execution_halted && <Chip tone="neg">HALT</Chip>}
                    {agent.stalled && <Chip tone="warn">STALLED</Chip>}
                  </div>
                  <p className="truncate text-[11px] text-slate-400">{agentLineageLabel(agent)}</p>
                  {agent.parent_id && (
                    <p className="mt-0.5 truncate text-xs text-slate-500">
                      {t.overview.childOf} {agentFullLabelById.get(agent.parent_id) ?? `#${agentNumberById.get(agent.parent_id) ?? "?"}`}
                    </p>
                  )}
                  <p className="mt-0.5 text-sm font-semibold tabular-nums" style={{ color: toneColor(ret) }}>
                    {pct(ret)}
                  </p>
                </div>

                <div className="mt-1 grid grid-cols-2 gap-x-3 gap-y-2">
                  <div>
                    <Label>{t.overview.equity}</Label>
                    <p className="truncate text-xs font-medium tabular-nums text-slate-700">{money(agent.net_equity_usd)}</p>
                  </div>
                  <div>
                    <Label>{t.overview.drawdown}</Label>
                    <p className="text-xs font-medium tabular-nums text-slate-700">{optionalPct(agent.current_drawdown_pct)}</p>
                  </div>
                  <div>
                    <Label>{t.overview.riskCap}</Label>
                    <p className="text-xs font-medium tabular-nums text-slate-700">{multiplier(agent.risk_multiplier)}</p>
                  </div>
                  <div>
                    <Label>{t.overview.expectancy}</Label>
                    <p className="text-xs font-medium tabular-nums text-slate-700">{rValue(agent.expectancy_r)}</p>
                  </div>
                  <div>
                    <Label>{t.overview.episodes}</Label>
                    <p className="text-xs font-medium tabular-nums text-slate-700">{agent.completed_episodes ?? 0}</p>
                  </div>
                  <div>
                    <Label>{t.overview.children}</Label>
                    <p className="text-xs font-medium tabular-nums text-slate-700">{agent.reproduction_count}</p>
                  </div>
                </div>

                <div className="mt-1 text-xs text-slate-500">
                  {agent.last_trade_at ? (
                    <>
                      <span style={{ color: agent.last_trade_side === "BUY" ? SAGE.POS : SAGE.NEG }}>
                        {agent.last_trade_side ?? "TRADE"}
                      </span>
                      {" · "}
                      <RelativeTime value={agent.last_trade_at} />
                    </>
                  ) : (
                    "NO TRADES"
                  )}
                </div>
              </button>
            );
          })}
        </div>

        {!hasOverview && (
          <div className="mt-3 text-sm text-slate-500">
            {t.overview.backendUnavailable}
          </div>
        )}
      </Tile>

      {selectedAgent && (
        <div
          className="fixed inset-0 z-[80] flex items-center justify-center bg-slate-900/40 backdrop-blur-sm md:p-4"
          role="presentation"
          onMouseDown={() => setSelectedAgent(null)}
        >
          <section
            role="dialog"
            aria-modal="true"
            aria-label={`${selectedAgent.lineage} ${t.overview.agentDetails}`}
            onMouseDown={(e) => e.stopPropagation()}
            className="flex h-full w-full flex-col overflow-hidden pt-[env(safe-area-inset-top)] shadow-2xl md:block md:h-auto md:max-w-3xl md:rounded-2xl md:border md:pt-0"
            style={{ background: SAGE.PAGE, borderColor: SAGE.BORDER }}
          >
            {(() => {
              const state = (selectedAgent.lifecycle_state || selectedAgent.status || "ACTIVE").toUpperCase();
              const stateLabel = lifecycleLabels[state] ?? state;
              const stateTone = lifecycleChipTone[state] ?? "neutral";
              const birth = Number(selectedAgent.birth_capital_usd);
              const net = Number(selectedAgent.net_equity_usd);
              const ret = birth > 0 ? ((net / birth) - 1) * 100 : 0;
              const directChildNumbers = agents
                .filter((agent) => agent.parent_id === selectedAgent.id)
                .map((agent) => agent.agent_number)
                .sort((a, b) => a - b);

              const stripeColor =
                state === "ACTIVE" ? SAGE.POS
                : state === "DEAD" ? SAGE.NEG
                : state === "PROBATION" ? SAGE.AMBER
                : "#94a3b8";

              return (
                <>
                  {/* Colored top stripe */}
                  <div className="h-[3px] w-full" style={{ background: stripeColor }} />

                  <div className="min-h-0 flex-1 overflow-y-auto p-6 pb-[max(1.5rem,env(safe-area-inset-bottom))] md:max-h-[86vh] md:pb-6">
                    {/* Header */}
                    <div className="flex items-start justify-between gap-4">
                      <div>
                        <div className="flex flex-wrap items-center gap-2.5">
                          {state === "ACTIVE" && (
                            <CapabilityStatusLight
                              capability={capabilityByLineage.get(selectedAgent.lineage)}
                              size="lg"
                            />
                          )}
                          <h3 className="text-lg font-bold tracking-tight text-slate-800">{agentDisplayName(selectedAgent)}</h3>
                          <Chip tone="accent">#{selectedAgent.agent_number}</Chip>
                          <Chip tone={stateTone}>{stateLabel}</Chip>
                          {selectedAgent.execution_halted && <Chip tone="neg">HALT</Chip>}
                          {selectedAgent.stalled && <Chip tone="warn">STALLED</Chip>}
                        </div>
                        <p className="mt-0.5 text-xs text-slate-400">{agentLineageLabel(selectedAgent)}</p>
                        {selectedAgent.latest_lifecycle_reason && (
                          <p className="mt-1.5 text-xs text-slate-500">{selectedAgent.latest_lifecycle_reason}</p>
                        )}
                        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
                          <span>{t.overview.agentNumber} #{selectedAgent.agent_number}</span>
                          <span>{t.overview.birthDate} {birthDate(selectedAgent.born_at)}</span>
                          <span>
                            {selectedAgent.parent_id
                              ? `${t.overview.childOf} ${agentFullLabelById.get(selectedAgent.parent_id) ?? `#${agentNumberById.get(selectedAgent.parent_id) ?? "?"}`}`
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
                        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border text-slate-500 transition-colors hover:text-slate-800"
                        style={{ borderColor: SAGE.BORDER }}
                        aria-label={t.overview.close}
                      >
                        <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
                          <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round"/>
                        </svg>
                      </button>
                    </div>

                    {/* Big 3 */}
                    <div
                      className="mt-5 grid grid-cols-3 gap-3 rounded-2xl p-4"
                      style={{ background: SAGE.SURFACE_ALT }}
                    >
                      <div className="text-center">
                        <Label>{t.overview.equity}</Label>
                        <p className="mt-1 text-lg font-bold tabular-nums text-slate-800">{money(selectedAgent.net_equity_usd)}</p>
                      </div>
                      <div className="text-center" style={{ borderLeft: `1px solid ${SAGE.BORDER}`, borderRight: `1px solid ${SAGE.BORDER}` }}>
                        <Label>{t.overview.returnLabel}</Label>
                        <p className="mt-1 text-lg font-bold tabular-nums" style={{ color: toneColor(ret) }}>{pct(ret)}</p>
                        <div className="mx-auto mt-1.5 h-1 w-20 overflow-hidden rounded-full" style={{ background: SAGE.BORDER }}>
                          <div className="h-full rounded-full" style={{ width: `${Math.min(Math.abs(ret) * 10, 100)}%`, background: toneColor(ret) }} />
                        </div>
                      </div>
                      <div className="text-center">
                        <Label>{t.overview.drawdown}</Label>
                        <p className="mt-1 text-lg font-bold tabular-nums" style={{ color: SAGE.NEG }}>{pct(selectedAgent.current_drawdown_pct)}</p>
                      </div>
                    </div>

                    {/* Metric cards */}
                    <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
                      {([
                        [t.overview.birthCapital, money(selectedAgent.birth_capital_usd)],
                        [t.overview.peakEquity, money(selectedAgent.peak_net_equity_usd)],
                        [t.overview.riskCap, multiplier(selectedAgent.risk_multiplier)],
                        [t.overview.expectancy, rValue(selectedAgent.expectancy_r)],
                        [t.overview.episodes, String(selectedAgent.completed_episodes ?? 0)],
                        [t.overview.reliableEpisodes, `${selectedAgent.reliable_lifecycle_episodes ?? 0}/${selectedAgent.completed_episodes ?? 0}`],
                        ["10 ep", rValue(selectedAgent.expectancy_r_10)],
                        ["20 ep / 40 ep", `${rValue(selectedAgent.expectancy_r_20)} / ${rValue(selectedAgent.expectancy_r_40)}`],
                      ] as [string, string][]).map(([label, value]) => (
                        <div
                          key={label}
                          className="rounded-xl border px-3 py-2.5"
                          style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}
                        >
                          <Label>{label}</Label>
                          <p className="mt-0.5 text-sm font-semibold tabular-nums text-slate-800">{value}</p>
                        </div>
                      ))}
                    </div>

                    {/* Lifecycle status */}
                    <div
                      className="mt-4 rounded-2xl border p-4"
                      style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}
                    >
                      <Label>{t.overview.lifecycleStatus}</Label>
                      <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-2 text-xs">
                        {([
                          [t.overview.lifecyclePolicy, selectedAgent.lifecycle_policy_version ?? "—"],
                          [t.overview.riskPolicy, selectedAgent.risk_policy_version ?? "—"],
                          [t.overview.probationStarted, dateTime(selectedAgent.probation_started_at)],
                          [t.overview.probationEvidence, selectedAgent.probation_evidence_status ?? "—"],
                          [t.overview.reactivated, dateTime(selectedAgent.reactivated_at)],
                          [t.overview.recoveryEpisodes, String(selectedAgent.reactivation_completed_episodes ?? "—")],
                          [t.overview.haltReason, selectedAgent.execution_halt_reason ?? "—"],
                          [t.overview.deathReason, selectedAgent.death_reason ?? "—"],
                        ] as [string, string][]).map(([k, v]) => (
                          <div key={k} className="flex justify-between gap-2">
                            <dt className="text-slate-500">{k}</dt>
                            <dd className="text-right text-slate-700">{v}</dd>
                          </div>
                        ))}
                      </dl>
                    </div>

                    {/* Lifecycle history — timeline */}
                    <div className="mt-4">
                      <Label>{t.overview.lifecycleHistory}</Label>
                      {(selectedAgent.lifecycle_history ?? []).length === 0 ? (
                        <p className="mt-2 text-xs text-slate-500">{t.overview.noLifecycleTransitions}</p>
                      ) : (
                        <div className="relative mt-3 pl-5">
                          <div className="absolute left-[7px] top-2 bottom-2 w-px" style={{ background: SAGE.BORDER }} />
                          {(selectedAgent.lifecycle_history ?? []).map((item, i) => (
                            <div key={item.id} className={`relative mb-3 last:mb-0 ${i > 0 ? "opacity-70" : ""}`}>
                              <div
                                className="absolute -left-5 top-1.5 h-2.5 w-2.5 rounded-full"
                                style={{ background: i === 0 ? SAGE.ACCENT : SAGE.BORDER }}
                              />
                              <div
                                className="rounded-xl border px-3 py-2"
                                style={{ background: SAGE.SURFACE, borderColor: SAGE.BORDER }}
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <div className="flex items-center gap-1.5 text-xs">
                                    <span className="text-slate-500">{item.from_state ?? "—"}</span>
                                    <span className="text-slate-400">→</span>
                                    <span className="font-semibold text-slate-800">{item.to_state}</span>
                                  </div>
                                  <span className="text-xs text-slate-400">{dateTime(item.created_at)}</span>
                                </div>
                                <p className="mt-0.5 text-xs text-slate-500">{item.reason}</p>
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
    </div>
  );
}
