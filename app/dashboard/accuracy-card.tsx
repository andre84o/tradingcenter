"use client";

import { useState } from "react";
import { usePanels } from "./panels-context";
import { SlideOverPanel } from "./slide-over-panel";
import { providerDotClass } from "./provider-colors";
import { useT } from "@/app/i18n/useT";
import { SAGE } from "./sage-ui";

function ColTip({ label, tip, align = "left" }: { label: string; tip?: string; align?: "left" | "right" }) {
  const [show, setShow] = useState(false);
  return (
    <span
      className="relative inline-flex cursor-default"
      onMouseEnter={() => setShow(true)}
      onMouseLeave={() => setShow(false)}
    >
      {label}
      {show && tip && (
        <span className={`pointer-events-none absolute top-full z-50 mt-2 w-60 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-normal normal-case leading-relaxed tracking-normal text-slate-600 shadow-lg ${align === "right" ? "right-0" : "left-0"}`}>
          {tip}
        </span>
      )}
    </span>
  );
}

type ShadowRow = {
  role: string;
  provider: string;
  model: string;
  horizon_minutes: number;
  samples: number;
  scored_samples: number;
  accuracy: string | null;
  scoring_coverage: string | null;
  best_naive_strategy: string | null;
  best_naive_accuracy: string | null;
  edge_vs_best_naive_pp: string | null;
  latest_labeled_at: string | null;
  fresh_samples: number;
  reused_samples: number;
};

function pct(value: string | number | null | undefined, digits = 1) {
  const parsed = Number(value ?? 0);
  return `${Number.isFinite(parsed) ? parsed.toFixed(digits) : "0.0"}%`;
}

function ratioPct(value: string | number | null | undefined, digits = 1) {
  if (value === null || value === undefined) return "—";
  return pct(Number(value) * 100, digits);
}

function horizonLabel(minutes: number) {
  if (minutes === 1440) return "24h";
  if (minutes === 240) return "4h";
  if (minutes === 60) return "1h";
  return `${minutes}m`;
}

function roleLabel(role: string) {
  if (role === "quant") return "DeepSeek Quant";
  if (role === "macro") return "Macro Agent";
  if (role === "critic") return "Critic Agent";
  return role;
}


