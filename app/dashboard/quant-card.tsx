"use client";

import { usePanels } from "./panels-context";
import { SlideOverPanel } from "./slide-over-panel";
import { useT } from "@/app/i18n/useT";
import { SAGE } from "./sage-ui";

type QuantRow = {
  symbol: string;
  interval_minutes: number;
  close_price: string;
  rsi_14: string;
  score: string;
  bias: string;
  calculated_at: string;
};

function timeframeLabel(minutes: number) {
  if (minutes === 1440) return "1d";
  if (minutes === 240) return "4h";
  if (minutes === 60) return "1h";
  return `${minutes}m`;
}

function rsiColor(rsi: number) {
  if (rsi > 70) return "text-[#c2585a]";
  if (rsi < 30) return "text-[#047857]";
  return "text-slate-600";
}

function rsiBarColor(rsi: number) {
  if (rsi > 70) return "bg-[#c2585a]/70";
  if (rsi < 30) return "bg-[#047857]/70";
  return "bg-slate-400/70";
}

function scoreColor(score: number) {
  if (score > 0.4)  return "border-emerald-200 bg-emerald-50 text-[#047857]";
  if (score < -0.4) return "border-[#eecccd] bg-[#f6e8e8] text-[#c2585a]";
  return "border-slate-200 bg-slate-50 text-slate-500";
}

function biasBadge(bias: string) {
  const b = bias.toUpperCase();
  if (b === "STRONG_UP")   return { label: "Strong UP",   cls: "border-emerald-300 bg-emerald-100 text-[#047857]" };
  if (b === "UP")          return { label: "UP",           cls: "border-emerald-200 bg-emerald-50 text-[#047857]" };
  if (b === "STRONG_DOWN") return { label: "Strong DOWN",  cls: "border-[#e3b3b4] bg-[#f3dcdc] text-[#c2585a]" };
  if (b === "DOWN")        return { label: "DOWN",         cls: "border-[#eecccd] bg-[#f6e8e8] text-[#c2585a]" };
  return { label: bias || "NEUTRAL", cls: "border-slate-200 bg-slate-50 text-slate-500" };
}

