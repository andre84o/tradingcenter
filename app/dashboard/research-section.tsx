"use client";

import { useEffect, useMemo, useState } from "react";

import { createClient } from "@/lib/supabase/client";
import { AdapterPreflightCard } from "./adapter-preflight-card";
import { LearningAnalysisSection } from "./learning-analysis-section";
import { ResearchLearningSection } from "./research-learning-section";

type ResearchArea =
  | "walk-forward"
  | "experiments"
  | "challengers"
  | "analysis"
  | "learning";

type DetailTab = "overview" | "windows" | "regimes" | "benchmarks";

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

const areaTabs: Array<{ id: ResearchArea; label: string }> = [
  { id: "walk-forward", label: "Walk-forward Runs" },
  { id: "experiments", label: "Strategy Experiments" },
  { id: "challengers", label: "Challenger History" },
  { id: "analysis", label: "Learning Analysis" },
  { id: "learning", label: "Learning Sources" },
];

const detailTabs: Array<{ id: DetailTab; label: string }> = [
  { id: "overview", label: "Overview" },
  { id: "windows", label: "Windows" },
  { id: "regimes", label: "Regimes" },
  { id: "benchmarks", label: "Benchmarks" },
];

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
}: {
  label: string;
  value: string | number;
  hint?: string;
}) {
  return (
    <div className="rounded-2xl border border-white/[0.08] bg-white/[0.035] p-4">
      <p className="text-[11px] font-medium uppercase tracking-[0.14em] text-slate-300">
        {label}
      </p>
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
  const supabase = useMemo(() => createClient(), []);
  const [area, setArea] = useState<ResearchArea>("walk-forward");
  const [detailTab, setDetailTab] = useState<DetailTab>("overview");
  const [experiments, setExperiments] = useState<ResearchExperiment[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ResearchExperimentDetail | null>(null);
  const [windows, setWindows] = useState<ResearchWindow[]>([]);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");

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
    if (!apiUrl) {
      setError("Trading API URL is not configured");
      setLoading(false);
      return;
    }
    setLoading(true);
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
    setLoading(false);
  }

  async function loadExperiment(experimentId: string) {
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
    setDetail(nextDetail);
    setWindows(nextWindows.windows ?? []);
    setDetailLoading(false);
  }

  useEffect(() => {
    loadExperiments().catch((reason) => {
      setLoading(false);
      setError(reason instanceof Error ? reason.message : "Research results unavailable");
    });
  }, [apiUrl]);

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
    setDetailTab("overview");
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
    setDetailTab("overview");
    loadExperiment(id).catch((reason) => {
      setDetailLoading(false);
      setError(reason instanceof Error ? reason.message : "Research experiment unavailable");
    });
  }

  const regimes = useMemo(() => aggregateRegimes(windows), [windows]);
  const summary = detail?.summary ?? {};
  const strategy = summary.strategy ?? {};
  const buyHold = summary.buy_and_hold ?? {};
  const sma = summary.sma_trend ?? {};
  const cache = summary.historical_structure_cache ?? {};
  const deltas = summary.paired_deltas ?? {};

  return (
    <section className="space-y-5">
      <div className="glass-panel p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <span className="rounded-full border border-cyan-300/20 bg-cyan-300/[0.08] px-2.5 py-1 text-[10px] font-semibold tracking-[0.16em] text-cyan-100">
                RESEARCH
              </span>
              <span className="text-xs text-slate-300">Read-only observability</span>
            </div>
            <h1 className="mt-3 text-2xl font-semibold tracking-tight text-white">
              Research Results
            </h1>
            <p className="mt-1 max-w-3xl text-sm leading-6 text-slate-300">
              Historical validation and experiment history. Research data is isolated from
              PAPER and LIVE trading authority.
            </p>
          </div>
          <div className="rounded-xl border border-white/[0.08] bg-black/20 px-3 py-2 text-xs text-slate-200">
            Replay → Walk-forward → Regimes → Safety gate → Consistency → PAPER shadow → Champion → Later activation
          </div>
        </div>

        <div className="mt-5 flex flex-wrap gap-2">
          {areaTabs.map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setArea(tab.id)}
              className={
                "rounded-xl border px-3 py-2 text-xs font-medium transition " +
                (area === tab.id
                  ? "border-cyan-300/20 bg-cyan-300/[0.10] text-cyan-100"
                  : "border-white/[0.08] bg-white/[0.025] text-slate-300 hover:bg-white/[0.05] hover:text-white")
              }
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {area === "analysis" ? <LearningAnalysisSection apiUrl={apiUrl} /> : null}

      {area === "learning" ? <ResearchLearningSection apiUrl={apiUrl} /> : null}

      {area === "challengers" ? (
        <div className="glass-panel p-6">
          <p className="eyebrow">Observation only</p>
          <h2 className="mt-1 text-xl font-semibold text-white">Challenger History</h2>
          <div className="mt-5 grid gap-2 sm:grid-cols-5">
            {[
              "Candidate",
              "Historical validation",
              "Walk-forward",
              "PAPER shadow",
              "Champion decision",
            ].map((step, index) => (
              <div
                key={step}
                className="rounded-2xl border border-white/[0.08] bg-white/[0.03] p-4"
              >
                <p className="text-[10px] font-semibold tracking-[0.14em] text-cyan-200">
                  {String(index + 1).padStart(2, "0")}
                </p>
                <p className="mt-2 text-sm font-medium text-white">{step}</p>
              </div>
            ))}
          </div>
          <div className="mt-5 rounded-2xl border border-white/[0.08] bg-black/20 p-5">
            <p className="text-sm font-medium text-white">No challenger history recorded yet</p>
            <p className="mt-1 text-sm text-slate-300">
              This view is intentionally read-only. It does not promote candidates, route regimes,
              activate PAPER strategies, or change champion state.
            </p>
          </div>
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
            <EmptyState title="Loading research history" body="Reading persisted experiment results." />
          ) : visibleExperiments.length === 0 ? (
            <EmptyState
              title={area === "walk-forward" ? "No walk-forward runs yet" : "No strategy experiments yet"}
              body={
                area === "walk-forward"
                  ? "New PostgreSQL-backed walk-forward runs will appear here as windows complete."
                  : "Historical backtests and future research experiments will appear here without affecting trading authority."
              }
            />
          ) : (
            <div className="grid gap-5 lg:grid-cols-[320px_minmax(0,1fr)]">
              <aside className="glass-panel h-fit p-3">
                <div className="px-2 pb-3 pt-1">
                  <p className="text-xs font-semibold uppercase tracking-[0.14em] text-slate-300">
                    {area === "walk-forward" ? "Walk-forward Runs" : "Experiment History"}
                  </p>
                </div>
                <div className="space-y-2">
                  {visibleExperiments.map((experiment) => (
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
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0">
                          <p className="truncate text-sm font-semibold text-white">
                            {experiment.lineage}
                          </p>
                          <p className="mt-1 text-xs text-slate-300">{experiment.symbol}</p>
                        </div>
                        <span
                          className={
                            "rounded-full border px-2 py-1 text-[9px] font-semibold uppercase tracking-[0.1em] " +
                            statusClass(experiment.status)
                          }
                        >
                          {experiment.status}
                        </span>
                      </div>
                      <p className="mt-3 text-[11px] text-slate-300">
                        {dateRange(experiment.evaluation_start, experiment.evaluation_end)}
                      </p>
                      <div className="mt-2 flex items-center justify-between text-[11px] text-slate-300">
                        <span>{experiment.window_count} windows</span>
                        <span>{pct(experiment.summary?.strategy?.compound_return_pct)}</span>
                      </div>
                    </button>
                  ))}
                </div>
              </aside>

              <div className="min-w-0 space-y-4">
                {detailLoading || !detail ? (
                  <EmptyState title="Loading experiment" body="Reading persisted window results." />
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
                          <p className="mt-1">Mode: {detail.mode.toUpperCase()}</p>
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

                    <AdapterPreflightCard
                      apiUrl={apiUrl}
                      experimentId={detail.id}
                    />

                    {detailTab === "overview" ? (
                      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                        <Metric label="Windows" value={summary.window_count ?? detail.window_count} />
                        <Metric label="Total trades" value={strategy.trade_count ?? 0} />
                        <Metric label="Win rate" value={pct(strategy.win_rate_pct)} />
                        <Metric label="Compound return" value={pct(strategy.compound_return_pct)} />
                        <Metric label="Mean return" value={pct(strategy.mean_return_pct)} />
                        <Metric label="Worst drawdown" value={pct(strategy.worst_max_drawdown_pct)} />
                        <Metric label="Profit factor" value={plain(strategy.profit_factor)} />
                        <Metric
                          label="Positive windows"
                          value={strategy.positive_windows ?? 0}
                          hint={
                            summary.window_count
                              ? `${strategy.positive_windows ?? 0} / ${summary.window_count}`
                              : undefined
                          }
                        />
                        <Metric
                          label="Cache hit rate"
                          value={pct(cache.hit_rate_pct)}
                          hint={
                            cache.cache_hits !== undefined
                              ? `${cache.cache_hits} hits · ${cache.cache_misses ?? 0} misses`
                              : undefined
                          }
                        />
                        <Metric label="Train window" value={detail.train_days ? `${detail.train_days}d` : "—"} />
                        <Metric label="Test window" value={detail.test_days ? `${detail.test_days}d` : "—"} />
                        <Metric
                          label="Purge / embargo"
                          value={`${detail.purge_minutes ?? 0}m / ${detail.embargo_days ?? 0}d`}
                        />
                      </div>
                    ) : null}

                    {detailTab === "benchmarks" ? (
                      <div className="glass-panel overflow-hidden">
                        <div className="border-b border-white/[0.07] px-5 py-4">
                          <p className="eyebrow">Neutral comparison</p>
                          <h3 className="mt-1 text-lg font-semibold text-white">Benchmarks</h3>
                        </div>
                        <div className="overflow-x-auto">
                          <table className="min-w-full text-left text-xs">
                            <thead className="bg-white/[0.025] text-slate-300">
                              <tr>
                                {[
                                  "Series",
                                  "Compound",
                                  "Mean",
                                  "Drawdown",
                                  "Trades",
                                  "Win rate",
                                  "Profit factor",
                                  "Strategy delta",
                                ].map((heading) => (
                                  <th key={heading} className="px-4 py-3 font-medium">
                                    {heading}
                                  </th>
                                ))}
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-white/[0.06] text-slate-100">
                              {[
                                {
                                  name: "Strategy",
                                  data: strategy,
                                  delta: "—",
                                },
                                {
                                  name: "Buy & Hold",
                                  data: buyHold,
                                  delta: pct(deltas.strategy_minus_buy_and_hold_mean_pct),
                                },
                                {
                                  name: "SMA Trend",
                                  data: sma,
                                  delta: pct(deltas.strategy_minus_sma_trend_mean_pct),
                                },
                              ].map((row) => (
                                <tr key={row.name}>
                                  <td className="px-4 py-3 font-medium text-white">{row.name}</td>
                                  <td className="px-4 py-3">{pct(row.data.compound_return_pct)}</td>
                                  <td className="px-4 py-3">{pct(row.data.mean_return_pct)}</td>
                                  <td className="px-4 py-3">{pct(row.data.worst_max_drawdown_pct)}</td>
                                  <td className="px-4 py-3">{row.data.trade_count ?? 0}</td>
                                  <td className="px-4 py-3">{pct(row.data.win_rate_pct)}</td>
                                  <td className="px-4 py-3">{plain(row.data.profit_factor)}</td>
                                  <td className="px-4 py-3">{row.delta}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    ) : null}

                    {detailTab === "windows" ? (
                      <div className="glass-panel overflow-hidden">
                        <div className="border-b border-white/[0.07] px-5 py-4">
                          <p className="eyebrow">Out-of-sample partitions</p>
                          <h3 className="mt-1 text-lg font-semibold text-white">Windows</h3>
                        </div>
                        <div className="overflow-x-auto">
                          <table className="min-w-[980px] w-full text-left text-xs">
                            <thead className="bg-white/[0.025] text-slate-300">
                              <tr>
                                {[
                                  "#",
                                  "Test period",
                                  "Strategy",
                                  "Buy & Hold",
                                  "SMA",
                                  "Drawdown",
                                  "Trades",
                                  "W/L",
                                  "Win rate",
                                  "Profit factor",
                                  "Regime",
                                ].map((heading) => (
                                  <th key={heading} className="px-3 py-3 font-medium">
                                    {heading}
                                  </th>
                                ))}
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-white/[0.06] text-slate-100">
                              {windows.map((window) => (
                                <tr key={window.id} className="hover:bg-white/[0.025]">
                                  <td className="px-3 py-3 text-slate-300">{window.window_index}</td>
                                  <td className="px-3 py-3">{dateRange(window.test_start, window.test_end)}</td>
                                  <td className="px-3 py-3">{pct(window.strategy_return_pct)}</td>
                                  <td className="px-3 py-3">{pct(window.buy_hold_return_pct)}</td>
                                  <td className="px-3 py-3">{pct(window.sma_return_pct)}</td>
                                  <td className="px-3 py-3">{pct(window.max_drawdown_pct)}</td>
                                  <td className="px-3 py-3">{window.trade_count}</td>
                                  <td className="px-3 py-3">{window.wins}/{window.losses}</td>
                                  <td className="px-3 py-3">{pct(window.win_rate_pct)}</td>
                                  <td className="px-3 py-3">{plain(window.profit_factor)}</td>
                                  <td className="px-3 py-3">
                                    <span className="text-white">{window.trend_regime ?? "—"}</span>
                                    <span className="ml-1 text-slate-300">
                                      · {window.volatility_regime ?? "unclassified"}
                                    </span>
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    ) : null}

                    {detailTab === "regimes" ? (
                      regimes.length === 0 ? (
                        <EmptyState
                          title="No regime metadata"
                          body="Regime analysis will appear when persisted windows contain retrospective regime metadata."
                        />
                      ) : (
                        <div className="glass-panel overflow-hidden">
                          <div className="border-b border-white/[0.07] px-5 py-4">
                            <p className="eyebrow">Analysis only</p>
                            <h3 className="mt-1 text-lg font-semibold text-white">Regime breakdown</h3>
                            <p className="mt-1 text-xs text-slate-300">
                              These labels are observational and do not activate or route strategies.
                            </p>
                          </div>
                          <div className="overflow-x-auto">
                            <table className="min-w-[900px] w-full text-left text-xs">
                              <thead className="bg-white/[0.025] text-slate-300">
                                <tr>
                                  {[
                                    "Trend",
                                    "Volatility",
                                    "Windows",
                                    "Trades",
                                    "Compound",
                                    "Mean",
                                    "Drawdown",
                                    "Win rate",
                                    "Δ Buy & Hold",
                                    "Δ SMA",
                                  ].map((heading) => (
                                    <th key={heading} className="px-3 py-3 font-medium">
                                      {heading}
                                    </th>
                                  ))}
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-white/[0.06] text-slate-100">
                                {regimes.map((row) => (
                                  <tr key={row.key}>
                                    <td className="px-3 py-3 font-medium text-white">{row.trend}</td>
                                    <td className="px-3 py-3">{row.volatility}</td>
                                    <td className="px-3 py-3">{row.windows}</td>
                                    <td className="px-3 py-3">{row.trades}</td>
                                    <td className="px-3 py-3">{pct(row.compoundReturn)}</td>
                                    <td className="px-3 py-3">{pct(row.meanReturn)}</td>
                                    <td className="px-3 py-3">{pct(row.drawdown)}</td>
                                    <td className="px-3 py-3">{pct(row.winRate)}</td>
                                    <td className="px-3 py-3">{pct(row.minusBuyHold)}</td>
                                    <td className="px-3 py-3">{pct(row.minusSma)}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )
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
