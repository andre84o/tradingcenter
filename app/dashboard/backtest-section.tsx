"use client";

import { useRef, useState } from "react";
import { useT } from "@/app/i18n/useT";

function TitleTip({ tip }: { tip: string }) {
  const [pos, setPos] = useState<{ x: number; y: number } | null>(null);
  const ref = useRef<HTMLSpanElement>(null);

  function handleEnter() {
    if (!ref.current) return;
    const r = ref.current.getBoundingClientRect();
    setPos({ x: r.left, y: r.top });
  }

  return (
    <span
      ref={ref}
      className="relative inline-flex cursor-default items-center gap-1"
      onMouseEnter={handleEnter}
      onMouseLeave={() => setPos(null)}
    >
      <svg viewBox="0 0 12 12" className="h-3.5 w-3.5 shrink-0 text-slate-500" fill="none" aria-hidden="true">
        <circle cx="6" cy="6" r="5" stroke="currentColor" strokeWidth="1.2" />
        <path d="M6 5.5v3M6 4h.01" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
      </svg>
      {pos && (
        <span
          className="pointer-events-none fixed z-[9999] w-72 rounded-xl border border-black/10 bg-white px-3 py-2 text-[11px] font-normal leading-relaxed text-gray-800 shadow-xl"
          style={{ left: pos.x, top: pos.y - 8, transform: "translateY(-100%)" }}
        >
          {tip}
        </span>
      )}
    </span>
  );
}

type BacktestRun = {
  id: string;
  lineage: string;
  symbol: string;
  interval_minutes: number;
  return_pct: string;
  max_drawdown_pct: string;
  trade_count: number;
  created_at: string;
};

function pct(value: string | number | null | undefined, digits = 2) {
  const parsed = Number(value ?? 0);
  return `${Number.isFinite(parsed) ? parsed.toFixed(digits) : "0.00"}%`;
}

function formatDateTime(iso: string) {
  const d = new Date(iso);
  return d.toLocaleString("sv-SE", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function BacktestSection({ runs }: { runs: BacktestRun[] }) {
  const t = useT();
  return (
    <section className="mt-4 glass-panel p-4">
      <div className="relative z-10 mb-3">
        <p className="eyebrow">{t.backtest.eyebrow}</p>
        <h2 className="mt-0.5 inline-flex items-center gap-1 text-base font-semibold text-white">
          {t.backtest.title}<TitleTip tip={t.backtest.titleTip} />
          <span className="ml-1 text-[10px] font-normal text-slate-500">({runs.length})</span>
        </h2>
      </div>
      <div className="overflow-hidden rounded-2xl border border-white/[0.07]">
        <div className="max-h-[400px] overflow-y-auto [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.07)_transparent]">

        {/* ── Desktop: table ── */}
        <table className="hidden w-full text-left text-sm sm:table">
          <thead>
            <tr className="border-b border-white/[0.06] bg-white/[0.03] text-[9.5px] font-semibold uppercase tracking-[0.14em] text-slate-300">
              <th className="px-4 py-2.5 font-semibold">{t.backtest.cols.lineage}</th>
              <th className="px-4 py-2.5 font-semibold">{t.backtest.cols.symbol}</th>
              <th className="px-4 py-2.5 font-semibold">{t.backtest.cols.tf}</th>
              <th className="px-4 py-2.5 font-semibold">{t.backtest.cols.ret}</th>
              <th className="px-4 py-2.5 font-semibold">{t.backtest.cols.dd}</th>
              <th className="px-4 py-2.5 font-semibold">{t.backtest.cols.trades}</th>
              <th className="px-4 py-2.5 font-semibold">{t.backtest.cols.date}</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((run, i) => (
              <tr key={run.id} className={`transition-colors hover:bg-white/[0.03] ${i < runs.length - 1 ? "border-b border-white/[0.04]" : ""}`}>
                <td className="px-4 py-2.5 text-xs font-semibold text-white">{run.lineage}</td>
                <td className="px-4 py-2.5 text-[11px] text-slate-400">{run.symbol}</td>
                <td className="px-4 py-2.5 text-[11px] text-slate-400">{run.interval_minutes}m</td>
                <td className={`px-4 py-2.5 text-[11px] font-semibold tabular-nums ${Number(run.return_pct) >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{pct(run.return_pct)}</td>
                <td className="px-4 py-2.5 text-[11px] text-slate-400 tabular-nums">{pct(run.max_drawdown_pct)}</td>
                <td className="px-4 py-2.5 text-[11px] text-slate-400 tabular-nums">{run.trade_count}</td>
                <td suppressHydrationWarning className="px-4 py-2.5 text-[11px] text-slate-500 tabular-nums whitespace-nowrap">{formatDateTime(run.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>

        {/* ── Mobile: 2-line cards ── */}
        <div className="sm:hidden">
          <div className="grid grid-cols-[1fr_auto_auto] gap-x-3 border-b border-white/[0.06] bg-white/[0.03] px-4 py-2 text-[9px] font-semibold uppercase tracking-[0.13em] text-slate-600">
            <span>Lineage · Symbol</span>
            <span>Avk.</span>
            <span className="text-right">Datum</span>
          </div>
          {runs.map((run, i) => {
            const ret = Number(run.return_pct);
            const isLast = i === runs.length - 1;
            return (
              <div key={run.id} className={`px-4 py-3 transition-colors hover:bg-white/[0.03] ${!isLast ? "border-b border-white/[0.04]" : ""}`}>
                {/* Line 1: lineage | return */}
                <div className="flex items-center gap-2 mb-1.5">
                  <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-violet-400/80" />
                  <span className="truncate text-[11px] font-semibold text-white leading-none">{run.lineage}</span>
                  <span className="flex-1" />
                  <span className={`text-[11px] font-semibold tabular-nums ${ret >= 0 ? "text-emerald-300" : "text-rose-300"}`}>{pct(run.return_pct)}</span>
                </div>
                {/* Line 2: symbol · tf · dd · trades | date */}
                <div className="grid grid-cols-[1fr_auto] items-center gap-x-3 pl-3">
                  <span className="text-[10px] text-slate-500 truncate">{run.symbol} · {run.interval_minutes}m · DD {pct(run.max_drawdown_pct)} · {run.trade_count} trades</span>
                  <span suppressHydrationWarning className="text-right text-[10px] text-slate-500 whitespace-nowrap">{formatDateTime(run.created_at)}</span>
                </div>
              </div>
            );
          })}
        </div>
        </div>
      </div>
    </section>
  );
}
