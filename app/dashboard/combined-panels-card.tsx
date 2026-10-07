"use client";

import { useMemo, useState } from "react";
import { usePanels, type PanelId } from "./panels-context";
import { SlideOverPanel } from "./slide-over-panel";
import { providerDotClass } from "./provider-colors";
import { useT } from "@/app/i18n/useT";

/* ── shared types ── */
type ShadowRow = {
  role: string; provider: string; model: string;
  horizon_minutes: number; samples: number; scored_samples: number;
  accuracy: string | null; scoring_coverage: string | null;
  best_naive_strategy: string | null; best_naive_accuracy: string | null;
  edge_vs_best_naive_pp: string | null;
  fresh_samples: number; reused_samples: number;
};
type QuantRow = {
  symbol: string; interval_minutes: number; close_price: string;
  rsi_14: string; score: string; bias: string; calculated_at: string;
};
type DecisionRow = {
  id: string; agent_name: string; provider?: string | null; model?: string | null;
  symbol: string; action: string; confidence: string | null;
  strategy_score: string | null; created_at: string;
};

/* ── accuracy helpers ── */
function pct(v: string | number | null | undefined, d = 1) {
  const n = Number(v ?? 0); return `${Number.isFinite(n) ? n.toFixed(d) : "0.0"}%`;
}
function ratioPct(v: string | number | null | undefined, d = 1) {
  if (v === null || v === undefined) return "—"; return pct(Number(v) * 100, d);
}
function horizonLabel(m: number) {
  if (m === 1440) return "24h"; if (m === 240) return "4h"; if (m === 60) return "1h"; return `${m}m`;
}
function roleLabel(role: string) {
  if (role === "quant") return "DeepSeek Quant"; if (role === "macro") return "Macro Agent";
  if (role === "critic") return "Critic Agent"; return role;
}

/* ── quant helpers ── */
function tfLabel(m: number) {
  if (m === 1440) return "1d"; if (m === 240) return "4h"; if (m === 60) return "1h"; return `${m}m`;
}
function rsiColor(r: number) { return r > 70 ? "text-rose-300" : r < 30 ? "text-emerald-300" : "text-slate-300"; }
function rsiBarColor(r: number) { return r > 70 ? "bg-rose-400/70" : r < 30 ? "bg-emerald-400/70" : "bg-slate-500/60"; }
function scoreColor(s: number) {
  if (s > 0.4) return "border-emerald-400/[0.25] bg-emerald-500/[0.1] text-emerald-300";
  if (s < -0.4) return "border-rose-400/[0.25] bg-rose-500/[0.1] text-rose-300";
  return "border-white/[0.08] bg-white/[0.04] text-slate-400";
}
function biasBadge(bias: string) {
  const b = bias.toUpperCase();
  if (b === "STRONG_UP")   return { label: "Strong UP",  cls: "border-emerald-400/30 bg-emerald-500/[0.14] text-emerald-200" };
  if (b === "UP")          return { label: "UP",          cls: "border-emerald-400/[0.22] bg-emerald-500/[0.08] text-emerald-300" };
  if (b === "STRONG_DOWN") return { label: "Strong DOWN", cls: "border-rose-400/30 bg-rose-500/[0.14] text-rose-200" };
  if (b === "DOWN")        return { label: "DOWN",        cls: "border-rose-400/[0.22] bg-rose-500/[0.08] text-rose-300" };
  return { label: bias || "NEUTRAL", cls: "border-white/[0.08] bg-white/[0.04] text-slate-400" };
}

