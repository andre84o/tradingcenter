"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";

import { useT } from "@/app/i18n/useT";

import { createClient } from "@/lib/supabase/client";
import { requireAccessToken } from "@/lib/supabase/access-token";
import { AdapterPreflightCard } from "./adapter-preflight-card";
import { ChallengerHistorySection } from "./challenger-history-section";
import { CapabilityCenterSection } from "./capability-center-section";
import { LearningAnalysisSection } from "./learning-analysis-section";
import { PaperExperimentsPanel } from "./paper-experiments-panel";
import { ResearchLearningSection } from "./research-learning-section";

type ResearchArea =
  | "walk-forward"
  | "experiments"
  | "challengers"
  | "analysis"
  | "learning"
  | "capabilities";

type DetailTab =
  | "resultat"
  | "perioder"
  | "jämförelse"
  | "trades"
  | "diagnostics";

type SummaryMetric = {
  windows?: number;
  compound_return_pct?: string | null;
  mean_return_pct?: string | null;
  positive_windows?: number;
  worst_max_drawdown_pct?: string | null;
  trade_count?: number;
  wins?: number;
  losses?: number;
  win_rate_pct?: string | null;
  profit_factor?: string | null;
};

type ResearchSummary = {
  window_count?: number;
  strategy?: SummaryMetric;
  buy_and_hold?: SummaryMetric;
  sma_trend?: SummaryMetric;
  paired_deltas?: {
    strategy_minus_buy_and_hold_mean_pct?: string | null;
    strategy_minus_sma_trend_mean_pct?: string | null;
  };
  historical_structure_cache?: {
    hit_rate_pct?: number | string | null;
    cache_hits?: number;
    cache_misses?: number;
  };
  research_kind?: string;
  return_pct?: string | null;
  max_drawdown_pct?: string | null;
  trade_count?: number;
  wins?: number;
  losses?: number;
  flats?: number;
  win_rate_pct?: string | null;
  mean_holding_minutes?: string | number | null;
  mean_allocation_pct?: string | number | null;
  policy_version?: string | null;
  direction_entries?: Record<string, number>;
  exit_reason_counts?: Record<string, number>;
  setup_rejection_counts?: Record<string, number>;
  setup_rejection_detail_counts?: Record<string, number>;
  total_entry_fees_usd?: string | number | null;
  total_exit_fees_usd?: string | number | null;
  total_slippage_cost_usd?: string | number | null;
  synthetic_short?: boolean;
};

type ResearchExperiment = {
  id: string;
  candidate_id?: string | null;
  name: string;
  experiment_type: "walk_forward" | "historical_backtest" | "strategy_experiment";
  status: "running" | "completed" | "failed" | "interrupted";
  symbol: string;
  lineage: string;
  strategy_type: string;
  mode: string;
  evaluation_start: string;
  evaluation_end: string;
  strategy_version?: string | null;
  window_count: number;
  summary: ResearchSummary;
  created_at: string;
  completed_at?: string | null;
};

type ResearchExperimentDetail = ResearchExperiment & {
  train_days?: number | null;
  test_days?: number | null;
  purge_minutes?: number | null;
  embargo_days?: number | null;
  benchmark_interval_minutes?: number | null;
  benchmark_sma_lookback?: number | null;
  structure_cache_mode?: string | null;
  config_snapshot?: Record<string, unknown>;
  error_metadata?: Record<string, unknown>;
  started_at: string;
  updated_at: string;
};

type ResearchWindow = {
  id: number;
  experiment_id: string;
  window_index: number;
  train_start: string;
  train_end: string;
  test_start: string;
  test_end: string;
  embargo_end: string;
  strategy_return_pct?: string | null;
  max_drawdown_pct?: string | null;
  trade_count: number;
  wins: number;
  losses: number;
  win_rate_pct?: string | null;
  profit_factor?: string | null;
  buy_hold_return_pct?: string | null;
  buy_hold_max_drawdown_pct?: string | null;
  sma_return_pct?: string | null;
  sma_max_drawdown_pct?: string | null;
  strategy_minus_buy_hold_pct?: string | null;
  strategy_minus_sma_pct?: string | null;
  trend_regime?: string | null;
  volatility_regime?: string | null;
  realized_bar_volatility_pct?: string | null;
  regime_metadata?: Record<string, unknown>;
  result?: Record<string, unknown>;
};

type RegimeRow = {
  key: string;
  trend: string;
  volatility: string;
  windows: number;
  trades: number;
  compoundReturn: number | null;
  meanReturn: number | null;
  drawdown: number | null;
  winRate: number | null;
  minusBuyHold: number | null;
  minusSma: number | null;
};

// ── Utilities ─────────────────────────────────────────────────────────────────

function numberValue(value: string | number | null | undefined) {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function experimentSummaryMetric(
  experiment: Pick<ResearchExperiment, "summary" | "window_count">,
): SummaryMetric {
  const summary = experiment.summary ?? {};
  if (summary.strategy) return summary.strategy;

  const returnPct = summary.return_pct ?? null;
  const returnValue = numberValue(returnPct);
  const wins = summary.wins ?? 0;
  const losses = summary.losses ?? 0;

  return {
    windows: summary.window_count ?? experiment.window_count,
    compound_return_pct: returnPct,
    mean_return_pct: returnPct,
    positive_windows: returnValue !== null && returnValue > 0 ? 1 : 0,
    worst_max_drawdown_pct: summary.max_drawdown_pct ?? null,
    trade_count: summary.trade_count ?? wins + losses,
    wins,
    losses,
    win_rate_pct: summary.win_rate_pct ?? null,
  };
}

function hasBenchmarkSummary(summary: ResearchSummary) {
  return Boolean(
    summary.buy_and_hold ||
    summary.sma_trend ||
    summary.paired_deltas
  );
}

function isDirectionalSwingExperiment(
  detail: ResearchExperimentDetail | null,
) {
  return Boolean(
    detail &&
      detail.experiment_type === "strategy_experiment" &&
      (
        detail.strategy_type === "directional_swing" ||
        detail.summary?.research_kind === "directional_swing"
      ),
  );
}

function objectValue(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function metricInput(value: unknown): string | number | null {
  return typeof value === "string" || typeof value === "number"
    ? value
    : null;
}

function money(value: string | number | null | undefined) {
  const parsed = numberValue(value);
  return parsed === null
    ? "—"
    : new Intl.NumberFormat("en-US", {
        style: "currency",
        currency: "USD",
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }).format(parsed);
}

function minutes(value: string | number | null | undefined) {
  const parsed = numberValue(value);
  return parsed === null ? "—" : `${parsed.toFixed(0)} min`;
}

function humanizeKey(value: string) {
  return value
    .replaceAll("_", " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function formatTradeTime(value: unknown) {
  if (typeof value !== "string" || !value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  }).format(date);
}

function directionalTrades(windows: ResearchWindow[]) {
  return windows.flatMap((window) => {
    const result = objectValue(window.result);
    const trades = result.trades;
    return Array.isArray(trades)
      ? trades.filter(
          (trade): trade is Record<string, unknown> =>
            Boolean(trade) &&
            typeof trade === "object" &&
            !Array.isArray(trade),
        )
      : [];
  });
}

function pct(value: string | number | null | undefined) {
  const parsed = numberValue(value);
  return parsed === null ? "—" : `${parsed.toFixed(2)}%`;
}

function plain(value: string | number | null | undefined, digits = 2) {
  const parsed = numberValue(value);
  return parsed === null ? "—" : parsed.toFixed(digits);
}

function RowNameTip({ label, tip }: { label: string; tip: string }) {
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);
  const ref = useRef<SVGSVGElement>(null);
  return (
    <span className="inline-flex items-center gap-1">
      {label}
      <svg
        ref={ref}
        viewBox="0 0 12 12"
        className="h-2.5 w-2.5 shrink-0 cursor-default text-slate-600"
        fill="none"
        onMouseEnter={() => {
          if (!ref.current) return;
          const r = ref.current.getBoundingClientRect();
          setPos({ x: r.left + r.width / 2, y: r.top });
        }}
        onMouseLeave={() => setPos(null)}
      >
        <circle cx="6" cy="6" r="5" stroke="currentColor" strokeWidth="1.2" />
        <path d="M6 5.5v3M6 4h.01" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
      </svg>
      {pos && (
        <div
          className="pointer-events-none fixed z-[9999] max-w-[220px] rounded-xl border border-black/10 bg-white px-3 py-2 text-[11px] leading-relaxed text-gray-800 shadow-xl"
          style={{ left: pos.x, top: pos.y - 8, transform: "translate(-50%, -100%)" }}
        >
          {tip}
        </div>
      )}
    </span>
  );
}

function ThTip({ label, tip }: { label: string; tip: string }) {
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);
  const ref = useRef<HTMLTableCellElement>(null);
  return (
    <th
      ref={ref}
      className="px-3 py-2.5 font-medium cursor-default select-none"
      onMouseEnter={() => {
        if (!ref.current) return;
        const r = ref.current.getBoundingClientRect();
        setPos({ x: r.left + r.width / 2, y: r.bottom });
      }}
      onMouseLeave={() => setPos(null)}
    >
      <span className="inline-flex items-center gap-1">
        {label}
        <svg viewBox="0 0 12 12" className="h-2.5 w-2.5 shrink-0 text-slate-600" fill="none">
          <circle cx="6" cy="6" r="5" stroke="currentColor" strokeWidth="1.2" />
          <path d="M6 5.5v3M6 4h.01" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
        </svg>
      </span>
      {pos && (
        <div
          className="pointer-events-none fixed z-[9999] max-w-[220px] rounded-xl border border-black/10 bg-white px-3 py-2 text-[11px] leading-relaxed text-gray-800 shadow-xl"
          style={{ left: pos.x, top: pos.y + 6, transform: "translateX(-50%)" }}
        >
          {tip}
        </div>
      )}
    </th>
  );
}

