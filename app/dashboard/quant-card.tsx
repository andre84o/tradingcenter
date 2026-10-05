"use client";

import { usePanels } from "./panels-context";
import { useT } from "@/app/i18n/useT";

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
  if (rsi > 70) return "text-rose-300";
  if (rsi < 30) return "text-emerald-300";
  return "text-slate-300";
}

function rsiBarColor(rsi: number) {
  if (rsi > 70) return "bg-rose-400/70";
  if (rsi < 30) return "bg-emerald-400/70";
  return "bg-slate-500/60";
}

function scoreColor(score: number) {
  if (score > 0.4)  return "border-emerald-400/[0.25] bg-emerald-500/[0.1] text-emerald-300";
  if (score < -0.4) return "border-rose-400/[0.25] bg-rose-500/[0.1] text-rose-300";
  return "border-white/[0.08] bg-white/[0.04] text-slate-400";
}

function biasBadge(bias: string) {
  const b = bias.toUpperCase();
  if (b === "STRONG_UP")   return { label: "Strong UP",   cls: "border-emerald-400/30 bg-emerald-500/[0.14] text-emerald-200" };
  if (b === "UP")          return { label: "UP",           cls: "border-emerald-400/[0.22] bg-emerald-500/[0.08] text-emerald-300" };
  if (b === "STRONG_DOWN") return { label: "Strong DOWN",  cls: "border-rose-400/30 bg-rose-500/[0.14] text-rose-200" };
  if (b === "DOWN")        return { label: "DOWN",         cls: "border-rose-400/[0.22] bg-rose-500/[0.08] text-rose-300" };
  return { label: bias || "NEUTRAL", cls: "border-white/[0.08] bg-white/[0.04] text-slate-400" };
}