/* ── decisions helpers ── */
function actionBadge(action: string) {
  const a = action.toUpperCase();
  if (a === "BUY"  || a === "LONG")  return "border-emerald-400/[0.25] bg-emerald-500/[0.1] text-emerald-300";
  if (a === "SELL" || a === "SHORT") return "border-rose-400/[0.25] bg-rose-500/[0.1] text-rose-300";
  return "border-white/[0.08] bg-white/[0.04] text-slate-400";
}
function scoreBadge(v: string | null) {
  const s = Number(v ?? 0);
  if (s > 0) return { label: `+${s.toFixed(3)}`, cls: "border-emerald-400/[0.25] bg-emerald-500/[0.1] text-emerald-300" };
  if (s < 0) return { label: s.toFixed(3),        cls: "border-rose-400/[0.25] bg-rose-500/[0.1] text-rose-300" };
  return       { label: s.toFixed(3),             cls: "border-white/[0.08] bg-white/[0.04] text-slate-400" };
}
function timeAgo(iso: string) {
  const m = Math.floor((Date.now() - new Date(iso).getTime()) / 60000);
  if (m < 1) return "just now"; if (m < 60) return `${m}m ago`; return `${Math.floor(m / 60)}h ago`;
}

/* ── ColTip ── */
function ColTip({ label, tip, align = "left" }: { label: string; tip?: string; align?: "left" | "right" }) {
  const [show, setShow] = useState(false);
  return (
    <span className="relative inline-flex cursor-default" onMouseEnter={() => setShow(true)} onMouseLeave={() => setShow(false)}>
      {label}
      {show && tip && (
        <span className={`pointer-events-none absolute top-full z-50 mt-2 w-60 rounded-xl border border-white/[0.09] bg-[#0a0c14] px-3 py-2 text-[11px] font-normal normal-case leading-relaxed tracking-normal text-slate-300 shadow-xl ${align === "right" ? "right-0" : "left-0"}`}>
          {tip}
        </span>
      )}
    </span>
  );
}

/* ── sort arrows ── */
type SortDir = "asc" | "desc";

function SortBtn({ col, sortCol, sortDir, onSort }: {
  col: string; sortCol: string | null; sortDir: SortDir; onSort: (col: string) => void;
}) {
  const active = sortCol === col;
  return (
    <button
      onClick={(e) => { e.stopPropagation(); onSort(col); }}
      className="ml-0.5 inline-flex flex-col items-center gap-[1.5px] align-middle transition-opacity hover:opacity-100"
      style={{ opacity: active ? 1 : 0.35 }}
    >
      <svg viewBox="0 0 5 3" className={`h-[3.5px] w-[5px] ${active && sortDir === "asc" ? "text-white" : "text-slate-400"}`} fill="currentColor">
        <path d="M2.5 0L5 3H0z" />
      </svg>
      <svg viewBox="0 0 5 3" className={`h-[3.5px] w-[5px] ${active && sortDir === "desc" ? "text-white" : "text-slate-400"}`} fill="currentColor">
        <path d="M0 0h5L2.5 3z" />
      </svg>
    </button>
  );
}

function useSort(initialCol: string | null = null, initialDir: SortDir = "desc") {
  const [sortCol, setSortCol] = useState<string | null>(initialCol);
  const [sortDir, setSortDir] = useState<SortDir>(initialDir);
  function handleSort(col: string) {
    if (sortCol === col) {
      if (sortDir === "desc") setSortDir("asc");
      else { setSortCol(null); setSortDir("desc"); }
    } else {
      setSortCol(col); setSortDir("desc");
    }
  }
  return { sortCol, sortDir, handleSort };
}

/* ── tab content ── */
export type { ShadowRow, QuantRow, DecisionRow };