export function QuantCard({ quantRows }: { quantRows: QuantRow[] }) {
  const { active, close } = usePanels();
  const t = useT();
  const isOpen = active === "quant";

  return (
    <SlideOverPanel isOpen={isOpen} onClose={close} size="fullscreen">

        {/* Header */}
        <div className="flex shrink-0 items-center justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <p className="eyebrow">{t.quant.eyebrow}</p>
            <h3 className="mt-0.5 text-base font-semibold text-slate-800">{t.quant.title}</h3>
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
          {quantRows.length === 0 ? (
            <p className="text-sm text-slate-600">No quant data available.</p>
          ) : (
            <div className="overflow-hidden rounded-2xl border border-slate-200" style={{ background: SAGE.SURFACE }}>

              {/* ── Desktop: 6-column grid ── */}
              <div className="hidden sm:block">
                <div className="grid grid-cols-[1.4fr_0.5fr_1fr_1.3fr_0.7fr_1fr] gap-x-3 border-b border-slate-200 bg-slate-50 px-4 py-2.5 text-xs font-semibold uppercase tracking-[0.14em] text-slate-500">
                  <span>{t.quant.cols.symbol}</span>
                  <span>{t.quant.cols.tf}</span>
                  <span>{t.quant.cols.price}</span>
                  <span>{t.quant.cols.rsi}</span>
                  <span>{t.quant.cols.score}</span>
                  <span>{t.quant.cols.bias}</span>
                </div>
                {quantRows.map((row, i) => {
                  const rsi   = Number(row.rsi_14);
                  const score = Number(row.score);
                  const bias  = biasBadge(row.bias);
                  const isLast = i === quantRows.length - 1;
                  return (
                    <div
                      key={`${row.symbol}-${row.interval_minutes}-desktop`}
                      className={`grid grid-cols-[1.4fr_0.5fr_1fr_1.3fr_0.7fr_1fr] items-center gap-x-3 px-4 py-3 transition-colors hover:bg-slate-50 ${!isLast ? "border-b border-slate-200" : ""}`}
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: SAGE.ACCENT }} />
                        <span className="truncate text-xs font-semibold text-slate-800">{row.symbol}</span>
                      </div>
                      <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-xs text-slate-600 w-fit">
                        {timeframeLabel(row.interval_minutes)}
                      </span>
                      <span suppressHydrationWarning className="font-mono text-xs text-slate-700 tabular-nums">
                        {Number(row.close_price).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                      </span>
                      <div className="flex items-center gap-2">
                        <span className={`w-8 shrink-0 text-xs font-semibold tabular-nums ${rsiColor(rsi)}`}>{rsi.toFixed(1)}</span>
                        <div className="h-1 flex-1 overflow-hidden rounded-full bg-slate-200">
                          <div className={`h-full rounded-full ${rsiBarColor(rsi)}`} style={{ width: `${Math.min(rsi, 100)}%` }} />
                        </div>
                      </div>
                      <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-semibold tabular-nums w-fit ${scoreColor(score)}`}>
                        {score >= 0 ? "+" : ""}{score.toFixed(2)}
                      </span>
                      <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-semibold w-fit ${bias.cls}`}>
                        {bias.label}
                      </span>
                    </div>
                  );
                })}
              </div>

              {/* ── Mobile: structured 2-line rows ── */}
              <div className="sm:hidden">
                {/* Mini-header */}
                <div className="grid grid-cols-[1fr_5rem_3.5rem] gap-x-3 border-b border-slate-200 bg-slate-50 px-4 py-2 text-xs font-semibold uppercase tracking-[0.13em] text-slate-500">
                  <span>{t.quant.cols.symbol}</span>
                  <span>RSI</span>
                  <span className="text-right">{t.quant.cols.score}</span>
                </div>
                {quantRows.map((row, i) => {
                  const rsi   = Number(row.rsi_14);
                  const score = Number(row.score);
                  const bias  = biasBadge(row.bias);
                  const isLast = i === quantRows.length - 1;
                  return (
                    <div
                      key={`${row.symbol}-${row.interval_minutes}-mobile`}
                      className={`px-4 py-3 transition-colors hover:bg-slate-50 ${!isLast ? "border-b border-slate-200" : ""}`}
                    >
                      {/* Line 1: symbol + TF  |  bias badge */}
                      <div className="flex items-center gap-2 mb-1.5">
                        <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: SAGE.ACCENT }} />
                        <span className="truncate text-xs font-semibold text-slate-800 leading-none">{row.symbol}</span>
                        <span className="inline-flex shrink-0 items-center rounded-md border border-slate-200 bg-slate-50 px-1.5 py-0.5 font-mono text-xs text-slate-600">
                          {timeframeLabel(row.interval_minutes)}
                        </span>
                        <span className="flex-1" />
                        <span className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-xs font-semibold ${bias.cls}`}>
                          {bias.label}
                        </span>
                      </div>
                      {/* Line 2: fixed grid — price | rsi+bar | score */}
                      <div className="grid grid-cols-[1fr_5rem_3.5rem] items-center gap-x-3 pl-3">
                        <span suppressHydrationWarning className="font-mono text-xs tabular-nums text-slate-600">
                          {Number(row.close_price).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                        </span>
                        <div className="flex items-center gap-1.5">
                          <span className={`w-7 shrink-0 text-xs font-semibold tabular-nums ${rsiColor(rsi)}`}>{rsi.toFixed(1)}</span>
                          <div className="h-1 flex-1 overflow-hidden rounded-full bg-slate-200">
                            <div className={`h-full rounded-full ${rsiBarColor(rsi)}`} style={{ width: `${Math.min(rsi, 100)}%` }} />
                          </div>
                        </div>
                        <span className={`text-right text-xs font-semibold tabular-nums ${score > 0.4 ? "text-[#047857]" : score < -0.4 ? "text-[#c2585a]" : "text-slate-500"}`}>
                          {score >= 0 ? "+" : ""}{score.toFixed(2)}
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
