"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "next/navigation";

import { useT } from "@/app/i18n/useT";

import { createClient } from "@/lib/supabase/client";
import { AdapterPreflightCard } from "./adapter-preflight-card";
import { ChallengerHistorySection } from "./challenger-history-section";
import { LearningAnalysisSection } from "./learning-analysis-section";
import { ResearchLearningSection } from "./research-learning-section";

type ResearchArea =
  | "walk-forward"
  | "experiments"
  | "challengers"
  | "analysis"
  | "learning";

type DetailTab = "resultat" | "perioder" | "jämförelse";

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

// areaTabs and detailTabs are built inside ResearchSection so labels use t.*

function numberValue(value: string | number | null | undefined) {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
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
      className="px-4 py-3 font-medium cursor-default select-none"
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
  const format = (value: string) =>
    new Intl.DateTimeFormat("en-GB", {
      year: "numeric",
      month: "short",
      day: "2-digit",
      timeZone: "UTC",
    }).format(new Date(value));
  return `${format(start)} – ${format(end)}`;
}

function statusDot(status: ResearchExperiment["status"]) {
  if (status === "completed")   return "bg-emerald-400 shadow-[0_0_5px_2px_rgba(52,211,153,0.45)]";
  if (status === "running")     return "bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.45)]";
  if (status === "interrupted") return "bg-amber-400 shadow-[0_0_5px_2px_rgba(251,191,36,0.4)]";
  return "bg-rose-500 shadow-[0_0_5px_2px_rgba(244,63,94,0.4)]";
}

function returnColor(value: string | null | undefined) {
  const n = numberValue(value);
  if (n === null) return "text-slate-300";
  return n >= 0 ? "text-emerald-300" : "text-rose-300";
}

function returnBarWidth(value: string | null | undefined) {
  const n = Math.abs(numberValue(value) ?? 0);
  return `${Math.min(n * 4, 100)}%`;
}

function statusClass(status: ResearchExperiment["status"]) {
  if (status === "completed") {
    return "border-emerald-300/20 bg-emerald-300/[0.08] text-emerald-200";
  }
  if (status === "running") {
    return "border-cyan-300/20 bg-cyan-300/[0.08] text-cyan-100";
  }
  if (status === "interrupted") {
    return "border-amber-300/20 bg-amber-300/[0.08] text-amber-100";
  }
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
      const returns = rows
        .map((row) => numberValue(row.strategy_return_pct))
        .filter((value): value is number => value !== null);
      const drawdowns = rows
        .map((row) => numberValue(row.max_drawdown_pct))
        .filter((value): value is number => value !== null);
      const buyDeltas = rows
        .map((row) => numberValue(row.strategy_minus_buy_hold_pct))
        .filter((value): value is number => value !== null);
      const smaDeltas = rows
        .map((row) => numberValue(row.strategy_minus_sma_pct))
        .filter((value): value is number => value !== null);
      const wins = rows.reduce((sum, row) => sum + row.wins, 0);
      const losses = rows.reduce((sum, row) => sum + row.losses, 0);
      const completed = wins + losses;
      const [trend, volatility] = key.split(":");
      const compoundReturn =
        returns.length > 0
          ? (returns.reduce((growth, value) => growth * (1 + value / 100), 1) - 1) *
            100
          : null;

      return {
        key,
        trend,
        volatility,
        windows: rows.length,
        trades: rows.reduce((sum, row) => sum + row.trade_count, 0),
        compoundReturn,
        meanReturn:
          returns.length > 0
            ? returns.reduce((sum, value) => sum + value, 0) / returns.length
            : null,
        drawdown: drawdowns.length > 0 ? Math.max(...drawdowns) : null,
        winRate: completed > 0 ? (wins / completed) * 100 : null,
        minusBuyHold:
          buyDeltas.length > 0
            ? buyDeltas.reduce((sum, value) => sum + value, 0) / buyDeltas.length
            : null,
        minusSma:
          smaDeltas.length > 0
            ? smaDeltas.reduce((sum, value) => sum + value, 0) / smaDeltas.length
            : null,
      };
    })
    .sort((a, b) => a.key.localeCompare(b.key));
}