export function AccuracyCard({ shadowRows }: { shadowRows: ShadowRow[] }) {
  const { active, close } = usePanels();
  const t = useT();
  const isOpen = active === "accuracy";

  return (
    <SlideOverPanel isOpen={isOpen} onClose={close} size="fullscreen">

        {/* Header */}
        <div className="flex shrink-0 items-center justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <p className="eyebrow">{t.accuracy.eyebrow}</p>
            <h3 className="mt-0.5 text-base font-semibold text-slate-800">{t.accuracy.title}</h3>
          </div>
          <button
            onClick={close}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 text-slate-500 transition-colors hover:bg-slate-50 hover:text-slate-800"
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        {/* Content */}
        <div className="flex-1 overflow-auto px-5 py-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {shadowRows.length === 0 ? (
            <p className="text-sm text-slate-600">{t.accuracy.noData}</p>
          ) : (
            <div className="overflow-hidden rounded-2xl border border-slate-200" style={{ background: SAGE.SURFACE }}>

              {/* ── Desktop: 7-column grid ── */}
              <div className="hidden sm:block">
                <div className="grid grid-cols-[1.6fr_0.5fr_0.6fr_0.7fr_0.8fr_0.9fr_0.7fr] gap-x-3 border-b border-slate-200 bg-slate-50 px-4 py-2.5 text-xs font-semibold uppercase tracking-[0.14em] text-slate-500">
                  <span>Agent</span>
                  <span><ColTip label={t.accuracy.cols.horizon} tip={t.accuracy.colTips.horizon} /></span>
                  <span><ColTip label={t.accuracy.cols.samples} tip={t.accuracy.colTips.samples} /></span>
                  <span><ColTip label={t.accuracy.cols.coverage} tip={t.accuracy.colTips.coverage} /></span>
                  <span><ColTip label={t.accuracy.cols.accuracy} tip={t.accuracy.colTips.accuracy} /></span>
                  <span><ColTip label={t.accuracy.cols.baseline} tip={t.accuracy.colTips.baseline} /></span>
                  <span className="text-right"><ColTip label={t.accuracy.cols.edge} tip={t.accuracy.colTips.edge} align="right" /></span>
                </div>
                {shadowRows.map((row, i) => {
                  const hasEdge = row.edge_vs_best_naive_pp !== null && row.edge_vs_best_naive_pp !== undefined;
                  const edge = hasEdge ? Number(row.edge_vs_best_naive_pp) : 0;
                  const isLast = i === shadowRows.length - 1;
                  return (
                    <div key={`${row.role}-${row.provider}-${row.model}-${row.horizon_minutes}-d`} className={`grid grid-cols-[1.6fr_0.5fr_0.6fr_0.7fr_0.8fr_0.9fr_0.7fr] items-center gap-x-3 px-4 py-3 transition-colors hover:bg-slate-50 ${!isLast ? "border-b border-slate-200" : ""}`}>
                      <div className="flex items-center gap-2.5 min-w-0">
                        <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${providerDotClass(row.provider)}`} />
                        <div className="min-w-0">
                          <p className="truncate text-xs font-semibold text-slate-800">{roleLabel(row.role)}</p>
                          <p className="mt-0.5 truncate text-xs text-slate-500">{row.provider} · {row.model}</p>
                        </div>
                      </div>
                      <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-xs text-slate-600 w-fit">{horizonLabel(row.horizon_minutes)}</span>
                      <span className="text-xs text-slate-600 tabular-nums">{row.samples}</span>
                      <span className="text-xs text-slate-600 tabular-nums">{ratioPct(row.scoring_coverage)}</span>
                      <span className="inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-xs font-semibold tabular-nums w-fit" style={{ color: SAGE.ACCENT }}>{ratioPct(row.accuracy)}</span>
                      <div>
                        <span className="text-xs text-slate-600 tabular-nums">{ratioPct(row.best_naive_accuracy)}</span>
                        {row.best_naive_strategy && <p className="mt-0.5 text-xs text-slate-500 leading-none">{row.best_naive_strategy.replaceAll("_", " ")}</p>}
                      </div>
                      <div className="flex justify-end">
                        {hasEdge ? (
                          <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-semibold tabular-nums w-fit ${edge > 0 ? "border-emerald-200 bg-emerald-50 text-[#047857]" : edge < 0 ? "border-[#eecccd] bg-[#f6e8e8] text-[#c2585a]" : "border-slate-200 bg-slate-50 text-slate-500"}`}>{edge > 0 ? "+" : ""}{pct(edge)}</span>
                        ) : <span className="text-xs text-slate-500">—</span>}
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* ── Mobile: 2-line structured rows ── */}
              <div className="sm:hidden">
                <div className="grid grid-cols-[1fr_3.5rem_3rem] gap-x-3 border-b border-slate-200 bg-slate-50 px-4 py-2 text-xs font-semibold uppercase tracking-[0.13em] text-slate-500">
                  <span>Agent</span>
                  <span>Acc.</span>
                  <span className="text-right">Edge</span>
                </div>
                {shadowRows.map((row, i) => {
                  const hasEdge = row.edge_vs_best_naive_pp !== null && row.edge_vs_best_naive_pp !== undefined;
                  const edge = hasEdge ? Number(row.edge_vs_best_naive_pp) : 0;
                  const isLast = i === shadowRows.length - 1;
                  return (
                    <div key={`${row.role}-${row.provider}-${row.model}-${row.horizon_minutes}-m`} className={`px-4 py-3 transition-colors hover:bg-slate-50 ${!isLast ? "border-b border-slate-200" : ""}`}>
                      {/* Line 1: agent + horizon | accuracy */}
                      <div className="flex items-center gap-2 mb-1.5">
                        <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${providerDotClass(row.provider)}`} />
                        <span className="truncate text-xs font-semibold text-slate-800 leading-none">{roleLabel(row.role)}</span>
                        <span className="inline-flex shrink-0 items-center rounded-md border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-xs text-slate-600">{horizonLabel(row.horizon_minutes)}</span>
                        <span className="flex-1" />
                        <span className="inline-flex shrink-0 items-center rounded-full border border-emerald-200 bg-emerald-50 px-1.5 py-0.5 text-xs font-semibold tabular-nums" style={{ color: SAGE.ACCENT }}>{ratioPct(row.accuracy)}</span>
                      </div>
                      {/* Line 2: samples · cov · baseline | edge */}
                      <div className="grid grid-cols-[1fr_3rem] items-center gap-x-3 pl-3">
                        <span className="text-xs text-slate-500 truncate">{row.samples} smp · {ratioPct(row.scoring_coverage)} cov · base {ratioPct(row.best_naive_accuracy)}</span>
                        <span className={`text-right text-xs font-semibold tabular-nums ${!hasEdge ? "text-slate-500" : edge > 0 ? "text-[#047857]" : "text-[#c2585a]"}`}>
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
    </SlideOverPanel>
  );
}