function formatRunDate(iso: string) {
  return new Intl.DateTimeFormat("sv-SE", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
  }).format(new Date(iso));
}

function dateRange(start: string, end: string) {
  const fmt = (v: string) =>
    new Intl.DateTimeFormat("en-GB", { year: "numeric", month: "short", day: "2-digit", timeZone: "UTC" }).format(new Date(v));
  return `${fmt(start)} – ${fmt(end)}`;
}

function statusDot(status: ResearchExperiment["status"]) {
  if (status === "completed")   return "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]";
  if (status === "running")     return "bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.45)]";
  if (status === "interrupted") return "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.4)]";
  return "bg-rose-500 shadow-[0_0_5px_2px_rgba(244,63,94,0.4)]";
}

function returnColor(value: string | number | null | undefined) {
  const n = numberValue(value);
  if (n === null) return "text-slate-300";
  return n >= 0 ? "text-emerald-300" : "text-rose-300";
}

function returnBarWidth(value: string | number | null | undefined) {
  const n = Math.abs(numberValue(value) ?? 0);
  return `${Math.min(n * 4, 100)}%`;
}

function statusClass(status: ResearchExperiment["status"]) {
  if (status === "completed")   return "border-emerald-300/20 bg-emerald-300/[0.08] text-emerald-200";
  if (status === "running")     return "border-cyan-300/20 bg-cyan-300/[0.08] text-cyan-100";
  if (status === "interrupted") return "border-amber-300/20 bg-amber-300/[0.08] text-amber-100";
  return "border-rose-300/20 bg-rose-300/[0.08] text-rose-100";
}

function aggregateRegimes(windows: ResearchWindow[]): RegimeRow[] {
  const groups = new Map<string, ResearchWindow[]>();
  for (const window of windows) {
    const trend = window.trend_regime || "unclassified";
    const volatility = window.volatility_regime || "unclassified";
    const key = `${trend}:${volatility}`;
    const current = groups.get(key) ?? [];
    current.push(window);
    groups.set(key, current);
  }
  return Array.from(groups.entries())
    .map(([key, rows]) => {
      const returns = rows.map((r) => numberValue(r.strategy_return_pct)).filter((v): v is number => v !== null);
      const drawdowns = rows.map((r) => numberValue(r.max_drawdown_pct)).filter((v): v is number => v !== null);
      const buyDeltas = rows.map((r) => numberValue(r.strategy_minus_buy_hold_pct)).filter((v): v is number => v !== null);
      const smaDeltas = rows.map((r) => numberValue(r.strategy_minus_sma_pct)).filter((v): v is number => v !== null);
      const wins = rows.reduce((s, r) => s + r.wins, 0);
      const losses = rows.reduce((s, r) => s + r.losses, 0);
      const completed = wins + losses;
      const [trend, volatility] = key.split(":");
      return {
        key, trend, volatility,
        windows: rows.length,
        trades: rows.reduce((s, r) => s + r.trade_count, 0),
        compoundReturn: returns.length > 0 ? (returns.reduce((g, v) => g * (1 + v / 100), 1) - 1) * 100 : null,
        meanReturn: returns.length > 0 ? returns.reduce((s, v) => s + v, 0) / returns.length : null,
        drawdown: drawdowns.length > 0 ? Math.max(...drawdowns) : null,
        winRate: completed > 0 ? (wins / completed) * 100 : null,
        minusBuyHold: buyDeltas.length > 0 ? buyDeltas.reduce((s, v) => s + v, 0) / buyDeltas.length : null,
        minusSma: smaDeltas.length > 0 ? smaDeltas.reduce((s, v) => s + v, 0) / smaDeltas.length : null,
      };
    })
    .sort((a, b) => a.key.localeCompare(b.key));
}

function Metric({ label, value, hint, tooltip, valueColor }: {
  label: string; value: string | number; hint?: string; tooltip?: string; valueColor?: string;
}) {
  return (
    <div className="glass-card glass-card-static relative px-4 py-3">
      <div className="flex items-center gap-1.5">
        <p className="text-[9px] font-semibold uppercase tracking-[0.16em] text-slate-500">{label}</p>
        {tooltip && <span className="flex h-3 w-3 shrink-0 cursor-default items-center justify-center rounded-full border border-white/[0.10] text-[7px] text-slate-500">?</span>}
      </div>
      <p className={`mt-1.5 text-xl font-bold tabular-nums tracking-tight ${valueColor ?? "text-white"}`}>{value}</p>
      {hint ? <p className="mt-0.5 text-[10px] text-slate-500">{hint}</p> : null}
    </div>
  );
}