function Metric({
  label,
  value,
  hint,
  tooltip,
}: {
  label: string;
  value: string | number;
  hint?: string;
  tooltip?: string;
}) {
  const [show, setShow] = useState(false);
  return (
    <div
      className="relative rounded-2xl border border-white/[0.08] bg-white/[0.035] p-4"
      onMouseEnter={() => setShow(true)}
      onMouseLeave={() => setShow(false)}
    >
      <div className="flex items-center gap-1.5">
        <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-slate-300">{label}</p>
        {tooltip && (
          <span className="flex h-3.5 w-3.5 shrink-0 cursor-default items-center justify-center rounded-full border border-white/[0.12] text-[8px] font-bold text-slate-300">!</span>
        )}
      </div>
      {show && tooltip && (
        <div className="absolute left-0 bottom-full z-50 mb-2 w-56 rounded-xl border border-black/10 bg-white px-3 py-2 text-[11px] leading-relaxed text-slate-800 shadow-xl">
          {tooltip}
        </div>
      )}
      <p className="mt-2 text-xl font-semibold tracking-tight text-white">{value}</p>
      {hint ? <p className="mt-1 text-xs text-slate-300">{hint}</p> : null}
    </div>
  );
}

function EmptyState({
  title,
  body,
}: {
  title: string;
  body: string;
}) {
  return (
    <div className="glass-panel flex min-h-64 items-center justify-center p-8 text-center">
      <div className="max-w-lg">
        <p className="text-sm font-semibold text-white">{title}</p>
        <p className="mt-2 text-sm leading-6 text-slate-300">{body}</p>
      </div>
    </div>
  );
}

