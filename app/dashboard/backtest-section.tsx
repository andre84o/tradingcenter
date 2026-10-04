"use client";

import { useT } from "@/app/i18n/useT";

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
      <div className="mb-3">
        <p className="eyebrow">{t.backtest.eyebrow}</p>
        <h2 className="mt-0.5 text-base font-semibold text-white">{t.backtest.title}</h2>
      </div>
      <div className="overflow-x-auto rounded-2xl border border-white/[0.07] [scrollbar-width:thin] [scrollbar-color:rgba(255,255,255,0.1)_transparent]">
        <table className="w-full text-left text-sm">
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
              <tr
                key={run.id}
                className={`transition-colors hover:bg-white/[0.03] ${i < runs.length - 1 ? "border-b border-white/[0.04]" : ""}`}
              >
                <td className="px-4 py-2.5 text-xs font-semibold" style={{ color: "#ffffff" }}>{run.lineage}</td>
                <td className="px-4 py-2.5 text-[11px] text-slate-400">{run.symbol}</td>
                <td className="px-4 py-2.5 text-[11px] text-slate-400">{run.interval_minutes}m</td>
                <td className={`px-4 py-2.5 text-[11px] font-semibold tabular-nums ${Number(run.return_pct) >= 0 ? "text-emerald-300" : "text-rose-300"}`}>
                  {pct(run.return_pct)}
                </td>
                <td className="px-4 py-2.5 text-[11px] text-slate-400 tabular-nums">{pct(run.max_drawdown_pct)}</td>
                <td className="px-4 py-2.5 text-[11px] text-slate-400 tabular-nums">{run.trade_count}</td>
                <td className="px-4 py-2.5 text-[11px] text-slate-500 tabular-nums whitespace-nowrap">{formatDateTime(run.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