export function AccuracyContent({ rows }: { rows: ShadowRow[] }) {
  const t = useT();
  const { sortCol, sortDir, handleSort } = useSort();

  const sorted = useMemo(() => {
    if (!sortCol) return rows;
    const getVal: Record<string, (r: ShadowRow) => number> = {
      horizon:  r => r.horizon_minutes,
      samples:  r => r.samples,
      coverage: r => Number(r.scoring_coverage ?? 0),
      accuracy: r => Number(r.accuracy ?? 0),
      baseline: r => Number(r.best_naive_accuracy ?? 0),
      edge:     r => Number(r.edge_vs_best_naive_pp ?? 0),
    };
    const fn = getVal[sortCol];
    if (!fn) return rows;
    return [...rows].sort((a, b) => sortDir === "asc" ? fn(a) - fn(b) : fn(b) - fn(a));
  }, [rows, sortCol, sortDir]);

  const sp = { sortCol, sortDir, onSort: handleSort };

  return (
    <div className="flex-1 overflow-y-auto px-5 py-5 [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.07)_transparent]">
      {rows.length === 0 ? (
        <p className="text-sm text-slate-400">{t.accuracy.noData}</p>
      ) : (
        <div className="overflow-hidden rounded-2xl border border-white/[0.07] [background:linear-gradient(160deg,rgba(255,255,255,0.04)_0%,rgba(255,255,255,0.01)_50%,rgba(14,35,74,0.06)_100%)]">
          <div className="hidden sm:block">
            <div className="grid grid-cols-[1.6fr_0.5fr_0.6fr_0.7fr_0.8fr_0.9fr_0.7fr] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2.5 text-[9.5px] font-semibold uppercase tracking-[0.14em] text-slate-600">
              <span>Agent</span>
              <span className="flex items-center"><ColTip label={t.accuracy.cols.horizon} tip={t.accuracy.colTips.horizon} /><SortBtn col="horizon" {...sp} /></span>
              <span className="flex items-center"><ColTip label={t.accuracy.cols.samples} tip={t.accuracy.colTips.samples} /><SortBtn col="samples" {...sp} /></span>
              <span className="flex items-center"><ColTip label={t.accuracy.cols.coverage} tip={t.accuracy.colTips.coverage} /><SortBtn col="coverage" {...sp} /></span>
              <span className="flex items-center"><ColTip label={t.accuracy.cols.accuracy} tip={t.accuracy.colTips.accuracy} /><SortBtn col="accuracy" {...sp} /></span>
              <span className="flex items-center"><ColTip label={t.accuracy.cols.baseline} tip={t.accuracy.colTips.baseline} /><SortBtn col="baseline" {...sp} /></span>
              <span className="flex items-center justify-end"><ColTip label={t.accuracy.cols.edge} tip={t.accuracy.colTips.edge} align="right" /><SortBtn col="edge" {...sp} /></span>
            </div>
            {sorted.map((row, i) => {
              const hasEdge = row.edge_vs_best_naive_pp !== null && row.edge_vs_best_naive_pp !== undefined;
              const edge = hasEdge ? Number(row.edge_vs_best_naive_pp) : 0;
              return (
                <div key={`${row.role}-${row.provider}-${row.model}-${row.horizon_minutes}-d`} className={`grid grid-cols-[1.6fr_0.5fr_0.6fr_0.7fr_0.8fr_0.9fr_0.7fr] items-center gap-x-3 px-4 py-3 transition-colors hover:bg-white/[0.03] ${i < sorted.length - 1 ? "border-b border-white/[0.04]" : ""}`}>
                  <div className="flex items-center gap-2.5 min-w-0">
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${providerDotClass(row.provider)}`} />
                    <div className="min-w-0">
                      <p className="truncate text-xs font-semibold text-white">{roleLabel(row.role)}</p>
                      <p className="mt-0.5 truncate text-[10px] text-slate-500">{row.provider} · {row.model}</p>
                    </div>
                  </div>
                  <span className="inline-flex items-center rounded-md border border-white/[0.08] bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-slate-300 w-fit">{horizonLabel(row.horizon_minutes)}</span>
                  <span className="text-xs text-slate-400">{row.samples}</span>
                  <span className="text-xs text-slate-400">{ratioPct(row.scoring_coverage)}</span>
                  <span className="inline-flex items-center rounded-full border border-sky-400/[0.22] bg-sky-500/[0.1] px-2 py-0.5 text-[11px] font-semibold text-sky-200 w-fit">{ratioPct(row.accuracy)}</span>
                  <div>
                    <span className="text-xs text-slate-400">{ratioPct(row.best_naive_accuracy)}</span>
                    {row.best_naive_strategy && <p className="mt-0.5 text-[9px] text-slate-600 leading-none">{row.best_naive_strategy.replaceAll("_", " ")}</p>}
                  </div>
                  <div className="flex justify-end">
                    {hasEdge ? (
                      <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold w-fit ${edge > 0 ? "border-emerald-400/[0.25] bg-emerald-500/[0.1] text-emerald-300" : edge < 0 ? "border-rose-400/[0.25] bg-rose-500/[0.1] text-rose-300" : "border-white/[0.08] bg-white/[0.04] text-slate-400"}`}>{edge > 0 ? "+" : ""}{pct(edge)}</span>
                    ) : <span className="text-xs text-slate-600">—</span>}
                  </div>
                </div>
              );
            })}
          </div>
          <div className="sm:hidden">
            <div className="grid grid-cols-[1fr_3.5rem_3rem] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2 text-[9px] font-semibold uppercase tracking-[0.13em] text-slate-600">
              <span>Agent</span>
              <span className="flex items-center">Acc.<SortBtn col="accuracy" {...sp} /></span>
              <span className="flex items-center justify-end">Edge<SortBtn col="edge" {...sp} /></span>
            </div>
            {sorted.map((row, i) => {
              const hasEdge = row.edge_vs_best_naive_pp !== null && row.edge_vs_best_naive_pp !== undefined;
              const edge = hasEdge ? Number(row.edge_vs_best_naive_pp) : 0;
              return (
                <div key={`${row.role}-${row.provider}-${row.model}-${row.horizon_minutes}-m`} className={`px-4 py-3 transition-colors hover:bg-white/[0.03] ${i < sorted.length - 1 ? "border-b border-white/[0.04]" : ""}`}>
                  <div className="flex items-center gap-2 mb-1.5">
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${providerDotClass(row.provider)}`} />
                    <span className="truncate text-[11px] font-semibold text-white leading-none">{roleLabel(row.role)}</span>
                    <span className="inline-flex shrink-0 items-center rounded-md border border-white/[0.08] bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-slate-400">{horizonLabel(row.horizon_minutes)}</span>
                    <span className="flex-1" />
                    <span className="inline-flex shrink-0 items-center rounded-full border border-sky-400/[0.22] bg-sky-500/[0.1] px-1.5 py-0.5 text-[10px] font-semibold text-sky-200">{ratioPct(row.accuracy)}</span>
                  </div>
                  <div className="grid grid-cols-[1fr_3rem] items-center gap-x-3 pl-3">
                    <span className="text-[10px] text-slate-500 truncate">{row.samples} smp · {ratioPct(row.scoring_coverage)} cov · base {ratioPct(row.best_naive_accuracy)}</span>
                    <span className={`text-right text-[11px] font-semibold tabular-nums ${!hasEdge ? "text-slate-600" : edge > 0 ? "text-emerald-300" : "text-rose-300"}`}>
                      {hasEdge ? `${edge > 0 ? "+" : ""}${edge.toFixed(1)}pp` : "—"}
                    </span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

export function QuantContent({ rows }: { rows: QuantRow[] }) {
  const t = useT();
  const { sortCol, sortDir, handleSort } = useSort();

  const sorted = useMemo(() => {
    if (!sortCol) return rows;
    const getVal: Record<string, (r: QuantRow) => number> = {
      tf:    r => r.interval_minutes,
      price: r => Number(r.close_price),
      rsi:   r => Number(r.rsi_14),
      score: r => Number(r.score),
    };
    const fn = getVal[sortCol];
    if (!fn) return rows;
    return [...rows].sort((a, b) => sortDir === "asc" ? fn(a) - fn(b) : fn(b) - fn(a));
  }, [rows, sortCol, sortDir]);

  const sp = { sortCol, sortDir, onSort: handleSort };

  return (
    <div className="flex-1 overflow-y-auto px-5 py-5 [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.07)_transparent]">
      {rows.length === 0 ? (
        <p className="text-sm text-slate-400">No quant data available.</p>
      ) : (
        <div className="overflow-hidden rounded-2xl border border-white/[0.07] [background:linear-gradient(160deg,rgba(255,255,255,0.04)_0%,rgba(255,255,255,0.01)_50%,rgba(14,35,74,0.06)_100%)]">
          <div className="hidden sm:block">
            <div className="grid grid-cols-[1.4fr_0.5fr_1fr_1.3fr_0.7fr_1fr] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2.5 text-[9.5px] font-semibold uppercase tracking-[0.14em] text-slate-600">
              <span>{t.quant.cols.symbol}</span>
              <span className="flex items-center">{t.quant.cols.tf}<SortBtn col="tf" {...sp} /></span>
              <span className="flex items-center">{t.quant.cols.price}<SortBtn col="price" {...sp} /></span>
              <span className="flex items-center">{t.quant.cols.rsi}<SortBtn col="rsi" {...sp} /></span>
              <span className="flex items-center">{t.quant.cols.score}<SortBtn col="score" {...sp} /></span>
              <span>{t.quant.cols.bias}</span>
            </div>
            {sorted.map((row, i) => {
              const rsi = Number(row.rsi_14); const score = Number(row.score); const bias = biasBadge(row.bias);
              return (
                <div key={`${row.symbol}-${row.interval_minutes}-d`} className={`grid grid-cols-[1.4fr_0.5fr_1fr_1.3fr_0.7fr_1fr] items-center gap-x-3 px-4 py-3 transition-colors hover:bg-white/[0.03] ${i < sorted.length - 1 ? "border-b border-white/[0.04]" : ""}`}>
                  <div className="flex items-center gap-2 min-w-0">
                    <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.35)]" />
                    <span className="truncate text-xs font-semibold text-white">{row.symbol}</span>
                  </div>
                  <span className="inline-flex items-center rounded-md border border-white/[0.08] bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-slate-300 w-fit">{tfLabel(row.interval_minutes)}</span>
                  <span suppressHydrationWarning className="font-mono text-xs text-slate-200">{Number(row.close_price).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</span>
                  <div className="flex items-center gap-2">
                    <span className={`w-8 shrink-0 text-xs font-semibold tabular-nums ${rsiColor(rsi)}`}>{rsi.toFixed(1)}</span>
                    <div className="h-1 flex-1 overflow-hidden rounded-full bg-white/[0.07]">
                      <div className={`h-full rounded-full ${rsiBarColor(rsi)}`} style={{ width: `${Math.min(rsi, 100)}%` }} />
                    </div>
                  </div>
                  <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold w-fit ${scoreColor(score)}`}>{score >= 0 ? "+" : ""}{score.toFixed(2)}</span>
                  <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold w-fit ${bias.cls}`}>{bias.label}</span>
                </div>
              );
            })}
          </div>
          <div className="sm:hidden">
            <div className="grid grid-cols-[1fr_5rem_3.5rem] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2 text-[9px] font-semibold uppercase tracking-[0.13em] text-slate-600">
              <span>{t.quant.cols.symbol}</span>
              <span className="flex items-center">RSI<SortBtn col="rsi" {...sp} /></span>
              <span className="flex items-center justify-end">{t.quant.cols.score}<SortBtn col="score" {...sp} /></span>
            </div>
            {sorted.map((row, i) => {
              const rsi = Number(row.rsi_14); const score = Number(row.score); const bias = biasBadge(row.bias);
              return (
                <div key={`${row.symbol}-${row.interval_minutes}-m`} className={`px-4 py-3 transition-colors hover:bg-white/[0.03] ${i < sorted.length - 1 ? "border-b border-white/[0.04]" : ""}`}>
                  <div className="flex items-center gap-2 mb-1.5">
                    <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.35)]" />
                    <span className="truncate text-xs font-semibold text-white leading-none">{row.symbol}</span>
                    <span className="inline-flex shrink-0 items-center rounded-md border border-white/[0.08] bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-slate-400">{tfLabel(row.interval_minutes)}</span>
                    <span className="flex-1" />
                    <span className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold ${bias.cls}`}>{bias.label}</span>
                  </div>
                  <div className="grid grid-cols-[1fr_5rem_3.5rem] items-center gap-x-3 pl-3">
                    <span suppressHydrationWarning className="font-mono text-[11px] tabular-nums text-slate-400">{Number(row.close_price).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</span>
                    <div className="flex items-center gap-1.5">
                      <span className={`w-7 shrink-0 text-[11px] font-semibold tabular-nums ${rsiColor(rsi)}`}>{rsi.toFixed(1)}</span>
                      <div className="h-1 flex-1 overflow-hidden rounded-full bg-white/[0.07]">
                        <div className={`h-full rounded-full ${rsiBarColor(rsi)}`} style={{ width: `${Math.min(rsi, 100)}%` }} />
                      </div>
                    </div>
                    <span className={`text-right text-[11px] font-semibold tabular-nums ${score > 0.4 ? "text-emerald-300" : score < -0.4 ? "text-rose-300" : "text-slate-400"}`}>{score >= 0 ? "+" : ""}{score.toFixed(2)}</span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

export function DecisionsContent({ decisions }: { decisions: DecisionRow[] }) {
  const t = useT();
  const { sortCol, sortDir, handleSort } = useSort();

  const sorted = useMemo(() => {
    if (!sortCol) return decisions;
    const getVal: Record<string, (r: DecisionRow) => number> = {
      score:      r => Number(r.strategy_score ?? 0),
      confidence: r => Number(r.confidence ?? 0),
      when:       r => new Date(r.created_at).getTime(),
    };
    const fn = getVal[sortCol];
    if (!fn) return decisions;
    return [...decisions].sort((a, b) => sortDir === "asc" ? fn(a) - fn(b) : fn(b) - fn(a));
  }, [decisions, sortCol, sortDir]);

  const sp = { sortCol, sortDir, onSort: handleSort };

  return (
    <div className="flex-1 overflow-y-auto px-5 py-5 [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.07)_transparent]">
      {decisions.length === 0 ? (
        <p className="text-sm text-slate-400">No decisions available.</p>
      ) : (
        <div className="overflow-hidden rounded-2xl border border-white/[0.07] [background:linear-gradient(160deg,rgba(255,255,255,0.04)_0%,rgba(255,255,255,0.01)_50%,rgba(14,35,74,0.06)_100%)]">
          <table className="hidden w-full text-left text-sm sm:table">
            <thead>
              <tr className="border-b border-white/[0.06] bg-white/[0.03] text-[9.5px] font-semibold uppercase tracking-[0.14em] text-slate-600">
                <th className="px-4 py-2.5 font-semibold">Agent · <ColTip label={t.decisions.cols.market} tip={t.decisions.colTips.market} /></th>
                <th className="px-4 py-2.5 font-semibold"><ColTip label={t.decisions.cols.action} tip={t.decisions.colTips.action} /></th>
                <th className="px-4 py-2.5 font-semibold"><span className="flex items-center gap-0.5"><ColTip label={t.decisions.cols.score} tip={t.decisions.colTips.score} /><SortBtn col="score" {...sp} /></span></th>
                <th className="px-4 py-2.5 font-semibold"><span className="flex items-center gap-0.5"><ColTip label={t.decisions.cols.confidence} tip={t.decisions.colTips.confidence} /><SortBtn col="confidence" {...sp} /></span></th>
                <th className="px-4 py-2.5 font-semibold"><span className="flex items-center gap-0.5 justify-end"><ColTip label={t.decisions.cols.when} tip={t.decisions.colTips.when} align="right" /><SortBtn col="when" {...sp} /></span></th>
              </tr>
            </thead>
            <tbody>
              {sorted.map((d, i) => (
                <tr key={d.id} className={`transition-colors hover:bg-white/[0.03] ${i < sorted.length - 1 ? "border-b border-white/[0.04]" : ""}`}>
                  <td className="px-4 py-3">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${providerDotClass(d.provider, d.agent_name)}`} />
                      <div className="min-w-0">
                        <p className="truncate text-xs font-semibold text-white">{d.agent_name}</p>
                        <p className="mt-0.5 truncate text-[10px] text-slate-500">{d.provider && d.model ? `${d.provider} · ${d.model}` : d.symbol}</p>
                      </div>
                    </div>
                  </td>
                  <td className="px-4 py-3"><span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${actionBadge(d.action)}`}>{d.action}</span></td>
                  <td className="px-4 py-3">{(() => { const s = scoreBadge(d.strategy_score); return <span className={`inline-flex items-center rounded-full border px-2 py-0.5 font-mono text-[11px] font-semibold ${s.cls}`}>{s.label}</span>; })()}</td>
                  <td className="px-4 py-3"><span className="inline-flex items-center rounded-full border border-sky-400/[0.22] bg-sky-500/[0.1] px-2 py-0.5 text-[11px] font-semibold text-sky-200">{(Number(d.confidence ?? 0) * 100).toFixed(0)}%</span></td>
                  <td suppressHydrationWarning className="px-4 py-3 text-[11px] text-slate-600">{timeAgo(d.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="sm:hidden">
            <div className="grid grid-cols-[1fr_auto_auto] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2 text-[9px] font-semibold uppercase tracking-[0.13em] text-slate-600">
              <span>Agent</span>
              <span className="flex items-center">Score<SortBtn col="score" {...sp} /></span>
              <span className="flex items-center justify-end">Tid<SortBtn col="when" {...sp} /></span>
            </div>
            {sorted.map((d, i) => {
              const s = scoreBadge(d.strategy_score);
              return (
                <div key={d.id} className={`px-4 py-3 transition-colors hover:bg-white/[0.03] ${i < decisions.length - 1 ? "border-b border-white/[0.04]" : ""}`}>
                  <div className="flex items-center gap-2 mb-1.5">
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${providerDotClass(d.provider, d.agent_name)}`} />
                    <span className="truncate text-[11px] font-semibold text-white leading-none">{d.agent_name}</span>
                    <span className="flex-1" />
                    <span className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${actionBadge(d.action)}`}>{d.action}</span>
                  </div>
                  <div className="grid grid-cols-[1fr_auto_auto] items-center gap-x-3 pl-3">
                    <span className="truncate text-[10px] text-slate-500">{d.provider && d.model ? `${d.provider} · ${d.model}` : d.symbol} · {(Number(d.confidence ?? 0) * 100).toFixed(0)}%</span>
                    <span className={`inline-flex shrink-0 items-center rounded-full border px-1.5 py-0.5 font-mono text-[10px] font-semibold ${s.cls}`}>{s.label}</span>
                    <span suppressHydrationWarning className="text-right text-[10px] text-slate-500 whitespace-nowrap">{timeAgo(d.created_at)}</span>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

/* ── tab config ── */
const TABS: { id: PanelId; labelKey: "accuracy" | "quant" | "decisions"; color: string; activeColor: string; icon: React.ReactNode }[] = [
  {
    id: "accuracy",
    labelKey: "accuracy",
    color: "border-cyan-400/20 bg-cyan-500/[0.07] text-cyan-500 hover:border-cyan-400/40 hover:bg-cyan-500/15 hover:text-cyan-300",
    activeColor: "border-cyan-400/60 bg-cyan-500/20 text-cyan-200 shadow-[inset_0_1px_0_rgba(103,232,249,0.25),0_0_10px_rgba(6,182,212,0.2)]",
    icon: <svg viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0" fill="none"><path d="M2 12l3.5-4 2.5 2.5 3-4.5L14 4" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" /></svg>,
  },
  {
    id: "quant",
    labelKey: "quant",
    color: "border-emerald-400/20 bg-emerald-500/[0.07] text-emerald-500 hover:border-emerald-400/40 hover:bg-emerald-500/15 hover:text-emerald-300",
    activeColor: "border-emerald-400/60 bg-emerald-500/20 text-emerald-200 shadow-[inset_0_1px_0_rgba(52,211,153,0.25),0_0_10px_rgba(16,185,129,0.2)]",
    icon: <svg viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0" fill="none"><rect x="2" y="8" width="2.5" height="5" rx="0.6" stroke="currentColor" strokeWidth="1.3" /><rect x="6.75" y="5" width="2.5" height="8" rx="0.6" stroke="currentColor" strokeWidth="1.3" /><rect x="11.5" y="3" width="2.5" height="10" rx="0.6" stroke="currentColor" strokeWidth="1.3" /></svg>,
  },
  {
    id: "decisions",
    labelKey: "decisions",
    color: "border-violet-400/20 bg-violet-500/[0.07] text-violet-500 hover:border-violet-400/40 hover:bg-violet-500/15 hover:text-violet-300",
    activeColor: "border-violet-400/60 bg-violet-500/20 text-violet-200 shadow-[inset_0_1px_0_rgba(167,139,250,0.25),0_0_10px_rgba(139,92,246,0.2)]",
    icon: <svg viewBox="0 0 16 16" className="h-3.5 w-3.5 shrink-0" fill="none"><path d="M3 4h10M3 8h7M3 12h5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /><path d="M12 10l2 2-2 2" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" /></svg>,
  },
];

/* ── main export ── */
export function CombinedPanelsCard({
  shadowRows,
  quantRows,
  decisions,
}: {
  shadowRows: ShadowRow[];
  quantRows: QuantRow[];
  decisions: DecisionRow[];
}) {
  const { active, open, close } = usePanels();
  const t = useT();
  const isOpen = active !== null;

  return (
    <SlideOverPanel isOpen={isOpen} onClose={close} size="fullscreen">
      {/* Tab bar header */}
      <div className="relative flex shrink-0 items-center border-b border-white/[0.06] px-4 py-3">
        {/* title — left */}
        <div className="min-w-0 flex-1">
          {active && (() => {
            const eyebrow = active === "accuracy" ? t.accuracy.eyebrow : active === "quant" ? t.quant.eyebrow : t.decisions.eyebrow;
            const title   = active === "accuracy" ? t.accuracy.title   : active === "quant" ? t.quant.title   : t.decisions.title;
            return (
              <>
                <p className="eyebrow">{eyebrow}</p>
                <h3 className="mt-0.5 text-sm font-semibold text-white">{title}</h3>
              </>
            );
          })()}
        </div>
        {/* tabs — absolutely centered */}
        <div className="absolute inset-x-0 flex justify-center pointer-events-none">
          <div className={isOpen ? "pointer-events-auto" : "pointer-events-none"}>
            <div className="flex items-center gap-1.5 rounded-xl border border-white/[0.06] bg-white/[0.02] p-1">
              {TABS.map((tab) => {
                const isActive = active === tab.id;
                const label = tab.labelKey === "accuracy" ? t.accuracy.title
                  : tab.labelKey === "quant" ? t.quant.title
                  : t.decisions.title;
                return (
                  <button
                    key={tab.id}
                    onClick={() => open(tab.id)}
                    className={`flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-medium transition-all duration-150 ${isActive ? tab.activeColor : tab.color}`}
                  >
                    {tab.icon}
                    <span>{label}</span>
                  </button>
                );
              })}
            </div>
          </div>
        </div>
        {/* close — right */}
        <button
          onClick={close}
          className="ml-auto flex h-8 w-8 items-center justify-center rounded-lg border border-white/[0.08] text-slate-400 transition-colors hover:bg-white/[0.06] hover:text-white"
        >
          <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
            <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
        </button>
      </div>

      {active === "accuracy"  && <AccuracyContent  rows={shadowRows} />}
      {active === "quant"     && <QuantContent     rows={quantRows} />}
      {active === "decisions" && <DecisionsContent decisions={decisions} />}
    </SlideOverPanel>
  );
}