export function ResearchSection({ apiUrl }: { apiUrl: string }) {
  const t = useT();
  const supabase = useMemo(() => createClient(), []);
  const searchParams = useSearchParams();

  const areaTabs: Array<{ id: ResearchArea; label: string }> = [
    { id: "walk-forward", label: t.research.tabs.walkForward },
    { id: "experiments", label: t.research.tabs.experiments },
    { id: "challengers", label: t.research.tabs.challengers },
    { id: "analysis", label: t.research.tabs.analysis },
    { id: "learning", label: t.research.tabs.learning },
  ];

  const detailTabs: Array<{ id: DetailTab; label: string }> = [
    { id: "resultat", label: t.research.detail.tabs.resultat },
    { id: "perioder", label: t.research.detail.tabs.perioder },
    { id: "jämförelse", label: t.research.detail.tabs.jamforelse },
  ];

  const validAreas: ResearchArea[] = ["walk-forward", "experiments", "challengers", "analysis", "learning"];
  const initialArea = (searchParams.get("tab") as ResearchArea | null);
  const resolvedInitialArea: ResearchArea =
    initialArea && validAreas.includes(initialArea) ? initialArea : "walk-forward";
  const [area, setArea] = useState<ResearchArea>(resolvedInitialArea);
  const [visitedAreas, setVisitedAreas] = useState<Set<ResearchArea>>(
    () => new Set([resolvedInitialArea]),
  );
  const [detailTab, setDetailTab] = useState<DetailTab>("resultat");
  const [experiments, setExperiments] = useState<ResearchExperiment[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ResearchExperimentDetail | null>(null);
  const [windows, setWindows] = useState<ResearchWindow[]>([]);
  const [loading, setLoading] = useState(
    resolvedInitialArea === "walk-forward" || resolvedInitialArea === "experiments",
  );
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");
  const experimentsLoadedRef = useRef(false);
  const experimentsLoadingRef = useRef(false);
  const experimentCacheRef = useRef(
    new Map<
      string,
      {
        detail: ResearchExperimentDetail;
        windows: ResearchWindow[];
        loadedAt: number;
      }
    >(),
  );

  async function accessToken() {
    const {
      data: { session },
    } = await supabase.auth.getSession();
    if (!session?.access_token) {
      throw new Error("Authentication session is missing");
    }
    return session.access_token;
  }

  async function loadExperiments() {
    if (experimentsLoadedRef.current || experimentsLoadingRef.current) {
      return;
    }
    if (!apiUrl) {
      setError("Trading API URL is not configured");
      setLoading(false);
      return;
    }

    experimentsLoadingRef.current = true;
    setLoading(true);
    try {
      const token = await accessToken();
      const response = await fetch(`${apiUrl}/v1/research/experiments?limit=100`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error("Could not load research experiments");
      }
      const payload = (await response.json()) as {
        experiments: ResearchExperiment[];
      };
      setExperiments(payload.experiments ?? []);
      experimentsLoadedRef.current = true;
    } finally {
      experimentsLoadingRef.current = false;
      setLoading(false);
    }
  }

  async function loadExperiment(experimentId: string) {
    const cached = experimentCacheRef.current.get(experimentId);
    if (cached && Date.now() - cached.loadedAt < 60_000) {
      setDetail(cached.detail);
      setWindows(cached.windows);
      setDetailLoading(false);
      return;
    }

    setDetailLoading(true);
    const token = await accessToken();
    const [detailResponse, windowsResponse] = await Promise.all([
      fetch(`${apiUrl}/v1/research/experiments/${experimentId}`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      }),
      fetch(`${apiUrl}/v1/research/experiments/${experimentId}/windows`, {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      }),
    ]);
    if (!detailResponse.ok || !windowsResponse.ok) {
      throw new Error("Could not load research experiment details");
    }
    const nextDetail = (await detailResponse.json()) as ResearchExperimentDetail;
    const nextWindows = (await windowsResponse.json()) as {
      windows: ResearchWindow[];
    };
    const nextRows = nextWindows.windows ?? [];
    experimentCacheRef.current.set(experimentId, {
      detail: nextDetail,
      windows: nextRows,
      loadedAt: Date.now(),
    });
    setDetail(nextDetail);
    setWindows(nextRows);
    setDetailLoading(false);
  }

  useEffect(() => {
    if (area !== "walk-forward" && area !== "experiments") {
      return;
    }
    loadExperiments().catch((reason) => {
      setLoading(false);
      setError(reason instanceof Error ? reason.message : "Research results unavailable");
    });
  }, [apiUrl, area]);

  const visibleExperiments = useMemo(() => {
    if (area === "walk-forward") {
      return experiments.filter((item) => item.experiment_type === "walk_forward");
    }
    if (area === "experiments") {
      return experiments.filter((item) => item.experiment_type !== "walk_forward");
    }
    return [];
  }, [area, experiments]);

  useEffect(() => {
    if (area !== "walk-forward" && area !== "experiments") {
      return;
    }
    const exists = visibleExperiments.some((item) => item.id === selectedId);
    const nextId = exists ? selectedId : visibleExperiments[0]?.id ?? null;
    setSelectedId(nextId);
    setDetailTab("resultat");
    if (!nextId) {
      setDetail(null);
      setWindows([]);
      return;
    }
    loadExperiment(nextId).catch((reason) => {
      setDetailLoading(false);
      setError(reason instanceof Error ? reason.message : "Research experiment unavailable");
    });
  }, [area, experiments]);

  function selectExperiment(id: string) {
    setSelectedId(id);
    setDetailTab("resultat");
    loadExperiment(id).catch((reason) => {
      setDetailLoading(false);
      setError(reason instanceof Error ? reason.message : "Research experiment unavailable");
    });
  }

  const summary = detail?.summary ?? {};
  const strategy = summary.strategy ?? {};
  const buyHold = summary.buy_and_hold ?? {};
  const sma = summary.sma_trend ?? {};
  const cache = summary.historical_structure_cache ?? {};
  const deltas = summary.paired_deltas ?? {};

  function handleAreaChange(id: ResearchArea) {
    setArea(id);
    setVisitedAreas((current) => {
      if (current.has(id)) return current;
      const next = new Set(current);
      next.add(id);
      return next;
    });
    const params = new URLSearchParams(window.location.search);
    params.set("tab", id);
    const query = params.toString();
    window.history.replaceState(
      window.history.state,
      "",
      `${window.location.pathname}${query ? `?${query}` : ""}${window.location.hash}`,
    );
  }

  return (
    <section className="space-y-5">
      <div className="glass-panel overflow-hidden">
        <div className="h-[2px] bg-gradient-to-r from-transparent via-cyan-400/50 to-transparent" />

        <div className="px-5 pt-4 sm:px-6">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex items-center gap-2">
                <span className="rounded-full border border-cyan-300/20 bg-cyan-300/[0.08] px-2.5 py-1 text-[10px] font-semibold tracking-[0.16em] text-cyan-100">
                  {t.research.badge}
                </span>
                <span className="text-xs text-slate-400">{t.research.readOnly}</span>
              </div>
              <h1 className="mt-2 text-xl font-semibold tracking-tight text-white">{t.research.title}</h1>
              <p className="mt-0.5 max-w-2xl text-xs leading-5 text-slate-400">{t.research.description}</p>
            </div>
            <div className="hidden rounded-lg border border-white/[0.05] bg-white/[0.02] px-3 py-2 xl:block">
              <p className="text-[9px] font-semibold uppercase tracking-widest text-slate-600">Pipeline</p>
              <p className="mt-0.5 text-[10px] text-slate-500">{t.research.pipeline}</p>
            </div>
          </div>

          <div className="mt-4 h-px bg-gradient-to-r from-transparent via-white/[0.10] to-transparent" />

          <div className="-mb-px flex items-end gap-0.5 pt-1">
            {areaTabs.map((tab) => (
              <button
                key={tab.id}
                type="button"
                onClick={() => handleAreaChange(tab.id)}
                className={
                  "relative rounded-t-xl px-4 py-2.5 text-xs font-medium transition-all " +
                  (area === tab.id
                    ? "bg-gradient-to-b from-cyan-400/[0.13] to-transparent text-cyan-100 shadow-[inset_1px_0_0_rgba(34,211,238,0.14),inset_-1px_0_0_rgba(34,211,238,0.14)]"
                    : "text-slate-500 hover:text-slate-200")
                }
              >
                {area === tab.id && (
                  <span className="absolute inset-x-0 top-0 h-[2px] rounded-full bg-gradient-to-r from-transparent via-cyan-400/80 to-transparent" />
                )}
                <span className="flex items-center gap-1.5">
                  {area === tab.id && (
                    <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.55)]" />
                  )}
                  {tab.label}
                </span>
              </button>
            ))}
          </div>
        </div>
      </div>

      {visitedAreas.has("analysis") ? (
        <div className={area === "analysis" ? "" : "hidden"}>
          <LearningAnalysisSection apiUrl={apiUrl} />
        </div>
      ) : null}

      {visitedAreas.has("learning") ? (
        <div className={area === "learning" ? "" : "hidden"}>
          <ResearchLearningSection
            apiUrl={apiUrl}
            active={area === "learning"}
          />
        </div>
      ) : null}

      {visitedAreas.has("challengers") ? (
        <div className={area === "challengers" ? "" : "hidden"}>
          <ChallengerHistorySection apiUrl={apiUrl} />
        </div>
      ) : null}

      {(area === "walk-forward" || area === "experiments") && (
        <>
          {error ? (
            <div className="rounded-2xl border border-rose-300/20 bg-rose-300/[0.06] px-4 py-3 text-sm text-rose-100">
              {error}
            </div>
          ) : null}

          {loading ? (
            <EmptyState title={t.research.status.loading} body={t.research.status.loadingBody} />
          ) : visibleExperiments.length === 0 ? (
            <EmptyState
              title={area === "walk-forward" ? t.research.status.noWalkForward : t.research.status.noExperiments}
              body={
                area === "walk-forward"
                  ? t.research.status.noWalkForwardBody
                  : t.research.status.noExperimentsBody
              }
            />
          ) : (
            <div className="grid gap-5 lg:grid-cols-[320px_minmax(0,1fr)]">
              <aside className="glass-panel h-fit p-3">
                <div className="px-2 pb-3 pt-1">
                  <p className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
                    {area === "walk-forward" ? t.research.list.walkForwardTitle : t.research.list.experimentsTitle}
                  </p>
                </div>
                <div className="space-y-2">
                  {visibleExperiments.map((experiment) => {
                    const ret = experiment.summary?.strategy?.compound_return_pct;
                    const winRate = experiment.summary?.strategy?.win_rate_pct;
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
                      {/* Namn + statuslampa */}
                      <div className="flex items-center gap-2">
                        <span className={`h-2 w-2 shrink-0 rounded-full ${statusDot(experiment.status)}`} />
                        <p className="truncate text-sm font-semibold text-white">{experiment.lineage}</p>
                      </div>
                      <p className="mt-0.5 pl-4 text-[11px] text-slate-300">{experiment.symbol}</p>

                      {/* Stor avkastningssiffra */}
                      <div className="mt-3">
                        <p className={`text-2xl font-bold tabular-nums ${returnColor(ret)}`}>
                          {pct(ret)}
                        </p>
                        <p className="text-[10px] text-slate-300">{t.research.list.totalReturn}</p>
                      </div>

                      {/* Avkastningsbar */}
                      <div className="mt-2 h-1 overflow-hidden rounded-full bg-white/[0.06]">
                        <div
                          className={`h-full rounded-full transition-all ${(numberValue(ret) ?? 0) >= 0 ? "bg-emerald-400/60" : "bg-rose-400/60"}`}
                          style={{ width: returnBarWidth(ret) }}
                        />
                      </div>

                      {/* Sekundär info */}
                      <div className="mt-2 flex items-center justify-between text-[10px] text-slate-300">
                        <span>{t.research.list.won}{pct(winRate)}</span>
                        <span>{experiment.window_count}{t.research.list.testPeriods}</span>
                      </div>
                      <p className="mt-1 text-[10px] text-slate-300">
                        {dateRange(experiment.evaluation_start, experiment.evaluation_end)}
                      </p>
                      <p suppressHydrationWarning className="mt-0.5 text-[10px] text-slate-300">
                        {experiment.completed_at
                          ? `✓ ${formatRunDate(experiment.completed_at)}`
                          : `▶ ${formatRunDate(experiment.created_at)}`}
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
                            <span className="text-xs font-medium text-cyan-200">
                              {detail.experiment_type.replaceAll("_", " ")}
                            </span>
                            <span
                              className={
                                "rounded-full border px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] " +
                                statusClass(detail.status)
                              }
                            >
                              {detail.status}
                            </span>
                          </div>
                          <h2 className="mt-2 text-xl font-semibold text-white">{detail.lineage}</h2>
                          <p className="mt-1 text-sm text-slate-300">
                            {detail.symbol} · {dateRange(detail.evaluation_start, detail.evaluation_end)}
                          </p>
                        </div>
                        <div className="text-right text-xs text-slate-300">
                          <p>{detail.strategy_type}</p>
                          <p className="mt-1">{t.research.detail.mode}: {detail.mode.toUpperCase()}</p>
                        </div>
                      </div>

                      <div className="mt-5 flex flex-wrap gap-2">
                        {detailTabs.map((tab) => (
                          <button
                            key={tab.id}
                            type="button"
                            onClick={() => setDetailTab(tab.id)}
                            className={
                              "rounded-xl px-3 py-2 text-xs font-medium transition " +
                              (detailTab === tab.id
                                ? "bg-white/[0.10] text-white"
                                : "text-slate-300 hover:bg-white/[0.05] hover:text-white")
                            }
                          >
                            {tab.label}
                          </button>
                        ))}
                      </div>
                    </div>

                    {detailTab === "resultat" ? (
                      <>
                        <div className="rounded-2xl border border-white/[0.07] bg-white/[0.025] px-4 py-3 text-sm text-slate-300">
                          {t.research.detail.summaryPre}
                          <strong className="text-white">
                            {strategy.positive_windows ?? 0}{t.research.detail.summaryOf}{summary.window_count ?? detail.window_count}
                          </strong>
                          {t.research.detail.summarySuffix}
                          <span className={returnColor(strategy.mean_return_pct)}>
                            {pct(strategy.mean_return_pct)}
                          </span>
                          {t.research.detail.summaryEnd}
                        </div>
                        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                          <Metric
                            label={t.research.detail.metrics.totalReturn}
                            value={pct(strategy.compound_return_pct)}
                            tooltip={t.research.detail.tooltips.totalReturn}
                          />
                          <Metric
                            label={t.research.detail.metrics.winRate}
                            value={pct(strategy.win_rate_pct)}
                            tooltip={t.research.detail.tooltips.winRate}
                          />
                          <Metric
                            label={t.research.detail.metrics.maxLoss}
                            value={pct(strategy.worst_max_drawdown_pct)}
                            tooltip={t.research.detail.tooltips.maxLoss}
                          />
                          <Metric
                            label={t.research.detail.metrics.profitablePeriods}
                            value={`${strategy.positive_windows ?? 0} / ${summary.window_count ?? detail.window_count}`}
                            hint={t.research.detail.metrics.profitablePeriodsHint}
                            tooltip={t.research.detail.tooltips.profitablePeriods}
                          />
                        </div>
                        <AdapterPreflightCard
                          apiUrl={apiUrl}
                          experimentId={detail.id}
                        />
                      </>
                    ) : null}

                    {detailTab === "perioder" ? (
                      <div className="glass-panel overflow-hidden">
                        <div className="border-b border-white/[0.07] px-5 py-4">
                          <h3 className="text-base font-semibold text-white">{t.research.detail.perioder.title}</h3>
                          <p className="mt-0.5 text-xs text-slate-300">
                            {t.research.detail.perioder.description}
                          </p>
                        </div>
                        <div className="overflow-y-auto max-h-[440px] [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
                          <table className="w-full text-left text-xs">
                            <thead className="bg-white/[0.025] text-slate-300">
                              <tr>
                                {[t.research.detail.perioder.cols.num, t.research.detail.perioder.cols.date, t.research.detail.perioder.cols.ret, t.research.detail.perioder.cols.trades, t.research.detail.perioder.cols.wonLost].map((h) => (
                                  <th key={h} className="px-4 py-3 font-medium">{h}</th>
                                ))}
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-white/[0.06]">
                              {windows.map((w) => (
                                <tr key={w.id} className="hover:bg-white/[0.025]">
                                  <td className="px-4 py-3 text-slate-500">{w.window_index}</td>
                                  <td className="px-4 py-3 text-slate-300">{dateRange(w.test_start, w.test_end)}</td>
                                  <td className={`px-4 py-3 font-semibold tabular-nums ${returnColor(w.strategy_return_pct)}`}>
                                    {pct(w.strategy_return_pct)}
                                  </td>
                                  <td className="px-4 py-3 tabular-nums text-slate-300">{w.trade_count}</td>
                                  <td className="px-4 py-3 tabular-nums">
                                    <span className="text-emerald-300">{w.wins}</span>
                                    <span className="text-slate-300"> / </span>
                                    <span className="text-rose-300">{w.losses}</span>
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    ) : null}

                    {detailTab === "jämförelse" ? (
                      <div className="glass-panel overflow-hidden">
                        <div className="border-b border-white/[0.07] px-5 py-4">
                          <h3 className="text-base font-semibold text-white">{t.research.detail.jamforelse.title}</h3>
                          <p className="mt-0.5 text-xs text-slate-300">
                            {t.research.detail.jamforelse.description}
                          </p>
                        </div>
                        <div className="overflow-x-auto [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
                          <table className="w-full text-left text-xs">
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
                                { name: t.research.detail.jamforelse.rows.strategy, tip: null,                                                data: strategy, rawDelta: null },
                                { name: t.research.detail.jamforelse.rows.buyHold,  tip: t.research.detail.jamforelse.rowTips.buyHold,   data: buyHold,  rawDelta: deltas.strategy_minus_buy_and_hold_mean_pct ?? null },
                                { name: t.research.detail.jamforelse.rows.smaTrend, tip: t.research.detail.jamforelse.rowTips.smaTrend,  data: sma,       rawDelta: deltas.strategy_minus_sma_trend_mean_pct ?? null },
                              ].map((row) => (
                                <tr key={row.name} className="hover:bg-white/[0.025]">
                                  <td className="px-4 py-3 font-semibold text-white">
                                    {row.tip ? <RowNameTip label={row.name} tip={row.tip} /> : row.name}
                                  </td>
                                  <td className={`px-4 py-3 font-semibold tabular-nums ${returnColor(row.data.compound_return_pct)}`}>
                                    {pct(row.data.compound_return_pct)}
                                  </td>
                                  <td className="px-4 py-3 tabular-nums text-slate-300">{pct(row.data.win_rate_pct)}</td>
                                  <td className="px-4 py-3 tabular-nums text-slate-300">{pct(row.data.worst_max_drawdown_pct)}</td>
                                  <td className={`px-4 py-3 tabular-nums ${row.rawDelta === null ? "text-slate-500" : returnColor(row.rawDelta)}`}>
                                    {row.rawDelta === null ? "—" : pct(row.rawDelta)}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    ) : null}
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