function CountBreakdownCard({
  title,
  values,
}: {
  title: string;
  values: Record<string, number> | undefined;
}) {
  const rows = Object.entries(values ?? {}).sort((a, b) => b[1] - a[1]);
  return (
    <div className="glass-card glass-card-static p-4">
      <p className="text-[9px] font-semibold uppercase tracking-[0.16em] text-slate-500">
        {title}
      </p>
      {rows.length === 0 ? (
        <p className="mt-3 text-xs text-slate-500">No recorded values.</p>
      ) : (
        <div className="mt-3 space-y-2">
          {rows.map(([key, value]) => (
            <div key={key} className="flex items-center justify-between gap-3 text-xs">
              <span className="min-w-0 truncate text-slate-300">
                {humanizeKey(key)}
              </span>
              <span className="shrink-0 font-semibold tabular-nums text-white">
                {value}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function DirectionalResultPanel({
  detail,
  apiUrl,
}: {
  detail: ResearchExperimentDetail;
  apiUrl: string;
}) {
  const summary = detail.summary ?? {};
  const strategy = experimentSummaryMetric(detail);
  const entryFees = numberValue(summary.total_entry_fees_usd) ?? 0;
  const exitFees = numberValue(summary.total_exit_fees_usd) ?? 0;
  const totalFees =
    summary.total_entry_fees_usd == null &&
    summary.total_exit_fees_usd == null
      ? null
      : entryFees + exitFees;

  return (
    <>
      <p className="text-[11px] leading-relaxed text-slate-500">
        Single-window directional research. Trade-level evidence and strategy
        diagnostics are separated into dedicated tabs instead of showing empty
        walk-forward benchmark fields.
      </p>
      <div className="grid gap-2 grid-cols-2 sm:grid-cols-4">
        <Metric
          label="Total return"
          value={pct(strategy.compound_return_pct)}
          valueColor={returnColor(strategy.compound_return_pct)}
        />
        <Metric label="Win rate" value={pct(strategy.win_rate_pct)} />
        <Metric
          label="Max drawdown"
          value={pct(strategy.worst_max_drawdown_pct)}
          valueColor={
            numberValue(strategy.worst_max_drawdown_pct) === null
              ? "text-slate-300"
              : "text-rose-300"
          }
        />
        <Metric label="Trades" value={strategy.trade_count ?? 0} />
      </div>
      <div className="grid gap-2 grid-cols-2 sm:grid-cols-4">
        <Metric
          label="Mean holding"
          value={minutes(summary.mean_holding_minutes)}
        />
        <Metric
          label="Mean allocation"
          value={pct(summary.mean_allocation_pct)}
        />
        <Metric label="Fees" value={money(totalFees)} />
        <Metric
          label="Slippage"
          value={money(summary.total_slippage_cost_usd)}
        />
      </div>
      <AdapterPreflightCard apiUrl={apiUrl} experimentId={detail.id} />
    </>
  );
}

function DirectionalTradesPanel({
  windows,
}: {
  windows: ResearchWindow[];
}) {
  const trades = directionalTrades(windows);

  return (
    <div className="overflow-hidden rounded-xl border border-white/[0.07]">
      <div className="border-b border-white/[0.07] px-4 py-3">
        <h3 className="text-sm font-semibold text-white">Trades</h3>
        <p className="mt-0.5 text-[11px] text-slate-500">
          Persisted trade outcomes from this strategy experiment.
        </p>
      </div>
      {trades.length === 0 ? (
        <p className="px-4 py-6 text-xs text-slate-500">
          No persisted trades are available for this experiment.
        </p>
      ) : (
        <div className="max-h-[360px] overflow-auto [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.08)_transparent]">
          <table className="w-full min-w-[720px] text-left text-xs">
            <thead className="sticky top-0 bg-[rgba(4,12,28,0.97)] text-slate-500">
              <tr>
                <th className="px-3 py-2.5 font-medium">#</th>
                <th className="px-3 py-2.5 font-medium">Direction</th>
                <th className="px-3 py-2.5 font-medium">Opened</th>
                <th className="px-3 py-2.5 font-medium">Closed</th>
                <th className="px-3 py-2.5 font-medium">Return</th>
                <th className="px-3 py-2.5 font-medium">PnL</th>
                <th className="px-3 py-2.5 font-medium">Exit reason</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.05]">
              {trades.map((trade, index) => {
                const returnPct = metricInput(trade.net_return_pct);
                const direction = String(trade.direction ?? "—");
                return (
                  <tr key={`${String(trade.opened_at ?? index)}-${index}`} className="hover:bg-white/[0.025]">
                    <td className="px-3 py-2.5 text-slate-600">{index + 1}</td>
                    <td className="px-3 py-2.5 font-semibold uppercase text-slate-200">
                      {direction}
                    </td>
                    <td className="px-3 py-2.5 tabular-nums text-slate-400">
                      {formatTradeTime(trade.opened_at)}
                    </td>
                    <td className="px-3 py-2.5 tabular-nums text-slate-400">
                      {formatTradeTime(trade.closed_at)}
                    </td>
                    <td className={`px-3 py-2.5 font-semibold tabular-nums ${returnColor(returnPct)}`}>
                      {pct(returnPct)}
                    </td>
                    <td className="px-3 py-2.5 tabular-nums text-slate-300">
                      {money(metricInput(trade.net_pnl_usd))}
                    </td>
                    <td className="px-3 py-2.5 text-slate-400">
                      {trade.exit_reason
                        ? humanizeKey(String(trade.exit_reason))
                        : "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function DirectionalDiagnosticsPanel({
  detail,
}: {
  detail: ResearchExperimentDetail;
}) {
  const summary = detail.summary ?? {};
  const rejectionValues =
    summary.setup_rejection_detail_counts &&
    Object.keys(summary.setup_rejection_detail_counts).length > 0
      ? summary.setup_rejection_detail_counts
      : summary.setup_rejection_counts;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-[10px] text-slate-500">
        {summary.policy_version ? (
          <span className="rounded-full border border-white/[0.08] bg-white/[0.025] px-2.5 py-1">
            {summary.policy_version}
          </span>
        ) : null}
        {summary.synthetic_short ? (
          <span className="rounded-full border border-amber-300/15 bg-amber-300/[0.05] px-2.5 py-1 text-amber-100">
            Synthetic short research
          </span>
        ) : null}
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <CountBreakdownCard
          title="Entry directions"
          values={summary.direction_entries}
        />
        <CountBreakdownCard
          title="Exit reasons"
          values={summary.exit_reason_counts}
        />
        <CountBreakdownCard
          title="Setup rejections"
          values={rejectionValues}
        />
      </div>
    </div>
  );
}

function EmptyState({ title, body }: { title: string; body: string }) {
  return (
    <div className="glass-panel flex min-h-64 items-center justify-center p-8 text-center">
      <div className="max-w-lg">
        <p className="text-sm font-semibold text-white">{title}</p>
        <p className="mt-2 text-sm leading-6 text-slate-300">{body}</p>
      </div>
    </div>
  );
}

// ── Experiment Popup ───────────────────────────────────────────────────────────

function ExperimentPopup({
  detail,
  windows,
  loading,
  detailTab,
  onTabChange,
  apiUrl,
  onClose,
}: {
  detail: ResearchExperimentDetail | null;
  windows: ResearchWindow[];
  loading: boolean;
  detailTab: DetailTab;
  onTabChange: (tab: DetailTab) => void;
  apiUrl: string;
  onClose: () => void;
}) {
  const t = useT();
  const summary = detail?.summary ?? {};
  const strategy = detail ? experimentSummaryMetric(detail) : {};
  const buyHold = summary.buy_and_hold ?? {};
  const sma = summary.sma_trend ?? {};
  const deltas = summary.paired_deltas ?? {};
  const directional = isDirectionalSwingExperiment(detail);
  const hasBenchmarkComparison = hasBenchmarkSummary(summary);

  // Close on Escape
  useEffect(() => {
    function onKey(e: KeyboardEvent) { if (e.key === "Escape") onClose(); }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  const tabs: Array<{ id: DetailTab; label: string }> = directional
    ? [
        { id: "resultat", label: "Results" },
        { id: "trades", label: "Trades" },
        { id: "diagnostics", label: "Diagnostics" },
      ]
    : [
        { id: "resultat", label: t.research.detail.tabs.resultat },
        { id: "perioder", label: t.research.detail.tabs.perioder },
        ...(hasBenchmarkComparison
          ? [{ id: "jämförelse" as DetailTab, label: t.research.detail.tabs.jamforelse }]
          : []),
      ];

  const stripeColor = detail?.status === "completed"
    ? "linear-gradient(90deg,transparent,rgba(52,211,153,0.8),rgba(34,211,238,0.6),transparent)"
    : detail?.status === "running"
    ? "linear-gradient(90deg,transparent,rgba(34,211,238,0.8),rgba(52,211,153,0.5),transparent)"
    : detail?.status === "interrupted"
    ? "linear-gradient(90deg,transparent,rgba(251,191,36,0.7),rgba(252,211,77,0.5),transparent)"
    : "linear-gradient(90deg,transparent,rgba(244,63,94,0.7),rgba(251,113,133,0.5),transparent)";

  return (
    <div
      className="fixed inset-0 z-[80] flex items-center justify-center bg-black/70 p-4 backdrop-blur-md"
      onMouseDown={onClose}
    >
      <div
        className="w-full max-w-3xl overflow-hidden rounded-3xl shadow-[0_0_60px_rgba(52,211,153,0.10),0_32px_80px_rgba(0,0,0,0.6)]"
        style={{ border: "1px solid rgba(52,211,153,0.18)", background: "linear-gradient(160deg,rgba(5,20,40,0.97),rgba(2,12,28,0.99))" }}
        onMouseDown={(e) => e.stopPropagation()}
      >
        {/* Colored top stripe */}
        <div className="h-[3px] w-full" style={{ background: stripeColor }} />

        <div className="flex max-h-[80vh] min-h-0 flex-col">
          {/* Header */}
          <div className="shrink-0 flex items-start justify-between gap-4 px-6 pt-5 pb-4">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <p className="eyebrow">{detail?.experiment_type?.replaceAll("_", " ") ?? "walk forward"}</p>
                {detail && (
                  <span className={`rounded-full border px-2 py-0.5 text-[9px] font-semibold uppercase tracking-[0.10em] ${statusClass(detail.status)}`}>
                    {detail.status}
                  </span>
                )}
              </div>
              <h3 className="mt-1 truncate text-xl font-bold tracking-tight text-white">{detail?.lineage ?? "—"}</h3>
              <div className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-xs text-slate-400">
                <span>{detail?.symbol ?? "—"}</span>
                {detail && <span>{dateRange(detail.evaluation_start, detail.evaluation_end)}</span>}
                {detail?.strategy_type && <span>{detail.strategy_type}</span>}
                {detail?.mode && <span className="uppercase">{detail.mode}</span>}
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-white/[0.15] text-slate-400 transition hover:border-white/30 hover:text-white"
              aria-label="Close"
            >
              <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
                <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
              </svg>
            </button>
          </div>

          {/* Tab bar */}
          <div className="shrink-0 flex gap-0.5 border-b border-white/[0.07] px-6">
            {tabs.map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => onTabChange(tab.id)}
                className={
                  "relative px-3 py-2.5 text-xs font-medium transition-colors " +
                  (detailTab === tab.id ? "text-white" : "text-slate-500 hover:text-slate-300")
                }
              >
                {tab.label}
                {detailTab === tab.id && (
                  <span className="absolute bottom-0 left-2 right-2 h-[2px] rounded-full bg-cyan-400/70" />
                )}
              </button>
            ))}
          </div>

          {/* Content */}
          <div className="min-h-0 flex-1 overflow-y-auto space-y-4 p-6 pt-4 [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.08)_transparent]">
          {loading || !detail ? (
            <div className="flex items-center justify-center py-16">
              <p className="text-xs text-slate-500">{t.research.status.loadingExperiment}</p>
            </div>
          ) : (
            <>
              {detailTab === "resultat" && (
                directional ? (
                  <DirectionalResultPanel detail={detail} apiUrl={apiUrl} />
                ) : (
                  <>
                    <p className="text-[11px] text-slate-500">
                      {t.research.detail.summaryPre}
                      <span className="font-semibold text-slate-300">
                        {strategy.positive_windows ?? 0}{t.research.detail.summaryOf}{summary.window_count ?? detail.window_count}
                      </span>
                      {t.research.detail.summarySuffix}
                      <span className={returnColor(strategy.mean_return_pct)}>{pct(strategy.mean_return_pct)}</span>
                      {t.research.detail.summaryEnd}
                    </p>
                    <div className="grid gap-2 grid-cols-2 sm:grid-cols-4">
                      <Metric label={t.research.detail.metrics.totalReturn}        value={pct(strategy.compound_return_pct)}      valueColor={returnColor(strategy.compound_return_pct)}      tooltip={t.research.detail.tooltips.totalReturn} />
                      <Metric label={t.research.detail.metrics.winRate}            value={pct(strategy.win_rate_pct)}             tooltip={t.research.detail.tooltips.winRate} />
                      <Metric label={t.research.detail.metrics.maxLoss}            value={pct(strategy.worst_max_drawdown_pct)}   valueColor={returnColor(strategy.worst_max_drawdown_pct)}   tooltip={t.research.detail.tooltips.maxLoss} />
                      <Metric label={t.research.detail.metrics.profitablePeriods}  value={`${strategy.positive_windows ?? 0} / ${summary.window_count ?? detail.window_count}`} hint={t.research.detail.metrics.profitablePeriodsHint} />
                    </div>
                    <AdapterPreflightCard apiUrl={apiUrl} experimentId={detail.id} />
                  </>
                )
              )}

              {detailTab === "trades" && directional && (
                <DirectionalTradesPanel windows={windows} />
              )}

              {detailTab === "diagnostics" && directional && (
                <DirectionalDiagnosticsPanel detail={detail} />
              )}

              {detailTab === "perioder" && (
                <div className="overflow-hidden rounded-xl border border-white/[0.07]">
                  <div className="overflow-y-auto max-h-80 [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.08)_transparent]">
                    <table className="w-full text-left text-xs">
                      <thead className="sticky top-0 bg-[rgba(4,12,28,0.96)] text-slate-500 border-b border-white/[0.07]">
                        <tr>
                          {[t.research.detail.perioder.cols.num, t.research.detail.perioder.cols.date, t.research.detail.perioder.cols.ret, t.research.detail.perioder.cols.trades, t.research.detail.perioder.cols.wonLost].map((h) => (
                            <th key={h} className="px-3 py-2 font-medium">{h}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/[0.05]">
                        {windows.map((w) => (
                          <tr key={w.id} className="hover:bg-white/[0.025]">
                            <td className="px-3 py-2 text-slate-600">{w.window_index}</td>
                            <td className="px-3 py-2 text-slate-400">{dateRange(w.test_start, w.test_end)}</td>
                            <td className={`px-3 py-2 font-semibold tabular-nums ${returnColor(w.strategy_return_pct)}`}>{pct(w.strategy_return_pct)}</td>
                            <td className="px-3 py-2 tabular-nums text-slate-400">{w.trade_count}</td>
                            <td className="px-3 py-2 tabular-nums">
                              <span className="text-emerald-300">{w.wins}</span>
                              <span className="text-slate-600"> / </span>
                              <span className="text-rose-300">{w.losses}</span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {detailTab === "jämförelse" && (
                <div className="overflow-hidden rounded-xl border border-white/[0.07]">
                  {/* Desktop */}
                  <table className="hidden w-full text-left text-xs sm:table">
                    <thead className="bg-white/[0.02] text-slate-500 border-b border-white/[0.07]">
                      <tr>
                        <th className="px-3 py-2 font-medium" />
                        <ThTip label={t.research.detail.jamforelse.cols.totalReturn} tip={t.research.detail.jamforelse.colTips.totalReturn} />
                        <ThTip label={t.research.detail.jamforelse.cols.winRate}    tip={t.research.detail.jamforelse.colTips.winRate} />
                        <ThTip label={t.research.detail.jamforelse.cols.maxLoss}    tip={t.research.detail.jamforelse.colTips.maxLoss} />
                        <ThTip label={t.research.detail.jamforelse.cols.advantage}  tip={t.research.detail.jamforelse.colTips.advantage} />
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-white/[0.05]">
                      {[
                        { name: t.research.detail.jamforelse.rows.strategy, tip: null,                                              data: strategy, rawDelta: null },
                        { name: t.research.detail.jamforelse.rows.buyHold,  tip: t.research.detail.jamforelse.rowTips.buyHold,  data: buyHold,  rawDelta: deltas.strategy_minus_buy_and_hold_mean_pct ?? null },
                        { name: t.research.detail.jamforelse.rows.smaTrend, tip: t.research.detail.jamforelse.rowTips.smaTrend, data: sma,      rawDelta: deltas.strategy_minus_sma_trend_mean_pct ?? null },
                      ].map((row) => (
                        <tr key={row.name} className="hover:bg-white/[0.02]">
                          <td className="px-3 py-2 font-semibold text-slate-200">{row.tip ? <RowNameTip label={row.name} tip={row.tip} /> : row.name}</td>
                          <td className={`px-3 py-2 font-semibold tabular-nums ${returnColor(row.data.compound_return_pct)}`}>{pct(row.data.compound_return_pct)}</td>
                          <td className="px-3 py-2 tabular-nums text-slate-400">{pct(row.data.win_rate_pct)}</td>
                          <td className="px-3 py-2 tabular-nums text-slate-400">{pct(row.data.worst_max_drawdown_pct)}</td>
                          <td className={`px-3 py-2 tabular-nums ${row.rawDelta === null ? "text-slate-600" : returnColor(row.rawDelta)}`}>{row.rawDelta === null ? "—" : pct(row.rawDelta)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {/* Mobile */}
                  <div className="sm:hidden divide-y divide-white/[0.05]">
                    {[
                      { name: t.research.detail.jamforelse.rows.strategy, tip: null,                                              data: strategy, rawDelta: null },
                      { name: t.research.detail.jamforelse.rows.buyHold,  tip: t.research.detail.jamforelse.rowTips.buyHold,  data: buyHold,  rawDelta: deltas.strategy_minus_buy_and_hold_mean_pct ?? null },
                      { name: t.research.detail.jamforelse.rows.smaTrend, tip: t.research.detail.jamforelse.rowTips.smaTrend, data: sma,      rawDelta: deltas.strategy_minus_sma_trend_mean_pct ?? null },
                    ].map((row) => (
                      <div key={row.name} className="px-4 py-3">
                        <div className="flex items-center justify-between gap-2 mb-1">
                          <span className="text-[11px] font-semibold text-slate-200">{row.name}</span>
                          <span className={`text-[11px] font-semibold tabular-nums ${returnColor(row.data.compound_return_pct)}`}>{pct(row.data.compound_return_pct)}</span>
                        </div>
                        <div className="flex items-center gap-3 text-[10px] text-slate-500">
                          <span>W% {pct(row.data.win_rate_pct)}</span>
                          <span>DD {pct(row.data.worst_max_drawdown_pct)}</span>
                          {row.rawDelta !== null && <span className={returnColor(row.rawDelta)}>Fördel {pct(row.rawDelta)}</span>}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          )}
          </div>
        </div>
      </div>
    </div>
  );
}

// ── Walk-forward List ──────────────────────────────────────────────────────────

const FETCH_LIMIT = 20;

// Module-level cache — survives navigation, never expires
// Background refresh updates it silently whenever the component mounts
let wfListCache: {
  items: ResearchExperiment[];
  offset: number;
  hasMore: boolean;
} | null = null;

function WalkForwardList({ apiUrl }: { apiUrl: string }) {
  const t = useT();
  const supabase = useMemo(() => createClient(), []);

  // Always initialise from cache — no loading flash on return visits
  const [items, setItems] = useState<ResearchExperiment[]>(wfListCache?.items ?? []);
  const [apiOffset, setApiOffset] = useState(wfListCache?.offset ?? 0);
  const [hasMore, setHasMore] = useState(wfListCache?.hasMore ?? true);
  const [listLoading, setListLoading] = useState(!wfListCache); // only true on very first load
  const [listError, setListError] = useState("");
  const loadingRef = useRef(false);

  // Popup state
  const [popupId, setPopupId] = useState<string | null>(null);
  const [popupDetail, setPopupDetail] = useState<ResearchExperimentDetail | null>(null);
  const [popupWindows, setPopupWindows] = useState<ResearchWindow[]>([]);
  const [popupTab, setPopupTab] = useState<DetailTab>("resultat");
  const [popupLoading, setPopupLoading] = useState(false);
  const detailCacheRef = useRef(new Map<string, { detail: ResearchExperimentDetail; windows: ResearchWindow[]; loadedAt: number }>());

  // Sentinel for infinite scroll
  const sentinelRef = useRef<HTMLDivElement>(null);
  const scrollContainerRef = useRef<HTMLDivElement>(null);

  async function fetchPage(offset: number, silent = false) {
    if (loadingRef.current) return;
    if (!apiUrl) {
      setListError("Trading API URL is not configured");
      setListLoading(false);
      return;
    }
    loadingRef.current = true;
    if (!silent) setListLoading(true);
    try {
      const token = await requireAccessToken(supabase);
      const res = await fetch(
        `${apiUrl}/v1/research/experiments?experiment_type=walk_forward&limit=${FETCH_LIMIT}&offset=${offset}`,
        { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" },
      );
      if (!res.ok) throw new Error("Could not load experiments");
      const payload = (await res.json()) as { experiments: ResearchExperiment[] };
      const batch = payload.experiments ?? [];
      const nextItems = offset === 0 ? batch : [...(wfListCache?.items ?? []), ...batch];
      const nextOffset = offset + (payload.experiments?.length ?? 0);
      const nextHasMore = (payload.experiments?.length ?? 0) >= FETCH_LIMIT;
      wfListCache = { items: nextItems, offset: nextOffset, hasMore: nextHasMore };
      setItems(nextItems);
      setApiOffset(nextOffset);
      setHasMore(nextHasMore);
    } catch (e) {
      setListError(e instanceof Error ? e.message : "Error loading experiments");
    } finally {
      loadingRef.current = false;
      setListLoading(false);
    }
  }

  useEffect(() => {
    // If cache exists: silent background refresh. If not: show loading.
    fetchPage(0, !!wfListCache);
  }, [apiUrl]);

  // IntersectionObserver on sentinel inside the scroll container
  useEffect(() => {
    const sentinel = sentinelRef.current;
    const root = scrollContainerRef.current;
    if (!sentinel || !root) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting && hasMore && !loadingRef.current) {
          fetchPage(apiOffset);
        }
      },
      { root, threshold: 0.1 },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [hasMore, apiOffset]);

  async function openExperiment(id: string) {
    setPopupId(id);
    setPopupTab("resultat");
    setPopupDetail(null);
    setPopupWindows([]);

    const cached = detailCacheRef.current.get(id);
    if (cached && Date.now() - cached.loadedAt < 60_000) {
      setPopupDetail(cached.detail);
      setPopupWindows(cached.windows);
      return;
    }

    setPopupLoading(true);
    try {
      const token = await requireAccessToken(supabase);
      const [detailRes, windowsRes] = await Promise.all([
        fetch(`${apiUrl}/v1/research/experiments/${id}`,         { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" }),
        fetch(`${apiUrl}/v1/research/experiments/${id}/windows`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" }),
      ]);
      if (!detailRes.ok || !windowsRes.ok) throw new Error("Could not load experiment details");
      const nextDetail  = (await detailRes.json())   as ResearchExperimentDetail;
      const nextWindows = ((await windowsRes.json()) as { windows: ResearchWindow[] }).windows ?? [];
      detailCacheRef.current.set(id, { detail: nextDetail, windows: nextWindows, loadedAt: Date.now() });
      setPopupDetail(nextDetail);
      setPopupWindows(nextWindows);
    } catch (e) {
      setListError(e instanceof Error ? e.message : "Could not load experiment");
    } finally {
      setPopupLoading(false);
    }
  }

  function closePopup() {
    setPopupId(null);
    setPopupDetail(null);
    setPopupWindows([]);
  }

  return (
    <div className="flex flex-col gap-4">
      {listError && (
        <div className="rounded-2xl border border-rose-300/20 bg-rose-300/[0.06] px-4 py-3 text-xs text-rose-200">
          {listError}
        </div>
      )}

      {/* List container — always rendered so cached data shows immediately */}
      <div className="overflow-hidden rounded-2xl border border-white/[0.07] bg-black/20 shadow-[0_20px_80px_rgba(0,0,0,1),0_8px_30px_rgba(0,0,0,0.8),0_0_0_1px_rgba(255,255,255,0.22),0_0_50px_rgba(255,255,255,0.14)]">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.06] px-4 py-2.5">
          <p className="text-[9px] font-semibold uppercase tracking-[0.16em] text-slate-500">
            {t.research.list.walkForwardTitle}
          </p>
          <div className="flex items-center gap-2">
            <span className="text-[9px] text-slate-600">{items.length}{hasMore ? "+" : ""}</span>
            <button
              type="button"
              onClick={() => fetchPage(0, false)}
              disabled={listLoading}
              className="flex h-5 w-5 items-center justify-center rounded-md text-slate-600 transition-all hover:text-slate-300 disabled:opacity-40"
            >
              <svg
                viewBox="0 0 16 16"
                className={`h-3 w-3 transition-transform duration-500 ${listLoading ? "animate-spin" : ""}`}
                fill="none"
              >
                <path d="M13.5 8A5.5 5.5 0 1 1 10 3.07" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
                <path d="M10 1v2.5H12.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </div>
        </div>

        {/* Column labels — desktop */}
        <div className="hidden items-center gap-3 border-b border-white/[0.04] px-4 py-1.5 text-[9px] font-medium uppercase tracking-[0.14em] text-slate-600 sm:flex">
          <span className="h-1.5 w-1.5 shrink-0" />
          <span className="flex-1 min-w-0">Strategy</span>
          <div className="flex shrink-0 items-center gap-5">
            <span className="w-[4.5rem] text-right">Return</span>
            <span className="w-14" />
            <span className="w-10 text-right">Win%</span>
            <span className="w-6 text-center">Per.</span>
            <span className="w-[4.5rem] text-right">Date</span>
          </div>
        </div>
        {/* Column labels — mobile */}
        <div className="grid grid-cols-[1fr_auto] gap-x-3 border-b border-white/[0.04] px-4 py-1.5 text-[9px] font-medium uppercase tracking-[0.14em] text-slate-600 sm:hidden">
          <span>Strategy</span>
          <span className="text-right">Return</span>
        </div>

        {/* Scrollable list */}
        <div
          ref={scrollContainerRef}
          className="overflow-y-auto h-[calc(100svh-220px)] [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.07)_transparent]"
        >
          {/* First-time loading — only when cache is empty */}
          {listLoading && items.length === 0 && (
            <div className="flex items-center justify-center py-10">
              <span className="text-[10px] text-slate-600">{t.research.status.loading}</span>
            </div>
          )}

          {/* Empty state — no runs exist */}
          {!listLoading && items.length === 0 && (
            <div className="flex items-center justify-center py-10">
              <span className="text-[10px] text-slate-600">{t.research.status.noWalkForward}</span>
            </div>
          )}

          {items.map((exp) => {
            const ret     = exp.summary?.strategy?.compound_return_pct;
            const winRate = exp.summary?.strategy?.win_rate_pct;
            const retVal  = numberValue(ret) ?? 0;
            const dateStr = exp.completed_at ? formatRunDate(exp.completed_at) : formatRunDate(exp.created_at);
            return (
              <button
                key={exp.id}
                type="button"
                onClick={() => openExperiment(exp.id)}
                className="w-full px-4 py-3 text-left transition-colors hover:bg-white/[0.04] border-b border-white/[0.04] last:border-0 group"
              >
                {/* Desktop row */}
                <div className="hidden items-center gap-3 sm:flex">
                  <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${statusDot(exp.status)}`} />
                  <div className="flex min-w-0 flex-1 items-baseline gap-2">
                    <span className="truncate text-xs font-medium text-slate-200 group-hover:text-white transition-colors">{exp.lineage}</span>
                    <span className="shrink-0 text-[10px] text-slate-600">{exp.symbol}</span>
                  </div>
                  <div className="flex shrink-0 items-center gap-5">
                    <span className={`w-[4.5rem] text-right text-xs font-semibold tabular-nums ${returnColor(ret)}`}>{pct(ret)}</span>
                    <div className="h-1.5 w-14 overflow-hidden rounded-full bg-white/[0.08]">
                      <div className={`h-full rounded-full transition-all ${retVal >= 0 ? "bg-emerald-400/60" : "bg-rose-400/60"}`} style={{ width: returnBarWidth(ret) }} />
                    </div>
                    <span className="w-10 text-right text-[10px] tabular-nums text-slate-400">{pct(winRate)}</span>
                    <span className="w-6 text-center text-[10px] tabular-nums text-slate-500">{exp.window_count}</span>
                    <span suppressHydrationWarning className="w-[4.5rem] text-right text-[10px] text-slate-600 truncate">{dateStr}</span>
                  </div>
                </div>
                {/* Mobile row — 2-line */}
                <div className="sm:hidden">
                  <div className="flex items-center gap-2 mb-1">
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${statusDot(exp.status)}`} />
                    <span className="truncate text-[11px] font-medium text-slate-200 group-hover:text-white transition-colors">{exp.lineage}</span>
                    <span className="flex-1" />
                    <span className={`shrink-0 text-[11px] font-semibold tabular-nums ${returnColor(ret)}`}>{pct(ret)}</span>
                  </div>
                  <div className="pl-3 flex items-center gap-3 text-[10px] text-slate-500">
                    <span>{exp.symbol}</span>
                    <span>W% {pct(winRate)}</span>
                    <span>{exp.window_count} per.</span>
                    <span suppressHydrationWarning className="ml-auto">{dateStr}</span>
                  </div>
                </div>
              </button>
            );
          })}

          {/* Sentinel for infinite scroll */}
          <div ref={sentinelRef} className="h-1" />

          {/* Loading indicator */}
          {listLoading && (
            <div className="flex items-center justify-center py-3">
              <span className="text-[10px] text-slate-600">{t.research.status.loading}</span>
            </div>
          )}
        </div>
      </div>

      {/* Popup */}
      {popupId !== null && (
        <ExperimentPopup
          detail={popupDetail}
          windows={popupWindows}
          loading={popupLoading}
          detailTab={popupTab}
          onTabChange={setPopupTab}
          apiUrl={apiUrl}
          onClose={closePopup}
        />
      )}
    </div>
  );
}

// Module-level cache for strategy experiments list
let experimentsListCache: { experiments: ResearchExperiment[] } | null = null;

// ── Research Section ───────────────────────────────────────────────────────────

export function ResearchSection({ apiUrl }: { apiUrl: string }) {
  const t = useT();
  const supabase = useMemo(() => createClient(), []);
  const searchParams = useSearchParams();

  const detailTabs: Array<{ id: DetailTab; label: string }> = [
    { id: "resultat",   label: t.research.detail.tabs.resultat },
    { id: "perioder",   label: t.research.detail.tabs.perioder },
    { id: "jämförelse", label: t.research.detail.tabs.jamforelse },
  ];

  const validAreas: ResearchArea[] = ["walk-forward", "experiments", "challengers", "analysis", "learning", "capabilities"];
  const initialArea = (searchParams.get("tab") as ResearchArea | null);
  const resolvedInitialArea: ResearchArea =
    initialArea && validAreas.includes(initialArea) ? initialArea : "walk-forward";

  const [area, setArea] = useState<ResearchArea>(resolvedInitialArea);
  const [visitedAreas, setVisitedAreas] = useState<Set<ResearchArea>>(() => new Set([resolvedInitialArea]));

  // Strategy experiments state (separate from walk-forward)
  const [detailTab, setDetailTab] = useState<DetailTab>("resultat");
  const [experiments, setExperiments] = useState<ResearchExperiment[]>(experimentsListCache?.experiments ?? []);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ResearchExperimentDetail | null>(null);
  const [windows, setWindows] = useState<ResearchWindow[]>([]);
  const [loading, setLoading] = useState(!experimentsListCache && resolvedInitialArea === "experiments");
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");
  const experimentsLoadingRef = useRef(false);
  const experimentCacheRef = useRef(new Map<string, { detail: ResearchExperimentDetail; windows: ResearchWindow[]; loadedAt: number }>());

  async function loadExperiments(silent = false) {
    if (experimentsLoadingRef.current) return;
    if (!apiUrl) { setError("Trading API URL is not configured"); setLoading(false); return; }
    experimentsLoadingRef.current = true;
    if (!silent) setLoading(true);
    try {
      const token = await requireAccessToken(supabase);
      const response = await fetch(
        `${apiUrl}/v1/research/experiments?exclude_experiment_type=walk_forward&limit=20`,
        {
          headers: { Authorization: `Bearer ${token}` },
          cache: "no-store",
        },
      );
      if (!response.ok) throw new Error("Could not load research experiments");
      const payload = (await response.json()) as { experiments: ResearchExperiment[] };
      experimentsListCache = { experiments: payload.experiments ?? [] };
      setExperiments(payload.experiments ?? []);
    } finally {
      experimentsLoadingRef.current = false;
      if (!silent) setLoading(false);
    }
  }

  async function loadExperiment(experimentId: string) {
    const cached = experimentCacheRef.current.get(experimentId);
    if (cached && Date.now() - cached.loadedAt < 60_000) {
      setDetail(cached.detail); setWindows(cached.windows); setDetailLoading(false); return;
    }
    setDetailLoading(true);
    const token = await requireAccessToken(supabase);
    const [detailRes, windowsRes] = await Promise.all([
      fetch(`${apiUrl}/v1/research/experiments/${experimentId}`,         { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" }),
      fetch(`${apiUrl}/v1/research/experiments/${experimentId}/windows`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" }),
    ]);
    if (!detailRes.ok || !windowsRes.ok) throw new Error("Could not load research experiment details");
    const nextDetail  = (await detailRes.json())   as ResearchExperimentDetail;
    const nextWindows = ((await windowsRes.json()) as { windows: ResearchWindow[] }).windows ?? [];
    experimentCacheRef.current.set(experimentId, { detail: nextDetail, windows: nextWindows, loadedAt: Date.now() });
    setDetail(nextDetail); setWindows(nextWindows); setDetailLoading(false);
  }

  const urlTab = searchParams.get("tab");
  useEffect(() => {
    if (!urlTab) return;
    const tab = urlTab as ResearchArea;
    if (!validAreas.includes(tab)) return;
    setArea(tab);
    setVisitedAreas((prev) => {
      if (prev.has(tab)) return prev;
      const next = new Set(prev); next.add(tab); return next;
    });
  }, [urlTab]);

  useEffect(() => {
    if (area !== "experiments") return;
    loadExperiments(!!experimentsListCache).catch((e) => {
      setLoading(false);
      setError(e instanceof Error ? e.message : "Research results unavailable");
    });
  }, [apiUrl, area]);

  const visibleExperiments = useMemo(() =>
    area === "experiments" ? experiments.filter((e) => e.experiment_type !== "walk_forward") : [],
    [area, experiments],
  );

  useEffect(() => {
    if (area !== "experiments") return;
    const exists = visibleExperiments.some((e) => e.id === selectedId);
    const nextId = exists ? selectedId : visibleExperiments[0]?.id ?? null;
    setSelectedId(nextId);
    setDetailTab("resultat");
    if (!nextId) { setDetail(null); setWindows([]); return; }
    loadExperiment(nextId).catch((e) => {
      setDetailLoading(false);
      setError(e instanceof Error ? e.message : "Research experiment unavailable");
    });
  }, [area, experiments]);

  function selectExperiment(id: string) {
    setSelectedId(id); setDetailTab("resultat");
    loadExperiment(id).catch((e) => {
      setDetailLoading(false);
      setError(e instanceof Error ? e.message : "Research experiment unavailable");
    });
  }

  const summary = detail?.summary ?? {};
  const strategy = detail ? experimentSummaryMetric(detail) : {};
  const buyHold = summary.buy_and_hold ?? {};
  const sma = summary.sma_trend ?? {};
  const deltas = summary.paired_deltas ?? {};
  const hasBenchmarkComparison = hasBenchmarkSummary(summary);
  const directional = isDirectionalSwingExperiment(detail);
  const visibleDetailTabs: Array<{ id: DetailTab; label: string }> =
    directional
      ? [
          { id: "resultat", label: t.research.detail.tabs.resultat },
          { id: "trades", label: "Trades" },
          { id: "diagnostics", label: "Diagnostics" },
        ]
      : detailTabs.filter(
          (tab) => tab.id !== "jämförelse" || hasBenchmarkComparison,
        );

  return (
    <section className="space-y-5">
      {visitedAreas.has("analysis") ? (
        <div className={area === "analysis" ? "" : "hidden"}>
          <LearningAnalysisSection apiUrl={apiUrl} />
        </div>
      ) : null}

      {visitedAreas.has("learning") ? (
        <div className={area === "learning" ? "" : "hidden"}>
          <ResearchLearningSection apiUrl={apiUrl} active={area === "learning"} />
        </div>
      ) : null}

      {visitedAreas.has("challengers") ? (
        <div className={area === "challengers" ? "" : "hidden"}>
          <ChallengerHistorySection apiUrl={apiUrl} />
        </div>
      ) : null}

      {visitedAreas.has("capabilities") ? (
        <div className={area === "capabilities" ? "" : "hidden"}>
          <CapabilityCenterSection
            apiUrl={apiUrl}
            active={area === "capabilities"}
          />
        </div>
      ) : null}

      {/* Walk-forward: new slim list with popup */}
      {area === "walk-forward" && <WalkForwardList apiUrl={apiUrl} />}

      {/* Historical + PAPER experiments share the existing Research surface. */}
      {area === "experiments" && (
        <>
          <PaperExperimentsPanel apiUrl={apiUrl} />

          <div className="px-1 pt-1">
            <p className="eyebrow">Historical experiments</p>
          </div>

          {error && (
            <div className="rounded-2xl border border-rose-300/20 bg-rose-300/[0.06] px-4 py-3 text-sm text-rose-100">
              {error}
            </div>
          )}
          {loading ? (
            <EmptyState title={t.research.status.loading} body={t.research.status.loadingBody} />
          ) : visibleExperiments.length === 0 ? (
            <EmptyState title={t.research.status.noExperiments} body={t.research.status.noExperimentsBody} />
          ) : (
            <div className="grid gap-5 lg:grid-cols-[320px_minmax(0,1fr)]">
              <aside className="glass-panel h-fit p-3">
                <div className="px-2 pb-3 pt-1">
                  <p className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
                    {t.research.list.experimentsTitle}
                  </p>
                </div>
                <div className="space-y-2">
                  {visibleExperiments.map((experiment) => {
                    const metrics = experimentSummaryMetric(experiment);
                    const ret = metrics.compound_return_pct;
                    const winRate = metrics.win_rate_pct;
                    return (
                      <button
                        key={experiment.id}
                        type="button"
                        onClick={() => selectExperiment(experiment.id)}
                        className={
                          "w-full rounded-2xl border p-3 text-left transition " +
                          (selectedId === experiment.id
                            ? "border-cyan-300/20 bg-cyan-300/[0.07]"
                            : "border-white/[0.07] bg-white/[0.025] hover:bg-white/[0.045]")
                        }
                      >
                        <div className="flex items-center gap-2">
                          <span className={`h-2 w-2 shrink-0 rounded-full ${statusDot(experiment.status)}`} />
                          <p className="truncate text-sm font-semibold text-white">{experiment.lineage}</p>
                        </div>
                        <p className="mt-0.5 pl-4 text-[11px] text-slate-300">{experiment.symbol}</p>
                        <div className="mt-3">
                          <p className={`text-2xl font-bold tabular-nums ${returnColor(ret)}`}>{pct(ret)}</p>
                          <p className="text-[10px] text-slate-300">{t.research.list.totalReturn}</p>
                        </div>
                        <div className="mt-2 h-1 overflow-hidden rounded-full bg-white/[0.06]">
                          <div className={`h-full rounded-full transition-all ${(numberValue(ret) ?? 0) >= 0 ? "bg-emerald-400/60" : "bg-rose-400/60"}`} style={{ width: returnBarWidth(ret) }} />
                        </div>
                        <div className="mt-2 flex items-center justify-between text-[10px] text-slate-300">
                          <span>{t.research.list.won}{pct(winRate)}</span>
                          <span>
                            {experiment.experiment_type === "strategy_experiment"
                              ? `${metrics.trade_count ?? 0} trades`
                              : `${experiment.window_count}${t.research.list.testPeriods}`}
                          </span>
                        </div>
                        <p className="mt-1 text-[10px] text-slate-300">{dateRange(experiment.evaluation_start, experiment.evaluation_end)}</p>
                        <p suppressHydrationWarning className="mt-0.5 text-[10px] text-slate-300">
                          {experiment.completed_at ? `✓ ${formatRunDate(experiment.completed_at)}` : `▶ ${formatRunDate(experiment.created_at)}`}
                        </p>
                      </button>
                    );
                  })}
                </div>
              </aside>

              <div className="min-w-0 space-y-4">
                {detailLoading || !detail ? (
                  <EmptyState title={t.research.status.loadingExperiment} body={t.research.status.loadingExperimentBody} />
                ) : (
                  <>
                    <div className="glass-panel p-5">
                      <div className="flex flex-wrap items-start justify-between gap-4">
                        <div>
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="text-xs font-medium text-cyan-200">{detail.experiment_type.replaceAll("_", " ")}</span>
                            <span className={"rounded-full border px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] " + statusClass(detail.status)}>{detail.status}</span>
                          </div>
                          <h2 className="mt-2 text-xl font-semibold text-white">{detail.lineage}</h2>
                          <p className="mt-1 text-sm text-slate-300">{detail.symbol} · {dateRange(detail.evaluation_start, detail.evaluation_end)}</p>
                        </div>
                        <div className="text-right text-xs text-slate-300">
                          <p>{humanizeKey(detail.strategy_type)}</p>
                          <p className="mt-1">{t.research.detail.mode}: {detail.mode.toUpperCase()}</p>
                        </div>
                      </div>
                      <div className="mt-5 flex flex-wrap gap-2">
                        {visibleDetailTabs.map((tab) => (
                          <button
                            key={tab.id}
                            type="button"
                            onClick={() => setDetailTab(tab.id)}
                            className={"px-3 py-1.5 text-[11px] font-medium transition " + (detailTab === tab.id ? "text-white" : "text-white/50 hover:text-white")}
                          >
                            {tab.label}
                          </button>
                        ))}
                      </div>
                    </div>

                    {detailTab === "resultat" && (
                      directional ? (
                        <DirectionalResultPanel detail={detail} apiUrl={apiUrl} />
                      ) : (
                        <>
                          <p className="px-1 text-[11px] text-slate-500">
                            {t.research.detail.summaryPre}
                            <span className="font-semibold text-slate-300">{strategy.positive_windows ?? 0}{t.research.detail.summaryOf}{summary.window_count ?? detail.window_count}</span>
                            {t.research.detail.summarySuffix}
                            <span className={returnColor(strategy.mean_return_pct)}>{pct(strategy.mean_return_pct)}</span>
                            {t.research.detail.summaryEnd}
                          </p>
                          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
                            <Metric label={t.research.detail.metrics.totalReturn}       value={pct(strategy.compound_return_pct)}     valueColor={returnColor(strategy.compound_return_pct)}     tooltip={t.research.detail.tooltips.totalReturn} />
                            <Metric label={t.research.detail.metrics.winRate}           value={pct(strategy.win_rate_pct)}            tooltip={t.research.detail.tooltips.winRate} />
                            <Metric label={t.research.detail.metrics.maxLoss}           value={pct(strategy.worst_max_drawdown_pct)}  valueColor={returnColor(strategy.worst_max_drawdown_pct)}  tooltip={t.research.detail.tooltips.maxLoss} />
                            <Metric label={t.research.detail.metrics.profitablePeriods} value={`${strategy.positive_windows ?? 0} / ${summary.window_count ?? detail.window_count}`} hint={t.research.detail.metrics.profitablePeriodsHint} tooltip={t.research.detail.tooltips.profitablePeriods} />
                          </div>
                          <AdapterPreflightCard apiUrl={apiUrl} experimentId={detail.id} />
                        </>
                      )
                    )}

                    {detailTab === "trades" && directional && (
                      <DirectionalTradesPanel windows={windows} />
                    )}

                    {detailTab === "diagnostics" && directional && (
                      <DirectionalDiagnosticsPanel detail={detail} />
                    )}

                    {detailTab === "perioder" && (
                      <div className="glass-panel overflow-hidden">
                        <div className="border-b border-white/[0.07] px-5 py-4">
                          <h3 className="text-base font-semibold text-white">{t.research.detail.perioder.title}</h3>
                          <p className="mt-0.5 text-xs text-slate-300">{t.research.detail.perioder.description}</p>
                        </div>
                        <div className="overflow-y-auto max-h-[440px] [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
                          <table className="w-full text-left text-xs">
                            <thead className="bg-white/[0.025] text-slate-300">
                              <tr>{[t.research.detail.perioder.cols.num, t.research.detail.perioder.cols.date, t.research.detail.perioder.cols.ret, t.research.detail.perioder.cols.trades, t.research.detail.perioder.cols.wonLost].map((h) => <th key={h} className="px-4 py-3 font-medium">{h}</th>)}</tr>
                            </thead>
                            <tbody className="divide-y divide-white/[0.06]">
                              {windows.map((w) => (
                                <tr key={w.id} className="hover:bg-white/[0.025]">
                                  <td className="px-4 py-3 text-slate-500">{w.window_index}</td>
                                  <td className="px-4 py-3 text-slate-300">{dateRange(w.test_start, w.test_end)}</td>
                                  <td className={`px-4 py-3 font-semibold tabular-nums ${returnColor(w.strategy_return_pct)}`}>{pct(w.strategy_return_pct)}</td>
                                  <td className="px-4 py-3 tabular-nums text-slate-300">{w.trade_count}</td>
                                  <td className="px-4 py-3 tabular-nums"><span className="text-emerald-300">{w.wins}</span><span className="text-slate-300"> / </span><span className="text-rose-300">{w.losses}</span></td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}

                    {detailTab === "jämförelse" && (
                      <div className="glass-panel overflow-hidden">
                        <div className="border-b border-white/[0.07] px-5 py-4">
                          <h3 className="text-base font-semibold text-white">{t.research.detail.jamforelse.title}</h3>
                          <p className="mt-0.5 text-xs text-slate-300">{t.research.detail.jamforelse.description}</p>
                        </div>
                        {/* Desktop */}
                        <table className="hidden w-full text-left text-xs sm:table">
                          <thead className="bg-white/[0.025] text-slate-300">
                            <tr>
                              <th className="px-4 py-3 font-medium" />
                              <ThTip label={t.research.detail.jamforelse.cols.totalReturn} tip={t.research.detail.jamforelse.colTips.totalReturn} />
                              <ThTip label={t.research.detail.jamforelse.cols.winRate}    tip={t.research.detail.jamforelse.colTips.winRate} />
                              <ThTip label={t.research.detail.jamforelse.cols.maxLoss}    tip={t.research.detail.jamforelse.colTips.maxLoss} />
                              <ThTip label={t.research.detail.jamforelse.cols.advantage}  tip={t.research.detail.jamforelse.colTips.advantage} />
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-white/[0.06]">
                            {[
                              { name: t.research.detail.jamforelse.rows.strategy, tip: null,                                              data: strategy, rawDelta: null },
                              { name: t.research.detail.jamforelse.rows.buyHold,  tip: t.research.detail.jamforelse.rowTips.buyHold,  data: buyHold,  rawDelta: deltas.strategy_minus_buy_and_hold_mean_pct ?? null },
                              { name: t.research.detail.jamforelse.rows.smaTrend, tip: t.research.detail.jamforelse.rowTips.smaTrend, data: sma,      rawDelta: deltas.strategy_minus_sma_trend_mean_pct ?? null },
                            ].map((row) => (
                              <tr key={row.name} className="hover:bg-white/[0.025]">
                                <td className="px-4 py-3 font-semibold text-white">{row.tip ? <RowNameTip label={row.name} tip={row.tip} /> : row.name}</td>
                                <td className={`px-4 py-3 font-semibold tabular-nums ${returnColor(row.data.compound_return_pct)}`}>{pct(row.data.compound_return_pct)}</td>
                                <td className="px-4 py-3 tabular-nums text-slate-300">{pct(row.data.win_rate_pct)}</td>
                                <td className="px-4 py-3 tabular-nums text-slate-300">{pct(row.data.worst_max_drawdown_pct)}</td>
                                <td className={`px-4 py-3 tabular-nums ${row.rawDelta === null ? "text-slate-500" : returnColor(row.rawDelta)}`}>{row.rawDelta === null ? "—" : pct(row.rawDelta)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                        {/* Mobile */}
                        <div className="sm:hidden divide-y divide-white/[0.06]">
                          {[
                            { name: t.research.detail.jamforelse.rows.strategy, tip: null,                                              data: strategy, rawDelta: null },
                            { name: t.research.detail.jamforelse.rows.buyHold,  tip: t.research.detail.jamforelse.rowTips.buyHold,  data: buyHold,  rawDelta: deltas.strategy_minus_buy_and_hold_mean_pct ?? null },
                            { name: t.research.detail.jamforelse.rows.smaTrend, tip: t.research.detail.jamforelse.rowTips.smaTrend, data: sma,      rawDelta: deltas.strategy_minus_sma_trend_mean_pct ?? null },
                          ].map((row) => (
                            <div key={row.name} className="px-4 py-3">
                              <div className="flex items-center justify-between gap-2 mb-1">
                                <span className="text-[11px] font-semibold text-white">{row.name}</span>
                                <span className={`text-[11px] font-semibold tabular-nums ${returnColor(row.data.compound_return_pct)}`}>{pct(row.data.compound_return_pct)}</span>
                              </div>
                              <div className="flex items-center gap-3 text-[10px] text-slate-500">
                                <span>W% {pct(row.data.win_rate_pct)}</span>
                                <span>DD {pct(row.data.worst_max_drawdown_pct)}</span>
                                {row.rawDelta !== null && <span className={returnColor(row.rawDelta)}>Fördel {pct(row.rawDelta)}</span>}
                              </div>
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </>
                )}
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}