export function QuantCard({ quantRows }: { quantRows: QuantRow[] }) {
  const { active, close } = usePanels();
  const t = useT();
  const isOpen = active === "quant";

  return (
    <>
      {isOpen && (
        <div
          className="fixed inset-0 z-40 bg-black/30 backdrop-blur-[2px]"
          onClick={close}
        />
      )}

      <div
        className={`fixed inset-y-0 right-0 z-50 flex w-full sm:w-[600px] sm:max-w-[90vw] 2xl:w-[740px] 3xl:w-[880px] flex-col border-l border-[rgba(186,230,253,0.18)] shadow-2xl transition-transform duration-300 backdrop-blur-[34px] [background:linear-gradient(135deg,rgba(255,255,255,0.06)_0%,rgba(255,255,255,0.02)_16%,rgba(255,255,255,0.008)_34%,rgba(14,35,74,0.08)_65%,rgba(91,33,182,0.04)_100%),rgba(4,6,12,0.97)] ${
          isOpen ? "translate-x-0" : "translate-x-full"
        }`}
      >
        <div className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-cyan-300/50 to-violet-400/30" />

        {/* Header */}
        <div className="flex shrink-0 items-center justify-between border-b border-white/[0.06] px-6 py-4">
          <div>
            <p className="eyebrow">{t.quant.eyebrow}</p>
            <h3 className="mt-0.5 text-base font-semibold text-white">{t.quant.title}</h3>
          </div>
          <button
            onClick={close}
            className="flex h-8 w-8 items-center justify-center rounded-lg border border-white/[0.08] text-slate-400 transition-colors hover:bg-white/[0.06] hover:text-white"
          >
            <svg viewBox="0 0 16 16" className="h-3.5 w-3.5" fill="none">
              <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        {/* Content */}
        <div className="flex-1 overflow-auto px-5 py-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {quantRows.length === 0 ? (
            <p className="text-sm text-slate-400">No quant data available.</p>
          ) : (
            <div className="overflow-hidden rounded-2xl border border-white/[0.07] [background:linear-gradient(160deg,rgba(255,255,255,0.04)_0%,rgba(255,255,255,0.01)_50%,rgba(14,35,74,0.06)_100%)]">

              {/* ── Desktop: 6-column grid ── */}
              <div className="hidden sm:block">
                <div className="grid grid-cols-[1.4fr_0.5fr_1fr_1.3fr_0.7fr_1fr] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2.5 text-[9.5px] font-semibold uppercase tracking-[0.14em] text-slate-600">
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
                      className={`grid grid-cols-[1.4fr_0.5fr_1fr_1.3fr_0.7fr_1fr] items-center gap-x-3 px-4 py-3 transition-colors hover:bg-white/[0.03] ${!isLast ? "border-b border-white/[0.04]" : ""}`}
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.35)]" />
                        <span className="truncate text-xs font-semibold text-white">{row.symbol}</span>
                      </div>
                      <span className="inline-flex items-center rounded-md border border-white/[0.08] bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-slate-300 w-fit">
                        {timeframeLabel(row.interval_minutes)}
                      </span>
                      <span suppressHydrationWarning className="font-mono text-xs text-slate-200">
                        {Number(row.close_price).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                      </span>
                      <div className="flex items-center gap-2">
                        <span className={`w-8 shrink-0 text-xs font-semibold tabular-nums ${rsiColor(rsi)}`}>{rsi.toFixed(1)}</span>
                        <div className="h-1 flex-1 overflow-hidden rounded-full bg-white/[0.07]">
                          <div className={`h-full rounded-full ${rsiBarColor(rsi)}`} style={{ width: `${Math.min(rsi, 100)}%` }} />
                        </div>
                      </div>
                      <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold w-fit ${scoreColor(score)}`}>
                        {score >= 0 ? "+" : ""}{score.toFixed(2)}
                      </span>
                      <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold w-fit ${bias.cls}`}>
                        {bias.label}
                      </span>
                    </div>
                  );
                })}
              </div>

              {/* ── Mobile: structured 2-line rows ── */}
              <div className="sm:hidden">
                {/* Mini-header */}
                <div className="grid grid-cols-[1fr_5rem_3.5rem] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2 text-[9px] font-semibold uppercase tracking-[0.13em] text-slate-600">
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
                      className={`px-4 py-3 transition-colors hover:bg-white/[0.03] ${!isLast ? "border-b border-white/[0.04]" : ""}`}
                    >
                      {/* Line 1: symbol + TF  |  bias badge */}
                      <div className="flex items-center gap-2 mb-1.5">
                        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-cyan-400 shadow-[0_0_5px_2px_rgba(34,211,238,0.35)]" />
                        <span className="truncate text-xs font-semibold text-white leading-none">{row.symbol}</span>
                        <span className="inline-flex shrink-0 items-center rounded-md border border-white/[0.08] bg-white/[0.04] px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                          {timeframeLabel(row.interval_minutes)}
                        </span>
                        <span className="flex-1" />
                        <span className={`inline-flex shrink-0 items-center rounded-full border px-2 py-0.5 text-[10px] font-semibold ${bias.cls}`}>
                          {bias.label}
                        </span>
                      </div>
                      {/* Line 2: fixed grid — price | rsi+bar | score */}
                      <div className="grid grid-cols-[1fr_5rem_3.5rem] items-center gap-x-3 pl-3">
                        <span suppressHydrationWarning className="font-mono text-[11px] tabular-nums text-slate-400">
                          {Number(row.close_price).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                        </span>
                        <div className="flex items-center gap-1.5">
                          <span className={`w-7 shrink-0 text-[11px] font-semibold tabular-nums ${rsiColor(rsi)}`}>{rsi.toFixed(1)}</span>
                          <div className="h-1 flex-1 overflow-hidden rounded-full bg-white/[0.07]">
                            <div className={`h-full rounded-full ${rsiBarColor(rsi)}`} style={{ width: `${Math.min(rsi, 100)}%` }} />
                          </div>
                        </div>
                        <span className={`text-right text-[11px] font-semibold tabular-nums ${score > 0.4 ? "text-emerald-300" : score < -0.4 ? "text-rose-300" : "text-slate-400"}`}>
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
      </div>
    </>
  );
}
